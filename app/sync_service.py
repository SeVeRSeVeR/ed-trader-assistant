"""Sync-модуль приложения: запуск tools/sync/* как подпроцессов, статусы, фоновая экономика.

БЕЗ Qt и БЕЗ прямых сетевых вызовов: вся сеть — только в подпроцессах tools/sync
(принцип offline-first, app-spec §1.2/§6). UI-слой (пакет C) дёргает run_sync()
из QThreadPool/QRunnable и tick() планировщика из QTimer — этот модуль потоков
не создаёт.

Статусы (ok/partial/error, last_sync) читаются из data/sync_state.json — его пишут
сами fetch_*-скрипты через sync_common.mark. Лог приложения — logs/app.log
(формат как sync_common: ISO [LEVEL] [модуль] сообщение); logs/sync.log не трогается.
Изоляция (вердикт 04 W1-B, фикс W1-F): при заданном ED_TRADER_USER_DATA
STATE_FILE/APP_LOG — под профилем (корень проекта ROOT остаётся
репозиторием — пути скриптов и cwd); get_status() читает ТОЛЬКО профильный
STATE_FILE (рантайм-состояние репозитория в изоляции НЕ читается — репо
предназначен для чтения канонических ДАТАСЕТОВ, не рантайм-состояния),
запись — всегда в STATE_FILE. Env не задан (продакшн/дистрибутив) —
поведение без изменений: репозиторный STATE_FILE (+ repo-fallback).

Правило night-01c: после economy-синка (или run_all) БД ПЕРЕСОБИРАЕТСЯ автоматически
(`tools/knowledge/build_db.py --skip-fetch`) — иначе ed.db и снимки рассинхронизированы.
"""
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app import cache_db, equipment_engine
from app.paths import project_root, python_executable, user_data_root

import hashlib

ROOT = project_root()
_ORIG_ROOT = ROOT
# Контракт изоляции (вердикт 04 W1-B, инцидент [35]): при заданном
# ED_TRADER_USER_DATA рантайм-записи приложения (sync_state.json, logs/app.log)
# — под профилем; ROOT остаётся репозиторием (пути скриптов tools/ и cwd
# подпроцессов). Env не задан (продакшн/дистрибутив) — поведение без
# изменений: пути репозиторные. Флаг — зеркало sync_common.ISOLATION_ACTIVE
# (вычисляется ДО резолва _RUNTIME_ROOT/STATE_FILE на уровне модуля).
ISOLATION_ACTIVE = bool(os.environ.get("ED_TRADER_USER_DATA"))
if ISOLATION_ACTIVE:
    _RUNTIME_ROOT = user_data_root()
else:
    _RUNTIME_ROOT = ROOT
STATE_FILE = _RUNTIME_ROOT / "data" / "sync_state.json"
APP_LOG = _RUNTIME_ROOT / "logs" / "app.log"
SYNC_DIR = ROOT / "tools" / "sync"
BUILD_DB = ROOT / "tools" / "knowledge" / "build_db.py"

# Модуль -> скрипт в tools/sync/. Ключи статусов в sync_state.json — отдельные.
MODULE_SCRIPTS = {
    "ships": "fetch_ships.py",
    "modules": "fetch_modules.py",
    "economy": "fetch_economy.py",
    "coords": "fetch_coords.py",
    "all": "run_all.py",
    # N7 (вечерний batch 2026-12-29): цены из EDDN — точечная догрузка
    # price_history из community-архива (tools/sync/fetch_eddn.py; статус
    # пишет сам скрипт ключом sync_state "eddn_prices"). Ключа НЕТ в
    # MODULE_STATUS_KEYS намеренно: агрегат «all» (худший из ключей, CR-2)
    # не должен зависеть от доступности стороннего EDDN-архива (анализ §3.3-1:
    # сервис без SLA); статус модуля run_sync берёт по rc (0/2 -> ok/partial).
    "eddn_prices": "fetch_eddn.py",
}
MODULE_STATUS_KEYS = {
    "ships": "ed_commons_ships",
    "modules": "coriolis_modules",
    "economy": "spansh_economy",
    "coords": "system_coords",
}

# [ОЦЕНКА] таймауты. run_sync 900 с: fetch_* делают ≤N запросов с паузой ≥2 с
# (fetch_economy: 1 система ~10 с; 900 с покрывает ~100+ систем с запасом на backoff).
# rebuild_db 300 с: локальная пересборка (idempotent, минуты по опыту build_db).
# Основания пауз/частот — knowledge/economy_update_cadence.md §4 (GAPS ED-8:
# rate-limit не документирован — conservative pacing).
DEFAULT_TIMEOUT_S = 900
REBUILD_TIMEOUT_S = 300
DETAIL_LIMIT = 2000

# N1 (вечерний batch 2026-12-29, QA-1B §7.2): сериализация пересборок в
# процессе. Два параллельных rebuild_db (авто-пересборка economy-синка ×
# DbRebuildWorker после синка региона) давали второму DbLockBusyError:
# main() подпроцесса build_db пишет при этом mark "error" в
# data/sync_state.json, и он мог перезатереть СВЕЖИЙ mark "ok" первого
# процесса (sc.mark — read-modify-write без атомарности). Второй вызов
# теперь ЖДЁТ завершения первого (mark'и пишутся строго в порядке
# завершения — busy не рвёт и не дублирует марки); если ожидание не
# помогло — запускается параллельно (финальный арбитр — лок build_db),
# а busy честно репортуется в detail (ниже, _REBUILD_BUSY_MARKER).
REBUILD_SERIAL_WAIT_S = 300.0
_REBUILD_SERIAL = threading.Lock()
# Маркер сообщения DbLockBusyError (tools/knowledge/build_db.py:_busy_message)
_REBUILD_BUSY_MARKER = "уже выполняется другим процессом"

# Интервалы фоновой экономики — [ОЦЕНКА], основания: economy_update_cadence.md §4
# (РЕКОМЕНДАЦИЯ: 2 синка/сутки ~12 ч; порог надёжности данных ~6 ч — sync чаще
# гоняет один и тот же свежий срез; редкий синк минимизирует риск 503/блока ED-8).
BG_INTERVAL_H = 12.0
BG_MIN_INTERVAL_H = 6.0


@dataclass(frozen=True)
class SyncResult:
    module: str        # 'ships' | 'modules' | 'economy' | 'coords' | 'all' | 'db'
    rc: int            # код возврата подпроцесса
    status: str        # 'ok' | 'partial' | 'error'
    detail: str        # хвост stdout/stderr подпроцесса (обр. до DETAIL_LIMIT симв.)
    duration_s: float


# --- Ревью этапа 05 (вердикт 05-review-verdicts.md): R3-1 (интерпретатор) ---

PYTHON_NOT_FOUND_DETAIL = (
    "Python не найден в PATH — синхронизация невозможна в собранном приложении; "
    "установите Python или запускайте из исходников")


class SyncInterpreterMissing(OSError):
    """Явный случай R3-1: интерпретатор Python не найден (frozen-режим без
    python/python3 в PATH — paths.python_executable() вернул None) либо exe
    пропал/незапускаем (FileNotFoundError от Popen). Подкласс OSError —
    воркеры перехватывают единым блоком и атрибутируют в detail."""


