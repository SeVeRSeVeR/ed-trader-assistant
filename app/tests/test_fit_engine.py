"""Тесты доработок-fit-движка по консенсусному вердикту аудита этапа 04
(instructions/2026-12-28/reports/04-fit-audit-consensus.md, Пакет FIX/GAP).

Каждый блок отвечает на свой дефект вердикта (D1/D2/D3/D7/D8/D14/D15/D17/D21/D23,
GAP-4/6/8) и ловит СТАРОЕ поведение (красный->зелёный ход описан в отчёте
instructions/2026-12-28/reports/04-implementation-A.md).

Данные — только из knowledge/ed.db (mode=ro через DataLayer) и локальных
датасетов data/coriolis/ships/*.json; synthetic-фикстуры — только для юнит-проверки
ранжирования _pick_module (паттерн synth_core в test_equipment.py).
Запуск: python app/tests/test_fit_engine.py — без сети, без записи пользовательских данных.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
_TMP = tempfile.TemporaryDirectory(prefix="ed_fit_engine_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "ud")
os.environ["ED_JOURNAL_DIR"] = str(Path(_TMP.name) / "j_empty")
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

from app import equipment_engine as ee  # noqa: E402
from app import fit_engine as fe  # noqa: E402
from app.data_layer import DataLayer  # noqa: E402

FAILURES = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def run():
    cat = DataLayer().get_equipment_catalog()
    mods = cat["modules"]
    ships = {s["id"]: s for s in cat["ships"]}

    # === FIX-3 (D3): дедупликация каталога не выбирает преинженерный/CG-вариант ===
    # Красный на старом коде: tie-breaker (cost, -len(name)) при равной цене 9700
    # оставлял КОРОТКОЕ имя 'Abr Blast (LR)' (preEngineered, CG-награда) вместо
    # базового 'Abrasion Blaster' (F1-r1 MAJOR-3, probe на 14 корпусах).
    ab = [m for m in mods if m["symbol"].lower() == "hpt_mining_abrblstr_fixed_small"]
    ok(len(ab) == 1 and ab[0]["name"] == "Abrasion Blaster" and not ab[0]["preengineered"],
       "FIX-3: каталог для Hpt_Mining_Abrblstr_Fixed_Small отдаёт базовый 'Abrasion Blaster' "
       "(не 'Abr Blast (LR)')")
    ax = [m for m in mods if m["symbol"].lower() == "hpt_atmulticannon_gimbal_large"]
    ok(len(ax) == 1 and ax[0]["name"] == "Enhanced AX Multi-Cannon",
       "FIX-3: AX Multi-Cannon gimbal_large — базовое имя, не 'AX MC (OC, Auto-Load)'")
    f_core_py = fe.build_fit("core_mining", ships["python"], mods)
    abl1 = next(p for p in f_core_py["positions"] if p["key"] == "abl1")
    ok(abl1["fitted"] and abl1["module"]["name"] == "Abrasion Blaster",
       "FIX-3: фит core_mining (Python) ставит abl1 = 'Abrasion Blaster' из ed.db")

    # === FIX-12 (D17): плейсхолдер 'Unrecognised Weapon' (grp 'mh') не в каталоге ===
    # Красный на старом коде: запись cost=10 проходила фильтр и попадала в eq_module_combo.
    ph = [m for m in mods if m["grp"] == "mh" or str(m["name"]).strip().lower().startswith("unrecognised")]
    ok(not ph, "FIX-12: в каталоге нет плейсхолдеров 'Unrecognised%' / grp 'mh'")

    # === FIX-6 (D7): каталог несёт поля живучести + разобранный extra_json ===
    # Красный на старом коде: SELECT без damage/rng/falloff/integrity, extra_json не разбирался.
    need_keys = {"damage", "rng", "falloff", "integrity", "extra", "preengineered"}
    ok(all(need_keys <= set(m.keys()) for m in mods),
       "FIX-6: каждая запись каталога несёт damage/rng/falloff/integrity/extra/preengineered")
    mc2e = [m for m in mods if m["grp"] == "mc" and m["cls"] == 2 and m["rating"] == "E" and m["mount"] == "F"]
    ok(mc2e and mc2e[0]["damage"] == 2.19 and mc2e[0]["integrity"] == 51
       and mc2e[0]["extra"].get("damagedist") == {"K": 1}
       and mc2e[0]["extra"].get("fireint") == 0.14 and mc2e[0]["extra"].get("thermload") == 0.18,
       "FIX-6: Multi-Cannon 2E — damage 2.19, integrity 51, damagedist {K:1}, fireint 0.14, thermload 0.18 (ed.db)")
    bl1e = [m for m in mods if m["grp"] == "bl" and m["cls"] == 1 and m["rating"] == "E" and m["mount"] == "F"]
    ok(bl1e and bl1e[0]["damage"] is not None and "damagedist" in bl1e[0]["extra"],
       "FIX-6: Beam Laser 1E — damage и damagedist несутся в каталоге")

    # === GAP-4/GAP-8 (данные-часть): fuel_tank_t в ships; FSD-поля в core-каталоге ===
    ok(ships["hauler"]["fuel_tank_t"] == 4.0 and ships["type_11_prospector"]["fuel_tank_t"] > 0,
       "GAP-8: ships[].fuel_tank_t доставлен (Hauler 4.0 т; Type-11 > 0)")
    fsd_rec = cat["core_by_symbol"].get("int_hyperdrive_size2_class1")
    ok(fsd_rec is not None and all(k in fsd_rec["extra"] for k in ("fuelmul", "fuelpower", "maxfuel", "optmass"))
       and fsd_rec["extra"]["fuelmul"] > 0 and fsd_rec["extra"]["optmass"] > 0,
       "GAP-4: FSD-поля fuelmul/fuelpower/maxfuel/optmass несутся в core_by_symbol (интеграцию UI делает 04-B)")

    # === FIX-1 (D1): restricted-слоты (military) не отдаются гражданским модулям ===
    # Красный на старом коде: каталог читал только ships.optional_slots_json —
    # cargo-филлер ставил Cargo Rack в Military01 (Eagle/Gunship/Anaconda; ГЧ верификация п.2).
    sm_eagle = ships["eagle"].get("slot_meta")
    ok(sm_eagle is not None and any(s["eligible"] and "cr" not in s["eligible"]
                                    for s in sm_eagle["internal"]),
       "FIX-1: у Eagle slot_meta.internal содержит restricted-слот без 'cr' в eligible (Military01)")
    for sid in ("eagle", "federal_gunship", "anaconda", "imperial_cutter"):
        res = fe.build_fit("trade", ships[sid], mods, fill_cargo=True)
        crs = [p for p in res["positions"] if p["fitted"] and p["grp"] == "cr"]
        in_mil = [p for p in crs if p["slot_name"] == "Military"]
        ok(crs and not in_mil,
           "FIX-1: trade/%s — %d Cargo Rack, НИ ОДНОГО в military-слотах" % (sid, len(crs)))
        ok(any("ограниченных слот" in n for n in res["notes"]),
           "FIX-1: trade/%s — заметка о пустых restricted-слотах в fit.notes" % sid)

    # === FIX-2 (D2): Type-11 Prospector — зарезервированные Mining-HP ===
    # Красный на старом коде: combat_pve ставил Multi-Cannon/Beam Laser в наименьшие
    # свободные слоты ВКЛЮЧАЯ зарезервированные mining-слоты (F1-r1 MAJOR-2).
    sm11 = ships["type_11_prospector"].get("slot_meta")
    ok(sm11 is not None
       and [i for i, s in enumerate(sm11["hardpoints"]) if s["name"] == "Mining"] == [0, 1, 2, 4]
       and all(set(s["eligible"] or ()) >= {"abl", "ml", "scl", "sdm"} for s in sm11["hardpoints"] if s["name"] == "Mining"),
       "FIX-2: Type-11 slot_meta — Mining-HP на idx 0,1,2,4 с eligible {abl,ml,scl,sdm,...} (coriolis type_11_prospector.json)")
    res11 = fe.build_fit("combat_pve", ships["type_11_prospector"], mods)
    hp11 = [p for p in res11["positions"] if p["kind"] == "hardpoint" and p["fitted"]]
    ok(hp11 and all(p["slot_name"] != "Mining" for p in hp11),
       "FIX-2: combat_pve на Type-11 — оружие НЕ встаёт в зарезервированные Mining-слоты (%d орудий в обычных слотах)" % len(hp11))
    ok(any("Mining" in n and "ограниченных слот" in n for n in res11["notes"]),
       "FIX-2: Type-11 combat — заметка о пустых restricted-слотах (в т.ч. Mining)")
    res11c = fe.build_fit("core_mining", ships["type_11_prospector"], mods)
    scl11 = next(p for p in res11c["positions"] if p["key"] == "scl1")
    ok(scl11["fitted"] and scl11["slot_name"] == "Mining",
       "FIX-2: core_mining на Type-11 — Seismic (eligible-группа scl) СТАВИТСЯ в Mining-слот (позитивный кейс)")

    # === FIX-7 (D8): combat_pve заполняет ВСЕ хардпоинты корабля ===
    # Красный на старом коде: ровно 3 оружейные позиции на любой корпус
    # (Cutter 3/7, Python 3/5 — ГЧ верификация п.1, подтверждено лично).
    for sid, n_hp in (("imperial_cutter", 7), ("python", 5), ("fer_de_lance", 5), ("eagle", 3)):
        res = fe.build_fit("combat_pve", ships[sid], mods)
        hp = [p for p in res["positions"] if p["kind"] == "hardpoint"]
        fitted = [p for p in hp if p["fitted"]]
        cls_ok = all(int(p["module"]["cls"]) <= p["slot_size"] for p in fitted)
        grps = {p["grp"] for p in fitted}
        ok(len(fitted) == n_hp and cls_ok,
           "FIX-7: combat_pve/%s — занято %d из %d HP, cls<=slot соблюдено" % (sid, len(fitted), n_hp))
        if n_hp >= 5:
            ok(grps == {"mc", "bl"},
               "FIX-7: combat_pve/%s — смешение ролей (mc+bl), не один grp" % sid)
    res_cut = fe.build_fit("combat_pve", ships["imperial_cutter"], mods)
    cut_f = [p for p in res_cut["positions"] if p["kind"] == "hardpoint" and p["fitted"]]
    ok(any(p["key"].startswith("wfill") for p in cut_f)
       and all(p["module"]["mount"] == "F" for p in cut_f),
       "FIX-7: Cutter — добивка wfill_* есть, все орудия Fixed (монтаж из pref_mount)")

    # === FIX-10 (D14): однозначное имя поля массы fit-модулей ===
    # Красный на старом коде: топ-level ключ mass_total_t с семантикой fit-модулей
    # коллидировал с power_stats.mass_total_t (hull+core+fit).
    res_py = fe.build_fit("combat_pve", ships["python"], mods,
                          core_modules=cat["core_modules"], core_by_symbol=cat["core_by_symbol"])
    ok("mass_fit_modules_t" in res_py and "mass_total_t" not in res_py
       and res_py["mass_fit_modules_t"] == round(sum(p["mass"] for p in res_py["positions"] if p["fitted"]), 2),
       "FIX-10: mass_fit_modules_t == сумма масс fitted-позиций; временный алиас mass_total_t удалён 04-B (§4.1 отчёта 04-A)")
    ps = res_py["power_stats"]
    ok(ps is not None and ps["mass_total_t"] > res_py["mass_fit_modules_t"],
       "FIX-10: power_stats.mass_total_t (hull+core+fit) > массы одних fit-модулей — семантики разведены")

    # === FIX-11 (D15): шкалы рейтингов дополнены H и Z ===
    # Красный на старом коде: H/Z absent -> default 9 для Guardian-модулей (rat=H).
    ok(fe._RATING_ORDER.get("H") == 8 and fe._RATING_ORDER.get("Z") == 9
       and fe._RATING_ORDER.get("I") == 0 and fe._RATING_ORDER.get("A") == 1
       and fe._RATING_ORDER.get("G") == 7 and fe._RATING_ORDER.get("X", 9) == 9,
       "FIX-11: fit_engine._RATING_ORDER — I=0, A..E=1..5, F=6, G=7, H=8, Z=9; неизвестный -> 9")
    ok(ee._RATING_RANK.get("H") == 8 and ee._RATING_RANK.get("Z") == 9
       and ee._RATING_RANK.get("I") == 0,
       "FIX-11: equipment_engine._RATING_RANK — H/Z добавлены, I=0 сохранён")
    order_vals = [fe._RATING_ORDER[r] for r in ("I", "A", "B", "C", "D", "E", "F", "G", "H", "Z")]
    ok(order_vals == sorted(order_vals), "FIX-11: шкала монотонна I < A..E < F < G < H < Z")

    # === FIX-16 (D21): комментарий CORE_SLOT_ORDER согласован с кортежем ===
    src = (ROOT / "app" / "fit_engine.py").read_text(encoding="utf-8")
    idx = src.index("CORE_SLOT_ORDER = (")
    comment = src[max(0, idx - 900):idx]
    ok(len(fe.CORE_SLOT_ORDER) == 6 and "топливный бак" in comment and "power=None" in comment,
       "FIX-16: комментарий объясняет 6 групп CORE_SLOT_ORDER и исключение fueltank (power=None, массы нет в источнике)")

    # === FIX-17 (D23): enforcement монтажа «Fixed» + оговорка о размере слота ===
    # Красный на старом коде: _rank штрафовал только Turret — Gimbal мог победить
    # по цене/порядку при обещании «Fixed» в label.
    syn_bl = [
        {"name": "Beam Laser", "cls": 1, "rating": "E", "mount": "G", "cost": 100, "grp": "bl", "symbol": "SYN_G"},
        {"name": "Beam Laser", "cls": 1, "rating": "E", "mount": "F", "cost": 200, "grp": "bl", "symbol": "SYN_F"},
    ]
    spec_f = {"kind": "hardpoint", "grp": "bl", "min_mod_cls": 1, "max_mod_cls": 2,
              "pref_mod_cls": 1, "pref_slot_size": None, "rating_pref": "C", "pref_mount": "F"}
    ok(fe._pick_module(syn_bl, spec_f, 2)["mount"] == "F",
       "FIX-17: synthetic — при pref_mount='F' Fixed (200 CR) побеждает более дешёвый Gimbal (100 CR)")
    spec_nof = {**spec_f, "pref_mount": None}
    ok(fe._pick_module(syn_bl, spec_nof, 2)["mount"] == "G",
       "FIX-17: synthetic — без pref_mount выбор по цене (Gimbal дешевле) — штрафуется только обещанный монтаж")
    res_py2 = fe.build_fit("combat_pve", ships["python"], mods)
    bl_py = next(p for p in res_py2["positions"] if p["key"] == "bl1")
    ok(bl_py["fitted"] and bl_py["module"]["mount"] == "F",
       "FIX-17: реальные данные (Python) — bl1 (label «Fixed») выбран с mount=F из ed.db")
    ok(any("Класс орудия" in n for n in res_py2["notes"]),
       "FIX-17: Python — bl1 кл.1 в слоте разм.3 получил явную заметку о несоразмерности класса и слота")

    # === GAP-6: боевые опции ch/hs/scb — default_on=False, явный kind ===
    # (po — Point Defence ОТЛОЖЕН: тип слота [не проверено], вердикт §6.18.)
    items = {sp["key"]: sp for sp in fe.PRESETS["combat_pve"]["items"]}
    ok(all(k in items for k in ("ch1", "hs1", "scb1"))
       and all(not items[k]["default_on"] for k in ("ch1", "hs1", "scb1"))
       and items["ch1"]["kind"] == "utility" and items["hs1"]["kind"] == "utility"
       and items["scb1"]["kind"] == "internal" and "po" not in items,
       "GAP-6: ch1/hs1/scb1 в combat_pve — default_on=False, kind явный (utility/utility/internal); po НЕ реализован (отложен)")
    res_def = fe.build_fit("combat_pve", ships["python"], mods)
    ok(not any(p["key"] in ("ch1", "hs1", "scb1") for p in res_def["positions"]),
       "GAP-6: по умолчанию (include_keys=None) опции ch/hs/scb в фит НЕ попадают")
    keys_all = {"sg1", "hr1", "mc1", "mc2", "bl1", "kw1", "sb1", "ch1", "hs1", "scb1"}
    res_opt = fe.build_fit("combat_pve", ships["python"], mods, include_keys=keys_all)
    fitted_opt = {p["key"]: p for p in res_opt["positions"] if p["fitted"]}
    ok(all(k in fitted_opt for k in ("ch1", "hs1", "scb1")),
       "GAP-6: при включении галочек ch1/hs1 (utility, у Python 4 utility-слота) и scb1 (internal) ставятся")
    ok(fitted_opt.get("ch1", {}).get("kind") == "utility"
       and str(fitted_opt.get("ch1", {}).get("slot_label", "")).startswith("Utility")
       and fitted_opt.get("hs1", {}).get("kind") == "utility"
       and fitted_opt.get("scb1", {}).get("kind") == "internal",
       "GAP-6: ch1/hs1 заняли Utility-слоты, scb1 — внутренний (kind явный, правило D22)")

    # === Регрессионная гарантия: прежние контракты пресетов не сломаны ===
    f_hauler = fe.build_fit("laser_mining", ships["hauler"], mods)
    ml2 = next(p for p in f_hauler["positions"] if p["key"] == "ml2")
    ok(not ml2["fitted"], "регрессия: Hauler laser — второй лазер честно не влезает в единственный HP")
    for pk in fe.PRESETS:
        f = fe.build_fit(pk, ships["python"], mods)
        labels = [p["slot_label"] for p in f["positions"] if p["fitted"]]
        ok(len(labels) == len(set(labels)) and f["unplaced_count"] == 0,
           "регрессия: Python/%s — слоты не дублируются, unplaced_count=0" % pk)

    # === FIX-18a–d (D24–D27, 04-B): тексты пресетов/заметок ===
    lm = {sp["key"]: sp for sp in fe.PRESETS["laser_mining"]["items"]}
    cm = {sp["key"]: sp for sp in fe.PRESETS["core_mining"]["items"]}
    ex = {sp["key"]: sp for sp in fe.PRESETS["exploration"]["items"]}
    ok("4 бункеров" in lm["rf1"]["why"] and "отсечён" in lm["rf1"]["why"] and "4A" in lm["rf1"]["why"]
       and "отсечён" in cm["rf1"]["why"],
       "FIX-18a: Refinery why объясняет выбор 2C/4 бункера и отсечение класса 4 (4A — 10 бункеров)")
    ok("максимум 1 активный лимпет" in lm["cc1"]["why"] and "максимум 1 активный лимпет" in cm["cc1"]["why"],
       "FIX-18b: Collector why поясняет исключение класса 1 (max 1 лимпет, extra_json.maximum)")
    ok("ремонтные лимпеты не нужно" not in ex["am1"]["why"] and "rpl" in ex["am1"]["why"],
       "FIX-18c: AFMU why переформулирован (сбивчивая фраза убрана, альтернатива rpl названа)")
    res_cm_h = fe.build_fit("core_mining", ships["hauler"], mods)
    note_names = [n for n in res_cm_h["notes"] if "Hardpoint размера 2" in n]
    ok(note_names and "Cobra Mk V" in note_names[0] and "Asp Explorer" in note_names[0]
       and "Cobra Mk III/V" not in note_names[0],
       "FIX-18d: заметка core_mining перечисляет корпуса официальными именами из ships ed.db")

    # === P2 (вердикт 05 §6.4 п.2): self_label_safe (app/fit_engine.py:466,
    # используется :396) — сигнатура НЕ меняется (артефакт `mw: float`
    # зафиксирован кейсом (г), иначе сломается вызов :396) ===
    p_full = {"module": {"name": "Beam Laser"}, "cls": "MediumBeam",
              "rating": "F"}
    ok(fe.self_label_safe(p_full, 0.5) == "Beam Laser [MediumBeam F]",
       "P2 self_label_safe (а): полный p -> 'Beam Laser [MediumBeam F]'")
    p_no_name = {"module": {}, "label": "Beam Laser 2", "cls": "MediumBeam",
                 "rating": "F"}
    p_no_module = {"label": "Beam Laser 3", "cls": "MediumBeam",
                   "rating": "F"}
    ok(fe.self_label_safe(p_no_name, 0.5) == "Beam Laser 2 [MediumBeam F]",
       "P2 self_label_safe (б): без module.name -> fallback на p['label']")
    ok(fe.self_label_safe(p_no_module, 0.5) == "Beam Laser 3 [MediumBeam F]",
       "P2 self_label_safe (б): без module вовсе -> тот же fallback на label")
    p_bare = {"cls": "SmallBeam", "rating": "I"}
    ok(fe.self_label_safe(p_bare, 0.25) == "модуль [SmallBeam I]",
       "P2 self_label_safe (в): без module/label -> 'модуль [cls rating]'")
    labels = {fe.self_label_safe(p_full, mw) for mw in (0.0, 12.5, -1.0)}
    ok(len(labels) == 1 and labels == {"Beam Laser [MediumBeam F]"},
       "P2 self_label_safe (г): mw — любое значение, на результат не влияет "
       "(сигнатура (p: dict, mw: float) сохранена)")


    # === W1-J4 (DOD §4.4 п.1): preferred_mount, отмена двойного штрафа туретам ===
    # Красный на старом коде: TypeError (нет параметра preferred_mount) + турель
    # с рейтингом 'F' проигрывала Fixed дважды (буква F/G как «хуже E» + blanket-штраф mount=='T').
    syn_wc = [
        {"name": "Multi-Cannon", "cls": 2, "rating": "E", "mount": "F", "cost": 38000, "grp": "mc", "symbol": "SYN_MC_F"},
        {"name": "Multi-Cannon", "cls": 2, "rating": "F", "mount": "G", "cost": 57000, "grp": "mc", "symbol": "SYN_MC_G"},
        {"name": "Multi-Cannon", "cls": 2, "rating": "F", "mount": "T", "cost": 1292800, "grp": "mc", "symbol": "SYN_MC_T"},
    ]
    spec_c = {"kind": "hardpoint", "grp": "mc", "min_mod_cls": 1, "max_mod_cls": 2,
              "pref_mod_cls": 2, "pref_slot_size": None, "rating_pref": "C", "pref_mount": None}
    ok(fe._pick_module(syn_wc, spec_c, 2, preferred_mount="T")["symbol"] == "SYN_MC_T",
       "W1-J4: preferred_mount='T' — при наличии варианта в каталоге выбран Turret (даже в 34x дороже)")
    ok(fe._pick_module(syn_wc, spec_c, 2, preferred_mount="G")["symbol"] == "SYN_MC_G",
       "W1-J4: preferred_mount='G' — выбран Gimbal")
    ok(fe._pick_module(syn_wc, spec_c, 2, preferred_mount="F")["symbol"] == "SYN_MC_F",
       "W1-J4: preferred_mount='F' — выбран Fixed")
    # Факты ed.db (mode=ro): Multi-Cannon кл.2 Fixed 'E'/38000, Gimbal 'F'/57000, Turret 'F'/1292800
    mc2_db = [(m["mount"], m["rating"], m["cost"]) for m in mods
              if m["symbol"].lower() in ("hpt_multicannon_fixed_medium", "hpt_multicannon_gimbal_medium",
                                         "hpt_multicannon_turret_medium")]
    ok(sorted(mc2_db) == sorted([("F", "E", 38000), ("G", "F", 57000), ("T", "F", 1292800)]),
       "W1-J4: ed.db — Multi-Cannon кл.2: Fixed E/38000, Gimbal F/57000, Turret F/1292800 (таблица в отчёте)")
    # Двойной штраф снят: у турели рейтинг 'F' — вариант монтажа, не «хуже E»
    syn_dp = [
        {"name": "Multi-Cannon", "cls": 2, "rating": "E", "mount": "F", "cost": 200, "grp": "mc", "symbol": "SYN_DP_F"},
        {"name": "Multi-Cannon", "cls": 2, "rating": "F", "mount": "T", "cost": 100, "grp": "mc", "symbol": "SYN_DP_T"},
    ]
    ok(fe._pick_module(syn_dp, spec_c, 2)["symbol"] == "SYN_DP_T",
       "W1-J4: рейтинг 'F' у оружия с монтажом T не трактуется как «хуже E» (двойного штрафа нет) — "
       "при равных допущениях решает цена")
    # Шкала A–E внутренних модулей не сломана: без монтажа буква F остаётся ниже E
    syn_int = [
        {"name": "Power Distributor", "cls": 3, "rating": "E", "mount": "", "cost": 50, "grp": "pd", "symbol": "SYN_INT_E"},
        {"name": "Power Distributor", "cls": 3, "rating": "F", "mount": "", "cost": 10, "grp": "pd", "symbol": "SYN_INT_F"},
    ]
    spec_int = {"kind": "internal", "grp": "pd", "min_mod_cls": 1, "max_mod_cls": 3,
                "pref_mod_cls": 3, "pref_slot_size": None, "rating_pref": "D"}
    ok(fe._pick_module(syn_int, spec_int, 3)["symbol"] == "SYN_INT_E",
       "W1-J4: внутренний модуль без монтажа — буква F по-прежнему ниже E (шкала A–E не сломана)")
    # Fallback: желаемый монтаж отсутствует — позиция не ломается, ставится лучший доступный
    syn_nf = [c for c in syn_wc if c["mount"] != "T"]
    ok(fe._pick_module(syn_nf, spec_c, 2, preferred_mount="T")["symbol"] == "SYN_MC_F",
       "W1-J4: варианта T в наборе нет — честный fallback на доступный монтаж (Fixed дешевле)")

    # === W1-J4 (DOD п.1): build_fit(preferred_mount=...) на реальных данных ed.db ===
    res_t = fe.build_fit("combat_pve", ships["python"], mods, preferred_mount="T")
    hp_t = [p for p in res_t["positions"] if p["kind"] == "hardpoint" and p["fitted"]]
    ok(hp_t and all(str(p["module"].get("mount") or "") == "T" for p in hp_t),
       "W1-J4: build_fit(combat_pve, Python, preferred_mount='T') — все %d орудий Turret (Python HP [3,3,3,2,2], "
       "турельные варианты MC/BL есть для кл.1–3)" % len(hp_t))
    res_g = fe.build_fit("combat_pve", ships["python"], mods, preferred_mount="G")
    hp_g = [p for p in res_g["positions"] if p["kind"] == "hardpoint" and p["fitted"]]
    ok(hp_g and all(str(p["module"].get("mount") or "") == "G" for p in hp_g),
       "W1-J4: preferred_mount='G' — все орудия Gimbal")
    res_any = fe.build_fit("combat_pve", ships["python"], mods, preferred_mount="any")
    ok([p["symbol"] for p in res_any["positions"]] == [p["symbol"] for p in res_py2["positions"]],
       "W1-J4: preferred_mount='any' эквивалентен по умолчанию (обратная совместимость)")
    try:
        fe.build_fit("combat_pve", ships["python"], mods, preferred_mount="X")
        ok(False, "W1-J4: недопустимый preferred_mount='X' — ValueError")
    except ValueError:
        ok(True, "W1-J4: недопустимый preferred_mount='X' — ValueError")
    # Cutter имеет HP размера 4, а у стандартного оружия турелей кл.4 нет — честный fallback + заметка
    res_ct = fe.build_fit("combat_pve", ships["imperial_cutter"], mods, preferred_mount="T")
    hp_ct = [p for p in res_ct["positions"] if p["kind"] == "hardpoint" and p["fitted"]]
    ok(any(str(p["module"].get("mount") or "") != "T" for p in hp_ct)
       and any("preferred_mount" in n or "Турель" in n or "турел" in n.lower() for n in res_ct["notes"]),
       "W1-J4: Cutter preferred_mount='T' — слот кл.4 без турельного варианта занят честно + заметка-оговорка")

    # === W1-J4 (DOD п.2): плейсхолдеры исключаются из кандидатов ===
    syn_ph = [
        {"name": "Unrecognised Weapon", "cls": 2, "rating": "A", "mount": "", "cost": 1, "grp": "mc", "symbol": "Hpt_Missing_Hardpoint"},
        {"name": "Unrecognised Utility", "cls": 0, "rating": "I", "mount": "", "cost": 1, "grp": "mh", "symbol": "Hpt_Missing_Utility"},
        {"name": "Z Placeholder", "cls": 2, "rating": "Z", "mount": "", "cost": 1, "grp": "mc", "symbol": "SYN_Z_RATING"},
        {"name": "Multi-Cannon", "cls": 2, "rating": "E", "mount": "F", "cost": 38000, "grp": "mc", "symbol": "SYN_PH_F"},
    ]
    spec_ph = {**spec_c, "rating_pref": "A"}
    ok(fe._pick_module(syn_ph, spec_ph, 2)["symbol"] == "SYN_PH_F",
       "W1-J4: плейсхолдеры (Hpt_Missing_*/'Unrecognised%'/rating 'Z') исключены из кандидатов _pick_module "
       "(даже при самом выигрышном рейтинге и цене)")
    ok(all("_missing_" not in str(p["symbol"] or "").lower() and str(p["rating"] or "") != "Z"
           for p in res_py2["positions"] if p["fitted"]),
       "W1-J4: реальный фит Python — ни одной fitted-позиции с плейсхолдером/rating Z")

    # === W1-J4 (DOD п.2): сводка типов урона и монотипность ===
    ds_py = res_py2.get("damage_summary")
    ok(ds_py is not None and ds_py["single_damage_type_warning"] is False
       and float(ds_py["per_type"].get("T") or 0) > 0 and float(ds_py["per_type"].get("K") or 0) > 0,
       "W1-J4: combat_pve (Multi-Cannon K + Beam Laser T) — смешанные типы, флаг монотипности False")
    fe.PRESETS["_w1j4_mono"] = {
        "title": "тест моно-типа (W1-J4)", "fill_cargo_default": False, "basis": "тест",
        "items": [{"key": "w1", "label": "Multi-Cannon (тест)", "kind": "hardpoint", "grp": "mc",
                   "min_mod_cls": 1, "max_mod_cls": 2, "pref_mod_cls": 2, "pref_slot_size": None,
                   "rating_pref": "E", "default_on": True, "why": "тест"}],
    }
    try:
        res_mono = fe.build_fit("_w1j4_mono", ships["python"], mods)
        ds_mono = res_mono.get("damage_summary")
        ok(ds_mono is not None and ds_mono["single_damage_type_warning"] is True
           and ds_mono["single_damage_type"] == "K"
           and any("Урон только одного типа" in w for w in res_mono.get("warnings", [])),
           "W1-J4: однотипный набор (только K) — single_damage_type_warning=True + текст в warnings")
    finally:
        fe.PRESETS.pop("_w1j4_mono", None)
    # Шахтёрский фит: добывающие группы не портят боевую сводку (fit_damage_base skipped)
    res_mine = fe.build_fit("laser_mining", ships["python"], mods)
    ds_mine = res_mine.get("damage_summary")
    ok(ds_mine is not None and ds_mine["single_damage_type_warning"] is False
       and ds_mine["weapons_count"] == 0,
       "W1-J4: laser_mining — шахтёрские инструменты исключены из боевой сводки, флаг монотипности False")
    # prefer_damage_diversity: параметр не ломает подбор по умолчанию и даёт предпочтение 2-му типу
    res_div = fe.build_fit("combat_pve", ships["python"], mods, prefer_damage_diversity=True)
    ok([p["symbol"] for p in res_div["positions"]] == [p["symbol"] for p in res_py2["positions"]],
       "W1-J4: prefer_damage_diversity=True на combat_pve (уже K+T) — позиции те же, регрессии нет")
    syn_div = [
        {"name": "W-X", "cls": 1, "rating": "E", "mount": "F", "cost": 100, "grp": "wx", "symbol": "SYN_DIV_K1",
         "extra": {"damagedist": {"K": 1}}},
        {"name": "W-X", "cls": 1, "rating": "E", "mount": "F", "cost": 90, "grp": "wx", "symbol": "SYN_DIV_K2",
         "extra": {"damagedist": {"K": 1}}},
        {"name": "W-X", "cls": 1, "rating": "E", "mount": "F", "cost": 95, "grp": "wx", "symbol": "SYN_DIV_T",
         "extra": {"damagedist": {"T": 1}}},
    ]
    spec_div = {"kind": "hardpoint", "grp": "wx", "min_mod_cls": 1, "max_mod_cls": 1,
                "pref_mod_cls": 1, "pref_slot_size": None, "rating_pref": "E", "pref_mount": None}
    ok(fe._pick_module(syn_div, spec_div, 1)["symbol"] == "SYN_DIV_K2",
       "W1-J4: без предпочтения разнообразия — выбор по цене (самый дешёвый K)")
    ok(fe._pick_module(syn_div, spec_div, 1, avoid_damage_types={"K"})["symbol"] == "SYN_DIV_T",
       "W1-J4: при уже выбранном типе K отдаётся предпочтение каналу второго типа (T, чуть дороже)")
    # Fallback монтажа по символу (mount пуст в БД у части hardpoint-записей — 38 из 229)
    ok(fe._module_mount({"symbol": "Hpt_CausticSinkLauncher_Turret_Tiny", "mount": ""}) == "T"
       and fe._module_mount({"symbol": "Hpt_ShieldBooster_Size0_Class1", "mount": ""}) is None
       and fe._module_mount({"symbol": "Hpt_BeamLaser_Fixed_Small", "mount": "F"}) == "F",
       "W1-J4: _module_mount — поле mount приоритетно, fallback по токенам символа (_Turret_/_Fixed_), "
       "иначе None (заполненность mount в ed.db: 191 из 1019)")


if __name__ == "__main__":
    try:
        run()
    finally:
        try:
            _TMP.cleanup()
        except OSError:
            pass
    print("RESULT: %s (%d провалов)" % ("OK — все тесты зелёные" if not FAILURES else "FAIL", len(FAILURES)))
    sys.exit(1 if FAILURES else 0)