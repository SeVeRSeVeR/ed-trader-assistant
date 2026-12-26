"""Self-check тесты app/settings.py (без pytest; запуск из корня: python app/tests/test_settings.py).

Offline-only: сеть и подпроцессы не используются; реальный app/settings.json НЕ
трогается (все round-trip'ы — во временном каталоге).
to_trade_config проверяется, только если пакет A (app/trade_engine.py) уже готов —
иначе печатается SKIP (пакеты A и B выполняются параллельно, волна 1).
"""
import json
import sys
import tempfile
from dataclasses import fields
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.settings import (AppSettings, default_settings, load_settings,
                          save_settings, to_trade_config)

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def test_roundtrip():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        s = default_settings()
        s.player_system = "Alpha Centauri"
        s.player_station_id = 128016640
        s.capital_cr = 500_000
        s.forbidden_commodities = ["Silver", "Gold"]
        s.notify_threshold_cr_per_h = 1_000_000
        s.saved_searches = {"loop1": {"mode": "loops"}}
        save_settings(s, p)
        check(p.exists(), "save_settings создал файл")
        loaded, warnings = load_settings(p)
        check(warnings == [], "roundtrip без warnings, получено: %s" % warnings)
        check(loaded == s, "roundtrip: load(save(s)) == s")


def test_defaults_and_missing():
    s = default_settings()
    check(s.player_system == "Sol", "дефолт player_system == 'Sol'")
    check(s.language == "ru", "дефолт language == 'ru'")
    with tempfile.TemporaryDirectory() as td:
        s2, warnings = load_settings(Path(td) / "no_such.json")
        check(s2 == s, "отсутствующий файл -> defaults")
        check(len(warnings) >= 1, "отсутствующий файл -> warning (>=1)")


def test_broken_json():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        p.write_text("{ не json !!!", encoding="utf-8")
        s, warnings = load_settings(p)
        check(s == default_settings(), "битый JSON -> defaults (без raise)")
        check(any("повреждён" in w for w in warnings), "битый JSON -> warning")
        p.write_text("[1,2,3]", encoding="utf-8")
        s, warnings = load_settings(p)
        check(s == default_settings(), "JSON-массив вместо объекта -> defaults")
        check(len(warnings) >= 1, "JSON-массив -> warning")


def test_unknown_and_empty_fields():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        p.write_text(json.dumps({"player_system": "", "bogus_field": 42,
                                 "capital_cr": 250_000}), encoding="utf-8")
        s, warnings = load_settings(p)
        check(s.capital_cr == 250_000, "известное поле прочитано")
        check(any("bogus_field" in w for w in warnings), "неизвестное поле -> warning")
        check(s.player_system == "", "пустой player_system сохранён как есть")
        check(any("система игрока не задана" in w for w in warnings),
              "пустой player_system -> warning")


def test_wrong_types():
    """CR-3: некорректный тип поля -> warning + default (без TypeError дальше)."""
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        p.write_text(json.dumps({
            "capital_cr": "миллион", "t_intra_min": "быстро", "mode": 123,
            "scouting": "yes", "forbidden_commodities": "Silver",
            "player_station_id": "abc", "saved_searches": "петля",
        }), encoding="utf-8")
        s, warnings = load_settings(p)
        d = default_settings()
        check(s.capital_cr == d.capital_cr, "CR-3: capital_cr 'миллион' -> default")
        check(s.t_intra_min == d.t_intra_min, "CR-3: t_intra_min 'быстро' -> default")
        check(s.mode == d.mode, "CR-3: mode 123 -> default")
        check(s.scouting is d.scouting, "CR-3: scouting 'yes' -> default")
        check(s.forbidden_commodities == [], "CR-3: строка вместо списка -> default")
        check(s.player_station_id is None, "CR-3: 'abc' вместо int -> default None")
        check(s.saved_searches == {}, "CR-3: строка вместо dict -> default")
        check(sum(1 for w in warnings if "некорректный тип" in w) == 7,
              "CR-3: по warning на каждое поле, получено: %s" % warnings)
        # корректные значения проходят; float для int-поля — только целочисленный
        p.write_text(json.dumps({"capital_cr": 500_000, "t_intra_min": 5,
                                 "min_margin_pct": 1.5, "max_hops": 3}),
                     encoding="utf-8")
        s, warnings = load_settings(p)
        check(s.capital_cr == 500_000 and s.t_intra_min == 5.0
              and s.min_margin_pct == 1.5 and s.max_hops == 3,
              "CR-3: корректные типы проходят (int->float нормализация)")
        check(warnings == [], "CR-3: корректные значения без warnings")
        p.write_text(json.dumps({"capital_cr": 1.5}), encoding="utf-8")
        s, warnings = load_settings(p)
        check(s.capital_cr == d.capital_cr and any("capital_cr" in w
              for w in warnings),
              "CR-3: нецелочисленный float в int-поле -> default + warning")


