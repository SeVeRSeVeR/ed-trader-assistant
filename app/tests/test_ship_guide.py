"""Тесты справки кораблей под метод заработка (источниковые списки, слоты, цены, ранги Navy).

Запуск: python app/tests/test_ship_guide.py — без сети, без записи пользовательских данных.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
_TMP = tempfile.TemporaryDirectory(prefix="ed_ship_guide_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "ud")
os.environ["ED_JOURNAL_DIR"] = str(Path(_TMP.name) / "j_empty")
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

from app import ship_guide as sg  # noqa: E402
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
    ships = cat["ships"]
    ship_ids = {s["id"] for s in ships}
    ship_by_id = {s["id"]: s for s in ships}
    ok(len(ships) == 49 and len(ship_ids) == 49, "в локальном каталоге ровно 49 уникальных корпусов")

    # Все ID в списках источников существуют в ships — ни одного пропущенного имени из-за орфографии
    for pk, ids in sg.WIKI_IDS_BY_PRESET.items():
        miss = [i for i in ids if i not in ship_ids]
        ok(not miss and len(ids) == len(set(ids)),
           "пресет %s: все %d ID вики-списка найдены в ships (без дублей)" % (pk, len(ids)))
    for pk, ids in sg.GUIDE_IDS_BY_PRESET.items():
        miss = [i for i in ids if i not in ship_ids]
        ok(not miss, "пресет %s: все ID из списков гайда найдены в ships" % pk)

    # Все 7 rank-lock ID существуют в БД
    rl_miss = [k for k in sg.RANK_LOCKS if k not in ship_ids]
    ok(len(sg.RANK_LOCKS) == 7 and not rl_miss,
       "все 7 военно-ранговых ограничений привязаны к реальным ship_id в ed.db")

    results = {pk: sg.evaluate_ships_for_preset(
        pk, ships, cat["modules"], cat["core_modules"], cat["core_by_symbol"],
        pp_rating="A", player_ship_name="Hauler") for pk in sg.WIKI_IDS_BY_PRESET}
    for pk, rows in results.items():
        ok(len(rows) == 49 and all("score" not in r for r in rows),
           "пресет %s: справка по 49 корпусам БЕЗ выдуманного псевдобалла score" % pk)

    # laser_mining: лестница вики+гайд осмысленная, Hauler помечен источником гайда, но с честным маленьким трюмом
    lm = results["laser_mining"]
    lm_rec = sg.filter_guide_rows(lm, only_recommended=True)
    ok(15 <= len(lm_rec) <= 20 and all(r["recommended"] for r in lm_rec)
       and all(r["group_rank"] == 0 for r in lm_rec),
       "laser_mining: по умолчанию показываются рекомендованные источниками (без «вне списков»), сгруппированные в начало")
    h_lm = next(r for r in lm if r["ship_id"] == "hauler")
    py_lm = next(r for r in lm if r["ship_id"] == "python")
    asp_lm = next(r for r in lm if r["ship_id"] == "asp")
    ok(h_lm["recommended"] and h_lm["in_guide"] and h_lm["cargo_t"] < 20
       and py_lm["source_label"] == "Вики + гайд" and asp_lm["in_guide"] and asp_lm["cargo_t"] > 80,
       "laser_mining: Hauler видит малый реальный трюм (%d т) при гайд-стартe, Python и Asp — рекомендованы и вместительны" % h_lm["cargo_t"])
    # Цены корпусов и комплекта совпадают с ed.db и связаны формулой bundle = hull + modules
    ok(all(r["bundle_cost_cr"] == r["hull_cost_cr"] + r["modules_cost_cr"]
           and r["hull_cost_cr"] == ship_by_id[r["ship_id"]]["retail_cost_cr"] for r in lm),
       "стоимость комплекта в точности равна hull(retail_cost_cr) + modules_cost_cr — без выдуманных цен")

    # core_mining: жёсткий слот HP>=2 — Hauler и Sidewinder «Не подходит по слотам», Adder с HP 2 влезает
    cm = results["core_mining"]
    h_cm = next(r for r in cm if r["ship_id"] == "hauler")
    sw_cm = next(r for r in cm if r["ship_id"] == "sidewinder")
    ad_cm = next(r for r in cm if r["ship_id"] == "adder")
    cm_rec = sg.filter_guide_rows(cm, only_recommended=True)
    ok(h_cm["crit_failed"] and h_cm["source_label"] == "Не подходит по слотам" and h_cm["group_rank"] == 2
       and sw_cm["crit_failed"] and ad_cm["fit_ok"] and ad_cm["recommended"]
       and all(not r["crit_failed"] for r in cm_rec),
       "core_mining: Hauler/Sidewinder без HP>=2 отсекаются как «Не подходит по слотам», Adder с HP2 проходит и в рекомендованных")
    # Когда пользователь снимает галочку «только рекомендованные», эти корпуса всё равно видны и явно помечены в конце
    cm_all = sg.filter_guide_rows(cm, only_recommended=False)
    ok(cm_all[-1]["crit_failed"] and cm_all[-6]["crit_failed"] and all(r["group_rank"] == 2 for r in cm_all[-6:]),
       "при отключённом фильтре рекомендованных неподходящие по слотам видны и собраны в самом конце таблицы")

    # trade: Type-6 (Вики+гайд, M-пад, большой трюм), Imperial Cutter L-пад + ранг Duke
    tr = results["trade"]
    t6 = next(r for r in tr if r["ship_id"] == "type_6_transporter")
    ic = next(r for r in tr if r["ship_id"] == "imperial_cutter")
    fc = next(r for r in tr if r["ship_id"] == "federal_corvette")
    ok(t6["source_label"] == "Вики + гайд" and t6["pad_size"] == "M" and t6["cargo_t"] > 100
       and ic["pad_size"] == "L" and "Imperial Navy" in ic["rank_lock"] and "Duke" in ic["rank_lock"]
       and "Rear Admiral" in fc["rank_lock"],
       "trade: Type-6 подтверждён обоими источниками (M-пад, %d т), а у Cutter/Corvette явно показан ранговый порог Navy" % t6["cargo_t"])
    t6_det = sg.guide_details_text(t6, "A")
    ic_det = sg.guide_details_text(ic, "A")
    ok("РАНГОВЫЙ ПОРОГ" in ic_det and "Duke" in ic_det and "elite-dangerous.fandom.com" in ic_det
       and "Вики Trader" in ic_det and "elite-dangerous.fandom.com" in t6_det,
       "в деталях Imperial Cutter есть предупреждение о ранге Navy и ссылки источников; в деталях Type-6 — источники")

    # combat_pve: Vulture/FDL подтверждены вики+гайд, Eagle и Viper из вики сопоставлены точным ID
    cb = results["combat_pve"]
    vul = next(r for r in cb if r["ship_id"] == "vulture")
    fdl = next(r for r in cb if r["ship_id"] == "fer_de_lance")
    eg = next(r for r in cb if r["ship_id"] == "eagle")
    vp = next(r for r in cb if r["ship_id"] == "viper")
    ok(vul["source_label"] == "Вики + гайд" and fdl["source_label"] == "Вики + гайд"
       and eg["in_wiki"] and vp["in_wiki"] and not any(r["ship_name"] == "Nomad" for r in cb),
       "combat: Vulture/FDL подтверждены вики+гайд, Eagle Mk II/Viper Mk III вики сопоставлены с Eagle/Viper БД")

    # exploration: Eagle НЕ эксплорер источников — не попадает в дефолтную выборку рекомендованных; Mandalay и DB Explorer попадают
    ex = results["exploration"]
    ex_rec = sg.filter_guide_rows(ex, only_recommended=True)
    names_rec = {r["ship_name"] for r in ex_rec}
    ok("Eagle" not in names_rec and "Mandalay" in names_rec and "Diamondback Explorer" in names_rec
       and len(ex_rec) == len(sg.WIKI_EXPLORER_IDS),
       "exploration: в рекомендованных нет случайного Eagle, но есть Mandalay и Diamondback Explorer (%d кораблей)" % len(ex_rec))

    # Бюджетный фильтр по полной стоимости комплекта (корабль + модули)
    low_budget = sg.filter_guide_rows(lm, budget_cr=10_000_000, only_recommended=False)
    ok(low_budget and all(r["bundle_cost_cr"] <= 10_000_000 for r in low_budget)
       and any(r["ship_id"] == "asp" for r in low_budget) and all(r["ship_id"] != "python" for r in low_budget),
       "бюджетный фильтр «комплект до 10 млн CR» пропускает Adder/Cobra/Asp и отсекает Python по полной стоимости")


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
