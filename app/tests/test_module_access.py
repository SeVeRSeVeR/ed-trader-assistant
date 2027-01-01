"""Тесты app/module_access.py — чистая классификация доступа/валюты модуля
(заказ W1-J2, DOD п.4). Без Qt, без сети, без БД: только разбор словарей.

Запуск: python app/tests/test_module_access.py (или раннер целевых тестов)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import module_access as ma  # noqa: E402


def test_standard_module_is_cr():
    info = ma.classify_module({"symbol": "Hpt_MiningLaser_Fixed_Small",
                               "name": "Mining Laser", "cost": 1300, "rating": "E"})
    assert info["kind"] == "CR", info
    assert info["is_cr_only_eligible"] is True
    assert info["is_placeholder"] is False
    assert info["merc_coins"] is None
    assert info["label_ru"] == "за кредиты"


def test_merc_module_by_catalog_extra():
    # DOD п.4.1: Merc-модуль cost=0, preEngineered.availability='MercCoin',
    # mercCoin=450 -> MERCOIN, 450 Merc Coins, не «только за CR»
    info = ma.classify_module({"symbol": "Hpt_PreEng_X", "cost": 0,
                               "extra": {"preEngineered":
                                         {"availability": "MercCoin",
                                          "mercCoin": 450}}})
    assert info["kind"] == "MERCOIN", info
    assert info["merc_coins"] == 450
    assert info["is_cr_only_eligible"] is False
    assert "Merc Coins" in info["label_ru"]


def test_merc_module_from_station_price():
    # цена станции прямо в Merc Coins (BuyMercCoinsPrice) без каталожных данных
    info = ma.classify_module({"symbol": "Hpt_X", "cost": 0, "merc_coins_price": 450})
    assert info["kind"] == "MERCOIN", info
    assert info["merc_coins"] == 450
    assert info["is_cr_only_eligible"] is False


def test_merc_without_number_is_unknown():
    info = ma.classify_module({"symbol": "Hpt_X", "cost": 0,
                               "extra": {"preEngineered": {"availability": "MercCoin"}}})
    assert info["kind"] == "MERCOIN"
    assert info["merc_coins"] is None


def test_extra_json_string_parsed():
    info = ma.classify_module({"symbol": "Hpt_X",
                               "extra_json": '{"preEngineered": {"availability": '
                                             '"MercCoin", "mercCoin": 300}}'})
    assert info["kind"] == "MERCOIN", info
    assert info["merc_coins"] == 300


def test_cg_module():
    info = ma.classify_module({"symbol": "Hpt_CG_X", "cost": 0,
                               "extra": {"preEngineered": {"availability": "CG"}}})
    assert info["kind"] == "CG", info
    assert info["is_cr_only_eligible"] is False
    assert "Community Goal" in info["label_ru"]


def test_powerplay_not_cr_only():
    # DOD п.4.6: Powerplay по умолчанию is_cr_only_eligible == False
    info = ma.classify_module({"symbol": "Hpt_PowerX", "cost": 100,
                               "extra": {"powerplay": True}})
    assert info["kind"] == "POWERPLAY", info
    assert info["is_cr_only_eligible"] is False
    assert "Powerplay" in info["label_ru"]


def test_removed_not_cr_only():
    # DOD п.4.6: removed по умолчанию is_cr_only_eligible == False
    info = ma.classify_module({"symbol": "Hpt_RemX", "cost": 100,
                               "entitlement": "removed"})
    assert info["kind"] == "REMOVED", info
    assert info["is_cr_only_eligible"] is False
    assert info["label_ru"] == "снят с продажи"
    # базовый код планетарных посадок НЕ является снятием с продажи
    ok_info = ma.classify_module({"symbol": "Hpt_P_X", "cost": 100,
                                  "entitlement": "ELITE_HORIZONS_V_PLANETARY_LANDINGS"})
    assert ok_info["kind"] == "CR" and ok_info["is_cr_only_eligible"] is True


def test_restricted_ship_documented_behavior():
    # Задокументированное поведение (DOD п.4.1): ship_restriction — ограничение
    # применимости корабля, НЕ запрет цены в CR: is_cr_only_eligible=True,
    # фильтрация «подходит ли корпус» — отдельный слот/корабельный фильтр.
    info = ma.classify_module({"symbol": "Int_Armour_X", "cost": 200,
                               "ship_restriction": "Beluga Liner"})
    assert info["kind"] == "RESTRICTED_SHIP", info
    assert info["is_cr_only_eligible"] is True
    info2 = ma.classify_module({"symbol": "Hpt_X", "cost": 100,
                                "extra": {"ship": "Kerb"}})
    assert info2["kind"] == "RESTRICTED_SHIP" and info2["is_cr_only_eligible"] is True


def test_placeholders_flagged():
    # DOD п.4.1: Hpt_Missing_Utility / имя Unrecognised... / рейтинг Z —
    # is_placeholder=True отдельно от kind, is_cr_only_eligible=False
    cases = [
        {"symbol": "Hpt_Missing_Utility", "cost": 0},
        {"symbol": "hpt_missing_utility", "cost": 0},
        {"symbol": "Hpt_X", "name": "Unrecognised Module", "cost": 0},
        {"symbol": "Hpt_X", "rating": "Z", "cost": 0},
    ]
    for mod in cases:
        info = ma.classify_module(mod)
        assert info["is_placeholder"] is True, mod
        assert info["is_cr_only_eligible"] is False, mod


def test_legacy_arx_record_recognized_as_merc():
    # DOD п.4.3: старый кэш arc_price=450 у модуля с каталожным mercCoin=450
    res = ma.resolve_legacy_arx_price(450, catalog_merc_coins=450)
    assert res is not None and res["display"] == "merc_coins"
    assert res["merc_coins"] == 450 and res["note"] is None
    # модуль классифицируется как Merc Coins по своим данным — тоже Merc
    res2 = ma.resolve_legacy_arx_price(
        450, mod={"symbol": "Hpt_X", "cost": 0,
                  "extra": {"preEngineered": {"availability": "MercCoin",
                                              "mercCoin": 450}}})
    assert res2["display"] == "merc_coins" and res2["merc_coins"] == 450


def test_legacy_arx_unknown_never_shown_as_arx():
    # неизвестная старая запись БЕЗ доказанного источника ARX не выводится как
    # ARX: пометка «перепроверьте», слова «ARX» в заметке нет
    res = ma.resolve_legacy_arx_price(450)
    assert res["display"] == "unverified"
    assert "ARX" not in (res.get("note") or "")
    assert "перепроверьте" in res["note"]
    assert ma.resolve_legacy_arx_price(0) is None
    assert ma.resolve_legacy_arx_price(None) is None
    assert ma.resolve_legacy_arx_price("450") is None


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("ok:", t.__name__)
    print("MODULE ACCESS: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())