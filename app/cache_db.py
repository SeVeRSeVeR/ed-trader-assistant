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

import hashlib
import json
import math
import sqlite3
from datetime import datetime, timezone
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
    # Объектное хранилище базы добычи: одна строка = одно физическое кольцо с его
    # объективными координатами и всеми сигналами минералов (не снимок запроса).
    """CREATE TABLE IF NOT EXISTS mining_rings (
        ring_key TEXT PRIMARY KEY,
        system_id64 INTEGER,
        system_name TEXT NOT NULL,
        planet_name TEXT,
        ring_name TEXT NOT NULL,
        ring_type TEXT,
        reserve_level TEXT,
        x REAL, y REAL, z REAL,
        signals_json TEXT NOT NULL,
        signals_updated_at TEXT,
        body_updated_at TEXT,
        fetched_at TEXT NOT NULL
    )""",
    # Учёт уже выполненных сетевых сканов областей (охватов) и их времени скачивания:
    # повторный запрос внутри свежего охвата читает кольца из mining_rings без сети.
    """CREATE TABLE IF NOT EXISTS mining_area_scans (
        scan_key TEXT PRIMARY KEY,
        anchor_name TEXT NOT NULL,
        x REAL, y REAL, z REAL,
        radius_ly REAL NOT NULL,
        only_system INTEGER NOT NULL DEFAULT 0,
        mineral_filter TEXT NOT NULL DEFAULT '',
        ring_type TEXT NOT NULL DEFAULT '',
        reserves_json TEXT NOT NULL DEFAULT '[]',
        fetched_at TEXT NOT NULL
    )""",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso_age_s(iso_ts: str | None) -> float | None:
    if not iso_ts:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - dt).total_seconds()


