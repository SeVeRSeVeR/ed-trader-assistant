"""Тест персиста чекбоксов строгого отбора (U4-2, этап 08): поля
strict_stock/strict_demand в AppSettings — дефолты, round-trip, backward-compat
(старый settings.json без полей грузится с дефолтами без исключения).

Self-check стиль app/tests (запуск из корня: python app/tests/test_settings_filters.py).
Реальный app/settings.json не трогается — все round-trip'ы во временном каталоге.
"""
import json
import sys
import tempfile
from dataclasses import fields
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.settings import AppSettings, default_settings, load_settings, save_settings

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def test_defaults():
    s = default_settings()
    # дефолты = UI-дефолты window.py:1662 (strict_stock_chk.setChecked(True))
    # и :1668 (strict_demand_chk.setChecked(False))
    check(s.strict_stock is True, "дефолт strict_stock == True")
    check(s.strict_demand is False, "дефолт strict_demand == False")
    names = {f.name for f in fields(AppSettings)}
    check("strict_stock" in names and "strict_demand" in names,
          "поля присутствуют в dataclass AppSettings")


def test_old_file_without_fields():
    """Soft-миграция: старый settings.json без новых полей -> дефолты, без raise."""
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        p.write_text(json.dumps({"player_system": "Sol", "capital_cr": 500_000}),
                     encoding="utf-8")
        s, warnings = load_settings(p)
        check(s.strict_stock is True and s.strict_demand is False,
              "старый файл без полей -> дефолты strict_stock/strict_demand")
        check(not any("strict" in w for w in warnings),
              "отсутствие новых полей НЕ даёт warnings: %s" % warnings)
        check(s.capital_cr == 500_000, "остальные поля прочитаны как обычно")


def test_roundtrip():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        s = default_settings()
        s.strict_stock = False
        s.strict_demand = True
        save_settings(s, p)
        data = json.loads(p.read_text(encoding="utf-8"))
        check(data.get("strict_stock") is False, "asdict: strict_stock записан")
        check(data.get("strict_demand") is True, "asdict: strict_demand записан")
        loaded, warnings = load_settings(p)
        check(loaded == s, "round-trip: load(save(s)) == s")
        check(warnings == [], "round-trip без warnings, получено: %s" % warnings)


def test_wrong_types():
    """CR-3 для новых полей: не-bool -> default + warning (без raise)."""
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        p.write_text(json.dumps({"strict_stock": "yes", "strict_demand": 1}),
                     encoding="utf-8")
        s, warnings = load_settings(p)
        check(s.strict_stock is True, "strict_stock 'yes' -> default True")
        check(s.strict_demand is False, "strict_demand 1 -> default False "
              "(bool НЕ считается int)")
        check(sum(1 for w in warnings if "некорректный тип" in w) == 2,
              "по warning на каждое поле, получено: %s" % warnings)


def test_null_rejected():
    """null в bool-поле не легален (не в _NULLABLE_FIELDS) -> default."""
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        p.write_text(json.dumps({"strict_stock": None, "strict_demand": None}),
                     encoding="utf-8")
        s, warnings = load_settings(p)
        check(s.strict_stock is True and s.strict_demand is False,
              "null -> дефолты обоих полей")
        check(sum(1 for w in warnings if "некорректный тип" in w) == 2,
              "null-поля -> по warning, получено: %s" % warnings)


def main():
    test_defaults()
    test_old_file_without_fields()
    test_roundtrip()
    test_wrong_types()
    test_null_rejected()
    print("OK test_settings_filters: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())