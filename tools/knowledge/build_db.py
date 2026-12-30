"""Пересборка knowledge/ed.db: синхронизация источников + полная сборка БД (один конвейер).

Запуск: python tools/knowledge/build_db.py [--skip-fetch]
  SYNC (без --skip-fetch): переиспользование tools/sync — fetch_ships, fetch_modules,
  fetch_economy (скачивание в data/).
  BUILD: knowledge/ed.db.tmp -> схема -> вставки -> PRAGMA foreign_key_check
  -> acceptance (fail-fast) -> VACUUM -> os.replace -> knowledge/ed.db.
  Изоляция (вердикт 04 W1-B): при заданном ED_TRADER_USER_DATA выходы
  (ed.db/ed.db.tmp/лок) — под профилем (<user_data_root>/knowledge); датасеты и
  снимки читаются «сначала профиль, репозиторий-fallback» (_data_path/
  _snapshots_dir); env не задан — всё репозиторное, как прежде.
  LOCKS (ED-33): вся пересборка обёрнута в межпроцессный lockfile
  <KNOWLEDGE>/ed.db.lock (os.open O_CREAT|O_EXCL + JSON {pid, token, started_at};
  stale-detection по возрасту >LOCK_MAX_AGE_S или мёртвому PID). Busy: до
  LOCK_WAIT_S секунд повтор, затем DbLockBusyError (rc=1, понятный текст) —
  гонка двух пересборок (sync-автопересборка / DbRebuildWorker / run_all)
  исключена: os.replace атомарен, но параллельная запись ed.db.tmp — нет.

Правила: docs/db-rules.md — MD-источник истины, БД производный кэш; provenance
(source/verified_at) в каждой строке; пересборка идемпотентна; проза в БД не тащится
(правило 4: описательные поля ukDiscript/info из датасетов отбрасываются).
verified_at: для статики — дата последней синхронизации источника (data/sync_state.json);
для экономики — поле date дампа Spansh (не дата запуска).
Stdlib only. Коды возврата: 0 — успех; 1 — сбой синхронизации, acceptance или
лок занят другим процессом (DbLockBusyError).
"""
import argparse
import csv
import hashlib
import json
import os
import sqlite3
import sys
import time
import zlib
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "sync"))
import sync_common as sc

SOURCE_TAG = "ed_db"
# Контракт изоляции (вердикт 04 W1-B, инцидент [35]): при заданном
# ED_TRADER_USER_DATA выходы пересборки (ed.db, ed.db.tmp, lockfile) — под
# профилем; репозиторий только чтение. Env не задан (продакшн/дистрибутив) —
# поведение без изменений (всё репозиторное). Дatasets и снимки экономики
# читаются «сначала профиль, репозиторий-fallback» (_data_path/_snapshots_dir):
# канонический источник остаётся репозиторным data/; подпроцессы fetch пишут
# свои выгрузки в профиль (sc.DATA под env — профильный).
KNOWLEDGE = (sc.user_data_root() / "knowledge" if sc.ISOLATION_ACTIVE
             else ROOT / "knowledge")
DB = KNOWLEDGE / "ed.db"
DB_TMP = KNOWLEDGE / "ed.db.tmp"
SNAPSHOTS = sc.DATA / "economy" / "snapshots"


def _data_path(rel):
    """Путь чтения датасета: sc.data_read_path — «сначала профиль,
    репозиторий-fallback» (контракт W1-B; канонический источник датасетов —
    репозиторный data/; под env профильный DATA уважает и подмену в тестах)."""
    return sc.data_read_path(rel)


def _snapshots_dir():
    """Каталог чтения снимков Spansh: SNAPSHOTS (под env — профильный, туда
    fetch_economy пишет снимки) первым; пустой/отсутствующий профильный —
    репозиторные снимки (канонический источник)."""
    if SNAPSHOTS.is_dir() and any(SNAPSHOTS.glob("*/*.json")):
        return SNAPSHOTS
    repo_snap = ROOT / "data" / "economy" / "snapshots"
    if repo_snap.is_dir():
        return repo_snap
    return SNAPSHOTS

# Ключи варианта модуля coriolis, у которых есть собственные колонки;
# остальные поля уходят в extra_json.
MODULE_KEYS = {"symbol", "grp", "id", "class", "rating", "cost", "mass", "power",
               "integrity", "damage", "range", "falloff", "mount", "edID", "eddbID",
               "name", "ukName"}
# Прозаические поля датасета — в БД не переносятся (правило 4 db-rules).
MODULE_PROSE = {"ukDiscript", "info", "notes"}

# Кросс-валидация EDCommons <-> coriolis (вердикт 01 §6): поле ships (EDCommons,
# канон) -> ключ coriolis properties. Порог — строгое равенство (допуск 1e-9):
# величины целые игровые, относительный % порог замаскировал бы реальный патч.
HULL_XVAL_FIELDS = (
    ("base_armour", "baseArmour"),
    ("hull_mass_t", "hullMass"),
    ("hardness", "hardness"),
    ("speed_ms", "speed"),
    ("boost_ms", "boost"),
    ("base_shield_mj", "baseShieldStrength"),
    ("mass_lock", "masslock"),
    ("pitch_dps", "pitch"),
    ("roll_dps", "roll"),
    ("yaw_dps", "yaw"),
    ("crew", "crew"),
)

