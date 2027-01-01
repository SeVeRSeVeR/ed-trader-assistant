# -*- coding: utf-8 -*-
"""app/fit_tier_engineering.py — инженерные ступени T3a (G1–G2) и T3b (G3–G5)
(заказ W2-J2, волна 2; DOD — instructions/2027-01-02-fit-tiers/WAVE-2.md §1.2).

Чистый модуль: БЕЗ Qt и БЕЗ сети. Вход — стоковые позиции формата
fit_tiers.build_stock_tiers (формат fit_engine.build_fit) параметром
base_positions ЛИБО обёртка: при base_positions=None вызывается
fit_tiers.build_stock_tiers и берутся позиции старшего стокового тира (T2).
Выход — ступени T3a/T3b в ТОМ ЖЕ формате словаря ступени и позиций, что
fit_tiers (совместимо с fit_cost.compute_fit_cost и combat_math.aggregate_dps),
плюс инженерные поля (engineering_details, materials_total /
final_craft_materials / full_progression_materials, shortage_info,
engineer_suggestions, engineer_caveat, метка [ОЦЕНКА]).

ПРАВИЛА ВЫБОРА ПОЗИЦИЙ ДЛЯ МОДОВ (DOD п.2, зафиксировано здесь):
- T3a (рабочий порог G1–G2): моды применяются ТОЛЬКО к приоритетным позициям
  пресета — PRESET_ENGINE_PRIORITY ниже (целевая метрика пресета: оружие,
  щит/защита, распределитель, двигатели, энергоблок — без слепых крафтов всех
  слотов). Целевой грейд — G2 (или G1, если для чертежа/позиции нет G2);
  считается СРЕДНИЙ ролл диапазона грейда. Списком модифицируемых позиций
  пользователь снабжается через engineering_details (modified + reason).
- T3b (максимальные стоково-инженерные ступени): ВСЕ позиции, у которых есть
  совместимый чертёж (engineering_calc.blueprint_matches_module через
  build_selections), с МАКСИМАЛЬНЫМ грейдом данных чертежа (G3–G5; если максимум
  чертежа < 5 — берётся максимум данных, грейд выше данных не выдумывается).

ЛОГИКА МОДОВ НЕ ДУБЛИРУЕТСЯ: совместимость — engineering_calc (build_selections
→ blueprint_matches_module), диапазоны «до/после» — engineering_calc.
evaluate_selection/apply_mod/feature_range; способ вызова — тот же, что в
подвкладке «5. Инженерия-расчёт» window.py (_populate_eng_calc). В позициях
хранится ИЗМЕНЁННЫЙ module (колонки damage/mass/power/integrity/rng/falloff —
средний ролл), чтобы последующие пересчёты DPS/энергии/массы видели мод, а не
сток (критический инvariant, тест Волны 2). ОГРАНИЧЕНИЕ (честно): поля
extra_json модуля (fireint/clip/reload и т.п.) в позиции НЕ мутируются —
моды, затрагивающие их, показаны диапазоном [min..max] в engineering_details
и перечислены в warnings ступени.

ЭНЕРГИЯ/МАССА ПОСЛЕ МОДОВ (DOD п.3): пересчёт fit_engine.compute_power_stats
по ИЗМЕНЁННЫМ позициям; при дефиците — подбор энергоблока (pp) большего pgen
в пределах слота/класса по рейтингу (E→D→C→B→A) с delta_pp_cost_cr, массой и
выработкой в метриках/warnings; если максимум не покрывает — fits_power=False
и честный текст дефицита МВт (allow_pp_upgrade=True по умолчанию).

МАТЕРИАЛЫ (DOD п.4): final_craft_materials — один финальный крафт целевого
грейда по каждой позиции; full_progression_materials — сумма крафта каждого
грейда G1..целевого от стока; materials_total (= full_progression) — база
сверки дефицита через journal_materials.compute_material_shortage по
ПЕРЕДАННОМУ параметром materials_snapshot (реальный журнал игрока НЕ читается;
snapshot=None/available=False → status='unknown', НЕ «не хватает всего»).

ИНЖЕНЕРЫ (DOD п.5): таблица ENGINEERS_TABLE — дословно из
knowledge/engineers.md:44-56 (строки таблицы «Инженер | Специализация
(макс. Grade) | ...»); не советуется инженер с макс. грейдом специализации
ниже целевого; ОБЯЗАТЕЛЬНАЯ оговорка engineer_caveat об отсутствии
индивидуальной привязки 81 чертежа. Метки Known/Invited из engineer_progress —
без превращения в «открыт G5».

ИСТОЧНИКИ: только data/engineering/*.json, knowledge/engineers.md и
knowledge/ed.db (mode=ro). Обход GAPS ED-6/EDCommons не используется;
синтетических модификаторов нет. Позиция без совместимого чертежа остаётся
стоковой с явной пометкой «не модифицируется инженерией (чертёж в данных
отсутствует)».
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from app import engineering_calc, fit_tiers, journal_materials
from app.combat_math import aggregate_dps
from app.data_layer import DataLayer
from app.fit_cost import compute_fit_cost
from app.fit_engine import (PRESETS, _CORE_RATING_ORDER, _find_core_by_class,
                            compute_power_stats)
from app.paths import project_root

ENGINEERING_DATASET_RELPATH = ("data", "engineering",
                               "engineering_modifications.json")

ESTIMATE_TAG = engineering_calc.ESTIMATE_TAG

# ОБЯЗАТЕЛЬНАЯ оговорка (DOD п.5 — не убирать!). Технический путь допустим в
# этом поле данных; для UI-подписи — engineer_caveat_ui без пути репозитория.
ENGINEER_CAVEAT = (
    "Привязка подсказок — по общей таблице специализаций knowledge/engineers.md "
    "(специализации и максимальные грейды инженеров); точной индивидуальной "
    "привязки каждого из 81 чертежа к конкретному инженеру в локальных данных "
    "проекта нет — перед поездкой сверьте список доступных чертежей у инженера "
    "в игре. Открытие грейдов G2–G5 требует ранее разблокированного инженера "
    "и репутации."
)
ENGINEER_CAVEAT_UI = (
    "Привязка подсказок — по справочнику специализаций инженеров проекта; "
    "точный список доступных чертежей у инженера сверьте в игре перед поездкой. "
    "Открытие грейдов G2–G5 требует ранее разблокированного инженера и репутации."
)

PROGRESSION_NOTE = (
    "Путь (б) full_progression_materials показывает материалы прохода грейдов "
    "по каждой позиции один раз (от стока: G1, затем G2, ... до целевого), но "
    "фактическая прокачка репутации инженера может потребовать дополнительных "
    "крафтов для заполнения шкалы доступа — доп. крафты на раскачку "
    "репутации в точную смету не включены."
)
AMMO_NOTE = (
    "Расходники синтеза урона (боеприпасы) в стоимость тира НЕ включены."
)
# Специальность «Weapon (generic)»: чертежи Weapon_* — generic_weapon (группа
# оружия в датасете не уточняется). Инженеры с документированной оружейной
# специализацией (Pulse Laser/Beam/Burst/Multi-cannon/Cannon/Fragment/plasma/
# rail gun) сведены в одну мету; фильтр «макс. грейд >= целевой» работает по
# максимуму из их оружейных специализаций.
WEAPON_SPEC = "Weapon (generic)"
UTIL_SPEC = "Utilities (Chaff/ECM/Heat Sink/Point Defence)"

# Таблица инженеров — дословно из knowledge/engineers.md:44-56 (строки 46–56
# таблицы «Инженер | Специализация (макс. Grade) | Почему важен...»).
# Примечания к источнику:
#  - Felicity Farseer — «Deciat 6a» (строка 46 .md; тело взято из файла);
#  - The Dweller — «Pulse Laser G4» (строка 49) → Weapon (generic) 4;
#  - Mel Brandon — «Thrusters/Beam/Burst/Pulse/Shield/FSD G5» (строка 52);
#  - Marsha Hicks — «Multi-cannon/Cannon/Fragment/Fuel Scoop/Refinery/LC G5»
#    (строка 53; LC = Limpet Controllers);
#  - Etienne Dorn — «сканеры, plasma, power, rail gun G5» (строка 54): слово
#    «power» в .md не уточняет, какая именно силовая специализация — приписана
#    BOTH 'Power Plant' и 'Power Distributor' с Grade 5 (занижения грейда не
#    допущено; индивидуальная привязка чертежей всё равно покрыта caveat);
#  - Tiana Fortune — «сканеры + все Limpet Controllers G5», PERMIT (строка 56).
ENGINEERS_TABLE = (
    {"name": "Felicity Farseer", "system_body": "Deciat 6a",
     "specs": {"FSD": 5, "DSS": 3, "Sensors": 3, "Thrusters": 3}},
    {"name": "Elvira Martuuk", "system_body": "Khun 5",
     "specs": {"FSD": 5, "Shield": 3, "Thrusters": 2}},
    {"name": "Selene Jean", "system_body": "Kuk B 3",
     "specs": {"Armour": 5, "HRP": 5}},
    {"name": "The Dweller", "system_body": "Wyrd A 2",
     "specs": {"Power Distributor": 5, WEAPON_SPEC: 4}},
    {"name": "Lei Cheung", "system_body": "Laksak A 1",
     "specs": {"Shield": 5, "DSS": 5, "Sensors": 5}},
    {"name": "Professor Palin", "system_body": "Arque 4e",
     "specs": {"Thrusters": 5, "FSD": 3}},
    {"name": "Mel Brandon", "system_body": "Luchtaine A 1c (Colonia)",
     "specs": {"Thrusters": 5, WEAPON_SPEC: 5, "Shield": 5, "FSD": 5}},
    {"name": "Marsha Hicks", "system_body": "Tir A 2 (Colonia)",
     "specs": {WEAPON_SPEC: 5, "Fuel Scoop": 5, "Refinery": 5,
               "Limpet Controllers": 5}},
    {"name": "Etienne Dorn", "system_body": "Los A 2b (Colonia)",
     "specs": {"Scanners": 5, WEAPON_SPEC: 5, "Power Plant": 5,
               "Power Distributor": 5}},
    {"name": "Ram Tah", "system_body": "Meene AB 5d",
     "specs": {UTIL_SPEC: 5}},
    {"name": "Tiana Fortune", "system_body": "Achenar 4a (PERMIT)",
     "specs": {"Scanners": 5, "Limpet Controllers": 5}},
)

_JOURNAL_LABELS = {
    "Known": "по журналу игрока: Known (известен)",
    "Invited": "по журналу игрока: Invited (приглашён)",
    "Unlocked": "по журналу игрока: Unlocked (открыт)",
    "Confirmed": "по журналу игрока: Confirmed (подтверждён)",
}

# Приоритетные группы позиций для T3a по профилю пресета (DOD п.2: «к
# генератору/двигателям/щиту/оружию по профилю пресета»). 'WEAPON' — любая
# группа из engineering_calc.WEAPON_GRPS (атакующее оружие).
PRESET_ENGINE_PRIORITY = {
    "combat_pve": ("WEAPON", "sg", "pd", "t", "pp", "sb", "scb"),
    "laser_mining": ("WEAPON", "rf", "cc", "sg", "pp", "pd", "t", "fs"),
    "core_mining": ("WEAPON", "rf", "cc", "sg", "pp", "pd", "t", "fs"),
    "trade": ("sg", "sb", "scb", "pp", "pd", "t", "fs", "cr"),
    "exploration": ("ss", "fs", "sg", "pp", "pd", "t"),
}

# Фича датасета -> колонка модуля каталога (мутируется в ИЗМЕНЁННОМ module
# позиции; средний ролл). COLUMN_FEATURES engineering_calc: range->rng и т.д.
_FEATURE_TO_MODULE_KEY = {
    "mass": "mass", "power": "power", "integrity": "integrity",
    "damage": "damage", "range": "rng", "falloff": "falloff",
}

# Фичи, которые в каталоге живут в extra_json (в позиции НЕ мутируются —
# честное ограничение модуля; мод показан диапазоном в engineering_details):
_EXTRA_ONLY_FEATURES = frozenset((
    "ammo", "angle", "boot", "brokenregen", "burst", "burstrof", "causres",
    "chargetime", "clip", "distdraw", "duration", "eff", "engcap", "engrate",
    "explres", "facinglimit", "fallofffromrange", "hullboost",
    "hullreinforcement", "jitter", "kinres", "maxangle", "maxfuel", "maxmass",
    "minmass", "optmass", "optmul", "pgen", "piercing", "proberadius",
    "protection", "ranget", "regen", "reload", "rof", "scanrange", "scanrate",
    "scantime", "shield", "shieldaddition", "shieldboost", "shieldreinforcement",
    "shotspeed", "spinup", "syscap", "sysrate", "thermload", "thermres",
    "wepcap", "weprate",
))

# Побочные ухудшения (DOD п.7): направление «плохо» для фичи.
_SIDE_EFFECT_RULES = {
    "power": ("up", "рост потребления энергии"),
    "thermload": ("up", "рост тепловыделения"),
    "mass": ("up", "рост массы"),
    "distdraw": ("up", "рост отбора на распределение"),
    "integrity": ("down", "уменьшение живучести"),
    "piercing": ("down", "уменьшение пробития"),
}


def _load_dataset():
    """(dataset, taxonomy) из data/engineering/*.json; fail-fast при битых."""
    path = project_root().joinpath(*ENGINEERING_DATASET_RELPATH)
    try:
        dataset = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("датасет инженерии не читается: %s (%s)"
                         % (path, exc)) from exc
    taxonomy = engineering_calc.load_taxonomy()
    ok, reason = engineering_calc.calc_status(dataset, taxonomy)
    if not ok:
        raise ValueError("данные инженерии неполны: %s" % reason)
    return dataset, taxonomy


def _spec_for_blueprint(fdname):
    """Специализация чертежа по fdname для таблицы инженеров (или None —
    специализация в локальных данных надёжно не определяется)."""
    f = str(fdname or "")
    if f.startswith("FSD_"):
        return "FSD"
    if f.startswith("Engine_"):
        return "Thrusters"
    if f.startswith(("ShieldGenerator", "ShieldBooster", "ShieldCellBank")):
        return "Shield"
    if f.startswith("Sensor_Expanded"):
        return "DSS"
    if f.startswith("Sensor_"):
        return "Sensors"
    if f.startswith("Scanner_"):
        return "Scanners"
    if f.startswith("PowerDistributor"):
        return "Power Distributor"
    if f.startswith("PowerPlant"):
        return "Power Plant"
    if f.startswith("Armour_"):
        return "Armour"
    if f.startswith("HullReinforcement"):
        return "HRP"
    if f.startswith("Weapon_"):
        return WEAPON_SPEC
    if f.startswith(("CollectionLimpet", "FuelTransferLimpet",
                     "HatchBreakerLimpet", "ProspectingLimpet")):
        return "Limpet Controllers"
    if f.startswith("FuelScoop"):
        return "Fuel Scoop"
    if f.startswith("Refineries"):
        return "Refinery"
    if f.startswith(("Misc_Chaff", "Misc_HeatSink", "Misc_PointDefense")):
        return UTIL_SPEC
    return None


def engineer_suggestions(applied_specs, engineer_progress=None):
    """applied_specs — {специализация: целевой грейд}. Для каждой
    специализации — инженеры из ENGINEERS_TABLE (knowledge/engineers.md:44-56)
    с макс. грейдом НЕ НИЖЕ целевого; при отсутствии — честная пометка.
    engineer_progress — список {name, progress} (формат journal_materials):
    метка «по журналу игрока: ...» без превращения в «открыт G5»."""
    out = []
    prog_by_name = {}
    for rec in engineer_progress or []:
        if isinstance(rec, dict) and rec.get("name"):
            prog_by_name[str(rec["name"]).strip().lower()] = \
                str(rec.get("progress") or "")
    for spec in sorted(applied_specs or {}):
        target = int(applied_specs[spec])
        matched = [e for e in ENGINEERS_TABLE
                   if int(e["specs"].get(spec, 0)) >= target]
        if not matched:
            out.append({"spec": spec, "target_grade": target,
                        "engineer": None,
                        "note": "в справочнике инженеров не найден инженер со "
                                "специализацией «%s» и макс. Grade >= G%d"
                                % (spec, target)})
            continue
        for e in matched:
            entry = {"spec": spec, "target_grade": target,
                     "engineer": e["name"], "system_body": e["system_body"],
                     "max_grade": int(e["specs"][spec])}
            prog = prog_by_name.get(e["name"].strip().lower())
            if prog:
                entry["journal_label"] = _JOURNAL_LABELS.get(
                    prog, "по журналу игрока: %s" % prog)
            out.append(entry)
    return out


def _priority_rank(grp, priority):
    g = str(grp or "").strip().lower()
    for rank, item in enumerate(priority):
        if item == "WEAPON":
            if g in engineering_calc.WEAPON_GRPS:
                return rank
        elif item == g:
            return rank
    return None


def _modified_module(module, rows):
    """(изменённый module, changes, extra_limited). changes — список
    {feature, feature_ru, base, min, max, avg}; avg — СРЕДНИЙ ролл диапазона;
    в module мутируются только колонки (_FEATURE_TO_MODULE_KEY)."""
    new_module = dict(module or {})
    changes = []
    extra_limited = []
    for row in rows or []:
        lo, hi = row.get("low"), row.get("high")
        if lo is None or hi is None:
            continue
        feat = str(row.get("feature") or "")
        avg = (float(lo) + float(hi)) / 2.0
        changes.append({"feature": feat,
                        "feature_ru": row.get("feature_ru") or feat,
                        "base": row.get("base"), "min": float(lo),
                        "max": float(hi), "avg": avg})
        key = _FEATURE_TO_MODULE_KEY.get(feat)
        if key is not None:
            new_module[key] = round(avg, 6)
        elif feat in _EXTRA_ONLY_FEATURES:
            extra_limited.append(feat)
    return new_module, changes, extra_limited


def _side_effects(changes):
    """Список побочных ухудшений (рост power/thermload/mass, падение
    integrity/piercing) текстом с [min..max] и средним роллом."""
    out = []
    for ch in changes:
        rule = _SIDE_EFFECT_RULES.get(ch["feature"])
        if rule is None or ch["base"] is None:
            continue
        direction, why = rule
        avg, base = float(ch["avg"]), float(ch["base"])
        bad = (avg > base) if direction == "up" else (avg < base)
        if bad:
            out.append("%s: %g → %g (средний ролл, диапазон [%g..%g]) %s — %s"
                       % (ch["feature_ru"], base, avg, ch["min"], ch["max"],
                          ESTIMATE_TAG, why))
    return out


def _grade_components(bp, grade):
    gd = (bp.get("grades") or {}).get(str(grade)) or {}
    comps = gd.get("components")
    if not isinstance(comps, dict):
        return {}
    return {str(k): int(v) for k, v in comps.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool)}


def _progression_components(bp, target_grade):
    """Сумма components крафта каждого грейда G1..target_grade (путь от стока;
    DOD п.4 (б)). Грейды выше target и ниже 1 не входят."""
    out: dict = {}
    grades = bp.get("grades") or {}
    for gk in sorted(grades, key=lambda x: (len(str(x)), str(x))):
        try:
            gnum = int(gk)
        except (TypeError, ValueError):
            continue
        if not (1 <= gnum <= int(target_grade)):
            continue
        for name, cnt in _grade_components(bp, gnum).items():
            out[name] = out.get(name, 0) + cnt
    return out


def _sum_into(dst, src):
    for name, cnt in (src or {}).items():
        dst[name] = dst.get(name, 0) + int(cnt)


def _shortage_info(materials_total, snapshot):
    """Дефицит через journal_materials.compute_material_shortage по
    ПЕРЕДАННОМУ снимку (реальный журнал не читается). snapshot=None/битый →
    status='unknown' (НЕ «не хватает всего»)."""
    if not isinstance(snapshot, dict):
        return {"status": "unknown", "missing": None, "have": None,
                "timestamp": None,
                "base": "materials_total (= full_progression_materials)",
                "label_ru": "неизвестно — снимок Materials журнала "
                            "недоступен/устарел",
                "note": PROGRESSION_NOTE}
    res = journal_materials.compute_material_shortage(materials_total, snapshot)
    res["base"] = "materials_total (= full_progression_materials)"
    res["note"] = PROGRESSION_NOTE
    return res


def _power_after_mods(ship, positions, core_modules, core_by_symbol,
                      base_pp_rating="A", allow_pp_upgrade=True):
    """Энергобаланс ПОСЛЕ модов (compute_power_stats по изменённым позициям) +
    честный подбор pp большего pgen в пределах слота/класса (DOD п.3).

    Возвращает (stats, upgrade, warnings). upgrade — dict замены генератора
    (или None): from/to rating, delta_pp_cost_cr, массы и выработка."""
    warnings: list = []
    stats = compute_power_stats(ship, positions, core_modules, core_by_symbol,
                                pp_rating=base_pp_rating)
    pgen_old = float(stats.get("pp_gen_mw") or 0.0)
    upgrade = None
    if not stats["power_ok"] and allow_pp_upgrade:
        pp_class = int(stats.get("pp_class") or 2)
        ladder = list(_CORE_RATING_ORDER)
        try:
            i0 = ladder.index(str(base_pp_rating))
        except ValueError:
            i0 = -1
        best = None
        chosen = None
        for r_try in ladder[i0 + 1:]:
            cand = _find_core_by_class(core_modules, "pp", "Power Plant",
                                       pp_class, r_try)
            if cand is None:
                continue
            s2 = compute_power_stats(ship, positions, core_modules,
                                     core_by_symbol, pp_rating=r_try)
            if best is None or s2["balance_mw"] > best[0]["balance_mw"]:
                best = (s2, r_try, cand)
            if s2["power_ok"] and chosen is None:
                chosen = (s2, r_try, cand)
                break
        pick = chosen or best
        if pick is not None:
            s2, r_try, cand = pick
            old_sym = str(((stats.get("used_core") or {}).get("pp") or {})
                          .get("symbol") or "").lower()
            old_rec = core_by_symbol.get(old_sym) or {}
            new_cost = int(cand.get("cost") or 0)
            old_cost = int(old_rec.get("cost") or 0)
            old_mass = old_rec.get("mass")
            new_mass = cand.get("mass")
            mass_d = None
            if isinstance(old_mass, (int, float)) \
                    and isinstance(new_mass, (int, float)):
                mass_d = round(float(new_mass) - float(old_mass), 3)
            upgrade = {
                "from_rating": str(base_pp_rating), "to_rating": str(r_try),
                "pp_symbol": cand.get("symbol"), "pp_name": cand.get("name"),
                "pp_cls": cand.get("cls"),
                "ppgen_old_mw": round(pgen_old, 3),
                "ppgen_new_mw": float(s2.get("pp_gen_mw") or 0.0),
                "cost_cr_old": old_cost, "cost_cr_new": new_cost,
                "delta_pp_cost_cr": new_cost - old_cost,
                "mass_delta_t": mass_d,
            }
            mass_txt = (" масса генератора %+.1f т" % mass_d) \
                if mass_d is not None else ""
            warnings.append(
                "замена энергоблока после модов: рейтинг %s → %s "
                "(выработка %.1f → %.1f МВт), стоимость %+d CR,%s — итоговая "
                "стоимость ступени увеличена на delta_pp_cost_cr"
                % (base_pp_rating, r_try, pgen_old,
                   float(s2.get("pp_gen_mw") or 0.0), new_cost - old_cost,
                   mass_txt))
            stats = s2
    if not stats["power_ok"]:
        deficit = round(-float(stats["balance_mw"]), 3)
        warnings.append(
            "не сходится по генератору: не хватает %g МВт даже после замены PP "
            "в пределах слота (потребление %g МВт > выработка %g МВт) — "
            "ступень помечена fits_power=False"
            % (deficit, float(stats["total_draw_mw"]),
               float(stats["pp_gen_mw"])))
    return stats, upgrade, warnings


def _build_one_tier(spec, positions, fit_result,
                    sel_by_index, dataset, taxonomy, ship, core_modules,
                    core_by_symbol, base_pp_rating, allow_pp_upgrade,
                    materials_snapshot, engineer_progress, preset_key,
                    db_path, dps_stock):
    tier_key = spec["tier"]
    priority = PRESET_ENGINE_PRIORITY.get(preset_key, ())
    mod_positions = copy.deepcopy(positions)
    eng_details: list = []
    warnings: list = []
    seen_warnings = set()
    extra_limited_all = set()
    final_mats: dict = {}
    prog_mats: dict = {}
    applied_specs: dict = {}
    n_modified = 0

    def _warn(text):
        if text not in seen_warnings:
            seen_warnings.add(text)
            warnings.append(text)

    for i, p in enumerate(positions):
        if not isinstance(p, dict) or not p.get("fitted") or not p.get("module"):
            continue
        module = p["module"]
        label = p.get("label") or "позиция %d" % (i + 1)
        sel = sel_by_index.get(i)
        bp = (sel or {}).get("blueprints")
        bp = bp[0] if bp else None
        reason_skip = ""
        if spec["priority_only"] and _priority_rank(p.get("grp"), priority) is None:
            reason_skip = ("позиция не приоритетна для пресета «%s» в T3a "
                           "(правило приоритета — PRESET_ENGINE_PRIORITY, "
                           "docstring модуля)" % preset_key)
        elif bp is None:
            reason_skip = ("не модифицируется инженерией (чертёж в данных "
                           "отсутствует)")
        grade = None
        if bp is not None and not reason_skip:
            numeric = sorted(int(g) for g in (bp.get("grades") or {})
                             if str(g).strip().isdigit())
            if not numeric:
                reason_skip = "у чертежа нет грейдов в данных"
            elif spec["grade_pick"] == "t3a":
                grade = 2 if 2 in numeric else (1 if 1 in numeric else None)
                if grade is None:
                    reason_skip = "для чертежа нет грейдов G1–G2"
            else:
                grade = numeric[-1]
        if reason_skip or grade is None:
            entry = dict(mod_positions[i])
            entry["engineering"] = {"modified": False,
                                    "reason": reason_skip or "грейд недоступен"}
            mod_positions[i] = entry
            eng_details.append({
                "key": p.get("key"), "label": label, "symbol": p.get("symbol"),
                "module_name": module.get("name"), "modified": False,
                "reason": reason_skip or "грейд недоступен",
                "blueprint": (bp or {}).get("fdname"),
                "blueprint_name": (bp or {}).get("name"), "grade": None,
                "modified_features": [], "side_effects": [],
                "materials": {}})
            continue
        res = engineering_calc.evaluate_selection(
            fit_result, None, None, sel, 0, str(grade), dataset, taxonomy)
        rows = res.get("rows") or []
        new_module, changes, extra_limited = _modified_module(module, rows)
        side = _side_effects(changes)
        entry = dict(mod_positions[i])
        entry["module"] = new_module
        if isinstance(new_module.get("mass"), (int, float)) \
                and not isinstance(new_module.get("mass"), bool):
            entry["mass"] = float(new_module["mass"])
        entry["engineering"] = {"modified": True,
                                "blueprint": bp.get("fdname"),
                                "grade": grade}
        mod_positions[i] = entry
        comps = _grade_components(bp, grade)
        _sum_into(final_mats, comps)
        prog = _progression_components(bp, grade)
        _sum_into(prog_mats, prog)
        spec_key = _spec_for_blueprint(bp.get("fdname"))
        if spec_key:
            applied_specs[spec_key] = max(applied_specs.get(spec_key, 0), grade)
        for feat in extra_limited:
            extra_limited_all.add(feat)
        n_modified += 1
        eng_details.append({
            "key": p.get("key"), "label": label, "symbol": p.get("symbol"),
            "module_name": module.get("name"), "modified": True,
            "reason": "", "blueprint": bp.get("fdname"),
            "blueprint_name": bp.get("name"), "grade": grade,
            "modified_features": changes, "side_effects": side,
            "materials": comps})

    if extra_limited_all:
        _warn("моды затрагивают поля extra_json модулей (%s) — в позициях "
              "модифицированы только колонки (damage/mass/power/integrity/"
              "rng/falloff); затронутые фичи показаны диапазоном "
              "[min..max] в engineering_details, пересчёт DPS видит "
              "смодифицированные колонки" % ", ".join(sorted(extra_limited_all)))

    stats, upgrade, pw_warnings = _power_after_mods(
        ship, mod_positions, core_modules, core_by_symbol,
        base_pp_rating=base_pp_rating, allow_pp_upgrade=allow_pp_upgrade)
    for w in pw_warnings:
        _warn(w)

    cost_res = compute_fit_cost(ship, mod_positions, db_path=db_path)
    dps_mod = aggregate_dps(mod_positions, db_path=db_path)
    delta_pp = int(upgrade["delta_pp_cost_cr"]) if upgrade else 0
    fits_power = bool(stats["power_ok"])
    cargo_total = sum(float(p.get("cargo_t") or 0)
                      for p in mod_positions if p.get("fitted"))
    if dps_mod.per_weapon:
        target_metric = ("Сырой DPS (aggregate_dps, без учёта брони/резистов "
                         "противника): сток %g → %g %s"
                         % (dps_stock, dps_mod.total, ESTIMATE_TAG))
    else:
        target_metric = ("Энергобаланс %g МВт, масса %g т %s"
                         % (float(stats["balance_mw"]),
                            float(stats["mass_total_t"]), ESTIMATE_TAG))
    pp_used = (stats.get("used_core") or {}).get("pp") or {}
    pp_cat = core_by_symbol.get(str(pp_used.get("symbol") or "").lower()) or {}
    metrics = {
        "modules_cr": int(cost_res.modules_cr),
        "modules_n": int(cost_res.modules_n),
        "total_fit_cr": cost_res.total_fit_cr,
        "ship_cost_cr": cost_res.ship_cost_cr,
        "delta_pp_cost_cr": delta_pp,
        "engineering_total_cr": int(cost_res.total_fit_cr) + delta_pp,
        "pp_upgrade": upgrade,
        "power_plant": {
            "name": pp_used.get("name"), "cls": pp_used.get("cls"),
            "rating": pp_used.get("rating"),
            "cost_cr": (int(pp_cat["cost"]) if pp_cat.get("cost") else None),
            "mass_t": (float(pp_cat["mass"])
                       if pp_cat.get("mass") is not None else None),
        },
        "mass_total_t": stats.get("mass_total_t"),
        "balance_mw": stats.get("balance_mw"),
        "power_ok": bool(stats.get("power_ok")),
        "fits_power": fits_power,
        "dps_stock_total": dps_stock,
        "dps_total": dps_mod.total,
        "cargo_total_t": round(cargo_total, 1),
        "target_metric": target_metric,
        "estimate_tag": ESTIMATE_TAG,
    }
    _warn(AMMO_NOTE)
    for w in cost_res.warnings:
        _warn(str(w))

    materials_total = dict(prog_mats)
    shortage = _shortage_info(materials_total, materials_snapshot)
    sugg = engineer_suggestions(applied_specs, engineer_progress)
    return {
        "tier": tier_key,
        "title_ru": spec["title_ru"],
        "positions": mod_positions,
        "warnings": warnings,
        "metrics": metrics,
        "engineering_details": eng_details,
        "materials_total": materials_total,
        "final_craft_materials": dict(final_mats),
        "full_progression_materials": dict(prog_mats),
        "shortage_info": shortage,
        "engineer_suggestions": sugg,
        "engineer_caveat": ENGINEER_CAVEAT,
        "engineer_caveat_ui": ENGINEER_CAVEAT_UI,
        "estimate_tag": ESTIMATE_TAG,
        "modified_positions_n": n_modified,
        "priority_rule": (
            "приоритетные группы пресета «%s»: %s" % (preset_key,
                                                      ", ".join(priority))
            if spec["priority_only"] else
            "все позиции с совместимым чертежом, максимальный грейд данных"
        ),
    }


def build_engineering_tiers(ship_id_or_name, *, preset_key,
                            base_positions=None, materials_snapshot=None,
                            engineer_progress=None, allow_pp_upgrade=True,
                            base_pp_rating=None, preferred_mount=None,
                            db_path=None):
    """Инженерные ступени T3a (G1–G2) и T3b (G3–G5) для фита (заказ W2-J2).

    Параметры:
    - ship_id_or_name — id или имя корабля из ships ed.db;
    - preset_key — ключ fit_engine.PRESETS (профиль цели для приоритетов T3a);
    - base_positions — список стоковых позиций формата fit_tiers (если None —
      обёртка: fit_tiers.build_stock_tiers, старший сток T2);
    - materials_snapshot — снимок Materials журнала (формат
      journal_materials.read_journal_snapshot); None → дефицит 'unknown';
      реальный журнал игрока НЕ читается;
    - engineer_progress — список {name, progress} (EngineerProgress журнала);
    - allow_pp_upgrade — True (по умолчанию): замена pp большего pgen в
      пределах слота при дефиците после модов;
    - base_pp_rating — рейтинг энергоблока базовой модели (по умолчанию — из
      ступени-обёртки или 'A');
    - preferred_mount/db_path — как у fit_tiers.build_stock_tiers.

    Возвращает: {ship, preset_key, preset_title, base_tier, filters,
    tiers [T3a, T3b], warnings, db_path}. Формат ступени/позиций — как у
    fit_tiers (совместимо с fit_cost.compute_fit_cost и
    combat_math.aggregate_dps) + инженерные поля (см. docstring модуля).
    """
    dataset, taxonomy = _load_dataset()
    dl = DataLayer(db_path=db_path) if db_path is not None else DataLayer()
    cat = dl.get_equipment_catalog()
    ship = fit_tiers._resolve_ship(cat.get("ships") or [], ship_id_or_name)
    if ship is None:
        raise ValueError("корабль '%s' не найден в каталоге ships ed.db"
                         % (ship_id_or_name,))
    core_modules = cat.get("core_modules") or []
    core_by_symbol = cat.get("core_by_symbol") or {}

    base_tier_key = None
    if base_positions is None:
        stock = fit_tiers.build_stock_tiers(
            ship_id_or_name, preset_key=preset_key,
            preferred_mount=preferred_mount, db_path=db_path)
        base_tier = stock["tiers"][-1]
        base_tier_key = base_tier["tier"]
        base_positions = base_tier["positions"]
        if base_pp_rating is None:
            base_pp_rating = ((base_tier.get("metrics") or {})
                              .get("power_plant") or {}).get("rating")
    positions = copy.deepcopy(base_positions)
    if base_pp_rating is None:
        base_pp_rating = "A"

    stats_base = compute_power_stats(ship, positions, core_modules,
                                     core_by_symbol,
                                     pp_rating=str(base_pp_rating))
    fit_result = {"ship_id": ship.get("id"), "positions": positions,
                  "power_stats": stats_base, "cost_total_cr": None}
    selections = engineering_calc.build_selections(dataset, taxonomy,
                                                   fit_result, None,
                                                   db_path=db_path)
    sel_by_index = {int(s["index"]): s for s in selections
                    if s.get("kind") == "fit"
                    and str(s.get("index", "")).lstrip("-").isdigit()}
    dps_stock = aggregate_dps(positions, db_path=db_path).total

    tier_specs = (
        {"tier": "T3a",
         "title_ru": "T3a инженерный рабочий порог G1–G2 %s" % ESTIMATE_TAG,
         "grade_pick": "t3a", "priority_only": True},
        {"tier": "T3b",
         "title_ru": "T3b максимальные инженерные ступени G3–G5 %s"
                     % ESTIMATE_TAG,
         "grade_pick": "t3b", "priority_only": False},
    )
    tiers_out = []
    for spec in tier_specs:
        tiers_out.append(_build_one_tier(
            spec, positions, fit_result, sel_by_index, dataset,
            taxonomy, ship, core_modules, core_by_symbol,
            str(base_pp_rating), bool(allow_pp_upgrade), materials_snapshot,
            engineer_progress, preset_key, db_path, dps_stock))

    preset = PRESETS.get(preset_key) or {}
    return {
        "ship": {"id": ship.get("id"), "name": ship.get("name"),
                 "retail_cost_cr": ship.get("retail_cost_cr"),
                 "pad_size": ship.get("pad_size"),
                 "hull_mass_t": ship.get("hull_mass_t")},
        "preset_key": preset_key,
        "preset_title": preset.get("title"),
        "base_tier": base_tier_key,
        "filters": {"allow_pp_upgrade": bool(allow_pp_upgrade),
                    "base_pp_rating": str(base_pp_rating),
                    "materials_snapshot_given":
                        isinstance(materials_snapshot, dict)},
        "tiers": tiers_out,
        "warnings": [engineering_calc.COVERAGE_NOTE,
                     engineering_calc.PRICE_NOTE],
        "db_path": str(dl.db_path),
    }