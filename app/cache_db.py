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
import logging
import math
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("cache_db")

# Версия схемы кэша local_cache.db (вердикт 03 §6.2, правка S2-r2 OI-12a):
# значение PRAGMA user_version. Правило _ensure_schema (ниже): если
# user_version < CACHE_SCHEMA_VERSION — выставить (только ПОВЫШЕНИЕ, никогда
# не понижение); если user_version больше версии программы — один log.warning
# и продолжить. Старые БД (user_version=0) получают 1 при первом открытии.
CACHE_SCHEMA_VERSION: int = 1

# Пути БД, для которых уже выведено предупреждение «кэш из более новой
# версии» — warning НЕ спамим на каждое соединение (вердикт 03 §6.2:
# «один log.warning»).
_WARNED_NEWER_SCHEMA: set[str] = set()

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
    # Объектная база наличия кораблей и модулей на станциях (вкладка «Где купить»
    # и план закупки фитов). Одна строка = одна станция/модуль/корабль с датами
    # подтверждения данных источником (не моментом чтения из кэша).
    """CREATE TABLE IF NOT EXISTS equip_stations (
        market_id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        system_name TEXT NOT NULL,
        system_id64 INTEGER,
        x REAL, y REAL, z REAL,
        distance_ls REAL,
        body_name TEXT,
        station_type TEXT,
        is_planetary INTEGER,
        large_pads INTEGER, medium_pads INTEGER, small_pads INTEGER,
        has_outfitting INTEGER, has_shipyard INTEGER,
        economy TEXT,
        outfitting_updated_at TEXT,
        shipyard_updated_at TEXT,
        source TEXT NOT NULL DEFAULT 'spansh',
        source_synced_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS equip_modules (
        market_id INTEGER NOT NULL,
        mod_key TEXT NOT NULL,
        symbol TEXT,
        name TEXT,
        cls INTEGER,
        rating TEXT,
        price INTEGER,
        arc_price INTEGER,
        category TEXT,
        ship_restriction TEXT,
        PRIMARY KEY (market_id, mod_key)
    )""",
    """CREATE TABLE IF NOT EXISTS equip_ships (
        market_id INTEGER NOT NULL,
        ship_key TEXT NOT NULL,
        ship_name TEXT NOT NULL,
        ship_symbol TEXT,
        price INTEGER,
        PRIMARY KEY (market_id, ship_key)
    )""",
    """CREATE TABLE IF NOT EXISTS equip_area_scans (
        scan_key TEXT PRIMARY KEY,
        anchor_name TEXT NOT NULL,
        x REAL, y REAL, z REAL,
        radius_ly REAL NOT NULL,
        only_system INTEGER NOT NULL DEFAULT 0,
        fetched_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_equip_st_sys ON equip_stations(system_name)",
    "CREATE INDEX IF NOT EXISTS idx_equip_mod_sym ON equip_modules(symbol)",
    "CREATE INDEX IF NOT EXISTS idx_equip_mod_name ON equip_modules(name)",
    # Быстрый режим экономики (этап 02, вердикт 01 §1.4): полные срезы рынков
    # станций. price_ts — ВРЕМЯ РЫНКА В ИСТОЧНИКЕ (nullable — честная метка
    # «неизвестно»); fetched_at — ВРЕМЯ СКАЧИВАНИЯ (раздельно, никогда не
    # подменяет price_ts). PK — по именам (арбитраж G); market_id — атрибут
    # с индексом (пространство игрового MarketID: журнал/EDSM marketId/Spansh).
    """CREATE TABLE IF NOT EXISTS fast_markets (
        system_key   TEXT NOT NULL,
        station_key  TEXT NOT NULL,
        system_name  TEXT NOT NULL,
        station_name TEXT NOT NULL,
        market_id    INTEGER,
        system_id64  INTEGER,
        station_type TEXT,
        pads_large   INTEGER,
        pads_medium  INTEGER,
        pads_small   INTEGER,
        x REAL, y REAL, z REAL,
        price_ts     TEXT,
        fetched_at   TEXT NOT NULL,
        source       TEXT NOT NULL,
        prohibited_json TEXT NOT NULL DEFAULT '[]',
        PRIMARY KEY (system_key, station_key)
    )""",
    """CREATE TABLE IF NOT EXISTS fast_prices (
        system_key  TEXT NOT NULL,
        station_key TEXT NOT NULL,
        symbol      TEXT NOT NULL,
        buy_price   INTEGER,
        sell_price  INTEGER,
        demand      INTEGER,
        supply      INTEGER,
        fetched_at  TEXT NOT NULL,
        source      TEXT NOT NULL,
        PRIMARY KEY (system_key, station_key, symbol)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_fast_mkt_mid ON fast_markets(market_id)",
    "CREATE INDEX IF NOT EXISTS idx_fast_mkt_fetched ON fast_markets(fetched_at)",
    "CREATE INDEX IF NOT EXISTS idx_fast_prices_sym ON fast_prices(symbol)",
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


# Сколько сканов (охватов) якорной системы хранить в mining_area_scans
# (F-MI-5, этап 06B; семантику уточнило ревью R72-2, этап 07): новозаписанный
# скан ВЫЖИВАЕТ ВСЕГДА (защита от отката часов — fetched_at нового скана может
# быть старше имеющихся), оставшиеся N-1 слотов — последним сканам по
# fetched_at; из mining_rings удаляются кольца, которые покрывал только
# вычищенный охват. N=3 — компромисс: свежие варианты радиуса/фильтра остаются
# для cache_hit, рост таблиц ограничен.
MINING_SCANS_KEEP_PER_ANCHOR = 3


def _scan_covers(scan: tuple, ring: tuple) -> bool:
    """Покрывает ли охват кольцо: sphere-охват — 3D-евклид <= radius_ly (+1e-6);
    only_system-охват — system_name кольца == имя якоря (без учёта регистра).
    scan: (scan_key, x, y, z, radius_ly, only_system, anchor_name);
    ring: (ring_key, system_name, x, y, z)."""
    _, sx, sy, sz, rad, only_sys, aname = scan
    _, rname, rx, ry, rz = ring
    if only_sys:
        return str(rname or "").strip().lower() == str(aname or "").strip().lower()
    if None in (sx, sy, sz, rx, ry, rz):
        return False
    d2 = ((rx - sx) ** 2 + (ry - sy) ** 2 + (rz - sz) ** 2)
    return d2 <= (float(rad) + 1e-6) ** 2


def _prune_mining_for_anchor(con: sqlite3.Connection, anchor_name: str,
                             new_scan_key: str) -> tuple[int, int]:
    """Prune старых mining-записей при записи нового охвата (F-MI-5).

    СЕМАНТИКА (ревью R72-2): НОВЫЙ скан (new_scan_key) ВЫЖИВАЕТ ВСЕГДА
    безусловно — иначе новозаписанный скан с fetched_at старше трёх имеющихся
    (сбой/откат часов на машине) удалялся бы своим же prune сразу после
    записи. Остальные N-1 слотов отводятся ПОСЛЕДНИМ сканам якоря по
    fetched_at DESC; старшие — удаляются. Так размер таблицы якоря ограничен
    MINING_SCANS_KEEP_PER_ANCHOR даже при «старом» новом скане. Из
    mining_rings удаляет только кольца, которые покрывал ВЫЧИЩЕННЫЙ охват и не
    покрыт ни одним оставшимся охватом (любого якоря) — кольца без покрытия
    сканами (прямая запись объектов) не трогаются. Возвращает
    (удалено_сканов, удалено_колец). Вызывается внутри транзакции
    upsert_mining_scan после записи нового охвата."""
    key = str(anchor_name or "").strip().lower()
    rows = con.execute(
        "SELECT scan_key, x, y, z, radius_ly, only_system, anchor_name "
        "FROM mining_area_scans WHERE lower(anchor_name) = lower(?) "
        "ORDER BY fetched_at DESC, scan_key", (key,)).fetchall()
    fresh = [r for r in rows if r[0] == new_scan_key]
    others = [r for r in rows if r[0] != new_scan_key]
    drop = others[MINING_SCANS_KEEP_PER_ANCHOR - 1:]
    if not drop:
        return 0, 0
    con.executemany("DELETE FROM mining_area_scans WHERE scan_key = ?",
                    [(r[0],) for r in drop])
    kept = con.execute(
        "SELECT scan_key, x, y, z, radius_ly, only_system, anchor_name "
        "FROM mining_area_scans").fetchall()
    rings = con.execute(
        "SELECT ring_key, system_name, x, y, z FROM mining_rings").fetchall()
    doomed = [rk for (rk, rname, rx, ry, rz) in rings
              if any(_scan_covers(s, (rk, rname, rx, ry, rz)) for s in drop)
              and not any(_scan_covers(s, (rk, rname, rx, ry, rz))
                          for s in kept)]
    if doomed:
        con.executemany("DELETE FROM mining_rings WHERE ring_key = ?",
                        [(k,) for k in doomed])
    return len(drop), len(doomed)


def upsert_mining_scan(db_path: Path, anchor_name: str, coords: dict | None,
                      radius_ly: float, only_system: bool, mineral: str | None,
                      ring_type: str | None, reserves: list | None,
                      fetched_at: str | None = None) -> None:
    """Учёт нового охвата сканов + prune старых (F-MI-5): НОВЫЙ скан выживает
    всегда (R72-2), остальные MINING_SCANS_KEEP_PER_ANCHOR-1=2 слота —
    последним сканам якоря по fetched_at; кольца, покрытые только вычищенными
    охватами, удаляются из mining_rings."""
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
            _prune_mining_for_anchor(con, anchor_name, skey)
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
    cols = {r[1] for r in con.execute("PRAGMA table_info(equip_modules)")}
    if "arc_price" not in cols:
        con.execute("ALTER TABLE equip_modules ADD COLUMN arc_price INTEGER")
    # Идемпотентная миграция services_json (W3-J3, услуги станций Material
    # Trader): колонка добавляется только если отсутствует; DROP/DELETE таблиц
    # станций ЗАПРЕЩЕНЫ. try/except OperationalError — на случай, если
    # параллельное подключение уже добавило колонку: перечитываем PRAGMA и
    # продолжаем без потери соединения.
    cols = {r[1] for r in con.execute("PRAGMA table_info(equip_stations)")}
    if "services_json" not in cols:
        try:
            con.execute("ALTER TABLE equip_stations ADD COLUMN services_json TEXT")
        except sqlite3.OperationalError:
            cols = {r[1] for r in con.execute("PRAGMA table_info(equip_stations)")}
    # Версия схемы кэша (вердикт 03 §6.2, CACHE_SCHEMA_VERSION): только
    # повышение user_version; БД «из будущего» — один warning и продолжить.
    try:
        user_version = int(con.execute("PRAGMA user_version").fetchone()[0])
    except Exception:  # noqa: BLE001 — нестандартное хранилище без user_version
        user_version = 0
    if user_version > CACHE_SCHEMA_VERSION:
        db_file = ""
        try:
            row = con.execute("PRAGMA database_list").fetchone()
            db_file = row[2] if row else ""
        except Exception:  # noqa: BLE001
            pass
        if db_file not in _WARNED_NEWER_SCHEMA:
            _WARNED_NEWER_SCHEMA.add(db_file)
            log.warning(
                "кэш БД из более новой версии программы (user_version=%d > "
                "%d) — часть данных может не отображаться",
                user_version, CACHE_SCHEMA_VERSION)
    elif user_version < CACHE_SCHEMA_VERSION:
        con.execute("PRAGMA user_version = %d" % CACHE_SCHEMA_VERSION)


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


# ---------------------------------------------------------- наличие (shipyard/outfitting)

def ship_compact_key(name: str) -> str:
    """Нормализованный ключ модели корабля: только буквы/цифры в нижнем регистре
    ('Cobra MkIV' == 'Cobra Mk IV' == 'cobramkiv'; 'Python' != 'Python MkII')."""
    return "".join(ch for ch in str(name or "").lower() if ch.isalnum())


def _station_services_json(s: dict) -> str | None:
    """Нормализованный список услуг станции -> JSON-строка для services_json.

    Ключ "services" отсутствует или список пуст/мусор — None: при UPDATE это
    значит СОХРАНИТЬ прежнее значение колонки (COALESCE), пустой/старый снимок
    не затирает ранее сохранённые непустые услуги станции."""
    if not isinstance(s, dict) or "services" not in s:
        return None
    raw = s.get("services")
    if not isinstance(raw, list):
        return None
    names = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            names.append(item.strip())
        elif isinstance(item, dict):
            v = item.get("name") or item.get("service")
            if isinstance(v, str) and v.strip():
                names.append(v.strip())
    return json.dumps(names, ensure_ascii=False) if names else None


def _mod_row_key(m: dict) -> str | None:
    sym = str(m.get("symbol") or "").strip()
    if sym:
        return sym.lower()
    name = str(m.get("name") or "").strip().lower()
    if not name:
        return None
    return "%s|%s|%s" % (name, m.get("cls"), m.get("rating") or "")


def upsert_equipment_stations(db_path: Path, stations: list,
                              fetched_at: str | None = None,
                              source: str = "spansh") -> dict:
    """Атомарно сохраняет станции с их списками модулей/кораблей в local_cache.db.

    Поля станции, которых может не быть во входной записи (x/y/z, distance_ls,
    пады, body_name, таймстемпы сервисов), при конфликте обновляются через
    COALESCE — частичный локальный импорт из Outfitting.json/Shipyard.json не
    затирает уже известные сведения Spansh. Списки модулей и кораблей заменяются
    только если во входной станции стоит replace_modules / replace_ships (по
    умолчанию True).

    Услуги станции (W3-J3): ключ "services" во входной записи — список строк;
    непустой список пишется в services_json. Ключ ОТСУТСТВУЕТ или список пуст —
    services_json остаётся NULL в insert и СОХРАНЯЕТСЯ старое значение через
    COALESCE при конфликте (пустой/старый снимок не затирает ранее сохранённые
    непустые услуги станции). Обновление только услуг передаёт на станцию
    replace_modules=False / replace_ships=False — модули и корабли не стираются."""
    ts = fetched_at or _now_iso()
    st_rows = []
    repl_mod_ids = []
    repl_ship_ids = []
    mod_rows_all = []
    ship_rows_all = []
    for s in stations or []:
        if not isinstance(s, dict):
            continue
        try:
            mid = int(s.get("market_id"))
        except (TypeError, ValueError):
            continue
        name = str(s.get("name") or "").strip()
        sysname = str(s.get("system_name") or "").strip()
        if not name or not sysname:
            continue
        st_rows.append((
            mid, name, sysname,
            s.get("system_id64") if isinstance(s.get("system_id64"), int) else None,
            _fnum(s.get("x")), _fnum(s.get("y")), _fnum(s.get("z")),
            _fnum(s.get("distance_ls")), s.get("body_name"),
            s.get("station_type"),
            (1 if s.get("is_planetary") else 0)
            if s.get("is_planetary") is not None else None,
            s.get("large_pads"), s.get("medium_pads"), s.get("small_pads"),
            s.get("has_outfitting"), s.get("has_shipyard"),
            s.get("economy"), s.get("outfitting_updated_at"),
            s.get("shipyard_updated_at"), s.get("source") or source, ts,
            _station_services_json(s),
        ))
        if s.get("replace_modules", True):
            repl_mod_ids.append((mid,))
            by_key = {}
            for m in s.get("modules") or []:
                if not isinstance(m, dict):
                    continue
                mk = _mod_row_key(m)
                if mk is None:
                    continue
                by_key[mk] = (
                    mid, mk, m.get("symbol"), m.get("name"), m.get("cls"),
                    m.get("rating"), m.get("price"), m.get("arc_price"), m.get("category"),
                    m.get("ship_restriction"))
            mod_rows_all.extend(by_key.values())
        if s.get("replace_ships", True):
            repl_ship_ids.append((mid,))
            by_skey = {}
            for sh in s.get("ships") or []:
                if not isinstance(sh, dict) or not sh.get("name"):
                    continue
                sk = ship_compact_key(sh.get("name"))
                if not sk:
                    continue
                by_skey[sk] = (mid, sk, str(sh.get("name")).strip(),
                               sh.get("symbol"), sh.get("price"))
            ship_rows_all.extend(by_skey.values())
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        with con:
            con.executemany(
                """INSERT INTO equip_stations (
                    market_id, name, system_name, system_id64, x, y, z,
                    distance_ls, body_name, station_type, is_planetary,
                    large_pads, medium_pads, small_pads, has_outfitting,
                    has_shipyard, economy, outfitting_updated_at,
                    shipyard_updated_at, source, source_synced_at, services_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(market_id) DO UPDATE SET
                    name=excluded.name, system_name=excluded.system_name,
                    system_id64=COALESCE(excluded.system_id64, equip_stations.system_id64),
                    x=COALESCE(excluded.x, equip_stations.x),
                    y=COALESCE(excluded.y, equip_stations.y),
                    z=COALESCE(excluded.z, equip_stations.z),
                    distance_ls=COALESCE(excluded.distance_ls, equip_stations.distance_ls),
                    body_name=COALESCE(excluded.body_name, equip_stations.body_name),
                    station_type=COALESCE(excluded.station_type, equip_stations.station_type),
                    is_planetary=COALESCE(excluded.is_planetary, equip_stations.is_planetary),
                    large_pads=COALESCE(excluded.large_pads, equip_stations.large_pads),
                    medium_pads=COALESCE(excluded.medium_pads, equip_stations.medium_pads),
                    small_pads=COALESCE(excluded.small_pads, equip_stations.small_pads),
                    has_outfitting=COALESCE(excluded.has_outfitting, equip_stations.has_outfitting),
                    has_shipyard=COALESCE(excluded.has_shipyard, equip_stations.has_shipyard),
                    economy=COALESCE(excluded.economy, equip_stations.economy),
                    outfitting_updated_at=COALESCE(excluded.outfitting_updated_at, equip_stations.outfitting_updated_at),
                    shipyard_updated_at=COALESCE(excluded.shipyard_updated_at, equip_stations.shipyard_updated_at),
                    source=excluded.source,
                    source_synced_at=excluded.source_synced_at,
                    services_json=COALESCE(excluded.services_json, equip_stations.services_json)""", st_rows)
            if repl_mod_ids:
                con.executemany("DELETE FROM equip_modules WHERE market_id=?", repl_mod_ids)
            if mod_rows_all:
                con.executemany(
                    "INSERT OR REPLACE INTO equip_modules "
                    "(market_id, mod_key, symbol, name, cls, rating, price, arc_price, category, ship_restriction) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)", mod_rows_all)
            if repl_ship_ids:
                con.executemany("DELETE FROM equip_ships WHERE market_id=?", repl_ship_ids)
            if ship_rows_all:
                con.executemany(
                    "INSERT OR REPLACE INTO equip_ships "
                    "(market_id, ship_key, ship_name, ship_symbol, price) "
                    "VALUES (?,?,?,?,?)", ship_rows_all)
    finally:
        con.close()
    return {"stations": len(st_rows), "modules": len(mod_rows_all),
            "ships": len(ship_rows_all)}


def _equip_scan_key(anchor_name, radius_ly, only_system) -> str:
    payload = {"anchor": str(anchor_name or "").strip().lower(),
               "radius_ly": 0.0 if only_system else round(float(radius_ly or 0), 3),
               "only_system": bool(only_system)}
    return hashlib.sha1(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def upsert_equipment_scan(db_path: Path, anchor_name: str, coords: dict | None,
                          radius_ly: float, only_system: bool,
                          fetched_at: str | None = None) -> None:
    c = coords or {}
    skey = _equip_scan_key(anchor_name, radius_ly, only_system)
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        with con:
            con.execute(
                "INSERT OR REPLACE INTO equip_area_scans "
                "(scan_key, anchor_name, x, y, z, radius_ly, only_system, fetched_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (skey, str(anchor_name or "").strip(), _fnum(c.get("x")),
                 _fnum(c.get("y")), _fnum(c.get("z")),
                 0.0 if only_system else float(radius_ly or 0),
                 1 if only_system else 0, fetched_at or _now_iso()))
    finally:
        con.close()


def find_fresh_equipment_scan(db_path: Path, anchor_name: str, radius_ly: float,
                              only_system: bool,
                              ttl_s: float = 24 * 3600.0) -> dict | None:
    """Свежий (< ttl_s по времени скачивания в нашу БД) охват станций с того же
    якоря. Для сферного запроса подходит охват с радиусом >= запрошенного; для
    only_system=True нужен охват only_system=True с тем же якорем (и наоборот —
    сферный охват не доказывает, что станции вне радиуса отсутствуют, но их мы
    всё равно отсекаем клиентом по системе якоря — однако список страниц мог
    быть ограничен max_pages, поэтому строго совпадаем по флагу only_system)."""
    skey = _equip_scan_key(anchor_name, radius_ly, only_system)
    want_anchor = str(anchor_name or "").strip().lower()
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        rows = con.execute(
            "SELECT anchor_name, x, y, z, radius_ly, only_system, fetched_at "
            "FROM equip_area_scans WHERE only_system=?",
            (1 if only_system else 0,)).fetchall()
        best = None
        for r in rows:
            if str(r[0]).strip().lower() != want_anchor:
                continue
            if not only_system and float(r[4] or 0) + 1e-6 < float(radius_ly):
                continue
            age = _iso_age_s(r[6])
            if age is None or age < -60 or age > ttl_s:
                continue
            key = (abs(float(r[4] or 0) - float(radius_ly)), str(r[6]))
            if best is None or key < best[0]:
                best = (key, {"anchor_name": r[0], "x": r[1], "y": r[2], "z": r[3],
                              "radius_ly": r[4], "only_system": bool(r[5]),
                              "fetched_at": r[6], "scan_key": skey})
        return best[1] if best else None
    finally:
        con.close()


def equip_fetch_joined(db_path: Path, kind: str) -> list[dict]:
    """Все записи наличия (модульной или корабельной) с параметрами станции
    плоскими dict-ами — дальше фильтрация чистым движком без SQL."""
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        con.row_factory = sqlite3.Row
        if kind == "module":
            sql = (
                "SELECT s.*, m.symbol AS item_symbol, m.name AS item_name, "
                "m.cls AS item_cls, m.rating AS item_rating, m.price AS item_price, "
                "m.arc_price AS item_arc_price, "
                "m.category AS item_category, m.ship_restriction AS ship_restriction "
                "FROM equip_modules m JOIN equip_stations s ON s.market_id=m.market_id")
        else:
            sql = (
                "SELECT s.*, sh.ship_name AS item_ship_name, "
                "sh.ship_symbol AS item_ship_symbol, sh.price AS item_price "
                "FROM equip_ships sh JOIN equip_stations s ON s.market_id=sh.market_id")
        return [dict(r) for r in con.execute(sql).fetchall()]
    finally:
        con.close()


def equip_station_coords_for_name(db_path: Path, system_name: str) -> tuple | None:
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        row = con.execute(
            "SELECT x, y, z FROM equip_stations WHERE LOWER(system_name)=LOWER(?) "
            "AND x IS NOT NULL AND y IS NOT NULL AND z IS NOT NULL LIMIT 1",
            (str(system_name or "").strip(),)).fetchone()
        if row:
            return (float(row[0]), float(row[1]), float(row[2]))
        return None
    finally:
        con.close()


def equip_stations_list(db_path: Path) -> list[dict]:
    """Все кэшированные станции плоскими dict-ами с РАЗОБРАННЫЙМ services
    (список строк; NULL/пусто/битый JSON в БД -> []). Для офлайн-поиска
    Material Trader (app/material_trader.py) и других локальных выборок —
    0 сетевых вызовов."""
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT market_id, name, system_name, system_id64, x, y, z, "
            "economy, station_type, outfitting_updated_at, source_synced_at, "
            "services_json FROM equip_stations").fetchall()
    finally:
        con.close()
    out = []
    for r in rows:
        d = dict(r)
        raw = d.pop("services_json", None)
        services = []
        if raw:
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = []
            if isinstance(parsed, list):
                services = [str(x).strip() for x in parsed
                            if isinstance(x, str) and str(x).strip()]
        d["services"] = services
        out.append(d)
    return out