SCHEMA = """
CREATE TABLE ships (
    id                   TEXT PRIMARY KEY,          -- journal id, напр. 'adder'
    journal_symbol       TEXT,
    fdev_id              INTEGER,
    name                 TEXT NOT NULL,
    manufacturer         TEXT,
    pad_size             TEXT,
    hull_mass_t          REAL,
    base_armour          REAL,
    base_shield_mj       REAL,
    hardness             REAL,
    heat_capacity        REAL,                       -- coriolis properties.heatCapacity (49/49: python=300, adder=170,
                                                     -- anaconda=334); field-level provenance: значение — из coriolis,
                                                     -- строка — из EDCommons (ships.source); вердикт 01 §4.2
    speed_ms             REAL,
    boost_ms             REAL,
    pitch_dps            REAL,
    roll_dps             REAL,
    yaw_dps              REAL,
    crew                 INTEGER,
    mass_lock            INTEGER,
    retail_cost_cr       INTEGER,
    fuel_tank_t          REAL,
    cargo_max_t          INTEGER,
    native_sco_optimised INTEGER,                   -- 0/1
    release_era          TEXT,
    certainty            TEXT,
    slots_summary        TEXT,
    core_slots_json      TEXT,
    optional_slots_json  TEXT,
    hardpoints_json      TEXT,
    utilities            INTEGER,
    quirks_json          TEXT,
    game_version         TEXT,                      -- из evidence датасета, напр. '4.5.x'
    source               TEXT NOT NULL,
    verified_at          TEXT NOT NULL              -- ISO YYYY-MM-DD
);

CREATE TABLE ship_bulkheads (
    ship_id     TEXT NOT NULL REFERENCES ships (id), -- ключ coriolis-обёртки == ships.id (49/49); НЕ имя файла
    id          TEXT NOT NULL,                       -- coriolis bulkhead id ('bO'..'bS', 'ba'-'be', '6R'-'6W')
    name        TEXT NOT NULL,                       -- EN-имя из источника (зеркало); name_ru в ed.db не вводится
    mass        REAL NOT NULL,                       -- тонны; Lightweight = 0 (реальные данные coriolis, НОЛЬ, не NULL)
    hullboost   REAL NOT NULL,                       -- сырое значение (доля прибавки); итоговая броня = base_armour * (1 + hullboost)
                                                     -- — EDCD/coriolis Calculations.js:616; игровая сверка — CLIENT_CHECKS этапа 02
    cost_cr     INTEGER NOT NULL,                    -- у Lightweight Alloy = 0 (реальные данные, НОЛЬ, не NULL)
    kinres      REAL,                                -- резисты: ключи coriolis дословно; nullable осознанно
    thermres    REAL,                                -- (устойчивое зеркалирование будущего апстрима)
    explres     REAL,
    causres     REAL,
    edid        INTEGER,                             -- FDev id
    eddbid      INTEGER,                             -- нормализация при импорте: eddbID == 0 -> NULL
                                                     -- (итог NULL: 57 из 247 = 52 key-absent + 5 == 0 у python_nx)
    symbol      TEXT,                                -- NULL у 236 из 247 (заполнен только у anaconda2/explorer_nx)
    source      TEXT NOT NULL,                       -- 'data/coriolis/ships/<файл>.json' (относительный путь проекта)
    verified_at TEXT NOT NULL,                       -- дата синка coriolis-датасета (sync_state: coriolis_modules),
                                                     -- НЕ дата запуска сборки
    PRIMARY KEY (ship_id, id)
);
CREATE INDEX idx_ship_bulkheads_symbol ON ship_bulkheads (symbol);

CREATE TABLE modules (
    category   TEXT NOT NULL CHECK (category IN ('hardpoint','standard','internal')),
    grp        TEXT NOT NULL,                       -- группа coriolis, напр. 'bl'
    id         TEXT NOT NULL,                       -- id варианта внутри группы
    symbol     TEXT NOT NULL,                       -- symbol модуля (не уникален: 48 дублей)
    name       TEXT,
    class      INTEGER,
    rating     TEXT,
    mount      TEXT,                                -- hardpoints: 'F'=Fixed/'G'=Gimbal/'T'=Turret
    cost       INTEGER,
    mass       REAL,
    power      REAL,
    integrity  REAL,
    damage     REAL,
    rng        REAL,                                -- 'range' из датасета
    falloff    REAL,
    edid       INTEGER,
    eddbid     INTEGER,
    extra_json TEXT,                                -- прочие поля варианта (damagedist, clip, ammo...)
    source     TEXT NOT NULL,
    verified_at TEXT NOT NULL,
    PRIMARY KEY (category, grp, id)
);
CREATE INDEX idx_modules_symbol ON modules (symbol);

CREATE TABLE ship_slots (
    ship          TEXT NOT NULL,                    -- symbol корабля coriolis, напр. 'adder'
    slot_category TEXT NOT NULL,                    -- hardpoints/standard/internal
    slot_index    INTEGER NOT NULL,
    slot_name     TEXT,
    slot_class    INTEGER,
    eligible_json TEXT,                             -- ограничения совместимости, если есть
    source        TEXT NOT NULL,
    verified_at   TEXT NOT NULL,
    PRIMARY KEY (ship, slot_category, slot_index)
);

CREATE TABLE fdev_outfitting (
    id          INTEGER PRIMARY KEY,
    symbol      TEXT,
    category    TEXT,
    name        TEXT,
    mount       TEXT,
    guidance    TEXT,
    ship        TEXT,
    class       INTEGER,
    rating      TEXT,
    entitlement TEXT,
    source      TEXT NOT NULL,
    verified_at TEXT NOT NULL
);
CREATE INDEX idx_outfitting_symbol ON fdev_outfitting (symbol);
CREATE INDEX idx_outfitting_ship ON fdev_outfitting (ship);

CREATE TABLE fdev_shipyard (
    id          INTEGER PRIMARY KEY,
    symbol      TEXT,
    name        TEXT,
    entitlement TEXT,
    source      TEXT NOT NULL,
    verified_at TEXT NOT NULL
);

CREATE TABLE fdev_commodity (
    id          INTEGER PRIMARY KEY,
    symbol      TEXT,
    category    TEXT,
    name        TEXT,
    source      TEXT NOT NULL,
    verified_at TEXT NOT NULL
);

CREATE TABLE fdev_economy (
    id          TEXT PRIMARY KEY,                   -- напр. '$economy_Agri;'
    name        TEXT,
    source      TEXT NOT NULL,
    verified_at TEXT NOT NULL
);

CREATE TABLE econ_systems (
    id64               INTEGER PRIMARY KEY,
    name               TEXT NOT NULL,
    x                  REAL,
    y                  REAL,
    z                  REAL,
    allegiance         TEXT,
    government         TEXT,
    primary_economy    TEXT,
    secondary_economy  TEXT,
    security           TEXT,
    population         INTEGER,
    controlling_faction TEXT,
    controlling_power  TEXT,
    body_count         INTEGER,
    data_date          TEXT NOT NULL,              -- поле date дампа Spansh
    source             TEXT NOT NULL,
    verified_at        TEXT NOT NULL
);

CREATE TABLE econ_factions (
    system_id64 INTEGER NOT NULL REFERENCES econ_systems (id64),
    name        TEXT NOT NULL,
    allegiance  TEXT,
    government  TEXT,
    influence   REAL,
    state       TEXT,
    source      TEXT NOT NULL,
    verified_at TEXT NOT NULL,
    PRIMARY KEY (system_id64, name)
);

CREATE TABLE econ_markets (
    system_id64         INTEGER NOT NULL REFERENCES econ_systems (id64),
    station_id          INTEGER NOT NULL,
    station_name        TEXT,
    station_type        TEXT,
    station_allegiance  TEXT,
    station_government  TEXT,
    controlling_faction TEXT,
    station_state       TEXT,
    pads_large          INTEGER,
    pads_medium         INTEGER,
    pads_small          INTEGER,
    economies_json      TEXT,
    market_update_time  TEXT,
    data_date           TEXT NOT NULL,
    source              TEXT NOT NULL,
    verified_at         TEXT NOT NULL,
    PRIMARY KEY (system_id64, station_id)
);

CREATE TABLE econ_commodities (
    system_id64 INTEGER NOT NULL,
    station_id  INTEGER NOT NULL,
    symbol      TEXT NOT NULL,
    commodity_id INTEGER,
    name        TEXT,
    category    TEXT,
    buy_price   INTEGER,
    sell_price  INTEGER,
    demand      INTEGER,
    supply      INTEGER,
    data_date   TEXT NOT NULL,
    source      TEXT NOT NULL,
    verified_at TEXT NOT NULL,
    PRIMARY KEY (system_id64, station_id, symbol),
    FOREIGN KEY (system_id64, station_id) REFERENCES econ_markets (system_id64, station_id)
);
CREATE INDEX idx_commodities_symbol ON econ_commodities (symbol);
"""


