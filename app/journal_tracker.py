"""Чтение текущей системы и станции игрока из журнала Elite Dangerous.

Источник — локальные файлы игры `Journal.*.log` в
%USERPROFILE%\\Saved Games\\Frontier Developments\\Elite Dangerous\\ (или
каталог из переменной окружения ED_JOURNAL_DIR — для тестов). Сеть не
используется (offline-принцип приложения), файлы открываются только на чтение.

Форматы событий проверены на живом журнале игрока 2026-12-27:
- Location: StarSystem, Docked (bool), при Docked=True — StationName;
- FSDJump / CarrierJump: StarSystem (в открытом космосе, не на станции);
- Docked: StarSystem, StationName, MarketID;
- Undocked / SupercruiseEntry: вылет со станции (станция сбрасывается).
Парсер идёт последовательно по строкам и восстанавливает состояние по ПОСЛЕДНЕМУ
событию, меняющему положение. Битая/недописанная строка JSON пропускается (журнал
пишется живьём).
"""
from __future__ import annotations

import glob
import json
import os
from pathlib import Path

TAIL_BYTES = 512 * 1024  # хвост 512 КБ — достаточно для последних сотен событий
# DEF-026 (контракт 04 §4): охват поиска Loadout — 5 последних файлов по mtime
LOADOUT_SCAN_FILES = 5

_LOCATION_SYSTEM_EVENTS = ("Location", "FSDJump", "CarrierJump")


def default_journal_dir() -> Path | None:
    env = os.environ.get("ED_JOURNAL_DIR")
    if env:
        return Path(env).expanduser()
    profile = os.environ.get("USERPROFILE")
    if not profile:
        return None
    return (Path(profile) / "Saved Games" / "Frontier Developments"
            / "Elite Dangerous")


def newest_journal_path(journal_dir=None) -> Path | None:
    d = Path(journal_dir) if journal_dir is not None else default_journal_dir()
    if d is None or not d.is_dir():
        return None
    files = glob.glob(str(d / "Journal.*.log"))
    if not files:
        return None
    try:
        best = max(files, key=lambda f: os.path.getmtime(f))
    except OSError:
        return None
    return Path(best)


