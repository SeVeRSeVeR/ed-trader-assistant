"""Общая инфраструктура синхронизации данных: логи, состояние, HTTP (stdlib only)."""
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

# Инцидент 28.12.2026 (packaged-сборка): sync_service запускает скрипты
# подпроцессом с перехватом stdout/stderr и декодированием как UTF-8, а
# консольная кодировка Windows (cp866/cp1251) ломала печать сообщений
# с «≥», «→» и т.п. (UnicodeEncodeError → rc=1 → «регион не загружен»).
# Фиксируем stdio подпроцесса в UTF-8 до любых print().
for _stdio in (sys.stdout, sys.stderr):
    try:
        _stdio.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parents[2]


def user_data_root() -> Path:
    """Корень пользовательских рантайм-данных (%LOCALAPPDATA%\\EDTraderAssistant;
    переопределение ED_TRADER_USER_DATA — формула совпадает с app/paths.py)."""
    env = os.environ.get("ED_TRADER_USER_DATA")
    if env:
        return Path(env).expanduser()
    lad = os.environ.get("LOCALAPPDATA")
    base = Path(lad) if lad else (Path.home() / "AppData" / "Local")
    return base / "EDTraderAssistant"


# Контракт изоляции (вердикт 04 W1-B, инцидент [35]): при заданном
# ED_TRADER_USER_DATA ВСЕ рантайм-записи (sync_state.json, логи, выходные
# fetch-скриптов) — под профилем; репозиторий только чтение. Env не задан
# (продакшн/дистрибутив) — поведение без изменений: пути репозиторные.
# Дatasets-источники читаются из репозиторного data/ (data_read_path:
# «сначала профиль, репозиторий-fallback»; те же резолверы в build_db.py);
# миграционную копию «репозиторий->профиль» region_cache_dir() сохранить
# (репозиторий — read-only источник).
ISOLATION_ACTIVE = bool(os.environ.get("ED_TRADER_USER_DATA"))
_RUNTIME_ROOT = user_data_root() if ISOLATION_ACTIVE else ROOT
DATA = _RUNTIME_ROOT / "data"
LOGS = _RUNTIME_ROOT / "logs"
STATE_FILE = DATA / "sync_state.json"
LOG_FILE = LOGS / "sync.log"
UA = "EliteDangerous-project-sync/1.0"
_MIGRATED_REGION_DIRS: set[str] = set()


def data_read_path(rel) -> Path:
    """Путь ЧТЕНИЯ датасета (контракт W1-B): профиль первым, репозиторий-
    fallback. Под env DATA указывает в профиль (туда fetch-скрипты пишут
    выгрузки); файла/каталога в профиле нет — читается репозиторный data/
    (канонический источник датасетов, только чтение). Без env DATA — сам
    репозиторий (поведение не меняется). Подмена DATA в тестах уважается."""
    p = DATA / rel
    if p.exists():
        return p
    repo_p = ROOT / "data" / rel
    if repo_p.exists():
        return repo_p
    return p


def region_cache_dir() -> Path:
    """Каталог region_*.json и market_store.db (вне dist — переживает make_dist).

    При первом обращении к целевому каталогу копирует туда недостающие старые
    region_*.json и market_store.db из проектного <ROOT>/data/economy (без
    перезаписи существующих в новом каталоге)."""
    target = user_data_root() / "data" / "economy"
    key = str(target.resolve()) if target.exists() else str(target.absolute())
    target.mkdir(parents=True, exist_ok=True)
    if key not in _MIGRATED_REGION_DIRS:
        src = Path(ROOT) / "data" / "economy"
        if os.path.abspath(str(src)) != os.path.abspath(str(target)):
            try:
                for f in list(src.glob("region_*.json")) + [src / "market_store.db"]:
                    if f.is_file() and not (target / f.name).exists():
                        try:
                            shutil.copy2(f, target / f.name)
                        except OSError:
                            pass  # best-effort: файлов много, сбой одного не фатален
            except OSError as exc:
                # Вердикт 05 §6.1 место 15: внешний сбой миграции виден
                # (одно сообщение на прогон — _MIGRATED_REGION_DIRS
                # гарантирует одиночный проход за процесс)
                log("region_cache",
                    "WARNING: миграция region-кэша не удалась: %s" % exc,
                    "WARNING")
        _MIGRATED_REGION_DIRS.add(key)
    return target


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def flat(text, limit: int = 300) -> str:
    """Текст В ОДНУ строку (свёртка всех переносов и пробелов) с обрезкой —
    поле `error` в sync_state.json всегда однострочное (вердикт 05 §2.1;
    образец build_db.flat_error; в app/ этот хелпер НЕ импортируется —
    у sync_service свой _one_line_cause)."""
    return " ".join(str(text or "").split())[:limit]


_isolation_logged = False


def log(source, msg, level="INFO"):
    global _isolation_logged
    LOGS.mkdir(parents=True, exist_ok=True)
    # Контракт W1-B: при активном изоляции — одна строка в лог за процесс.
    if ISOLATION_ACTIVE and not _isolation_logged:
        _isolation_logged = True
        iso_line = "%s [INFO] [isolation] Изоляция профиля активна: записи " \
                   "sync/rebuild — в %s" % (now_iso(), _RUNTIME_ROOT)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(iso_line + "\n")
        print(iso_line)
    line = "%s [%s] [%s] %s" % (now_iso(), level, source, msg)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line)


def read_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_state(state):
    DATA.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def mark(source, status, **details):
    """Фиксация последней синхронизации источника в data/sync_state.json."""
    state = read_state()
    entry = state.get(source, {})
    if status != "error":
        # Вердикт 05 §2.5: остаточный `error` успешного статуса убирается
        # (иначе текст старой ошибки остаётся в state вечно)
        entry.pop("error", None)
    entry.update({"last_sync": now_iso(), "status": status, **details})
    state[source] = entry
    save_state(state)


def http_get(url, timeout=30, retries=3, pause=2.0):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    last = None
    for i in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            last = e
            if i < retries - 1:
                time.sleep(pause * (i + 1))
    raise last


def http_get_json(url, **kw):
    return json.loads(http_get(url, **kw).decode("utf-8"))


def http_download(url, dest, timeout=120, chunk=1 << 20):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        while True:
            b = r.read(chunk)
            if not b:
                break
            f.write(b)
    return dest.stat().st_size