def _state_date(source):
    """Дата последней синхронизации источника из sync_state (YYYY-MM-DD) или ''."""
    ts = sc.read_state().get(source, {}).get("last_sync", "")
    return ts[:10] if ts else ""


def _file_date(path):
    return datetime.fromtimestamp(Path(path).stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%d")


def _rel(path):
    """Относительный путь проекта для provenance; пути ВНЕ репозитория
    (профиль при изоляции W1-B) — абсолютный posix-путь. ValueError здесь
    недопустим: под env выходы пересборки и снимки живут в профиле."""
    p = Path(path)
    try:
        return p.relative_to(ROOT).as_posix()
    except ValueError:
        return p.as_posix()


def _j(value):
    """Детерминированный JSON для *_json-колонок (None -> None)."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True) if value is not None else None


def _nz(value):
    """Пустая строка из CSV -> None."""
    return value if value not in ("", None) else None


def run_sync():
    """Этап SYNC: переиспользование модулей tools/sync. Бросает RuntimeError при сбое."""
    import fetch_ships
    import fetch_modules
    import fetch_economy
    results = {}
    for name, mod in (("ships", fetch_ships), ("modules", fetch_modules), ("economy", fetch_economy)):
        sc.log(SOURCE_TAG, "sync: %s" % name)
        results[name] = mod.main()
    if results["ships"] != 0 or results["modules"] != 0:
        raise RuntimeError("синхронизация не удалась: ships=%d modules=%d"
                           % (results["ships"], results["modules"]))
    if results["economy"] == 2:
        sc.log(SOURCE_TAG, "economy partial: продолжаем сборку по текущим снимкам", "WARN")
    elif results["economy"] != 0:
        raise RuntimeError("синхронизация экономики не удалась (rc=%d)" % results["economy"])


def load_ships():
    path = _data_path("ed_commons/ships.json")
    ships = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(ships, list) or not ships:
        raise ValueError("data/ed_commons/ships.json: ожидался непустой список")
    verified = _state_date("ed_commons_ships") or _file_date(path)
    src = _rel(path)
    heat = _coriolis_heat_map()
    rows = []
    for s in ships:
        evidence = s.get("evidence") or [{}]
        ev = evidence[0] if isinstance(evidence[0], dict) else {}
        rows.append((
            s["id"], s.get("journal_symbol"), s.get("fdev_id"), s["name"],
            s.get("manufacturer"), s.get("pad_size"), s.get("hull_mass_t"),
            s.get("base_armour"), s.get("base_shield_mj"), s.get("hardness"),
            heat.get(s["id"]),
            s.get("speed_ms"), s.get("boost_ms"), s.get("pitch_dps"),
            s.get("roll_dps"), s.get("yaw_dps"), s.get("crew"), s.get("mass_lock"),
            s.get("retail_cost_cr"), s.get("fuel_tank_t"), s.get("cargo_max_t"),
            1 if s.get("native_sco_optimised") else 0, s.get("release_era"),
            s.get("certainty"), s.get("slots_summary"),
            _j(s.get("core_slots")), _j(s.get("optional_slots")), _j(s.get("hardpoints")),
            s.get("utilities"), _j(s.get("quirks")),
            ev.get("game_version"), src, verified,
        ))
    return rows


def _coriolis_ship_files():
    """(path, ключ_обёртки, ship) по data/coriolis/ships/*.json: ship-slots.json
    исключён; ключ обёртки верхнего уровня == ships.id (49/49); сопоставление
    НИКОГДА не по имени файла (вердикт 01 §6: у 3 файлов ключ != stem файла —
    cobramkv/diamondback/panthermkii)."""
    root = _data_path("coriolis/ships")
    if not root.is_dir():
        raise ValueError("нет каталога кораблей coriolis: %s" % _rel(root))
    out = []
    for f in sorted(root.glob("*.json")):
        if f.name == "ship-slots.json":
            continue
        data = json.loads(f.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("coriolis ships %s: ожидался объект" % _rel(f))
        for key in sorted(data):
            out.append((f, key, data[key]))
    return out


def _coriolis_heat_map():
    """heatCapacity по кораблям (ключ обёртки == ships.id); пропуск -> None
    (ловится acceptance 'heat_capacity IS NOT NULL == 49')."""
    return {key: (ship.get("properties") or {}).get("heatCapacity")
            for _f, key, ship in _coriolis_ship_files()}


def load_ship_bulkheads():
    """Импорт брони корпусов из data/coriolis/ships/*.json (вердикт 01 §4.1).
    Нормализация eddbID == 0 -> NULL (0 не валидный EDDB id); Lightweight
    mass=0/cost=0 — НОЛЬ, не NULL; source — относительный путь проекта;
    verified_at — дата синка coriolis-датасета, НЕ дата запуска сборки."""
    root = _data_path("coriolis/ships")
    verified = _state_date("coriolis_modules") or _file_date(root)
    rows = []
    seen = set()
    for f, key, ship in _coriolis_ship_files():
        src = _rel(f)
        for v in ship.get("bulkheads") or []:
            vid = v.get("id")
            if vid is None:
                raise ValueError("bulkhead без id (корабль %s, %s)" % (key, src))
            pair = (key, vid)
            if pair in seen:
                raise ValueError("дубль пары bulkhead (ship_id=%s, id=%s) в %s"
                                 % (key, vid, src))
            seen.add(pair)
            eddbid = v.get("eddbID")
            if eddbid == 0:
                eddbid = None
            rows.append((
                key, vid, v.get("name"), v.get("mass"), v.get("hullboost"),
                v.get("cost"), v.get("kinres"), v.get("thermres"),
                v.get("explres"), v.get("causres"), v.get("edID"), eddbid,
                v.get("symbol"), src, verified,
            ))
    if not rows:
        raise ValueError("брони корпусов не распознаны: %s" % _rel(root))
    return rows


def cross_validate_hulls():
    """Fail-fast кросс-валидация EDCommons <-> coriolis (вердикт 01 §6): 11 полей
    на корабль, строгое равенство (допуск 1e-9). Пустое множество расхождений —
    сборка идёт; ЛЮБОЕ расхождение — сборка падает с отчётом; канонические
    значения EDCommons сохраняются (молчаливая замена coriolis-значениями
    запрещена). Ключи сопоставляются по обёртке == ships.id, не по имени файла."""
    edc_path = _data_path("ed_commons/ships.json")
    edc = json.loads(edc_path.read_text(encoding="utf-8"))
    cor = {}
    for f, key, ship in _coriolis_ship_files():
        if key in cor:
            raise RuntimeError("кросс-валидация EDCommons <-> coriolis: дубль ключа "
                               "обёртки '%s' (%s и %s)" % (key, _rel(cor[key][0]), _rel(f)))
        cor[key] = (f, ship)
    edc_ids = {s["id"] for s in edc}
    diffs = []
    only_edc = sorted(edc_ids - set(cor))
    only_cor = sorted(set(cor) - edc_ids)
    if only_edc:
        diffs.append("корабли только в EDCommons: %s" % ", ".join(only_edc))
    if only_cor:
        diffs.append("корабли только в coriolis: %s" % ", ".join(only_cor))
    for s in edc:
        sid = s["id"]
        if sid not in cor:
            continue
        props = cor[sid][1].get("properties") or {}
        for edf, corf in HULL_XVAL_FIELDS:
            ev, cv = s.get(edf), props.get(corf)
            if ev is None or cv is None:
                diffs.append("%s.%s: EDCommons=%r, coriolis=%r (пропуск значения)"
                             % (sid, edf, ev, cv))
            elif abs(float(ev) - float(cv)) > 1e-9:
                diffs.append("%s.%s: EDCommons=%r, coriolis=%r" % (sid, edf, ev, cv))
    if diffs:
        raise RuntimeError("кросс-валидация EDCommons <-> coriolis провалена "
                           "(расхождений: %d, порог — строгое равенство 1e-9):\n  - "
                           % len(diffs) + "\n  - ".join(diffs))
    sc.log(SOURCE_TAG,
           "кросс-валидация EDCommons <-> coriolis: OK (%d кораблей x %d полей)"
           % (len(edc), len(HULL_XVAL_FIELDS)))


def _fdev_symbol_names():
    """symbol -> name из outfitting.csv (для заполнения modules.name)."""
    path = _data_path("fdevids/outfitting.csv")
    names = {}
    if path.exists():
        with open(path, encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                if r.get("symbol") and r["symbol"] not in names:
                    names[r["symbol"]] = _nz(r.get("name"))
    return names


def load_modules():
    root = _data_path("coriolis/modules")
    name_map = _fdev_symbol_names()
    verified = _state_date("coriolis_modules") or _file_date(root)
    rows = []
    seen_symbols = set()
    dup_symbols = []
    for cat_dir, category in (("hardpoints", "hardpoint"), ("standard", "standard"),
                              ("internal", "internal")):
        d = root / cat_dir
        if not d.is_dir():
            raise ValueError("нет каталога модулей: %s" % _rel(d))
        for f in sorted(d.glob("*.json")):
            data = json.loads(f.read_text(encoding="utf-8"))
            src = _rel(f)
            for grp in sorted(data):
                variants = data[grp]
                if not isinstance(variants, list):
                    continue
                for v in variants:
                    sym = v.get("symbol")
                    if sym in seen_symbols:
                        dup_symbols.append(sym)
                    else:
                        seen_symbols.add(sym)
                    extra = {k: val for k, val in v.items()
                             if k not in MODULE_KEYS and k not in MODULE_PROSE}
                    name = v.get("name") or name_map.get(sym) or v.get("ukName")
                    rows.append((
                        category, grp, v.get("id"), sym, name,
                        v.get("class"), v.get("rating"), v.get("mount"),
                        v.get("cost"), v.get("mass"), v.get("power"), v.get("integrity"),
                        v.get("damage"), v.get("range"), v.get("falloff"),
                        v.get("edID"), v.get("eddbID"), _j(extra) if extra else None,
                        src, verified,
                    ))
    if not rows:
        raise ValueError("модули не распознаны: %s" % _rel(root))
    if dup_symbols:
        sc.log(SOURCE_TAG, "модули: %d дублей symbol (разные class/rating при одном symbol; "
               "естественный ключ — category+grp+id)" % len(dup_symbols), "WARN")
    return rows


def load_ship_slots():
    path = _data_path("coriolis/ships/ship-slots.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    verified = _state_date("coriolis_modules") or _file_date(path)
    src = _rel(path)
    rows = []
    for ship in sorted(data):
        if ship.startswith("_"):
            continue
        slots = (data[ship] or {}).get("slots") or {}
        for cat in ("hardpoints", "standard", "internal"):
            for i, slot in enumerate(slots.get(cat) or []):
                rows.append((ship, cat, i, slot.get("name"), slot.get("class"),
                             _j(slot.get("eligible")), src, verified))
    if not rows:
        raise ValueError("слоты не распознаны: %s" % src)
    return rows


def load_fdev_csv(filename, columns):
    path = _data_path("fdevids/" + filename)
    verified = _state_date("fdevids_csv") or _file_date(path)
    src = _rel(path)
    rows = []
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            rows.append(tuple(_nz(r.get(c)) for c in columns) + (src, verified))
    return rows


def load_economy_dumps():
    """Самый свежий дамп на систему: name -> (data_date, path, system)."""
    best = {}
    dumps_dir = _snapshots_dir()
    if not dumps_dir.is_dir():
        return {}
    for f in sorted(dumps_dir.glob("*/*.json")):
        try:
            system = json.loads(f.read_text(encoding="utf-8")).get("system") or {}
        except Exception as e:
            sc.log(SOURCE_TAG, "дамп %s не разобран (%s), пропущен" % (_rel(f), e), "WARN")
            continue
        name = system.get("name")
        if not name or system.get("id64") is None:
            continue
        date = system.get("date") or ""
        if name not in best or date > best[name][0]:
            best[name] = (date, f, system)
    return best


def load_economy(dumps):
    systems, factions, markets, commodities = [], [], [], []
    for name in sorted(dumps):
        date, path, system = dumps[name]
        src = _rel(path)
        verified = date[:10] if date else _file_date(path)
        data_date = date or verified
        id64 = system["id64"]
        coords = system.get("coords") or {}
        cf = system.get("controllingFaction")
        cf_name = cf.get("name") if isinstance(cf, dict) else cf
        systems.append((
            id64, system.get("name"), coords.get("x"), coords.get("y"), coords.get("z"),
            system.get("allegiance"), system.get("government"),
            system.get("primaryEconomy"), system.get("secondaryEconomy"),
            system.get("security"), system.get("population"),
            cf_name, system.get("controllingPower"), system.get("bodyCount"),
            data_date, src, verified,
        ))
        for fac in system.get("factions") or []:
            factions.append((id64, fac.get("name"), fac.get("allegiance"),
                             fac.get("government"), fac.get("influence"),
                             fac.get("state"), src, verified))
        for st in system.get("stations") or []:
            if st.get("id") is None:
                raise ValueError("станция без id в дампе %s: %s" % (src, st.get("name")))
            pads = st.get("landingPads") or {}
            mkt = st.get("market") or {}
            markets.append((
                id64, st["id"], st.get("name"), st.get("type"),
                st.get("allegiance"), st.get("government"),
                st.get("controllingFaction"), st.get("state"),
                pads.get("large"), pads.get("medium"), pads.get("small"),
                _j(st.get("economies")), mkt.get("updateTime"),
                data_date, src, verified,
            ))
            for c in mkt.get("commodities") or []:
                commodities.append((
                    id64, st["id"], c.get("symbol"), c.get("commodityId"),
                    c.get("name"), c.get("category"),
                    c.get("buyPrice"), c.get("sellPrice"),
                    c.get("demand"), c.get("supply"),
                    data_date, src, verified,
                ))
    return systems, factions, markets, commodities


def _synth_id64(name_key: str, used_ids: set) -> int:
    """Детерминированный отрицательный id64 (для систем кэша без валидного id64
    или при коллизии id64 у разных имён); не пересекается с положительными
    Spansh id64 и не повторяется среди себя (probe -1, -2...)."""
    cand = -(zlib.crc32(name_key.encode("utf-8")) & 0x7FFFFFFF) - 1
    while cand in used_ids:
        cand -= 1
    return cand


def _pad_int(value):
    return (1 if value else 0) if value is not None else None


def merge_region_caches(systems, markets, commodities, region_dir=None):
    """ADD-ONLY объединение JSON-кэшей региона (data/economy/region_*.json) с
    econ-таблицами из дампов Spansh.

    Дампы Spansh (снимки в data/economy/snapshots) — приоритетный источник и
    НИКОГДА не перезаписываются кэшем (существующие инварианты Sol целы); кэши
    добавляют только НОВЫЕ системы и НОВЫЕ станции уже известных систем.
    Дедуп станций — по имени без регистра внутри системы (разные id-пространства
    Spansh/EDSM у одной станции не плодят дубли) и по station_id (PK). Система
    идентифицируется по нормализованному имени — повторные встречи её в разных
    кэшах сливаются в один system_id64. Только записи в econ_markets имеют
    внешний ключ commodities -> markets: commodities добавляются строго для
    вставленных здесь станций с теми же (system_id64, station_id).

    Чистая функция: на вход и выход — списки кортежей длины схемы (17/16/13).
    """
    explicit_dir = region_dir is not None
    if explicit_dir:
        files = sorted(Path(region_dir).glob("region_*.json")) \
            if Path(region_dir).is_dir() else []
    else:
        # Пользовательские кэши (%LOCALAPPDATA% — приоритет по одноимённым файлам)
        # плюс старые проектные data/economy/region_*.json (обратная совместимость)
        legacy_d = Path(SNAPSHOTS).parent
        user_d = Path(sc.region_cache_dir())
        by_fname = {}
        for d in (legacy_d, user_d):
            if d.is_dir():
                for f in d.glob("region_*.json"):
                    by_fname[f.name] = f
        files = [by_fname[k] for k in sorted(by_fname)]
    systems = list(systems)
    markets = list(markets)
    commodities = list(commodities)
    if not files and explicit_dir:
        return systems, markets, commodities

    id64_by_name = {}
    used_sys_ids = set()
    st_names_by_sys = {}
    st_ids_by_sys = {}
    for row in systems:
        used_sys_ids.add(row[0])
        if row[1]:
            id64_by_name.setdefault(str(row[1]).strip().lower(), row[0])
    for m in markets:
        st_names_by_sys.setdefault(m[0], set()).add(str(m[2] or "").strip().lower())
        st_ids_by_sys.setdefault(m[0], set()).add(m[1])

    add_sys, add_mkts, add_coms = [], [], []
    for f in files:
        try:
            payload = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            sc.log(SOURCE_TAG, "кэш региона %s пропущен (%s)" % (f.name, e), "WARN")
            continue
        if not isinstance(payload, dict):
            continue
        meta = payload.get("meta") or {}
        try:
            src = _rel(f)
        except ValueError:
            src = str(f)
        file_date = _file_date(f)
        for sysrec in payload.get("systems") or []:
            if not isinstance(sysrec, dict):
                continue
            name = str(sysrec.get("name") or "").strip()
            if not name:
                continue
            nkey = name.lower()
            raw_id = sysrec.get("id64")
            cand_id = raw_id if isinstance(raw_id, int) and raw_id > 0 else None
            new_sys = nkey not in id64_by_name
            if new_sys:
                if cand_id is None or cand_id in used_sys_ids:
                    cand_id = _synth_id64(nkey, used_sys_ids)
                id64 = cand_id
            else:
                id64 = id64_by_name[nkey]
            sys_fetched = str(sysrec.get("fetched_at") or
                              meta.get("generated_at") or "").strip()
            sys_date = sys_fetched or (file_date or "")
            sys_ver = sys_date[:10] or file_date or ""
            if new_sys:
                coords = sysrec.get("coords") or {}
                add_sys.append((
                    id64, name, coords.get("x"), coords.get("y"), coords.get("z"),
                    None, None, None, None, None, None, None, None, None,
                    sys_date, src, sys_ver))
                id64_by_name[nkey] = id64
                used_sys_ids.add(id64)
                st_names_by_sys.setdefault(id64, set())
                st_ids_by_sys.setdefault(id64, set())
            used_st_ids = st_ids_by_sys.setdefault(id64, set())
            used_st_names = st_names_by_sys.setdefault(id64, set())
            for st in sysrec.get("stations") or []:
                if not isinstance(st, dict):
                    continue
                st_id = st.get("id")
                st_name = str(st.get("name") or "").strip()
                if not isinstance(st_id, int) or not st_name:
                    continue
                skey = st_name.lower()
                if st_id in used_st_ids or skey in used_st_names:
                    continue
                lp = st.get("landing_pads") or {}
                st_upd = st.get("market_update_time")
                st_date = str(st.get("data_date") or st_upd or sys_date or "").strip()
                st_ver = st_date[:10] or sys_ver
                add_mkts.append((
                    id64, st_id, st_name, st.get("type"), None, None, None, None,
                    _pad_int(lp.get("large")), _pad_int(lp.get("medium")),
                    _pad_int(lp.get("small")), None, st_upd,
                    st_date, src, st_ver))
                seen_syms = set()
                for c in st.get("commodities") or []:
                    if not isinstance(c, dict):
                        continue
                    sym = c.get("symbol")
                    if not sym or sym in seen_syms:
                        continue
                    seen_syms.add(sym)
                    add_coms.append((
                        id64, st_id, sym, None, c.get("name"), c.get("category"),
                        c.get("buy_price"), c.get("sell_price"),
                        c.get("demand"), c.get("supply"), st_date, src, st_ver))
                used_st_ids.add(st_id)
                used_st_names.add(skey)

    out_sys = sorted(systems + add_sys, key=lambda r: r[0])
    sc.log(SOURCE_TAG,
           "объединение с кэшами региона: +%d систем, +%d станций, "
           "+%d строк commodities (всего систем %d, станций %d)"
           % (len(add_sys), len(add_mkts), len(add_coms), len(out_sys),
              len(markets) + len(add_mkts)))
    return out_sys, markets + add_mkts, commodities + add_coms


TABLES = ("ships", "ship_bulkheads", "modules", "ship_slots", "fdev_outfitting",
          "fdev_shipyard", "fdev_commodity", "fdev_economy", "econ_systems",
          "econ_factions", "econ_markets", "econ_commodities")


def insert_all(conn, data):
    for table, rows in zip(TABLES, data):
        ncols = len(conn.execute("PRAGMA table_info(%s)" % table).fetchall())
        for i, row in enumerate(rows):
            if len(row) != ncols:
                raise ValueError("%s: строка %d имеет %d полей, схема ждёт %d"
                                 % (table, i, len(row), ncols))
        if not rows:
            sc.log(SOURCE_TAG, "таблица %s пуста (0 строк)" % table, "WARN")
            continue
        conn.executemany("INSERT INTO %s VALUES (%s)" % (table, ", ".join("?" * ncols)), rows)
        sc.log(SOURCE_TAG, "%s: %d строк" % (table, len(rows)))


def flat_error(exc, limit: int = 500) -> str:
    """Текст исключения В ОДНУ строку (свёртка всех переносов и пробелов).
    Acceptance-исключения несут список причин на последующих строках —
    старая обрезка до первой строки теряла их (инцидент 28.12.2026: в
    статусе ed_db оставалось только «acceptance провален:» без причин)."""
    return " ".join(str(exc).split())[:limit]


def acceptance(conn):
    """Acceptance-набор (правило 6 db-rules): fail-fast, расхождение = стоп."""
    fails = []

    def check(cond, msg):
        if not cond:
            fails.append(msg)

    def count(table):
        return conn.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]

    def scalar(sql):
        row = conn.execute(sql).fetchone()
        return row[0] if row else None

    n_ships = count("ships")
    check(n_ships == 49, "ships: %d строк, ожидается 49" % n_ships)
    check(conn.execute("SELECT 1 FROM ships WHERE id='adder' AND retail_cost_cr > 0").fetchone()
          is not None, "spot-check: корабль 'adder' с retail_cost_cr > 0 не найден")

    # Брони корпусов и теплоёмкость (вердикт 01 §10.1; наблюдение 2026-12-29:
    # 247 строк = 47x5 + anaconda2 x6 + explorer_nx x6; порог 240 = -2.8%).
    n_bulkheads = count("ship_bulkheads")
    check(n_bulkheads >= 240, "ship_bulkheads: %d строк, порог >= 240" % n_bulkheads)
    check(scalar("SELECT COUNT(*) FROM ship_bulkheads WHERE ship_id='python' AND id='bQ'"
                 " AND mass=53 AND hullboost=2.5 AND cost_cr=51280361") == 1,
          "spot-check: python bQ (Military Grade Composite) "
          "mass=53/hullboost=2.5/cost_cr=51280361 — не 1 строка")
    check(scalar("SELECT COUNT(*) FROM ship_bulkheads WHERE ship_id='adder'") == 5,
          "spot-check: у adder != 5 строк брони")
    check(scalar("SELECT COUNT(*) FROM ships WHERE heat_capacity IS NOT NULL") == 49,
          "ships.heat_capacity IS NOT NULL != 49")
    check(scalar("SELECT heat_capacity FROM ships WHERE id='python'") == 300,
          "spot-check: heat_capacity('python') != 300")
    check(scalar("SELECT heat_capacity FROM ships WHERE id='adder'") == 170,
          "spot-check: heat_capacity('adder') != 170")
    # Аномалия OI-9 (вердикт §3/§10.1): DBX Mirrored mass=26 импортируется КАК ЕСТЬ
    # (зеркало апстрима EDCD/coriolis-data); легитимное исправление апстрима должно
    # быть видно как изменение spot-check'а, а не «пропасть молча».
    check(scalar("SELECT COUNT(*) FROM ship_bulkheads "
                 "WHERE ship_id='diamondback_explorer' "
                 "AND name='Mirrored Surface Composite' AND mass=26") == 1,
          "spot-check: diamondback_explorer 'Mirrored Surface Composite' "
          "mass=26 — не 1 строка")

    n_mod = count("modules")
    check(n_mod >= 90, "modules: %d строк, порог >= 90" % n_mod)
    check(conn.execute("SELECT 1 FROM modules WHERE symbol='Hpt_BeamLaser_Fixed_Small' "
                       "AND cost > 0").fetchone() is not None,
          "spot-check: модуль 'Hpt_BeamLaser_Fixed_Small' с cost > 0 не найден")
    # P2 (вердикт 01 §12): acceptance-счётчик — явный 0.0 массы rf/fs применён
    # (UPDATE в build() выполняется до acceptance); пороги P1 не меняются.
    n_rf_fs_null = scalar("SELECT COUNT(*) FROM modules "
                          "WHERE mass IS NULL AND grp IN ('rf','fs')")
    check(n_rf_fs_null == 0,
          "modules: NULL mass в rf/fs = %s, ожидается 0 (P2)" % n_rf_fs_null)

    n_slots = count("ship_slots")
    check(n_slots >= 1000, "ship_slots: %d строк, порог >= 1000" % n_slots)
    check(scalar("SELECT COUNT(*) FROM ship_slots WHERE ship='adder'") == 22,
          "spot-check: у adder != 22 слотов")

    n_outf = count("fdev_outfitting")
    check(n_outf >= 1200, "fdev_outfitting: %d строк, порог >= 1200" % n_outf)
    check(count("fdev_shipyard") >= 49, "fdev_shipyard: %d строк, порог >= 49" % count("fdev_shipyard"))
    check(count("fdev_commodity") >= 250, "fdev_commodity: %d строк, порог >= 250" % count("fdev_commodity"))
    check(count("fdev_economy") >= 17, "fdev_economy: %d строк, порог >= 17" % count("fdev_economy"))

    check(count("econ_systems") >= 1, "econ_systems: пусто")
    n_sol_com = scalar("SELECT COUNT(*) FROM econ_commodities c "
                       "JOIN econ_systems s ON s.id64 = c.system_id64 WHERE s.name='Sol'") or 0
    # Порог — смоук-тест «данные economy есть», а не точный инвариант: набор
    # товаров Sol живёт (наблюдение 26–28.12.2026: 682–934 строки; станция-хаб
    # Galileo плавает между ~102 (salvage-состояние) и ~355 (полный торговый) —
    # дамп Spansh от 28.12.2026 с Galileo=102 давал итог 682 при полностью
    # исправных данных и ронял прежний порог 900).
    check(n_sol_com >= 500, "экономика Sol: %d строк commodities, порог >= 500" % n_sol_com)
    check(conn.execute("SELECT 1 FROM econ_commodities c "
                       "JOIN econ_systems s ON s.id64 = c.system_id64 "
                       "WHERE s.name='Sol' AND c.symbol='Gold' "
                       "AND c.buy_price > 0 AND c.sell_price > 0").fetchone() is not None,
          "spot-check: 'Gold' в Sol без buy/sell цен не найден")

    fk = conn.execute("PRAGMA foreign_key_check").fetchall()
    check(not fk, "PRAGMA foreign_key_check не пуст: %s" % (fk[:5],))

    if fails:
        raise RuntimeError("acceptance провален:\n  - " + "\n  - ".join(fails))