def recent_journal_paths(journal_dir=None, limit=LOADOUT_SCAN_FILES) -> list[Path]:
    """Файлы Journal.*.log, отсортированные по mtime (новые первые), не более
    limit штук (образец app/game_session.read_last_buy_prices)."""
    d = Path(journal_dir) if journal_dir is not None else default_journal_dir()
    if d is None or not d.is_dir():
        return []
    try:
        files = sorted(d.glob("Journal.*.log"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    return files[:limit]


def parse_player_location(lines) -> dict | None:
    """Список/итератор текстовых строк журнала -> {"system", "station",
    "docked", "market_id", "event", "timestamp"} или None (системы нет)."""
    cur = None
    for line in lines:
        line = (line or "").strip()
        if not line or '"event"' not in line:
            continue
        try:
            ev = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(ev, dict):
            continue
        kind = ev.get("event")
        ts = ev.get("timestamp")
        if kind in _LOCATION_SYSTEM_EVENTS:
            sys_name = ev.get("StarSystem")
            if isinstance(sys_name, str) and sys_name.strip():
                docked = bool(ev.get("Docked")) if kind == "Location" else False
                st = ev.get("StationName") if docked else None
                cur = {
                    "system": sys_name.strip(),
                    "station": st if isinstance(st, str) and st else None,
                    "docked": bool(docked and isinstance(st, str) and st),
                    "market_id": (ev.get("MarketID")
                                  if isinstance(ev.get("MarketID"), int)
                                  else None) if docked else None,
                    "event": kind,
                    "timestamp": ts,
                }
        elif kind == "Docked":
            sys_name = ev.get("StarSystem")
            st_name = ev.get("StationName")
            if isinstance(sys_name, str) and sys_name.strip():
                cur = {
                    "system": sys_name.strip(),
                    "station": st_name if isinstance(st_name, str) and st_name else None,
                    "docked": bool(isinstance(st_name, str) and st_name),
                    "market_id": (ev.get("MarketID")
                                  if isinstance(ev.get("MarketID"), int)
                                  else None),
                    "event": kind,
                    "timestamp": ts,
                }
            elif cur is not None and isinstance(st_name, str) and st_name:
                cur = dict(cur, station=st_name, docked=True,
                           market_id=(ev.get("MarketID")
                                      if isinstance(ev.get("MarketID"), int)
                                      else cur.get("market_id")),
                           event=kind, timestamp=ts)
        elif kind in ("Undocked", "SupercruiseEntry", "SupercruiseExit",
                      "Liftoff"):
            if cur is not None:
                cur = dict(cur, station=None, docked=False, market_id=None,
                           event=kind, timestamp=ts)
    return cur


def read_current_location(journal_dir=None) -> dict | None:
    """Прочитать хвост новейшего Journal.*.log и вернуть текущее положение.
    Любая ошибка чтения/отсутствие файлов -> None (приложение продолжает работу)."""
    path = newest_journal_path(journal_dir)
    if path is None:
        return None
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            start = max(0, size - TAIL_BYTES)
            fh.seek(start)
            raw = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    lines = raw.splitlines()
    if start > 0 and lines:
        # первая строка после seek по байтам может быть обрезана посередине
        lines = lines[1:]
    res = parse_player_location(lines)
    if res is not None:
        res["journal_file"] = path.name
    return res


def parse_ship_loadout(lines) -> dict | None:
    """Последнее событие Loadout в хвосте журнала (формат проверен на живом
    журнале 2026-12-27): Ship (внутренний id, напр. 'hauler'), ShipName
    (пользовательское имя, может быть ''), CargoCapacity (фактический трюм
    с модулями, т), MaxJumpRange (дальность прыжка из игры, ly), FuelCapacity,
    timestamp. Ничего не вычисляет — только переносит поля файла игры."""
    last = None
    for line in lines:
        line = (line or "").strip()
        if not line or '"event"' not in line or '"Loadout"' not in line:
            continue
        try:
            ev = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(ev, dict) or ev.get("event") != "Loadout":
            continue
        cap = ev.get("CargoCapacity")
        jr = ev.get("MaxJumpRange")
        last = {
            "ship_id": (ev.get("Ship").strip().lower()
                        if isinstance(ev.get("Ship"), str) else None),
            "ship_label": (ev.get("ShipName").strip()
                           if isinstance(ev.get("ShipName"), str) else ""),
            "cargo_capacity_t": float(cap) if isinstance(cap, (int, float))
            and not isinstance(cap, bool) else None,
            "max_jump_range_ly": float(jr) if isinstance(jr, (int, float))
            and not isinstance(jr, bool) and jr > 0 else None,
            "timestamp": ev.get("timestamp") if isinstance(ev.get("timestamp"), str) else None,
        }
    return last


def read_last_loadout(journal_dir=None) -> dict | None:
    """DEF-026 (контракт 04 §4): последнее событие Loadout с перебором
    последних по mtime файлов журнала (до LOADOUT_SCAN_FILES): в каждом файле
    сначала хвост (свежие события), затем начало (файл длиннее TAIL_BYTES).
    Возвращает словарь parse_ship_loadout + ключ источника journal_file,
    либо None (события нет нигде — ничего не выдумываем)."""
    for path in recent_journal_paths(journal_dir):
        for read_chunk in (_read_tail_lines, _read_head_lines):
            lines = read_chunk(path)
            if not lines:
                continue
            ship = parse_ship_loadout(lines)
            if ship is not None:
                ship["journal_file"] = path.name
                return ship
    return None


def _read_tail_lines(path: Path) -> list[str] | None:
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            start = max(0, size - TAIL_BYTES)
            fh.seek(start)
            raw = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    lines = raw.splitlines()
    if start > 0 and lines:
        lines = lines[1:]
    return lines


def _read_head_lines(path: Path) -> list[str] | None:
    """Начало файла (первые TAIL_BYTES байт) — зеркало _read_tail_lines для
    длинных журналов, где свежий Loadout мог вытесниться из хвоста."""
    try:
        size = path.stat().st_size
        with open(path, "rb") as fh:
            raw = fh.read(min(size, TAIL_BYTES)).decode("utf-8", errors="replace")
    except OSError:
        return None
    lines = raw.splitlines()
    if size > TAIL_BYTES and lines:
        # граница chunks режет строку посередине — отбрасываем её
        lines = lines[:-1]
    return lines


def read_json_file(journal_dir, filename: str) -> dict | None:
    """Прочитать JSON-файл игры (Status.json / Cargo.json и т.п., UTF-8 с BOM)
    только на чтение. Ошибка -> None."""
    d = Path(journal_dir) if journal_dir is not None else default_journal_dir()
    if d is None:
        return None
    try:
        data = json.loads((d / filename).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def read_game_snapshot(journal_dir=None) -> dict | None:
    """Снимок фактического состояния игрока из локальных файлов игры (без сети):
    position (система/станция из журнала), ship (Loadout из журнала — поиск по
    последним файлам по mtime, DEF-026: трюм с модулями, MaxJumpRange,
    внутренний id корабля, ключ источника journal_file), status (Balance,
    LegalState, timestamp из Status.json), cargo (Count из Cargo.json).
    Если журнала/положения нет — None (статус вне станции или пустой журнал не
    выдумываем)."""
    path = newest_journal_path(journal_dir)
    if path is None:
        return None
    lines = _read_tail_lines(path)
    if lines is None:
        return None
    loc = parse_player_location(lines)
    if loc is not None:
        loc["journal_file"] = path.name
    ship = read_last_loadout(journal_dir)
    st_raw = read_json_file(journal_dir, "Status.json") or {}
    balance = st_raw.get("Balance")
    status = {
        "balance_cr": int(balance) if isinstance(balance, (int, float))
        and not isinstance(balance, bool) and balance >= 0 else None,
        "legal_state": (st_raw.get("LegalState")
                        if isinstance(st_raw.get("LegalState"), str) else None),
        "timestamp": (st_raw.get("timestamp")
                      if isinstance(st_raw.get("timestamp"), str) else None),
    }
    cargo_raw = read_json_file(journal_dir, "Cargo.json") or {}
    cnt = cargo_raw.get("Count")
    cargo = {"count_t": float(cnt) if isinstance(cnt, (int, float))
             and not isinstance(cnt, bool) else None}
    return {"location": loc, "ship": ship, "status": status, "cargo": cargo}
