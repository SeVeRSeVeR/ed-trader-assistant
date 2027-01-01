"""Тесты app/fit_tier_steps.py — строки сравнения ступеней фита (заказ W2-J1,
волна 2, instructions/2027-01-02-fit-tiers/WAVE-2.md §1.1): мультимножество
докупки по symbol, разделение CR и Merc Coins, цены перехода между ступенями,
дельты метрики, позиции плана закупки только на недостающее количество.

Изоляция: только канареечные символы/цены и временные папки; реальный журнал
игрока и профиль НЕ читаются (current_loadout_items передаётся списком
словарей/строк-канареек напрямую в параметр); ed.db — временный несуществующий
путь (цены позиций заданы явно, каталожный lookup не требуется). Последний тест
читает реальную knowledge/ed.db mode=ro и пропускается при её отсутствии.

Запуск: из корня `python _scratch/night-fit-tools/run_target_tests.py
app/tests/test_fit_tier_steps.py` или `python app/tests/test_fit_tier_steps.py`."""
from __future__ import annotations

import os
import socket
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Изоляция окружения ДО импортов app: временные ED_TRADER_USER_DATA и пустой
# ED_JOURNAL_DIR (раннер run_target_tests.py задаёт свои — setdefault их бережёт;
# при прямом запуске файла профиль живого пользователя не используется)
_TMP = tempfile.mkdtemp(prefix="ed_fit_tier_steps_")
os.environ.setdefault("ED_TRADER_USER_DATA", str(Path(_TMP) / "userdata"))
os.environ.setdefault("ED_JOURNAL_DIR", str(Path(_TMP) / "journal"))

from app.fit_tier_steps import (  # noqa: E402
    build_tier_comparison_rows, collect_topup_shopping_positions)

# Канареечные символы (тестовая арифметика, НЕ игровые данные)
LASER = "Hpt_CanaryLaser_Fixed_Small"      # 1 000 000 CR
ABL = "Hpt_CanaryAbrBlstr_Fixed_Small"     # 2 000 000 CR
SHIELD = "Int_CanaryShield_Size2_Class1"   # 500 000 CR
MERC = "Hpt_CanaryPreEng_Merc"             # 450 Merc Coins (extra.mercCoin)
NOCOST = "Hpt_CanaryNoPrice"               # цена неизвестна (cost=0, нет каталога)

_DB = Path(_TMP) / "no_such_ed.db"         # несуществующий путь — герметично
FAILURES: list = []


def _pos(key, label, symbol, cost, **kw):
    p = {"key": key, "label": label, "symbol": symbol, "fitted": True,
         "cost": cost, "cls": 1, "rating": "E",
         "module": {"symbol": symbol, "name": label}}
    p.update(kw)
    return p


def _merc_pos(key="m1", label="Преинж модуль", symbol=MERC, coins=450):
    extra = {"preEngineered": {"availability": "MercCoin", "mercCoin": coins}}
    return {"key": key, "label": label, "symbol": symbol, "fitted": True,
            "cost": 0, "cls": 1, "rating": "E", "extra": extra,
            "module": {"symbol": symbol, "name": label, "extra": extra}}


def _tier(tier_id, title, positions, metric=None):
    metrics = {"target_metric": metric} if metric is not None else {}
    return {"tier": tier_id, "title_ru": title, "positions": positions,
            "metrics": metrics, "warnings": []}


def test_multiset_one_owned_three_needed_buy_two():
    # DOD п.5: у игрока 1 экземпляр X, в ступени нужно 3 — докупить 2 штуки,
    # стоимость докупки = цена 2 штук (не 3 и не 0)
    tier = _tier("T0", "Ступень 0", [
        _pos("w1", "Лазер 1", LASER, 1_000_000),
        _pos("w2", "Лазер 2", LASER, 1_000_000),
        _pos("w3", "Лазер 3", LASER, 1_000_000),
    ])
    res = build_tier_comparison_rows(None, [LASER], [tier], mode="topup",
                                     db_path=_DB)
    row = res["rows"][0]
    assert res["topup_available"] is True
    assert row["topup_available"] is True
    assert row["topup_cr"] == 2_000_000, row["topup_cr"]
    assert row["topup_merc_coins"] == 0
    assert sum(i["qty"] for i in row["topup_items"]) == 2
    assert row["topup_items"][0]["symbol"].lower() == LASER.lower()
    # режим "zero": та же база сравнения — модульный комплект (без корпуса)
    res0 = build_tier_comparison_rows(None, None, [tier], mode="zero",
                                      db_path=_DB)
    assert res0["rows"][0]["cost_cr"] == 3_000_000