# --- ED-33: межпроцессный lock пересборки ed.db -------------------------------
# Три пути вызова (sync-автопересборка и DbRebuildWorker — subprocess через
# sync_service.rebuild_db; tools/sync/run_all.py — модульно build_db.build)
# могли наложить фиксированный ed.db.tmp. Лок: lockfile KNOWLEDGE/ed.db.lock
# (под env — в профиле, контракт W1-B; без env — knowledge/ed.db.lock),
# атомарное создание os.open(O_CREAT|O_EXCL) (Windows и POSIX), внутри —
# JSON {pid, token, started_at}. Освобождение — только со своим token
# (лок, перехваченный после stale-вытеснения, не удаляем).
LOCK_FILE = KNOWLEDGE / "ed.db.lock"
LOCK_WAIT_S = 10.0        # сколько ждать освобождения (секунды, не минуты)
LOCK_RETRY_S = 0.5        # период повторов
LOCK_MAX_AGE_S = 3600.0   # выше — лок считаем stale по возрасту


class DbLockBusyError(RuntimeError):
    """Пересборка ed.db уже идёт в другом процессе и ожидание истекло."""


def _read_lock_info(path):
    try:
        info = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return info if isinstance(info, dict) else {}


def _pid_alive(pid):
    """Существует ли процесс с таким PID (stdlib only; при сомнении — True)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return True
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                # 87 (ERROR_INVALID_PARAMETER) — процесса нет; прочие коды
                # (например 5 ACCESS_DENIED) — процесс существует
                return kernel32.GetLastError() != 87
            try:
                code = ctypes.c_ulong()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return True
                return code.value == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _lock_is_stale(path):
    """Лок захвачен умершим процессом либо устарел по возрасту (краш без
    освобождения: PID проверить нельзя, возраст — запасной критерий)."""
    try:
        age = time.time() - Path(path).stat().st_mtime
    except OSError:
        return True  # файл исчез между проверками — место свободно
    if age > LOCK_MAX_AGE_S:
        return True
    pid = _read_lock_info(path).get("pid")
    if isinstance(pid, int) and not _pid_alive(pid):
        return True
    return False


def _busy_message(path, wait_s):
    info = _read_lock_info(path)
    return ("Пересборка knowledge/ed.db уже выполняется другим процессом "
            "(PID=%s, старт %s); ожидание %.0f с истекло — повторите после "
            "завершения текущей пересборки."
            % (info.get("pid", "?"), info.get("started_at", "?"), wait_s))


def acquire_db_lock(lock_path=LOCK_FILE, wait_s=LOCK_WAIT_S,
                    retry_s=LOCK_RETRY_S):
    """Занять lockfile; вернуть token (для release). Busy — DbLockBusyError
    после wait_s секунд повторов; stale-лок вытесняется немедленно."""
    path = Path(lock_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + max(0.0, float(wait_s))
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if _lock_is_stale(path):
                try:
                    path.unlink()
                    continue
                except OSError:
                    pass
            if time.monotonic() >= deadline:
                raise DbLockBusyError(_busy_message(path, wait_s))
            time.sleep(retry_s)
            continue
        token = os.urandom(8).hex()
        payload = json.dumps({"pid": os.getpid(), "token": token,
                              "started_at": datetime.now(timezone.utc)
                              .isoformat(timespec="seconds")})
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
        return token


def release_db_lock(lock_path, token):
    """Удалить lockfile только если он всё ещё наш (token совпал)."""
    path = Path(lock_path)
    if _read_lock_info(path).get("token") != token:
        return
    try:
        path.unlink()
    except FileNotFoundError:
        pass


@contextmanager
def db_lock(lock_path=LOCK_FILE, wait_s=LOCK_WAIT_S, retry_s=LOCK_RETRY_S):
    token = acquire_db_lock(lock_path, wait_s=wait_s, retry_s=retry_s)
    try:
        yield token
    finally:
        release_db_lock(lock_path, token)


def build(skip_fetch=False):
    """Полная пересборка БД. Бросает исключение при любом сбое; ed.db не трогается."""
    sc.log(SOURCE_TAG, "start (skip_fetch=%s)" % skip_fetch)
    KNOWLEDGE.mkdir(parents=True, exist_ok=True)
    # ED-33: весь конвейер (включая запись ed.db.tmp и os.replace) под лок —
    # параллельная запись фиксированного tmp двумя пересборками недопустима.
    with db_lock():
        if not skip_fetch:
            run_sync()

        if DB_TMP.exists():
            DB_TMP.unlink()

        ships = load_ships()
        bulkheads = load_ship_bulkheads()
        cross_validate_hulls()
        modules = load_modules()
        ship_slots = load_ship_slots()
        fdev_outfitting = load_fdev_csv("outfitting.csv",
                                        ["id", "symbol", "category", "name", "mount",
                                         "guidance", "ship", "class", "rating", "entitlement"])
        fdev_shipyard = load_fdev_csv("shipyard.csv", ["id", "symbol", "name", "entitlement"])
        fdev_commodity = load_fdev_csv("commodity.csv", ["id", "symbol", "category", "name"])
        fdev_economy = load_fdev_csv("economy.csv", ["id", "name"])
        econ_systems, econ_factions, econ_markets, econ_commodities = load_economy(load_economy_dumps())
        econ_systems, econ_markets, econ_commodities = merge_region_caches(
            econ_systems, econ_markets, econ_commodities)

        conn = sqlite3.connect(DB_TMP)
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.executescript(SCHEMA)
            insert_all(conn, [ships, bulkheads, modules, ship_slots,
                              fdev_outfitting, fdev_shipyard, fdev_commodity, fdev_economy,
                              econ_systems, econ_factions, econ_markets, econ_commodities])
            conn.commit()
            # P2 (вердикт 01 §12, решение ГЧ OI-10): явный 0.0 массы вместо NULL у
            # grp rf/fs (замеры 2026-12-29: fs 40/40 + rf 20/20 = 60 строк; NULL-масса
            # ОСТАЛЬНЫХ grp не тронута — всего NULL-масс 110: rf/fs 60 + прочие 50).
            # Численно нейтрально: массу читают как float(mass or 0.0) (data_layer.py:705,
            # fit_engine: масса позиции и расчёт) — NULL и 0.0 неразличимы (аудит 04 §5
            # P2, арбитраж №3). WHERE строго ограничен grp IN ('rf','fs').
            n_p2 = conn.execute("UPDATE modules SET mass=0.0 "
                                "WHERE mass IS NULL AND grp IN ('rf','fs')").rowcount
            conn.commit()  # иначе VACUUM падает: UPDATE держит неявную транзакцию
            sc.log(SOURCE_TAG, "P2: modules mass NULL->0.0 (grp rf/fs): %d строк" % n_p2)
            acceptance(conn)
            conn.execute("VACUUM")
            conn.commit()
        finally:
            conn.close()

        os.replace(DB_TMP, DB)
        sha = hashlib.sha256(DB.read_bytes()).hexdigest()
        sc.mark(SOURCE_TAG, "ok", path=str(_rel(DB)), sha256=sha,
                rows={"ships": len(ships), "ship_bulkheads": len(bulkheads),
                      "modules": len(modules), "ship_slots": len(ship_slots),
                      "fdev_outfitting": len(fdev_outfitting), "econ_systems": len(econ_systems),
                      "econ_markets": len(econ_markets), "econ_commodities": len(econ_commodities)})
        sc.log(SOURCE_TAG, "ok: %s пересобран, sha256=%s" % (_rel(DB), sha))
        return sha


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Пересборка knowledge/ed.db (sync + build).")
    ap.add_argument("--skip-fetch", action="store_true",
                    help="пропустить синхронизацию sources и собрать БД из текущих data/")
    args = ap.parse_args(argv)
    try:
        build(skip_fetch=args.skip_fetch)
        return 0
    except Exception as e:
        sc.mark(SOURCE_TAG, "error", error=flat_error(e))
        sc.log(SOURCE_TAG, "FAILED: %s" % e, "ERROR")
        if DB_TMP.exists():
            DB_TMP.unlink()
        return 1


if __name__ == "__main__":
    sys.exit(main())