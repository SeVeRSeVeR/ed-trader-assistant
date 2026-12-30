"""Помощник по игровым заданиям: чистая логика блока «Помощник по игровым
заданиям» (контракт instructions/2026-12-30/reports/04-fix-consensus-addendum.md,
§6 строк 176-254).

БЕЗ Qt и БЕЗ сети. Виджеты строит волна WM2/WM3 в app/window.py; здесь —
только синхронные чистые функции и тонкие IO-обёртки над локальными файлами.

Честность (железное правило контракта, §6 :183-186): содержания досок заданий
в игровых файлах игры и в сети НЕТ. Помощник работает только с заданиями,
которые игрок уже ПРИНЯЛ (события журнала), показывает их, проверяет
пригодность кораблю и считает выгоду по цифрам, которые игрок ввёл с экрана
доски. Поиск заданий «с досок» не обещается и не реализуется (BOARD_NOTE).

Источники данных:
  - журнал игры Journal.*.log — только чтение, каталог ED_JOURNAL_DIR
    (app/journal_tracker.default_journal_dir);
  - knowledge/ed.db — только mode=ro (.sha256 не изменяется); колонка
    называется "class", НЕ cls;
  - время маршрута — ТОЛЬКО app/trade_engine.estimate_time_min с готовым
    TradeConfig (своих секунд в модуле нет).
"""
from __future__ import annotations

import glob
import json
import math
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.paths import project_root
from app.trade_engine import estimate_time_min
from app.ui_format import DASH, fmt_cr, fmt_dec, fmt_sig

ED_DB_PATH = project_root() / "knowledge" / "ed.db"

# Лимиты чтения журнала (контракт §6 :201-202).
MAX_JOURNAL_FILES = 10
JOURNAL_BUDGET_BYTES = 4 * 1024 * 1024
HEAD_BYTES = 256 * 1024
TAIL_BYTES = 128 * 1024

# Порог «срок скоро истекает», часы (константа модуля, НЕ поле settings).
EXPIRY_WARN_H = 2.0

BOARD_NOTE = (
    "Содержимое досок заданий в игровых файлах и сети недоступно.\n"
    "Помощник работает с уже принятыми заданиями (из журнала): показывает их,\n"
    "проверяет пригодность вашему кораблю и считает выгоду по вашим цифрам.\n"
    "Поиск заданий «с досок» не обещается и не реализуется."
)

# Группы пассажирских кают, проверенные read-only по knowledge/ed.db.
# ГРУППЫ 'pc' (Prospector Limpet Controller) ЗДЕСЬ НЕТ намеренно: у её строк
# ключа extra_json.passengers нет вовсе, и в пассажирский подсчёт она не входит.
CABIN_GROUPS = ("pce", "pci", "pcm", "pcq", "pcemkii", "pcimkii")
_CABIN_CLASS = {
    "pce": "economy", "pcemkii": "economy",
    "pci": "business", "pcimkii": "business",
    "pcm": "first", "pcq": "luxury",
}
_CABIN_BUY_NAME = {
    "economy": "Economy Class Passenger Cabin",
    "business": "Business Class Passenger Cabin",
    "first": "First Class Passenger Cabin",
    "luxury": "Luxury Class Passenger Cabin",
}

# Оружейные хардпоинт-группы (белый список по каталогу ed.db). Группа 'mh'
# («Unrecognised Utility» / «Unrecognised Weapon») исключена намеренно.
COMBAT_HP_GROUPS = frozenset({
    "mc", "bl", "c", "fc", "pl", "ul", "pa", "rg", "tbsc",
    "ggc", "gsc", "gpc", "mr", "amr", "nl", "rfl", "tbrfl",
    "tp", "ntp", "advmc", "axmc", "axmce", "axmr", "axmre",
})
SHIELD_GROUPS = frozenset({"sg", "bsg", "psg"})
MINING_GROUPS = frozenset({"rf"})
LIMPET_GROUPS = frozenset({"pc", "cc"})
CARGO_GROUPS = frozenset({"cr", "crl"})

_KNOWN_GRP_CODES = (COMBAT_HP_GROUPS | SHIELD_GROUPS | MINING_GROUPS
                    | LIMPET_GROUPS | CARGO_GROUPS | frozenset(CABIN_GROUPS))

