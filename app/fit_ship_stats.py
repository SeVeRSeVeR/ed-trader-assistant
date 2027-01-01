"""app/fit_ship_stats.py — пересчёт характеристик корабля для текущего Loadout
и инженерных ступеней (заказ W2-J4, instructions/2027-01-02-fit-tiers/WAVE-2.md
§2.2, волна 2027-01-02).

Все формулы — дословный перенос официального открытого движка Coriolis
(снимок EDCD/coriolis master: instructions/2027-01-02-fit-tiers/ref/
Calculations.js, Module.js, Ship.js; сверка строк выполнена 2027-01-02):
- кривая массы множителя: Calculations.js:61-75 (shieldStrength),
  calcValue 249-256, calcSpeed 291-294;
- ёмкость щита: Calculations.js:450-453 + Ship.js:303 (масса = hullMass корпуса,
  НЕ масса фита);
- сопротивления щита: shieldMetrics 557-591, diminishingReturnsShields
  1097-1104, mapIntoDiminishingRange 1135-1137;
- корпус/броня: armourMetrics 614-695, diminishingReturnsArmour 1113-1122;
- скорость/буст: calcSpeed 270-316, Module.js:779-792 (getMinMul/getOptMul/
  getMaxMul с fallback minmulspeed→minmul), Ship.js:233, 244-246;
- SYS-пипсы: sysResistance Calculations.js:791-793;
- WEP-конденсатор: timeToDrainWep 1036-1056, wepRechargeRate 813-815;
- HRP-усиление корпуса: Calculations.js:628-631 (ДВА слагаемых).

Модуль НЕ читает UI/Qt и НЕ делает сетевых запросов; ed.db — только чтение
(mode=ro) и только для добора строки корабля по ship_id и extra_json позиций,
если в позиции нет разобранного extra (образец combat_math._module_extra).

Метка модели: все пересчитанные характеристики — [ОЦЕНКА]/[МОДЕЛЬ] до сверки
с игрой (CLIENT_CHECKS.md). Дельта сопротивлений в сравнении — в ПРОЦЕНТНЫХ
ПУНКТАХ («п.п.»), не «% от %».

Сверено скриптом чтения ed.db (mode=ro) 2027-01-02:
- sg extra_json: minmass/optmass/maxmass/minmul/optmul/maxmul, regen,
  brokenregen, distdraw, thermres/kinres/explres;
- t (Thrusters): minmass/optmass/maxmass/minmul/optmul/maxmul — ключей
  rotation НЕТ (манёвренность — только индекс по множителю массы);
- sb: shieldboost, thermres/kinres/explres, passive;
- hr/ghrp/mahr: hullreinforcement, thermres/kinres/explres, causres;
- cr (Cargo Rack): ключ вместимости — 'cargo';
- gsrp (Guardian Shield Reinforcement): 'shieldaddition' — существует (10 шт.),
  поэтому добавки щита учитываются;
- у оружия каталог использует 'fireint' (у выборки 'rof' значение None —
  каталожный стандарт интервалов это fireint, 1/rof в терминах Coriolis).
"""
from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path

from app import combat_math, fit_damage_base, hull_armor
from app.paths import project_root

DEFAULT_DB_PATH = project_root() / "knowledge" / "ed.db"

# Группы модулей (сверено с фактическими grp в ed.db, mode=ro, 2027-01-02).
SG_GROUP = "sg"          # Shield Generator
SB_GROUP = "sb"          # Shield Booster
THR_GROUP = "t"          # Thrusters
HRP_GROUPS = ("hr", "ghrp", "mahr")
CR_GROUP = "cr"          # Cargo Rack (ключ вместимости — 'cargo')
GSRP_GROUP = "gsrp"      # Guardian Shield Reinforcement ('shieldaddition')
REFINERY_GRP = "rf"      # Refinery

# Типы урона T/K/E и ключи сопротивлений в extra_json (сверено в БД).
RES_TYPES = (("T", "thermres"), ("K", "kinres"), ("E", "explres"))

# Порог подсказки модели об «излишке бустера»: прирост сопротивления меньше
# этого числа ПРОЦЕНТНЫХ ПУНКТАСОВ из-за убывающей отдачи — это порог
# подсказки, а НЕ игровой лимит (DOD п.3).
LOW_GAIN_PP_THRESHOLD = 1.0

ESTIMATE_TAG = "[ОЦЕНКА]"
MODEL_TAG = "[МОДЕЛЬ]"

_DRY_MASS_NOTE = ("масса сухая: без топлива в баках и покупных лимпетов "
                  "(fuel_t=0.0) — в игре полный бак добавляет массу и немного "
                  "снижает скорость")
_MANEUVER_NOTE = ("индекс манёвренности [МОДЕЛЬ] — по множителю массы "
                  "двигателей, НЕ градусы/с из клиента: ключей rotation в "
                  "extra_json двигателей ed.db нет (сверено 2027-01-02)")
_HEAT_NOTE = ("тепловая нагрузка — сравнительный индекс по сумме thermload "
              "каталога при одновременной работе стволов; абсолютные градусы "
              "модель не считает (реальный нагрев зависит от скорострельности, "
              "отвода тепла корпуса, пипсов SYS и теплоотводов)")