def test_all_owned_zero_cr_with_caption_not_free():
    # DOD п.5: все модули уже стоят — докупка 0 CR с явной подписью,
    # НЕ «бесплатный фит»
    tier = _tier("T0", "Ступень 0", [
        _pos("w1", "Лазер 1", LASER, 1_000_000),
        _pos("w2", "Лазер 2", LASER, 1_000_000),
        _pos("w3", "Лазер 3", LASER, 1_000_000),
    ])
    res = build_tier_comparison_rows(None, [LASER, LASER, LASER], [tier],
                                     mode="topup", db_path=_DB)
    row = res["rows"][0]
    assert row["topup_cr"] == 0
    assert row["topup_items"] == []
    note = row["topup_note"] or ""
    assert "докупка 0 CR" in note, note
    assert "бесплатн" not in note
    assert row["cost_cr"] == 3_000_000  # «с нуля» по-прежнему стоит денег


def test_no_loadout_topup_unavailable_none_not_zero():
    # DOD п.5: нет доступного Loadout → topup_available=False, topup_cr=None
    # (НЕ 0), честное сообщение в warning/note
    tier = _tier("T0", "Ступень 0", [_pos("w1", "Лазер", LASER, 1_000_000)])
    res = build_tier_comparison_rows(None, None, [tier], mode="topup",
                                     db_path=_DB)
    assert res["topup_available"] is False
    row = res["rows"][0]
    assert row["topup_available"] is False
    assert row["topup_cr"] is None
    assert row["topup_cr"] != 0
    assert row["topup_merc_coins"] is None
    assert any("не найден Loadout" in w for w in res["warnings"]), res["warnings"]
    assert "не найден Loadout" in (row.get("topup_note") or ""), row.get("topup_note")
    # пустой список Items — то же состояние «Loadout недоступен»
    res2 = build_tier_comparison_rows(None, [], [tier], mode="topup",
                                      db_path=_DB)
    assert res2["rows"][0]["topup_cr"] is None


def test_merc_coins_separate_from_cr():
    # DOD п.5: Merc-позиция выводит цену в Merc Coins отдельно (450),
    # в topup_cr и cost_cr НЕ попадает; в режиме zero — merc_coins_total=450
    tier = _tier("T0", "Ступень 0", [
        _pos("w1", "Лазер", LASER, 1_000_000),
        _merc_pos(),
    ])
    # Loadout есть, но в нём только посторонний модуль — позиции ступени не
    # установлены и все докупаются
    res = build_tier_comparison_rows(None, ["Int_CanaryUnrelated"], [tier],
                                     mode="topup", db_path=_DB)
    row = res["rows"][0]
    assert row["topup_cr"] == 1_000_000
    assert row["topup_merc_coins"] == 450
    cur = [i for i in row["topup_items"] if i["currency"] == "CR"]
    merc = [i for i in row["topup_items"] if i["currency"] == "MERCOIN"]
    assert len(cur) == 1 and cur[0]["qty"] == 1
    assert len(merc) == 1 and merc[0]["merc_coins"] == 450
    res0 = build_tier_comparison_rows(None, None, [tier], mode="zero",
                                      db_path=_DB)
    assert res0["rows"][0]["cost_cr"] == 1_000_000
    assert res0["rows"][0]["merc_coins_total"] == 450


def test_delta_step_cost_between_neighbor_tiers():
    # DOD п.5: delta_step_cost_cr между соседними ступенями верен:
    # замена LASER (1 000 000) на ABL (2 000 000) — докупка 1 позиции, 2 000 000 CR
    t0 = _tier("T0", "Ступень 0", [_pos("w1", "Лазер", LASER, 1_000_000)])
    t1 = _tier("T1", "Ступень 1", [_pos("w1", "Абраз", ABL, 2_000_000)])
    res = build_tier_comparison_rows(None, None, [t0, t1], mode="topup",
                                     db_path=_DB)
    rows = res["rows"]
    assert rows[0]["delta_step_cost_cr"] is None  # первая строка — без дельты
    r1 = rows[1]
    assert r1["delta_step_cost_cr"] == 2_000_000
    assert r1["delta_step_positions_n"] == 1
    assert "без учёта выкупа старых модулей при продаже" in r1["delta_step_note"]
    # дельта считается и от строки «Ваш корабль сейчас», если она передана
    res2 = build_tier_comparison_rows(
        [_pos("c1", "Лазер", LASER, 1_000_000)], None, [t1], mode="topup",
        db_path=_DB)
    assert len(res2["rows"]) == 2
    assert res2["rows"][0]["title"] == "Ваш корабль сейчас"
    assert res2["rows"][1]["delta_step_cost_cr"] == 2_000_000