# Имена модулей для колонки «Что докупить» — только реальные имена каталога.
_BUY_CARGO = "Cargo Rack"
_BUY_MINING = ("Refinery; Prospector Limpet Controller; "
               "Collector Limpet Controller")

MISSION_TYPE_COUNT = 7
VERDICT_OK = "подходит"
VERDICT_NO = "не подходит"
VERDICT_PARTIAL = "частично [ОЦЕНКА]"
VERDICT_UNKNOWN = "не проверено"

_NO_MODULES_NOTE = "состав модулей фита не задан"

TRADE_TIME_CAVEAT = (
    "Время в выдаче и в расчёте задания — модельная оценка: торговые строки "
    "считаются по-разному (петля с обратным плечом и одиночный контракт без "
    "него), поэтому сравнение справочное, а не точное."
)
BACKTRACK_PARTIAL_NOTE = (
    "При доле обратного плеча меньше 100 % допущения различаются ещё сильнее "
    "— сравнение справочное."
)
NO_TRADE_NOTE = ("Сравнить не с чем: торговая выдача пуста — "
                 "выполните поиск маршрутов.")

_REMOVE_EVENTS = frozenset({"MissionCompleted", "MissionFailed",
                            "MissionAbandoned"})
_REDIR_STATION_KEYS = ("NewDestinationStation", "OldDestinationStation",
                       "DestinationStation")


