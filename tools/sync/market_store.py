"""Общий per-system склад рынков (SQLite) поверх снимков fetch_region.

Проблема: кэш `region_<якорь>_<радиус>.json` живёт независимо от кэша другого
якоря/радиуса — синхронизация одной системы не помогала следующему региону, и
система с тем же per-system fetched_at качалась повторно. Склад хранит по одной
самой свежей записи системы (в том же JSON-формате, что элемент `systems` кэша),
ключ — имя системы без регистра. Потребитель запрашивает только системы, чьё
fetched_at моложе REGION_TTL_S; дальнейшая экономика списка не требуется.

Stdlib only (sqlite3/json). Пути не зашиты — db_path передаёт вызывающий.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

_DDL = """
CREATE TABLE IF NOT EXISTS systems (
    name_key    TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    id64        INTEGER,
    fetched_at  TEXT,
    system_json TEXT NOT NULL
)
"""

# История цен (фича F9, пакет 2026-12-29): по снимку (fetched_at системы) —
# строка на commodity станции. PK (system_key, station_key, symbol, ts) +
# INSERT OR IGNORE = естественная дедупликация повторных снимков; новый
# снимок (новый ts) = новые строки. station_key: str(station.id), если id
# есть, иначе имя станции в нижнем регистре (id стабильнее переименований).
_HISTORY_DDL = """
CREATE TABLE IF NOT EXISTS price_history (
    system_key      TEXT NOT NULL,
    station_key     TEXT NOT NULL,
    station_name_key TEXT NOT NULL,
    symbol          TEXT NOT NULL,
    ts              TEXT NOT NULL,
    buy_price       INTEGER,
    sell_price      INTEGER,
    demand          INTEGER,
    supply          INTEGER,
    PRIMARY KEY (system_key, station_key, symbol, ts)
)
"""

_HISTORY_KEEP = 14          # последних снимков на ключ (prune по умолчанию)
_HISTORY_MAX_AGE_DAYS = 30  # и не старше этого возраста (страховка объёма)


def _int_or_none(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return int(value)
    except (OverflowError, ValueError):
        return None


def _parse_ts(value) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def upsert_systems(db_path, records) -> int:
    """Записать/обновить системы (поля name, fetched_at, системный dict целиком).
    Пустые записи без name пропускаются. Возвращает число записанных строк."""
    rows = []
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        name = str(rec.get("name") or "").strip()
        if not name:
            continue
        rows.append((name.lower(), name, rec.get("id64")
                     if isinstance(rec.get("id64"), int) else None,
                     rec.get("fetched_at"),
                     json.dumps(rec, ensure_ascii=False,
                                separators=(",", ":"))))
    if not rows:
        return 0
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path), timeout=30.0)
    try:
        with con:
            con.execute(_DDL)
            con.executemany(
                "INSERT OR REPLACE INTO systems "
                "(name_key, name, id64, fetched_at, system_json) "
                "VALUES (?, ?, ?, ?, ?)", rows)
    finally:
        con.close()
    return len(rows)


def load_fresh(db_path, names, now: datetime, ttl_s: float) -> dict[str, dict]:
    """Свежие записи склада для списка имён -> dict {name_key(lower): rec}.

    Свежесть — строго по полю fetched_at записи: 0 <= age < ttl_s (та же
    семантика, что record_fresh в fetch_region). Битые записи пропускаются.
    """
    wanted = {str(n or "").strip().lower() for n in names or [] if str(n or "").strip()}
    db_path = Path(db_path)
    if not wanted or not db_path.exists():
        return {}
    con = sqlite3.connect("file:%s?mode=ro" % db_path.as_posix(), uri=True,
                          timeout=30.0)
    try:
        out = {}
        # SQLite IN-плейсхолдеры безопаснее длиннее чанками по 400
        chunk = sorted(wanted)
        for i in range(0, len(chunk), 400):
            part = chunk[i:i + 400]
            qmarks = ",".join("?" * len(part))
            cur = con.execute(
                "SELECT name_key, system_json FROM systems "
                "WHERE name_key IN (%s)" % qmarks, part)
            for key, blob in cur.fetchall():
                if key not in wanted:
                    continue
                try:
                    rec = json.loads(blob)
                except json.JSONDecodeError:
                    continue
                if not isinstance(rec, dict) or not rec.get("name"):
                    continue
                ts = _parse_ts(rec.get("fetched_at"))
                if ts is None:
                    continue
                age = (now - ts).total_seconds()
                if 0 <= age < ttl_s:
                    out[key] = rec
        return out
    except sqlite3.Error:
        return {}
    finally:
        con.close()


# ------------------------------------------------- история цен (фича F9)

def append_history(db_path, records) -> int:
    """Накопить снимки цен в price_history (INSERT OR IGNORE).

    records — те же системные записи, что upsert_systems:
    {name, fetched_at, stations: [{id?, name, commodities:
    [{symbol, buy_price, sell_price, demand, supply}]}]}. Пропускаются:
    записи без имени и без fetched_at (нет ts — нет снимка), станции без
    имени, товары без symbol. Повторный append того же снимка (тот же
    ts) дублей НЕ даёт. Возвращает число добавленных строк."""
    rows = []
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        name = str(rec.get("name") or "").strip()
        ts = str(rec.get("fetched_at") or "").strip()
        if not name or not ts:
            continue
        sys_key = name.lower()
        for st in rec.get("stations") or []:
            if not isinstance(st, dict):
                continue
            st_name = str(st.get("name") or "").strip()
            if not st_name:
                continue
            st_id = st.get("id")
            st_key = (str(st_id) if isinstance(st_id, int)
                      else st_name.lower())
            for c in st.get("commodities") or []:
                if not isinstance(c, dict):
                    continue
                symbol = str(c.get("symbol") or "").strip()
                if not symbol:
                    continue
                rows.append((sys_key, st_key, st_name.lower(), symbol, ts,
                             _int_or_none(c.get("buy_price")),
                             _int_or_none(c.get("sell_price")),
                             _int_or_none(c.get("demand")),
                             _int_or_none(c.get("supply"))))
    if not rows:
        return 0
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path), timeout=30.0)
    try:
        with con:
            con.execute(_HISTORY_DDL)
            before = con.total_changes
            con.executemany(
                "INSERT OR IGNORE INTO price_history "
                "(system_key, station_key, station_name_key, symbol, ts, "
                " buy_price, sell_price, demand, supply) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
            return con.total_changes - before
    finally:
        con.close()


def prune_history(db_path, keep: int = _HISTORY_KEEP,
                  max_age_days: int = _HISTORY_MAX_AGE_DAYS) -> int:
    """Обрезка истории: на каждый ключ (system, station, symbol) — не
    больше `keep` последних снимков и ничего старше `max_age_days` дней
    (срез по now UTC). Возвращает число удалённых строк; 0 — если БД/
    таблицы нет или нечего удалять."""
    db_path = Path(db_path)
    if not db_path.exists():
        return 0
    keep = max(1, int(keep))
    cutoff = (datetime.now(timezone.utc)
              - timedelta(days=int(max_age_days))).strftime(
                  "%Y-%m-%dT%H:%M:%SZ")
    con = sqlite3.connect(str(db_path), timeout=30.0)
    try:
        tables = {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "price_history" not in tables:
            return 0
        with con:
            before = con.total_changes
            # Top-K снимков на ключ (оконная функция SQLite >= 3.25)
            con.execute(
                "DELETE FROM price_history WHERE ts < ? OR rowid NOT IN ("
                "  SELECT rowid FROM ("
                "    SELECT rowid, ROW_NUMBER() OVER ("
                "      PARTITION BY system_key, station_key, symbol "
                "      ORDER BY ts DESC) AS rn"
                "    FROM price_history)"
                "  WHERE rn <= ?)", (cutoff, keep))
            return con.total_changes - before
    except sqlite3.Error:
        return 0
    finally:
        con.close()


def load_history(db_path, system_name: str, station_name: str, symbol: str,
                 limit: int = 30) -> list[dict]:
    """Чтение истории (mode=ro — UI читает склад параллельно с sync-записью).

    Возвращает список dict {ts, buy_price, sell_price, demand, supply}
    по возрастанию ts (последние `limit` снимков). Пустой список — БД/
    таблицы/данных нет или ошибка чтения (виджет покажет плашку).
    station_key ищется и по id-строке, и по имени станции в нижнем
    регистре (ключ зависит от того, был ли у станции id)."""
    db_path = Path(db_path)
    if not db_path.exists():
        return []
    sys_key = str(system_name or "").strip().lower()
    st_name = str(station_name or "").strip().lower()
    sym = str(symbol or "").strip()
    if not sys_key or not st_name or not sym:
        return []
    limit = max(1, int(limit))
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db_path.as_posix(),
                              uri=True, timeout=30.0)
    except sqlite3.Error:
        return []
    try:
        # Ключ станции может быть и именем (lower), и str(id) — id станции
        # резолвим из последней записи системы (таблица systems); вызывающий
        # знает только имя.
        candidates = {st_name}
        try:
            row = con.execute(
                "SELECT system_json FROM systems WHERE name_key = ?",
                (sys_key,)).fetchone()
            if row:
                rec = json.loads(row[0])
                for st in (rec or {}).get("stations") or []:
                    if isinstance(st, dict) and \
                            str(st.get("name") or "").lower() == st_name:
                        sid = st.get("id")
                        if isinstance(sid, int):
                            candidates.add(str(sid))
                        break
        except (sqlite3.Error, ValueError, TypeError):
            pass
        qmarks = ",".join("?" * len(candidates))
        cur = con.execute(
            "SELECT ts, buy_price, sell_price, demand, supply "
            "FROM price_history "
            "WHERE system_key = ? AND symbol = ? "
            "  AND (station_key IN (%s) OR station_name_key = ?) "
            "ORDER BY ts DESC LIMIT ?" % qmarks,
            (sys_key, sym, *sorted(candidates), st_name, limit))
        rows = cur.fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    out = [{"ts": r[0], "buy_price": r[1], "sell_price": r[2],
            "demand": r[3], "supply": r[4]} for r in reversed(rows)]
    return out
