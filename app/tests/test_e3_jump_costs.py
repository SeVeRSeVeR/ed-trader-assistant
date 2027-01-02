"""Тесты заказа E3-A — опционный учёт CR-издержек топлива по пунктам
контракта a–d (2027-01-02).

Покрытие:
  1) resolve_fuel_cost_cr / константы (приоритет user > estimate > ничего,
     ноль по умолчанию НЕ выдаётся, provenance источника);
  2) session_planner: fuel_cost_cr/fuel_cost_source в плане, дислеймеры
     ([ОЦЕНКА] + provenance только под флагом; пользовательская цена —
     приоритет), ship=None честно даёт None, дефолты обратной совместимости;
  3) валидация конфига (session_planner + chain_engine): отрицательная
     цена и не-bool флаг -> ValueError (fail-fast);
  4) chain_engine: новые поля ChainConfig/ChainOffer с прежними дефолтами,
     интеграция build_chains (дефолт -> None; флаг -> ~50 CR/т estimate;
     цена -> user), ранжирование цепочек fuel-опциями НЕ искажается;
  5) fit_shopping_planner/fit_tier_steps НЕ затронуты: сигнатура
     best_tier_index прежняя, доп. ключ fuel_cost_cr вердикт не меняет;
  6) UI (offscreen): SessionPlanDialog — research-пометка fuel_note;
     хелперы _plan_fuel_cost_line/_chain_fuel_cost_line и буфер обмена;
  7) CJK=0 в session_planner.py, chain_engine.py, window.py.

Синтетический регион Alpha/Beta/Gamma (БЕЗ сети; реальные data/coriolis —
только интеграционные проверки топлива, как test_session_planner.py N5).

Запуск: из корня `python app/tests/test_e3_jump_costs.py` или run_all.py.
"""
from __future__ import annotations

import math
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_e3a_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.chain_engine import (ChainConfig, ChainOffer,  # noqa: E402
                              FUEL_PRICE_ESTIMATE_CR_PER_T, FUEL_PRICE_SOURCE,
                              build_chains, resolve_fuel_cost_cr)
from app.session_planner import SessionPlanConfig, build_session_plan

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


def _st(name, sid, coms, pads=None, data_date=FRESH):
    return {"id": sid, "name": name, "type": "Orbis Starport",
            "landing_pads": pads, "market_update_time": data_date,
            "data_date": data_date, "commodities": coms}


def _sys(name, x, y, z, stations):
    return {"name": name, "id64": None,
            "coords": {"x": float(x), "y": float(y), "z": float(z)},
            "distance_ly": 0.0, "stations": stations}


