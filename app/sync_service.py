"""Sync-модуль приложения: запуск tools/sync/* как подпроцессов, статусы, фоновая экономика.

БЕЗ Qt и БЕЗ прямых сетевых вызовов: вся сеть — только в подпроцессах tools/sync
(принцип offline-first, app-spec §1.2/§6). UI-слой (пакет C) дёргает run_sync()
из QThreadPool/QRunnable и tick() планировщика из QTimer — этот модуль потоков
не создаёт.

Статусы (ok/partial/error, last_sync) читаются из data/sync_state.json — его пишут
сами fetch_*-скрипты через sync_common.mark. Лог приложения — logs/app.log
(формат как sync_common: ISO [LEVEL] [модуль] сообщение); logs/sync.log не трогается.

Правило night-01c: после economy-синка (или run_all) БД ПЕРЕСОБИРАЕТСЯ автоматически
(`tools/knowledge/build_db.py --skip-fetch`) — иначе ed.db и снимки рассинхронизированы.
"""
import json
import logging
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE_FILE = ROOT / "data" / "sync_state.json"
APP_LOG = ROOT / "logs" / "app.log"
SYNC_DIR = ROOT / "tools" / "sync"
BUILD_DB = ROOT / "tools" / "knowledge" / "build_db.py"

# Модуль -> скрипт в tools/sync/. Ключи статусов в sync_state.json — отдельные.
MODULE_SCRIPTS = {
    "ships": "fetch_ships.py",
    "modules": "fetch_modules.py",
    "economy": "fetch_economy.py",
    "coords": "fetch_coords.py",
    "all": "run_all.py",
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


def get_status() -> dict:
    """Содержимое data/sync_state.json; {} при отсутствии/битом файле.

    Ключи: ed_commons_ships, coriolis_modules, fdevids_csv, spansh_economy,
    ed_db (+ system_coords после fetch_coords). У каждого — last_sync/status/...
    """
    if not STATE_FILE.exists():
        return {}
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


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


def _status_from_state(module: str, state: dict, rc: int) -> str:
    key = MODULE_STATUS_KEYS.get(module)
    if key is not None:
        s = (state.get(key) or {}).get("status")
        if s in ("ok", "partial", "error"):
            return s
    if rc == 0:
        return "ok"
    return "partial" if rc == 2 else "error"


def _run_subprocess(script: Path, timeout_s: int) -> tuple[int, str, str]:
    """[sys.executable, script] из корня проекта; stdout/stderr перехватываются."""
    proc = subprocess.run(
        [sys.executable, str(script)],
        cwd=str(ROOT),
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        timeout=timeout_s,
    )
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def rebuild_db(timeout_s: int = REBUILD_TIMEOUT_S) -> SyncResult:
    """Пересборка knowledge/ed.db: tools/knowledge/build_db.py --skip-fetch.

    Вызывается автоматически после успешного economy/all-синка (правило night-01c).
    """
    log = _logger("db")
    t0 = time.monotonic()
    log.info("rebuild_db: start (--skip-fetch, timeout=%ds)", timeout_s)
    try:
        rc, out, err = _run_build(timeout_s)
    except subprocess.TimeoutExpired:
        rc, out, err = -1, "", "rebuild_db: таймаут %d с" % timeout_s
    duration = time.monotonic() - t0
    for line in (out or "").splitlines():
        log.info("[stdout] %s", line)
    for line in (err or "").splitlines():
        log.error("[stderr] %s", line)
    state = get_status()
    status = _status_from_state("db", state, rc)
    log.info("rebuild_db: rc=%d status=%s (%.1f с)", rc, status, duration)
    return SyncResult(module="db", rc=rc, status=status,
                      detail=_tail((out or "") + "\n" + (err or "")), duration_s=duration)


def _run_build(timeout_s: int) -> tuple[int, str, str]:
    proc = subprocess.run(
        [sys.executable, str(BUILD_DB), "--skip-fetch"],
        cwd=str(ROOT),
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        timeout=timeout_s,
    )
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def run_sync(module: str, timeout_s: int = DEFAULT_TIMEOUT_S) -> SyncResult:
    """Запуск синхронизации модуля подпроцессом tools/sync/<script>.py.

    'ships'->fetch_ships.py, 'modules'->fetch_modules.py, 'economy'->fetch_economy.py,
    'coords'->fetch_coords.py, 'all'->run_all.py.
    stdout/stderr перехватываются и дописываются в logs/app.log; статус берётся из
    data/sync_state.json после запуска (fallback — по коду возврата: 0 ok, 2 partial).
    После успешного (ok/partial) 'economy'/'all' — АВТОПЕРЕСБОРКА БД (rebuild_db,
    правило night-01c); результат пересборки — в логе, при сбое добавляется в detail.
    """
    if module not in MODULE_SCRIPTS:
        raise ValueError("неизвестный модуль '%s'; ожидается: %s"
                         % (module, ", ".join(sorted(MODULE_SCRIPTS))))
    script = SYNC_DIR / MODULE_SCRIPTS[module]
    log = _logger(module)
    log.info("run_sync: start %s (%s, timeout=%ds)", module, script.name, timeout_s)
    t0 = time.monotonic()
    try:
        rc, out, err = _run_subprocess(script, timeout_s)
    except subprocess.TimeoutExpired:
        duration = time.monotonic() - t0
        log.error("run_sync: %s ТАЙМАУТ %d с", module, timeout_s)
        return SyncResult(module=module, rc=-1, status="error",
                          detail="таймаут %d с" % timeout_s, duration_s=duration)
    duration = time.monotonic() - t0
    for line in (out or "").splitlines():
        log.info("[stdout:%s] %s", module, line)
    for line in (err or "").splitlines():
        log.error("[stderr:%s] %s", module, line)

    state = get_status()
    status = _status_from_state(module, state, rc)
    detail = _tail((out or "") + "\n" + (err or ""))
    log.info("run_sync: %s rc=%d status=%s (%.1f с)", module, rc, status, duration)

    if module in ("economy", "all") and status in ("ok", "partial"):
        log.info("run_sync: %s -> автопересборка ed.db", module)
        rebuild = rebuild_db()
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
    (или синка ещё не было) И (б) с момента ПОСЛЕДНЕГО фонового запуска
    прошло >= min_interval_hours (защита от дублей, пока предыдущий синк
    не завершён/только что стартовал).
    """

    def __init__(self, interval_hours: float = BG_INTERVAL_H,
                 min_interval_hours: float = BG_MIN_INTERVAL_H,
                 clock=None) -> None:
        """clock: () -> datetime (UTC, tz-aware) — инъекция для тестов."""
        self.interval_hours = float(interval_hours)
        self.min_interval_hours = float(min_interval_hours)
        self._clock = clock or _utcnow
        self._last_bg_run: datetime | None = None

    def due(self, state: dict | None = None) -> bool:
        now = self._clock()
        st = get_status() if state is None else state
        last_sync = _parse_iso((st.get("spansh_economy") or {}).get("last_sync"))
        if last_sync is None:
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
        self._last_bg_run = self._clock()
        _logger("bg").info("BackgroundEconomySync: due -> run_sync('economy')")
        return run_sync("economy")