def _scan_key(anchor_name, radius_ly, only_system, mineral, ring_type, reserves) -> str:
    payload = {"anchor": str(anchor_name or "").strip().lower(),
               "radius_ly": 0.0 if only_system else round(float(radius_ly or 0), 3),
               "only_system": bool(only_system),
               "mineral": (mineral or "").strip() or None,
               "ring_type": ring_type or None,
               "reserves": sorted(reserves or [])}
    return hashlib.sha1(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _fnum(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def upsert_mining_objects(db_path: Path, sites: list, fetched_at: str | None = None) -> int:
    """Записать/обновить объекты колец в объектной базе (таблица mining_rings).

    Скрипт сканов в каждом теле возвращает ПОЛНЫЙ список сигналов кольца (`rings`
    тела содержит все сигналы), поэтому обновление кольца по ключу ring_key
    обновляет состав минералов целиком и время его скачивания fetched_at —
    записи не плодятся по разным запросам минералов/точек отсчёта."""
    ts = fetched_at or _now_iso()
    rows = []
    for s in sites or []:
        if not isinstance(s, dict):
            continue
        rname = str(s.get("ring_name") or "").strip()
        sname = str(s.get("system_name") or "").strip()
        if not rname or not sname:
            continue
        sid64 = s.get("system_id64") if isinstance(s.get("system_id64"), int) else None
        rkey = "%s:%s" % (sid64 if sid64 is not None else sname.lower(), rname)
        sigs = []
        for sig in s.get("signals") or []:
            if isinstance(sig, dict) and sig.get("name"):
                cnt = sig.get("count")
                sigs.append({"name": str(sig["name"]),
                             "count": int(cnt) if isinstance(cnt, (int, float)) else 0})
        rows.append((rkey, sid64, sname, str(s.get("planet_name") or ""),
                     rname, s.get("ring_type"), s.get("reserve_level"),
                     _fnum(s.get("x")), _fnum(s.get("y")), _fnum(s.get("z")),
                     json.dumps(sigs, ensure_ascii=False),
                     s.get("signals_updated_at"), s.get("body_updated_at"), ts))
    if not rows:
        return 0
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        with con:
            con.executemany(
                "INSERT OR REPLACE INTO mining_rings "
                "(ring_key, system_id64, system_name, planet_name, ring_name, "
                " ring_type, reserve_level, x, y, z, signals_json, "
                " signals_updated_at, body_updated_at, fetched_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    finally:
        con.close()
    return len(rows)


def upsert_mining_scan(db_path: Path, anchor_name: str, coords: dict | None,
                      radius_ly: float, only_system: bool, mineral: str | None,
                      ring_type: str | None, reserves: list | None,
                      fetched_at: str | None = None) -> None:
    c = coords or {}
    ts = fetched_at or _now_iso()
    skey = _scan_key(anchor_name, radius_ly, only_system, mineral, ring_type, reserves)
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        with con:
            con.execute(
                "INSERT OR REPLACE INTO mining_area_scans "
                "(scan_key, anchor_name, x, y, z, radius_ly, only_system, "
                " mineral_filter, ring_type, reserves_json, fetched_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (skey, anchor_name.strip(),
                 _fnum(c.get("x")), _fnum(c.get("y")), _fnum(c.get("z")),
                 0.0 if only_system else float(radius_ly),
                 1 if only_system else 0, (mineral or "").strip(),
                 ring_type or "",
                 json.dumps(sorted(reserves or [])), ts))
    finally:
        con.close()


def find_fresh_mining_scan(db_path: Path, anchor_name: str, radius_ly: float,
                          only_system: bool, mineral: str | None,
                          ring_type: str | None, reserves: list | None,
                          ttl_s: float = 24 * 3600.0) -> dict | None:
    """Свежий (< ttl_s по времени скачивания в нашу БД) учтённый сетевой охват сканов
    с теми же серверными фильтрами. Для сферного режима (не only_system) подходит
    охват с радиусом >= запрошенного радиуса того же якоря — меньший радиус читаем
    из БД без сети. Возвращает dict с x,y,z, fetched_at, radius_ly или None."""
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        if only_system:
            sql = ("SELECT x, y, z, radius_ly, fetched_at FROM mining_area_scans "
                   "WHERE lower(anchor_name)=lower(?) AND only_system=1 "
                   "AND mineral_filter=? AND ring_type=? AND reserves_json=? "
                   "ORDER BY fetched_at DESC LIMIT 8")
            params = (anchor_name.strip(), (mineral or "").strip(), ring_type or "",
                      json.dumps(sorted(reserves or [])))
        else:
            sql = ("SELECT x, y, z, radius_ly, fetched_at FROM mining_area_scans "
                   "WHERE lower(anchor_name)=lower(?) AND only_system=0 "
                   "AND mineral_filter=? AND ring_type=? AND reserves_json=? "
                   "AND radius_ly >= ? ORDER BY fetched_at DESC LIMIT 8")
            params = (anchor_name.strip(), (mineral or "").strip(), ring_type or "",
                      json.dumps(sorted(reserves or [])), float(radius_ly) - 1e-6)
        rows = con.execute(sql, params).fetchall()
    finally:
        con.close()
    for r in rows:
        age = _iso_age_s(r[4])
        if age is not None and 0 <= age < ttl_s:
            return {"x": r[0], "y": r[1], "z": r[2], "radius_ly": r[3],
                    "fetched_at": r[4]}
    return None


def query_mining_rings(db_path: Path, anchor_name: str, ax, ay, az,
                      radius_ly: float, only_system: bool = False,
                      mineral: str | None = None, ring_type: str | None = None,
                      reserves: list | None = None) -> list[dict]:
    """Чтение объектов колец ИЗ SQLite с пересчётом расстояния до текущего якоря.

    - only_system=True: строго кольца, у которых system_name == якорь (без учёта
      регистра), без ограничения сферы радиуса;
    - иначе: кольца в сфере radius_ly от координат (ax, ay, az) точки отсчёта;
      distance_ly в результате — актуальная дистанция до ЭТОЙ точки отсчёта;
    - mineral задан: остаются кольца с сигналом точно этого минерала и проставляется
      target_mineral + hotspot_count этого сигнала;
    - mineral=None («Любой минерал»): кольца с любыми сигналами, target_mineral=None
      (лучший минерал выбирает движок по CR/ч из сигналов кольца).
    """
    want_sys = str(anchor_name or "").strip().lower()
    want_min = (mineral or "").strip().lower()
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        conds, params = [], []
        if ring_type:
            conds.append("ring_type=?")
            params.append(ring_type)
        if reserves:
            ph = ",".join("?" for _ in reserves)
            conds.append(f"reserve_level IN ({ph})")
            params.extend(list(reserves))
        sql = ("SELECT system_id64, system_name, planet_name, ring_name, ring_type, "
               "reserve_level, x, y, z, signals_json, signals_updated_at, "
               "body_updated_at FROM mining_rings")
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        rows = con.execute(sql, params).fetchall()
    finally:
        con.close()
    out = []
    for r in rows:
        sname = str(r[1] or "").strip()
        sx, sy, sz = r[6], r[7], r[8]
        if only_system:
            if sname.lower() != want_sys:
                continue
            dist = 0.0 if (sx is None or ax is None) else math.sqrt(
                (sx - ax) ** 2 + (sy - ay) ** 2 + (sz - az) ** 2)
        else:
            if None in (sx, sy, sz, ax, ay, az):
                continue
            dist = math.sqrt((sx - ax) ** 2 + (sy - ay) ** 2 + (sz - az) ** 2)
            if dist > float(radius_ly) + 1e-6:
                continue
        try:
            sigs = json.loads(r[9]) or []
        except ValueError:
            sigs = []
        target, hcount = None, None
        if want_min:
            m = next((s for s in sigs
                      if str(s.get("name") or "").strip().lower() == want_min), None)
            if m is None:
                continue
            target = m["name"]
            hcount = int(m.get("count") or 0)
        if not sigs:
            continue  # пустые кольца без сигналов минералов мест добычи не дают
        out.append({
            "system_id64": r[0], "system_name": sname, "planet_name": r[2],
            "ring_name": r[3], "ring_type": r[4], "reserve_level": r[5],
            "x": sx, "y": sy, "z": sz, "distance_ly": round(dist, 4),
            "signals": sigs, "signal_count": len(sigs),
            "target_mineral": target, "hotspot_count": hcount,
            "signals_updated_at": r[10], "body_updated_at": r[11],
        })
    out.sort(key=lambda s: s.get("distance_ly") or 0.0)
    return out


def count_mining_rings(db_path: Path) -> int:
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        return int(con.execute("SELECT COUNT(*) FROM mining_rings").fetchone()[0])
    finally:
        con.close()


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