def base_region():
    """Alpha(0,0,0)/Beta(10,0,0)/Gamma(0,10,0): silver Alpha@200 ->
    Gamma@280 (маржа 80). Компактный клон base_region из
    test_session_planner.py."""
    return {
        "meta": {"anchor": "Alpha", "radius_ly": 15.0, "source": "edsm",
                 "generated_at": FRESH},
        "anchor": {"name": "Alpha",
                   "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                   "distance_ly": 0.0},
        "systems": [
            _sys("Alpha", 0, 0, 0,
                 [_st("Alpha Port", 1,
                      [_com("silver", 200, 0, supply=500)])]),
            _sys("Beta", 10, 0, 0,
                 [_st("Beta Hub", 2,
                      [_com("silver", 250, 0, supply=500)])]),
            _sys("Gamma", 0, 10, 0,
                 [_st("Gamma Mine", 3,
                      [_com("silver", 0, 280, demand=500)])]),
        ],
    }


def _pcfg(**kw):
    base = dict(time_budget_h=2.0, top_n_steps=3, cargo_max_t=30.0,
                capital_cr=100_000.0, anchor_system="Alpha")
    base.update(kw)
    return SessionPlanConfig(**base)


def _ccfg(**kw):
    base = dict(anchor_station_id=1, n_legs=2, closed=True,
                cargo_max_t=30.0, capital_cr=100_000.0,
                ship="Adder", mass_empty_t=10.0)
    base.update(kw)
    return ChainConfig(**base)


# --------------------------------------- 1) resolve_fuel_cost_cr + константы


def test_resolve_fuel_cost_cr():
    ok(resolve_fuel_cost_cr(None) == (None, None),
       "total_fuel_t=None -> (None, None)")
    ok(resolve_fuel_cost_cr(2.5) == (None, None),
       "без цены и флага -> (None, None): ноль по умолчанию НЕ выдаётся")
    cost, src = resolve_fuel_cost_cr(2.5, 100.0)
    ok(cost == 250.0 and src == "user", "явная цена -> (250.0, 'user')")
    cost, src = resolve_fuel_cost_cr(2.5, None, True)
    ok(math.isclose(cost, 125.0) and src == "estimate",
       "флаг -> (total*50, 'estimate')")
    cost, src = resolve_fuel_cost_cr(2.5, 100.0, True)
    ok(cost == 250.0 and src == "user", "оба заданы -> ПРИОРИТЕТ цены "
                                        "пользователя ('user')")
    ok(FUEL_PRICE_ESTIMATE_CR_PER_T == 50.0, "константа оценки == 50.0 CR/т")
    ok("fandom" in FUEL_PRICE_SOURCE and "2027-01-02" in FUEL_PRICE_SOURCE,
       "FUEL_PRICE_SOURCE содержит источник и дату доступа: %s"
       % FUEL_PRICE_SOURCE)


# ------------------------------------------- 2) session_planner: план и
# -------------------------------------------------- дислеймеры


def test_session_plan_fuel_cost():
    # явная цена пользователя — приоритет
    plan = build_session_plan(
        base_region(), _pcfg(ship="Adder", mass_empty_t=10.0,
                             fuel_price_cr_per_t=1000.0), now=NOW)
    ok(plan.total_fuel_t is not None and plan.total_fuel_t > 0,
       "план: total_fuel_t > 0 (данные корабля Adder)")
    ok(math.isclose(plan.fuel_cost_cr, plan.total_fuel_t * 1000.0),
       "цена пользователя: fuel_cost_cr == total_fuel_t * 1000")
    ok(plan.fuel_cost_source == "user", "цена пользователя: source='user'")
    ok(any("пользовательская" in d for d in plan.disclaimers),
       "цена пользователя: дислеймер «пользовательская оценка»")
    ok(not any("Refuel" in d for d in plan.disclaimers),
       "цена пользователя: оценочный дислеймер НЕ добавляется")
    # без цены и флага — честно None (не ноль)
    plan = build_session_plan(
        base_region(), _pcfg(ship="Adder", mass_empty_t=10.0), now=NOW)
    ok(plan.fuel_cost_cr is None and plan.fuel_cost_source is None,
       "без цены/флага: fuel_cost_cr=None, source=None (НЕ ноль)")
    ok(not any("Refuel" in d for d in plan.disclaimers),
       "без цены/флага: оценочный дислеймер отсутствует")
    # флаг оценки — [ОЦЕНКА] + provenance
    plan = build_session_plan(
        base_region(), _pcfg(ship="Adder", mass_empty_t=10.0,
                             use_fuel_price_estimate=True), now=NOW)
    ok(plan.fuel_cost_cr is not None
       and math.isclose(plan.fuel_cost_cr, plan.total_fuel_t * 50.0),
       "флаг: fuel_cost_cr == total_fuel_t * %g" % FUEL_PRICE_ESTIMATE_CR_PER_T)
    ok(plan.fuel_cost_source == "estimate", "флаг: source='estimate'")
    joined = " | ".join(plan.disclaimers)
    ok("[ОЦЕНКА]" in joined and "fandom" in joined
       and "бесплатна" in joined and "Refuel" in joined,
       "флаг: дислеймеры содержат [ОЦЕНКА]/fandom/бесплатна/Refuel")
    # оба заданы — приоритет цены пользователя
    plan = build_session_plan(
        base_region(), _pcfg(ship="Adder", mass_empty_t=10.0,
                             fuel_price_cr_per_t=1000.0,
                             use_fuel_price_estimate=True), now=NOW)
    ok(plan.fuel_cost_source == "user"
       and math.isclose(plan.fuel_cost_cr, plan.total_fuel_t * 1000.0),
       "оба заданы: приоритет 'user'")
    # ship=None + флаг — честно None (данных корабля нет)
    plan = build_session_plan(
        base_region(), _pcfg(use_fuel_price_estimate=True), now=NOW)
    ok(plan.fuel_cost_cr is None and plan.fuel_cost_source is None,
       "ship=None + флаг: fuel_cost_cr=None (честно, не ноль)")
    # обратная совместимость: дефолты и старый вызов без новых kwargs
    d = SessionPlanConfig()
    ok(d.fuel_price_cr_per_t is None and d.use_fuel_price_estimate is False,
       "дефолты SessionPlanConfig: None/False")
    plan = build_session_plan(base_region(), d, now=NOW)
    ok(plan.fuel_cost_cr is None and plan.fuel_cost_source is None,
       "старый вызов с дефолтным конфигом работает, fuel_cost_cr=None")


# --------------------------------------------------------- 3) валидация


def test_validation():
    for kw in (dict(fuel_price_cr_per_t=-1.0),
               dict(use_fuel_price_estimate="yes")):
        try:
            build_session_plan(base_region(), _pcfg(**kw), now=NOW)
            ok(False, "session_planner: %s должен давать ValueError" % kw)
        except ValueError:
            ok(True, "session_planner: ValueError при %s" % kw)
        try:
            build_chains(base_region(), _ccfg(**kw), NOW)
            ok(False, "chain_engine: %s должен давать ValueError" % kw)
        except ValueError:
            ok(True, "chain_engine: ValueError при %s" % kw)


# --------------------------------------------------- 4) chain_engine


def test_chain_engine_fuel_cost():
    import dataclasses
    fc = {f.name: f for f in dataclasses.fields(ChainConfig)}
    ok(fc["fuel_price_cr_per_t"].default is None,
       "ChainConfig.fuel_price_cr_per_t дефолт None")
    ok(fc["use_fuel_price_estimate"].default is False,
       "ChainConfig.use_fuel_price_estimate дефолт False")
    fo = {f.name: f for f in dataclasses.fields(ChainOffer)}
    ok(fo["fuel_cost_cr"].default is None
       and fo["fuel_cost_source"].default is None,
       "ChainOffer.fuel_cost_cr/fuel_cost_source дефолты None")
    region = base_region()
    # дефолт: топливо в тоннах есть, CR-стоимость НЕ считается
    offers = build_chains(region, _ccfg(), NOW)
    ok(offers, "build_chains: цепочки построены")
    best = offers[0]
    ok(best.total_fuel_t is not None and best.total_fuel_t > 0,
       "цепочка: total_fuel_t > 0")
    ok(best.fuel_cost_cr is None and best.fuel_cost_source is None,
       "дефолт: fuel_cost_cr=None (НЕ ноль), source=None")
    # флаг оценки
    offers = build_chains(region, _ccfg(use_fuel_price_estimate=True), NOW)
    best = offers[0]
    ok(best.fuel_cost_cr is not None
       and math.isclose(best.fuel_cost_cr, best.total_fuel_t * 50.0),
       "флаг: fuel_cost_cr == total_fuel_t * 50")
    ok(best.fuel_cost_source == "estimate", "флаг: source='estimate'")
    # явная цена — приоритет
    offers = build_chains(region, _ccfg(fuel_price_cr_per_t=1000.0), NOW)
    best = offers[0]
    ok(math.isclose(best.fuel_cost_cr, best.total_fuel_t * 1000.0)
       and best.fuel_cost_source == "user",
       "цена: fuel_cost_cr == total_fuel_t * 1000, source='user'")
    # ранжирование НЕ искажается: та же лучшая цепочка и та же прибыль
    base_offers = build_chains(base_region(), _ccfg(), NOW)
    est_offers = build_chains(base_region(),
                              _ccfg(use_fuel_price_estimate=True), NOW)
    ok(math.isclose(base_offers[0].total_profit_cr,
                    est_offers[0].total_profit_cr)
       and base_offers[0].finished_at_anchor == est_offers[0].finished_at_anchor,
       "fuel-опции НЕ влияют на ранжирование/прибыль цепочек")


# ------------------------------- 5) fit-модули не затронуты (пункты b, d)


def test_fit_modules_untouched():
    import inspect
    from app.fit_shopping_planner import best_tier_index
    ok(list(inspect.signature(best_tier_index).parameters)
       == ["rows", "higher_is_better"],
       "best_tier_index: сигнатура прежняя (rows, higher_is_better)")
    rows = [{"tier": "T0", "delta_metric": 10.0, "delta_step_cost_cr": 100.0},
            {"tier": "T1", "delta_metric": 5.0, "delta_step_cost_cr": 90.0}]
    ok(best_tier_index(rows) == 0, "best_tier_index: базовый вердикт 0")
    rows2 = [dict(r, fuel_cost_cr=999999) for r in rows]
    ok(best_tier_index(rows2) == 0,
       "доп. ключ fuel_cost_cr вердикт НЕ меняет (издержки перелёта не "
       "входят в сравнение каталожных цен)")


# ------------------------------------------------------------- 6) UI


def test_window_ui():
    from PySide6.QtWidgets import QApplication, QLabel
    import app.window as win_mod
    from app.window import SessionPlanDialog
    _app = QApplication.instance() or QApplication([])
    dlg = SessionPlanDialog(None, "Sol", [("A Station", 1)],
                            "Test ship (30 т)", "1 000 000 CR", "A Station")
    joined = " | ".join(lbl.text() for lbl in dlg.findChildren(QLabel))
    ok("fandom" in joined and "бесплатна" in joined,
       "SessionPlanDialog: research-пометка fuel_note (fandom/бесплатна)")
    # хелперы строк стоимости
    est = SimpleNamespace(fuel_cost_cr=1234.0, fuel_cost_source="estimate")
    usr = SimpleNamespace(fuel_cost_cr=1234.0, fuel_cost_source="user")
    none = SimpleNamespace(fuel_cost_cr=None, fuel_cost_source=None)
    line = win_mod._plan_fuel_cost_line(est)
    ok(line and "[ОЦЕНКА]" in line and "50" in line and "Refuel" in line
       and win_mod._fmt_cr(1234.0) in line,
       "_plan_fuel_cost_line(estimate): [ОЦЕНКА]/50/Refuel/число: %s" % line)
    line = win_mod._plan_fuel_cost_line(usr)
    ok(line and "цена пользователя" in line
       and win_mod._fmt_cr(1234.0) in line,
       "_plan_fuel_cost_line(user): «цена пользователя»: %s" % line)
    ok(win_mod._plan_fuel_cost_line(none) is None,
       "_plan_fuel_cost_line(None): строка отсутствует")
    line = win_mod._chain_fuel_cost_line(est)
    ok(line and "Стоимость топлива всего" in line and "[ОЦЕНКА]" in line,
       "_chain_fuel_cost_line(estimate): %s" % line)
    ok(win_mod._chain_fuel_cost_line(none) is None,
       "_chain_fuel_cost_line(None): строка отсутствует")
    # буфер обмена: строка появляется только при рассчитанной стоимости
    plan_full = SimpleNamespace(
        steps=[], total_profit_cr=0.0, total_time_min=0.0, total_jumps=0,
        total_fuel_t=None, fuel_cost_cr=1234.0, fuel_cost_source="estimate")
    text = win_mod._plan_clipboard_text(plan_full)
    ok("Стоимость топлива" in text and "[ОЦЕНКА]" in text,
       "_plan_clipboard_text: строка стоимости добавляется")
    plan_none = SimpleNamespace(
        steps=[], total_profit_cr=0.0, total_time_min=0.0, total_jumps=0,
        total_fuel_t=None, fuel_cost_cr=None, fuel_cost_source=None)
    ok("Стоимость топлива" not in win_mod._plan_clipboard_text(plan_none),
       "_plan_clipboard_text: без стоимости строка НЕ добавляется")
    chain_full = SimpleNamespace(
        legs=[], total_fuel_t=1.0, fuel_cost_cr=1234.0,
        fuel_cost_source="estimate")
    ok("Стоимость топлива всего" in win_mod._chain_clipboard_text(chain_full),
       "_chain_clipboard_text: строка стоимости добавляется")
    chain_none = SimpleNamespace(
        legs=[], total_fuel_t=1.0, fuel_cost_cr=None, fuel_cost_source=None)
    ok("Стоимость топлива" not in win_mod._chain_clipboard_text(chain_none),
       "_chain_clipboard_text: без стоимости строка НЕ добавляется")


# --------------------------------------------------------------- 7) CJK


def test_cjk():
    cjk = re.compile(r"[\u3400-\u9fff]")
    for name in ("session_planner.py", "chain_engine.py", "window.py"):
        src = (ROOT / "app" / name).read_text(encoding="utf-8")
        ok(not cjk.search(src), "%s: CJK=0" % name)


# ---------------------------------------------------------------- запуск


def main():
    test_resolve_fuel_cost_cr()
    test_session_plan_fuel_cost()
    test_validation()
    test_chain_engine_fuel_cost()
    test_fit_modules_untouched()
    test_window_ui()
    test_cjk()
    print("OK test_e3_jump_costs: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())