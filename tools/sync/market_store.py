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
from datetime import datetime, timezone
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