def test_delta_metric_and_prev_zero_no_crash():
    # DOD п.5: delta_metric и процент; prev=0 → процент None, без падения
    t0 = _tier("T0", "Ступень 0", [_pos("w1", "Л", LASER, 1_000_000)], metric=0)
    t1 = _tier("T1", "Ступень 1", [_pos("w1", "Л", LASER, 1_000_000)], metric=100)
    t2 = _tier("T2", "Ступень 2", [_pos("w1", "Л", LASER, 1_000_000)], metric=150)
    res = build_tier_comparison_rows(None, None, [t0, t1, t2], mode="zero",
                                     db_path=_DB, key_metric_name="target_metric")
    r0, r1, r2 = res["rows"]
    assert r0["delta_metric"] is None and r0["delta_metric_pct"] is None
    assert r1["metric_value"] == 100
    assert r1["delta_metric"] == 100
    assert r1["delta_metric_pct"] is None  # prev=0 → None, без деления на ноль
    assert r2["delta_metric"] == 50
    assert r2["delta_metric_pct"] == 50.0  # round(100*50/100, 1)


def test_shopping_positions_only_missing_units():
    # DOD п.5: collect_topup_shopping_positions — позиции ТОЛЬКО на недостающие
    # количества; формат совместим с планом закупки (уникальный pos_key на единицу)
    tier = _tier("T0", "Ступень 0", [
        _pos("w1", "Лазер 1", LASER, 1_000_000),
        _pos("w2", "Лазер 2", LASER, 1_000_000),
        _pos("w3", "Лазер 3", LASER, 1_000_000),
        _pos("s1", "Щит", SHIELD, 500_000),
    ])
    res = build_tier_comparison_rows(None, [LASER, SHIELD], [tier],
                                     mode="topup", db_path=_DB)
    row = res["rows"][0]
    shop = collect_topup_shopping_positions(row)
    assert len(shop) == 2  # не 3 лазера и не щит (щит уже стоит)
    # символы в позициях докупки — lower (ключ мультимножества)
    assert {str(p["symbol"]).lower() for p in shop} == {LASER.lower()}
    assert {p["pos_key"] for p in shop} == {"w2", "w3"}  # w1 засчитан как «уже есть»
    assert len({p["pos_key"] for p in shop}) == len(shop)  # pos_key уникальны
    for p in shop:
        assert set(p) >= {"pos_key", "label", "symbol", "cost"}
        assert p["cost"] == 1_000_000
    # повторный вызов идемпотентен; строка без Loadout → пустой список
    assert collect_topup_shopping_positions(res["rows"][0]) == shop
    none_row = build_tier_comparison_rows(None, None, [tier], mode="topup",
                                          db_path=_DB)["rows"][0]
    assert collect_topup_shopping_positions(none_row) == []
    assert collect_topup_shopping_positions(None) == []


def test_zero_network_calls():
    # DOD п.5: нулевые сетевые вызовы при работе функций (мок socket)
    calls: list = []

    def _boom(*args, **kwargs):
        calls.append(1)
        raise AssertionError("сетевой вызов внутри fit_tier_steps")

    tier = _tier("T0", "Ступень 0", [
        _pos("w1", "Лазер", LASER, 1_000_000), _merc_pos()])
    orig_sock = socket.socket
    orig_conn = socket.create_connection
    orig_getaddr = socket.getaddrinfo
    socket.socket = _boom
    socket.create_connection = _boom
    socket.getaddrinfo = _boom
    try:
        res = build_tier_comparison_rows(None, [LASER], [tier], mode="topup",
                                         db_path=_DB)
        collect_topup_shopping_positions(res["rows"][0])
    finally:
        socket.socket = orig_sock
        socket.create_connection = orig_conn
        socket.getaddrinfo = orig_getaddr
    assert not calls