class _IsoFormatter(logging.Formatter):
    def formatTime(self, record, datefmt=None):
        dt = datetime.fromtimestamp(record.created, tz=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


_log_configured = False


def configure_logging(log_file: Path | None = None) -> None:
    """Логгер приложения 'app' -> logs/app.log (или указанный файл). Идемпотентен.

    Формат строки как у sync_common.log: ISO [LEVEL] [имя] сообщение.
    Propagate отключён — дублирования в root-логгер нет.
    """
    global _log_configured
    logger = logging.getLogger("app")
    if _log_configured:
        return
    path = Path(log_file) if log_file is not None else APP_LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(_IsoFormatter("%(asctime)s [%(levelname)s] [%(name)s] %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    _log_configured = True


def _logger(module: str | None = None) -> logging.Logger:
    return logging.getLogger("app.%s" % module if module else "app")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _state_candidates() -> list[Path]:
    """Кандидаты ЧТЕНИЯ sync_state.json (изоляция W1-B, фикс W1-F).

    STATE_FILE (под env — профильный, записи своего рантайма) первым.
    Репозиторный data/sync_state.json — fallback ТОЛЬКО когда изоляция НЕ
    активна: при заданном ED_TRADER_USER_DATA репозиторий хранит рантайм-
    записи живого приложения (fast_economy, ed_db-марки и т.п.) и читать их
    в изолированном режиме запрещено контрактом W1-B («репозиторий только
    чтение»; вердикт 04 §2.2) — иначе repo-fallback просачивал это
    рантайм-состояние в изолированные тесты/UI при пустом профильном
    STATE_FILE. Канонические ДАТАСЕТЫ из репозитория читаются отдельными
    хелперами W1-B (data_read_path и т.п.), не здесь. ЗАПИСЬ всегда в
    STATE_FILE (под env — профиль; репозиторий только чтение)."""
    paths = [STATE_FILE]
    if not ISOLATION_ACTIVE:
        repo = _ORIG_ROOT / "data" / "sync_state.json"
        if repo not in paths:
            paths.append(repo)
    return paths


def get_status() -> dict:
    """Содержимое sync_state.json (изоляция активна — только профильный
    STATE_FILE; без env — профиль-путь с repo-fallback, см. _state_candidates);
    {} если ничего не найдено/прочитано.

    Ключи: ed_commons_ships, coriolis_modules, fdevids_csv, spansh_economy,
    ed_db (+ system_coords после fetch_coords). У каждого — last_sync/status/...
    """
    for path in _state_candidates():
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data:
                return data
        except Exception:
            continue
    return {}


def _parse_iso(ts: str | None) -> datetime | None:
    """ISO-метка -> aware datetime; naive-метка (без Z) считается UTC (CR-10) —
    иначе вычитание aware-now − naive бросает TypeError."""
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def economy_age_hours(state: dict | None = None) -> float | None:
    """Возраст данных экономики (часы) по spansh_economy.data_date; None если нет."""
    st = get_status() if state is None else state
    entry = st.get("spansh_economy") or {}
    dt = _parse_iso(entry.get("data_date"))
    if dt is None:
        return None
    return (_utcnow() - dt).total_seconds() / 3600.0


def _tail(text: str, limit: int = DETAIL_LIMIT) -> str:
    text = (text or "").strip()
    return text[-limit:] if len(text) > limit else text


_STATUS_SEVERITY = {"ok": 0, "partial": 1, "error": 2}

# --- Вердикт 05 §1.3/§2.1: контракт RESULT_JSON и формат причины ---
RESULT_JSON_PREFIX = "RESULT_JSON "
# Допустимые статусы маркера RESULT_JSON (К5б): таблица-константа по скриптам.
# Источник: rc-маппинг main() fetch_equipment.py:362-364 / fetch_mining.py:334-336
# (rc=0 только для status ∈ {ok, cache_hit}) + ветки cache_hit (:286/:245).
MARKER_ALLOWED_STATUSES = {
    "fetch_equipment.py": ("ok", "cache_hit"),
    "fetch_mining.py": ("ok", "cache_hit"),
}
CAUSE_DETAIL_LIMIT = 500   # причина в SyncResult/dict.detail — одна строка ≤500
STATE_ERROR_LIMIT = 300    # поле error в sync_state.json — одна строка ≤300
# Сентинел «поля нет» для result.get("status", ...) в JSON-результатах
# fetch_economy_fast/fetch_route_prices: отсутствие поля — прежний rc-маппинг,
# значение ВНЕ множества — error (вердикт 05 §2.3).
_STATUS_FIELD_MISSING = object()


def _one_line_cause(text, limit: int = CAUSE_DETAIL_LIMIT) -> str:
    """Текст причины В ОДНУ строку (свёртка всех переносов и пробелов) с
    обрезкой — образец tools/knowledge/build_db.py flat_error. ИМПОРТ из
    tools НЕ делаем (app не зависит от tools-скриптов) — вердикт 05 §2.1."""
    return " ".join(str(text or "").split())[:limit]


def _with_cause(cause: str, tail: str) -> str:
    """Формат «Деталей» при ошибке (вердикт 05 §2.1): причина ОДНОЙ строкой
    ПЕРВАЯ, сепаратор «---», затем хвост stdout+stderr (_tail, 2000).
    Пустой хвост — только причина (сепаратор не добавляется)."""
    cause = _one_line_cause(cause, CAUSE_DETAIL_LIMIT)
    tail = (tail or "").strip()
    return "%s\n---\n%s" % (cause, tail) if tail else cause


def _rc_floor(rc: int) -> str:
    """К1 (вердикт 05 §1.4): rc-маппинг — 0 -> ok; 2 -> partial; прочее
    (1, -1, N) -> error. rc != 0 НИКОГДА не даёт ok."""
    if rc == 0:
        return "ok"
    return "partial" if rc == 2 else "error"


def _worse(a: str, b: str) -> str:
    """Худший из двух статусов (error > partial > ok; _STATUS_SEVERITY)."""
    return a if _STATUS_SEVERITY.get(a, 0) >= _STATUS_SEVERITY.get(b, 0) else b


def _parse_result_status(stdout: str, script_name: str):
    """Единый алгоритм разбора маркера RESULT_JSON (вердикт 05 §1.3) — один
    хелпер на оба пути контракта (fetch_mining_data / fetch_equipment_data).

    Строки stdout без префикса «RESULT_JSON » игнорируются (это лог-строки
    sc.log — они смешаны в stdout штатно); побеждает ПОСЛЕДНЯЯ строка с
    префиксом. Шесть исходов:
      К2 — ноль строк при rc=0 -> error (контракт вывода нарушен: маркер
           печатается на ВСЕХ rc=0-путях скриптов);
      К3 — битый JSON -> error (молчаливый pass не остаётся ни в одной ветке);
      К4 — JSON валидный, но не объект -> error (закрывает неперехватываемый
           AttributeError от .get на не-dict);
      К5а — объект, но status отсутствует/не строка -> error;
      К5б — status вне допустимого множества модуля -> error;
      К7 — всё валидно -> статус из маркера насквозь (cache_hit НЕ приводить
           к ok).
    Возврат: (status, cause); cause — одна строка или None при успехе.
    """
    allowed = MARKER_ALLOWED_STATUSES.get(script_name, ("ok", "cache_hit"))
    lines = [ln[len(RESULT_JSON_PREFIX):]
             for ln in (stdout or "").splitlines()
             if ln.startswith(RESULT_JSON_PREFIX)]
    if not lines:
        return "error", ("скрипт не вывел маркер RESULT_JSON при rc=0 — "
                         "сбой контракта вывода (данные сохранены, но "
                         "статус непроверяем)")
    payload = lines[-1]
    try:
        obj = json.loads(payload)
    except json.JSONDecodeError:
        return "error", ("RESULT_JSON: невалидный JSON: %s"
                         % _one_line_cause(payload, 120))
    if not isinstance(obj, dict):
        return "error", ("RESULT_JSON: ожидался объект, получен %s"
                         % type(obj).__name__)
    status = obj.get("status")
    if not isinstance(status, str):
        return "error", "RESULT_JSON: поле status отсутствует или не строка"
    if status not in allowed:
        return "error", ("RESULT_JSON: неизвестный статус \"%s\" "
                         "(ожидается: %s)" % (status, "|".join(allowed)))
    return status, None


def _log_marker_break(where: str, log: logging.Logger, stdout: str,
                      cause: str) -> None:
    """§6.1 места 10-11 (вердикт 05): сбой контракта RESULT_JSON — log.error
    с причиной и обрезком строки маркера ≤200 симв. (полный хвост уже уходит
    в detail результата и в app.log построчно)."""
    frag = ""
    for ln in (stdout or "").splitlines():
        if ln.startswith(RESULT_JSON_PREFIX):
            frag = ln
    if frag:
        log.error("%s: %s | маркер: %s", where, cause,
                  _one_line_cause(frag, 200))
    else:
        log.error("%s: %s", where, cause)


def _status_from_state(module: str, state: dict, rc: int) -> str:
    """К1 (вердикт 05 §1.4): статус = ХУДШЕЕ из (state-статус модуля,
    rc-маппинг). rc != 0 НИКОГДА не даёт ok: state-статус может только
    ПОВЫСИТЬ severity не выше rc_floor — валидный статус в sync_state при
    rc!=0 больше НЕ возвращается как есть (прежний дефект :185-189 исправлен).
    Fallback при отсутствии валидного состояния в state — прежний rc-маппинг.
    CR-2: агрегат 'all' — худший из ТРЁХ ключей MODULE_STATUS_KEYS; ed_db в
    агрегат НЕ вводится (решение ГЧ вердикта 05 §1.4 — строка «База данных»
    видна на вкладке отдельно; rc-пол не даёт ложного ok)."""
    rc_floor = _rc_floor(rc)
    if module == "all":
        # CR-2: статус 'all' — агрегат (худший из) статусов модулей.
        statuses = [s for s in ((state.get(k) or {}).get("status")
                                for k in MODULE_STATUS_KEYS.values())
                    if s in _STATUS_SEVERITY]
        if statuses:
            return _worse(max(statuses, key=_STATUS_SEVERITY.get), rc_floor)
        # состояний модулей в state нет — fallback по rc-полу
        return rc_floor
    key = MODULE_STATUS_KEYS.get(module)
    if key is not None:
        s = (state.get(key) or {}).get("status")
        if s in _STATUS_SEVERITY:
            return _worse(s, rc_floor)
    return rc_floor


def _state_entry(state: dict, key: str | None) -> dict:
    """Запись state по ключу; не-dict/отсутствующая — пустой dict."""
    raw = state.get(key) if key else None
    return raw if isinstance(raw, dict) else {}


def _first_last_sync(state: dict) -> str | None:
    """last_sync первого ключа MODULE_STATUS_KEYS (для причины К1 у 'all')."""
    for k in MODULE_STATUS_KEYS.values():
        ls = _state_entry(state, k).get("last_sync")
        if ls:
            return str(ls)
    return None


def _rc_demotion_cause(module: str, state: dict, rc: int) -> str | None:
    """Причина К1-понижения (вердикт 05 §1.4/§2.3): rc != 0, а state дал
    «ok» — процесс завершился неуспешно, состояние в sync_state.json не
    подтверждает текущий прогон. None — понижения не было (rc==0 либо
    state-статус не ok / отсутствует)."""
    if rc == 0:
        return None
    if module == "all":
        statuses = [s for s in (_state_entry(state, k).get("status")
                                for k in MODULE_STATUS_KEYS.values())
                    if s in _STATUS_SEVERITY]
        state_status = (max(statuses, key=_STATUS_SEVERITY.get)
                        if statuses else None)
        if state_status != "ok":
            return None
        if rc == 1:
            # единственный источник rc==1 при ok-агрегате — провал
            # пересборки ed.db внутри run_all (tools/sync/run_all.py:29-36)
            return ("всё синхронизировано, но пересборка базы данных "
                    "завершилась с ошибкой (rc=1) — см. строку \"База данных\"")
        last_sync = _first_last_sync(state)
    else:
        entry = _state_entry(state, MODULE_STATUS_KEYS.get(module))
        if entry.get("status") != "ok":
            return None
        last_sync = entry.get("last_sync")
    text = ("процесс завершился с rc=%d; состояние в sync_state.json не "
            "подтверждает текущий прогон" % rc)
    if last_sync:
        text += " (последний успешный синк %s)" % last_sync
    return text


def _write_state_failure(state_key: str, status: str, cause: str) -> None:
    """Запись сбоя сервиса в sync_state.json (вердикт 05 §2.4):
    read-modify-write СВЕЖИМ чтением непосредственно перед записью; в свой
    ключ пишутся ТОЛЬКО поля status (error или пониженный по К1), error
    (однострочная свёртка ≤300, _one_line_cause) и failed_at (iso now) —
    last_sync НЕ трогается (последний успешный синк — честный возраст для
    «Когда»/баннера). Атомарность: tmp-файл в том же каталоге + os.replace
    (образец quick_check.mark_fast_economy). Пишется ТОЛЬКО при своих сбоях
    (таймаут/quit/OSError, К1-понижение); нарушения маркера mining/equipment
    (К2-К5) НЕ пишутся (§2.4 п.3 — ключи вне вкладки). В logs/sync.log
    сервис НЕ пишет (разделение — шапка модуля)."""
    log = _logger("sync_state")
    try:
        state: dict = {}
        try:
            if STATE_FILE.exists():
                loaded = json.loads(STATE_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    state = loaded
        except (OSError, ValueError):
            state = {}
        raw_entry = state.get(state_key)
        entry = dict(raw_entry) if isinstance(raw_entry, dict) else {}
        entry["status"] = status
        entry["error"] = _one_line_cause(cause, STATE_ERROR_LIMIT)
        entry["failed_at"] = _utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
        state[state_key] = entry
        path = STATE_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(state, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, str(path))
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        log.error("sync_state: %s — status=%s, error=%s",
                  state_key, status, entry["error"])
    except OSError as exc:
        log.error("sync_state: ключ %s не записан: %s", state_key, exc)


def _write_module_state_failure(module: str, status: str, cause: str) -> None:
    """Обёртка §2.4 п.1 для run_sync: запись только для 1:1-модулей (есть
    ключ MODULE_STATUS_KEYS). Модуль 'all' — НЕ пишется (агрегат из трёх
    ключей гнался бы с собственными mark run_all'а — риск гонок; ограничение
    зафиксировано вердиктом: причина идёт в detail диалога и app.log)."""
    key = MODULE_STATUS_KEYS.get(module)
    if key is None:
        return
    _write_state_failure(key, status, cause)


def _run_subprocess(script: Path, timeout_s: int) -> tuple[int, str, str]:
    """[python_executable(), script] из корня проекта; stdout/stderr перехватываются.
    В packaged-режиме python_executable() берёт python из PATH (sys.executable —
    наш GUI-exe, скрипты он не исполняет)."""
    proc = _run_tracked([python_executable(), str(script)], timeout_s)
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def _reopen_data_layer(data_layer, log) -> None:
    """CR-1: пересоздать соединение DataLayer после release (best effort:
    при неудаче — только лог, приложение продолжает работу)."""
    if data_layer is None or not hasattr(data_layer, "reopen"):
        return
    try:
        data_layer.reopen()
        log.info("DataLayer: соединение пересоздано, кэш очищен (CR-1)")
    except Exception as exc:  # noqa: BLE001
        log.error("DataLayer: не удалось пересоздать соединение: %s", exc)


def rebuild_db(timeout_s: int = REBUILD_TIMEOUT_S, data_layer=None,
               build_callable=None) -> SyncResult:
    """Пересборка knowledge/ed.db: tools/knowledge/build_db.py --skip-fetch.

    Вызывается автоматически после успешного economy-синка (правило night-01c;
    'all' не пересобирает второй раз — run_all.py строит БД внутри себя, CR-2).

    Протокол CR-1 (пересборка при работающем приложении): если передан
    data_layer (DataLayer или duck-type с release/reopen) — ПЕРЕД запуском
    соединение и кэш освобождаются (на Windows os.replace поверх открытого
    файла падает с PermissionError), после завершения — соединение
    пересоздаётся и кэш очищается (следующие запросы видят новые данные).
    При ошибке пересборки старый файл БД цел — reopen() работает на нём,
    приложение продолжает работу.

    build_callable: () -> (rc, out, err) — инъекция запуска для тестов.

    N1 (вечерний batch 2026-12-29, QA-1B §7.2): пересборки в процессе
    СЕРИАЛИЗУЮТСЯ — второй вызов ждёт завершения первого (марки
    sync_state.json пишутся строго в порядке завершения; busy-подпроцесс
    не успевает поставить «error» поверх свежего «ok» первого). Занятый лок
    ВНЕШНЕГО процесса репортуется честно: причина «пересборка отложена»
    первой в detail (_REBUILD_BUSY_MARKER).
    """
    log = _logger("db")
    t0 = time.monotonic()
    log.info("rebuild_db: start (--skip-fetch, timeout=%ds)", timeout_s)
    # гейт берётся ДО release data_layer: ждущий не должен закрывать
    # общее соединение, пока идущая пересборка делает os.replace (CR-1)
    got_guard = _REBUILD_SERIAL.acquire(timeout=REBUILD_SERIAL_WAIT_S)
    if not got_guard:
        log.warning("rebuild_db: другая пересборка ещё идёт после ожидания "
                    "%.0f с — запуск параллельно (финальный арбитр — лок "
                    "build_db)", REBUILD_SERIAL_WAIT_S)
    try:
        if data_layer is not None and hasattr(data_layer, "release"):
            data_layer.release()
            log.info("rebuild_db: соединение DataLayer освобождено (CR-1)")
        try:
            if build_callable is not None:
                rc, out, err = build_callable()
            else:
                rc, out, err = _run_build(timeout_s)
        except subprocess.TimeoutExpired:
            rc, out, err = -1, "", "rebuild_db: таймаут %d с" % timeout_s
            # Вердикт 05 §2.4 п.2: build_db при таком сбое не запускался и своего
            # mark не ставил — пишем ed_db сами (штатный провал build_db mark
            # ставит сам — сервис НЕ дублирует)
            _write_state_failure("ed_db", "error", err)
        except (SyncInterpreterMissing, FileNotFoundError, OSError) as exc:
            # Follow-up R3-1 (этап 05): интерпретатор не найден / подпроцесс не
            # запускается — атрибутируем в detail (раньше исключение уходило
            # наружу воркера Qt-слоя голым traceback)
            if isinstance(exc, (SyncInterpreterMissing, FileNotFoundError)):
                launch_detail = PYTHON_NOT_FOUND_DETAIL
            else:
                launch_detail = "rebuild_db: ошибка запуска пересборки: %s" % exc
            log.error("rebuild_db: %s", launch_detail)
            rc, out, err = -1, "", launch_detail
            # Вердикт 05 §2.4 п.2: сбой запуска — своего mark у build_db нет
            _write_state_failure("ed_db", "error", launch_detail)
        _reopen_data_layer(data_layer, log)
    finally:
        if got_guard:
            _REBUILD_SERIAL.release()
    duration = time.monotonic() - t0
    for line in (out or "").splitlines():
        log.info("[stdout] %s", line)
    for line in (err or "").splitlines():
        log.error("[stderr] %s", line)
    if rc == -1 and (QUIT_INTERRUPTED_DETAIL in (err or "")
                     or PYTHON_NOT_FOUND_DETAIL in (err or "")):
        # атрибутированная ошибка: sync_state.json НЕ доверяем (устаревшее
        # состояние могло бы дать 'ok'; тот же guard, что в run_sync)
        status = "error"
    else:
        state = get_status()
        status = _status_from_state("db", state, rc)
    detail = _tail((out or "") + "\n" + (err or ""))
    # N1 (QA-1B §7.2 / QA-1A §5 п.5): busy ЛОКА build_db (внешний процесс
    # или гонка вне этого гейта) — честное «пересборка отложена» вместо
    # голого error; mark за итог пишет та пересборка, что владеет локом
    if rc != 0 and _REBUILD_BUSY_MARKER in ((out or "") + "\n" + (err or "")):
        log.warning("rebuild_db: лок занят другой пересборкой — текущая "
                    "отложена")
        detail = _with_cause(
            "Пересборка отложена: уже выполняется другая пересборка базы "
            "данных (лок занят); результат — в марке этой пересборки",
            detail)
    log.info("rebuild_db: rc=%d status=%s (%.1f с)", rc, status, duration)
    return SyncResult(module="db", rc=rc, status=status,
                      detail=detail, duration_s=duration)


def _run_build(timeout_s: int) -> tuple[int, str, str]:
    proc = _run_tracked([python_executable(), str(BUILD_DB), "--skip-fetch"],
                        timeout_s)
    return proc.returncode, proc.stdout or "", proc.stderr or ""


# ---------------------------------------------------------------- FIX-2a
# (QA-plan-02-r1 FIX-2): Popen-трекинг ВСЕХ sync-подпроцессов +
# terminate_active() для aboutToQuit (вердикт §1.7 «ОБЯЗАТЕЛЬНО в этапе 02»,
# прецедент WinError 32). Все sync-воркеры запускают подпроцессы через
# _run_tracked: живой процесс попадает в реестр, при таймауте убивается,
# затем повторно бросается TimeoutExpired (семантика subprocess.run сохранена).

_ORIG_SUBPROC_RUN = subprocess.run
_ORIG_SUBPROC_POPEN = subprocess.Popen
_ORIG_SUBPROC_COMPLETED = subprocess.CompletedProcess
# CREATE_NO_WINDOW определён только в модуле subprocess на Windows; значение
# фиксируется при импорте — остаётся валидным и когда ss.subprocess подменён
# моком в тестах.
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

_PROC_REGISTRY_LOCK = threading.Lock()
_ACTIVE_PROCS: list = []
TERMINATE_WAIT_S = 5.0

# --- Ревью этапа 05 (вердикт): R1-P2-2 — гонка aboutToQuit × QThreadPool ---
# Подпроцесс мог стартовать ПОСЛЕ снимка реестра terminate_active() и не быть
# убитым (пул ждёт таймаут, до 3 ч у fetch_region). Механизм: флаг «приложение
# закрывается» — UI вызывает mark_app_quitting() в aboutToQuit ПЕРЕД
# terminate_active(); _run_tracked после флага новые подпроцессы НЕ спавнит.

QUIT_INTERRUPTED_DETAIL = "приложение закрывается — подпроцесс не запускался"

_APP_QUITTING = False


def mark_app_quitting() -> None:
    """Пометить, что приложение закрывается (КОНТРАКТ для UI/E3).

    Вызывается из aboutToQuit ПЕРЕД terminate_active(). Без аргументов,
    идемпотентна, НЕ бросает исключений (гарантия контракта — обёрнута в
    try/except). Эффект: (1) новые sync-подпроцессы НЕ спавнятся —
    _run_tracked возвращает «прерванный» CompletedProcess (rc=-1, пустой
    stdout, stderr = QUIT_INTERRUPTED_DETAIL); (2) на уже запущенные процессы
    terminate_active() НЕ влияет (реестр флаг не читает)."""
    global _APP_QUITTING
    already = _APP_QUITTING
    _APP_QUITTING = True
    if not already:
        try:
            _logger("terminate").info(
                "mark_app_quitting: приложение закрывается — новые "
                "sync-подпроцессы не запускаются")
        except Exception:  # noqa: BLE001 — контракт: не бросать
            pass


def _track_proc(proc) -> None:
    with _PROC_REGISTRY_LOCK:
        _ACTIVE_PROCS.append(proc)


def _untrack_proc(proc) -> None:
    with _PROC_REGISTRY_LOCK:
        try:
            _ACTIVE_PROCS.remove(proc)
        except ValueError:
            # Вердикт 05 §6.1 место 8: процесс уже снят реестром — не ошибка
            _logger("terminate").debug(
                "_untrack_proc: процесс уже отсутствует в реестре")


def live_proc_count() -> int:
    """Число ЖИВЫХ sync-подпроцессов в реестре (диагностика/тесты)."""
    with _PROC_REGISTRY_LOCK:
        return sum(1 for p in _ACTIVE_PROCS if p.poll() is None)


def _spawn_kwargs() -> dict:
    """Kwargs спавна sync-подпроцессов: на Windows — БЕЗ консольного окна.
    python.exe и taskkill — консольные приложения: без флага каждый запуск
    sync-скрипта моргает окном терминала поверх GUI (запрос пользователя
    2026-12-28); прогресс отображается только в окне приложения. На других
    платформах — пустой dict."""
    if sys.platform == "win32":
        return {"creationflags": _CREATE_NO_WINDOW}
    return {}


def _run_tracked(cmd, timeout_s):
    """Запуск, совместимый с subprocess.run, с трекингом живых подпроцессов.

    Popen-путь — только в реальном окружении: subprocess.run — ОРИГИНАЛЬНАЯ
    функция и у модуля есть Popen. Если run или весь модуль subprocess
    подменён моком (контракт тестов: FakeSubprocess / FakeSubprocessModule /
    ss.subprocess.run = ...) — fallback на run с ТЕМИ ЖЕ kwargs; трекинг не
    выполняется (мок-путь не падает). Возврат — CompletedProcess
    (returncode/stdout/stderr). Таймаут: процесс убит, затем повторно
    бросается subprocess.TimeoutExpired (как у subprocess.run).

    Ревью этапа 05 (проверки в начале функции, ДО спавна):
    - R1-P2-2: если mark_app_quitting() уже вызван — спавна НЕТ; возвращается
      «прерванный» CompletedProcess (rc=-1, stdout пустой, stderr =
      QUIT_INTERRUPTED_DETAIL) — минимально инвазивный вариант: воркеры
      run_sync/fetch_economy_fast уже обрабатывают rc=-1 как error, новые
      пути исключений не добавляются;
    - R3-1: cmd[0] None/пустой (frozen без python в PATH) — явно
      SyncInterpreterMissing вместо неатрибутированного FileNotFoundError
      из недр Popen; FileNotFoundError/OSError от самого Popen здесь НЕ
      глотаются (перехватываются воркерами run_sync/fetch_economy_fast)."""
    if _APP_QUITTING:
        log = _logger("terminate")
        log.warning("_run_tracked: приложение закрывается — спавн пропущен: %s",
                    (cmd[0] if cmd else "?"))
        cp_cls = getattr(subprocess, "CompletedProcess", None) \
            or _ORIG_SUBPROC_COMPLETED
        return cp_cls(cmd, -1, "", QUIT_INTERRUPTED_DETAIL)
    if not cmd or cmd[0] in (None, ""):
        raise SyncInterpreterMissing(PYTHON_NOT_FOUND_DETAIL)
    sub = subprocess
    popen = getattr(sub, "Popen", None)
    if getattr(sub, "run", None) is not _ORIG_SUBPROC_RUN or popen is None:
        return sub.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                       encoding="utf-8", errors="replace",
                       timeout=timeout_s, **_spawn_kwargs())
    proc = popen(cmd, cwd=str(ROOT), stdout=sub.PIPE, stderr=sub.PIPE,
                 text=True, encoding="utf-8", errors="replace",
                 **_spawn_kwargs())
    _track_proc(proc)
    try:
        out, err = proc.communicate(timeout=timeout_s)
        return sub.CompletedProcess(cmd, proc.returncode, out, err)
    except sub.TimeoutExpired:
        _force_kill(proc)
        raise
    finally:
        _untrack_proc(proc)


def _force_kill(proc) -> None:
    """terminate() -> wait -> kill() -> wait -> (Windows) taskkill /T /F.
    НЕ бросает исключений (контракт terminate_active и таймаут-пути)."""
    log = _logger("terminate")
    pid = getattr(proc, "pid", None)
    try:
        proc.terminate()
    except Exception as exc:  # noqa: BLE001
        log.warning("terminate: proc.terminate() failed (pid=%s): %s",
                    pid, exc)
    try:
        proc.wait(timeout=TERMINATE_WAIT_S)
        return
    except Exception:  # noqa: BLE001 — TimeoutExpired/особенности моков
        pass
    try:
        proc.kill()
    except Exception as exc:  # noqa: BLE001
        log.warning("terminate: proc.kill() failed (pid=%s): %s", pid, exc)
    try:
        proc.wait(timeout=TERMINATE_WAIT_S)
        return
    except Exception:  # noqa: BLE001
        pass
    if sys.platform == "win32" and pid:
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, timeout=10.0,
                           **_spawn_kwargs())
        except Exception as exc:  # noqa: BLE001
            log.warning("terminate: taskkill failed (pid=%s): %s", pid, exc)


def terminate_active() -> int:
    """Контракт FIX-2a (QA-plan-02-r1): завершить ВСЕ живые sync-подпроцессы.

    Без аргументов, идемпотентен, НЕ бросает исключений (нет активных
    процессов, уже завершены, сбой kill — штатные случаи). Порядок:
    terminate() -> kill() -> (Windows) taskkill /T /F. Потокобезопасен:
    реестр под замком, итерация по снимку (воркеры в QThreadPool, вызов из
    UI-потока при aboutToQuit). Возвращает число завершённых процессов."""
    with _PROC_REGISTRY_LOCK:
        procs = list(_ACTIVE_PROCS)
        _ACTIVE_PROCS.clear()
    killed = 0
    log = _logger("terminate")
    for proc in procs:
        try:
            if proc.poll() is not None:
                continue  # уже завершён — идемпотентность, завершать нечего
            killed += 1
            _force_kill(proc)
        except Exception as exc:  # noqa: BLE001 — контракт: не бросать
            log.warning("terminate_active: процесс пропущен: %s", exc)
    if killed:
        log.info("terminate_active: завершено sync-подпроцессов: %d", killed)
    return killed


class SyncService:
    """Фасад sync-сервиса (контракт FIX-2a, QA-plan-02-r1): aboutToQuit
    вызывает SyncService.terminate_active(). Бессостоятелен — вся логика на
    уровне модуля (terminate_active); фасад существует ради контракта."""

    @staticmethod
    def terminate_active() -> int:
        return terminate_active()


def run_sync(module: str, timeout_s: int = DEFAULT_TIMEOUT_S,
             data_layer=None) -> SyncResult:
    """Запуск синхронизации модуля подпроцессом tools/sync/<script>.py.

    'ships'->fetch_ships.py, 'modules'->fetch_modules.py, 'economy'->fetch_economy.py,
    'coords'->fetch_coords.py, 'all'->run_all.py.
    stdout/stderr перехватываются и дописываются в logs/app.log; статус берётся из
    data/sync_state.json после запуска (fallback — по коду возврата: 0 ok, 2 partial;
    для 'all' — агрегат статусов модулей, CR-2).
    После успешного (ok/partial) 'economy' — АВТОПЕРЕСБОРКА БД (rebuild_db,
    правило night-01c); 'all' НЕ пересобирает второй раз — run_all.py строит
    ed.db внутри себя (CR-2). Результат пересборки — в логе, при сбое
    добавляется в detail. data_layer (опционально) — DataLayer для протокола
    CR-1: соединение освобождается на время пересборки и пересоздаётся после.
    """
    if module not in MODULE_SCRIPTS:
        raise ValueError("неизвестный модуль '%s'; ожидается: %s"
                         % (module, ", ".join(sorted(MODULE_SCRIPTS))))
    script = SYNC_DIR / MODULE_SCRIPTS[module]
    log = _logger(module)
    log.info("run_sync: start %s (%s, timeout=%ds)", module, script.name, timeout_s)
    t0 = time.monotonic()
    # CR-1: run_all.py ('all') пересобирает ed.db внутри себя — на Windows
    # открытое ro-соединение ломает os.replace, освобождаем его на время.
    released = False
    if module == "all" and data_layer is not None \
            and hasattr(data_layer, "release"):
        data_layer.release()
        released = True
        log.info("run_sync: all — соединение DataLayer освобождено (CR-1)")
    try:
        try:
            rc, out, err = _run_subprocess(script, timeout_s)
        except subprocess.TimeoutExpired:
            duration = time.monotonic() - t0
            log.error("run_sync: %s ТАЙМАУТ %d с", module, timeout_s)
            # Вердикт 05 §2.4 п.1: сбой сервиса — подпроцесс mark не ставил
            _write_module_state_failure(module, "error",
                                        "таймаут %d с" % timeout_s)
            return SyncResult(module=module, rc=-1, status="error",
                              detail="таймаут %d с" % timeout_s,
                              duration_s=duration)
        except OSError as exc:
            # R3-1 (вердикт этапа 05): интерпретатор не найден / подпроцесс
            # не запускается — атрибутируем в detail (раньше FileNotFoundError/
            # OSError от Popen наружу не перехватывались вовсе)
            duration = time.monotonic() - t0
            if isinstance(exc, (SyncInterpreterMissing, FileNotFoundError)):
                detail = PYTHON_NOT_FOUND_DETAIL
            else:
                detail = "run_sync: ошибка запуска синхронизации: %s" % exc
            log.error("run_sync: %s — %s", module, detail)
            # Вердикт 05 §2.4 п.1: сбой сервиса — подпроцесс mark не ставил
            _write_module_state_failure(module, "error", detail)
            return SyncResult(module=module, rc=-1, status="error",
                              detail=detail, duration_s=duration)
    finally:
        if released:
            _reopen_data_layer(data_layer, log)
    duration = time.monotonic() - t0
    if rc == -1 and QUIT_INTERRUPTED_DETAIL in (err or ""):
        # R1-P2-2 (вердикт этапа 05): приложение закрывалось — подпроцесс
        # не запускался; состоянию sync_state.json НЕ доверяем (оно устарело)
        log.warning("run_sync: %s — %s", module, QUIT_INTERRUPTED_DETAIL)
        # Вердикт 05 §2.4 п.1: quit-путь — запись сбоя в sync_state
        _write_module_state_failure(module, "error", QUIT_INTERRUPTED_DETAIL)
        return SyncResult(module=module, rc=-1, status="error",
                          detail=QUIT_INTERRUPTED_DETAIL, duration_s=duration)
    for line in (out or "").splitlines():
        log.info("[stdout:%s] %s", module, line)
    for line in (err or "").splitlines():
        log.error("[stderr:%s] %s", module, line)

    state = get_status()
    status = _status_from_state(module, state, rc)
    detail = _tail((out or "") + "\n" + (err or ""))
    # К1 (вердикт 05 §1.4/§2.3): rc!=0 при state-ok — понижение с причиной
    # первой в detail и записью в sync_state (только 1:1-модули, §2.4 п.1)
    cause = _rc_demotion_cause(module, state, rc)
    if cause is not None:
        detail = _with_cause(cause, detail)
        _write_module_state_failure(module, status, cause)
    log.info("run_sync: %s rc=%d status=%s (%.1f с)", module, rc, status, duration)

    if module == "economy" and status in ("ok", "partial"):
        # CR-2: только 'economy' — run_all.py ('all') уже пересобирает БД внутри
        log.info("run_sync: %s -> автопересборка ed.db", module)
        rebuild = rebuild_db(data_layer=data_layer)
        if rebuild.status != "ok":
            detail += "\n[rebuild_db %s: rc=%d]" % (rebuild.status, rebuild.rc)
            log.error("run_sync: %s — ed.db НЕ пересобран (rc=%d)", module, rebuild.rc)
    return SyncResult(module=module, rc=rc, status=status, detail=detail,
                      duration_s=duration)


class BackgroundEconomySync:
    """Qt-независимый планировщик фоновой синхронизации экономики.

    UI-слой (main.py, пакет C) дёргает run_if_due() из QTimer (~раз в минуту);
    сам тяжёлый запуск UI навешивает на QThread-воркер — этот класс потоков не
    создаёт и Qt не импортирует.

    [ОЦЕНКА] интервал 12 ч / мин. порог 6 ч — economy_update_cadence.md §4:
    игровая смена цен — суточный BGS-тик; порог надёжности данных агрегаторов ~6 ч
    (sync чаще гоняет тот же свежий срез); редкий синк минимизирует риск
    rate-limit (ED-8). Числа — компромисс-рекомендация, не измеренный оптимум.

    due(): True, если (а) с spansh_economy.last_sync прошло >= interval_hours
    (или синка ещё не было, ИЛИ последний синк завершился ошибкой — CR-6:
    повтор разрешается раньше, на следующем тике в пределах min_interval)
    И (б) с момента ПОСЛЕДНЕГО фонового запуска прошло >= min_interval_hours
    (защита от дублей, пока предыдущий синк не завершён/только что стартовал).
    """

    def __init__(self, interval_hours: float = BG_INTERVAL_H,
                 min_interval_hours: float = BG_MIN_INTERVAL_H,
                 clock=None, data_layer=None) -> None:
        """clock: () -> datetime (UTC, tz-aware) — инъекция для тестов.
        data_layer: DataLayer для протокола CR-1 (освободить/пересоздать
        соединение на время пересборки ed.db после синка)."""
        self.interval_hours = float(interval_hours)
        self.min_interval_hours = float(min_interval_hours)
        self._clock = clock or _utcnow
        self._last_bg_run: datetime | None = None
        self._data_layer = data_layer

    def note_launch(self) -> None:
        """Фиксация момента фонового запуска (min_interval_hours отсчитывается
        от него). CR-11: метод в БАЗОВОМ классе — любой прикреплённый
        планировщик (включая переиспользование вне main.py) его имеет."""
        self._last_bg_run = self._clock()

    def due(self, state: dict | None = None) -> bool:
        now = self._clock()
        st = get_status() if state is None else state
        entry = st.get("spansh_economy") or {}
        last_sync = _parse_iso(entry.get("last_sync"))
        if entry.get("status") == "error":
            # CR-6: синк упал (сеть/503) — данные остались старыми; повтор
            # разрешаем раньше полного интервала (но не чаще min_interval).
            data_due = True
        elif last_sync is None:
            data_due = True  # синка никогда не было — фоновый запуск уместен
        else:
            data_due = (now - last_sync).total_seconds() >= self.interval_hours * 3600.0
        if not data_due:
            return False
        if self._last_bg_run is None:
            return True
        return (now - self._last_bg_run).total_seconds() >= self.min_interval_hours * 3600.0

    def run_if_due(self) -> SyncResult | None:
        """due() -> run_sync('economy') (включая автопересборку БД); иначе None.

        Момент запуска фиксируется ДО старта подпроцесса — min_interval_hours
        отсчитывается от него (защита от дублей при медленном синке).
        """
        if not self.due():
            return None
        self.note_launch()
        _logger("bg").info("BackgroundEconomySync: due -> run_sync('economy')")
        return run_sync("economy", data_layer=self._data_layer)


class RegionAutoSyncPlanner:
    """Qt-независимый планировщик авто-синхронизации региона (вердикт 03 §3.3).

    Контракт тот же, что у BackgroundEconomySync: clock-инъекция, без потоков,
    без Qt. Решение «пора ли» использует SyncBridge.check_background (main.py):
    запуск делает окно через существующий механизм воркеров/подпроцессов
    (launch_fn) — этот класс подпроцессы не создаёт.

    Отсчёт N часов — от meta.generated_at кэша ТЕКУЩЕГО якоря
    (region_cache_age_hours): перезапуск приложения отсчёт не сбрасывает
    (значение на диске в локальном кэше); неудачный синк generated_at не
    обновляет — повтор через тот же интервал; кэша нет (age None) — первый
    запуск уместен (аналог last_sync is None -> True у экономики).
    Эффективный интервал = max(interval_h, REGION_CACHE_TTL_H): при N < TTL
    вызов вернул бы cache_hit без сети — бессмысленный тик.
    interval_h <= 0 (дефолт) — ВЫКЛЮЧЕНО; economy_mode == "offline" — due()
    всегда False (режим обещает 0 сети).
    """

    def __init__(self, clock=None) -> None:
        """clock: () -> datetime (UTC, tz-aware) — инъекция для тестов
        (контракт BackgroundEconomySync)."""
        self.interval_h = 0
        self.anchor = ""
        self.radius_ly = 0.0
        self.only_anchor = False
        self.economy_mode = "hybrid"
        self._clock = clock or _utcnow

    def configure(self, interval_h, anchor, radius_ly,
                  only_anchor, economy_mode) -> None:
        """Контекст pushing'ом из окна (вердикт 03 §3.3). Некорректные
        interval_h/radius_ly приводятся к выключенному состоянию (валидация
        значений настроек — слой settings, не этот класс)."""
        try:
            iv = int(interval_h)
        except (TypeError, ValueError):
            iv = 0
        self.interval_h = max(0, iv)
        self.anchor = str(anchor or "").strip()
        try:
            self.radius_ly = float(radius_ly)
        except (TypeError, ValueError):
            self.radius_ly = 0.0
        self.only_anchor = bool(only_anchor)
        self.economy_mode = str(economy_mode or "hybrid")

    @property
    def effective_h(self) -> float:
        """Эффективный интервал: max(N, REGION_CACHE_TTL_H) (вердикт 03 §3.3)."""
        return max(float(self.interval_h), REGION_CACHE_TTL_H)

    def due(self) -> bool:
        """True, если интервал истёк: возраст кэша текущего якоря >=
        effective_h. False при interval_h <= 0 (выкл) и при economy_mode
        "offline" (0 сети при любом возрасте кэша)."""
        if self.interval_h <= 0:
            return False
        if self.economy_mode == "offline":
            return False
        age = region_cache_age_hours(self.anchor, self.radius_ly,
                                     only_anchor=self.only_anchor)
        if age is None:
            return True  # кэша нет — первый запуск уместен
        return age >= self.effective_h

    def next_eta_h(self) -> float | None:
        """Часов до следующего возможного запуска: max(0, effective_h - age);
        None — нет кэша («после первого ручного синка») или интервал выкл."""
        if self.interval_h <= 0:
            return None
        age = region_cache_age_hours(self.anchor, self.radius_ly,
                                     only_anchor=self.only_anchor)
        if age is None:
            return None
        return max(0.0, self.effective_h - age)


# ---------------------------------------------------------------------- регион
# v2 «Лучшие контракты от текущей точки» (interstellar-spec §4 Q1/Q4).
# Сеть — ТОЛЬКО в подпроцессе tools/sync/fetch_region.py (тот же принцип,
# что у run_sync). Контракт кэша: data/economy/region_<slug(якорь)>_<radius>.json
# (схема — в заголовке fetch_region.py; consumer'ы: trade_engine v2
# find_interstellar_offers и chain_engine build_chains).

REGION_SCRIPT = "fetch_region.py"
REGION_TIMEOUT_S = 10800.0     # = fetch_region.REGION_TIMEOUT_S (3 ч: худший случай
                               # r=100 ly ~2.5 ч — 2 запроса/систему × pacing 2 с)
REGION_CONFIRM_LY = 60.0       # порог диалога подтверждения в UI (спека Q4)
REGION_MAX_RADIUS_LY = 100.0   # лимит EDSM sphere-systems за один запрос (спека Q4)
# TTL «живого кэша» — ЕДИНЫЙ источник tools/sync/fetch_region.py (спека
# interstellar §6.1, night-18). Guarded-импорт: в frozen-режиме импорт
# tools-скриптов может быть недоступен — fallback то же значение 6.0;
# согласованность источников проверяет test_sync_service. UI берёт TTL
# ОТСЮДА (window.py не дублирует магией чисел).
try:
    if str(SYNC_DIR) not in sys.path:
        sys.path.insert(0, str(SYNC_DIR))
    from fetch_region import REGION_CACHE_TTL_H  # noqa: E402
except Exception:  # noqa: BLE001
    REGION_CACHE_TTL_H = 6.0
REGION_TTL_S = REGION_CACHE_TTL_H * 3600.0   # TTL кэша региона (sources.md №28)
REGION_SEC_PER_SYSTEM = 4.5    # ~4.5 с на систему: 2 запроса (EDSM /stations + Spansh
                               # dump) × pacing 2.0 с + накладные (решение ГА night-19;
                               # было 2.2 — источник EDSM per-station)
REGION_CACHE_KEEP = 5          # решение ГА 2026-12-27: хранить НОВЕЙШИЕ 5 кэшей региона
REGION_HEAD_BYTES = 64 * 1024  # BD-4: лёгкая оценка — читаем только голову файла
#                              # (блок meta в схеме fetch_region — первый ключ JSON)
# Плотностная оценка без сети: Alpha Centauri r=25 -> 177 систем (сверка спеки
# Q4, живьём 2026-12-27); N(r) ~ N_ref * (r / r_ref)^3.
REGION_DENSITY_REF_R_LY = 25.0
REGION_DENSITY_REF_N = 177


def _region_slug(name: str) -> str:
    """Slug имени файла кэша — дубликат fetch_economy.slug (минимальный:
    sync-скрипты запускаются подпроцессами и в приложении не импортируются)."""
    return "".join(c if c.isalnum() else "_" for c in name).strip("_").lower()


_MIGRATED_USER_CACHE_DIR = set()


def region_cache_dir() -> Path:
    """Каталог region_*.json и market_store.db: %LOCALAPPDATA%\\EDTraderAssistant
    (переживает пересборку дистрибутива). Тесты, подменяющие sync_service.ROOT,
    получают <подменный ROOT>/data/economy — прежний тестовый контракт."""
    if ROOT != _ORIG_ROOT:
        return Path(ROOT) / "data" / "economy"
    d = user_data_root() / "data" / "economy"
    key = str(d)
    if key not in _MIGRATED_USER_CACHE_DIR:
        import shutil as _shutil
        legacy = Path(ROOT) / "data" / "economy"
        try:
            d.mkdir(parents=True, exist_ok=True)
            if d.resolve() != legacy.resolve():
                for f in list(legacy.glob("region_*.json")) + [legacy / "market_store.db"]:
                    if f.is_file() and not (d / f.name).exists():
                        try:
                            _shutil.copy2(f, d / f.name)
                        except OSError as exc:
                            # Вердикт 05 §6.1 место 9: best-effort (файлов много)
                            _logger("region").debug("Не скопирован %s: %s", f, exc)
        except OSError as exc:
            # Вердикт 05 §6.1 место 9: внешний сбой миграции виден
            _logger("region").warning("Миграция legacy-кэша не удалась: %s", exc)
        _MIGRATED_USER_CACHE_DIR.add(key)
    return d


def region_cache_path(anchor: str, radius_ly: float,
                      only_anchor: bool = False) -> Path:
    """<каталог кэшей>/region_<slug>_<%g radius>.json — как fetch_region.cache_path;
    only_anchor=True — отдельный region_<slug>_anchor.json (ровно 1 система)."""
    cdir = region_cache_dir()
    if only_anchor:
        return cdir / ("region_%s_anchor.json" % _region_slug(anchor))
    return cdir / ("region_%s_%s.json" % (_region_slug(anchor), "%g" % float(radius_ly)))


def region_cache_market_origin(cache) -> str:
    """Истинное происхождение рынков в кэше: `game_import` | `network` |
    `mixed` | `unknown` (корень D-6, QA-раунд 2027-01-01; полный набор
    из четырёх значений — T-2, волна W6-A).

    `mixed` возникает, когда в кэше ОДНОВРЕМЕННО есть станции с игровым
    источником (`source` содержит "game") и сетевые (ненулевой `source`
    без "game") — штатный сценарий: сетевой синк `--only-anchor`, затем
    «Рынок из игры» для другой станции той же системы
    (`app/market_import.py:186-191` сохраняет чужие станции).

    Почему НЕ `meta.source` и НЕ один маркер `fallback_source`: маркер
    `anchor_import` ставится на оба происхождения (импорт рынка из игры И
    anchor-кэш, созданный сетевым синком `--only-anchor`), а `meta.source`
    отражает СКЕЛЕТ файла — импорт ПОВЕРХ сетевого скелета сохраняет
    `meta.source="edsm"`, потому что meta пишется только при создании файла.
    Надёжный признак — по-станционные данные: импорт пишет
    `source="game_Market.json"` (`app/market_import.py:137`), сетевые
    скрипты — `"edsm"`/`"spansh"` (`tools/sync/fetch_region.py:547`).
    """
    if not isinstance(cache, dict):
        return "unknown"
    game = 0
    network = 0
    for sysrec in (cache.get("systems") or []):
        if not isinstance(sysrec, dict):
            continue
        for st in (sysrec.get("stations") or []):
            if not isinstance(st, dict):
                continue
            src = str(st.get("source") or "")
            if "game" in src.lower():
                game += 1
            elif src:
                network += 1
    if game and not network:
        return "game_import"
    if network and not game:
        return "network"
    if game and network:
        return "mixed"
    return "unknown"


def region_cache_origin_phrase(origin: str) -> str:
    """ЕДИНЫЙ источник текста происхождения anchor-кэша (T-1, волна W6-A):
    фразу-утверждение используют ОБА производителя видимого текста —
    оконная строка «Источник:» (`app/window.py::_source_note_for_cache`)
    и `detail` `fetch_region_data` (ветка cache_hit) — поэтому утверждение
    о происхождении не может разойтись между ними.

    Значения — из `region_cache_market_origin`: `game_import`, `network`,
    `mixed`, `unknown`. Защита от fall-through: ЛЮБОЕ значение вне чётвёрки
    (включая гипотетическое пятое) получает честное «происхождение рынков
    в кэше не определено» — НИКОГДА «импорт рынка из игры» (принцип
    подписанного решения D-6: печатать игровой импорт ТОЛЬКО когда
    источник действительно игровой).
    """
    if origin == "game_import":
        return "использован импорт рынка из игры (только система якоря)"
    if origin == "network":
        return ("использован сохранённый кэш системы-якоря "
                "(синхронизация региона)")
    if origin == "mixed":
        return ("использован кэш системы-якоря со смешанным происхождением "
                "рынков (часть станций — импорт из игры, часть — сетевая "
                "синхронизация)")
    return ("использован сохранённый кэш системы-якоря (происхождение "
            "рынков в кэше не определено)")


def region_cache_radii(anchor: str) -> list[float]:
    """Радиусы r-ключей, РЕАЛЬНО лежащие на диске для якоря (Ж-4).

    Нужен для честного текста пустого состояния: поиск ищет файл строго своего
    радиуса (`region_<slug>_<%g>.json`), поэтому при запросе r=30 синк r=10
    «не находится» — и молчаливое «сохранённых данных нет» лжёт, потому что
    на диске свежий кэш ТОГО ЖЕ региона есть. `anchor`-ключ в список не
    входит (у него радиус в имени отсутствует).
    """
    slug = _region_slug(anchor)
    prefix = "region_%s_" % slug
    cdir = region_cache_dir()
    radii: list[float] = []
    if not cdir.is_dir():
        return radii
    for path in cdir.glob(prefix + "*.json"):
        tail = path.name[len(prefix):-len(".json")]
        if not tail:
            continue
        try:
            radii.append(float(tail))
        except ValueError:
            continue
    return sorted(radii)


_REGION_STATIONS_CACHE: dict = {}


MINING_SCRIPT = "fetch_mining.py"
MINING_TIMEOUT_S = 600


def mining_cache_dir() -> Path:
    """Каталог кэша сканов колец (пользовательский; в тестах при подмене ROOT —
    <ROOT>/data/mining)."""
    if ROOT != _ORIG_ROOT:
        return Path(ROOT) / "data" / "mining"
    return region_cache_dir().parent / "mining"


def local_cache_db_path() -> Path:
    """Единая SQLite-БД кэшей приложения (<user_data>/data/local_cache.db;
    в тестах при подмене ROOT — <ROOT>/data/local_cache.db)."""
    return region_cache_dir().parent / "local_cache.db"


def _mining_params_key(anchor: str, radius_ly: float, mineral: str | None,
                       ring_type: str | None, reserves: list | None,
                       size: int, max_pages: int,
                       only_system: bool = False) -> dict:
    d = {"anchor": anchor.strip(), "radius_ly": float(radius_ly),
         "mineral": mineral or None, "ring_type": ring_type or None,
         "reserves": list(reserves) if reserves else None,
         "size": min(50, max(1, int(size))),
         "max_pages": max(1, min(10, int(max_pages)))}
    if only_system:
        d["only_system"] = True
    return d


def mining_cache_path(anchor: str, radius_ly: float, mineral: str | None = None,
                      ring_type: str | None = None, reserves: list | None = None,
                      size: int = 50, max_pages: int = 2,
                      only_system: bool = False) -> Path:
    """Путь JSON-файла ОБМЕНА с подпроцессом (основное хранилище — таблицы БД)."""
    p = _mining_params_key(anchor, radius_ly, mineral, ring_type, reserves,
                           size, max_pages, only_system=only_system)
    blob = json.dumps(p, ensure_ascii=False, sort_keys=True).encode("utf-8")
    h = hashlib.sha1(blob).hexdigest()[:12]
    return mining_cache_dir() / ("mining_%s.json" % h)


def fetch_mining_data(anchor: str, radius_ly: float = 60.0,
                      mineral: str | None = None, ring_type: str | None = None,
                      reserves: list | None = None, size: int = 50,
                      max_pages: int = 2, refresh: bool = False,
                      timeout_s: float = MINING_TIMEOUT_S,
                      only_system: bool = False,
                      allow_network: bool = True) -> dict:
    """База добычи в локальной SQLite (local_cache.db): объектные таблицы
    `mining_rings` (объекты колец с координатами и ВСЕМИ сигналами минералов) и
    `mining_area_scans` (учтённые сетевые охваты сканов с честным временем их
    скачивания generated_at).

    При refresh=False сначала ищется свежий (<24 ч) охват сканов тех же серверных
    фильтров (для сферного режима — с радиусом >= запрошенного). Если он есть —
    кольца читаются SQL-запросом ИЗ `mining_rings` с пересчётом расстояния до
    текущего якоря БЕЗ подпроцесса и БЕЗ сети (status='cache_hit'). Иначе
    запускается sync-подпроцесс fetch_mining.py (сеть только там), его кандидаты
    нормализованно сохраняются в `mining_rings` и охват в `mining_area_scans`,
    а приложение получает результат чтением ИЗ `mining_rings` (status='ok').
    Время свежести — всегда честное generated_at снимка (не момент чтения файла).
    only_system=True — сканировать кольца строго внутри системы точки отсчёта.
    allow_network=False (DEF-012, вердикт 04 — offline UI) — cache-first
    сохранён (свежий охват -> cache_hit), но при отсутствии свежего охвата
    подпроцесс fetch_mining.py НЕ запускается: возврат status="offline" с
    честным detail (UI маппит статус в текст).
    """
    log = _logger("mining")
    path = mining_cache_path(anchor, radius_ly, mineral, ring_type, reserves,
                             size, max_pages, only_system=only_system)
    db_path = local_cache_db_path()
    radius_ly = float(radius_ly)
    if not refresh:
        scan = cache_db.find_fresh_mining_scan(
            db_path, anchor, radius_ly, only_system, mineral, ring_type, reserves)
        if scan is not None:
            sites = cache_db.query_mining_rings(
                db_path, anchor, scan["x"], scan["y"], scan["z"], radius_ly,
                only_system=only_system, mineral=mineral, ring_type=ring_type,
                reserves=reserves)
            meta = {"anchor": anchor, "anchor_coords": {
                        "x": scan["x"], "y": scan["y"], "z": scan["z"]},
                    "radius_ly": radius_ly, "mineral": mineral,
                    "ring_type": ring_type,
                    "reserves": list(reserves) if reserves else None,
                    "only_system": bool(only_system),
                    "generated_at": scan["fetched_at"], "from_db_cache": True,
                    "candidates_rings": len(sites),
                    "attribution": "Данные сканов колец: Spansh (https://spansh.co.uk)"}
            log.info("fetch_mining_data: объектный кэш БД свежий (%s, охват r=%g) — "
                     "%d колец из mining_rings без сети", anchor, radius_ly, len(sites))
            return {"status": "cache_hit", "data": {"meta": meta, "sites": sites},
                    "detail": "кольца из объектного кэша local_cache.db (без сети)"}
    # DEF-012 (вердикт 04): offline (allow_network=False) — свежего охвата
    # НЕТ: честный статус БЕЗ запуска подпроцесса fetch_mining.py (сеть
    # запрещана). Свежий охват выше отработан как cache_hit при любом
    # allow_network (cache-first, матрица M5-MIN-002).
    if not allow_network:
        log.info("fetch_mining_data: offline — свежего охвата сканов (<24 ч) "
                 "нет, подпроцесс не запускается (сеть запрещена)")
        return {"status": "offline", "data": None,
                "detail": ("Режим «Только сохранённые данные (без сети)»: "
                           "свежего охвата сканов (<24 ч) нет — сетевой "
                           "запрос недоступен.")}
    script = SYNC_DIR / MINING_SCRIPT
    cmd = [python_executable(), str(script), "--anchor", anchor,
           "--radius", "%g" % radius_ly, "--size", str(min(50, int(size))),
           "--pages", str(min(10, int(max_pages))), "--out", str(path)]
    if only_system:
        cmd.append("--only-system")
    if mineral:
        cmd += ["--mineral", mineral]
    if ring_type:
        cmd += ["--ring-type", ring_type]
    if reserves:
        cmd += ["--reserves", ",".join(reserves)]
    if refresh:
        cmd.append("--force")
    path.parent.mkdir(parents=True, exist_ok=True)
    log.info("fetch_mining_data: запуск %s --anchor '%s' --radius %g (refresh=%s, only_system=%s)",
             script.name, anchor, radius_ly, refresh, only_system)
    try:
        proc = _run_tracked(cmd, timeout_s)
    except subprocess.TimeoutExpired:
        return {"status": "error", "data": None,
                "detail": "таймаут загрузки сканов колец (%g с)" % timeout_s}
    except (SyncInterpreterMissing, FileNotFoundError, OSError) as exc:
        # Follow-up R3-1 (этап 05): атрибуция сбоя запуска подпроцесса
        if isinstance(exc, (SyncInterpreterMissing, FileNotFoundError)):
            detail = PYTHON_NOT_FOUND_DETAIL
        else:
            detail = "fetch_mining_data: ошибка запуска подпроцесса: %s" % exc
        log.error("fetch_mining_data: %s", detail)
        return {"status": "error", "data": None, "detail": detail}
    out_s, err_s = proc.stdout or "", proc.stderr or ""
    if proc.returncode != 0:
        detail = _tail(out_s + "\n" + err_s)
        log.error("fetch_mining_data: rc=%d — %s", proc.returncode, detail[-300:])
        return {"status": "error", "data": None, "detail": detail}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"status": "error", "data": None,
                "detail": "кэш сканов колец не прочитан после прогона: %s" % exc}
    rmeta = raw.get("meta") or {}
    fetched_at = rmeta.get("generated_at") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    coords = rmeta.get("anchor_coords") or {}
    try:
        cache_db.upsert_mining_objects(db_path, raw.get("sites") or [], fetched_at)
        cache_db.upsert_mining_scan(db_path, anchor, coords, radius_ly, only_system,
                                   mineral, ring_type, reserves, fetched_at)
        # Ответ приложению формируется чтением ИЗ объектной таблицы БД:
        sites = cache_db.query_mining_rings(
            db_path, anchor, coords.get("x"), coords.get("y"), coords.get("z"),
            radius_ly, only_system=only_system, mineral=mineral,
            ring_type=ring_type, reserves=reserves)
    except Exception as exc:  # noqa: BLE001
        log.exception("local_cache.db: запись/чтение объектного кэша добычи: %s", exc)
        return {"status": "error", "data": None,
                "detail": "ошибка сохранения базы добычи в local_cache.db: %s" % exc}
    data = {"meta": dict(rmeta, sites_in_db=len(sites),
                         generated_at=fetched_at, from_db_cache=True,
                         candidates_rings=len(sites), only_system=bool(only_system)),
            "sites": sites}
    log.info("fetch_mining_data: объектный кэш БД обновлён — %d объектов колец прочитано из БД", len(sites))
    # Вердикт 05 §1.3/§2.2: единый алгоритм разбора маркера (К2-К7); статус
    # из маркера проходит насквозь (cache_hit НЕ приводить к ok)
    status, cause = _parse_result_status(out_s, MINING_SCRIPT)
    if cause is not None:
        _log_marker_break("fetch_mining_data", log, out_s, cause)
    detail = _tail(out_s + "\n" + err_s)
    if cause is not None:
        detail = _with_cause(cause, detail)
    return {"status": status, "data": data, "detail": detail}


EQUIP_SCRIPT = "fetch_equipment.py"
EQUIP_TIMEOUT_S = 900


def fetch_equipment_data(anchor: str, radius_ly: float = 20.0,
                         only_system: bool = False, refresh: bool = False,
                         timeout_s: float = EQUIP_TIMEOUT_S,
                         max_pages: int = 25) -> dict:
    """Наличие кораблей и модулей на станциях -> объектные таблицы local_cache.db
    (`equip_stations`, `equip_modules`, `equip_ships`, `equip_area_scans`).

    Сеть — только в подпроцессе tools/sync/fetch_equipment.py. При refresh=False
    сначала проверяется свежий (<24 ч по времени скачивания) охват того же типа
    (сфера с radius >= запрошенного или система-якорь при only_system=True) —
    если найден, подпроцесс НЕ запускается, ответ читается из БД (status='cache_hit').
    Дальше поиск по БД выполняется equipment_engine без сети."""
    log = _logger("equipment")
    anchor = str(anchor or "").strip()
    radius_ly = float(radius_ly)
    db_path = local_cache_db_path()
    if not anchor:
        return {"status": "error", "data": None, "detail": "не указана система-якорь"}
    if not refresh:
        scan = cache_db.find_fresh_equipment_scan(
            db_path, anchor, radius_ly, only_system,
            ttl_s=equipment_engine.EQUIP_CACHE_TTL_S)
        if scan is not None:
            meta = {"anchor": anchor, "anchor_exact": scan["anchor_name"],
                    "anchor_coords": {"x": scan["x"], "y": scan["y"], "z": scan["z"]},
                    "radius_ly": radius_ly, "only_system": bool(only_system),
                    "generated_at": scan["fetched_at"], "from_db_cache": True,
                    "attribution": "Наличие на станциях: Spansh / локальные файлы игры (local_cache.db)"}
            log.info("fetch_equipment_data: охват в local_cache.db свежий (%s, r=%g, only_sys=%s) — без сети",
                     anchor, radius_ly, only_system)
            return {"status": "cache_hit",
                    "data": {"meta": meta, "db_stats": cache_db.equip_stats(db_path)},
                    "detail": "наличие из локальной БД local_cache.db (без сети)"}

    key_hash = hashlib.sha1(
        ("%s|%g|%s" % (anchor.lower(), radius_ly, bool(only_system))).encode("utf-8")
    ).hexdigest()[:12]
    out_path = region_cache_dir().parent / "equip" / ("equip_%s.json" % key_hash)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    script = SYNC_DIR / EQUIP_SCRIPT
    cmd = [python_executable(), str(script), "--anchor", anchor,
           "--radius", "%g" % radius_ly, "--pages", str(max(1, int(max_pages))),
           "--out", str(out_path)]
    if only_system:
        cmd.append("--only-system")
    if refresh:
        cmd.append("--force")
    log.info("fetch_equipment_data: запуск %s --anchor '%s' --radius %g (only_sys=%s, refresh=%s)",
             script.name, anchor, radius_ly, only_system, refresh)
    try:
        proc = _run_tracked(cmd, timeout_s)
    except subprocess.TimeoutExpired:
        return {"status": "error", "data": None,
                "detail": "таймаут загрузки наличия станций (%g с)" % timeout_s}
    except (SyncInterpreterMissing, FileNotFoundError, OSError) as exc:
        # Follow-up R3-1 (этап 05): атрибуция сбоя запуска подпроцесса
        if isinstance(exc, (SyncInterpreterMissing, FileNotFoundError)):
            detail = PYTHON_NOT_FOUND_DETAIL
        else:
            detail = "fetch_equipment_data: ошибка запуска подпроцесса: %s" % exc
        log.error("fetch_equipment_data: %s", detail)
        return {"status": "error", "data": None, "detail": detail}
    out_s, err_s = proc.stdout or "", proc.stderr or ""
    if proc.returncode != 0:
        return {"status": "error", "data": None,
                "detail": _tail(out_s + "\n" + err_s)}
    try:
        raw = json.loads(out_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"status": "error", "data": None,
                "detail": "JSON наличия станций не прочитан после прогона: %s" % exc}
    rmeta = raw.get("meta") or {}
    fetched_at = rmeta.get("generated_at") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    coords = rmeta.get("anchor_coords") or {}
    try:
        counts = cache_db.upsert_equipment_stations(
            db_path, raw.get("stations") or [], fetched_at=fetched_at, source="spansh")
        cache_db.upsert_equipment_scan(db_path, anchor, coords, radius_ly, only_system,
                                       fetched_at=fetched_at)
    except Exception as exc:  # noqa: BLE001
        log.exception("local_cache.db: запись наличия станций: %s", exc)
        return {"status": "error", "data": None,
                "detail": "ошибка сохранения наличия в local_cache.db: %s" % exc}
    # Вердикт 05 §1.3/§2.2: единый алгоритм разбора маркера (К2-К7); статус
    # из маркера проходит насквозь — принудительное приведение к ok УДАЛЕНО
    status, cause = _parse_result_status(out_s, EQUIP_SCRIPT)
    if cause is not None:
        _log_marker_break("fetch_equipment_data", log, out_s, cause)
    meta = dict(rmeta, from_db_cache=True, generated_at=fetched_at,
                stations_saved=counts["stations"], modules_saved=counts["modules"],
                ships_saved=counts["ships"], pages_fetched=rmeta.get("pages_fetched"))
    db_stats = cache_db.equip_stats(db_path)
    log.info("fetch_equipment_data: сохранено %d станций (%d модулей, %d кораблей) в local_cache.db",
             counts["stations"], counts["modules"], counts["ships"])
    detail = _tail(out_s + "\n" + err_s)
    if cause is not None:
        detail = _with_cause(cause, detail)
    return {"status": status, "data": {"meta": meta, "db_stats": db_stats},
            "detail": detail}


def import_local_equipment_files(catalog: dict, journal_dir=None) -> dict:
    """Офлайн-импорт Outfitting.json / Shipyard.json в local_cache.db с реальными
    ценами BuyPrice/ShipPrice. У каждого файла своё время `timestamp` — оно
    сохраняется в outfitting_updated_at / shipyard_updated_at, а время записи
    в нашу БД (source_synced_at) ставится текущим."""
    built = equipment_engine.build_local_import_stations(
        journal_dir=journal_dir, catalog=catalog)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    counts = {"stations": 0, "modules": 0, "ships": 0}
    if built.get("stations"):
        counts = cache_db.upsert_equipment_stations(
            local_cache_db_path(), built["stations"], fetched_at=ts, source="game_files")
    log = _logger("equipment")
    log.info("import_local_equipment_files: %s (issues=%d)", built.get("summary"), len(built.get("issues") or []))
    return {"status": "ok" if built.get("stations") else "partial",
            "counts": counts, "summary": built.get("summary") or [],
            "issues": built.get("issues") or []}


def stations_from_region_caches(system_name: str,
                                economy_dir: Path | None = None) -> list[dict]:
    """Станции системы из локальной SQLite-БД local_cache.db (region_cache).

    Данные синхронизируются из JSON-файлов обмена sync-скрипта в local_cache.db;
    списки systems читаются ИЗ БД (параметр economy_dir — явное чтение из папки,
    используется в тестах). Возвращает [{"id", "name", "body_name"}] с дедупом
    по имени (регистронезависимо). Индекс кэшируется по лёгкой сигнатуре
    (cache_key, mtime_ns), чтобы textEdited не парсил большие payload.
    """
    name = (system_name or "").strip().lower()
    if not name:
        return []
    try:
        from_db = economy_dir is None
        if economy_dir is not None:
            dirs = [Path(economy_dir)]
            files = sorted(dirs[0].glob("region_*.json"))
        else:
            # пользовательский каталог + старый проектный (дедуп файлов по имени,
            # приоритет пользовательского каталога)
            dirs = []
            by_name = {}
            for d in (Path(ROOT) / "data" / "economy", region_cache_dir()):
                if d.is_dir():
                    for f in d.glob("region_*.json"):
                        by_name[f.name] = f
            files = [by_name[k] for k in sorted(by_name)]
        if from_db:
            sig = tuple(cache_db.sync_region_files(local_cache_db_path(), files))
        else:
            sig = tuple((f.name, f.stat().st_mtime_ns, f.stat().st_size)
                        for f in files)
    except OSError:
        return []
    key = (from_db, tuple(str(p) for p in dirs), sig)
    if _REGION_STATIONS_CACHE.get("sig") != key:
        by_sys: dict[str, dict[str, dict]] = {}
        if from_db:
            sources = cache_db.region_systems_by_keys(
                local_cache_db_path(), [s[0] for s in sig])
        else:
            sources = []
            for f in files:
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                sources.append(data.get("systems") or [])
        for sys_list in sources:
            for sysrec in sys_list:
                if not isinstance(sysrec, dict):
                    continue
                sname = str(sysrec.get("name") or "").strip().lower()
                if not sname:
                    continue
                slot = by_sys.setdefault(sname, {})
                for st in sysrec.get("stations") or []:
                    if not isinstance(st, dict):
                        continue
                    st_name = str(st.get("name") or "").strip()
                    if not st_name or st_name.lower() in slot:
                        continue
                    sid = st.get("id")
                    slot[st_name.lower()] = {
                        "id": sid if isinstance(sid, int) else None,
                        "name": st_name,
                        "body_name": st.get("body_name"),
                    }
        _REGION_STATIONS_CACHE.clear()
        _REGION_STATIONS_CACHE.update({"sig": key, "by_sys": by_sys})
    return list((_REGION_STATIONS_CACHE["by_sys"].get(name) or {}).values())


def _read_region_cache_file(path: Path) -> dict | None:
    """Полное чтение снимка region-кэша через local_cache.db (единый путь
    чтения; при сбое БД — None с warning)."""
    try:
        return cache_db.load_region(local_cache_db_path(), path.name, path)
    except Exception as exc:  # noqa: BLE001
        log.warning("local_cache.db: чтение кэша региона %s: %s", path.name, exc)
        return None


def _load_anchor_import_fallback(anchor: str, radius_ly: float) -> dict | None:
    """DEF-017 (вердикт 04, волна W1-E): fallback ЧТЕНИЯ anchor-кэша — когда
    r-ключ региона ОТСУТСТВУЕТ, источником поиска становится only-anchor кэш
    системы region_<slug>_anchor.json («Рынок из игры» — market_import.py;
    либо синк региона --only-anchor). Возвращает КОПИЮ с явным маркером
    meta["fallback_source"]="anchor_import": все читатели единой точки (TTL-
    шлюз, offline-воркер, покрытие, резолв цепочек, refresh) видят импорт
    как отдельный источник, а не как радиус-кэш. Контракт ключей r/anchor
    сохраняется: маркер обязателен, подменить r-ключ импорт не может.
    None — anchor-файла нет/битый/чужой."""
    apath = region_cache_path(anchor, radius_ly, only_anchor=True)
    cache = _read_region_cache_file(apath)
    if cache is None:
        return None
    meta = cache.get("meta") or {}
    if meta.get("anchor") != anchor or not meta.get("only_anchor"):
        return None
    out = dict(cache)
    meta = dict(meta)
    meta["fallback_source"] = "anchor_import"
    out["meta"] = meta
    return out


def _market_snapshot_ts(rec) -> datetime | None:
    """Метка снимка рынка станции: data_date, иначе market_update_time.
    В старых записях обеих меток может не быть — тогда None."""
    if not isinstance(rec, dict):
        return None
    return _parse_iso(rec.get("data_date")) \
        or _parse_iso(rec.get("market_update_time"))


def _load_game_market_for_anchor(anchor: str,
                                 radius_ly: float) -> dict | None:
    """DEF-025-B: anchor-кэш импорта рынка из игры для слияния с r-кэшем.
    Гейт дешёвый (только meta через region_cache_head): пока «Рынок из игры»
    не использовался, payload anchor-ключа не читается."""
    if region_cache_head(anchor, radius_ly, only_anchor=True) is None \
            and not region_cache_path(anchor, radius_ly,
                                      only_anchor=True).is_file():
        return None
    return _load_anchor_import_fallback(anchor, radius_ly)


def _merge_game_market_into_region(cache: dict, imp: dict) -> dict | None:
    """DEF-025-B (волна WM2-C): приоритет более свежего игрового рынка в
    r-кэше региона.

    Возвращает КОПИЮ r-кэша, у станций якорной системы которого рынок заменён
    на снимок импорта рынка из игры, если тот СВЕЖЕЕ рынка этой станции.

    Сопоставление — строго по паре «имя системы + имя станции» (регистр и
    крайние пробелы не значимы): у импортированной записи MarketID отсутствует,
    `app/market_import.py:125-126` даёт id=0, поэтому по id сравнивать нельзя.
    Заменяются ТОЛЬКО данные рынка (commodities, data_date,
    market_update_time, source); identity-поля станции из r-кэша сохраняются
    (id, type, landing_pads, distance_to_arrival_ls, body_name,
    prohibited_commodities) — импорт рынка палы и координаты не затирает.
    Станции других систем и станции, отсутствующие в импорте, не трогаются;
    станции, которых в r-кэше нет, не добавляются (координат и пал из r-кэша
    у них нет). meta не меняется: свежесть r-ключа (TTL) остаётся свежестью
    r-ключа, а источник каждой станции виден по её source/data_date.

    Метка снимка — data_date, иначе market_update_time; если у станции r-кэша
    меток нет вовсе, а у импорта есть, берётся импорт (единственный
    датированный снимок). None — заменять нечего."""
    if not isinstance(cache, dict) or not isinstance(imp, dict):
        return None
    imp_sys = next((s for s in imp.get("systems") or []
                    if isinstance(s, dict)
                    and str(s.get("name") or "").strip()), None)
    if imp_sys is None:
        return None
    imp_by_name = {}
    for st in imp_sys.get("stations") or []:
        if isinstance(st, dict):
            key = str(st.get("name") or "").strip().lower()
            if key:
                imp_by_name[key] = st
    if not imp_by_name:
        return None
    imp_sys_key = str(imp_sys.get("name") or "").strip().lower()

    systems = cache.get("systems")
    if not isinstance(systems, list):
        return None
    out_systems, replaced = [], 0
    for sysrec in systems:
        if not isinstance(sysrec, dict) \
                or str(sysrec.get("name") or "").strip().lower() != imp_sys_key \
                or not isinstance(sysrec.get("stations"), list):
            out_systems.append(sysrec)
            continue
        new_stations, touched = [], False
        for st in sysrec["stations"]:
            imp_st = imp_by_name.get(str(st.get("name") or "").strip().lower()) \
                if isinstance(st, dict) else None
            imp_ts = _market_snapshot_ts(imp_st)
            if imp_st is None or imp_ts is None:
                new_stations.append(st)
                continue
            r_ts = _market_snapshot_ts(st)
            if r_ts is not None and imp_ts <= r_ts:
                new_stations.append(st)   # r-кэш свежее — он и побеждает
                continue
            merged = dict(st)
            merged["commodities"] = imp_st.get("commodities") or []
            merged["data_date"] = imp_st.get("data_date")
            merged["market_update_time"] = imp_st.get("market_update_time")
            merged["source"] = imp_st.get("source") or st.get("source")
            new_stations.append(merged)
            replaced += 1
            touched = True
        if not touched:
            out_systems.append(sysrec)
            continue
        new_sysrec = dict(sysrec)
        new_sysrec["stations"] = new_stations
        out_systems.append(new_sysrec)
    if not replaced:
        return None
    _logger("region").info(
        "DEF-025-B: рынок %s станции(й) '%s' взят из импорта рынка из игры "
        "(снимок свежее r-кэша)", replaced, imp_sys.get("name"))
    out = dict(cache)
    out["systems"] = out_systems
    return out


def load_region_cache_any(anchor: str, radius_ly: float,
                         only_anchor: bool = False) -> dict | None:
    """Кэш региона того же якоря/радиуса (или only_anchor-кэш якоря, для
    которого радиус не важен) ЛЮБОГО возраста; None — файла нет/битый/чужой.

    DEF-017 (вердикт 04): при only_anchor=False и ОТСУТСТВУЮЩЕМ r-ключе
    region_<slug>_<radius>.json источником становится anchor-кэш системы с
    маркером meta["fallback_source"]="anchor_import" — ЕДИНАЯ точка чтения
    для всех потребителей. Существующий r-ключ (даже чужой/битый) fallback
    НЕ подменяет — расхождение ключа называет UI.

    DEF-025-B (волна WM2-C): при существующем r-ключе и импорте рынка из игры
    станции якорной системы отдаются по более свежему снимку — r-кэш или
    импорт, сравнение по паре «имя системы + имя станции» (_merge_game_market_
    into_region); палы и identity станции остаются из r-кэша."""
    path = region_cache_path(anchor, radius_ly, only_anchor=only_anchor)
    cache = _read_region_cache_file(path)
    if cache is None and not only_anchor and not path.is_file():
        cache = _load_anchor_import_fallback(anchor, radius_ly)
        if cache is not None:
            return cache    # валидация anchor/only_anchor выполнена внутри
    if cache is None:
        return None
    meta = cache.get("meta") or {}
    if meta.get("anchor") != anchor:
        return None
    if only_anchor:
        if not meta.get("only_anchor"):
            return None
    elif meta.get("only_anchor") or float(meta.get("radius_ly", -1)) != float(radius_ly):
        return None
    if not only_anchor:
        # DEF-025-B: единая точка чтения отдаёт более свежий рынок станции —
        # r-кэш региона либо импорт рынка из игры (пара «имя + система»)
        imp = _load_game_market_for_anchor(anchor, radius_ly)
        if imp is not None:
            merged = _merge_game_market_into_region(cache, imp)
            if merged is not None:
                return merged
    return cache


def load_region_cache(anchor: str, radius_ly: float,
                      now: datetime | None = None,
                      only_anchor: bool = False) -> dict | None:
    """Свежий TTL-кэш региона того же якоря/режима/радиуса; None — нужен
    прогон fetch_region (кэша нет / устарел / битый / другой параметр)."""
    cache = load_region_cache_any(anchor, radius_ly, only_anchor=only_anchor)
    if cache is None:
        return None
    generated = _parse_iso((cache.get("meta") or {}).get("generated_at"))
    if generated is None:
        return None
    now = now or _utcnow()
    age_s = (now - generated).total_seconds()
    if age_s < 0 or age_s >= REGION_TTL_S:
        return None
    return cache


def region_cache_age_hours(anchor: str, radius_ly: float,
                           only_anchor: bool = False) -> float | None:
    """Возраст снимка регионального кэша (по meta.generated_at) в часах; None —
    кэша региона ещё нет. Это и есть свежесть данных после синка региона."""
    head = region_cache_head(anchor, radius_ly, only_anchor=only_anchor)
    if head is None:
        return None
    ts = _parse_iso(head.get("generated_at"))
    if ts is None:
        return None
    return max(0.0, (_utcnow() - ts).total_seconds() / 3600.0)


def region_cache_head(anchor: str, radius_ly: float,
                      only_anchor: bool = False) -> dict | None:
    """ЛЁГКОЕ чтение meta кэша региона из SQLite local_cache.db (колонка
    meta_json — без чтения и парсинга payload_json десятков МБ). При первом
    обращении или изменении JSON-файла mtime-синхронизация переносит meta в БД.
    Возвращает anchor, radius_ly, generated_at, systems_total; None — записи нет."""
    path = region_cache_path(anchor, radius_ly, only_anchor=only_anchor)
    try:
        meta = cache_db.load_region_meta(local_cache_db_path(), path.name, path)
    except Exception as exc:  # noqa: BLE001
        log.warning("local_cache.db: чтение meta региона %s: %s", path.name, exc)
        meta = None
    if meta is None:
        return None
    total = meta.get("systems_total")
    return {"anchor": meta.get("anchor"),
            "radius_ly": meta.get("radius_ly"),
            "generated_at": meta.get("generated_at"),
            "systems_total": int(total) if isinstance(total, (int, float))
            else None}


def region_cache_fresh(anchor: str, radius_ly: float,
                       now: datetime | None = None) -> bool:
    """Лёгкая проверка свежести кэша (BD-4): голова файла (region_cache_head),
    БЕЗ полного парсинга. Те же условия, что у load_region_cache: якорь/радиус
    совпадают + generated_at в пределах REGION_TTL_S. False — кэша нет,
    он устарел или голова не разобрана."""
    head = region_cache_head(anchor, radius_ly)
    if head is None:
        return False
    if head["anchor"] != anchor:
        return False
    if head["radius_ly"] is None \
            or float(head["radius_ly"]) != float(radius_ly):
        return False
    generated = _parse_iso(head["generated_at"])
    if generated is None:
        return False
    now = now or _utcnow()
    age_s = (now - generated).total_seconds()
    return 0 <= age_s < REGION_TTL_S


def estimate_region_load(anchor: str, radius_ly: float) -> tuple[int, float]:
    """(оценка числа систем, оценка секунд) — для диалога подтверждения Q4b.

    Источник числа систем: meta.stats.systems_total ЛЮБОГО существующего кэша
    этого якоря/радиуса (даже устаревшего — порядок тот же); чтение ЛЁГКОЕ
    (region_cache_head — голова файла, полный JSON не парсится, BD-4);
    кэша нет — плотностная оценка N(r) = 177 * (r/25)^3 (спека Q4)."""
    n = None
    head = region_cache_head(anchor, radius_ly)
    if head is not None and head["systems_total"]:
        n = head["systems_total"]
    if n is None:
        n = int(round(REGION_DENSITY_REF_N
                      * (radius_ly / REGION_DENSITY_REF_R_LY) ** 3))
    return n, n * REGION_SEC_PER_SYSTEM


# ------------------------------------------------- зонд покрытия (§6.3, night-18)
# Сеть — ТОЛЬКО в подпроцессе tools/sync/fetch_region.py --sphere-only
# (принцип offline-first модуля). Ответ кэшируется на минуту — EDSM не
# долбится при каждом клике по якорю/кнопке поиска.

SPHERE_PROBE_TIMEOUT_S = 120.0   # один sphere-запрос с backoff (подпроцесс)
SPHERE_CACHE_TTL_S = 60.0        # кэш sphere-ответа (спека §6.3: «на минуту»)
_SPHERE_CACHE: dict = {}         # (anchor, radius) -> (monotonic, entries|[])


def _default_runner(cmd, timeout):
    proc = _run_tracked(cmd, timeout)
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def sphere_systems(anchor: str, radius_ly: float, runner=None, mono=None):
    """Список систем радиуса (EDSM sphere-systems) — ОДИН запрос через
    подпроцесс fetch_region.py --sphere-only. Кэш ответа SPHERE_CACHE_TTL_S
    (60 с). None — сбой зонда (сеть/rc/парсинг/пустой якорь); вызывающая
    сторона обязана пережить сбой (поиск не блокируется)."""
    anchor = (anchor or "").strip()
    if not anchor:
        return None
    radius_ly = float(radius_ly)
    key = (anchor, radius_ly)
    mono = mono or time.monotonic
    hit = _SPHERE_CACHE.get(key)
    if hit is not None and mono() - hit[0] < SPHERE_CACHE_TTL_S:
        return hit[1]
    cmd = [python_executable(), str(SYNC_DIR / REGION_SCRIPT),
           "--anchor", anchor, "--radius-ly", "%g" % radius_ly,
           "--sphere-only"]
    if runner is None:
        runner = _default_runner
    log = _logger("region")
    try:
        rc, out, err = runner(cmd, SPHERE_PROBE_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001 — таймаут/ОС: зонд не фатален
        log.warning("sphere_systems: сбой подпроцесса: %s", exc)
        return None
    if rc != 0:
        log.warning("sphere_systems: rc=%d (%s)", rc, (err or "").strip()[:200])
        return None
    try:
        entries = json.loads(out)
    except (json.JSONDecodeError, TypeError):
        log.warning("sphere_systems: stdout не разобран как JSON")
        return None
    if not isinstance(entries, list):
        log.warning("sphere_systems: ответ не список (%s)",
                    type(entries).__name__)
        return None
    _SPHERE_CACHE[key] = (mono(), entries)
    return entries


def coverage_summary(sphere_entries, ed_ages=None, region_cache=None,
                     now=None, fresh_h=None, stale_h=None):
    """Офлайн-сверка покрытия радиуса (спека interstellar §6.3) — ЧИСТАЯ
    тестируемая функция: список систем радиуса (sphere) × канон ed.db ×
    кэш региона -> {"total", "fresh", "aged", "stale", "missing"}.

    Иерархия источников: системы ed.db — КАНОН (возраст по data_date);
    системы вне ed.db — по кэшу региона (per-system fetched_at; при его
    отсутствии — cache-level generated_at, обратная совместимость).
    Пороги по умолчанию — trade_engine FRESH_LIMIT_H/STALE_LIMIT_H
    (единый источник age-порогов: fresh <6 ч, aged 6–24 ч, stale >24 ч)."""
    from app.trade_engine import FRESH_LIMIT_H, STALE_LIMIT_H
    fresh_h = FRESH_LIMIT_H if fresh_h is None else float(fresh_h)
    stale_h = STALE_LIMIT_H if stale_h is None else float(stale_h)
    now = now or _utcnow()
    ed = {str(k).lower(): v for k, v in (ed_ages or {}).items()}
    gen = None
    cache_sys = {}
    if isinstance(region_cache, dict):
        gen = _parse_iso((region_cache.get("meta") or {}).get("generated_at"))
        for rec in region_cache.get("systems") or []:
            if isinstance(rec, dict) and rec.get("name"):
                cache_sys[str(rec["name"]).lower()] = rec
    counts = {"fresh": 0, "aged": 0, "stale": 0, "missing": 0}
    total = 0
    for entry in sphere_entries or []:
        name = entry.get("name") if isinstance(entry, dict) else entry
        if not name:
            continue
        total += 1
        key = str(name).lower()
        dt = _parse_iso(str(ed[key])) if ed.get(key) else None
        if dt is None and key in cache_sys:
            rec = cache_sys[key]
            dt = _parse_iso(rec.get("fetched_at")) or gen
        if dt is None:
            counts["missing"] += 1
            continue
        age_h = (now - dt).total_seconds() / 3600.0
        if age_h < fresh_h:
            counts["fresh"] += 1     # вкл. отрицательный возраст (часы)
        elif age_h <= stale_h:
            counts["aged"] += 1
        else:
            counts["stale"] += 1
    counts["total"] = total
    return counts


def region_fresh_systems_count(cache: dict | None,
                               now: datetime | None = None) -> tuple[int, int]:
    """(fresh, total) — per-system свежесть кэша региона (спека §6.4 п. «г»:
    «X из N систем свежи» в блоке «От текущей точки»). Вектор возраста —
    fetched_at системы; при его отсутствии (старый кэш) — generated_at кэша."""
    now = now or _utcnow()
    if not isinstance(cache, dict):
        return 0, 0
    gen = _parse_iso((cache.get("meta") or {}).get("generated_at"))
    systems = [s for s in (cache.get("systems") or []) if isinstance(s, dict)]
    fresh = 0
    for rec in systems:
        dt = _parse_iso(rec.get("fetched_at")) or gen
        if dt is None:
            continue
        age_s = (now - dt).total_seconds()
        if 0 <= age_s < REGION_TTL_S:
            fresh += 1
    return fresh, len(systems)


def prune_region_caches(keep: int = REGION_CACHE_KEEP,
                        protect: Path | None = None) -> int:
    """Удаление СТАРЫХ кэшей региона (решение ГА 2026-12-27): в data/economy
    остаются НОВЕЙШИЕ `keep` файлов region_*.json по mtime. protect — путь
    только что записанного кэша: НЕ удаляется никогда (даже при аномалии
    часов, когда его mtime не попал в топ-keep). Вызывается из
    fetch_region_data после успешного прогона (кэш уже записан на диск).
    Возвращает число удалённых файлов."""
    eco_dir = region_cache_dir()
    log = _logger("region")
    try:
        files = list(eco_dir.glob("region_*.json"))
    except OSError:
        return 0

    def _mtime(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0

    files.sort(key=_mtime, reverse=True)
    keep_names = {p.name for p in files[:keep]}
    if protect is not None and protect.name not in keep_names:
        keep_names.add(protect.name)   # только что записанный не удаляем
    removed = 0
    removed_names = []
    for p in files:
        if p.name in keep_names:
            continue
        try:
            p.unlink()
            removed += 1
            removed_names.append(p.name)
            log.info("prune_region_caches: удалён старый кэш %s (хранится "
                     "новейшие %d)", p.name, keep)
        except OSError as exc:
            log.warning("prune_region_caches: %s не удалён (%s)", p.name, exc)
    if removed_names:
        try:
            cache_db.delete_regions(local_cache_db_path(), removed_names)
        except Exception as exc:  # noqa: BLE001
            log.warning("prune_region_caches: очистка local_cache.db: %s", exc)
    return removed


def fetch_region_data(anchor: str, radius_ly: float,
                      timeout_s: float = REGION_TIMEOUT_S,
                      only_anchor: bool = False,
                      refresh: bool = False,
                      force: bool = False) -> dict:
    """Гарантирует актуальный кэш региона «от текущей точки» и возвращает его.

    {"status": "ok"|"cache_hit"|"partial"|"error", "cache": dict|None,
     "detail": str, "duration_s": float}.
    Свежий кэш (TTL 6 ч, тот же якорь/радиус) — БЕЗ сети ("cache_hit");
    иначе подпроцесс fetch_region.py --anchor --radius-ly (таймаут
    REGION_TIMEOUT_S=10800 с: прогон r=100 ly занимает ~2.5 ч) и чтение
    кэша с диска. rc=2 подпроцесса — "partial" (кэш частичный, но пригоден);
    rc=0 — "ok". UI-слой дёргает ТОЛЬКО из QThreadPool/QRunnable."""
    log = _logger("region")
    t0 = time.monotonic()
    anchor = (anchor or "").strip()
    if not anchor:
        return {"status": "error", "cache": None, "duration_s": 0.0,
                "detail": "якорная система не задана"}
    if not refresh and not force:
        cached = load_region_cache(anchor, radius_ly, only_anchor=only_anchor)
        if cached is not None:
            # DEF-017: источник виден по маркеру fallback — честный detail
            # называет импорт рынка из игры и его ключ (не «синхронизация
            # Spansh»; вердикт 04 §6.6, требование D3)
            if (cached.get("meta") or {}).get("fallback_source") == "anchor_import":
                anchor_key = region_cache_path(anchor, radius_ly,
                                               only_anchor=True).name
                # Корень D-6 (QA-раунд 2027-01-01) + T-1 (волна W6-A):
                # detail называет ИСТИННОЕ происхождение — ЕДИНЫЙ текст с
                # оконной строкой «Источник:» через
                # region_cache_origin_phrase; «импорт рынка из игры»
                # печатается ТОЛЬКО для game_import (принцип D-6), а
                # mixed/unknown/неизвестное значение — честная формулировка
                # (защита от fall-through).
                phrase = region_cache_origin_phrase(
                    region_cache_market_origin(cached))
                log.info("fetch_region_data: r-ключ региона '%s' r=%g "
                         "отсутствует — источник %s, без сети",
                         anchor, radius_ly, phrase)
                return {"status": "cache_hit", "cache": cached,
                        "duration_s": 0.0,
                        "detail": "%s: ключ %s" % (phrase, anchor_key)}
            log.info("fetch_region_data: кэш региона '%s' r=%g свежий — без сети",
                     anchor, radius_ly)
            return {"status": "cache_hit", "cache": cached, "duration_s": 0.0,
                    "detail": "кэш региона свежий (срок жизни — 6 ч)"}
    script = SYNC_DIR / REGION_SCRIPT
    cmd = [python_executable(), str(script), "--anchor", anchor,
           "--radius-ly", "%g" % float(radius_ly)]
    if only_anchor:
        cmd.append("--only-anchor")
    if force:
        cmd.append("--force")
    elif refresh:
        cmd.append("--refresh")
    log.info("fetch_region_data: запуск %s --anchor '%s' --radius-ly %g "
             "(timeout=%g с)", script.name, anchor, radius_ly, timeout_s)
    try:
        proc = _run_tracked(cmd, timeout_s)
        rc, out, err = proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired:
        rc, out, err = -1, "", "fetch_region_data: таймаут %g с" % timeout_s
    except (SyncInterpreterMissing, FileNotFoundError, OSError) as exc:
        # Follow-up R3-1 (этап 05): атрибуция сбоя запуска подпроцесса —
        # rc=-1 с detail уходит в ветку «rc not in (0, 2)» (status='error')
        if isinstance(exc, (SyncInterpreterMissing, FileNotFoundError)):
            rc, out, err = -1, "", PYTHON_NOT_FOUND_DETAIL
        else:
            rc, out, err = -1, "", ("fetch_region_data: ошибка запуска "
                                    "подпроцесса: %s" % exc)
        log.error("fetch_region_data: %s", err)
    for line in (out or "").splitlines():
        log.info("[stdout:region] %s", line)
    for line in (err or "").splitlines():
        log.error("[stderr:region] %s", line)
    duration = time.monotonic() - t0
    detail = _tail((out or "") + "\n" + (err or ""))
    if rc not in (0, 2):
        log.error("fetch_region_data: rc=%d — регион не загружен", rc)
        return {"status": "error", "cache": None, "duration_s": duration,
                "detail": detail or "подпроцесс завершился с rc=%d" % rc}
    cache = load_region_cache(anchor, radius_ly, only_anchor=only_anchor)
    if cache is None:
        return {"status": "error", "cache": None, "duration_s": duration,
                "detail": detail or "кэш региона не найден после прогона"}
    status = "ok" if rc == 0 else "partial"
    # Решение ГА 2026-12-27: кэш записан — оставляем НОВЕЙШИЕ REGION_CACHE_KEEP
    # региональных кэшей (только что записанный защищён от удаления).
    try:
        prune_region_caches(
            protect=region_cache_path(anchor, radius_ly, only_anchor=only_anchor))
    except Exception:  # noqa: BLE001 — сбой prune не влияет на результат
        log.exception("prune_region_caches: ошибка")
    log.info("fetch_region_data: %s (%.1f с)", status, duration)
    return {"status": status, "cache": cache, "duration_s": duration,
            "detail": detail}


# ---------------------------------------------------------------- быстрый режим
# Этап 02, задача 2A (вердикт 01 §1.3): ЕДИНСТВЕННЫЙ сетевой путь быстрого
# режима — подпроцесс tools/sync/fetch_economy_fast.py (весь HTTP — в нём;
# из app/ прямых http-вызовов нет — приёмочный скан импортов, арбитраж A).
# Модуль потоков НЕ создаёт: UI-слой дёргает fetch_economy_fast() из
# QThreadPool/QRunnable (образец RegionWorker). Защита от двойного запуска —
# модульный флаг под.lock(); корректное завершение при закрытии окна ограничено
# таймаутом подпроцесса (полный terminate-путь aboutToQuit — задача 2B/window).

FAST_ECONOMY_SCRIPT = "fetch_economy_fast.py"
# [ОЦЕНКА] таймаут подпроцесса: вердикт §1.10 — типичный цикл 25–32 с, худший
# случай <= 50 с (кап loops 30 с + доверка ~20 с) + запас на старт интерпретатора
# и разбор JSON.
FAST_ECONOMY_TIMEOUT_S = 90.0
_FAST_ECONOMY_LOCK = threading.Lock()
_FAST_ECONOMY_RUNNING = False


def _fast_market_id(v):
    """Нормализация MarketID (ints vs strings — вердикт §1.2 п.1):
    int/digit-str/целый float -> положительный int; мусор/bool -> None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v if v > 0 else None
    if isinstance(v, float) and float(v).is_integer():
        return int(v) if int(v) > 0 else None
    if isinstance(v, str) and v.strip().isdigit():
        n = int(v.strip())
        return n if n > 0 else None
    return None


def fetch_economy_fast(near_market_id, within_ly: float = 25.0,
                       verify_count: int = 5,
                       requires_large_pad: bool = False,
                       verify_ids=None, economy_mode: str | None = None,
                       timeout_s: float = FAST_ECONOMY_TIMEOUT_S) -> dict:
    """Запускает tools/sync/fetch_economy_fast.py подпроцессом и возвращает
    структурированный результат без зависания GUI.

    {"status": "ok"|"partial"|"error"|"offline", "result": dict|None,
     "detail": str, "duration_s": float} — result — разобранный JSON-выход
    скрипта (loops-кандидаты + доверенные станции; схема — шапка скрипта и
    отчёт 02-task-2A-report.md).

    economy_mode == "offline" — 0 запусков подпроцессов при ЛЮБОМ состоянии
    кэша (инвариант 0 сети, вердикт §1.5; тест test_economy_modes_offline).
    Прочие режимы ('hybrid'/'sync_first'/None) — запуск разрешён; решение о
    ВЫЗове в быстрых режимах принимает UI-ветвление (задача 2B): в быстрых
    режимах этот метод НЕ запускает fetch_region.py (инвариант 2).

    Двойной запуск защищён модульным флагом (второй вызов -> status "error",
    подпроцесс не запускается). rc подпроцесса: 0 -> ok, 2 -> partial,
    прочее/таймаут -> error. UI-слой дёргает ТОЛЬКО из QThreadPool/QRunnable."""
    global _FAST_ECONOMY_RUNNING
    log = _logger("fast_economy")
    t0 = time.monotonic()
    mode = str(economy_mode or "").strip().lower()
    if mode == "offline":
        log.info("fetch_economy_fast: режим 'offline' — сеть не используется")
        return {"status": "offline", "result": None, "duration_s": 0.0,
                "detail": "режим экономики 'offline': сетевые запросы "
                          "не выполняются"}
    mid = _fast_market_id(near_market_id)
    if mid is None:
        return {"status": "error", "result": None, "duration_s": 0.0,
                "detail": "near_market_id не является корректным MarketID: "
                          "%r" % (near_market_id,)}
    with _FAST_ECONOMY_LOCK:
        if _FAST_ECONOMY_RUNNING:
            return {"status": "error", "result": None,
                    "duration_s": time.monotonic() - t0,
                    "detail": "быстрый запрос экономики уже идёт — дождитесь "
                              "завершения"}
        _FAST_ECONOMY_RUNNING = True
    try:
        cmd = [python_executable(), str(SYNC_DIR / FAST_ECONOMY_SCRIPT),
               "--near-market-id", str(mid),
               "--within", "%g" % float(within_ly),
               "--verify-count", "%d" % max(1, int(verify_count))]
        if requires_large_pad:
            cmd.append("--requires-large-pad")
        vids = [m for m in (_fast_market_id(v) for v in (verify_ids or []))
                if m is not None]
        if vids:
            cmd += ["--verify-ids", ",".join(str(v) for v in vids)]
        log.info("fetch_economy_fast: запуск %s market_id=%d within=%g "
                 "verify_count=%d (timeout=%g с)", FAST_ECONOMY_SCRIPT, mid,
                 float(within_ly), max(1, int(verify_count)), timeout_s)
        try:
            proc = _run_tracked(cmd, timeout_s)
            rc, out, err = (proc.returncode, proc.stdout or "",
                            proc.stderr or "")
        except subprocess.TimeoutExpired:
            rc, out, err = -1, "", "fetch_economy_fast: таймаут %g с" % timeout_s
        except OSError as exc:
            # R3-1 (вердикт этапа 05): интерпретатор не найден / подпроцесс
            # не запускается — атрибутируем в detail (раньше перехватывался
            # только TimeoutExpired)
            rc, out = -1, ""
            if isinstance(exc, (SyncInterpreterMissing, FileNotFoundError)):
                err = PYTHON_NOT_FOUND_DETAIL
            else:
                err = "fetch_economy_fast: ошибка запуска подпроцесса: %s" % exc
            log.error("fetch_economy_fast: %s", err)
    finally:
        with _FAST_ECONOMY_LOCK:
            _FAST_ECONOMY_RUNNING = False
    for line in (out or "").splitlines():
        log.info("[stdout:fast_economy] %s", line)
    for line in (err or "").splitlines():
        log.error("[stderr:fast_economy] %s", line)
    duration = time.monotonic() - t0
    detail = _tail((out or "") + "\n" + (err or ""))
    if rc not in (0, 2):
        log.error("fetch_economy_fast: rc=%d — быстрый режим не выполнен", rc)
        return {"status": "error", "result": None, "duration_s": duration,
                "detail": detail or "подпроцесс завершился с rc=%d" % rc}
    result = None
    try:
        parsed = json.loads(out or "")
        if isinstance(parsed, dict):
            result = parsed
    except ValueError:
        result = None
    if result is None:
        return {"status": "error", "result": None, "duration_s": duration,
                "detail": detail or "скрипт не вернул JSON-результат"}
    # Вердикт 05 §2.3 (симметрично К5): status ПРИСУТСТВУЕТ, но вне
    # {ok, partial, error} при rc∈{0,2} -> error с причиной (раньше молча
    # приводился по rc). Поле ОТСУТСТВУЕТ — прежний rc-маппинг (контракт
    # тестов test_fetch_economy_fast: JSON-результат без status-поля).
    raw_status = result.get("status", _STATUS_FIELD_MISSING)
    if raw_status is _STATUS_FIELD_MISSING:
        status = "ok" if rc == 0 else "partial"
        cause = None
    elif raw_status in ("ok", "partial", "error"):
        status = raw_status
        cause = None
    else:
        status = "error"
        cause = "неизвестный статус \"%s\" в JSON-результате" % (raw_status,)
    log.info("fetch_economy_fast: %s (%.1f с)", status, duration)
    detail_out = str(result.get("detail") or detail or "")
    if cause is not None:
        log.error("fetch_economy_fast: %s", cause)
        detail_out = _with_cause(cause, detail_out)
    return {"status": status, "result": result, "duration_s": duration,
            "detail": detail_out}


# --- Точечное обновление цен леги маршрута (волна 2B, N4-4/P1; арбитраж
# ГЧ п.1 — decision-log 2026-12-28). Сеть — ТОЛЬКО в подпроцессе
# tools/sync/fetch_route_prices.py (тот же принцип, что у fetch_economy_fast:
# из app/ прямых http-вызовов нет). Оркестрация слияния в region-кэш —
# app/refresh_service.py; fetch_region.py здесь НЕ запускается (инвариант 2).
# UI-слой дёргает fetch_route_prices() из QThreadPool/QRunnable; защита от
# двойного запуска — модульный флаг под.lock(); разблокировка в finally.

ROUTE_SCRIPT = "fetch_route_prices.py"
# [ОЦЕНКА] таймаут: худший случай — 10 MarketID × (запрос ~1.7 с + PAUSE_S 2 с
# + ретраи 3 с backoff 2/4/8) ≈ 10 × 13 с ≈ 130 с + старт интерпретатора и
# разбор JSON; 180 с — с запасом.
ROUTE_TIMEOUT_S = 180.0
ROUTE_MAX_MARKETS = 10     # кап — синхронно с fetch_route_prices.MAX_MARKETS
_ROUTE_REFRESH_LOCK = threading.Lock()
_ROUTE_REFRESH_RUNNING = False


def fetch_route_prices(market_ids, timeout_s: float = ROUTE_TIMEOUT_S,
                       economy_mode: str | None = None) -> dict:
    """Запускает tools/sync/fetch_route_prices.py подпроцессом (точечное
    обновление цен рынков маршрута, волна 2B/N4-4).

    {"status": "ok"|"partial"|"error"|"offline", "result": dict|None,
     "detail": str, "duration_s": float} — result — разобранный JSON-выход
    скрипта {"status","detail","markets":{...},"errors","meta"} (схема — шапка
    fetch_route_prices.py); слияние в region-кэш делает app/refresh_service.py.

    economy_mode == "offline" — 0 запусков подпроцессов (инвариант 0 сети).
    Двойной запуск защищён модульным флагом (второй вызов -> status "error",
    подпроцесс не запускается); флаг освобождается в finally — после
    таймаута/ошибки запуска новый вызов проходит. rc подпроцесса: 0 -> ok,
    2 -> partial, прочее/таймаут -> error. UI-слой дёргает ТОЛЬКО из
    QThreadPool/QRunnable."""
    global _ROUTE_REFRESH_RUNNING
    log = _logger("route_prices")
    t0 = time.monotonic()
    mode = str(economy_mode or "").strip().lower()
    if mode == "offline":
        log.info("fetch_route_prices: режим 'offline' — сеть не используется")
        return {"status": "offline", "result": None, "duration_s": 0.0,
                "detail": "режим экономики 'offline': сетевые запросы "
                          "не выполняются"}
    ids = [m for m in (_fast_market_id(v) for v in (market_ids or []))
           if m is not None]
    if not ids:
        return {"status": "error", "result": None, "duration_s": 0.0,
                "detail": "не передано ни одного корректного MarketID"}
    if len(ids) > ROUTE_MAX_MARKETS:
        return {"status": "error", "result": None, "duration_s": 0.0,
                "detail": "MarketID %d шт. — больше капа %d"
                          % (len(ids), ROUTE_MAX_MARKETS)}
    with _ROUTE_REFRESH_LOCK:
        if _ROUTE_REFRESH_RUNNING:
            return {"status": "error", "result": None,
                    "duration_s": time.monotonic() - t0,
                    "detail": "обновление цен маршрута уже идёт — дождитесь "
                              "завершения"}
        _ROUTE_REFRESH_RUNNING = True
    try:
        cmd = [python_executable(), str(SYNC_DIR / ROUTE_SCRIPT),
               "--market-ids", ",".join(str(v) for v in ids)]
        log.info("fetch_route_prices: запуск %s markets=%d (timeout=%g с)",
                 ROUTE_SCRIPT, len(ids), timeout_s)
        try:
            proc = _run_tracked(cmd, timeout_s)
            rc, out, err = (proc.returncode, proc.stdout or "",
                            proc.stderr or "")
        except subprocess.TimeoutExpired:
            rc, out, err = -1, "", "fetch_route_prices: таймаут %g с" % timeout_s
        except OSError as exc:
            # Образец fetch_economy_fast: интерпретатор не найден / подпроцесс
            # не запускается — атрибутируем в detail.
            rc, out = -1, ""
            if isinstance(exc, (SyncInterpreterMissing, FileNotFoundError)):
                err = PYTHON_NOT_FOUND_DETAIL
            else:
                err = "fetch_route_prices: ошибка запуска подпроцесса: %s" % exc
            log.error("fetch_route_prices: %s", err)
    finally:
        with _ROUTE_REFRESH_LOCK:
            _ROUTE_REFRESH_RUNNING = False
    for line in (out or "").splitlines():
        log.info("[stdout:route_prices] %s", line)
    for line in (err or "").splitlines():
        log.error("[stderr:route_prices] %s", line)
    duration = time.monotonic() - t0
    detail = _tail((out or "") + "\n" + (err or ""))
    if rc not in (0, 2):
        log.error("fetch_route_prices: rc=%d — обновление не выполнено", rc)
        return {"status": "error", "result": None, "duration_s": duration,
                "detail": detail or "подпроцесс завершился с rc=%d" % rc}
    result = None
    try:
        parsed = json.loads(out or "")
        if isinstance(parsed, dict):
            result = parsed
    except ValueError:
        result = None
    if result is None:
        return {"status": "error", "result": None, "duration_s": duration,
                "detail": detail or "скрипт не вернул JSON-результат"}
    # Вердикт 05 §2.3 (симметрично К5): status ПРИСУТСТВУЕТ, но вне
    # {ok, partial, error} при rc∈{0,2} -> error с причиной (раньше молча
    # приводился по rc). Поле ОТСУТСТВУЕТ — прежний rc-маппинг.
    raw_status = result.get("status", _STATUS_FIELD_MISSING)
    if raw_status is _STATUS_FIELD_MISSING:
        status = "ok" if rc == 0 else "partial"
        cause = None
    elif raw_status in ("ok", "partial", "error"):
        status = raw_status
        cause = None
    else:
        status = "error"
        cause = "неизвестный статус \"%s\" в JSON-результате" % (raw_status,)
    log.info("fetch_route_prices: %s (%.1f с)", status, duration)
    detail_out = str(result.get("detail") or detail or "")
    if cause is not None:
        log.error("fetch_route_prices: %s", cause)
        detail_out = _with_cause(cause, detail_out)
    return {"status": status, "result": result, "duration_s": duration,
            "detail": detail_out}