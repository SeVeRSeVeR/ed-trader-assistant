"""Тесты трёх полей настроек этапа 04 (волна д1; вердикт 03 §3.2, §8.2 А, §4.8).

Покрывает:
  1. region_auto_sync_interval_h: дефолт 0 (выкл), валидность 0 или 1–72,
     _type_ok только int (bool отвергается, float — только целочисленный),
     None не допускается; обратная совместимость — старый settings.json без
     поля получает дефолт 0 (планировщик ВЫКЛ);
  2. buy_point_mode: дефолт "any", кортеж _BUY_POINT_MODES, ветка
     _validate_values по образцу economy_mode, дословный warning;
  3. active_route: регистрация в _NULLABLE_FIELDS, валидация структуры
     (обязательные ключи, прогресс-defaults 0), битый dict -> None + warning
     «settings.json: active_route — битая структура — сброшен в None».

Запуск из корня проекта:
    python -m pytest app/tests/test_settings_stage04.py
или прямой запуск:
    python app/tests/test_settings_stage04.py
Сеть и Qt не используются; реальный settings.json не трогается.
"""
import os
import sys
import tempfile
from pathlib import Path

_BASE = Path(__file__).resolve().parents[2] / "_scratch" / "night29-04-A"
_BASE.mkdir(parents=True, exist_ok=True)
_TMP = tempfile.mkdtemp(prefix="settings_stage04_", dir=str(_BASE))
os.environ["ED_TRADER_USER_DATA"] = _TMP
_JDIR = Path(_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(_JDIR)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.settings import (AppSettings, _BUY_POINT_MODES, _NULLABLE_FIELDS,
                          _coerce, _type_ok, default_settings, load_settings,
                          save_settings)

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _load(data: dict):
    """_coerce с дефолтами -> (AppSettings, warnings)."""
    warns: list[str] = []
    s = _coerce(data, default_settings(), warns)
    return s, warns


def test_defaults():
    s = default_settings()
    check(s.region_auto_sync_interval_h == 0,
          "дефолт region_auto_sync_interval_h == 0 (планировщик ВЫКЛ)")
    check(s.buy_point_mode == "any", "дефолт buy_point_mode == 'any'")
    check(s.active_route is None, "дефолт active_route is None")
    check(_BUY_POINT_MODES == ("any", "my_station"),
          "кортеж _BUY_POINT_MODES == ('any', 'my_station')")


def test_backward_compat_old_settings():
    """Старый settings.json БЕЗ новых ключей -> дефолты (вердикт §3.2:
    _coerce не трогает отсутствующие ключи; планировщик ВЫКЛ)."""
    old = {
        "player_system": "Sol",
        "ship_name": "Adder",
        "capital_cr": 1_000_000,
        "economy_mode": "hybrid",
        "quick_check_count": 5,
    }
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        p = Path(td) / "settings.json"
        p.write_text(__import__("json").dumps(old, ensure_ascii=False),
                     encoding="utf-8")
        s, warns = load_settings(p)
    check(s.region_auto_sync_interval_h == 0,
          "старый файл без region_auto_sync_interval_h -> 0 (выкл)")
    check(s.buy_point_mode == "any", "старый файл без buy_point_mode -> 'any'")
    check(s.active_route is None, "старый файл без active_route -> None")
    check(not any("region_auto_sync_interval_h" in w for w in warns),
          "отсутствующие ключи НЕ порождают warning (%s)" % warns)


def test_roundtrip_new_fields():
    s = default_settings()
    s.region_auto_sync_interval_h = 12
    s.buy_point_mode = "my_station"
    s.active_route = {
        "version": 1, "started_ts": "2026-12-29T10:00:00Z", "symbol": "gold",
        "buy_station": "A", "buy_system": "S1", "sell_station": "B",
        "sell_system": "S2", "planned_t": 100.0, "step": 2,
        "status": "active", "bought_t": 10, "spent_cr": 1000,
        "sold_t": 0, "revenue_cr": 0,
    }
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        p = Path(td) / "settings.json"
        save_settings(s, p)
        loaded, warns = load_settings(p)
    check(warns == [], "roundtrip без warnings: %s" % warns)
    check(loaded.region_auto_sync_interval_h == 12, "roundtrip интервала")
    check(loaded.buy_point_mode == "my_station", "roundtrip buy_point_mode")
    check(loaded.active_route == s.active_route, "roundtrip active_route")
    check(loaded == s, "roundtrip: load(save(s)) == s")


def test_interval_type_rules():
    """_type_ok: принимаются только int; bool отвергается; float — только
    целочисленный; None НЕ допускается (поля нет в _NULLABLE_FIELDS)."""
    d = default_settings()
    check(_type_ok("region_auto_sync_interval_h", 5,
                   d.region_auto_sync_interval_h) is True, "int принят")
    check(_type_ok("region_auto_sync_interval_h", 0,
                   d.region_auto_sync_interval_h) is True, "0 принят")
    check(_type_ok("region_auto_sync_interval_h", True,
                   d.region_auto_sync_interval_h) is False,
          "bool отвергнут (bool НЕ считается int)")
    check(_type_ok("region_auto_sync_interval_h", 6.0,
                   d.region_auto_sync_interval_h) is True,
          "целочисленный float принят")
    check(_type_ok("region_auto_sync_interval_h", 6.5,
                   d.region_auto_sync_interval_h) is False,
          "нецелый float отвергнут")
    check(_type_ok("region_auto_sync_interval_h", "6",
                   d.region_auto_sync_interval_h) is False, "str отвергнут")
    check(_type_ok("region_auto_sync_interval_h", None,
                   d.region_auto_sync_interval_h) is False,
          "None отвергнут (поля нет в _NULLABLE_FIELDS)")
    check("region_auto_sync_interval_h" not in _NULLABLE_FIELDS,
          "region_auto_sync_interval_h НЕ в _NULLABLE_FIELDS")
    # некорректный тип -> warning + default (не raise)
    s, warns = _load({"region_auto_sync_interval_h": "шесть"})
    check(s.region_auto_sync_interval_h == 0 and len(warns) == 1,
          "str -> default 0 + warning: %s" % warns)
    s, warns = _load({"region_auto_sync_interval_h": 6.5})
    check(s.region_auto_sync_interval_h == 0 and len(warns) == 1,
          "float 6.5 -> default 0 + warning: %s" % warns)
    s, warns = _load({"region_auto_sync_interval_h": 6.0})
    check(s.region_auto_sync_interval_h == 6 and warns == [],
          "float 6.0 -> int 6 без warning: %s" % warns)


def test_interval_range_validation():
    """Валидность: 0 (выкл) или 1..72; иначе дефолт 0 + warning (не raise)."""
    for v in (0, 1, 24, 72):
        s, warns = _load({"region_auto_sync_interval_h": v})
        check(s.region_auto_sync_interval_h == v and warns == [],
              "валидное значение %r принято без warning: %s" % (v, warns))
    for v in (-1, 73, 100):
        s, warns = _load({"region_auto_sync_interval_h": v})
        check(s.region_auto_sync_interval_h == 0 and len(warns) == 1
              and "region_auto_sync_interval_h" in warns[0],
              "значение %r -> default 0 + warning: %s" % (v, warns))


def test_buy_point_mode():
    check("buy_point_mode" not in _NULLABLE_FIELDS,
          "buy_point_mode НЕ в _NULLABLE_FIELDS (None отвергается)")
    s, warns = _load({"buy_point_mode": "my_station"})
    check(s.buy_point_mode == "my_station" and warns == [],
          "my_station принят: %s" % warns)
    s, warns = _load({"buy_point_mode": "any"})
    check(s.buy_point_mode == "any" and warns == [], "any принят: %s" % warns)
    # дословный warning вердикта §8.2 А
    s, warns = _load({"buy_point_mode": "dock"})
    check(s.buy_point_mode == "any", "вне набора -> default 'any'")
    check(warns == ["settings.json: buy_point_mode='dock' вне набора "
                    "any/my_station — взят default 'any'"],
          "дословный warning: %s" % warns)
    # не-str тип -> warning + default через _type_ok
    s, warns = _load({"buy_point_mode": 42})
    check(s.buy_point_mode == "any" and len(warns) == 1,
          "int -> default 'any' + warning: %s" % warns)
    s, warns = _load({"buy_point_mode": None})
    check(s.buy_point_mode == "any" and len(warns) == 1,
          "None -> default 'any' + warning: %s" % warns)


def test_active_route_nullable_registration():
    check("active_route" in _NULLABLE_FIELDS and
          _NULLABLE_FIELDS["active_route"] == (dict,),
          "ОБЯЗАТЕЛЬНАЯ регистрация active_route в _NULLABLE_FIELDS: (dict,)")
    d = default_settings()
    check(_type_ok("active_route", None, d.active_route) is True,
          "None принимается (nullable)")
    check(_type_ok("active_route", {"version": 1}, d.active_route) is True,
          "dict принимается при default None (регистрация в _NULLABLE_FIELDS)")
    check(_type_ok("active_route", [1, 2], d.active_route) is False,
          "list отвергнут")
    check(_type_ok("active_route", "route", d.active_route) is False,
          "str отвергнут")


_VALID_ROUTE = {
    "version": 1, "started_ts": "2026-12-29T10:00:00Z", "symbol": "gold",
    "buy_station": "Hoffman Installation", "buy_system": "Alpha Centauri",
    "sell_station": "Chamberlain's Rest", "sell_system": "Sol",
    "planned_t": 100, "step": 1, "status": "active",
}


def test_active_route_valid():
    s, warns = _load({"active_route": dict(_VALID_ROUTE)})
    check(s.active_route is not None and warns == [],
          "валидный маршрут принят: %s" % warns)
    # прогресс-defaults 0 при отсутствии
    check(s.active_route["bought_t"] == 0 and s.active_route["spent_cr"] == 0
          and s.active_route["sold_t"] == 0
          and s.active_route["revenue_cr"] == 0,
          "прогресс bought_t/spent_cr/sold_t/revenue_cr defaults 0")
    for status in ("active", "done", "unmatched"):
        r = dict(_VALID_ROUTE, status=status)
        s, warns = _load({"active_route": r})
        check(s.active_route is not None and s.active_route["status"] == status
              and warns == [], "status=%r принят: %s" % (status, warns))
    for step in (1, 2):
        r = dict(_VALID_ROUTE, step=step)
        s, warns = _load({"active_route": r})
        check(s.active_route is not None and warns == [],
              "step=%r принят: %s" % (step, warns))


def test_active_route_broken():
    """Битый dict -> None + warning (авто-очистка молча НЕ допускается)."""
    broken_cases = {
        "version отсутствует": {k: v for k, v in _VALID_ROUTE.items()
                                if k != "version"},
        "version=0": dict(_VALID_ROUTE, version=0),
        "version=bool": dict(_VALID_ROUTE, version=True),
        "started_ts не str": dict(_VALID_ROUTE, started_ts=12345),
        "symbol отсутствует": {k: v for k, v in _VALID_ROUTE.items()
                               if k != "symbol"},
        "buy_station не str": dict(_VALID_ROUTE, buy_station=None),
        "sell_system отсутствует": {k: v for k, v in _VALID_ROUTE.items()
                                    if k != "sell_system"},
        "planned_t=0": dict(_VALID_ROUTE, planned_t=0),
        "planned_t строка": dict(_VALID_ROUTE, planned_t="100"),
        "step=3": dict(_VALID_ROUTE, step=3),
        "status неизвестный": dict(_VALID_ROUTE, status="broken"),
        "bought_t не число": dict(_VALID_ROUTE, bought_t="много"),
    }
    for name, route in broken_cases.items():
        s, warns = _load({"active_route": route})
        check(s.active_route is None, "%s -> active_route None" % name)
        check(warns == ["settings.json: active_route — битая структура — "
                        "сброшен в None"],
              "%s -> дословный warning: %s" % (name, warns))
    # None проходит молча
    s, warns = _load({"active_route": None})
    check(s.active_route is None and warns == [],
          "None принимается молча: %s" % warns)
    # не-словарное значение типа отсекается _type_ok (warning про тип)
    s, warns = _load({"active_route": [1, 2]})
    check(s.active_route is None and len(warns) == 1,
          "list -> default None + warning о типе: %s" % warns)


def test_unknown_field_untouched():
    s, warns = _load({"region_auto_sync_interval_h": 0,
                      "buy_point_mode": "any",
                      "active_route": None,
                      "неизвестное_поле": 1})
    check(len(warns) == 1 and "неизвестное_поле" in warns[0],
          "неизвестное поле — единственный warning: %s" % warns)


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print("PASS %s" % t.__name__)
        except AssertionError as e:
            failed += 1
            print("FAIL %s: %s" % (t.__name__, e))
    print("RESULT: %s — %d проверок, %d падений" %
          ("OK" if failed == 0 else "FAIL", CHECKS, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())