def test_null_normalization():
    """CR-4: null — легален только для nullable-полей; остальные -> default."""
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        # None — осмысленное значение (max_price_age_h=None = «не фильтровать»)
        p.write_text(json.dumps({"max_price_age_h": None,
                                 "player_station_id": None,
                                 "horizon_radius_ly": None}), encoding="utf-8")
        s, warnings = load_settings(p)
        check(s.max_price_age_h is None, "CR-4: max_price_age_h=null разрешён")
        check(s.player_station_id is None and s.horizon_radius_ly is None,
              "CR-4: nullable-поля c null -> None")
        check(not any("null" in w for w in warnings),
              "CR-4: легальный null без warnings: %s" % warnings)
        # null там, где он не допустим -> default (иначе UI/CLI упали бы)
        p.write_text(json.dumps({"capital_cr": None, "ship_name": None,
                                 "t_dock_min": None}), encoding="utf-8")
        s, warnings = load_settings(p)
        d = default_settings()
        check(s.capital_cr == d.capital_cr and s.ship_name == d.ship_name
              and s.t_dock_min == d.t_dock_min,
              "CR-4: null в int/str/float-поле -> default")
        check(sum(1 for w in warnings if "некорректный тип" in w) == 3,
              "CR-4: по warning на каждое null-поле")


def test_to_trade_config():
    try:
        from app.trade_engine import TradeConfig  # noqa: F401
    except ImportError:
        print("SKIP to_trade_config: app/trade_engine.py ещё не готов (пакет A)")
        return
    from types import SimpleNamespace
    ship = SimpleNamespace(name="Adder", pad_size="S", cargo_max_t=30)
    s = default_settings()
    s.forbidden_commodities = ["Silver"]
    s.categories = ["Metals"]
    s.max_hops = 3
    s.player_station_id = 128016640
    cfg = to_trade_config(s, ship)
    check(cfg.ship_name == "Adder", "cfg.ship_name из settings")
    check(cfg.cargo_max_t == 30 and cfg.pad_size == "S", "cargo/pad из ShipInfo")
    check(cfg.capital_cr == s.capital_cr, "capital_cr проброшен")
    check(cfg.forbidden_symbols == frozenset({"Silver"}), "forbidden -> frozenset")
    check(cfg.categories == frozenset({"Metals"}), "categories -> frozenset")
    check(cfg.max_hops == 3, "max_hops проброшен")
    check(cfg.home_station_id == 128016640, "player_station_id -> home_station_id")
    check(cfg.t_intra_min == s.t_intra_min and cfg.t_dock_min == s.t_dock_min,
          "временные параметры проброшены")
    s2 = default_settings()
    cfg2 = to_trade_config(s2, ship)
    check(cfg2.categories is None, "пустые categories -> None (все категории)")


def main():
    # модуль импортируется БЕЗ trade_engine — это отдельная гарантия контракта B
    test_roundtrip()
    test_defaults_and_missing()
    test_broken_json()
    test_unknown_and_empty_fields()
    test_wrong_types()
    test_null_normalization()
    test_to_trade_config()
    n_fields = len(fields(AppSettings))
    print("OK test_settings: %d checks (%d полей AppSettings)" % (CHECKS, n_fields))
    return 0


if __name__ == "__main__":
    sys.exit(main())