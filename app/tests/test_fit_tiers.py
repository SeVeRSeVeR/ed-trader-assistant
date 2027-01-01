"""Тесты app/fit_tiers.py — стоковые тиры T0–T2 под пресеты фита
(заказ W1-J5, instructions/2027-01-02-fit-tiers/NIGHT-GOAL-INSTRUCTION.md
§4.5 п.7).

Изоляция: ED_TRADER_USER_DATA/ED_JOURNAL_DIR — временные папки ДО импортов
app-модулей (паттерн test_fit_engine.py); knowledge/ed.db читается mode=ro
(каталог DataLayer + прямые запросы теста); фикстуры — только выдуманные
значения бюджета, БД не правится. Сеть запрещена: тест с моком socket,
падающим при любой попытке (0 сетевых обращений).

Запуск: из корня
`python _scratch/night-fit-tools/run_target_tests.py app/tests/test_fit_tiers.py`
или напрямую `python app/tests/test_fit_tiers.py`.
"""
from __future__ import annotations

import json
import os
import socket
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
_TMP = tempfile.TemporaryDirectory(prefix="ed_fit_tiers_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "ud")
os.environ["ED_JOURNAL_DIR"] = str(Path(_TMP.name) / "j_empty")
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

from app import fit_cost  # noqa: E402
from app import fit_damage_base  # noqa: E402
from app import fit_engine as fe  # noqa: E402
from app import fit_tiers  # noqa: E402
from app import module_access  # noqa: E402
from app.data_layer import DataLayer  # noqa: E402

FAILURES = []
EDB = ROOT / "knowledge" / "ed.db"

# Реальные id кораблей из ships ed.db (выборка 2027-01-02, mode=ro):
#   eagle — истребитель (restricted Military-слот), dolphin — торговый/
#   исследовательский, type_11_prospector — Mining-restricted слоты,
#   python — универсальный, hauler — малый торговый.
REPRESENTATIVE = [
    ("eagle", "combat_pve"),
    ("dolphin", "trade"),
    ("type_11_prospector", "core_mining"),
    ("python", "laser_mining"),
    ("dolphin", "exploration"),
]


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def _skip_if_no_db(test_name):
    if not EDB.is_file():
        print("  SKIP: %s — нет %s (само-изоляция)" % (test_name, EDB))
        return True
    return False


def _ships_catalog():
    dl = DataLayer()
    try:
        return dl.get_equipment_catalog()
    finally:
        dl.close()


def _row_extra_from_db(symbol, name, cls, rating):
    """extra_json строки ed.db (mode=ro) по точному ключу symbol+name+cls+
    rating — для символьной проверки доступа позиций тира."""
    if not symbol:
        return {}
    con = sqlite3.connect(EDB.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT rating, extra_json FROM modules "
            "WHERE lower(symbol) = lower(?) AND lower(name) = lower(?) "
            "AND class = ?", (str(symbol), str(name or ""), cls)).fetchall()
    finally:
        con.close()
    for r, ex in rows:
        if str(r or "") == str(rating or ""):
            try:
                d = json.loads(ex) if ex else {}
            except (ValueError, TypeError):
                return {}
            return d if isinstance(d, dict) else {}
    return {}


def _slot_eligible_map(ship):
    """label-префикс слота ('Opt N'/'HP N') -> eligible-набор (None — без
    ограничений): повторение порядка слотов fit_engine.build_fit
    (сортировка по убыванию размера, стабильная; данные slot_meta корабля)."""
    meta = ship.get("slot_meta") if isinstance(ship.get("slot_meta"), dict) else {}
    opt = [int(s) for s in ship.get("optional_slots") or []]
    hp = [int(s) for s in ship.get("hardpoints") or []]
    meta_int = meta.get("internal") or []
    meta_hp = meta.get("hardpoints") or []
    if len(meta_int) != len(opt):
        meta_int = []
    if len(meta_hp) != len(hp):
        meta_hp = []
    out = {}
    for sizes, metas, prefix in ((opt, meta_int, "Opt"), (hp, meta_hp, "HP")):
        order = sorted(range(len(sizes)), key=lambda i: -int(sizes[i]))
        for n, i in enumerate(order):
            m = metas[i] if i < len(metas) else None
            el = (m or {}).get("eligible")
            out["%s %d" % (prefix, n + 1)] = set(el) if el else None
    # Utility-слоты у fit_engine не имеют eligible-ограничений (utility-
    # модули класса 0 с отдельными grp) — слоты без ограничений.
    for i in range(int(ship.get("utilities") or 0)):
        out["Utility %d" % (i + 1)] = None
    return out


def _slot_label_base(slot_label):
    return str(slot_label or "").split(" (разм.")[0]


def test_all_presets_resolve():
    """DOD п.2: все пресеты модуля резолвятся в fit_engine.PRESETS без
    KeyError; неизвестный ключ — честный ValueError."""
    for key in fe.PRESETS:
        r = fit_tiers.build_stock_tiers("python", preset_key=key)
        ok(r["preset_key"] == key and len(r["tiers"]) == 3,
           "пресет %s резолвится, tiers=[T0,T1,T2]" % key)
        ok([t["tier"] for t in r["tiers"]] == ["T0", "T1", "T2"],
           "пресет %s: порядок ступеней T0,T1,T2" % key)
        ok(r["tiers"][0]["title_ru"] == "T0 бюджетный сток"
           and r["tiers"][2]["title_ru"] == "T2 максимум стока",
           "пресет %s: русские подписи ступеней" % key)
    try:
        fit_tiers.build_stock_tiers("python", preset_key="no_such_preset")
        ok(False, "неизвестный пресет → ValueError")
    except ValueError:
        ok(True, "неизвестный пресет → ValueError (без KeyError)")


def test_representative_ships_and_positions_compat():
    """DOD п.7 п.1: 2–3+ реальных корабля из ships под разные пресеты;
    позиции совместимы с compute_fit_cost и aggregate_damage_base прямыми
    вызовами; нет плейсхолдеров и рейтинга Z."""
    if _skip_if_no_db("test_representative_ships_and_positions_compat"):
        return
    cat = _ships_catalog()
    ships = {s["id"]: s for s in cat["ships"]}
    for sid, pk in REPRESENTATIVE:
        ok(sid in ships, "корабль '%s' есть в ships ed.db" % sid)
        r = fit_tiers.build_stock_tiers(sid, preset_key=pk)
        for t in r["tiers"]:
            pos = t["positions"]
            fitted = [p for p in pos if p["fitted"]]
            cost_res = fit_cost.compute_fit_cost(r["ship"], pos)
            dmg = fit_damage_base.aggregate_damage_base(pos)
            ok(cost_res.modules_cr > 0,
               "%s/%s %s: compute_fit_cost без исключений, modules_cr=%d > 0"
               % (sid, pk, t["tier"], cost_res.modules_cr))
            ok(dmg.total_base_dps >= 0,
               "%s/%s %s: aggregate_damage_base без исключений" % (sid, pk, t["tier"]))
            bad_ph = [p for p in fitted
                      if fe._is_placeholder(p.get("module") or {})
                      or "missing" in str(p.get("symbol") or "").lower()
                      or module_access.is_placeholder_module(
                          {"symbol": p.get("symbol"), "name": (p.get("module") or {}).get("name"),
                           "rating": p.get("rating")})]
            ok(not bad_ph, "%s/%s %s: нет плейсхолдеров (Hpt_Missing/Unrecognised/Z)"
               % (sid, pk, t["tier"]))
            bad_z = [p for p in fitted if str(p.get("rating") or "") == "Z"]
            ok(not bad_z, "%s/%s %s: нет рейтинга Z" % (sid, pk, t["tier"]))
            ok(all(p["cls"] is None or p["slot_size"] is None
                   or int(p["cls"]) <= int(p["slot_size"]) for p in fitted),
               "%s/%s %s: класс модуля <= размера слота" % (sid, pk, t["tier"]))
            ok(len(t["metrics"]["target_metric"]) >= 3
               and "unit" in t["metrics"]["target_metric"],
               "%s/%s %s: ключевая метрика цели с числом и единицей" % (sid, pk, t["tier"]))


def test_no_merc_when_special_currency_disabled():
    """DOD п.7 п.2 + п.6: при allow_special_currency=False ни в одной
    позиции нет модулей с доступом MercCoin/CG/Powerplay/removed — проверка
    через module_access по symbol строк ed.db (mode=ro)."""
    if _skip_if_no_db("test_no_merc_when_special_currency_disabled"):
        return
    for sid, pk in REPRESENTATIVE:
        r = fit_tiers.build_stock_tiers(sid, preset_key=pk)
        ok(r["filters"]["allow_special_currency"] is False,
           "%s/%s: фильтр allow_special_currency=False записан" % (sid, pk))
        for t in r["tiers"]:
            bad = []
            for p in t["positions"]:
                if not p["fitted"]:
                    continue
                ex = _row_extra_from_db(p.get("symbol"),
                                        (p.get("module") or {}).get("name"),
                                        p.get("cls"), p.get("rating"))
                info = module_access.classify_module(
                    {"symbol": p.get("symbol"), "name": (p.get("module") or {}).get("name"),
                     "rating": p.get("rating"), "cost": p.get("cost"), "extra": ex})
                if not info["is_cr_only_eligible"]:
                    bad.append((p["key"], info["kind"]))
            ok(not bad, "%s/%s %s: 0 Merc/CG/Powerplay/removed-позиций "
                        "(символьная проверка по ed.db)%s"
               % (sid, pk, t["tier"], ("" if not bad else ": %s" % bad)))
            m = t["metrics"]
            ok(m["merc_coins_positions_n"] == 0 and m["merc_coins_total"] in (None, 0)
               and m["non_cr_positions_n"] == 0,
               "%s/%s %s: merc_coins_positions_n=0, non_cr_positions_n=0"
               % (sid, pk, t["tier"]))


def test_budget_cr_honest():
    """DOD п.7 п.3: искусственно заданный бюджет (1 CR — заведомо меньше
    минимальной стоимости целевого комплекта; БД не правится) →
    fits_budget=False и точное over_budget_cr + строка «не влезает в бюджет
    на N CR»; при достаточном бюджете — fits_budget=True и over_budget_cr=0.
    Никогда не утверждать «влезает» при превышении."""
    if _skip_if_no_db("test_budget_cr_honest"):
        return
    r = fit_tiers.build_stock_tiers("eagle", preset_key="combat_pve", budget_cr=1)
    for t in r["tiers"]:
        m = t["metrics"]
        ok(m["fits_budget"] is False, "eagle/combat_pve %s: бюджет 1 CR → fits_budget=False" % t["tier"])
        ok(m["over_budget_cr"] == m["modules_cr"] - 1 and m["over_budget_cr"] > 0,
           "eagle/combat_pve %s: over_budget_cr=%d == modules_cr-1 (точное число)"
           % (t["tier"], m["over_budget_cr"]))
        ok(any("не влезает в бюджет на" in w for w in t["warnings"]),
           "eagle/combat_pve %s: строка «не влезает в бюджет на N CR» (format_cr)" % t["tier"])
        ok(any(fit_cost.format_cr(m["over_budget_cr"]) in w for w in t["warnings"]),
           "eagle/combat_pve %s: число в строке — через fit_cost.format_cr" % t["tier"])
    r2 = fit_tiers.build_stock_tiers("eagle", preset_key="combat_pve", budget_cr=10 ** 12)
    for t in r2["tiers"]:
        m = t["metrics"]
        ok(m["fits_budget"] is True and m["over_budget_cr"] == 0,
           "eagle/combat_pve %s: достаточный бюджет → fits_budget=True, over=0" % t["tier"])
    # невалидный бюджет — честный ValueError
    for bad in (0, -5, "много"):
        try:
            fit_tiers.build_stock_tiers("eagle", preset_key="combat_pve", budget_cr=bad)
            ok(False, "budget_cr=%r → ValueError" % bad)
        except ValueError:
            ok(True, "budget_cr=%r → ValueError" % bad)


def test_slots_and_restricted():
    """DOD п.7 п.4 + п.4 DOD: позиции сверяются со слотами конкретного
    корабля (данные slot_meta fit_engine/БД): restricted-слот принимает только
    свои группы; класс <= размера слота; type_11 (Mining/Limpets/Fighter
    restricted) и eagle (Military restricted)."""
    if _skip_if_no_db("test_slots_and_restricted"):
        return
    cat = _ships_catalog()
    ships = {s["id"]: s for s in cat["ships"]}
    for sid, pk in (("type_11_prospector", "core_mining"), ("eagle", "combat_pve")):
        ship = ships[sid]
        elig = _slot_eligible_map(ship)
        r = fit_tiers.build_stock_tiers(sid, preset_key=pk)
        restricted_used = 0
        bad = []
        for t in r["tiers"]:
            for p in t["positions"]:
                if not p["fitted"]:
                    continue
                base = _slot_label_base(p["slot_label"])
                if base not in elig:
                    bad.append((t["tier"], p["key"], "невидимый слот %s" % base))
                    continue
                el = elig[base]
                if el is not None:
                    restricted_used += 1
                    if p["grp"] not in el:
                        bad.append((t["tier"], p["key"],
                                    "grp %s не в eligible %s слота %s" % (p["grp"], sorted(el), base)))
        ok(not bad, "%s/%s: restricted-слоты соблюдены (проверено позиций с "
                    "eligible: %d)%s" % (sid, pk, restricted_used,
                                         ("" if not bad else ": %s" % bad[:3])))
    # у type_11 все Hardpoint-слоты Mining-restricted — добывающие группы там
    # допустимы, чужие (оружие combat) не ставятся
    r = fit_tiers.build_stock_tiers("type_11_prospector", preset_key="core_mining")
    mining_grps = {"abl", "ml", "mvr", "pwa", "scl", "sdm"}
    ok(all(p["grp"] in mining_grps for t in r["tiers"] for p in t["positions"]
           if p["fitted"] and str(p["slot_label"]).startswith("HP")),
       "type_11/core_mining: все HP-позиции — группы Mining-eligible слотов")


def test_determinism_two_calls():
    """DOD п.5/п.7: два одинаковых вызова подряд → полностью равная выдача
    (позиции, рейтинги, цены)."""
    if _skip_if_no_db("test_determinism_two_calls"):
        return
    a = fit_tiers.build_stock_tiers("python", preset_key="laser_mining")
    b = fit_tiers.build_stock_tiers("python", preset_key="laser_mining")
    ja = json.dumps(a["tiers"], sort_keys=True, default=str, ensure_ascii=False)
    jb = json.dumps(b["tiers"], sort_keys=True, default=str, ensure_ascii=False)
    ok(ja == jb, "детерминизм: два вызова build_stock_tiers дают равные тиры")
    for ta, tb in zip(a["tiers"], b["tiers"]):
        ok([p["symbol"] for p in ta["positions"]] == [p["symbol"] for p in tb["positions"]]
           and ta["metrics"]["modules_cr"] == tb["metrics"]["modules_cr"],
           "%s: позиции и цены совпадают" % ta["tier"])


def test_no_network():
    """DOD п.7: ступени не делают сетевых вызовов — мок socket.socket /
    create_connection, падающий при попытке сети; 0 сетевых обращений."""
    if _skip_if_no_db("test_no_network"):
        return
    calls = []

    def _boom(*a, **k):
        calls.append(1)
        raise AssertionError("сетевой вызов при построении тиров запрещён")

    orig_socket, orig_cc = socket.socket, socket.create_connection
    socket.socket = _boom
    socket.create_connection = _boom
    try:
        r = fit_tiers.build_stock_tiers("eagle", preset_key="combat_pve")
        built = len(r["tiers"]) == 3
    finally:
        socket.socket, socket.create_connection = orig_socket, orig_cc
    ok(built and not calls,
       "0 сетевых обращений (мок socket не срабатывал), тиры построены")


def test_tiers_strategies_differ():
    """DOD п.5: T0/T1/T2 реально различаются стратегиями — на
    репрезентативных пресетах (combat_pve, laser_mining) цены/состав
    рейтингов различаются хотя бы между одной парой ступеней."""
    if _skip_if_no_db("test_tiers_strategies_differ"):
        return
    for sid, pk in (("python", "combat_pve"), ("python", "laser_mining")):
        r = fit_tiers.build_stock_tiers(sid, preset_key=pk)
        costs = [t["metrics"]["modules_cr"] for t in r["tiers"]]
        ratings = [tuple(sorted(str(p["rating"]) for p in t["positions"] if p["fitted"]))
                   for t in r["tiers"]]
        differ = (len(set(costs)) > 1) or (len(set(ratings)) > 1)
        ok(differ, "%s/%s: стратегии T0/T1/T2 различаются (цены=%s, "
                   "различных наборов рейтингов=%d)" % (sid, pk, costs, len(set(ratings))))


def test_allow_special_currency_true():
    """DOD п.6: при True — Merc-подбор разрешён, кредитная сумма и Merc
    Coins раздельны; budget_cr ограничивает ТОЛЬКО кредитную часть."""
    if _skip_if_no_db("test_allow_special_currency_true"):
        return
    r = fit_tiers.build_stock_tiers("python", preset_key="laser_mining",
                                    allow_special_currency=True, budget_cr=1000)
    ok(r["filters"]["allow_special_currency"] is True, "фильтр True записан")
    for t in r["tiers"]:
        m = t["metrics"]
        # бюджет 1000 CR заведомо меньше кредитной суммы → fits_budget=False
        # по КРЕДИТНОЙ части (не по «CR + Merc Coins»)
        ok(m["fits_budget"] is False and m["over_budget_cr"] == m["modules_cr"] - 1000,
           "%s: бюджет проверяется только по кредитной части (modules_cr=%d)"
           % (t["tier"], m["modules_cr"]))
        ok(m["merc_coins_positions_n"] >= 0,
           "%s: поле merc_coins_positions_n присутствует (%s)"
           % (t["tier"], m["merc_coins_positions_n"]))


def test_unknown_ship_and_mount_validation():
    if _skip_if_no_db("test_unknown_ship_and_mount_validation"):
        return
    try:
        fit_tiers.build_stock_tiers("нет_такого_корабля", preset_key="trade")
        ok(False, "неизвестный корабль → ValueError")
    except ValueError:
        ok(True, "неизвестный корабль → ValueError (честно)")
    try:
        fit_tiers.build_stock_tiers("python", preset_key="trade", preferred_mount="X")
        ok(False, "preferred_mount='X' → ValueError")
    except ValueError:
        ok(True, "preferred_mount='X' → ValueError (как в fit_engine)")
    r = fit_tiers.build_stock_tiers("python", preset_key="combat_pve", preferred_mount="F")
    ok(r["filters"]["preferred_mount"] == "F", "preferred_mount='F' принят и записан")


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        print("==", t.__name__)
        t()
    if FAILURES:
        print("FIT TIERS: FAIL — %d проверок" % len(FAILURES))
        for m in FAILURES:
            print("  -", m)
        return 1
    print("FIT TIERS: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())