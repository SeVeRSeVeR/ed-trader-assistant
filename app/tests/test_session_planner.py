"""Тесты app/session_planner.py — планировщик сессии (EXEC-P1, крупный
batch 2026-12-29).

Синтетические регионы (БЕЗ сети, БЕЗ реальных данных — кроме интеграционных
проверок топлива с реальными data/coriolis (корабль Adder) — как
test_chain_engine.py N5):
  base — Alpha(0,0,0)/Beta(10,0,0)/Gamma(0,10,0)/Delta(26,0,0): Delta за
    jump_range=15 от ВСЕХ остальных систем (тест дальности); экономика:
    Silver Alpha@200 -> Gamma@280 (маржа 80), Titanium Gamma@500 ->
    Beta@600 (маржа 100), Silver Beta@250 -> Gamma@280 (маржа 30),
    Gold Alpha@100 -> Beta@150 (маржа 50). Жадный план (капитал 100К,
    трюм 30, top 3): silver 2400 -> titanium 3000 -> silver 900.
  tie — два идентичных рынка в разных системах (тай-брейк полным ключом).
  contraband — Zeta Yard с prohibited-списком (отсев/метка).

Покрытие (анализ major-p1-analysis §4): детерминизм (два прогона +
перемешанный порядок входа), ограничения дальности/капитала/времени
(budget_status='last_step_over_budget' с пометкой), стыковка шагов
(система продажи N = вход N+1, 0 прыжков), laden-guard, топливо [ОЦЕНКА]
и честный фолбэк, возраст/контрабанда/риск P2, пустой/битый регион,
валидация конфига, CJK=0, UI-smoke (кнопка «План сессии…», диалог,
воркер на синтетическом кэше, таблица шагов, ошибка без кэша — БЕЗ модалок).

Запуск: из корня `python app/tests/test_session_planner.py` или run_all.py.
"""
from __future__ import annotations

import copy
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_p1_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.session_planner import (  # noqa: E402
    BUDGET_FITS, BUDGET_LAST_OVER, BUDGET_NO_PLAN, TRANSITION_STYKOVKA,
    SessionPlanConfig, build_session_plan)

NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
FRESH = (NOW - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

CHECKS = 0


def ok(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _com(symbol, buy, sell, supply=0, demand=0):
    return {"symbol": symbol, "name": symbol, "category": "Metals",
            "buy_price": buy, "sell_price": sell, "supply": supply,
            "demand": demand}


def _st(name, sid, coms, pads=None, data_date=FRESH, prohibited=None):
    st = {"id": sid, "name": name, "type": "Orbis Starport",
          "landing_pads": pads, "market_update_time": data_date,
          "data_date": data_date, "commodities": coms}
    if prohibited is not None:
        st["prohibited_commodities"] = prohibited
    return st


def _sys(name, x, y, z, stations):
    return {"name": name, "id64": None,
            "coords": {"x": float(x), "y": float(y), "z": float(z)},
            "distance_ly": 0.0, "stations": stations}


def base_region():
    """Alpha(0,0,0)/Beta(10,0,0)/Gamma(0,10,0)/Delta(26,0,0). Delta — за
    jump_range=15 от ВСЕХ систем (Alpha 26, Beta 16, Gamma ~27.9)."""
    return {
        "meta": {"anchor": "Alpha", "radius_ly": 30.0, "source": "edsm",
                 "generated_at": FRESH},
        "anchor": {"name": "Alpha",
                   "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                   "distance_ly": 0.0},
        "systems": [
            _sys("Alpha", 0, 0, 0,
                 [_st("Alpha Port", 1,
                      [_com("gold", 100, 0, supply=500),
                       _com("silver", 200, 0, supply=500)])]),
            _sys("Beta", 10, 0, 0,
                 [_st("Beta Hub", 2,
                      [_com("gold", 0, 150, demand=500),
                       _com("silver", 250, 0, supply=500),
                       _com("titanium", 0, 600, demand=500)])]),
            _sys("Gamma", 0, 10, 0,
                 [_st("Gamma Mine", 3,
                      [_com("silver", 0, 280, demand=500),
                       _com("titanium", 500, 0, supply=500)])]),
            _sys("Delta", 26, 0, 0,
                 [_st("Delta Depot", 4,
                      [_com("gold", 0, 400, demand=500)])]),
        ],
    }


def _cfg(**kw):
    base = dict(time_budget_h=2.0, top_n_steps=3, cargo_max_t=30.0,
                capital_cr=100_000.0, anchor_system="Alpha")
    base.update(kw)
    return SessionPlanConfig(**base)


# ------------------------------------------------------- 1) базовый план


def test_basic_plan():
    plan = build_session_plan(base_region(), _cfg(), now=NOW)
    ok(plan.budget_status == BUDGET_FITS, "базовый план: статус fits")
    ok(len(plan.steps) == 3, "базовый план: 3 шага (top_n_steps=3)")
    # жадный ранг CR/час лега: silver Alpha->Gamma (маржа 80) первым
    s1, s2, s3 = plan.steps
    ok((s1.symbol, s1.buy_system_name, s1.sell_system_name)
       == ("silver", "Alpha", "Gamma"),
       "шаг 1: silver Alpha -> Gamma (маржа 80 — лучший CR/час): %s" % s1)
    ok((s2.symbol, s2.buy_system_name, s2.sell_system_name)
       == ("titanium", "Gamma", "Beta"),
       "шаг 2: titanium Gamma -> Beta (маржа 100): %s" % s2)
    ok((s3.symbol, s3.buy_system_name, s3.sell_system_name)
       == ("silver", "Beta", "Gamma"),
       "шаг 3: silver Beta -> Gamma: %s" % s3)
    ok([s.profit_cr for s in plan.steps] == [2400, 3000, 900],
       "прибыли шагов 2400/3000/900: %s"
       % [s.profit_cr for s in plan.steps])
    ok(plan.total_profit_cr == 6300, "суммарная прибыль 6300: %s"
       % plan.total_profit_cr)
    ok(abs(plan.total_time_min - 15.0) < 1e-9,
       "суммарное время 15 мин (3 леги по 5: SCO+посадка): %s"
       % plan.total_time_min)
    ok(plan.total_jumps == 3, "всего прыжков 3: %s" % plan.total_jumps)
    ok(abs(plan.cr_per_h - 6300 / 15.0 * 60.0) < 1e-9,
       "CR/час плана = прибыль/время*60: %s" % plan.cr_per_h)
    ok(all(abs(s.time_min - 5.0) < 1e-9 for s in plan.steps),
       "время каждого шага 5 мин [ОЦЕНКА]: %s"
       % [s.time_min for s in plan.steps])
    ok(abs(plan.max_data_age_h - 1.0) < 1e-9,
       "max_data_age_h = 1 ч (все данные свежие): %s" % plan.max_data_age_h)
    ok(plan.anchor_system == "Alpha", "якорь — система Alpha")
    ok(plan.total_fuel_t is None, "ship=None: total_fuel_t = None (честно)")
    ok(all(s.fuel_t is None for s in plan.steps),
       "ship=None: fuel_t каждого шага = None")
    ok(plan.fuel_cost_cr is None, "без цены топлива fuel_cost_cr = None")
    ok(len(plan.disclaimers) >= 5,
       "дислеймеры честности непустые: %d" % len(plan.disclaimers))
    joined = " ".join(plan.disclaimers)
    ok("ОЦЕНКА" in joined and "не проверялась" in joined,
       "дислеймеры содержат [ОЦЕНКА] и «цепочка систем не проверялась»")
    ok(any("топливо не оценивается" in d for d in plan.disclaimers),
       "без данных корабля — дислеймер «топливо не оценивается»")


def test_stykovka():
    """Стыковка: система продажи шага N = система покупки шага N+1;
    переход — «стыковка», 0 прыжков; первый шаг — None."""
    plan = build_session_plan(base_region(), _cfg(), now=NOW)
    ok(plan.steps[0].transition_from_prev is None,
       "шаг 1: transition_from_prev = None (старт в якоре)")
    for i in range(1, len(plan.steps)):
        prev, cur = plan.steps[i - 1], plan.steps[i]
        ok(cur.buy_system_name == prev.sell_system_name,
           "стыковка %d->%d: система покупки == система продажи предыдущего"
           % (i, i + 1))
        ok(cur.buy_station_name == prev.sell_station_name,
           "стыковка %d->%d: станция покупки == станция продажи" % (i, i + 1))
        ok(cur.transition_from_prev == TRANSITION_STYKOVKA,
           "шаг %d: переход помечен «стыковка»" % (i + 1))
        ok(cur.transition_hops == 0 and cur.transition_fuel_t is None,
           "шаг %d: стыковка — 0 прыжков, топливо перехода не начислено"
           % (i + 1))


def test_determinism():
    """Детерминизм: два прогона — идентичный план; перемешанный порядок
    систем/станций входа — тот же план."""
    plan_a = build_session_plan(base_region(), _cfg(), now=NOW)
    plan_b = build_session_plan(base_region(), _cfg(), now=NOW)
    ok(plan_a == plan_b, "детерминизм: два прогона полностью равны")
    region = base_region()
    region["systems"] = list(reversed(region["systems"]))
    for srec in region["systems"]:
        srec["stations"] = list(reversed(srec["stations"]))
    plan_c = build_session_plan(region, _cfg(), now=NOW)
    ok(plan_c == plan_a,
       "детерминизм: перемешанный порядок входа — тот же план")
    # входной кэш НЕ мутируется
    src = base_region()
    snapshot = copy.deepcopy(src)
    build_session_plan(src, _cfg(), now=NOW)
    ok(src == snapshot, "входной кэш region не мутируется")


def test_range_limit():
    """Дальность: Delta (26 ly от Alpha, 16 от Beta, ~27.9 от Gamma) за
    jump_range=15 — лега через Delta НЕ входит в план, даже несмотря на
    огромную маржу (gold 100 -> 400)."""
    plan = build_session_plan(base_region(), _cfg(top_n_steps=12), now=NOW)
    for s in plan.steps:
        ok("Delta" not in (s.buy_system_name, s.sell_system_name),
           "lega через Delta исключена (дальность > jump_range): %s" % s)
    # та же геометрия при jump_range=30: Delta достижима из Alpha — лега есть
    plan30 = build_session_plan(base_region(),
                                _cfg(top_n_steps=1, jump_range_ly=30.0),
                                now=NOW)
    ok(plan30.steps and plan30.steps[0].sell_system_name == "Delta",
       "jump_range=30: лега Alpha -> Delta (gold 100 -> 400) строится: %s"
       % (plan30.steps[0] if plan30.steps else None))


def test_capital_limits():
    """Капитал: объём ограничен capital//buy; при capital=0 план пуст."""
    plan = build_session_plan(base_region(),
                              _cfg(top_n_steps=1, capital_cr=2000.0),
                              now=NOW)
    ok(len(plan.steps) == 1 and plan.steps[0].volume_t == 20.0,
       "капитал 2000 @ buy 100: объём 20 т (capital//buy): %s"
       % (plan.steps[0].volume_t if plan.steps else None))
    ok(plan.steps[0].profit_cr == 1000,
       "капитал 2000: прибыль 20*50 = 1000: %s" % plan.steps[0].profit_cr)
    # реинвестиция: капитал растёт на прибыль шага
    plan2 = build_session_plan(base_region(), _cfg(top_n_steps=2), now=NOW)
    ok(len(plan2.steps) == 2, "два шага для проверки реинвестиции")
    # capital=0 -> объём 0 -> кандидатов нет -> no_plan
    plan0 = build_session_plan(base_region(), _cfg(capital_cr=0.0), now=NOW)
    ok(plan0.budget_status == BUDGET_NO_PLAN and not plan0.steps,
       "capital=0: план пуст (no_plan): %s" % plan0.budget_status)
    ok(plan0.budget_note, "capital=0: честное объяснение в budget_note")


def test_min_profit_filter():
    """min_profit_cr отсекает шаг с прибылью ниже порога."""
    plan = build_session_plan(base_region(), _cfg(min_profit_cr=1000.0),
                              now=NOW)
    ok(all(s.profit_cr >= 1000 for s in plan.steps),
       "min_profit_cr=1000: все шаги >= 1000: %s"
       % [s.profit_cr for s in plan.steps])
    ok(len(plan.steps) == 2,
       "шаг silver Beta->Gamma (900 CR) отсеян: %d шага" % len(plan.steps))


def test_time_budget():
    """Бюджет: лучший кандидат не влезает в остаток — ПОСЛЕДНИЙ шаг с
    пометкой «время вышло», budget_status='last_step_over_budget'
    (молчаливой обрезки хвоста нет)."""
    # 3 леги по 5 мин; бюджет 9 мин: шаг 1 (5) влезает, шаг 2 (5) — нет
    # (остаток 4) -> шаг 2 добавлен как последний с пометкой.
    plan = build_session_plan(base_region(),
                              _cfg(time_budget_h=9 / 60.0), now=NOW)
    ok(plan.budget_status == BUDGET_LAST_OVER,
       "бюджет 9 мин: статус last_step_over_budget: %s"
       % plan.budget_status)
    ok(len(plan.steps) == 2,
       "бюджет 9 мин: 2 шага (1 по бюджету + 1 сверх): %d" % len(plan.steps))
    last = plan.steps[-1]
    ok(last.note and "время вышло" in last.note,
       "последний шаг помечен «время вышло»: %s" % last.note)
    ok("5 мин" in last.note and "4 мин" in last.note,
       "пометка шага содержит минуты лега и остатка: %s" % last.note)
    ok(plan.budget_note and "время вышло" in plan.budget_note
       and "5 мин" in plan.budget_note and "4 мин" in plan.budget_note,
       "budget_note: шаг занимает 5 мин при остатке 4 мин: %s"
       % plan.budget_note)
    ok(plan.budget_note.split()[3] == "2",
       "budget_note указывает номер шага: %s" % plan.budget_note)
    # бюджет, в который влезает всё: статус fits
    plan_fits = build_session_plan(base_region(), _cfg(time_budget_h=1.0),
                                   now=NOW)
    ok(plan_fits.budget_status == BUDGET_FITS and len(plan_fits.steps) == 3,
       "бюджет 60 мин: 3 шага, статус fits")
    ok(plan_fits.budget_note is None, "fits: budget_note = None")


def test_top_n_steps():
    plan = build_session_plan(base_region(), _cfg(top_n_steps=1), now=NOW)
    ok(len(plan.steps) == 1, "top_n_steps=1: ровно 1 шаг")
    plan12 = build_session_plan(base_region(), _cfg(top_n_steps=12), now=NOW)
    ok(len(plan12.steps) == 12,
       "top_n_steps=12: план заполнен до лимита (жадный цикл Beta<->Gamma): %d"
       % len(plan12.steps))# --------------------------------------------- 2) топливо/laden/корабль


def test_fuel_and_laden():
    """Топливо [ОЦЕНКА] (Adder, реальные data/coriolis — как test_chain_engine
    N5): fuel_t > 0 на межсистемных шагах; laden-guard гружёной лега отсекает;
    лёгкий груз — достраивается; неизвестный корабль — честный фолбэк."""
    plan = build_session_plan(base_region(),
                              _cfg(ship="Adder", mass_empty_t=10.0),
                              now=NOW)
    ok(len(plan.steps) == 3, "ship=Adder: план тот же (3 шага)")
    ok(plan.total_fuel_t is not None and plan.total_fuel_t > 0,
       "total_fuel_t > 0: %s" % plan.total_fuel_t)
    ok(all(s.fuel_t is not None and s.fuel_t > 0 for s in plan.steps),
       "fuel_t > 0 на всех межсистемных шагах: %s"
       % [s.fuel_t for s in plan.steps])
    ok(abs(plan.total_fuel_t - sum(s.fuel_t for s in plan.steps)) < 1e-12,
       "total_fuel_t = сумма fuel_t шагов")
    ok(plan.total_profit_cr == 6300,
       "топливо — метрика, не фильтр прибыли (6300 CR): %s"
       % plan.total_profit_cr)
    # масса лега = пустая + объём -> меньший трюм => меньшее топливо
    plan5 = build_session_plan(base_region(),
                               _cfg(top_n_steps=1, ship="Adder",
                                    mass_empty_t=10.0, cargo_max_t=5.0),
                               now=NOW)
    ok(plan5.steps and plan5.steps[0].fuel_t is not None
       and plan.steps[0].fuel_t > plan5.steps[0].fuel_t > 0,
       "трюм 30 т > 5 т -> топливо шага 1 больше (%s > %s)"
       % (plan.steps[0].fuel_t, plan5.steps[0].fuel_t if plan5.steps else None))
    # идемпотентность: повторный расчёт побитово равен
    again = build_session_plan(base_region(),
                               _cfg(ship="Adder", mass_empty_t=10.0),
                               now=NOW)
    ok(again == plan, "топливо: повторный расчёт == первый (идемпотентность)")


def test_laden_guard():
    """Laden-guard (образец test_chain_engine 10g): гружёная лега с прыжком
    дальше laden-дальности отсекается; лёгкий груз — достраивается.
    Adder (real data): масса 10 т; гружёная 40 т даёт laden ~17.7 ly < 25;
    лёгкая 15 т — ~47 ly > 25."""
    far = {
        "meta": {"anchor": "Alpha", "source": "edsm"},
        "anchor": {"name": "Alpha",
                   "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                   "distance_ly": 0.0},
        "systems": [
            _sys("Alpha", 0, 0, 0,
                 [_st("Alpha Port", 1, [_com("gold", 100, 0, supply=500)])]),
            _sys("Beta", 25, 0, 0,
                 [_st("Beta Hub", 2, [_com("gold", 0, 150, demand=500)])]),
        ],
    }
    plan_ns = build_session_plan(far, _cfg(jump_range_ly=30.0), now=NOW)
    ok(len(plan_ns.steps) == 1,
       "без корабля 25 ly достижимы (дальность 30): %d" % len(plan_ns.steps))
    plan_laden = build_session_plan(
        far, _cfg(jump_range_ly=30.0, ship="Adder", mass_empty_t=10.0),
        now=NOW)
    ok(plan_laden.budget_status == BUDGET_NO_PLAN and not plan_laden.steps,
       "laden-guard: гружёная лега (40 т, прыжок 25 ly > ~17.7 ly) -> нет плана")
    ok(plan_laden.budget_note, "laden-guard: честное объяснение в budget_note")
    plan_light = build_session_plan(
        far, _cfg(jump_range_ly=30.0, cargo_max_t=5.0, ship="Adder",
                  mass_empty_t=10.0), now=NOW)
    ok(len(plan_light.steps) == 1 and plan_light.total_fuel_t is not None
       and plan_light.total_fuel_t > 0,
       "laden-guard: лёгкий груз (15 т, laden ~47 ly > 25) — plan есть, "
       "топливо > 0 (%s)" % plan_light.total_fuel_t)


def test_fuel_fallback_unknown_ship():
    """Неизвестный корабль — честный фолбэк: топливо «н/д» (None), план
    строится как обычно (дальность — константа)."""
    plan = build_session_plan(base_region(),
                              _cfg(ship="Нет Такого Корабля"), now=NOW)
    ok(len(plan.steps) == 3 and plan.total_profit_cr == 6300,
       "неизвестный ship: план без падения (3 шага, 6300 CR)")
    ok(plan.total_fuel_t is None
       and all(s.fuel_t is None for s in plan.steps),
       "неизвестный ship -> fuel/total = None (фолбэк)")


def test_fuel_price_user_only():
    """CR-стоимость топлива — ТОЛЬКО при явной цене пользователя
    (GAPS-P1-1: источника цены в проекте нет; ноль «по умолчанию» запрещён)."""
    plan_noprice = build_session_plan(base_region(),
                                      _cfg(ship="Adder",
                                           mass_empty_t=10.0), now=NOW)
    ok(plan_noprice.fuel_cost_cr is None,
       "без цены пользователя fuel_cost_cr = None (CR не выдумывается)")
    cfg = _cfg(ship="Adder", mass_empty_t=10.0, fuel_price_cr_per_t=1000.0)
    plan = build_session_plan(base_region(), cfg, now=NOW)
    ok(plan.total_fuel_t is not None
       and abs(plan.fuel_cost_cr - plan.total_fuel_t * 1000.0) < 1e-9,
       "цена пользователя: fuel_cost_cr = total_fuel * цена: %s"
       % plan.fuel_cost_cr)
    ok(any("пользовательская оценка" in d for d in plan.disclaimers),
       "дислеймер «цена топлива — пользовательская оценка»")
    # отрицательная цена — ошибка валидации
    try:
        build_session_plan(base_region(),
                           _cfg(fuel_price_cr_per_t=-1.0), now=NOW)
        ok(False, "отрицательная цена топлива должна давать ValueError")
    except ValueError:
        ok(True, "отрицательная цена топлива -> ValueError")


# ------------------------------------------------- 3) возраст/контрабанда


def test_age_filter():
    """Возраст: max_price_age_h — жёсткий фильтр по САМОЙ СТАРОЙ дате пары
    (CR-7); None — не фильтровать (виден age_flag)."""
    old = (NOW - timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    region = base_region()
    region["systems"][1]["stations"][0]["data_date"] = old  # Beta Hub — 30 ч
    plan_filt = build_session_plan(region, _cfg(max_price_age_h=6.0),
                                   now=NOW)
    ok(all(s.sell_system_name != "Beta" or s.buy_system_name != "Beta"
           for s in plan_filt.steps),
       "пара с 30-часовой ценой отсеяна фильтром 6 ч: %s"
       % [(s.symbol, s.buy_system_name, s.sell_system_name)
          for s in plan_filt.steps])
    ok(len(plan_filt.steps) == 1,
       "фильтр 6 ч: остался только шаг silver Alpha->Gamma: %d"
       % len(plan_filt.steps))
    plan_noage = build_session_plan(region, _cfg(max_price_age_h=None),
                                    now=NOW)
    ok(len(plan_noage.steps) == 3, "без фильтра возраста — 3 шага")
    stale = [s for s in plan_noage.steps if s.data_age_h > 24.0]
    ok(stale and all(s.age_flag == "stale" for s in stale),
       "пара 30 ч помечена stale: %s"
       % [(s.symbol, s.age_flag, s.data_age_h) for s in stale])


def test_contraband():
    """Контрабанда (вердикт §1.6): товар из prohibited-списка станции
    ПРОДАЖИ отсеивается при allow_prohibited=False и помечается при True;
    списка у станции нет -> «unknown» (отсев НЕ происходит)."""
    region = {
        "meta": {"anchor": "Alpha", "source": "edsm"},
        "anchor": {"name": "Alpha",
                   "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                   "distance_ly": 0.0},
        "systems": [
            _sys("Alpha", 0, 0, 0,
                 [_st("Alpha Port", 1, [_com("gold", 100, 0, supply=500)])]),
            _sys("Zeta", 5, 0, 0,
                 [_st("Zeta Yard", 2, [_com("gold", 0, 190, demand=500)],
                      prohibited=["gold"])]),
        ],
    }
    plan_off = build_session_plan(region, _cfg(top_n_steps=1), now=NOW)
    ok(plan_off.budget_status == BUDGET_NO_PLAN,
       "allow_prohibited=False: запрещённая лега отсеяна -> no_plan: %s"
       % plan_off.budget_status)
    plan_on = build_session_plan(region, _cfg(top_n_steps=1,
                                              allow_prohibited=True),
                                 now=NOW)
    ok(len(plan_on.steps) == 1
       and plan_on.steps[0].sell_system_name == "Zeta"
       and plan_on.steps[0].contraband == "prohibited",
       "allow_prohibited=True: лега с явной меткой 'prohibited': %s"
       % (plan_on.steps[0] if plan_on.steps else None))
    # списка у станции продажи нет -> 'unknown' (база: Gamma/Beta без списка)
    plan_base = build_session_plan(base_region(), _cfg(), now=NOW)
    ok(all(s.contraband == "unknown" for s in plan_base.steps),
       "станция без списка запрещёнок -> contraband='unknown' (отсева нет)")


def test_security_risk_p2():
    """Риск P2 (app/risk.py): метка уровня закона системы ПРОДАЖИ в шагах;
    фильтр security_min исключает системы НИЖЕ порога; системы БЕЗ данных
    (н/д) фильтром НЕ исключаются (решение ГЧ 2026-12-29)."""
    smap = {"gamma": "Low", "beta": "High"}
    plan = build_session_plan(base_region(), _cfg(), now=NOW,
                              security_map=smap)
    ok([s.security_label for s in plan.steps] == ["Low", "High", "Low"],
       "метки риска систем продажи (Low/High/Low): %s"
       % [s.security_label for s in plan.steps])
    cfg_mid = _cfg(security_min="medium")
    plan_mid = build_session_plan(base_region(), cfg_mid, now=NOW,
                                  security_map=smap)
    ok(len(plan_mid.steps) == 1
       and plan_mid.steps[0].sell_system_name == "Beta"
       and plan_mid.steps[0].security_label == "High",
       "security_min='medium': Gamma (Low) исключена, остался шаг в Beta: %s"
       % [(s.symbol, s.sell_system_name, s.security_label)
          for s in plan_mid.steps])
    # системы без данных (н/д) — ВСЕГДА допустимы (решение ГЧ п.1)
    plan_none = build_session_plan(base_region(), _cfg(security_min="high"),
                                   now=NOW, security_map={})
    ok(len(plan_none.steps) == 3,
       "security_map пуст (все «н/д»): фильтр не исключает: %d шагов"
       % len(plan_none.steps))
    ok(all(s.security_label == "н/д" for s in plan_none.steps),
       "метка риска при отсутствии данных — «н/д» (не выдуманный класс)")
    # без security_map вообще — то же поведение
    plan_nomap = build_session_plan(base_region(), _cfg(security_min="high"),
                                    now=NOW)
    ok(len(plan_nomap.steps) == 3, "security_map=None: фильтр выключен")


def test_tie_break_deterministic():
    """Тай-брейк полным сортировочным ключом: два идентичных рынка в разных
    системах (одинаковые CR/час и прибыль) — побеждает станция, меньшая
    по ключу; без random, повторный прогон детерминирован."""
    region = {
        "meta": {"anchor": "Alpha", "source": "edsm"},
        "anchor": {"name": "Alpha",
                   "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                   "distance_ly": 0.0},
        "systems": [
            _sys("Alpha", 0, 0, 0,
                 [_st("Alpha Port", 1, [_com("ore", 100, 0, supply=500)])]),
            _sys("Beta", 10, 0, 0,
                 [_st("Beta One", 2, [_com("ore", 0, 150, demand=500)])]),
            _sys("Bravo", 0, 10, 0,
                 [_st("Bravo Two", 3, [_com("ore", 0, 150, demand=500)])]),
        ],
    }
    a = build_session_plan(region, _cfg(top_n_steps=1), now=NOW)
    b = build_session_plan(region, _cfg(top_n_steps=1), now=NOW)
    ok(a == b, "тай-брейк: два прогона идентичны")
    ok(a.steps[0].sell_station_name == "Beta One",
       "тай-брейк: («Beta», «Beta One») < («Bravo», «Bravo Two»): %s"
       % a.steps[0].sell_station_name)


# ------------------------------------------- 4) якорь/пустой регион/валидация


def test_anchor_resolution():
    """Старт: anchor_station_id -> станция из кэша; система-якорь — первая
    станция по имени с товаром; нет системы/станции — честный no_plan."""
    plan = build_session_plan(base_region(), _cfg(top_n_steps=2,
                                                  anchor_station_id=2),
                              now=NOW)
    ok(plan.steps and plan.steps[0].buy_station_name == "Beta Hub",
       "anchor_station_id=2: старт из Beta Hub: %s"
       % (plan.steps[0].buy_station_name if plan.steps else None))
    plan_bad = build_session_plan(base_region(), _cfg(anchor_station_id=999),
                                  now=NOW)
    ok(plan_bad.budget_status == BUDGET_NO_PLAN
       and "якорная станция" in (plan_bad.budget_note or ""),
       "якорная станция не найдена -> no_plan с объяснением: %s"
       % plan_bad.budget_note)
    plan_nosys = build_session_plan(base_region(), _cfg(anchor_system="Nowhere"),
                                    now=NOW)
    ok(plan_nosys.budget_status == BUDGET_NO_PLAN
       and "не входит" in (plan_nosys.budget_note or ""),
       "система-якорь не в кэше -> no_plan с объяснением: %s"
       % plan_nosys.budget_note)
    # станция без товара для покупки -> честный no_plan
    plan_nostock = build_session_plan(base_region(),
                                      _cfg(anchor_station_id=3), now=NOW)
    # Gamma: silver sell=280 (продажа), titanium buy=500 — станция ПОКУПАЕТ,
    # но у неё есть buy-позиция (titanium 500) -> старт разрешён
    ok(plan_nostock.steps and plan_nostock.steps[0].buy_station_name
       == "Gamma Mine",
       "станция с buy-позицией годится для старта: %s"
       % (plan_nostock.steps[0].buy_station_name if plan_nostock.steps
          else None))


def test_empty_and_broken_region():
    """Пустой/битый регион -> SessionPlan(budget_status='no_plan') БЕЗ
    исключения (образец build_chains: пустые списки, а не ValueError)."""
    cfg = _cfg()
    for bad in ({}, {"systems": []}, None, {"systems": "x"},
                {"systems": [None, 42]}, {"systems": [{"name": ""}]}):
        plan = build_session_plan(bad, cfg, now=NOW)
        ok(plan.budget_status == BUDGET_NO_PLAN and not plan.steps,
           "битый регион %r -> no_plan без исключения" % (bad,))
        ok(plan.budget_note, "битый регион: честное объяснение: %s"
           % plan.budget_note)


def test_validation():
    """Валидация конфига (образец chain_engine._validate): ValueError на
    битых параметрах."""
    bad_cfgs = [
        dict(time_budget_h=0),
        dict(time_budget_h=-1.0),
        dict(cargo_max_t=0),
        dict(jump_range_ly=-1.0),
        dict(capital_cr=-1.0),
        dict(top_n_steps=0),
        dict(anchor_system=""),
        dict(anchor_system=None),
    ]
    for kw in bad_cfgs:
        try:
            build_session_plan(base_region(), _cfg(**kw), now=NOW)
            ok(False, "битый конфиг %r должен давать ValueError" % kw)
        except ValueError:
            ok(True, "битый конфиг %r -> ValueError" % kw)


def test_cjk_and_purity():
    """CJK=0 в модуле планировщика и в этом тестовом файле; модуль — чистый
    Python (без Qt/сети/записи файлов)."""
    here = Path(__file__).resolve()
    module_src = (ROOT / "app" / "session_planner.py").read_text(encoding="utf-8")
    test_src = here.read_text(encoding="utf-8")
    cjk = re.compile(r"[\u3400-\u9fff]")
    ok(not cjk.search(module_src), "session_planner.py: CJK=0")
    ok(not cjk.search(test_src), "test_session_planner.py: CJK=0")
    for banned in ("PySide6", "import requests", "import urllib",
                   "import socket"):
        ok(banned not in module_src,
           "session_planner.py: нет «%s» (чистый слой)" % banned)# ------------------------------------------------------------- 5) UI-smoke

_ISO_FMT = "%Y-%m-%dT%H:%M:%SZ"


def _ui_synth_cache(age_h: float = 1.0) -> dict:
    """Синтетический кэш «Sol r=30» (образец test_ui_region_chains):
    Abraham Station (Sol) продаёт игроку Platinum 30000/Silver 10000/
    Gold 5000 и покупает Silver 12500; Daedalus (Alpha Centauri, 4.4 ly)
    покупает Platinum 40000 (спрос 100)/Gold 6500 (спрос 50) и продаёт
    игроку Silver 10500, покупает Silver 12000 (спрос 100)."""
    date = (datetime.now(timezone.utc)
            - timedelta(hours=age_h)).strftime(_ISO_FMT)

    def _pads():
        return {"large": True, "medium": True, "small": True}

    def _com(symbol, name, buy=0, sell=0, supply=0, demand=0):
        return {"symbol": symbol, "name": name, "category": "Metals",
                "buy_price": buy, "sell_price": sell,
                "supply": (500 if buy and buy > 0 and not supply else supply),
                "demand": demand}

    return {
        "meta": {"anchor": "Sol", "radius_ly": 30.0, "generated_at": date,
                 "source": "edsm",
                 "stats": {"systems_total": 2, "systems_ok": 2}},
        "anchor": {"name": "Sol",
                   "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                   "distance_ly": 0.0},
        "systems": [
            {"name": "Sol", "id64": None,
             "coords": {"x": 0.0, "y": 0.0, "z": 0.0}, "distance_ly": 0.0,
             "stations": [{"id": 1, "name": "Abraham Station",
                           "type": "Orbis", "landing_pads": _pads(),
                           "market_update_time": date, "data_date": date,
                           "commodities": [_com("platinum", "Platinum",
                                                buy=30000),
                                           _com("silver", "Silver",
                                                buy=10000, sell=12500),
                                           _com("gold", "Gold", buy=5000)]}]},
            {"name": "Alpha Centauri", "id64": None,
             "coords": {"x": 4.4, "y": 0.0, "z": 0.0},
             "distance_ly": 4.4,
             "stations": [{"id": 2, "name": "Daedalus",
                           "type": "Coriolis", "landing_pads": _pads(),
                           "market_update_time": date, "data_date": date,
                           "commodities": [
                               _com("platinum", "Platinum",
                                    sell=40000, demand=100),
                               _com("silver", "Silver", buy=10500,
                                    sell=12000, demand=100),
                               _com("gold", "Gold", sell=6500, demand=50)]}]},
        ],
    }


def _wait_until(cond, timeout=10.0):
    """Прокачиваем событийный цикл до cond или таймаута (воркеры в пуле)."""
    from PySide6.QtWidgets import QApplication
    t0 = time.time()
    while not cond() and time.time() - t0 < timeout:
        QApplication.processEvents()
        time.sleep(0.01)
    return cond()


def test_ui_session_plan(bridge):
    """UI-smoke (образец test_ui_region_chains.test_chains_tab): вкладка
    «Сложные маршруты» содержит кнопку «План сессии…»; воркер на
    синтетическом кэше строит план; таблица шагов непуста и стыковки видны;
    ошибка без кэша — БЕЗ модалок (error-страница + лог/баллун); окно
    закрывается без исключений."""
    import app.window as win_mod
    from PySide6.QtWidgets import QApplication, QDialog
    from app.settings import default_settings
    from app.window import MainWindow, PLAN_COLUMNS, SessionPlanDialog
    from test_ui_smoke import FakeDataLayer

    settings = default_settings()
    ok(settings.player_system == "Sol", "дефолт player_system = Sol")
    win = MainWindow(FakeDataLayer(), settings, bridge)
    try:
        check_btn = win.session_plan_btn
        ok(check_btn is not None and check_btn.text() == "План сессии…",
           "кнопка «План сессии…» на вкладке «Сложные маршруты»")
        ok(bool((check_btn.toolTip() or "").strip()),
           "тултип кнопки непустой")
        ok(win.plan_table.columnCount() == len(PLAN_COLUMNS),
           "таблица плана: %d колонок" % win.plan_table.columnCount())
        ok(len(PLAN_COLUMNS) == 12, "PLAN_COLUMNS: 12 колонок")
        ok(win.chain_states.count() == 6,
           "стек состояний: 4 страницы цепочек + 2 страницы плана")
        ok(win.chain_states.currentWidget() is win._chain_empty_page,
           "BD-3-аналог: начальное состояние вкладки — empty")

        # --- воркер на синтетическом кэше (прямой вызов внутреннего шага)
        cache = _ui_synth_cache()
        win._last_region = {"anchor": "Sol", "radius": 30.0, "cache": cache}
        params = {"budget_min": 120.0, "max_steps": 12,
                  "station_name": "Abraham Station", "station_id": 1,
                  "security_min": "", "age_h": 6.0,
                  "allow_prohibited": False, "pad_size": None,
                  "cargo_max_t": 30, "capital_cr": 1_000_000,
                  "anchor_system": "Sol"}
        win._start_session_plan(cache, params)
        ok(_wait_until(lambda: not win._plan_running),
           "воркер плана сессии завершился")
        ok(win.chain_states.currentWidget() is win._plan_results_page,
           "страница результатов плана сессии")
        table = win.plan_table
        # 12 шагов по 5 мин (бюджет 120 мин): platinum 300000 <-> silver 60000
        ok(table.rowCount() == 12, "таблица: 12 шагов: %d" % table.rowCount())
        r0 = [table.item(0, c).text() for c in range(len(PLAN_COLUMNS))]
        ok(r0[0] == "1" and r0[1] == "старт",
           "шаг 1: «старт»: %s" % (r0[:2],))
        ok("Platinum" in r0[2], "шаг 1: товар Platinum: %s" % r0[2])
        ok("Abraham Station" in r0[3] and "Sol" in r0[3],
           "шаг 1: покупка Abraham Station / Sol: %s" % r0[3])
        ok("Daedalus" in r0[4] and "Alpha Centauri" in r0[4],
           "шаг 1: продажа Daedalus / Alpha Centauri: %s" % r0[4])
        r1 = [table.item(1, c).text() for c in range(len(PLAN_COLUMNS))]
        ok(r1[1] == "стыковка", "шаг 2: переход «стыковка»: %s" % r1[1])
        ok("Silver" in r1[2], "шаг 2: товар Silver: %s" % r1[2])
        summary = win.plan_summary.text()
        ok("Суммарная прибыль" in summary and "2 160 000" in summary,
           "сводка: прибыль 2 160 000 CR: %s" % summary[:160])
        ok("[ОЦЕНКА]" in summary, "сводка содержит [ОЦЕНКА]")
        ok(not win.plan_budget_label.isVisible()
           or win.plan_budget_label.text() == "",
           "fits: янтарная строка бюджета пуста")
        ok(win.plan_disclaimer.text(), "дислеймер плана непустой")
        # Риск: продажа в Alpha Centauri — «н/д» (ed.db Fake знает только Sol)
        ok(r0[11] == "н/д", "риск шага 1 (Alpha Centauri) — «н/д»: %s"
           % r0[11])
        ok(r1[11] == "High", "риск шага 2 (Sol из ed.db) — High: %s" % r1[11])
        # Копирование плана в буфер
        win._copy_session_plan()
        from PySide6.QtWidgets import QApplication
        clip = QApplication.clipboard().text()
        ok("План сессии" in clip and "стыковка" in clip,
           "буфер обмена содержит текст плана")

        # --- ошибка БЕЗ кэша: error-страница + баллун, БЕЗ модалок
        balloons = []
        win.region_tray_message.connect(
            lambda title, text: balloons.append((title, text)))
        win._last_region = None
        win._last_region_params = None
        win._open_session_plan_dialog()
        ok(win.chain_states.currentWidget() is win._chain_error_page,
           "нет кэша -> error-страница (не модалка)")
        ok("Синхронизируйте регион" in win._chain_error_label.text(),
           "текст ошибки предлагает синк региона")
        ok(balloons and balloons[-1][0] == "План сессии",
           "ошибка продублирована баллуном трея: %s" % (balloons[-1:],))

        # --- полный обработчик кнопки с подменой диалога (FakeDlg)
        class FakeDlg:
            received = None

            def __init__(self, parent, anchor_system, stations, ship_label,
                         capital_label, default_station=None,
                         fuel_cost_enabled=False,
                         fuel_price_cr_per_t=None):
                # E3-B: диалог «План сессии» получил новые kwarg-дефолты
                # топлива из settings (персист E3-B пункт 2) — FakeDlg
                # принимает их наравне с реальным SessionPlanDialog.
                FakeDlg.received = {"anchor_system": anchor_system,
                                    "stations": stations,
                                    "default_station": default_station,
                                    "fuel_cost_enabled": fuel_cost_enabled,
                                    "fuel_price_cr_per_t":
                                        fuel_price_cr_per_t}

            def exec(self):
                return QDialog.DialogCode.Accepted

            def plan_params(self):
                return {"station_name": "Abraham Station",
                        "station_id": 1, "budget_min": 60.0,
                        "max_steps": 5, "pad_size": None, "age_h": 6.0,
                        "security_min": "", "allow_prohibited": False}

        win._last_region = {"anchor": "Sol", "radius": 30.0,
                            "cache": _ui_synth_cache()}
        orig_dlg = win_mod.SessionPlanDialog
        win_mod.SessionPlanDialog = FakeDlg
        try:
            win._open_session_plan_dialog()
        finally:
            win_mod.SessionPlanDialog = orig_dlg
        ok(_wait_until(lambda: not win._plan_running),
           "обработчик кнопки: воркер завершился")
        ok(FakeDlg.received and FakeDlg.received["anchor_system"] == "Sol",
           "диалог получил систему-якорь Sol: %s" % (FakeDlg.received,))
        ok(FakeDlg.received["default_station"] == "Abraham Station",
           "станция по умолчанию — Abraham Station (есть buy-позиции): %s"
           % (FakeDlg.received or {}).get("default_station"))
        ok(win.chain_states.currentWidget() is win._plan_results_page,
           "после обработчика — страница результатов плана")
        ok(win.plan_table.rowCount() == 5,
           "бюджет 60 мин / 5 шагов: таблица 5 шагов: %d"
           % win.plan_table.rowCount())
    finally:
        win.close()


def test_ui_dialog_defaults():
    """SessionPlanDialog standalone: дефолты контракта (бюджет 120 мин,
    12 шагов, возраст 6 ч ВКЛ, уровень закона «Не важно», чёрный рынок
    ВЫКЛ) и выбор станции по умолчанию."""
    from PySide6.QtWidgets import QApplication
    from app import risk
    from app.window import SessionPlanDialog
    _app = QApplication.instance() or QApplication([])
    stations = [("B Station", 2), ("A Station", 1)]
    dlg = SessionPlanDialog(None, "Sol", stations, "Test ship (30 т)",
                            "1 000 000 CR", "A Station")
    ok(dlg.budget_spin.value() == 120, "дефолт бюджета: 120 мин")
    ok(dlg.steps_spin.value() == 12, "дефолт шагов: 12")
    ok(dlg.age_check.isChecked() and dlg.age_spin.value() == 6,
       "фильтр возраста по умолчанию ВКЛ, 6 ч")
    ok(dlg.security_combo.count() == len(risk.SECURITY_FILTER_OPTIONS)
       and dlg.security_combo.currentData() == "",
       "комбо уровня закона = SECURITY_FILTER_OPTIONS, дефолт «Не важно»")
    ok(not dlg.prohibited_check.isChecked(),
       "чёрный рынок по умолчанию ВЫКЛ (allow_prohibited=False)")
    ok(dlg.station_combo.currentText() == "A Station",
       "станция по умолчанию выбрана по имени")
    params = dlg.plan_params()
    ok(params["station_id"] == 1 and params["budget_min"] == 120.0
       and params["max_steps"] == 12 and params["age_h"] == 6.0
       and params["security_min"] == "" and not params["allow_prohibited"],
       "plan_params: %s" % params)


def test_window_cjk():
    """CJK=0 в изменённом window.py (Железное правило 5)."""
    src = (ROOT / "app" / "window.py").read_text(encoding="utf-8")
    cjk = re.compile(r"[\u3400-\u9fff]")
    ok(not cjk.search(src), "window.py: CJK=0")


# ------------------------------------------------------------------ запуск


def main():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])

    # юнит-часть (чистый Python, без Qt)
    test_basic_plan()
    test_stykovka()
    test_determinism()
    test_range_limit()
    test_capital_limits()
    test_min_profit_filter()
    test_time_budget()
    test_top_n_steps()
    test_fuel_and_laden()
    test_laden_guard()
    test_fuel_fallback_unknown_ship()
    test_fuel_price_user_only()
    test_age_filter()
    test_contraband()
    test_security_risk_p2()
    test_tie_break_deterministic()
    test_anchor_resolution()
    test_empty_and_broken_region()
    test_validation()
    test_cjk_and_purity()

    # UI-smoke (образец test_ui_region_chains: SyncBridge + FakeDataLayer)
    from app.main import SyncBridge
    bridge = SyncBridge(app)
    test_ui_session_plan(bridge)
    test_ui_dialog_defaults()
    test_window_cjk()

    print("OK test_session_planner: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())