def _num(value, default=0.0) -> float:
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_ts(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


# --------------------------------------------------------------------------
# Чтение журнала: активные задания
# --------------------------------------------------------------------------

def _journal_files(journal_dir) -> list[Path]:
    d = Path(journal_dir)
    if not d.is_dir():
        return []
    paths = [Path(p) for p in glob.glob(str(d / "Journal.*.log"))]
    try:
        paths.sort(key=lambda p: (p.stat().st_mtime, p.name))
    except OSError:
        return []
    return paths


def _read_head_tail(path: Path, budget_left: int):
    """(строки, прочитано_байт) — начало и хвост файла в рамках остатка бюджета."""
    try:
        size = path.stat().st_size
    except OSError:
        return [], 0
    allowance = min(HEAD_BYTES + TAIL_BYTES, budget_left)
    if allowance <= 0:
        return [], 0
    try:
        if size <= allowance:
            raw = path.read_bytes()
            return raw.decode("utf-8", errors="replace").splitlines(), len(raw)
        head_n = min(HEAD_BYTES, allowance // 2)
        tail_n = min(TAIL_BYTES, allowance - head_n)
        with open(path, "rb") as fh:
            head_raw = fh.read(head_n)
            if tail_n > 0:
                fh.seek(max(0, size - tail_n))
                tail_raw = fh.read()
            else:
                tail_raw = b""
    except OSError:
        return [], 0
    used = len(head_raw) + len(tail_raw)
    lines = head_raw.decode("utf-8", errors="replace").splitlines()
    if tail_raw:
        tail_lines = tail_raw.decode("utf-8", errors="replace").splitlines()
        if size - tail_n > 0 and tail_lines:
            tail_lines = tail_lines[1:]
        lines = lines + tail_lines
    return lines, used


def _iter_json_lines(lines):
    for line in lines:
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            yield obj


def _mission_from_event(ev: dict, source: str) -> dict | None:
    mid = ev.get("MissionID")
    if not isinstance(mid, (int, str)) or isinstance(mid, bool):
        return None
    name = _text(ev.get("LocalisedName"))
    return {
        "mission_id": mid,
        "name": name,
        "raw_name_key": _text(ev.get("Name")),
        "destination_system": _text(ev.get("DestinationSystem")) or None,
        "destination_settlement": _text(ev.get("DestinationSettlement")) or None,
        "destination_station": None,
        "reward_cr": _num(ev.get("Reward"), None) if ev.get("Reward") is not None else None,
        "commodity": _text(ev.get("Commodity_Localised")) or _text(ev.get("Commodity")) or None,
        "cargo_t": _num(ev.get("Count"), None) if ev.get("Count") is not None else None,
        "passenger_mission": ev.get("PassengerMission") if isinstance(
            ev.get("PassengerMission"), bool) else None,
        "deadline_utc": None,
        "expiry_source": None,
        "source": source,
        "redirected": False,
    }


def _merge_mission(dst: dict, src: dict) -> None:
    for key, value in src.items():
        if value is None:
            continue
        if value == "" and not isinstance(value, bool):
            continue
        dst[key] = value


def _apply_deadline(snapshot_item: dict, event_ts, accepted: dict | None) -> None:
    expiry = _parse_ts((accepted or {}).get("expiry_raw"))
    if expiry is not None:
        snapshot_item["deadline_utc"] = expiry
        snapshot_item["expiry_source"] = "Expiry"
        return
    expires = snapshot_item.get("_expires_s")
    if expires is not None and event_ts is not None:
        snapshot_item["deadline_utc"] = event_ts + timedelta(seconds=expires)
        snapshot_item["expiry_source"] = "Expires"


def read_active_missions(journal_dir=None, max_files: int = MAX_JOURNAL_FILES,
                         max_bytes: int = JOURNAL_BUDGET_BYTES,
                         now_utc=None) -> dict:
    """Активные задания из журнала игры: снимок Missions.Active + события.

    Снимок Missions.Active задаёт список; затем по порядку применяются
    MissionAccepted (добавить/обогащить), MissionCompleted / MissionFailed /
    MissionAbandoned (удалить) и MissionRedirected (сменить цель, задание
    остаётся). События MissionExpired в схеме журнала нет и не парсится.

    Дедлайн — одно поле: Expiry из MissionAccepted приоритетнее
    timestamp снимка + Expires.

    Чтение синхронное, не более max_files файлов (начало и хвост каждого)
    в рамках бюджета max_bytes; потоки не создаются.
    """
    t0 = time.perf_counter()
    d = journal_dir
    if d is None:
        from app.journal_tracker import default_journal_dir
        d = default_journal_dir()
    result = {
        "missions": [], "files_read": 0, "files_total": 0, "bytes_read": 0,
        "read_ms": 0.0, "snapshot_seen": False, "journal_dir": None,
        "status": "", "error": None,
    }
    if d is None:
        result["status"] = ("Путь к журналу игры не определён — укажите каталог "
                            "журнала в настройках.")
        result["read_ms"] = (time.perf_counter() - t0) * 1000.0
        return result

    d = Path(d)
    result["journal_dir"] = str(d)
    files = _journal_files(d)
    result["files_total"] = len(files)
    if not files:
        result["status"] = ("Файлы журнала игры не найдены — список принятых "
                            "заданий недоступен. Проверьте путь к журналу.")
        result["read_ms"] = (time.perf_counter() - t0) * 1000.0
        return result

    chosen = files[-max_files:] if max_files > 0 else []
    budget = max_bytes
    active: dict = {}
    accepted_cache: dict = {}
    snapshot_seen = False

    for path in chosen:
        if budget <= 0:
            break
        lines, used = _read_head_tail(path, budget)
        budget -= used
        result["files_read"] += 1
        result["bytes_read"] += used
        for ev in _iter_json_lines(lines):
            name = ev.get("event")
            if name == "Missions":
                event_ts = _parse_ts(ev.get("timestamp"))
                snapshot_seen = True
                fresh: dict = {}
                for item in ev.get("Active") or []:
                    if not isinstance(item, dict):
                        continue
                    base = _mission_from_event(item, "snapshot")
                    if base is None:
                        continue
                    base["_expires_s"] = _num(item.get("Expires"), None)
                    prev = accepted_cache.get(base["mission_id"])
                    if prev is not None:
                        _merge_mission(base, prev)
                    _apply_deadline(base, event_ts, prev)
                    base.pop("_expires_s", None)
                    fresh[base["mission_id"]] = base
                active = fresh
                continue
            if name == "MissionAccepted":
                mid = _mission_from_event(ev, "accepted")
                if mid is None:
                    continue
                mid["expiry_raw"] = _text(ev.get("Expiry")) or None
                accepted_cache[mid["mission_id"]] = dict(mid)
                expiry = _parse_ts(mid["expiry_raw"])
                if expiry is not None:
                    mid["deadline_utc"] = expiry
                    mid["expiry_source"] = "Expiry"
                active[mid["mission_id"]] = mid
                continue
            if name in _REMOVE_EVENTS:
                mid = ev.get("MissionID")
                if isinstance(mid, (int, str)) and not isinstance(mid, bool):
                    active.pop(mid, None)
                continue
            if name == "MissionRedirected":
                mid = ev.get("MissionID")
                cur = active.get(mid) if isinstance(mid, (int, str)) else None
                if cur is None:
                    continue
                new_sys = _text(ev.get("NewDestinationSystem"))
                new_st = _text(ev.get("NewDestinationStation"))
                if new_sys:
                    cur["destination_system"] = new_sys
                if new_st:
                    cur["destination_station"] = new_st
                cur["redirected"] = True
                continue

    missions = sorted(active.values(),
                      key=lambda m: (m.get("deadline_utc") is None,
                                     m.get("deadline_utc") or datetime.max.replace(
                                         tzinfo=timezone.utc),
                                     str(m.get("mission_id"))))
    for m in missions:
        m.pop("_expires_s", None)
        m.pop("expiry_raw", None)
    result["missions"] = missions
    result["snapshot_seen"] = snapshot_seen

    if not missions:
        result["status"] = "Принятых заданий в журнале не найдено."
    elif not snapshot_seen:
        result["status"] = ("Список восстановлен по событиям журнала; полный "
                            "снимок активных заданий игра ещё не записала — "
                            "актуальность сверьте с игрой.")
    else:
        result["status"] = ("Активных заданий: %d (файлов журнала прочитано: %d)"
                            % (len(missions), result["files_read"]))
    result["read_ms"] = (time.perf_counter() - t0) * 1000.0
    return result


def summarize_missions(missions, cargo_capacity_t=None, now_utc=None,
                       cargo_source: str | None = None) -> dict:
    """Сводка активных заданий для строки «Активных заданий: …»."""
    now = now_utc or datetime.now(timezone.utc)
    rows = [m for m in (missions or []) if isinstance(m, dict)]
    total_cargo = 0.0
    total_reward = 0.0
    with_dest = 0
    expiring = 0
    expired = 0
    for m in rows:
        cargo = _num(m.get("cargo_t"), 0.0)
        total_cargo += cargo
        total_reward += _num(m.get("reward_cr"), 0.0)
        if m.get("destination_system"):
            with_dest += 1
        dl = m.get("deadline_utc")
        if isinstance(dl, datetime):
            left_h = (dl - now).total_seconds() / 3600.0
            if left_h < 0:
                expired += 1
            elif left_h <= EXPIRY_WARN_H:
                expiring += 1

    capacity = _num(cargo_capacity_t, None) if cargo_capacity_t is not None else None
    src_label = {"settings": "настройках поиска",
                 "ship_catalog": "каталоге корабля",
                 "catalog": "каталоге корабля"}.get(cargo_source or "",
                                                    "настройках поиска")
    note = ""
    if capacity is not None and capacity > 0:
        if total_cargo > capacity:
            note = ("Заданий на сумму %s т при трюме %s т — потребуется больше "
                    "одного рейса (если груз вы возите сами; источник груза по "
                    "журналу не всегда указан)."
                    % (fmt_sig(total_cargo), fmt_sig(capacity)))
        else:
            note = "Груза по заданиям: %s т из %s т — трюм из %s." % (
                fmt_sig(total_cargo), fmt_sig(capacity), src_label)

    return {
        "count": len(rows),
        "total_cargo_t": total_cargo,
        "total_reward_cr": total_reward,
        "with_destination": with_dest,
        "expiring_soon": expiring,
        "expired": expired,
        "cargo_capacity_t": capacity,
        "note": note,
    }


# --------------------------------------------------------------------------
# Пассажирские места (knowledge/ed.db, только mode=ro)
# --------------------------------------------------------------------------

_CABIN_INDEX_CACHE: dict = {}
_MODULE_INDEX_CACHE: dict = {}


def _db_uri(db_path) -> str:
    p = Path(db_path)
    return p.resolve().as_uri() + "?mode=ro"


def _connect(db_path):
    return sqlite3.connect(_db_uri(db_path), uri=True, timeout=2.0)


def _cabin_index(db_path=None):
    """Индекс кают: by_symbol / by_name / by_grp -> (grp, passengers).

    Для by_name и by_grp берётся представитель с НАИМЕНЬШИМ классом группы
    (детерминированно и не завышает вместимость). unavailable — 0 при
    любой ошибке БД: числа не выдумываются.
    """
    path = Path(db_path) if db_path else ED_DB_PATH
    try:
        stat = path.stat()
        cache_key = (str(path.resolve()), stat.st_size, int(stat.st_mtime))
    except OSError:
        cache_key = (str(path), -1, -1)
    if cache_key in _CABIN_INDEX_CACHE:
        return _CABIN_INDEX_CACHE[cache_key]

    index = {"by_symbol": {}, "by_name": {}, "by_grp": {}, "available": False}
    placeholders = ",".join("?" for _ in CABIN_GROUPS)
    try:
        con = _connect(path)
        try:
            rows = con.execute(
                'SELECT symbol, name, grp, "class", extra_json FROM modules '
                "WHERE grp IN (%s)" % placeholders, CABIN_GROUPS).fetchall()
        finally:
            con.close()
        index["available"] = True
    except (sqlite3.Error, OSError):
        _CABIN_INDEX_CACHE[cache_key] = index
        return index

    best: dict = {}
    for symbol, name, grp, cls, extra in rows:
        passengers = 0
        if extra:
            try:
                obj = json.loads(extra)
                if isinstance(obj, dict):
                    passengers = int(obj.get("passengers") or 0)
            except (ValueError, TypeError):
                passengers = 0
        if passengers <= 0:
            continue
        try:
            cls_n = int(cls)
        except (TypeError, ValueError):
            cls_n = 99
        if isinstance(symbol, str) and symbol:
            index["by_symbol"][symbol.lower()] = (grp, passengers)
        if isinstance(name, str) and name:
            index["by_name"].setdefault(name.lower(), (grp, passengers, cls_n))
        cur = best.get(grp)
        if cur is None or cls_n < cur[1]:
            best[grp] = (grp, passengers, cls_n)
    for grp, (g, passengers, _cls) in best.items():
        index["by_grp"][grp] = (g, passengers)
    for name_key, (g, passengers, _cls) in list(index["by_name"].items()):
        index["by_name"][name_key] = (g, passengers)

    _CABIN_INDEX_CACHE[cache_key] = index
    return index


def _module_index(db_path=None):
    """symbol/name -> grp по всему каталогу модулей (для списков модулей фита)."""
    path = Path(db_path) if db_path else ED_DB_PATH
    try:
        stat = path.stat()
        cache_key = (str(path.resolve()), stat.st_size, int(stat.st_mtime))
    except OSError:
        cache_key = (str(path), -1, -1)
    if cache_key in _MODULE_INDEX_CACHE:
        return _MODULE_INDEX_CACHE[cache_key]

    index = {"by_symbol": {}, "by_name": {}, "grps": set(), "available": False}
    try:
        con = _connect(path)
        try:
            rows = con.execute("SELECT symbol, name, grp FROM modules").fetchall()
        finally:
            con.close()
        index["available"] = True
    except (sqlite3.Error, OSError):
        _MODULE_INDEX_CACHE[cache_key] = index
        return index

    for symbol, name, grp in rows:
        if not isinstance(grp, str) or not grp:
            continue
        index["grps"].add(grp.lower())
        if isinstance(symbol, str) and symbol:
            index["by_symbol"].setdefault(symbol.lower(), grp)
        if isinstance(name, str) and name:
            index["by_name"].setdefault(name.lower(), grp)
    _MODULE_INDEX_CACHE[cache_key] = index
    return index


def _resolve_cabin(item, index):
    """(grp, passengers) для элемента списка модулей либо None."""
    if not isinstance(item, str):
        return None
    key = item.strip().lower()
    if not key:
        return None
    hit = index["by_symbol"].get(key)
    if hit:
        return hit
    hit = index["by_name"].get(key)
    if hit:
        return (hit[0], hit[1])
    if key in index["by_grp"]:
        return index["by_grp"][key]
    return None


def passenger_cabin_slots(module_names, db_path=None) -> int:
    """Суммарное число пассажирских мест по списку модулей фита.

    Элемент списка — символ каталога (Int_PassengerCabin_Size2_Class1), имя
    каталога (Economy Class Passenger Cabin) либо код группы (pce). Считаются
    ТОЛЬКО группы кают CABIN_GROUPS; группа 'pc' — Prospector Limpet Controller
    — в подсчёт не входит. При отсутствии списка, пустом списке или
    недоступной БД возвращается 0 без исключения.
    """
    if not module_names:
        return 0
    index = _cabin_index(db_path)
    if not index["available"]:
        return 0
    total = 0
    for item in module_names:
        hit = _resolve_cabin(item, index)
        if hit:
            total += hit[1]
    return total


def passenger_seats_by_class(module_names, db_path=None) -> dict:
    """Разбивка пассажирских мест по классам кают + итог."""
    out = {"economy": 0, "business": 0, "first": 0, "luxury": 0, "total": 0}
    if not module_names:
        return out
    index = _cabin_index(db_path)
    if not index["available"]:
        return out
    for item in module_names:
        hit = _resolve_cabin(item, index)
        if not hit:
            continue
        bucket = _CABIN_CLASS.get(hit[0])
        if bucket:
            out[bucket] += hit[1]
            out["total"] += hit[1]
    return out


# --------------------------------------------------------------------------
# Пригодность типов заданий
# --------------------------------------------------------------------------

def _resolve_module_group(item, db_path=None):
    """Код группы модуля по символу/имени/коду группы; None если не распознан."""
    if not isinstance(item, str):
        return None
    key = item.strip().lower()
    if not key:
        return None
    idx = _module_index(db_path)
    hit = idx["by_symbol"].get(key)
    if hit:
        return hit
    hit = idx["by_name"].get(key)
    if hit:
        return hit
    if key in idx["grps"] or key in _KNOWN_GRP_CODES:
        return key
    return None


def _cargo_source_label(source) -> str:
    return {"settings": "трюм из настроек поиска",
            "ship_catalog": "трюм из каталога корабля",
            "catalog": "трюм из каталога корабля"}.get(
        source or "", "трюм (источник не указан)")


def _row(key, type_name, verdict, reason, buy=""):
    return {"key": key, "type": type_name, "verdict": verdict,
            "reason": reason, "buy": buy}


def assess_mission_types(fit_summary, cargo_required_t=None, db_path=None):
    """Пригодность 7 типов заданий под текущий корабль/фит.

    fit_summary — словарь: modules (список модулей фита либо None), cargo_t,
    cargo_source, ship_name, preset_title. При modules=None типы, требующие
    модулей, получают VERDICT_UNKNOWN — НИКОГДА «не подходит».
    """
    fs = fit_summary if isinstance(fit_summary, dict) else {}
    modules = fs.get("modules")
    modules_known = isinstance(modules, (list, tuple, set))
    module_list = list(modules) if modules_known else []
    cargo = _num(fs.get("cargo_t"), 0.0)
    src_label = _cargo_source_label(fs.get("cargo_source"))
    required = _num(cargo_required_t, None) if cargo_required_t is not None else None

    groups = {_resolve_module_group(m, db_path) for m in module_list} \
        if modules_known else set()
    groups.discard(None)

    rows = []

    rows.append(_row(
        "courier", "Курьерское задание (документы, без груза)", VERDICT_OK,
        "ограничений по оснащению нет; время и дальность — оценка [ОЦЕНКА]"))

    if required is None:
        rows.append(_row(
            "delivery", "Доставка товара", VERDICT_UNKNOWN,
            "объём задания не задан — укажите его в поле «Объём груза задания, т»",
            _BUY_CARGO))
    elif cargo >= required:
        rows.append(_row(
            "delivery", "Доставка товара", VERDICT_OK,
            "трюма хватает: нужно %s т, доступно %s т (%s)"
            % (fmt_sig(required), fmt_sig(cargo), src_label)))
    else:
        rows.append(_row(
            "delivery", "Доставка товара", VERDICT_NO,
            "нужно не менее %s т, доступно %s т (%s)"
            % (fmt_sig(required), fmt_sig(cargo), src_label), _BUY_CARGO))

    seats = passenger_seats_by_class(module_list, db_path) if modules_known else None
    passenger_defs = (
        ("passenger_economy", "Пассажиры (эконом)", ("economy",), "эконом",
         "economy"),
        ("passenger_business", "Пассажиры (бизнес)", ("business",), "бизнес",
         "business"),
        ("passenger_first_luxury", "Пассажиры (первый класс или люкс)",
         ("first", "luxury"), "первого класса или люкс", "first"),
    )
    for key, title, buckets, label, buy_key in passenger_defs:
        if seats is None:
            rows.append(_row(
                key, title, VERDICT_UNKNOWN,
                "%s — наличие кают не проверено" % _NO_MODULES_NOTE))
            continue
        got = sum(seats[b] for b in buckets)
        if got > 0:
            rows.append(_row(key, title, VERDICT_OK,
                             "мест класса %s: %d — сверьте с требованием задания "
                             "в игре" % (label, got)))
        else:
            rows.append(_row(key, title, VERDICT_NO,
                             "кают класса %s в фите не обнаружено" % label,
                             _CABIN_BUY_NAME[buy_key]))

    if not modules_known:
        rows.append(_row(
            "mining", "Добыча и доставка руды или металлов", VERDICT_UNKNOWN,
            "%s — наличие рефайнера и контроллеров лимпетов не проверено"
            % _NO_MODULES_NOTE, _BUY_MINING))
    else:
        has_ref = bool(groups & MINING_GROUPS)
        has_limpet = bool(groups & LIMPET_GROUPS)
        has_cargo = cargo > 0
        missing = []
        if not has_ref:
            missing.append("рефайнера")
        if not has_limpet:
            missing.append("контроллера лимпетов")
        if not has_cargo:
            missing.append("грузового трюма")
        if not missing:
            rows.append(_row(
                "mining", "Добыча и доставка руды или металлов",
                "подходит [ОЦЕНКА]",
                "рефайнер и контроллер лимпетов присутствуют, трюм занят — "
                "оценка без учёта инженерии и ранга [ОЦЕНКА]"))
        else:
            rows.append(_row(
                "mining", "Добыча и доставка руды или металлов",
                VERDICT_PARTIAL,
                "не хватает: %s — оценка без учёта инженерии [ОЦЕНКА]"
                % ", ".join(missing), _BUY_MINING))

    if not modules_known:
        rows.append(_row(
            "combat", "Боевая охота или истребление целей", VERDICT_UNKNOWN,
            "%s — наличие оружия и щитов не проверено" % _NO_MODULES_NOTE,
            "Multi-Cannon; Beam Laser; Shield Generator"))
    else:
        has_weapon = bool(groups & COMBAT_HP_GROUPS)
        has_shield = bool(groups & SHIELD_GROUPS)
        if has_weapon and has_shield:
            rows.append(_row(
                "combat", "Боевая охота или истребление целей", VERDICT_PARTIAL,
                "оружие и щиты присутствуют — оценка без учёта боевого ранга "
                "и инженерии [ОЦЕНКА]",
                "Multi-Cannon; Beam Laser; Shield Generator"))
        elif has_weapon:
            rows.append(_row(
                "combat", "Боевая охота или истребление целей", VERDICT_PARTIAL,
                "оружие присутствует, щитов не обнаружено — оценка [ОЦЕНКА]",
                "Shield Generator"))
        else:
            rows.append(_row(
                "combat", "Боевая охота или истребление целей", VERDICT_NO,
                "в фите не обнаружены оружие и щиты",
                "Multi-Cannon; Beam Laser; Shield Generator"))

    return rows


def filter_only_fitting(rows):
    """Строки таблицы пригодности без «не подходит» (чекбокс WM2)."""
    return [r for r in (rows or []) if r.get("verdict") != VERDICT_NO]


# --------------------------------------------------------------------------
# Калькулятор выгоды задания
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class MissionProfit:
    reward_cr: float
    cargo_t: float
    dist_ly: float | None
    distance_known: bool
    jumps: int | None
    t_cycle_min: float
    cr_per_t: float | None
    cr_per_h: float | None
    backtrack_pct: float
    flags: tuple
    range_note: str


def estimate_mission_profit(reward_cr, cargo_t, dist_ly, cfg,
                            backtrack_pct: float = 100.0) -> MissionProfit:
    """Выгода одного задания. Время — ТОЛЬКО trade_engine.estimate_time_min.

    cfg — готовый TradeConfig (собирает UI через settings.to_trade_config):
    только он несёт sco_multiplier / sco_threshold_ly / scouting, без них
    время короткого плеча завышается до 1,4x.

    backtrack_pct — доля времени обратного плеча, потраченного впустую, %:
    100 — обратный путь целиком пустой (конвенция торговых петель),
    меньше — часть обратного плеча уходит на следующее задание.
    """
    reward = max(0.0, _num(reward_cr, 0.0))
    cargo = max(0.0, _num(cargo_t, 0.0))
    pct = max(0.0, min(100.0, _num(backtrack_pct, 100.0)))
    dist = None if dist_ly is None else _num(dist_ly, 0.0)
    distance_known = dist is not None and dist > 0

    jump_range = _num(getattr(cfg, "jump_range_ly", 0.0), 0.0)
    t_dock = _num(getattr(cfg, "t_dock_min", 0.0), 0.0)
    t_intra = _num(getattr(cfg, "t_intra_min", 0.0), 0.0)

    flags: list[str] = []
    if pct < 100.0:
        flags.append("backtrack_partial")

    if distance_known and jump_range > 0:
        jumps = max(1, int(math.ceil(dist / jump_range)))
        t_out = estimate_time_min([dist], 2, cfg)
        t_back = estimate_time_min([dist], 0, cfg)
        t_cycle = t_out + t_back * pct / 100.0
        range_note = "дальность прыжка %s ly из настроек" % fmt_dec(jump_range, 1)
    else:
        jumps = None
        if distance_known:
            flags.append("no_jump_range")
            range_note = "дальность прыжка не задана — число прыжков не оценивается"
        else:
            flags.append("no_distance")
            range_note = "расстояние не задано — межзвёздное плечо не считается"
        t_cycle = 2.0 * t_dock + t_intra

    if t_cycle <= 0:
        flags.append("zero_time")

    cr_per_t = reward / cargo if cargo > 0 else None
    cr_per_h = reward / t_cycle * 60.0 if t_cycle > 0 else None

    return MissionProfit(
        reward_cr=reward, cargo_t=cargo, dist_ly=dist,
        distance_known=distance_known, jumps=jumps, t_cycle_min=t_cycle,
        cr_per_t=cr_per_t, cr_per_h=cr_per_h, backtrack_pct=pct,
        flags=tuple(flags), range_note=range_note,
    )


def best_cr_per_h(*groups):
    """Лучшее положительное CR/час из текущей торговой выдачи либо None."""
    values: list[float] = []
    for group in groups:
        if group is None:
            continue
        if isinstance(group, (int, float)) and not isinstance(group, bool):
            values.append(float(group))
            continue
        try:
            iterator = iter(group)
        except TypeError:
            continue
        for value in iterator:
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                values.append(float(value))
    positive = [v for v in values if v > 0]
    return max(positive) if positive else None


def format_mission_profit(profit: MissionProfit,
                          best_trade_cr_per_h=None) -> list[str]:
    """Строки результата калькулятора (для QLabel волны WM2/WM3)."""
    lines = ["Награда за задание: %s CR" % fmt_cr(profit.reward_cr)]
    lines.append("CR за тонну: %s" % (
        fmt_cr(profit.cr_per_t) if profit.cr_per_t is not None else DASH))

    if profit.jumps is not None:
        lines.append("Число прыжков до цели: %d (%s)"
                     % (profit.jumps, profit.range_note))
    else:
        lines.append("Число прыжков до цели: %s (%s)" % (DASH, profit.range_note))

    lines.append("Время цикла: %s мин [ОЦЕНКА]"
                 % fmt_dec(profit.t_cycle_min, 1))
    if profit.cr_per_h is not None:
        lines.append("CR/час задания: %s CR/ч [ОЦЕНКА]" % fmt_cr(profit.cr_per_h))
    else:
        lines.append("CR/час задания: %s (время цикла не даёт оценки)" % DASH)

    if not profit.distance_known:
        lines.append("Расстояние не задано — время и число прыжков без учёта "
                     "межзвёздного плеча [ОЦЕНКА]")

    best = best_cr_per_h(best_trade_cr_per_h)
    if best is None:
        lines.append(NO_TRADE_NOTE)
        return lines

    lines.append("Лучшая торговля в текущей выдаче: ~%s CR/ч [ОЦЕНКА]."
                 % fmt_cr(best))
    if profit.cr_per_h is not None:
        relation = "выше" if profit.cr_per_h > best else (
            "ниже" if profit.cr_per_h < best else "столько же")
        lines.append("Задание: %s CR/ч [ОЦЕНКА] — %s торговли."
                     % (fmt_cr(profit.cr_per_h), relation))
    lines.append(TRADE_TIME_CAVEAT)
    if profit.backtrack_pct < 100.0:
        lines.append(BACKTRACK_PARTIAL_NOTE)
    return lines