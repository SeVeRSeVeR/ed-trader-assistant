"""WM1-A: оценка пригодности типов заданий и калькулятор выгоды
(app/missions_helper.py). Контракт: §6 строк 217-251.

Контрольный пример контракта перепроверяется здесь же: 1 100 000 CR / 20,0 ly /
доля 100 % -> 2 прыжка, 22,0 мин, 3 000 000 CR/ч.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen PYTHONIOENCODING=utf-8 \
        python -m pytest app/tests/test_missions_assess_and_calc.py -q
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
_UD = ROOT / "_scratch" / "night30-lab" / "profiles" / "wm1a" / "calc"
_UD.mkdir(parents=True, exist_ok=True)
os.environ["ED_TRADER_USER_DATA"] = str(_UD)
os.environ["ED_JOURNAL_DIR"] = str(_UD / "journal_empty")
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def _cfg(**over):
    from app.trade_engine import TradeConfig
    base = dict(ship_name="Adder", cargo_max_t=30, pad_size="S",
                capital_cr=1_000_000)
    base.update(over)
    return TradeConfig(**base)


def _fit(modules=None, cargo_t=30.0, source="settings", ship="Adder"):
    return {"modules": modules, "cargo_t": cargo_t, "cargo_source": source,
            "ship_name": ship, "preset_title": None}


# ---------------------------------------------------------------- calculator

def test_profit_control_example_from_contract():
    """Контрольный пример контракта: 2 прыжка, 22,0 мин, 3 000 000 CR/ч."""
    from app.missions_helper import estimate_mission_profit
    p = estimate_mission_profit(1_100_000, 0, 20.0, _cfg(), backtrack_pct=100.0)
    assert p.jumps == 2, "прыжков %r" % p.jumps
    assert abs(p.t_cycle_min - 22.0) < 1e-9, "время %r" % p.t_cycle_min
    assert abs(p.cr_per_h - 3_000_000.0) < 1e-6, "CR/ч %r" % p.cr_per_h
    assert p.cr_per_t is None
    assert p.distance_known is True


def test_profit_backtrack_variants():
    from app.missions_helper import estimate_mission_profit
    p50 = estimate_mission_profit(1_100_000, 0, 20.0, _cfg(), backtrack_pct=50.0)
    assert abs(p50.t_cycle_min - 18.0) < 1e-9
    assert abs(p50.cr_per_h - 3_666_666.666666) < 0.01
    p0 = estimate_mission_profit(1_100_000, 0, 20.0, _cfg(), backtrack_pct=0.0)
    assert abs(p0.t_cycle_min - 14.0) < 1e-9


def test_profit_sco_short_leg():
    """Плечо 10 ly попадает под SCO-множитель (cfg передаётся целиком)."""
    from app.missions_helper import estimate_mission_profit
    p = estimate_mission_profit(1_100_000, 0, 10.0, _cfg(), backtrack_pct=100.0)
    assert p.jumps == 1
    assert abs(p.t_cycle_min - 10.0) < 1e-9, "SCO должен сжимать плечо"
    assert abs(p.cr_per_h - 6_600_000.0) < 1e-6


def test_profit_no_sco_constants_lost():
    """Без SCO-параметров время короткого плеча завышается в 1,4x."""
    from app.missions_helper import estimate_mission_profit
    sco = estimate_mission_profit(1_100_000, 0, 10.0, _cfg(), backtrack_pct=100.0)
    plain = estimate_mission_profit(
        1_100_000, 0, 10.0,
        _cfg(sco_multiplier=1.0, sco_threshold_ly=0.0), backtrack_pct=100.0)
    assert abs(plain.t_cycle_min - 14.0) < 1e-9
    assert abs(plain.t_cycle_min / sco.t_cycle_min - 1.4) < 1e-6


def test_profit_cargo_per_tonne():
    from app.missions_helper import estimate_mission_profit
    p = estimate_mission_profit(1_100_000, 4, 20.0, _cfg())
    assert abs(p.cr_per_t - 275_000.0) < 1e-9
    assert p.cr_per_h is not None


def test_profit_zero_and_unknown_distance():
    from app.missions_helper import estimate_mission_profit
    for dist in (0, 0.0, None, -5):
        p = estimate_mission_profit(1_100_000, 0, dist, _cfg())
        assert p.jumps is None, "dist=%r -> jumps=%r" % (dist, p.jumps)
        assert p.distance_known is False
        assert "no_distance" in p.flags
        assert abs(p.t_cycle_min - 9.0) < 1e-9, "dist=%r" % dist


def test_profit_zero_jump_range_no_crash():
    from app.missions_helper import estimate_mission_profit
    p = estimate_mission_profit(1_100_000, 0, 20.0,
                                _cfg(jump_range_ly=0.0), backtrack_pct=100.0)
    assert p.jumps is None
    assert "no_jump_range" in p.flags


def test_profit_zero_time_no_division():
    from app.missions_helper import estimate_mission_profit
    cfg = _cfg(t_dock_min=0.0, t_intra_min=0.0, t_jump_min=0.0)
    p = estimate_mission_profit(1_100_000, 0, 0, cfg)
    assert p.t_cycle_min == 0.0
    assert p.cr_per_h is None, "деление на ноль должно давать None, а не 0.0"
    assert "zero_time" in p.flags


def test_profit_negative_reward_clamped():
    from app.missions_helper import estimate_mission_profit
    p = estimate_mission_profit(-500, 0, 20.0, _cfg())
    assert p.reward_cr == 0.0


def test_format_profit_lines_and_dash():
    from app.missions_helper import estimate_mission_profit, format_mission_profit
    p = estimate_mission_profit(1_100_000, 0, 20.0, _cfg())
    lines = format_mission_profit(p, best_trade_cr_per_h=None)
    text = "\n".join(lines)
    assert "1 100 000" in text, "награда должна идти через fmt_cr"
    assert "—" in text, "CR/т при нулевом объёме — прочерк"
    assert "[ОЦЕНКА]" in text
    assert "сравнить не с чем" in text.lower()


def test_format_profit_comparison_caveat_is_permanent():
    """Оговорка о разных конвенциях времени печатается ВСЕГДА при непустой выдаче."""
    from app.missions_helper import estimate_mission_profit, format_mission_profit
    p = estimate_mission_profit(1_100_000, 0, 20.0, _cfg())
    lines = format_mission_profit(p, best_trade_cr_per_h=2_160_000.0)
    text = "\n".join(lines)
    assert "2 160 000" in text
    assert "справочное" in text, "постоянная оговорка отсутствует"
    assert "петля" in text and "одиночный контракт" in text


def test_format_profit_backtrack_below_100_adds_note():
    from app.missions_helper import estimate_mission_profit, format_mission_profit
    p = estimate_mission_profit(1_100_000, 0, 20.0, _cfg(), backtrack_pct=50.0)
    text = "\n".join(format_mission_profit(p, best_trade_cr_per_h=2_160_000.0))
    assert "меньше 100 %" in text


def test_best_cr_per_h_filters_empty_and_non_positive():
    from app.missions_helper import best_cr_per_h
    assert best_cr_per_h() is None
    assert best_cr_per_h([]) is None
    assert best_cr_per_h([None, 0, -5]) is None
    assert best_cr_per_h([None, 100.0, 250.0]) == 250.0
    assert best_cr_per_h([10.0], [200.0, 30.0]) == 200.0


# ---------------------------------------------------------------- assessment

def test_assess_returns_seven_types():
    from app.missions_helper import assess_mission_types, MISSION_TYPE_COUNT
    rows = assess_mission_types(_fit(modules=[]), cargo_required_t=10)
    assert len(rows) == MISSION_TYPE_COUNT == 7
    keys = [r["key"] for r in rows]
    assert len(set(keys)) == 7


def test_assess_columns_present():
    from app.missions_helper import assess_mission_types
    rows = assess_mission_types(_fit(modules=[]), cargo_required_t=10)
    for r in rows:
        assert set(r) >= {"key", "type", "verdict", "reason", "buy"}
        assert r["reason"].strip()


def test_assess_modules_unknown_is_not_unfit():
    """Без списка модулей — «не проверено», НИКОГДА «не подходит»."""
    from app.missions_helper import assess_mission_types, VERDICT_UNKNOWN
    rows = {r["key"]: r for r in assess_mission_types(_fit(modules=None),
                                                      cargo_required_t=10)}
    for key in ("passenger_economy", "passenger_business",
                "passenger_first_luxury", "mining", "combat"):
        assert rows[key]["verdict"] == VERDICT_UNKNOWN, \
            "%s: %r" % (key, rows[key]["verdict"])
        assert "не задан" in rows[key]["reason"].lower()


def test_assess_courier_has_no_fit_requirement():
    from app.missions_helper import assess_mission_types, VERDICT_OK
    rows = {r["key"]: r for r in assess_mission_types(_fit(modules=[]))}
    assert rows["courier"]["verdict"] == VERDICT_OK


def test_assess_delivery_by_hold():
    from app.missions_helper import assess_mission_types, VERDICT_OK, VERDICT_NO
    small = {r["key"]: r for r in assess_mission_types(
        _fit(modules=[], cargo_t=2.0), cargo_required_t=20)}
    big = {r["key"]: r for r in assess_mission_types(
        _fit(modules=[], cargo_t=30.0), cargo_required_t=20)}
    assert small["delivery"]["verdict"] == VERDICT_NO
    assert "20" in small["delivery"]["reason"] and "2" in small["delivery"]["reason"]
    assert big["delivery"]["verdict"] == VERDICT_OK


def test_assess_delivery_without_volume_is_unknown():
    from app.missions_helper import assess_mission_types, VERDICT_UNKNOWN
    rows = {r["key"]: r for r in assess_mission_types(_fit(modules=[]))}
    assert rows["delivery"]["verdict"] == VERDICT_UNKNOWN


def test_assess_passenger_seats():
    from app.missions_helper import assess_mission_types, VERDICT_OK, VERDICT_NO
    cabins = ["Int_PassengerCabin_Size2_Class1", "Int_PassengerCabin_Size3_Class2"]
    rows = {r["key"]: r for r in assess_mission_types(_fit(modules=cabins))}
    assert rows["passenger_economy"]["verdict"] == VERDICT_OK
    assert rows["passenger_business"]["verdict"] == VERDICT_OK
    assert rows["passenger_first_luxury"]["verdict"] == VERDICT_NO
    none_rows = {r["key"]: r for r in assess_mission_types(_fit(modules=[]))}
    assert none_rows["passenger_economy"]["verdict"] == VERDICT_NO


def test_assess_mining_criteria_and_estimate_label():
    from app.missions_helper import assess_mission_types
    full = {r["key"]: r for r in assess_mission_types(
        _fit(modules=["Int_Refinery_Size1_Class1",
                      "Int_DroneControl_Prospector_Size1_Class1",
                      "Int_CargoRack_Size1_Class1"], cargo_t=10.0),
        cargo_required_t=5)}
    assert "[ОЦЕНКА]" in full["mining"]["verdict"] + full["mining"]["reason"]
    assert full["mining"]["verdict"].startswith("подходит")

    partial = {r["key"]: r for r in assess_mission_types(
        _fit(modules=["Int_Refinery_Size1_Class1"], cargo_t=10.0),
        cargo_required_t=5)}
    assert partial["mining"]["verdict"].startswith("частично")
    assert "лимпет" in partial["mining"]["reason"].lower()


def test_assess_combat_never_voiceless_fit():
    from app.missions_helper import assess_mission_types
    armed = {r["key"]: r for r in assess_mission_types(
        _fit(modules=["mc", "sg"]))}
    assert armed["combat"]["verdict"].startswith("частично")
    assert "[ОЦЕНКА]" in armed["combat"]["reason"]
    unarmed = {r["key"]: r for r in assess_mission_types(_fit(modules=[]))}
    assert unarmed["combat"]["verdict"] != "подходит"


def test_assess_resolves_module_symbols_via_db():
    """Список модулей может приходить символами каталога, а не кодами групп."""
    from app.missions_helper import assess_mission_types, ED_DB_PATH
    if not ED_DB_PATH.is_file():
        return
    rows = {r["key"]: r for r in assess_mission_types(_fit(modules=[
        "Hpt_MultiCannon_Fixed_Medium", "Int_ShieldGenerator_Size1_Class1"]))}
    assert rows["combat"]["verdict"].startswith("частично")


def test_assess_buy_lists_real_module_names():
    from app.missions_helper import assess_mission_types
    rows = {r["key"]: r for r in assess_mission_types(
        _fit(modules=["Int_CargoRack_Size1_Class1"], cargo_t=2.0),
        cargo_required_t=20)}
    buy = rows["delivery"]["buy"]
    for name in ("Cargo Rack",):
        assert name in buy, "«что докупить» должно содержать реальные имена"


def test_filter_only_fitting():
    from app.missions_helper import (assess_mission_types, filter_only_fitting,
                                     VERDICT_NO)
    rows = assess_mission_types(_fit(modules=[], cargo_t=2.0),
                                cargo_required_t=20)
    kept = filter_only_fitting(rows)
    assert len(kept) < len(rows)
    assert all(r["verdict"] != VERDICT_NO for r in kept)


def test_assess_shows_cargo_source():
    from app.missions_helper import assess_mission_types
    rows = {r["key"]: r for r in assess_mission_types(
        _fit(modules=[], cargo_t=2.0, source="settings"), cargo_required_t=20)}
    assert "настро" in rows["delivery"]["reason"].lower()


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for fn in tests:
        fn()
    print("OK test_missions_assess_and_calc: %d tests" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())