def _num(v):
    """Число из каталожного значения или None (bool — не число)."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return None


# ---------------------------------------------------------------------------
# Ядро: кривая массы множителя (Coriolis)
# ---------------------------------------------------------------------------

def mass_curve_mul(mass, min_mass, opt_mass, max_mass,
                   min_mul, opt_mul, max_mul):
    """(mul, note_or_None) — множитель массы по кривой Coriolis.

    Coriolis Calculations.js:61-75 (shieldStrength), calcValue 249-256,
    calcSpeed 291-294, снимок 2027-01-02. Дословно:
      xnorm = min(1, (maxMass - mass) / (maxMass - minMass))
      exponent = log((optMul - minMul) / (maxMul - minMul))
                 / log(min(1, (maxMass - optMass) / (maxMass - minMass)))
      ynorm = xnorm ** exponent
      mul = minMul + ynorm * (maxMul - minMul)

    Защиты (в JS с отрицательным основанием pow дал бы NaN/комплексное число):
    - xnorm ограничен снизу max(0.0, ...): при массе вне [minMass, maxMass]
      кривая упирается в плато (mass<=minMass → mul=maxMul, mass>=maxMass →
      mul=minMul) — правило переноса кривой Coriolis за границы диапазона;
    - maxMass <= minMass или вырожденные логарифмы (arg <= 0, |denom| < 1e-12)
      → mul = optMul с пометкой «кривая множителей вырождена — принят optMul»;
    - ветка xnorm <= 1e-12: при exponent > 0 ynorm = 0.0, иначе ynorm = 1.0
      (без ZeroDivisionError/степени с нулевым основанием).

    Контрольная точка формулы: при mass == optMass ровно optMul (корни
    логарифмов подобраны так: ynorm(optMass) = (optMul-minMul)/(maxMul-minMul)).
    Более лёгкий корабль даёт БОЛЬШИЙ множитель: mul(minMass)=maxMul,
    mul(maxMass)=minMul (прямое следствие дословной формулы)."""
    try:
        mass = float(mass)
        min_mass = float(min_mass)
        opt_mass = float(opt_mass)
        max_mass = float(max_mass)
        min_mul = float(min_mul)
        opt_mul = float(opt_mul)
        max_mul = float(max_mul)
    except (TypeError, ValueError):
        return opt_mul if _num(opt_mul) is not None else 0.0, \
            "кривая множителей вырождена — принят optMul"
    if max_mass <= min_mass:
        return opt_mul, "кривая множителей вырождена — принят optMul"
    span = max_mass - min_mass
    mul_span = max_mul - min_mul
    denom_arg = min(1.0, (max_mass - opt_mass) / span)
    num_ratio = (opt_mul - min_mul) / mul_span
    if denom_arg <= 0.0 or num_ratio <= 0.0 or mul_span <= 0.0:
        return opt_mul, "кривая множителей вырождена — принят optMul"
    denom = math.log(denom_arg)
    if abs(denom) < 1e-12:
        return opt_mul, "кривая множителей вырождена — принят optMul"
    exponent = math.log(num_ratio) / denom
    xnorm = min(1.0, max(0.0, (max_mass - mass) / span))
    if xnorm <= 1e-12:
        ynorm = 0.0 if exponent > 0 else 1.0
    else:
        ynorm = xnorm ** exponent
    mul = min_mul + ynorm * (max_mul - min_mul)
    return mul, None


def sys_resistance(sys_pips):
    """Множитель сопротивления от пипов SYS: (sys**0.85)*0.6/(4**0.85).

    Coriolis Calculations.js:791-793 (sysResistance), снимок 2027-01-02.
    Защита: sys зажимается в [0, 4] (отрицательное основание степени
    невозможно); sysResistance(0)=0, sysResistance(4)=0.6."""
    s = max(0.0, min(4.0, float(sys_pips or 0)))
    return (s ** 0.85) * 0.6 / (4.0 ** 0.85)


def map_into_diminishing_range(min_, max_, now):
    """min + (max - min) * (now / max) — Calculations.js:1135-1137
    (mapIntoDiminishingRange), снимок 2027-01-02. Защита max == 0 → now."""
    if max_ == 0:
        return now
    return min_ + (max_ - min_) * (now / max_)


def diminishing_returns_shields(sg_mult, combined_mult):
    """Убывающая отдача бустеров щита — Calculations.js:1097-1104
    (diminishingReturnsShields), снимок 2027-01-02: max = sg_mult*0.7;
    если combined < max → mapIntoDiminishingRange(max/2, max, combined),
    иначе combined."""
    max_ = sg_mult * 0.7
    if combined_mult < max_:
        return map_into_diminishing_range(max_ / 2.0, max_, combined_mult)
    return combined_mult


def diminishing_returns_armour(mults):
    """Убывающая отдача сопротивлений брони/HRP — Calculations.js:1113-1122
    (diminishingReturnsArmour), снимок 2027-01-02: max = min(0.7, ...mults);
    combined = Π mults; diminished = mapIntoDiminishingRange(0.35, max,
    combined); если diminished < 0.7 → diminished, иначе combined.
    Защита max == 0 → combined."""
    max_ = min([0.7] + list(mults))
    combined = 1.0
    for m in mults:
        combined *= m
    if max_ == 0:
        return combined
    diminished = map_into_diminishing_range(0.35, max_, combined)
    return diminished if diminished < 0.7 else combined# ---------------------------------------------------------------------------
# Позиции фита: единый помощник чтения фактических характеристик
# ---------------------------------------------------------------------------

def effective_extra(position):
    """Разобранный extra_json позиции: если позиция явно несёт
    modified_extra/extra_modified (модифицированный модуль ступени В) — берём
    его, иначе stock extra модуля. Структура позиций В сверена по
    app/fit_tier_engineering.py (_modified_module мутирует КОЛОНКИ модуля —
    damage/mass/power/integrity/rng/falloff; поля extra_json остаются стоковыми
    и показываются диапазоном в engineering_details)."""
    if not isinstance(position, dict):
        return {}
    module = position.get("module") or {}
    for key in ("modified_extra", "extra_modified"):
        me = position.get(key) or module.get(key)
        if isinstance(me, dict) and me:
            return me
    extra = module.get("extra")
    return extra if isinstance(extra, dict) else {}


def position_value(position, key):
    """Единый помощник чтения параметра позиции: сначала колонка модуля
    (в позициях ступеней В она уже модифицирована — fit_tier_engineering),
    затем effective_extra. None — параметр отсутствует (не выдумываем)."""
    module = (position or {}).get("module") or {}
    v = module.get(key)
    if v is not None:
        return v
    return effective_extra(position).get(key)


def _position_mass(position):
    m = _num((position or {}).get("mass"))
    if m is None:
        m = _num(((position or {}).get("module") or {}).get("mass"))
    return m if m is not None else 0.0


def active_positions(positions, respect_on_off=False):
    """Установленные позиции (fitted по умолчанию True); при
    respect_on_off=True дополнительно отсеиваются выключенные в игре
    (флаг on=False). По умолчанию False — «все модули фита включены»
    (консервативная модель); для сверки с реальным Loadout игрока передавай
    True."""
    out = []
    for p in positions or []:
        if not isinstance(p, dict):
            continue
        if not p.get("fitted", True):
            continue
        if respect_on_off and p.get("on", True) is False:
            continue
        out.append(p)
    return out


def _find_by_grp(positions, grp):
    for p in positions:
        g = p.get("grp") or (p.get("module") or {}).get("grp")
        if g == grp:
            return p
    return None


def _find_all_by_grp(positions, grps):
    out = []
    for p in positions:
        g = p.get("grp") or (p.get("module") or {}).get("grp")
        if g in grps:
            out.append(p)
    return out


def _load_ship_row(ship_row_or_dict, db_path=None):
    """Словарь строки ships (ключи hull_mass_t, base_shield_mj, base_armour,
    hardness, heat_capacity, speed_ms, boost_ms, pitch_dps, roll_dps,
    yaw_dps). Если передан ship_id/имя — чтение ed.db mode=ro; корабль не
    найден/нет БД → None (честно, без выдуманных значений)."""
    if isinstance(ship_row_or_dict, dict):
        return ship_row_or_dict
    db = Path(db_path) if db_path else DEFAULT_DB_PATH
    ident = str(ship_row_or_dict or "")
    if not ident:
        return None
    try:
        con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            cols = ("id", "name", "hull_mass_t", "base_armour", "base_shield_mj",
                    "hardness", "heat_capacity", "speed_ms", "boost_ms",
                    "pitch_dps", "roll_dps", "yaw_dps")
            row = con.execute(
                "SELECT %s FROM ships WHERE id = ? OR lower(name) = lower(?) "
                "LIMIT 1" % ", ".join(cols), (ident, ident)).fetchone()
        finally:
            con.close()
    except (sqlite3.Error, OSError):
        return None
    if not row:
        return None
    return dict(zip(cols, row))


def _engines_mul_params(position):
    """(min_mass, opt_mass, max_mass, min_mul, opt_mul, max_mul) из extra
    двигателей с fallback-ключами minmulspeed/optmulspeed/maxmulspeed →
    minmul/optmul/maxmul (Module.js:779-792, getMinMul/getOptMul/getMaxMul;
    инженерный мод optmul в промилле к стоку не применяется — модифицированные
    значения ступеней В приходят через position_value/effective_extra).
    None-компонент означает «параметр в каталоге отсутствует»."""
    extra = effective_extra(position)

    def pick(speed_key, base_key):
        v = _num(extra.get(speed_key))
        if v is None:
            v = _num(extra.get(base_key))
        return v

    return (_num(extra.get("minmass")), _num(extra.get("optmass")),
            _num(extra.get("maxmass")),
            pick("minmulspeed", "minmul"), pick("optmulspeed", "optmul"),
            pick("maxmulspeed", "maxmul"))


# ---------------------------------------------------------------------------
# Секции расчёта
# ---------------------------------------------------------------------------

def _shield_section(ship, positions, sys_pips, warnings, assumptions,
                    low_gain_pp_threshold):
    """Щит: generator_mj/total_mj и сопротивления T/K/E.

    Coriolis Calculations.js:450-453 + Ship.js:303: generatorStrength =
    baseShieldStrength * mul(МАССА КОРПУСА hullMass) — НЕ общая масса фита
    (общая масса раскладки используется для скорости, не для щита!);
    бустеры аддитивно: total = generator * (1 + Σ shieldboost)
    (Calculations.js:423-451); добавки gsrp ('shieldaddition') — есть в каталоге
    (сверено в ed.db), учитываются аддитивно (shieldAddition, :443-449).
    Сопротивления: shieldMetrics 557-591 + diminishingReturnsShields
    1097-1104."""
    sec = {"generator_mj": None, "total_mj": None, "shield_addition_mj": 0.0,
           "damage_mult_no_sys": {}, "damage_mult_with_sys": {},
           "res_pct_no_sys": {}, "res_pct_with_sys": {},
           "regen": None, "brokenregen": None, "booster_hints": []}
    sg = _find_by_grp(positions, SG_GROUP)
    if sg is None:
        warnings.append("генератор щита (grp 'sg') в фите не найден — "
                        "ёмкость и сопротивления щита не рассчитаны")
        return sec
    extra = effective_extra(sg)
    sec["regen"] = _num(extra.get("regen"))
    sec["brokenregen"] = _num(extra.get("brokenregen"))

    hull_mass = _num(ship.get("hull_mass_t")) if ship else None
    base_mj = _num(ship.get("base_shield_mj")) if ship else None
    if base_mj is None:
        warnings.append("base_shield_mj корпуса пуст в каталоге — ёмкость "
                        "щита не рассчитана (не выдумывается)")
    params = (_num(extra.get("minmass")), _num(extra.get("optmass")),
              _num(extra.get("maxmass")), _num(extra.get("minmul")),
              _num(extra.get("optmul")), _num(extra.get("maxmul")))
    mul = 1.0
    curve_note = None
    if hull_mass is None:
        assumptions.append("масса корпуса hull_mass_t пуста — кривая массы "
                           "щита не применялась (mul=1), масса фита в кривую "
                           "щита НЕ подставляется (Coriolis Ship.js:303)")
    elif None in params:
        assumptions.append("у генератора щита нет полного набора параметров "
                           "кривой массы — mul=1 [ОЦЕНКА]")
    else:
        mul, curve_note = mass_curve_mul(hull_mass, *params)
        if curve_note:
            assumptions.append(curve_note)
        if hull_mass > params[2]:
            assumptions.append("масса корпуса выше maxMass генератора — "
                               "кривая упирается в плато minMul (правило "
                               "переноса Coriolis вне [minMass, maxMass])")
    if base_mj is not None:
        sec["generator_mj"] = base_mj * mul

    boosters = _find_all_by_grp(positions, (SB_GROUP,))
    boost_sum = 0.0
    for b in boosters:
        sb = _num(position_value(b, "shieldboost"))
        if sb:
            boost_sum += sb
    addition = 0.0
    for g in _find_all_by_grp(positions, (GSRP_GROUP,)):
        sa = _num(position_value(g, "shieldaddition"))
        if sa:
            addition += sa
    sec["shield_addition_mj"] = addition
    if sec["generator_mj"] is not None:
        sec["total_mj"] = (sec["generator_mj"] * (1.0 + boost_sum) + addition)

    # Сопротивления по типам (shieldMetrics 557-591).
    sg_res = {}
    booster_res = {t: 1.0 for t, _ in RES_TYPES}
    for t, key in RES_TYPES:
        r = _num(extra.get(key)) or 0.0
        sg_res[t] = r
    for b in boosters:
        for t, key in RES_TYPES:
            r = _num(position_value(b, key))
            if r is not None:
                booster_res[t] *= (1.0 - r)
    sys_mult = 1.0 - sys_resistance(sys_pips)
    for t, _key in RES_TYPES:
        sg_mult_t = 1.0 - sg_res[t]
        combined_t = sg_mult_t * booster_res[t]
        base_t = diminishing_returns_shields(sg_mult_t, combined_t)
        with_sys_t = base_t * sys_mult
        sec["damage_mult_no_sys"][t] = base_t
        sec["damage_mult_with_sys"][t] = with_sys_t
        sec["res_pct_no_sys"][t] = round(100.0 * (1.0 - base_t), 1)
        sec["res_pct_with_sys"][t] = round(100.0 * (1.0 - with_sys_t), 1)
    if boosters:
        _booster_low_gain_hints(sec, sg_res, boosters,
                                low_gain_pp_threshold)
    assumptions.append("сопротивления щита — базовый столбец без пипов SYS "
                       "(чистое сравнение модулей); при 4 пипах в SYS "
                       "множитель урона дополнительно снижается на 60% "
                       "(sysResistance(4)=0.6, Calculations.js:791-793)")
    return sec


def _booster_low_gain_hints(sec, sg_res, boosters, threshold):
    """Подсказка об «излишке бустера»: прирост сопротивления от ещё одного
    бустера того же типа меньше порога (по умолчанию 1.0 п.п.) из-за
    diminishing returns. Порог — подсказка модели, не игровой лимит."""
    for t, key in RES_TYPES:
        res_values = []
        for b in boosters:
            r = _num(position_value(b, key))
            if r is not None:
                res_values.append(r)
        if not res_values:
            continue
        typical = res_values[-1]
        sg_mult_t = 1.0 - sg_res[t]
        booster_mult = 1.0
        for r in res_values:
            booster_mult *= (1.0 - r)
        base_now = diminishing_returns_shields(sg_mult_t,
                                               sg_mult_t * booster_mult)
        base_new = diminishing_returns_shields(
            sg_mult_t, sg_mult_t * booster_mult * (1.0 - typical))
        gain_pp = 100.0 * (base_now - base_new)
        if gain_pp < threshold:
            sec["booster_hints"].append(
                "добавление ещё одного бустера типа %s даёт менее %g "
                "процентного пункта сопротивления из-за убывающей отдачи — "
                "проверь выбор другого типа сопротивления или другого модуля "
                "(порог %g п.п. — подсказка модели, не лимит игры)"
                % (t, threshold, threshold))


def _hull_section(ship, positions, bulkhead_row, warnings, assumptions):
    """Корпус/броня: armorMetrics Coriolis Calculations.js:614-695,
    снимок 2027-01-02.
    - armourBulkheads = hull_armor.bulkhead_armor(base_armour, hullboost)
      (Calculations.js:616);
    - armourReinforcement — ИЗ ДВУХ слагаемых (Calculations.js:628-631):
      1) базовый hullreinforcement модулей HRP (hr/ghrp/mahr — фактические
      grp сверены в ed.db); 2) baseArmour * hullboost модуля / 10000
      (промилле; у стока поля нет → 0);
    - total = bulkheads + reinforcement (Calculations.js:649);
    - сопротивления: diminishingReturnsArmour 1113-1122 по множителям
      выбранной брони и каждого HRP; causres — справочно (есть в
      ship_bulkheads и hr extra_json).
    Единая выбранная броня: все параметры — из ОДНОЙ строки bulkhead_row."""
    sec = {"bulkhead_armor": None, "hrp_reinforcement": 0.0,
           "total_armor": None, "res_pct": {}, "damage_mult": {},
           "hardness": None, "caus_res_pct_ref": None,
           "ehp_model_note": None}
    sec["hardness"] = _num(ship.get("hardness")) if ship else None
    base_armour = _num(ship.get("base_armour")) if ship else None
    if bulkhead_row is None:
        warnings.append("выбранная броня (bulkhead_row) не передана — прочность "
                        "и сопротивления корпуса не рассчитаны (масса брони и "
                        "её сопротивления должны считаться от ОДНОЙ строки)")
        return sec
    hullboost = _num(bulkhead_row.get("hullboost")) or 0.0
    sec["bulkhead_armor"] = hull_armor.bulkhead_armor(base_armour or 0.0,
                                                      hullboost)
    hrps = _find_all_by_grp(positions, HRP_GROUPS)
    reinforcement = 0.0
    for h in hrps:
        hr = _num(position_value(h, "hullreinforcement")) or 0.0
        hb_permille = _num(position_value(h, "hullboost")) or 0.0
        reinforcement += hr
        if base_armour is not None:
            reinforcement += hull_armor.hrp_armor(base_armour, hb_permille)
    sec["hrp_reinforcement"] = reinforcement
    if base_armour is not None:
        sec["total_armor"] = sec["bulkhead_armor"] + reinforcement
    bulk_res = {t: _num(bulkhead_row.get(key)) for t, key in RES_TYPES}
    bulk_caus = _num(bulkhead_row.get("causres"))
    for t, _key in RES_TYPES:
        armour_mult_t = 1.0 - (bulk_res[t] or 0.0)
        mults = [armour_mult_t]
        for h in hrps:
            r = _num(position_value(h, dict(RES_TYPES)[t]))
            mults.append(1.0 - (r if r is not None else 0.0))
        final_t = diminishing_returns_armour(mults)
        sec["damage_mult"][t] = final_t
        sec["res_pct"][t] = round(100.0 * (1.0 - final_t), 1)
    if bulk_caus is not None:
        mults_c = [1.0 - bulk_caus]
        for h in hrps:
            r = _num(position_value(h, "causres"))
            mults_c.append(1.0 - (r if r is not None else 0.0))
        final_c = diminishing_returns_armour(mults_c)
        sec["caus_res_pct_ref"] = round(100.0 * (1.0 - final_c), 1)
    if sec["total_armor"] is not None and any(
            m > 0 for m in sec["damage_mult"].values()):
        sec["ehp_model_note"] = (
            "приведённая прочность [МОДЕЛЬ] = total_armor / множитель урона "
            "по типу (формула HP/damage_multiplier, Calculations.js:649 — "
            "основной показатель — честная прочность Hull в каталожных "
            "единицах: %g)" % sec["total_armor"])
    assumptions.append("прочность корпуса — каталожные единицы (base_armour "
                       "корабля + hullboost брони + HRP), не «_hp» игрока")
    return sec


def _dynamics_section(ship, positions, bulkhead_row, power_stats,
                      mass_t, warnings, assumptions):
    """Скорость/буст/манёвренность от массы раскладки.

    Coriolis calcSpeed Calculations.js:270-316: speed = curNavSpdMul *
    baseSpeed при 4 пипах ENG (eng/4=1, множитель пипсов = 1); boost =
    curNavSpdMul * boost_ms (boostFactor = boost/speed, Ship.js:246 —
    эквивалентен прямому использованию ships.boost_ms). curNavSpdMul — та же кривая массы
    (291-294) с параметрами двигателей и fallback-ключами minmulspeed →
    minmul (Module.js:779-792)."""
    sec = {"mass_t": None, "speed_ms": None, "boost_ms": None,
           "eng_pips": 4, "maneuver_index": None, "maneuver_pct": None,
           "above_opt_mass_t": None, "cur_nav_spd_mul": None}
    sec["mass_t"] = mass_t
    engines = _find_by_grp(positions, THR_GROUP)
    if engines is None:
        warnings.append("двигатели (grp 't') в фите не найдены — скорость и "
                        "буст не рассчитаны")
        return sec
    params = _engines_mul_params(engines)
    if None in params[:3] or None in params[3:]:
        assumptions.append("у двигателей нет полного набора параметров кривой "
                           "массы (minmass/optmass/maxmass/minmul/optmul/"
                           "maxmul) — скорость не рассчитана")
        return sec
    mul, curve_note = mass_curve_mul(mass_t if mass_t is not None
                                     else params[1], *params)
    if curve_note:
        assumptions.append(curve_note)
    sec["cur_nav_spd_mul"] = mul
    sec["above_opt_mass_t"] = (round(mass_t - params[1], 2)
                               if mass_t is not None else None)
    if mass_t is not None:
        if mass_t > params[2]:
            warnings.append(
                "масса фита %g т больше максимальной массы двигателей %g т — "
                "множитель скорости упёрся в плато minMul=%g, разгон ниже "
                "номинала [ОЦЕНКА]" % (mass_t, params[2], params[3]))
        elif mass_t > params[1]:
            warnings.append(
                "масса фита %g т выше оптимальной массы двигателей %g т — "
                "скорость будет ниже оптимума (множитель %g вместо %g) "
                "[ОЦЕНКА]" % (mass_t, params[1], round(mul, 3),
                              params[4]))
    base_speed = _num(ship.get("speed_ms")) if ship else None
    boost_speed = _num(ship.get("boost_ms")) if ship else None
    if base_speed is not None and base_speed > 0:
        sec["speed_ms"] = round(mul * base_speed, 1)
    else:
        sec["speed_ms"] = None
        assumptions.append("ships.speed_ms пуст/неpositive — скорость не "
                           "рассчитана (не выдумывается)")
    if boost_speed is not None and boost_speed > 0:
        sec["boost_ms"] = round(mul * boost_speed, 1)
    sec["maneuver_index"] = mul
    sec["maneuver_pct"] = round((mul - 1.0) * 100.0, 1)
    assumptions.append(_MANEUVER_NOTE)
    if ship:
        ref = []
        for k, label in (("pitch_dps", "pitch"), ("roll_dps", "roll"),
                         ("yaw_dps", "yaw")):
            v = _num(ship.get(k))
            if v is not None:
                ref.append("%s=%g°/с" % (label, v))
        if ref:
            assumptions.append("заводские базовые угловые скорости корпуса "
                               "(не зависят от фита в этой модели, справочно): "
                               + ", ".join(ref))
    return sec


def _weapons_section(positions, ship, power_stats, wep_pips, warnings,
                     assumptions, power_distributor_module=None,
                     db_path=None):
    """DPS через fit_damage_base/combat_math по ФАКТИЧЕСКИМ характеристикам
    позиций (в ступенях В колонки damage/clip-соседи уже модифицированы —
    fit_tier_engineering._modified_module), и WEP-конденсатор по точным
    формулам Coriolis:
    - timeToDrainWep Calculations.js:1036-1056: seps по циклу
      (clip*distdraw)/(clip*fireint+reload) для снарядного оружия
      (тождество строки 1042 при rof=1/fireint: JS (clip*eps/rof)/(clip/rof+
      reload), eps=distdraw*rof — Module.js:930-936 getEps); непрерывный луч
      (без clip/fireint) → seps = distdraw;
    - wepRechargeRate Calculations.js:813-815: wep_rate = weprate *
      (wep_pips/4)**1.1 (при 4 пипах = weprate);
    - drain = total_seps - wep_rate <= 0 → ∞ («зарядка перекрывает расход»);
      иначе wepcap / drain.
    В каталоге ed.db у оружия используется 'fireint' (ключ 'rof' встречается
    только у axmr/ggc и со значением None — сверено 2027-01-02); если rof
    всё-таки положителен, он используется как 1/fireint."""
    sec = {"base_dps": 0.0, "per_type_dps": {}, "wep_capacity_mj": None,
           "wep_rate_mw": None, "total_seps": 0.0,
           "sustained_fire_seconds": None, "infinite_fire": False,
           "wep_note": None, "heat_thermload_sum": 0.0,
           "heat_ratio_to_baseline": None, "heat_note": _HEAT_NOTE}
    dmg = fit_damage_base.aggregate_damage_base(positions, db_path=db_path)
    sec["base_dps"] = dmg.total_base_dps
    sec["per_type_dps"] = dict(dmg.per_type)
    for w in dmg.warnings:
        warnings.append(str(w))

    # Расход энергии по стволам (timeToDrainWep 1036-1056).
    total_seps = 0.0
    for p in positions:
        extra = combat_math._module_extra(p, db_path)
        distdraw = _num(extra.get("distdraw"))
        if not distdraw or distdraw <= 0:
            continue
        module = p.get("module") or {}
        dps, _reason = combat_math._sustained_dps(module, extra)
        if not dps or dps <= 0:
            continue
        rof = _num(extra.get("rof"))
        fireint = _num(extra.get("fireint"))
        rps = None
        if rof and rof > 0:
            rps = rof
        elif fireint and fireint > 0:
            rps = 1.0 / fireint
        clip_v = extra.get("clip")
        clip = int(clip_v) if isinstance(clip_v, (int, float)) \
            and not isinstance(clip_v, bool) and int(clip_v) >= 1 else None
        if clip is not None and rps is not None:
            reload_s = _num(extra.get("reload")) or 0.0
            cycle = clip * (1.0 / rps) + reload_s
            if cycle > 0:
                total_seps += (clip * distdraw) / cycle
                continue
        total_seps += distdraw
    sec["total_seps"] = round(total_seps, 3)

    pd_info = None
    if isinstance(power_distributor_module, dict):
        pd_ex = power_distributor_module.get("extra") or power_distributor_module
        pd_info = {"weprate": _num(pd_ex.get("weprate")),
                   "wepcap": _num(pd_ex.get("wepcap"))}
    elif isinstance(power_stats, dict) and isinstance(power_stats.get("pd_info"), dict):
        pd_info = power_stats["pd_info"]
    weprate = _num((pd_info or {}).get("weprate")) if pd_info else None
    wepcap = _num((pd_info or {}).get("wepcap")) if pd_info else None
    if weprate is None or wepcap is None:
        sec["wep_note"] = "нет данных распределителя WEP (wepcap/weprate) — время непрерывного огня не рассчитано"
        return sec
    wep_rate = weprate * (max(0.0, float(wep_pips)) / 4.0) ** 1.1
    sec["wep_capacity_mj"] = wepcap
    sec["wep_rate_mw"] = round(wep_rate, 3)
    drain = total_seps - wep_rate
    if drain <= 0:
        sec["infinite_fire"] = True
        sec["sustained_fire_seconds"] = None
        sec["wep_note"] = ("∞ — зарядка конденсатора перекрывает расход "
                           "стрельбы (при %g пипах WEP)" % wep_pips)
    else:
        sec["sustained_fire_seconds"] = round(wepcap / drain, 1)
    assumptions.append(MODEL_TAG + ": время непрерывного огня — все "
                       "рассчитываемые стволы стреляют одновременно без пауз")
    return sec


def _practicality_section(positions, ship, mass_t, warnings, assumptions):
    """Трюм и проверки совместимости.

    Ключ вместимости Cargo Rack (grp 'cr') в ed.db — 'cargo' (сверено
    скриптом чтения БД mode=ro 2027-01-02: SELECT name, extra_json FROM
    modules WHERE grp='cr'). Сумма cargo установленных стоек =
    cargo_capacity_t. Если поля нет — честно None. Группы контроллеров
    лимпетов (сверено: cc/dtl/fx/hb/mlc и др. по имени 'Limpet Controller')
    и рефайнери (grp 'rf') — предупреждение при пустом трюме."""
    sec = {"cargo_capacity_t": None, "cargo_t": 0.0, "cargo_warning": None}
    racks = _find_all_by_grp(positions, (CR_GROUP,))
    capacity = 0.0
    capacity_known = True
    for r in racks:
        cargo = _num(position_value(r, "cargo"))
        if cargo is None:
            capacity_known = False
            continue
        capacity += cargo
    if not racks:
        sec["cargo_capacity_t"] = 0.0
    else:
        sec["cargo_capacity_t"] = capacity if capacity_known else None
    if not capacity_known:
        warnings.append("у грузовых стоек нет ключа вместимости 'cargo' в "
                        "каталоге — вместимость трюма не определена "
                        "(не выдумывается)")
    cargo_loaded = 0.0
    for p in positions:
        c = _num(p.get("cargo_t"))
        if c:
            cargo_loaded += c
    sec["cargo_t"] = round(cargo_loaded, 1)

    has_limpet_or_refinery = False
    for p in positions:
        module = p.get("module") or {}
        name = str(module.get("name") or p.get("label") or "").lower()
        grp = p.get("grp") or module.get("grp")
        if grp == REFINERY_GRP or ("limpet" in name and "controller" in name):
            has_limpet_or_refinery = True
            break
    if has_limpet_or_refinery and (sec["cargo_capacity_t"] or 0) <= 0:
        sec["cargo_warning"] = (
            "В фите стоят контроллеры лимпетов/рефайнери, но нет грузовых "
            "стоек с вместимостью трюма — лимпетам и добываемым материалам "
            "нужно место в трюме (проверь наличие Cargo Rack и его размер)")
        warnings.append(sec["cargo_warning"])
    return sec


def _mass_total_t(ship, positions, bulkhead_row, power_stats, fuel_t):
    """Масса раскладки: power_stats.mass_total_t (включает базовые системы),
    иначе hull_mass + масса брони + Σ масс модулей фита. Плюс fuel_t (по
    умолчанию 0.0 — сухая масса)."""
    if isinstance(power_stats, dict):
        mt = _num(power_stats.get("mass_total_t"))
        if mt is not None:
            return mt + fuel_t
    hull = _num(ship.get("hull_mass_t")) if ship else None
    if hull is None:
        return None
    total = hull
    if bulkhead_row is not None:
        bm = _num(bulkhead_row.get("mass"))
        if bm:
            total += bm
    for p in positions:
        total += _position_mass(p)
    return total + fuel_t


def compute_ship_fit_stats(ship_row_or_dict, positions, *,
                           core_modules_info=None, bulkhead_row=None,
                           power_stats=None, power_summary=None,
                           sys_pips=0, wep_pips=4, respect_on_off=False,
                           fuel_t=0.0, baseline_thermload=None,
                           power_distributor_module=None,
                           low_gain_pp_threshold=LOW_GAIN_PP_THRESHOLD,
                           db_path=None):
    """Полный пересчёт характеристик корабля для фита/Loadout (заказ W2-J4,
    DOD п.9 WAVE-2.md §2.2).

    ship_row_or_dict — словарь строки ships (hull_mass_t, base_shield_mj,
    base_armour, hardness, heat_capacity, speed_ms, boost_ms) или ship_id/
    имя — строка читается из ed.db mode=ro. positions — позиции фита
    (формат fit_engine.build_fit; в позициях ступеней В модуль уже несёт
    модифицированные колонки — см. effective_extra/position_value).
    bulkhead_row — ОДНА строка ship_bulkheads (mass/hullboost/kinres/
    thermres/explres/causres) — единая выбранная броня для массы, прочности
    и сопротивлений. power_stats — результат fit_engine.compute_power_stats
    (mass_total_t, pd_info). sys_pips/wep_pips — пипсы для показателей с
    SYS и WEP. respect_on_off — True: выключенные в игре модули (on=False)
    не дают пассивных бонусов щита/брони; False (по умолчанию) — «все модули
    фита включены». fuel_t — топливо в массе (0.0 — сухая масса, см.
    _DRY_MASS_NOTE). Возвращает dict: shield/hull/dynamics/weapons/
    practicality/warnings/assumptions."""
    warnings: list = []
    assumptions: list = []
    ship = _load_ship_row(ship_row_or_dict, db_path=db_path)
    if ship is None:
        warnings.append("данные корабля не найдены (ship_row не передан и "
                        "ship_id не читается из ed.db) — характеристики "
                        "считаются по имевшимся данным, отсутствующие не "
                        "выдумываются")
        ship = {}
    if not isinstance(power_stats, dict) and isinstance(power_summary, dict):
        power_stats = power_summary
    active = active_positions(positions, respect_on_off)
    assumptions.append(
        "режим учёта выключенных модулей: %s" % (
            "выключенные (on=False) НЕ учитываются" if respect_on_off
            else "все модули фита считаются включёнными (respect_on_off=False)"))
    assumptions.append(ESTIMATE_TAG + " " + _DRY_MASS_NOTE)

    mass_t = _mass_total_t(ship, active, bulkhead_row, power_stats, fuel_t)

    shield = _shield_section(ship, active, sys_pips, warnings, assumptions,
                             low_gain_pp_threshold)
    hull = _hull_section(ship, active, bulkhead_row, warnings, assumptions)
    dynamics = _dynamics_section(ship, active, bulkhead_row, power_stats,
                                 mass_t, warnings, assumptions)
    weapons = _weapons_section(active, ship, power_stats, wep_pips, warnings,
                               assumptions,
                               power_distributor_module=power_distributor_module,
                               db_path=db_path)
    practicality = _practicality_section(active, ship, mass_t, warnings,
                                         assumptions)

    total_thermload = 0.0
    for p in active:
        tl = _num(effective_extra(p).get("thermload"))
        if tl and tl > 0:
            total_thermload += tl
    weapons["heat_thermload_sum"] = round(total_thermload, 2)
    if baseline_thermload and baseline_thermload > 0 and total_thermload > 0:
        weapons["heat_ratio_to_baseline"] = round(
            total_thermload / float(baseline_thermload), 3)
    if ship and _num(ship.get("heat_capacity")) is not None:
        assumptions.append("базовая теплоёмкость корпуса heat_capacity=%g "
                           "(справочно; абсолютный нагрев модель не считает)"
                           % _num(ship.get("heat_capacity")))
    assumptions.append(_HEAT_NOTE)
    assumptions.append(
        "скорость посчитана при 4 пипах в ENG и сухой массе раскладки; "
        "общая масса раскладки используется для скорости/буста, а ёмкость "
        "щита — от базовой массы корпуса hull_mass_t (Coriolis Calculations."
        "js:450, Ship.js:303)")
    if core_modules_info is not None:
        assumptions.append("базовые модули ядра учтены через power_stats/"
                           "core_modules_info (масса и распределитель WEP)")
    return {"shield": shield, "hull": hull, "dynamics": dynamics,
            "weapons": weapons, "practicality": practicality,
            "warnings": warnings, "assumptions": assumptions,
            "estimate_tag": ESTIMATE_TAG}


# ---------------------------------------------------------------------------
# Сравнение двух расчётов «Loadout ↔ Ступень/Фит»
# ---------------------------------------------------------------------------

def _fmt_num(v, nd=1):
    """Число с пробелами-разделителями тысяч («1 234,5» → «1234.5» с
    пробелом в разрядах); None → «—»; минус — U+2212."""
    if v is None:
        return "—"
    try:
        s = ("%.*f" % (nd, float(v)))
    except (TypeError, ValueError):
        return "—"
    int_part, _, frac = s.partition(".")
    neg = int_part.startswith("-")
    if neg:
        int_part = int_part[1:]
    grouped = "{:,}".format(int(int_part)).replace(",", " ")
    out = grouped + ("." + frac if frac else "")
    return ("−" if neg else "") + out


def _fmt_signed(v, nd=1):
    if v is None:
        return "—"
    s = _fmt_num(abs(v), nd)
    if v > 0:
        return "+" + s
    if v < 0:
        return "−" + s
    return s


def _fmt_pct_value(pct):
    """Сопротивление в процентах: «+40%» / «−20% (уязвимость)»."""
    if pct is None:
        return "—"
    if pct < 0:
        return "−%g%% (уязвимость)" % abs(pct)
    return "+%g%%" % pct


def _compare_rows(stats_a, stats_b, label_a, label_b):
    """Строки (метрика_ru, значение_a, значение_b, дельта, дельта_pct,
    примечание) по основным показателям. Дельта сопротивлений — В
    ПРОЦЕНТНЫХ ПУНКТАХ («п.п.»), не «% от %» (DOD п.9)."""
    rows = []
    rows.append(("Сравнение", label_a, label_b, "—", "—",
                 "дельта B−A; сопротивления — в процентных пунктах (п.п.)"))

    def _num_row(metric, a, b, nd=1, note="", unit=""):
        da = db = None
        try:
            da = float(a) if a is not None else None
            db = float(b) if b is not None else None
        except (TypeError, ValueError):
            pass
        delta = _fmt_signed(db - da, nd) if (da is not None and db is not None) else "—"
        if da not in (None, 0) and db is not None:
            pct = (db - da) / abs(da) * 100.0
            delta_pct = _fmt_signed(pct, 1) + "%"
        else:
            delta_pct = "—"
        rows.append((metric,
                     _fmt_num(a, nd) + unit, _fmt_num(b, nd) + unit,
                     delta, delta_pct, note))

    def _pct_row(metric, a, b, note=""):
        delta = (_fmt_signed(b - a, 1) + " п.п.") if (a is not None and b is not None) else "—"
        rows.append((metric, _fmt_pct_value(a), _fmt_pct_value(b),
                     delta, "—", note))

    sh_a, sh_b = stats_a.get("shield") or {}, stats_b.get("shield") or {}
    _num_row("Ёмкость щита, МДж", sh_a.get("total_mj"), sh_b.get("total_mj"),
             nd=0, note=MODEL_TAG)
    for t, label in (("T", "термический"), ("K", "кинетический"),
                     ("E", "взрывной")):
        _pct_row("Сопротивление щита (%s), %%" % label,
                 (sh_a.get("res_pct_no_sys") or {}).get(t),
                 (sh_b.get("res_pct_no_sys") or {}).get(t),
                 "дельта в процентных пунктах; без пипов SYS")
    hu_a, hu_b = stats_a.get("hull") or {}, stats_b.get("hull") or {}
    _num_row("Прочность корпуса (ед. каталога)",
             hu_a.get("total_armor"), hu_b.get("total_armor"), nd=0)
    for t, label in (("T", "термический"), ("K", "кинетический"),
                     ("E", "взрывной")):
        _pct_row("Сопротивление корпуса (%s), %%" % label,
                 (hu_a.get("res_pct") or {}).get(t),
                 (hu_b.get("res_pct") or {}).get(t),
                 "дельта в процентных пунктах")
    dy_a, dy_b = stats_a.get("dynamics") or {}, stats_b.get("dynamics") or {}
    _num_row("Масса, т", dy_a.get("mass_t"), dy_b.get("mass_t"), nd=1,
             note="сухая масса без топлива (" + ESTIMATE_TAG + ")")
    _num_row("Скорость (4 пипса ENG), м/с", dy_a.get("speed_ms"),
             dy_b.get("speed_ms"), nd=0, note=MODEL_TAG)
    _num_row("Скорость буста, м/с", dy_a.get("boost_ms"),
             dy_b.get("boost_ms"), nd=0, note=MODEL_TAG)
    wp_a, wp_b = stats_a.get("weapons") or {}, stats_b.get("weapons") or {}
    for t, label in (("T", "термический"), ("K", "кинетический"),
                     ("E", "взрывной")):
        _num_row("Базовый DPS (%s)" % label,
                 (wp_a.get("per_type_dps") or {}).get(t),
                 (wp_b.get("per_type_dps") or {}).get(t), nd=1,
                 note="по fit_damage_base, без резистов цели")
    _num_row("Ёмкость WEP-конденсатора, МДж", wp_a.get("wep_capacity_mj"),
             wp_b.get("wep_capacity_mj"), nd=0)
    t_a, t_b = wp_a.get("sustained_fire_seconds"), wp_b.get("sustained_fire_seconds")
    if wp_a.get("infinite_fire") or wp_b.get("infinite_fire"):
        note_a = "∞ (зарядка перекрывает расход)" if wp_a.get("infinite_fire") else _fmt_num(t_a)
        note_b = "∞ (зарядка перекрывает расход)" if wp_b.get("infinite_fire") else _fmt_num(t_b)
        rows.append(("Непрерывный огонь от WEP, с", note_a, note_b, "—", "—",
                     "∞ — зарядка конденсатора перекрывает расход стрельбы"))
    else:
        _num_row("Непрерывный огонь от WEP, с", t_a, t_b, nd=1,
                 note=MODEL_TAG + ": всё оружие без пауз")
    _num_row("Трюм, т", (stats_a.get("practicality") or {}).get("cargo_capacity_t"),
             (stats_b.get("practicality") or {}).get("cargo_capacity_t"),
             nd=1)
    _num_row("Тепловая нагрузка (Σ thermload)", wp_a.get("heat_thermload_sum"),
             wp_b.get("heat_thermload_sum"), nd=1,
             note="сравнительный индекс к сравниваемому фиту; " + ESTIMATE_TAG)
    return rows


def compare_two_fit_stats(stats_a, stats_b, label_a, label_b):
    """Строки сравнения «A ↔ B» для таблицы/диалога: список кортежей
    (метрика_ru, значение_a, значение_b, дельта, дельта_pct, примечание).
    Значения — готовые русские строки с разделителями тысяч; дельта
    сопротивлений — в процентных пунктах («п.п.»); числа с знаком «−/+»
    (U+2212/U+002B). app/fit_compare.py не дублируется и не меняется."""
    rows = _compare_rows(stats_a, stats_b, label_a, label_b)
    return [(metric, va, vb, delta, dpct, note)
            for (metric, va, vb, delta, dpct, note) in rows]