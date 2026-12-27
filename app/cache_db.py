"""Локальное SQLite-хранилище кэшей приложения (регионы поиска и сканы добычи).

Файл: <user_data>/data/local_cache.db (путь передаёт вызывающий — sync_service).
Приложение читает кэши регионов и сканов добычи ОТСЮДА (единый доступ через БД).
JSON-файлы region_*.json / mining_*.json остаются форматом обмена с внешними
sync-подпроцессами и build_db.py: при расхождении mtime файла с записью в БД
запись атомарно обновляется из файла (write-through синхронизация), а дальше
чтение идёт из SQLite. Синхронизация метаданных (meta_json) не парсит тяжёлый
payload — голова/свежесть читаются мгновенно из колонки meta_json.

Stdlib only (sqlite3/json). БЕЗ Qt и БЕЗ сети. Соединение на каждую операцию
(WAL + busy timeout) — безопасно для вызовов из разных QRunnable-потоков.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

_DDL = (
    """CREATE TABLE IF NOT EXISTS region_cache (
        cache_key TEXT PRIMARY KEY,
        file_path TEXT,
        file_mtime_ns INTEGER,
        anchor TEXT,
        radius_ly REAL,
        only_anchor INTEGER,
        generated_at TEXT,
        meta_json TEXT NOT NULL,
        payload_json TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS mining_cache (
        cache_key TEXT PRIMARY KEY,
        generated_at TEXT,
        params_hash TEXT,
        meta_json TEXT NOT NULL,
        payload_json TEXT NOT NULL
    )""",
)


def _connect(db_path: Path) -> sqlite3.Connection:
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=30.0)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=30000")
    return con


def _ensure_schema(con: sqlite3.Connection) -> None:
    for ddl in _DDL:
        con.execute(ddl)


def _load_json_file(path: Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _upsert_region_row(con: sqlite3.Connection, cache_key: str, path: Path,
                       mtime_ns: int | None, data: dict) -> None:
    meta = data.get("meta") or {}
    stats = meta.get("stats") or {}
    con.execute(
        "INSERT OR REPLACE INTO region_cache "
        "(cache_key, file_path, file_mtime_ns, anchor, radius_ly, only_anchor, "
        " generated_at, meta_json, payload_json) VALUES (?,?,?,?,?,?,?,?,?)",
        (cache_key, str(path), mtime_ns,
         meta.get("anchor") if isinstance(meta.get("anchor"), str) else None,
         float(meta["radius_ly"]) if isinstance(meta.get("radius_ly"),
                                               (int, float)) else None,
         1 if meta.get("only_anchor") else 0,
         meta.get("generated_at")
         if isinstance(meta.get("generated_at"), str) else None,
         json.dumps({"anchor": meta.get("anchor"),
                     "radius_ly": meta.get("radius_ly"),
                     "only_anchor": bool(meta.get("only_anchor")),
                     "generated_at": meta.get("generated_at"),
                     "systems_total": stats.get("systems_total")},
                    ensure_ascii=False),
         json.dumps(data, ensure_ascii=False, separators=(",", ":"))))


def sync_region_file(db_path: Path, cache_key: str, path: Path) -> None:
    """Гарантирует, что строка БД для cache_key соответствует JSON-файлу path.

    Вызывается перед чтением из БД: если JSON изменили внешне (mtime_ns не
    совпадает) — переносит его в БД; если файла нет, а запись в БД есть — не
    затирает БД (БД может быть единственной копией после ручной чистки JSON)."""
    path = Path(path)
    try:
        st = path.stat()
        mtime_ns = st.st_mtime_ns
    except OSError:
        mtime_ns = None
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        row = con.execute(
            "SELECT file_path, file_mtime_ns FROM region_cache WHERE cache_key=?",
            (cache_key,)).fetchone()
        if row is not None and mtime_ns is not None \
                and row[0] == str(path) and row[1] == mtime_ns:
            return
        if mtime_ns is None:
            return
        data = _load_json_file(path)
        if data is None:
            return
        with con:
            _upsert_region_row(con, cache_key, path, mtime_ns, data)
    finally:
        con.close()


def load_region(db_path: Path, cache_key: str, path: Path) -> dict | None:
    """Полный снимок региона ИЗ SQLite (предварительно синхронизированного с
    файлом обмена, если файл новее)."""
    sync_region_file(db_path, cache_key, path)
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        row = con.execute(
            "SELECT payload_json FROM region_cache WHERE cache_key=?",
            (cache_key,)).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row[0])
        except ValueError:
            return None
        return data if isinstance(data, dict) else None
    finally:
        con.close()


def load_region_meta(db_path: Path, cache_key: str, path: Path) -> dict | None:
    """Лёгкие поля meta из БД (без чтения/парсинга payload_json)."""
    sync_region_file(db_path, cache_key, path)
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        row = con.execute(
            "SELECT meta_json FROM region_cache WHERE cache_key=?",
            (cache_key,)).fetchone()
        if row is None:
            return None
        try:
            meta = json.loads(row[0])
        except ValueError:
            return None
        return meta if isinstance(meta, dict) else None
    finally:
        con.close()


def delete_regions(db_path: Path, cache_keys) -> None:
    keys = list(cache_keys or [])
    if not keys:
        return
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        with con:
            con.executemany("DELETE FROM region_cache WHERE cache_key=?",
                            [(k,) for k in keys])
    finally:
        con.close()


def sync_region_files(db_path: Path, file_paths: list[Path]) -> list[tuple[str, int | None]]:
    """Синхронизирует БД с изменившимися JSON-файлами и возвращает лёгкую
    сигнатуру [(cache_key, file_mtime_ns)] БЕЗ чтения payload_json — для
    кэширования индекса станций на каждом вводе символа в поле системы."""
    sig = []
    for p in file_paths:
        p = Path(p)
        sync_region_file(db_path, p.name, p)
        try:
            mtime_ns = p.stat().st_mtime_ns
        except OSError:
            mtime_ns = None
        sig.append((p.name, mtime_ns))
    return sig


def region_systems_by_keys(db_path: Path, cache_keys) -> list[list]:
    """Читает массивы systems ИЗ SQLite по списку cache_key (вызывать только
    при смене сигнатуры, когда построение индекса действительно нужно)."""
    out = []
    keys = list(cache_keys or [])
    if not keys:
        return out
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        for key in keys:
            row = con.execute(
                "SELECT payload_json FROM region_cache WHERE cache_key=?",
                (key,)).fetchone()
            if row is None:
                continue
            try:
                data = json.loads(row[0])
            except ValueError:
                continue
            systems = data.get("systems")
            if isinstance(systems, list):
                out.append(systems)
    finally:
        con.close()
    return out


def find_system_name_by_id64(db_path: Path, system_id64) -> str | None:
    """Имя системы по её id64 в кэшах регионов из SQLite (для цели навигатора,
    когда в Status.json известен только id64 системы цели Destination.System)."""
    try:
        sid = int(system_id64)
    except (TypeError, ValueError):
        return None
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        rows = con.execute("SELECT payload_json FROM region_cache").fetchall()
    finally:
        con.close()
    for (payload,) in rows:
        try:
            data = json.loads(payload)
        except ValueError:
            continue
        for s in data.get("systems") or []:
            if isinstance(s, dict) and s.get("id64") == sid and s.get("name"):
                return str(s["name"])
    return None


def save_mining(db_path: Path, cache_key: str, data: dict) -> None:
    meta = data.get("meta") or {}
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        with con:
            con.execute(
                "INSERT OR REPLACE INTO mining_cache "
                "(cache_key, generated_at, params_hash, meta_json, payload_json) "
                "VALUES (?,?,?,?,?)",
                (cache_key,
                 meta.get("generated_at")
                 if isinstance(meta.get("generated_at"), str) else None,
                 meta.get("params_hash")
                 if isinstance(meta.get("params_hash"), str) else None,
                 json.dumps(meta, ensure_ascii=False),
                 json.dumps(data, ensure_ascii=False, separators=(",", ":"))))
    finally:
        con.close()


def load_mining(db_path: Path, cache_key: str) -> dict | None:
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        row = con.execute(
            "SELECT payload_json FROM mining_cache WHERE cache_key=?",
            (cache_key,)).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row[0])
        except ValueError:
            return None
        return data if isinstance(data, dict) else None
    finally:
        con.close()
