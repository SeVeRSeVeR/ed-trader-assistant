# -*- coding: utf-8 -*-
"""Тесты app/fit_shopping_planner.py (заказ W5-J2, night-fit 2027-01-02).

Изоляция: ED_TRADER_USER_DATA/ED_JOURNAL_DIR — временные папки ДО импортов
приложения; кэш станций — мок-БД cache_db.upsert_equipment_stations в
tempdir (стиль test_equipment.py, пункт 5 «Жадный план закупки»). Сеть НЕ
трогается: расширение радиуса проверяется на мок-загрузчике-регистраторе,
обвязка «кнопки» — на sentinel-fetch, падающем при любом вызове.

Запуск: python _scratch/night-fit-tools/run_target_tests.py
app/tests/test_fit_shopping_planner.py"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="ed_fit_shop_plan_test_")
os.environ.setdefault("ED_TRADER_USER_DATA", str(Path(_TMP.name) / "userdata"))
os.environ.setdefault("ED_JOURNAL_DIR", str(Path(_TMP.name) / "journal"))

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import cache_db, equipment_engine as ee, fit_shopping_planner as fsp  # noqa: E402

FAILURES = []
CHECKS = 0


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def _mk_db(stations, name="plan.db"):
    db = Path(_TMP.name) / name
    cache_db.upsert_equipment_stations(db, stations, "2027-01-02T10:00:00Z")
    return db


def _station(mid, name, system, x, y, z, modules):
    return {"market_id": mid, "name": name, "system_name": system,
            "x": x, "y": y, "z": z, "distance_ls": 100, "large_pads": 2,
            "outfitting_updated_at": "2027-01-02T09:00:00Z",
            "modules": modules, "ships": []}


def _mod(sym, price):
    return {"symbol": sym, "name": sym, "cls": 1, "rating": "A", "price": price}


class FetchRecorder:
    """Мок-загрузчик кэша: только REGISTRирует вызовы, сеть не трогает."""

    def __init__(self):
        self.calls = []

    def __call__(self, anchor_name, radius_ly):
        self.calls.append((anchor_name, round(radius_ly, 3)))
        return None


def _no_network_fetch(*args, **kwargs):
    raise AssertionError("сеть/загрузчик не должен вызываться при свежем кэше")


def test_module_is_clean():
    src = (ROOT / "app" / "fit_shopping_planner.py").read_text(encoding="utf-8")
    # «sync_service» в docstring — подсказка вызывающей стороне, запрещён
    # именно импорт модуля.
    for bad in ("PySide6", "import requests", "urllib.request", "socket",
                "import sync_service"):
        ok(bad not in src, "fit_shopping_planner не содержит %r" % bad)


def test_auto_radius_expands_on_uncovered():
    """DOD п.1: при непокрытых позициях радиус растёт r->r*1.5 до ~100 ly
    с лимитом шагов; загрузчик — мок, сеть не трогается."""
    db = _mk_db([
        _station(1, "NearHub", "P", 0, 0, 0, [_mod("ML", 6800)]),
        _station(2, "FarHub", "FarSys", 45, 0, 0, [_mod("RF", 113400)]),
    ], "auto1.db")
    positions = [{"pos_key": "a", "label": "ML #1", "symbol": "ML", "cost": 6800},
                 {"pos_key": "b", "label": "ML #2", "symbol": "ML", "cost": 6800},
                 {"pos_key": "c", "label": "RF #1", "symbol": "RF", "cost": 113400}]
    fr = FetchRecorder()
    plan = fsp.plan_with_auto_radius(positions, db, anchor_name="P",
                                     anchor_xyz=(0.0, 0.0, 0.0), radius_ly=20.0,
                                     fetch=fr)
    ok(plan["meta"]["radius_history"] == [20.0, 30.0, 45.0]
       and plan["meta"]["auto_radius_steps"] == 3
       and plan["meta"]["auto_radius_grew"] is True,
       "радиус 20 -> 30 -> 45 (шагов 3), история в meta.radius_history")
    ok(fr.calls == [("P", 30.0), ("P", 45.0)],
       "fetch вызван по одному разу на каждый шаг расширения (мок, без сети)")
    ok(len(plan["uncovered"]) == 0 and plan["positions_covered"] == 3
       and len(plan["stops"]) == 2,
       "после расширения все 3 позиции покрыты двумя остановками")


def test_auto_radius_limits():
    """DOD п.1: лимит шагов и потолок радиуса ~100 ly."""
    db = _mk_db([_station(1, "Empty", "P", 5, 0, 0, [_mod("ZZ", 10)])],
                "auto2.db")
    positions = [{"pos_key": "x", "label": "NO", "symbol": "NOWHERE",
                  "cost": 100}]
    fr = FetchRecorder()
    plan = fsp.plan_with_auto_radius(positions, db, anchor_name="P",
                                     anchor_xyz=(0.0, 0.0, 0.0), radius_ly=20.0,
                                     max_steps=1, fetch=fr)
    ok(plan["meta"]["radius_history"] == [20.0]
       and plan["meta"]["auto_radius_steps"] == 1
       and fr.calls == [] and len(plan["uncovered"]) == 1,
       "max_steps=1: expansions нет, fetch не вызван, uncovered сохранён честно")
    fr2 = FetchRecorder()
    plan2 = fsp.plan_with_auto_radius(positions, db, anchor_name="P",
                                      anchor_xyz=(0.0, 0.0, 0.0), radius_ly=90.0,
                                      max_steps=4, fetch=fr2)
    ok(plan2["meta"]["radius_history"] == [90.0, 100.0]
       and fr2.calls == [("P", 100.0)],
       "потолок radius_max_ly=100: 90 -> 100, дальше радиус не растёт (стоп)")


def test_best_tier_index_fixed_data():
    """DOD п.2: ранжирование CR за Δметрики возвращает индекс «выгодной»
    ступени на фиксированных данных."""
    rows = [
        {"tier": None, "is_current_loadout": True},
        {"tier": "T1", "delta_step_cost_cr": 100_000, "delta_metric": 10},
        {"tier": "T2", "delta_step_cost_cr": 500_000, "delta_metric": 100},
        {"tier": "T3", "cost_cr": 2_000_000, "delta_metric": 100},
        {"tier": "T4", "delta_step_cost_cr": 50_000, "delta_metric": -20},
        {"tier": "T5", "delta_step_cost_cr": None, "delta_metric": None},
    ]
    ok(fsp.best_tier_index(rows) == 2,
       "выгодна T2: 500 000 CR / 100 = 5 000 CR за Δметрики — минимум "
       "(T1=10 000, T3=20 000; T4 ухудшает метрику, T5 без данных — вне игры)")
    tie = [
        {"tier": "T1", "delta_step_cost_cr": 100_000, "delta_metric": 10},
        {"tier": "T2", "delta_step_cost_cr": 500_000, "delta_metric": 100},
        {"tier": "T3", "delta_step_cost_cr": 1_000_000, "delta_metric": 200},
    ]
    ok(fsp.best_tier_index(tie) == 2,
       "равенство отношения 5 000: выигрывает ступень с бОльшим |Δметрики| (T3)")
    lower = [
        {"tier": "L1", "delta_step_cost_cr": 300_000, "delta_metric": -10},
        {"tier": "L2", "delta_step_cost_cr": 900_000, "delta_metric": -100},
    ]
    ok(fsp.best_tier_index(lower, higher_is_better=False) == 1,
       "higher_is_better=False: T2 (9 000 CR за |Δ|) выгоднее L1 (30 000)")
    ok(fsp.best_tier_index([]) is None and fsp.best_tier_index(rows[:1]) is None,
       "пустой список и только Loadout-строка -> None")


def test_build_wrapper_no_network_fresh_cache():
    """DOD п.3: обвязка «кнопки» строит план+маршрут БЕЗ сети при свежем
    кэше (offscreen-раннер; fetch — sentinel, падающий при вызове)."""
    db = _mk_db([
        _station(1, "HubA", "P", 5, 0, 0, [_mod("ML", 6800), _mod("RF", 113400)]),
        _station(2, "HubB", "Other", -12, 0, 0, [_mod("FARMOD", 500)]),
    ], "wrap1.db")
    positions = [
        {"pos_key": "a", "label": "ML", "symbol": "ML", "cost": 6800},
        {"pos_key": "b", "label": "RF", "symbol": "RF", "cost": 113400},
        {"pos_key": "c", "label": "FAR", "symbol": "FARMOD", "cost": 500},
    ]
    res = fsp.build_shopping_plan_and_route(
        positions, db, anchor_name="P", anchor_xyz=(0.0, 0.0, 0.0),
        radius_ly=20.0, fetch=_no_network_fetch, jump_range_ly=15.0)
    plan, route = res["plan"], res["route"]
    ok(len(plan["uncovered"]) == 0 and plan["positions_covered"] == 3
       and plan["meta"]["auto_radius_steps"] == 1,
       "свежий кэш: план собран за 1 шаг без расширений и без сети")
    ok(route is not None and len(route.order) == 2
       and route.order[0]["station_name"] in ("HubA", "HubB")
       and route.total_distance_ly is not None,
       "маршрут построен по остановкам плана (nearest-neighbour от якоря)")
    ok("Маршрут" in res["route_text"] and "эвристика" in res["route_text"].lower(),
       "route_text содержит порядок объезда и пометку «эвристика, не оптимум»")
    ok("Всего остановок: 2" in res["plan_text"],
       "plan_text — текст equipment_engine.shopping_plan_text")
    empty = fsp.build_shopping_plan_and_route(
        [], db, anchor_name="P", anchor_xyz=(0.0, 0.0, 0.0),
        fetch=_no_network_fetch)
    ok(empty["route"] is None and empty["route_text"] == ""
       and empty["plan"]["positions_total"] == 0,
       "пустой список позиций: план пуст, маршрут None, текста маршрута нет")


def test_merc_positions_separate_block():
    """DOD п.4: MERCOIN-позиции — отдельный блок в shopping_plan_text и НЕ
    попадают в CR-сумму/кредитный «НЕ НАЙДЕНО»."""
    plan = {
        "meta": {"anchor_name": "P"},
        "stops": [{"station_name": "MercStation", "system_name": "P",
                   "distance_ly": 3.0, "distance_ls": 200, "age_text": "1 ч",
                   "age_basis": "тест", "stale": False,
                   "items": [{"label": "Support Focused PD", "symbol": "M1",
                              "qty": 1, "unit_price": 550,
                              "price_kind": "merc_coins", "line_cost": 0},
                             {"label": "Лазер", "symbol": "M2", "qty": 1,
                              "unit_price": 1000, "price_kind": "station",
                              "line_cost": 1000}],
                   "stop_cost": 1000}],
        "uncovered": [
            {"pos_key": "u1", "label": "Heavy Duty MRP", "symbol": "M3",
             "cost": None, "currency": "MERCOIN"},
            {"pos_key": "u2", "label": "Дефицитный модуль", "symbol": "M4",
             "cost": 100},
        ],
        "positions_total": 4, "positions_covered": 2, "total_cost": 1000,
    }
    text = ee.shopping_plan_text(plan)
    ok("отдельный блок" in text.lower() and "Merc Coins" in text,
       "Merc-позиции выведены отдельным блоком с явной валютой «Merc Coins»")
    ok("Heavy Duty MRP" in text and "Support Focused PD" in text,
       "обе Merc-позиции (item и uncovered topup-запись) в Merc-блоке")
    cr_part = text.split("НЕ НАЙДЕНО")[1] if "НЕ НАЙДЕНО" in text else ""
    ok("Heavy Duty MRP" not in cr_part and "Дефицитный модуль" in cr_part,
       "в кредитный «НЕ НАЙДЕНО» Merc-позиция не попала, CR-позиция — попала")
    ok("расчётная сумма известных цен: 1 000 CR" in text,
       "CR-сумма плана не содержит Merc-позиции (550 не прибавлены)")
    ok("ARX" not in text,
       "«ARX» в тексте нет (валюта только «Merc Coins»)")


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        print("=== %s ===" % t.__name__)
        t()
    if FAILURES:
        print("RESULT: FAIL — %d из %d проверок: %s"
              % (len(FAILURES), CHECKS, "; ".join(FAILURES)))
        return 1
    print("RESULT: PASS — %d проверок в %d тестах" % (CHECKS, len(tests)))
    return 0


if __name__ == "__main__":
    sys.exit(main())