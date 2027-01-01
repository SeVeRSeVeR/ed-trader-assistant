"""Тесты app/module_slot_fit.py (W3-J1): карта свойств модулей из ed.db (mode=ro),
проверка «модуль помещается в слот корабля» на РЕАЛЬНЫХ строках ship_slots и
modules knowledge/ed.db, подписи монтажа. Сеть/браузер не используются; БД
открывается только mode=ro. Запуск: python app/tests/test_module_slot_fit.py."""
from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import module_slot_fit as msf  # noqa: E402

FAILURES = []
ED_DB = ROOT / "knowledge" / "ed.db"


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def _ship_slot_ctx(ship_id, slot_name):
    """slot_context реальной строки ship_slots ed.db (mode=ro) через
    slot_context_from_ship_slot_row."""
    con = sqlite3.connect(ED_DB.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        row = con.execute(
            "SELECT ship, slot_category, slot_name, slot_class, eligible_json "
            "FROM ship_slots WHERE lower(ship)=lower(?) AND lower(slot_name)=lower(?)",
            (ship_id, slot_name)).fetchone()
    finally:
        con.close()
    assert row is not None, "нет строки ship_slots %s/%s в ed.db" % (ship_id, slot_name)
    return msf.slot_context_from_ship_slot_row(
        {"ship": row[0], "slot_category": row[1], "slot_name": row[2],
         "slot_class": row[3], "eligible_json": row[4]})


def run():
    if not ED_DB.exists():
        ok(False, "knowledge/ed.db отсутствует — тесты реальных слотов не выполнимы")
        return

    # 1. module_info_map_by_symbols: реальные мультикэннон и луч из БД.
    # Фактические символы ed.db (SELECT): Hpt_MultiCannon_Fixed_Medium (grp 'mc',
    # mount 'F', damagedist {'K': 1}), Hpt_BeamLaser_Turret_Small (grp 'bl',
    # mount 'T', damagedist {'T': 1}).
    m = msf.module_info_map_by_symbols(
        ["Hpt_MultiCannon_Fixed_Medium", "Hpt_BeamLaser_Turret_Small"])
    mc = m.get("hpt_multicannon_fixed_medium")
    bl = m.get("hpt_beamlaser_turret_small")
    ok(mc is not None and mc["mount"] == "F" and mc["grp"] == "mc"
       and mc["category"] == "hardpoint" and mc["class"] == 2
       and (mc["extra"] or {}).get("damagedist") == {"K": 1},
       "module_info_map_by_symbols: мультикэннон Hpt_MultiCannon_Fixed_Medium — "
       "mount='F', damagedist={'K':1} из extra_json ed.db")
    ok(bl is not None and bl["mount"] == "T" and bl["grp"] == "bl"
       and (bl["extra"] or {}).get("damagedist") == {"T": 1},
       "луч Hpt_BeamLaser_Turret_Small — mount='T', damagedist={'T':1} (фактические "
       "значения SELECT DISTINCT mount: F/G/T)")

    # Пакетные IN-запросы: 602 символа -> ровно 2 SELECT по <=500 символов
    # (не по запросу на каждую строку выдачи). Считаем execute обёрткой.
    big_syms = ["Hpt_MultiCannon_Fixed_Medium", "Hpt_BeamLaser_Turret_Small"] \
        + ["zz_fake_symbol_%04d" % i for i in range(600)]

    class _CountingCon:
        def __init__(self, con):
            self._con = con
            self.queries = 0

        def execute(self, *a, **kw):
            self.queries += 1
            return self._con.execute(*a, **kw)

        def close(self):
            self._con.close()

    _orig_connect = sqlite3.connect
    _counters = []

    def _counting_connect(*a, **kw):
        c = _CountingCon(_orig_connect(*a, **kw))
        _counters.append(c)
        return c

    sqlite3.connect = _counting_connect
    try:
        m2 = msf.module_info_map_by_symbols(big_syms)
    finally:
        sqlite3.connect = _orig_connect
    ok(sum(c.queries for c in _counters) == 2 and len(_counters) == 1
       and "hpt_multicannon_fixed_medium" in m2
       and "hpt_beamlaser_turret_small" in m2 and len(m2) == 2,
       "602 символа -> 1 подключение и 2 пакетных IN-запроса по <=500 символов "
       "(не по запросу на строку), реальные символы найдены")

    # Отсутствие БД — пустая карта, без падения.
    with tempfile.TemporaryDirectory(prefix="ed_msf_") as td:
        m3 = msf.module_info_map_by_symbols(["hpt_multicannon_fixed_medium"],
                                            db_path=Path(td) / "no_such.db")
    ok(m3 == {}, "при отсутствующем пути БД возвращается {} без падения")

    # 2. ship_slot_rows и slot_context_from_ship_slot_row — реальная строка adder.
    rows_adder = msf.ship_slot_rows("adder")
    ok(len(rows_adder) >= 7 and any(x["slot_name"] == "MediumHardpoint1" for x in rows_adder),
       "ship_slot_rows('adder') читает реальные строки ship_slots ed.db")

    # 3. Размер слота: оружие большего класса не встаёт; меньший/равный — встаёт.
    ctx_mh2 = _ship_slot_ctx("adder", "MediumHardpoint1")  # slot_class=2
    ok(ctx_mh2["category"] == "hardpoint" and ctx_mh2["max_class"] == 2
       and ctx_mh2["is_restricted"] is False,
       "slot_context MediumHardpoint1 adder: категория hardpoint, max_class=2")
    mi_huge = {"symbol": "Hpt_MultiCannon_Fixed_Huge", "name": "Multi-Cannon",
               "category": "hardpoint", "class": 4, "grp": "mc", "mount": "F"}
    mi_med = {"symbol": "Hpt_MultiCannon_Fixed_Medium", "name": "Multi-Cannon",
              "category": "hardpoint", "class": 2, "grp": "mc", "mount": "F"}
    mi_small = {"symbol": "Hpt_MultiCannon_Fixed_Small", "name": "Multi-Cannon",
                "category": "hardpoint", "class": 1, "grp": "mc", "mount": "F"}
    r_huge = msf.check_module_in_ship_slot(mi_huge, "adder", ctx_mh2)
    ok(r_huge["fits"] is False and "4" in r_huge["reason_ru"] and "2" in r_huge["reason_ru"],
       "мультикэннон класса 4 в слот класса 2 не FITS=False, причина с числами 4 и 2: %s"
       % r_huge["reason_ru"])
    r_med = msf.check_module_in_ship_slot(mi_med, "adder", ctx_mh2)
    ok(r_med["fits"] is True, "мультикэннон класса 2 в слот класса 2 — FITS=True")
    r_small = msf.check_module_in_ship_slot(mi_small, "adder", ctx_mh2)
    ok(r_small["fits"] is True and "больше класса" in r_small["reason_ru"],
       "мультикэннон класса 1 в слот класса 2 — помещается (меньше класса): %s"
       % r_small["reason_ru"])

    # Внутренний модуль в оружейный слот не встаёт.
    mi_pas = msf.module_info_map_by_symbols(["Int_PlanetApproachSuite"]).get("int_planetapproachsuite")
    ok(mi_pas is not None and mi_pas["category"] == "internal" and mi_pas["grp"] == "pas",
       "Int_PlanetApproachSuite из ed.db: category='internal', grp='pas'")
    r_int = msf.check_module_in_ship_slot(mi_pas, "adder", ctx_mh2)
    ok(r_int["fits"] is False, "внутренний модуль в оружейный слот MediumHardpoint1 не FITS=False")

    # slot_context=None — fits=True с пометкой «слот не задан».
    r_none = msf.check_module_in_ship_slot(mi_med, "adder", None)
    ok(r_none["fits"] is True and "слот не задан" in r_none["reason_ru"]
       and r_none["slot_kind"] is None,
       "slot_context=None -> fits=True, «слот не задан — проверка совместимости "
       "со слотом не выполнялась»")

    # 4. Restricted-слоты из БД: SELECT DISTINCT ship FROM ship_slots WHERE
    # eligible_json IS NOT NULL LIMIT 5 -> ('adder','anaconda','anacondamkii',
    # 'asp','asp_scout'). Используются реальные корпуса из ed.db.
    con = sqlite3.connect(ED_DB.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        ships_restr = [r[0] for r in con.execute(
            "SELECT DISTINCT ship FROM ship_slots WHERE eligible_json IS NOT NULL LIMIT 5")]
    finally:
        con.close()
    ok(ships_restr == ["adder", "anaconda", "anacondamkii", "asp", "asp_scout"],
       "корпуса с restricted-слотами из БД: %s" % ships_restr)

    # adder PlanetaryApproachSuite: eligible_json '{"pas": 1}'.
    ctx_pas = _ship_slot_ctx("adder", "PlanetaryApproachSuite")
    ok(ctx_pas["is_restricted"] is True and ctx_pas["allowed_categories"] == ["pas"]
       and ctx_pas["category"] == "internal",
       "restricted-слот adder PlanetaryApproachSuite: допустимы только группы ['pas']")
    r_pas = msf.check_module_in_ship_slot(mi_pas, "adder", ctx_pas)
    ok(r_pas["fits"] is True, "модуль группы pas встаёт в restricted-слот pas: %s"
       % r_pas["reason_ru"])
    mi_ghrp = {"symbol": "Int_GuardianHullReinforcement_Size1_Class2",
               "name": "Guardian Hull Reinforcement", "category": "internal",
               "class": 1, "grp": "ghrp", "mount": None}
    r_ghrp = msf.check_module_in_ship_slot(mi_ghrp, "adder", ctx_pas)
    ok(r_ghrp["fits"] is False and "pas" in r_ghrp["reason_ru"] and "ghrp" in r_ghrp["reason_ru"],
       "модуль группы ghrp НЕ встаёт в restricted-слот {'pas':1} (правило "
       "fit_engine._slot_ok): %s" % r_ghrp["reason_ru"])

    # anacondamkii Military01: '{"ghrp":1,"gmrp":1,"gsrp":1,"hr":1,"mahr":1,"mrp":1,"scb":1}'.
    ctx_mil = _ship_slot_ctx("anacondamkii", "Military01")
    mi_hr = {"symbol": "Int_HullReinforcement_Size5_Class2", "name": "Hull Reinforcement Package",
             "category": "internal", "class": 5, "grp": "hr", "mount": None}
    r_hr = msf.check_module_in_ship_slot(mi_hr, "anacondamkii", ctx_mil)
    ok(r_hr["fits"] is True, "группа hr допускается в Military01 anacondamkii: %s"
       % r_hr["reason_ru"])
    mi_cr = {"symbol": "Int_CargoRack_Size6_Class1", "name": "Cargo Rack",
             "category": "internal", "class": 6, "grp": "cr", "mount": None}
    r_cr = msf.check_module_in_ship_slot(mi_cr, "anacondamkii", ctx_mil)
    ok(r_cr["fits"] is False, "группа cr НЕ допускается в Military01 (restricted): %s"
       % r_cr["reason_ru"])
    # Тот же cargo rack в Cargo01 anacondamkii '{"cr":1,"crl":1,"ft":1}' — встаёт.
    ctx_cargo = _ship_slot_ctx("anacondamkii", "Cargo01")
    r_cr2 = msf.check_module_in_ship_slot(mi_cr, "anacondamkii", ctx_cargo)
    ok(r_cr2["fits"] is True, "cargo rack (cr) встаёт в restricted-слот Cargo01 {'cr':1,...}")

    # Недостающие поля slot_context добираются из ship_slots по ship_id+db_path.
    r_sparse = msf.check_module_in_ship_slot(
        mi_ghrp, "adder", {"slot_name": "PlanetaryApproachSuite"}, db_path=ED_DB)
    ok(r_sparse["fits"] is False and "pas" in r_sparse["reason_ru"],
       "slot_context без полей + ship_id/db_path: restricted и категория добраны из "
       "ship_slots ed.db")

    # 5. mount_label_ru — фактические коды ed.db 'F'/'G'/'T'.
    ok(msf.mount_label_ru("F") == "фиксированный"
       and msf.mount_label_ru("G") == "подвесное наведение"
       and msf.mount_label_ru("T") == "турельный"
       and msf.mount_label_ru("t") == "турельный"
       and msf.mount_label_ru("Fixed") == "фиксированный"
       and msf.mount_label_ru(None) is None and msf.mount_label_ru("") is None
       and msf.mount_label_ru("X") is None,
       "mount_label_ru: F/G/T (и регистр/полные слова) -> русские подписи; "
       "None/пусто/неизвестный код -> None")

    # 6. Категория standard (core-слот) — реальная строка adder PowerPlant.
    ctx_pp = _ship_slot_ctx("adder", "PowerPlant")
    ok(ctx_pp["category"] == "standard" and ctx_pp["is_core_slot"] is True,
       "PowerPlant adder: категория standard, is_core_slot=True")
    mi_pp = {"symbol": "PP2A", "name": "Power Plant", "category": "standard",
             "class": 2, "grp": "pp", "mount": None}
    ok(msf.check_module_in_ship_slot(mi_pp, "adder", ctx_pp)["fits"] is True
       and msf.check_module_in_ship_slot(mi_pas, "adder", ctx_pp)["fits"] is False,
       "core-модуль в standard-слот встаёт; internal-модуль в standard-слот — нет")


if __name__ == "__main__":
    try:
        run()
    finally:
        pass
    print("RESULT: %s (%d проверок провалено)" % ("OK — все тесты зелёные" if not FAILURES else "FAIL", len(FAILURES)))
    sys.exit(1 if FAILURES else 0)