def test_cross_hull_loadout_warning_and_symbol_match_calc():
    # DOD п.2: Loadout другого корпуса → явное предупреждение + безопасный
    # расчёт по совпавшим symbol с оговоркой про слоты (без обещаний перестановки)
    tier = _tier("T0", "Ступень 0", [
        _pos("w1", "Лазер 1", LASER, 1_000_000),
        _pos("w2", "Лазер 2", LASER, 1_000_000),
    ])
    res = build_tier_comparison_rows(None, [LASER], [tier], mode="topup",
                                     ship="python", loadout_ship="hauler",
                                     db_path=_DB)
    joined = " ".join(res["warnings"])
    assert "hauler" in joined.lower() and "python" in joined.lower()
    assert "слоты" in joined
    row = res["rows"][0]
    # расчёт по совпавшим symbol: 1 лазер есть, докупаем 1
    assert row["topup_cr"] == 1_000_000
    assert "слоты" in " ".join(res["warnings"]) + (row.get("topup_note") or "")


def test_cost_partial_flag_and_estimate_note():
    # DOD п.3: неполные цены → cost_partial=True и «по известным ценам [ОЦЕНКА]»
    tier = _tier("T0", "Ступень 0", [
        _pos("w1", "Лазер", LASER, 1_000_000),
        _pos("x1", "Неизвестный", NOCOST, 0),
    ])
    res = build_tier_comparison_rows(None, None, [tier], mode="zero",
                                     db_path=_DB)
    row = res["rows"][0]
    assert row["cost_partial"] is True
    assert "[ОЦЕНКА]" in (row["cost_note"] or "")
    assert row["cost_cr"] == 1_000_000  # частичная сумма — только известная часть
    # topup при неизвестной цене докупаемой позиции — тоже честно
    res2 = build_tier_comparison_rows(None, ["Int_CanaryUnrelated"], [tier],
                                      mode="topup", db_path=_DB)
    row2 = res2["rows"][0]
    assert row2["topup_cr"] == 1_000_000
    assert row2.get("topup_partial") is True
    assert "[ОЦЕНКА]" in (row2.get("topup_note") or "")


def test_real_stock_tiers_symbol_key():
    # DOD п.2: фактический ключ символа позиции — position['symbol']
    # (продублирован в position['module']['symbol']); проверка на реальном
    # выводе fit_tiers.build_stock_tiers. Реальная ed.db — mode=ro; при
    # её отсутствии тест пропускается (само-изоляция).
    db = ROOT / "knowledge" / "ed.db"
    if not db.is_file():
        return
    from app import fit_tiers
    out = fit_tiers.build_stock_tiers("hauler", preset_key="laser_mining",
                                      db_path=db)
    tiers = out.get("tiers") or []
    assert tiers, "build_stock_tiers не вернул ступеней"
    for t in tiers:
        for p in t["positions"]:
            if p.get("fitted") and p.get("symbol"):
                mod = p.get("module") or {}
                assert p["symbol"] == mod.get("symbol"), \
                    "ключ символа позиции изменился: %r vs module %r" % (
                        p["symbol"], mod.get("symbol"))
    # функции потребляют реальный tier_list без построения тиров сами
    first_sym = None
    for p in tiers[0]["positions"]:
        if p.get("fitted") and p.get("symbol"):
            first_sym = p["symbol"]
            break
    res = build_tier_comparison_rows(None, None, tiers, mode="topup",
                                     db_path=db)
    assert all(r["topup_cr"] is None for r in res["rows"])  # нет Loadout — None
    if first_sym:
        res2 = build_tier_comparison_rows(None, [first_sym], tiers,
                                          mode="topup", db_path=db)
        assert res2["rows"][0]["topup_cr"] is not None


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        try:
            t()
            print("ok:", t.__name__)
        except Exception as exc:  # noqa: BLE001
            FAILURES.append((t.__name__, exc))
            print("FAIL:", t.__name__, "-", exc)
    if FAILURES:
        print("FIT TIER STEPS: FAIL — %d из %d" % (len(FAILURES), len(tests)))
        for name, exc in FAILURES:
            print("  -", name)
        return 1
    print("FIT TIER STEPS: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())