"""Self-check тесты ключей режимов экономики в app/settings.py (задача 2A).

Offline-only: сеть/подпроцессы не используются; реальный settings.json НЕ
трогается (все round-trip'ы — во временном каталоге, как test_settings.py).
Проверяет вердикт 01 §1.1 (правка A QA-plan-r1):
  K-1(a): player_market_id ОБЯЗАН быть зарегистрирован в _NULLABLE_FIELDS —
          иначе _type_ok при default is None отвергает ЛЮБОЙ int;
  K-1(b): валидация ЗНАЧЕНИЙ (enum economy_mode, диапазоны quick_check_*) —
          явный код, поведение «unknown/вне диапазона -> дефолт + warning»;
  персистентность между «перезапусками» и сохранность корабля/трюма/капитала/
  позиции при смене режима.
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.settings import (AppSettings, _NULLABLE_FIELDS, default_settings,
                          load_settings, save_settings)

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def test_defaults():
    s = default_settings()
    check(s.economy_mode == "hybrid", "economy_mode дефолт 'hybrid'")
    check(s.quick_check_count == 5, "quick_check_count дефолт 5")
    check(s.quick_check_ttl_min == 30, "quick_check_ttl_min дефолт 30")
    check(s.player_market_id is None, "player_market_id дефолт None")
    check("player_market_id" in _NULLABLE_FIELDS,
          "player_market_id зарегистрирован в _NULLABLE_FIELDS (K-1(a))")


def test_roundtrip_persistence(tmp: Path):
    """Ключи сохраняются и читаются при новом 'запуске' (временный каталог)."""
    p = tmp / "settings.json"
    s = default_settings()
    s.economy_mode = "offline"
    s.quick_check_count = 8
    s.quick_check_ttl_min = 60
    s.player_market_id = 3221821952
    s.ship_name = "Type-7"
    s.capital_cr = 5_000_000
    s.cargo_capacity_t = 300.0
    save_settings(s, p)
    s2, warnings = load_settings(p)
    check(warnings == [], "roundtrip без warnings, получено: %r" % warnings)
    check(s2.economy_mode == "offline", "economy_mode персистентен")
    check(s2.quick_check_count == 8, "quick_check_count персистентен")
    check(s2.quick_check_ttl_min == 60, "quick_check_ttl_min персистентен")
    check(s2.player_market_id == 3221821952,
          "player_market_id (int) принят — K-1(a): регистрация в "
          "_NULLABLE_FIELDS работает")
    check(s2.ship_name == "Type-7" and s2.capital_cr == 5_000_000
          and s2.cargo_capacity_t == 300.0,
          "корабль/капитал/трюм не затронуты")


def test_mode_switch_preserves_player(tmp: Path):
    """Смена режима НЕ сбрасывает корабль/трюм/капитал/позицию (тест 1 списка
    минимальных проверок этапа 02)."""
    p = tmp / "settings.json"
    s = default_settings()
    s.economy_mode = "hybrid"
    s.player_market_id = 128981216
    s.ship_name = "Adder"
    s.capital_cr = 1_000_000
    s.player_system = "HIP 97950"
    save_settings(s, p)
    s2, _ = load_settings(p)
    s2.economy_mode = "sync_first"
    save_settings(s2, p)
    s3, warnings = load_settings(p)
    check(warnings == [], "смена режима без warnings: %r" % warnings)
    check(s3.economy_mode == "sync_first", "режим сменился")
    check(s3.player_market_id == 128981216, "player_market_id сохранён")
    check(s3.ship_name == "Adder" and s3.capital_cr == 1_000_000
          and s3.player_system == "HIP 97950",
          "корабль/капитал/система сохранены при смене режима")


def test_player_market_id_types(tmp: Path):
    p = tmp / "settings.json"
    # null — легальное значение (nullable-регистрация)
    p.write_text(json.dumps({"player_market_id": None}), encoding="utf-8")
    s, w = load_settings(p)
    check(s.player_market_id is None and w == [],
          "null принимается без warning: %r %r" % (s.player_market_id, w))
    # digit-строка — НЕверный тип -> default + warning (строгое следование
    # _type_ok: int-поле принимает только int)
    p.write_text(json.dumps({"player_market_id": "128981216"}),
                 encoding="utf-8")
    s, w = load_settings(p)
    check(s.player_market_id is None, "строковый id -> default None")
    check(any("player_market_id" in x for x in w),
          "строковый id -> warning: %r" % w)
    # bool не считается int (правило _type_ok)
    p.write_text(json.dumps({"player_market_id": True}), encoding="utf-8")
    s, w = load_settings(p)
    check(s.player_market_id is None and w,
          "bool -> default None + warning")


def test_economy_mode_enum_validation(tmp: Path):
    """K-1(b): unknown-значение -> дефолт + warning (явный код валидации)."""
    p = tmp / "settings.json"
    p.write_text(json.dumps({"economy_mode": "turbo"}), encoding="utf-8")
    s, w = load_settings(p)
    check(s.economy_mode == "hybrid", "unknown режим -> дефолт 'hybrid'")
    check(any("economy_mode" in x for x in w),
          "unknown режим -> warning: %r" % w)
    for mode in ("hybrid", "offline", "sync_first"):
        p.write_text(json.dumps({"economy_mode": mode}), encoding="utf-8")
        s, w = load_settings(p)
        check(s.economy_mode == mode and w == [],
              "валидный режим '%s' без warning: %r" % (mode, w))


def test_quick_check_count_range(tmp: Path):
    p = tmp / "settings.json"
    for bad in (2, 11, 0):
        p.write_text(json.dumps({"quick_check_count": bad}), encoding="utf-8")
        s, w = load_settings(p)
        check(s.quick_check_count == 5,
              "quick_check_count=%r вне 3–10 -> дефолт 5" % bad)
        check(any("quick_check_count" in x for x in w),
              "quick_check_count=%r -> warning" % bad)
    for good in (3, 5, 10):
        p.write_text(json.dumps({"quick_check_count": good}), encoding="utf-8")
        s, w = load_settings(p)
        check(s.quick_check_count == good and w == [],
              "quick_check_count=%g в диапазоне без warning" % good)


def test_quick_check_ttl_values(tmp: Path):
    p = tmp / "settings.json"
    p.write_text(json.dumps({"quick_check_ttl_min": 45}), encoding="utf-8")
    s, w = load_settings(p)
    check(s.quick_check_ttl_min == 30, "ttl=45 вне набора -> дефолт 30")
    check(any("quick_check_ttl_min" in x for x in w), "ttl=45 -> warning")
    for good in (15, 30, 60):
        p.write_text(json.dumps({"quick_check_ttl_min": good}),
                     encoding="utf-8")
        s, w = load_settings(p)
        check(s.quick_check_ttl_min == good and w == [],
              "ttl=%d валиден без warning" % good)


def test_old_file_backward_compat(tmp: Path):
    """Старый settings.json БЕЗ новых ключей грузится с дефолтами без
    warning-спама (вердикт §1.1; тест §1.12.1)."""
    p = tmp / "settings.json"
    p.write_text(json.dumps({"player_system": "Sol", "ship_name": "Adder",
                             "max_price_age_h": None}), encoding="utf-8")
    s, w = load_settings(p)
    check(s.economy_mode == "hybrid" and s.quick_check_count == 5
          and s.quick_check_ttl_min == 30 and s.player_market_id is None,
          "дефолты новых ключей применены")
    check(w == [], "старый файл без warning-спама: %r" % w)
    # пустой объект — тоже без исключений
    p.write_text("{}", encoding="utf-8")
    s, w = load_settings(p)
    check(s.economy_mode == "hybrid", "пустой файл -> дефолты")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="ed_tests_settings_") as td:
        tmp = Path(td)
        for fn in (test_defaults, test_roundtrip_persistence,
                   test_mode_switch_preserves_player,
                   test_player_market_id_types,
                   test_economy_mode_enum_validation,
                   test_quick_check_count_range, test_quick_check_ttl_values,
                   test_old_file_backward_compat):
            if fn.__code__.co_argcount:
                fn(tmp)
            else:
                fn()
            print("PASS %s" % fn.__name__)
    print("test_economy_modes_settings: %d checks OK" % CHECKS)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print("FAIL: %s" % e)
        sys.exit(1)