def equip_stats(db_path: Path) -> dict:
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        st = con.execute("SELECT COUNT(*), COUNT(DISTINCT LOWER(system_name)) FROM equip_stations").fetchone()
        mo = con.execute("SELECT COUNT(*) FROM equip_modules").fetchone()[0]
        sh = con.execute("SELECT COUNT(*) FROM equip_ships").fetchone()[0]
        return {"stations": int(st[0]), "systems": int(st[1] or 0),
                "module_rows": int(mo), "ship_rows": int(sh)}
    finally:
        con.close()


# ------------------------------------------------- быстрый режим экономики
# Вердикт этапа 01 §1.4 (задача 2A): fast_markets/fast_prices в local_cache.db.
# Ключевые правила: PK по именам (арбитраж G); market_id — атрибут с индексом
# (пространство игрового MarketID, НИКОГДА из player_station_id); price_ts —
# время рынка в ИСТОЧНИКЕ (nullable), fetched_at — время скачивания (раздельно);
# шапка станции БЕЗ рынка НЕ пишется; только актуальный срез (REPLACE по станции);
# одна транзакция на ВЫЗОВ upsert_fast_prices (N-4 QA-plan-r1).


def _fast_int(v):
    """Целое из int/digit-str/целого float; bool/мусор -> None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and float(v).is_integer():
        return int(v)
    if isinstance(v, str) and v.strip().isdigit():
        return int(v.strip())
    return None


def _fast_norm_ts(v):
    """Метка времени источника -> ISO Z (вердикт §1.4 правило 2: guard '>='
    над TEXT корректен только при едином формате). Spansh market_updated_at
    уже ISO; EDSM 'YYYY-MM-DD HH:MM:SS' -> ISO Z. Непарсимое/пустое -> None
    (честная метка «время рынка неизвестно»; fetched_at под свежесть НЕ
    подставляется)."""
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    if " " in s and "T" not in s:
        s = s.replace(" ", "T", 1)
    if not s.endswith("Z") and "+" not in s[10:]:
        s += "Z"
    try:
        datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return s


def _fast_pads_int(landing_pads):
    """{"large","medium","small": bool|None} -> (pads_large, pads_medium,
    pads_small) со значениями 1/0/None (как equip_stations)."""
    if not isinstance(landing_pads, dict):
        return None, None, None
    out = []
    for size in ("large", "medium", "small"):
        v = landing_pads.get(size)
        out.append(1 if v is True else (0 if v is False else None))
    return tuple(out)


def upsert_fast_prices(db_path: Path, systems: list,
                       fetched_at: str | None = None,
                       source: str = "unknown") -> dict:
    """Атомарно сохраняет ПОЛНЫЕ срезы рынков станций быстрого режима
    (вердикт §1.4 API-1; одна транзакция `with con:` на вызов).

    Вход — список систем в форме region_cache: systems[].stations[] с полями
    id(=market_id)/name/type/landing_pads/market_update_time/
    prohibited_commodities/commodities[{symbol,buy_price,sell_price,demand,
    supply}]; опционально x/y/z (координаты системы из record.system_*).

    Правила (вердикт §1.4): станция БЕЗ commodities — шапка НЕ пишется
    (правило 3); market_id/system_id64/type/пады/координаты — COALESCE
    (частичный источник не затирает известное); price_ts обновляется только
    если новое >= старого ИЛИ старое NULL (защита отката метки);
    fetched_at/source — всегда новые; fast_prices заменяются ПОЛНЫМ срезом
    станции (DELETE + INSERT). Немаппящееся symbol-имя пишется КАК ЕСТЬ
    (строка НЕ отбрасывается — вердикт §1.2). prohibited_json — явный
    список пишется json.dumps, «список не предоставлен» (None/отсутствие/
    мусор) — литерал 'null': читатель различает «неизвестно» и явный
    пустой «чистый» список (follow-up ревью 05, вердикт §1.6 п.2)."""
    ts = fetched_at or _now_iso()
    src = str(source or "unknown")
    mkt_rows = []
    price_rows = []
    pair_keys = set()
    for sysrec in systems or []:
        if not isinstance(sysrec, dict):
            continue
        sys_name = str(sysrec.get("name") or "").strip()
        if not sys_name:
            continue
        skey = sys_name.lower()
        sys_id64 = _fast_int(sysrec.get("id64"))
        for st in sysrec.get("stations") or []:
            if not isinstance(st, dict):
                continue
            st_name = str(st.get("name") or "").strip()
            if not st_name:
                continue
            coms = [c for c in (st.get("commodities") or [])
                    if isinstance(c, dict)]
            if not coms:
                continue  # станция без данных рынка — пропуск (правило 3)
            stkey = st_name.lower()
            mid = _fast_int(st.get("id"))
            if mid is None:
                mid = _fast_int(st.get("market_id"))
            if mid is None:
                mid = _fast_int(st.get("marketId"))  # сырой EDSM-контракт
            pl, pm, ps = _fast_pads_int(st.get("landing_pads"))
            prohibited = st.get("prohibited_commodities")
            mkt_rows.append((
                skey, stkey, sys_name, st_name, mid,
                sys_id64 if sys_id64 is not None
                else _fast_int(st.get("system_id64")),
                st.get("type") if isinstance(st.get("type"), str) else None,
                pl, pm, ps,
                _fnum(st.get("x")), _fnum(st.get("y")), _fnum(st.get("z")),
                _fast_norm_ts(st.get("market_update_time")), ts, src,
                # Follow-up ревью 05 (дыра R2-01/R2-02): явный список —
                # json.dumps; список НЕ предоставлен (None/отсутствие/мусор) —
                # литерал 'null' («неизвестно» ≠ «чисто», вердикт §1.6 п.2).
                # 'null' — валидный JSON-текст; колонка NOT NULL DEFAULT '[]'
                # не меняется (читатель: 'null' -> None/«неизвестно»).
                json.dumps([str(x) for x in prohibited
                            if str(x or "").strip()], ensure_ascii=False)
                if isinstance(prohibited, list) else "null",
            ))
            pair_keys.add((skey, stkey))
            for c in coms:
                sym = str(c.get("symbol") or c.get("name") or "").strip()
                if not sym:
                    continue
                price_rows.append((
                    skey, stkey, sym,
                    _fast_int(c.get("buy_price")),
                    _fast_int(c.get("sell_price")),
                    _fast_int(c.get("demand")),
                    _fast_int(c.get("supply")),
                    ts, src))
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        with con:
            if mkt_rows:
                con.executemany(
                    """INSERT INTO fast_markets (
                        system_key, station_key, system_name, station_name,
                        market_id, system_id64, station_type,
                        pads_large, pads_medium, pads_small, x, y, z,
                        price_ts, fetched_at, source, prohibited_json
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(system_key, station_key) DO UPDATE SET
                        system_name=excluded.system_name,
                        station_name=excluded.station_name,
                        market_id=COALESCE(excluded.market_id,
                                           fast_markets.market_id),
                        system_id64=COALESCE(excluded.system_id64,
                                             fast_markets.system_id64),
                        station_type=COALESCE(excluded.station_type,
                                              fast_markets.station_type),
                        pads_large=COALESCE(excluded.pads_large,
                                            fast_markets.pads_large),
                        pads_medium=COALESCE(excluded.pads_medium,
                                             fast_markets.pads_medium),
                        pads_small=COALESCE(excluded.pads_small,
                                            fast_markets.pads_small),
                        x=COALESCE(excluded.x, fast_markets.x),
                        y=COALESCE(excluded.y, fast_markets.y),
                        z=COALESCE(excluded.z, fast_markets.z),
                        price_ts=CASE
                            WHEN fast_markets.price_ts IS NULL
                                THEN excluded.price_ts
                            WHEN excluded.price_ts IS NULL
                                THEN fast_markets.price_ts
                            WHEN excluded.price_ts >= fast_markets.price_ts
                                THEN excluded.price_ts
                            ELSE fast_markets.price_ts END,
                        fetched_at=excluded.fetched_at,
                        source=excluded.source,
                        prohibited_json=excluded.prohibited_json""",
                    mkt_rows)
            if pair_keys:
                con.executemany(
                    "DELETE FROM fast_prices WHERE system_key=? "
                    "AND station_key=?", sorted(pair_keys))
            if price_rows:
                con.executemany(
                    "INSERT OR REPLACE INTO fast_prices "
                    "(system_key, station_key, symbol, buy_price, sell_price, "
                    " demand, supply, fetched_at, source) "
                    "VALUES (?,?,?,?,?,?,?,?,?)", price_rows)
    finally:
        con.close()
    return {"markets": len(mkt_rows), "prices": len(price_rows)}


def query_fast_prices(db_path: Path, system_names=None, symbols=None,
                      market_ids=None, max_age_h=None, limit=None) -> list:
    """Чтение для движков (вердикт §1.4 API-2): плоские dict-строки
    fast_prices JOIN fast_markets. Фильтры system_names/symbols/market_ids —
    IN-чанками по 400 (образец market_store.load_fresh). max_age_h отсекает
    по price_ts: строка с price_ts NULL при заданном max_age_h НЕ проходит
    («свежесть неизвестна» — честная семантика). Возраст считается по
    _iso_age_s (naive -> UTC, как везде в проекте)."""
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        con.row_factory = sqlite3.Row
        sql = ("SELECT m.system_name, m.station_name, m.market_id, "
               "m.price_ts, m.fetched_at, m.source, p.symbol, p.buy_price, "
               "p.sell_price, p.demand, p.supply FROM fast_prices p "
               "JOIN fast_markets m ON m.system_key=p.system_key "
               "AND m.station_key=p.station_key")
        where = []
        args = []

        def _chunks(values):
            values = list(values)
            for i in range(0, len(values), 400):
                yield values[i:i + 400]

        if system_names:
            names = [str(x).strip().lower() for x in system_names
                     if str(x or "").strip()]
            for chunk in _chunks(names):
                where.append("m.system_key IN (%s)" % ",".join("?" * len(chunk)))
                args.extend(chunk)
        if symbols:
            syms = [str(x).strip() for x in symbols if str(x or "").strip()]
            for chunk in _chunks(syms):
                where.append("p.symbol IN (%s)" % ",".join("?" * len(chunk)))
                args.extend(chunk)
        if market_ids:
            mids = [m for m in (_fast_int(x) for x in market_ids)
                    if m is not None]
            for chunk in _chunks(mids):
                where.append("m.market_id IN (%s)" % ",".join("?" * len(chunk)))
                args.extend(chunk)
        if max_age_h is not None:
            where.append("m.price_ts IS NOT NULL")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY m.system_key, m.station_key, p.symbol"
        rows = [dict(r) for r in con.execute(sql, args).fetchall()]
        if max_age_h is not None:
            limit_s = float(max_age_h) * 3600.0
            kept = []
            for r in rows:
                age = _iso_age_s(r["price_ts"])
                if age is not None and age <= limit_s:
                    kept.append(r)
            rows = kept
        if limit is not None:
            rows = rows[:int(limit)]
        return rows
    finally:
        con.close()


def fast_market_age_hours(db_path: Path, system_name: str,
                          station_name: str | None = None,
                          market_id=None) -> float | None:
    """Возраст цены станции в ЧАСАХ по price_ts (вердикт §1.4 API-3).
    None: нет записи / price_ts NULL / битая метка (позже now+1 день — окно
    валидности как data_layer.UPDATE_TIME_MAX_OFFSET). Древний рынок (2024 г.)
    — валидная метка, просто устаревшая: возвращается большой возраст, НЕ None
    (E2 §5.2: честнее показать «данные старые», чем потерять станцию).
    Станция выбирается по (system, station) либо по (system, market_id),
    иначе — самая свежая по fetched_at в системе."""
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        skey = str(system_name or "").strip().lower()
        if not skey:
            return None
        sql = "SELECT price_ts FROM fast_markets WHERE system_key=?"
        args = [skey]
        if station_name and str(station_name).strip():
            sql += " AND station_key=?"
            args.append(str(station_name).strip().lower())
        else:
            mid = _fast_int(market_id)
            if mid is not None:
                sql += " AND market_id=?"
                args.append(mid)
        sql += " ORDER BY fetched_at DESC LIMIT 1"
        row = con.execute(sql, args).fetchone()
        if not row:
            return None
        age_s = _iso_age_s(row[0])
        if age_s is None or age_s < -86400.0:
            return None
        return age_s / 3600.0
    finally:
        con.close()


def find_fresh_fast_system(db_path: Path, system_name: str,
                           ttl_s: float = 1800.0) -> dict | None:
    """Есть ли в fast_markets запись системы, свежая по ВРЕМЕНИ СКАЧИВАНИЯ
    (fetched_at) — решение «не качать систему заново раньше ttl_s»
    (quick_check_ttl_min; вердикт §1.1/§1.4 API-4). Возвращает
    {"fetched_at", "price_ts", "markets": число станций системы} или None.
    Битая/будущая метка fetched_at -> None (не «свежая»)."""
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        skey = str(system_name or "").strip().lower()
        if not skey:
            return None
        n = con.execute(
            "SELECT COUNT(*) FROM fast_markets WHERE system_key=?",
            (skey,)).fetchone()[0]
        row = con.execute(
            "SELECT price_ts, fetched_at FROM fast_markets WHERE system_key=? "
            "ORDER BY fetched_at DESC LIMIT 1", (skey,)).fetchone()
        if not row:
            return None
        age = _iso_age_s(row[1])
        if age is None or age < 0 or age > float(ttl_s):
            return None
        return {"fetched_at": row[1], "price_ts": row[0], "markets": int(n)}
    finally:
        con.close()


def prune_fast_cache(db_path: Path, max_age_s: float = 7 * 24 * 3600,
                     max_rows: int = 400_000,
                     vacuum_threshold: int = 50_000) -> dict:
    """Очистка fast_* (вердикт §1.4 API-5): удаление по fetched_at старше
    max_age_s (дефолт 7 суток); лимит строк max_rows (дефолт 400 тыс. —
    удаление САМЫХ СТАРЫХ батчами fetched_at до порога); VACUUM только если
    удалено больше vacuum_threshold строк (VACUUM дорог — полное переписывание
    файла; в WAL-режиме допустим вне транзакции). Запускается только после
    успешного upsert (в offline НЕ запускается — это запись; N-11 QA-plan-r1:
    триггер — после успешного сетевого upsert в hybrid / после прогона
    fetch_region в sync_first)."""
    cutoff = (datetime.now(timezone.utc)
              - timedelta(seconds=float(max_age_s))
              ).strftime("%Y-%m-%dT%H:%M:%SZ")
    deleted_p = 0
    deleted_m = 0
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        with con:
            cur = con.execute("DELETE FROM fast_prices WHERE fetched_at < ?",
                              (cutoff,))
            deleted_p += max(cur.rowcount, 0)
            cur = con.execute("DELETE FROM fast_markets WHERE fetched_at < ?",
                              (cutoff,))
            deleted_m += max(cur.rowcount, 0)
            guard = 0
            while guard < 1000:
                count = con.execute(
                    "SELECT COUNT(*) FROM fast_prices").fetchone()[0]
                if count <= int(max_rows):
                    break
                batch = con.execute(
                    "SELECT fetched_at FROM fast_prices "
                    "ORDER BY fetched_at ASC LIMIT 1").fetchone()
                if not batch or not batch[0]:
                    break
                cur = con.execute(
                    "DELETE FROM fast_prices WHERE fetched_at <= ?",
                    (batch[0],))
                deleted_p += max(cur.rowcount, 0)
                cur = con.execute(
                    "DELETE FROM fast_markets WHERE fetched_at <= ?",
                    (batch[0],))
                deleted_m += max(cur.rowcount, 0)
                guard += 1
            left = con.execute(
                "SELECT COUNT(*) FROM fast_prices").fetchone()[0]
        vacuumed = (deleted_p + deleted_m) > int(vacuum_threshold)
        if vacuumed:
            con.execute("VACUUM")
        return {"deleted_prices": deleted_p, "deleted_markets": deleted_m,
                "rows_left": int(left), "vacuumed": vacuumed}
    finally:
        con.close()


def fast_stats(db_path: Path) -> dict:
    """Диагностика быстрого кэша (вердикт §1.4 API-6; образец equip_stats):
    строки/станции/системы/самый старый fetched_at — раздувание видно до
    потолка БД (E2 §5.6)."""
    con = _connect(db_path)
    try:
        _ensure_schema(con)
        m = con.execute(
            "SELECT COUNT(*), COUNT(DISTINCT system_key), MIN(fetched_at) "
            "FROM fast_markets").fetchone()
        p = con.execute("SELECT COUNT(*) FROM fast_prices").fetchone()[0]
        return {"markets": int(m[0] or 0), "prices": int(p),
                "systems": int(m[1] or 0), "oldest_fetched_at": m[2]}
    finally:
        con.close()