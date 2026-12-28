"""app/diagnostics.py — сбор диагностического архива (вердикт 05 §8).

Чистая сборочная функция БЕЗ Qt и БЕЗ сети: работает на ЯВНО переданных
путях (логи, sync_state, settings, БД, лок, маркер сборки), поэтому тесты
полностью на временных папках и не обращаются к профилю игрока. Кнопка
и QThreadPool-воркер в app/window.py вызывают модуль фактическими путями
(статический импорт — PyInstaller включает модуль в сборку).

Zip — РОВНО белый список из 5 имён записей (§8.2 вердикта): хвосты логов,
sync_state.json, settings.json и сгенерированная сводка. Ничего кроме
(запрещено: .exe, содержимое .app.lock — только факт exists(), сама БД —
только метаданные в сводке, region-кэши и любые иные файлы).

`build_info` в сводке — СТРОГО через готовую read_build_info()
(app/version_info.py); свой парсер BUILD_INFO.json здесь ЗАПРЕЩЁН.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from app.version_info import APP_VERSION, read_build_info

# Хвост логов: 512 КБ на файл (§8.3 вердикта).
LOG_TAIL_BYTES = 512 * 1024

# Белый список — РОВНО эти имена записей в zip (§8.2 вердикта; namelist-тест
# проверяет именно этот набор, ничего лишнего).
ZIP_ENTRIES = (
    "logs/app.log.tail",
    "logs/sync.log.tail",
    "sync_state.json",
    "settings.json",
    "diagnostics-summary.json",
)

# КОРОТКИЙ таймаут подключения к БД (§8.3): битая/заблокированная БД не
# вешает воркер сбора.
DB_CONNECT_TIMEOUT_S = 2.0

_SAFE_NAME_CHARS = set("abcdefghijklmnopqrstuvwxyz"
                       "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")


class DiagnosticsError(Exception):
    """Только фатальные случаи (запись zip невозможна). Отсутствующий источник
    НЕ фатален — фиксируется в summary/notes."""


def _read_tail(path: Path, log_tail_bytes: int) -> bytes | None:
    """Хвост лог-файла (§8.3): размер <= log_tail_bytes — файл целиком;
    иначе seek(size-N) + read N байт, при срезе не с начала файла отбросить
    ПЕРВУЮ неполную строку (до первого "\\n" — она же может обрывать
    многобайтовый UTF-8 символ). Декодирование UTF-8 с errors="replace"
    (битый байт не роняет сбор). Файл отсутствует/не читается — None."""
    try:
        size = path.stat().st_size
    except OSError:
        return None
    try:
        with open(path, "rb") as f:
            if size <= log_tail_bytes:
                data = f.read()
            else:
                f.seek(size - log_tail_bytes)
                data = f.read(log_tail_bytes)
    except OSError:
        return None
    if size > log_tail_bytes:
        nl = data.find(b"\n")
        if nl != -1:
            data = data[nl + 1:]
    return data.decode("utf-8", errors="replace").encode("utf-8")


def _read_source(path: Path) -> bytes | None:
    """Файл-источник как есть (побайтово); отсутствует/не читается — None."""
    try:
        return path.read_bytes()
    except OSError:
        return None


def _db_status(ed_db_path: Path) -> dict:
    """Метаданные канонической БД БЕЗ копирования (§8.3): exists,
    size_bytes, имена таблиц из sqlite_master, COUNT(*) FROM ships.
    Подключение mode=ro + timeout=2s; ЛЮБОЕ исключение (нет файла, не-БД,
    lock, timeout) — поле error (воркер НЕ зависает). Соединение закрывается
    в finally (правило сессии: mode=ro + close)."""
    status = {"exists": False, "size_bytes": None, "tables": None,
              "ships_count": None, "error": None}
    try:
        status["exists"] = ed_db_path.exists()
    except OSError:
        status["error"] = "путь к ed.db не определён"
        return status
    if not status["exists"]:
        status["error"] = "ed.db не найден"
        return status
    try:
        status["size_bytes"] = ed_db_path.stat().st_size
    except OSError as exc:
        status["error"] = "%s: %s" % (type(exc).__name__, exc)
        return status
    conn = None
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % ed_db_path.as_posix(),
                               uri=True, timeout=DB_CONNECT_TIMEOUT_S)
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        status["tables"] = sorted(r[0] for r in rows)
        if "ships" in status["tables"]:
            status["ships_count"] = conn.execute(
                "SELECT COUNT(*) FROM ships").fetchone()[0]
    except Exception as exc:  # не-БД, lock, timeout — ЛЮБОЕ: пишем error
        status["error"] = "%s: %s" % (type(exc).__name__, exc)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return status


def collect_diagnostics(*, out_zip: Path, settings_path: Path,
                        sync_state_path: Path, app_log_path: Path,
                        sync_log_path: Path, ed_db_path: Path,
                        lock_path: Path, build_info_path: Path | None = None,
                        log_tail_bytes: int = LOG_TAIL_BYTES) -> dict:
    """Собирает белый список (§8.2) в zip по пути out_zip; возвращает dict
    сводки diagnostics-summary.json (§8.4). Бросает DiagnosticsError только
    если out_zip записать невозможно. Каждый отсутствующий источник —
    notes-строка, не падение."""
    notes: list[str] = []

    app_tail = _read_tail(app_log_path, log_tail_bytes)
    if app_tail is None:
        notes.append("app.log не найден")
    sync_tail = _read_tail(sync_log_path, log_tail_bytes)
    if sync_tail is None:
        notes.append("sync.log не найден")

    sync_state_bytes = _read_source(sync_state_path)
    if sync_state_bytes is None:
        notes.append("sync_state не найден")

    settings_bytes = _read_source(settings_path)
    if settings_bytes is None:
        notes.append("settings.json не найден")

    try:
        lock_exists = bool(lock_path.exists())
    except OSError:
        lock_exists = False

    summary = {
        "app_version": APP_VERSION,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "python_version": sys.version.split()[0],
        "platform": sys.platform,
        "frozen": bool(getattr(sys, "frozen", False)),
        "exe_path": sys.executable,
        "app_lock_exists": lock_exists,
        "db_status": _db_status(ed_db_path),
        # СТРОГО готовая read_build_info (§8.4): ВСЕГДА dict, никогда не
        # бросает; свой парсер BUILD_INFO.json запрещён.
        "build_info": read_build_info(build_info_path),
        "sync_state_found": sync_state_bytes is not None,
        "notes": notes,
    }
    summary_raw = json.dumps(summary, ensure_ascii=False, indent=2)

    sources = {
        "logs/app.log.tail": app_tail,
        "logs/sync.log.tail": sync_tail,
        "sync_state.json": sync_state_bytes,
        "settings.json": settings_bytes,
        "diagnostics-summary.json": summary_raw.encode("utf-8"),
    }
    try:
        with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as zf:
            for name in ZIP_ENTRIES:
                data = sources[name]
                if data is not None:
                    zf.writestr(name, data)
    except OSError as exc:
        raise DiagnosticsError(
            "не удалось записать архив %s: %s" % (out_zip, exc)) from exc
    return summary


def default_zip_name(now: datetime | None = None,
                     app_version: str = APP_VERSION) -> str:
    """Имя zip по умолчанию: 'ed-diagnostics-<YYYYMMDD-HHMM>-v<APP_VERSION>.zip'
    (локальное время); только безопасные символы [A-Za-z0-9._-] (§5 п.3
    вердикта)."""
    if now is None:
        now = datetime.now()
    stamp = now.strftime("%Y%m%d-%H%M")
    ver = "".join(c for c in str(app_version) if c in _SAFE_NAME_CHARS)
    return "ed-diagnostics-%s-v%s.zip" % (stamp, ver)