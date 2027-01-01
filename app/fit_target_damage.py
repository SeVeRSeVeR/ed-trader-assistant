"""app/fit_target_damage.py — приведённый (эффективный) DPS фита по щитам и
корпусу цели по формулам Coriolis (заказ W2-J5,
instructions/2027-01-02-fit-tiers/WAVE-2.md §3.1).

Источники формул — instructions/2027-01-02-fit-tiers/ref/Calculations.js
(сверено дословно, строки указаны по этому файлу):
- armourMultiple = piercing >= hardness ? 1 : piercing/hardness — строка 981
  (множитель действует ТОЛЬКО по корпусу) и умножается на ВСЕ типы корпуса,
  включая абсолютный 'A' — строка 989;
- урон каждого орудия разлагается только на 4 типа T/K/E/A; ключ 'X'
  (ксено-компонента) в сумму урона по обычной цели НЕ входит — строки 974–1012;
- вклад по щиту: dps * доля_t * opponentShields.<t>.total, где <t>.total =
  sg_mult_t * (1 - sysResistance(sys)) — строки 557–590 и 533–538; для типа A:
  total = 1 - sysResistance(sys) — строки 533–538 и 988 (процентные резисты
  генератора на A не действуют);
- вклад по корпусу: dps * доля_t * armourMultiple * opponentArmour.<t>.total,
  где для A total = 1 — строки 654–657 и 989 (процентные резисты брони на A не
  действуют, но armourMultiple — да);
- sysResistance(sys) = (sys ** 0.85) * 0.6 / (4 ** 0.85) — строка 792
  (sysResistance(0) = 0.0, sysResistance(4) = 0.6);
- спад урона от дистанции — строки 966–971: применяется только при заданной
  дистанции боя engagement_m и у оружия есть falloff и rng: при
  engagement_m > falloff и rng > falloff
  dropoff = 1 - min((engagement_m - falloff) / (rng - falloff), 1.0),
  умножается на sDps орудия; по умолчанию engagement_m=None — расчёт на
  эффективной дистанции без спада (пометка в assumptions).

Вывод стоковых множителей цели (профиль 'stock_hull': без бустеров щита и без
HRP — доказанные частные случаи из DOD):
- Щит без бустеров (shieldMetrics строки 557–590 + diminishingReturnsShields
  строки 1097–1103): combined_t = sg_mult_t, max_t = sg_mult_t * 0.7. Условие
  combined_t < max_t (т.e. sg < 0.7*sg) ложно для любого положительного
  sg_mult_t → возвращается ровно sg_mult_t. Значит множитель урона по щиту
  цели без бустеров = (1 - sg_res_t) × (1 - sysResistance(target_sys_pips));
  для типа A резист генератора не применяется: ровно (1 - sysResistance)
  (строка 988). Примеры из БД: kinres=0.4 → 0.6, thermres=-0.2 → 1.2,
  explres=0.5 → 0.5. При target_sys_pips=0 (по умолчанию) множитель A = 1.0.
- Броня без HRP (armourMetrics строки 660–685 + diminishingReturnsArmour
  строки 1113–1121): список множителей из одного элемента m_t = 1 - bulkhead_res_t,
  combined = m_t, max_a = min(0.7, m_t). Если 0 <= m_t <= 0.7:
  diminished = mapIntoDiminishingRange(0.35, m_t, m_t) = 0.35 + (m_t - 0.35) = m_t
  → возвращается m_t. Если m_t > 0.7: diminished = 0.35 + (0.7 - 0.35)*(m_t/0.7)
  = 0.35 + 0.5*m_t > 0.7 → условие diminished < 0.7 ложно → else возвращает
  combined = m_t. В обоих случаях итоговый множитель урона по броне цели без HRP
  равен просто m_t = 1 - bulkhead_res_t (пример Lightweight Alloy из БД:
  kinres=-0.2 → 1.2, thermres=0.0 → 1.0, explres=-0.4 → 1.4). Для типа A:
  bulkheads = 1 (строки 654–657).

Боекомплект (DOD п.3): full_ammo_fire_seconds орудия — это «время огня одного
ствола всем боекомплектом с перезарядками, без синтеза и станции»:
mags = ceil(ammo / clip) (при clip >= 1, иначе 1); время = ammo * fireint
(при fireint > 0, иначе None) + max(0, mags - 1) * reload (паузы между
магазинами; после последнего патрона перезарядка не нужна). НИКАКИХ
«TTK/времени убийства цели» в модуле не рассчитывается.

Контракт: без Qt и без сети; ed.db только чтение (mode=ro). Сопротивления цели
НЕ зашиты числами: hardness/base_shield_mj — таблица ships; стоковая броня —
минимальная масса строка ship_bulkheads; стоковый щит — модуль grp='sg' класса
слота щит-генератора (см. _find_sg_slot) рейтинга 'E' (fallback — минимальный
доступный рейтинг с пометкой в assumptions). Слот щит-генератора у корпуса в
таблице ship_slots не именуется явно (у Vulture generic-внутренний
Slot01_Size5 класса 5 — подтверждено defaults coriolis-data: стоковый SG 5E).

Оружие фита: позиции fitted=True с damagedist; шахтёрские/небоевые группы
исключаются по набору fit_damage_base.MINING_NONCOMBAT_GROUPS (импорт, не
дублирование). Базовый цикличный DPS — готовая combat_math._sustained_dps
(app/combat_math.py:113), формула цикла не дублируется.
"""
from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path

from app import combat_math, fit_damage_base
from app.paths import project_root

DEFAULT_DB_PATH = project_root() / "knowledge" / "ed.db"

# Корабль-цель по умолчанию для сравнительных оценок фита проекта.
DEFAULT_TARGET_SHIP_ID = "vulture"

PROFILE_STOCK_HULL = "stock_hull"
PROFILE_LABEL_RU = ("цель в стоковом оснащении защиты без учёта бустеров "
                    "игрока-противника")

# Типы урона по обычной цели (Calculations.js:974–1012): T/K/E + абсолютный A.
DAMAGE_TYPES = ("T", "K", "E", "A")

# Порядок рейтингов «от заводского стокового E к максимуму» (fallback для SG).
_RATING_FALLBACK_ORDER = ("E", "D", "C", "B", "A")

_X_INFO = ("у части оружия есть ксено-компонент X — в DPS против обычных "
           "кораблей он не прибавлялся (в Coriolis ключ X не входит в суммы "
           "по обычным целям)")

_ASSUMPTION_BOOSTERS = ("Модель по каталожному стоку защиты цели без её "
                        "бустеров/пипсов — в реальном бою у цели могут быть "
                        "бустеры и пипсы в SYS.")
_ASSUMPTION_MANEUVERS = ("Без учёта промахов, манёвров цели и длительности "
                         "ракурса стрельбы — сравнительная оценка, а не "
                         "обещание времени боя.")
_ASSUMPTION_ENERGY_AMMO = ("Для энергетического оружия боекомплект не "
                           "ограничен магазинами — ограничен конденсатором "
                           "WEP и нагревом.")


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _sys_resistance(sys_pips) -> float:
    """sysResistance(sys) = (sys**0.85)*0.6/(4**0.85) — Calculations.js:792.
    sysResistance(0)=0.0, sysResistance(4)=0.6."""
    return (max(0.0, float(sys_pips)) ** 0.85) * 0.6 / (4 ** 0.85)


def _ro_connect(db_path=None) -> sqlite3.Connection:
    db = Path(db_path) if db_path else DEFAULT_DB_PATH
    return sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)


def _find_sg_slot(con: sqlite3.Connection, ship_id: str):
    """Класс и имя слота щит-генератора корпуса (ship_slots, mode=ro).

    Явного слота с именем 'sg'/'Shield' в ship_slots нет ни у одного корпуса —
    щит-генератор ставится в generic-внутренний слот (eligible_json пуст).
    Берётся старший generic-внутренний слот (при равенстве — первый по
    slot_index): у Vulture это Slot01_Size5 класса 5, чем подтверждают и
    defaults coriolis-data (стоковый SG там — модуль id '4e' = класс 5, E).
    Возвращает (slot_class, slot_name) или (None, None)."""
    rows = con.execute(
        "SELECT slot_index, slot_name, slot_class, eligible_json FROM ship_slots "
        "WHERE ship = ? AND slot_category = 'internal' ORDER BY slot_index",
        (ship_id,)).fetchall()
    generic = [r for r in rows if not r[3]]
    pool = generic or rows
    if not pool:
        return None, None
    best = max(pool, key=lambda r: (int(r[2] or 0), -int(r[0])))
    return int(best[2] or 0), best[1]


def _find_sg_module(con: sqlite3.Connection, sg_class):
    """Стоковый генератор щита: grp='sg', класс слота, рейтинг 'E' (заводской
    стоковый рейтинг систем — тот же принцип, что fit_engine.compute_power_stats
    для базовых систем). Fallback: минимальный доступный рейтинг класса (E —
    низшая ступень) с пометкой в assumptions. Возвращает
    (row|None, rating_fallback_used: bool)."""
    if not sg_class:
        return None, False
    rows = con.execute(
        "SELECT symbol, name, class, rating, extra_json FROM modules "
        "WHERE grp = 'sg' AND class = ? ORDER BY rating", (sg_class,)).fetchall()
    if not rows:
        return None, False
    exact = [r for r in rows if str(r[3]) == "E"]
    if exact:
        return exact[0], False
    order = {r: i for i, r in enumerate(_RATING_FALLBACK_ORDER)}
    rows.sort(key=lambda r: (order.get(str(r[3]), len(order)), str(r[3])))
    return rows[0], True
def _fetch_target_profile(target_ship_id: str, db_path=None) -> dict:
    """Данные цели из ed.db (только mode=ro), без зашитых чисел:
    ships (id/name/hardness/base_shield_mj), стоковая броня — минимальная масса
    строка ship_bulkheads (запрос DOD п.1), класс слота SG и модуль SG этого
    класса рейтинга 'E'."""
    con = _ro_connect(db_path)
    try:
        ship = con.execute(
            "SELECT id, name, hardness, base_shield_mj FROM ships "
            "WHERE lower(id) = lower(?) LIMIT 1", (str(target_ship_id),)).fetchone()
        if ship is None:
            raise ValueError("цель «%s» не найдена в таблице ships ed.db "
                             "(расчёт по выдуманной цели не выполняется)" % target_ship_id)
        bh = con.execute(
            "SELECT name, mass, hullboost, kinres, thermres, explres "
            "FROM ship_bulkheads WHERE ship_id = ? "
            "ORDER BY mass ASC, hullboost ASC LIMIT 1", (ship[0],)).fetchone()
        sg_class, sg_slot_name = _find_sg_slot(con, ship[0])
        sg_row, sg_fallback = _find_sg_module(con, sg_class)
    finally:
        con.close()
    sg_extra = {}
    sg_label = None
    if sg_row is not None:
        try:
            sg_extra = json.loads(sg_row[4]) if sg_row[4] else {}
        except ValueError:
            sg_extra = {}
        sg_label = "%s %d%s (%s)" % (sg_row[1] or "Shield Generator",
                                     int(sg_row[2] or 0), sg_row[3], sg_row[0])
    return {
        "id": ship[0], "name": ship[1], "hardness": ship[2],
        "base_shield_mj": ship[3],
        "bulkhead": {"name": bh[0] if bh else None, "mass": bh[1] if bh else None,
                     "hullboost": bh[2] if bh else None, "kinres": bh[3] if bh else None,
                     "thermres": bh[4] if bh else None, "explres": bh[5] if bh else None},
        "sg_class": sg_class, "sg_slot_name": sg_slot_name,
        "sg_label": sg_label, "sg_extra": sg_extra, "sg_fallback_rating": sg_fallback,
    }


def _stock_mults(target: dict, sys_pips) -> tuple[dict, dict]:
    """Стоковые множители урона цели (без бустеров и HRP) — вывод в docstring
    модуля; строки Calculations.js 557–590/1097–1103 (щит) и 660–685/1113–1121
    (броня). Возвращает (shield_mult, hull_mult) по ключам T/K/E/A."""
    sys_mult = 1.0 - _sys_resistance(sys_pips)
    sg = target.get("sg_extra") or {}
    bh = target.get("bulkhead") or {}
    shield = {"A": sys_mult}
    hull = {"A": 1.0}
    for t, sg_key, bh_key in (("T", "thermres", "thermres"),
                              ("K", "kinres", "kinres"),
                              ("E", "explres", "explres")):
        sg_res = sg.get(sg_key)
        shield[t] = (1.0 - float(sg_res)) * sys_mult if _num(sg_res) else 1.0 * sys_mult
        bh_res = bh.get(bh_key)
        hull[t] = 1.0 - float(bh_res) if _num(bh_res) else 1.0
    return shield, hull


def _full_ammo_fire_seconds(ammo: int, extra: dict):
    """Время огня ОДНОГО ствола всем боекомплектом с перезарядками, без
    синтеза и станции (DOD п.3): ammo*fireint + max(0, mags-1)*reload,
    mags = ceil(ammo/clip) при clip>=1 (иначе 1). None — при fireint<=0."""
    clip = extra.get("clip")
    clip_n = int(clip) if _num(clip) and int(clip) >= 1 else 1
    fireint = extra.get("fireint")
    if not _num(fireint) or fireint <= 0:
        return None
    reload_s = extra.get("reload")
    reload_n = float(reload_s) if _num(reload_s) and reload_s > 0 else 0.0
    mags = math.ceil(ammo / clip_n)
    return round(ammo * float(fireint) + max(0, mags - 1) * reload_n, 4)


def compute_target_damage(positions, *, target_ship_id=None, target_sys_pips=0,
                          engagement_m=None, db_path=None,
                          profile=PROFILE_STOCK_HULL) -> dict:
    """Приведённый DPS фита по щитам и корпусу цели (формулы — в docstring
    модуля и здесь: Calculations.js 981, 988–989, 533–538, 654–657, 966–971,
    974–1012, 557–590, 1097–1103, 660–685, 1113–1121, 792).

    positions — список позиций фита (формат fit_engine.build_fit); учитываются
    fitted=True с damagedist, шахтёрские группы (fit_damage_base.
    MINING_NONCOMBAT_GROUPS) исключаются с предупреждением. sDps — через
    combat_math._sustained_dps. target_ship_id — корпус-цель (по умолчанию
    'vulture'); профиль цели по умолчанию 'stock_hull'. engagement_m=None —
    расчёт без спада урона от дистанции (пометка в assumptions).
    Возвращает словарь: target, effective_dps_vs_shields, effective_dps_vs_hull,
    shield_by_type, hull_by_type, per_weapon, total_ammo_units, x_info,
    warnings, assumptions. Никакого «TTK/времени убийства» — только DPS."""
    if profile != PROFILE_STOCK_HULL:
        raise ValueError("неизвестный профиль цели «%s» (поддерживается '%s')"
                         % (profile, PROFILE_STOCK_HULL))
    ship_id = str(target_ship_id or DEFAULT_TARGET_SHIP_ID)
    target = _fetch_target_profile(ship_id, db_path)
    hardness = float(target["hardness"]) if _num(target["hardness"]) else 0.0
    shield_m, hull_m = _stock_mults(target, target_sys_pips)

    warnings: list = []
    assumptions: list = [
        "[МОДЕЛЬ] %s: стоковая броня «%s», стоковый генератор щита «%s» "
        "(слот SG: %s, класс %s) — данные ed.db, не игровым замером."
        % (PROFILE_LABEL_RU,
           (target["bulkhead"] or {}).get("name") or "?",
           target["sg_label"] or "не найден в ed.db",
           target["sg_slot_name"] or "?", target["sg_class"]),
        _ASSUMPTION_BOOSTERS,
        _ASSUMPTION_MANEUVERS,
    ]
    if target["sg_fallback_rating"]:
        assumptions.append(
            "Модуля рейтинга 'E' класса %s в каталоге нет — взят минимальный "
            "доступный рейтинг стокового щита (выбор отмечен честно)."
            % target["sg_class"])
    if engagement_m is None:
        assumptions.append("Спад урона от дистанции не применялся: расчёт на "
                           "эффективной дистанции (engagement_m не задан).")
    if not _num(target_sys_pips) or float(target_sys_pips) == 0.0:
        assumptions.append("Пипсы SYS цели не учитываются "
                           "(target_sys_pips=0, sysResistance(0)=0.0) — «цель "
                           "без учёта пипсов SYS», множитель типа A по щиту "
                           "равен ровно 1.0.")

    shield_acc = {t: 0.0 for t in DAMAGE_TYPES}
    hull_acc = {t: 0.0 for t in DAMAGE_TYPES}
    per_weapon: list = []
    x_names: list = []
    total_ammo = 0
    energy_ammo_seen = False

    for p in positions or []:
        if not isinstance(p, dict):
            continue
        module = p.get("module") or {}
        name = module.get("name") or p.get("label") or "?"
        symbol = p.get("symbol") or module.get("symbol")
        if not p.get("fitted", True):
            continue
        grp = p.get("grp") or module.get("grp")
        if grp in fit_damage_base.MINING_NONCOMBAT_GROUPS:
            warnings.append("«%s» (grp '%s') — шахтёрская/небоевая группа: "
                            "исключён из урона по щитам/корпусу цели"
                            % (name, grp))
            continue
        extra = combat_math._module_extra(p, db_path)
        dd = extra.get("damagedist")
        if not isinstance(dd, dict) or not dd:
            if p.get("kind") == "hardpoint":
                warnings.append("оружие «%s» — damagedist в данных ed.db "
                                "отсутствует, в расчёт не включено (не выдумывается)"
                                % name)
            continue
        dps, reason = combat_math._sustained_dps(module, extra)
        if dps is None:
            warnings.append("оружие «%s» — %s, в расчёт не включено" % (name, reason))
            continue

        dropoff = 1.0
        falloff = module.get("falloff")
        if not _num(falloff):
            falloff = extra.get("falloff")
        rng = module.get("rng")
        if not _num(rng):
            rng = extra.get("rng")
        if engagement_m is not None and _num(falloff) and _num(rng) \
                and falloff > 0 and rng > falloff and engagement_m > falloff:
            dropoff = 1.0 - min((engagement_m - falloff) / (rng - falloff), 1.0)
        dps_eff = dps * dropoff

        shares: dict = {}
        for k, v in dd.items():
            if _num(v) and v > 0:
                shares[str(k)] = shares.get(str(k), 0.0) + float(v)
        if shares.get("X", 0.0) > 0:
            x_names.append(name)

        piercing = extra.get("piercing")
        if _num(piercing) and piercing > 0 and hardness > 0:
            armour_multiple = 1.0 if piercing >= hardness else piercing / hardness
        else:
            armour_multiple = 1.0
            warnings.append(
                "у орудия %s отсутствуют данные бронебойности piercing в "
                "каталоге — множитель бронебойности по корпусу принят 1 "
                "[не подтверждено]" % name)

        sh_t = {t: dps_eff * shares.get(t, 0.0) * shield_m[t] for t in ("T", "K", "E")}
        hu_t = {t: dps_eff * shares.get(t, 0.0) * armour_multiple * hull_m[t]
                for t in ("T", "K", "E")}
        sh_t["A"] = dps_eff * shares.get("A", 0.0) * shield_m["A"]
        hu_t["A"] = dps_eff * shares.get("A", 0.0) * armour_multiple * hull_m["A"]
        for t in DAMAGE_TYPES:
            shield_acc[t] += sh_t[t]
            hull_acc[t] += hu_t[t]

        ammo_v = extra.get("ammo")
        ammo = int(ammo_v) if _num(ammo_v) and ammo_v > 0 else None
        fas = _full_ammo_fire_seconds(ammo, extra) if ammo is not None else None
        if ammo is not None:
            total_ammo += ammo
        else:
            energy_ammo_seen = True

        per_weapon.append({
            "name": name, "symbol": symbol, "cls": p.get("cls"),
            "rating": p.get("rating"), "grp": grp,
            "sDps": round(dps, 2), "dropoff": round(dropoff, 4),
            "dps_effective": round(dps_eff, 2),
            "piercing": piercing if _num(piercing) else None,
            "armourMultiple": round(armour_multiple, 4),
            "shield_dps": round(sum(sh_t.values()), 2),
            "hull_dps": round(sum(hu_t.values()), 2),
            "shield_by_type": {t: round(sh_t[t], 2) for t in DAMAGE_TYPES},
            "hull_by_type": {t: round(hu_t[t], 2) for t in DAMAGE_TYPES},
            "ammo": ammo,
            "full_ammo_fire_seconds": fas,
            "full_ammo_note": ("время огня одного ствола всем боекомплектом с "
                               "перезарядками, без синтеза и станции"
                               if fas is not None else None),
        })

    if not per_weapon:
        warnings.append("в фите нет оружия с damagedist, входящего в расчёт — "
                        "итоговые DPS равны 0 (честно: выдуманные числа не "
                        "показываются)")
    if energy_ammo_seen:
        assumptions.append(_ASSUMPTION_ENERGY_AMMO)

    return {
        "target": {
            "id": target["id"], "name": target["name"], "hardness": target["hardness"],
            "base_shield_mj": target["base_shield_mj"],
            "bulkhead_name": (target["bulkhead"] or {}).get("name"),
            "shield_module_label": target["sg_label"],
            "sys_pips": target_sys_pips, "profile": profile,
        },
        "effective_dps_vs_shields": round(sum(shield_acc.values()), 2),
        "effective_dps_vs_hull": round(sum(hull_acc.values()), 2),
        "shield_by_type": {t: round(shield_acc[t], 2) for t in DAMAGE_TYPES},
        "hull_by_type": {t: round(hull_acc[t], 2) for t in DAMAGE_TYPES},
        "per_weapon": per_weapon,
        "total_ammo_units": total_ammo,
        "x_info": ("; ".join(x_names) + ": " + _X_INFO) if x_names else None,
        "warnings": warnings,
        "assumptions": assumptions,
    }


def compare_target_damage(dmg_a: dict, dmg_b: dict, label_a: str, label_b: str) -> list:
    """Строки сравнения двух результатов compute_target_damage: кортежи
    (показатель_ru, значение_a, значение_b, дельта, дельта_pct, примечание);
    дельта = значение_b − значение дельта_pct = дельта/значение_a*100 (None,
    если значение_a = 0). Примечания содержат общую пометку [МОДЕЛЬ] и
    предупреждения сравнения."""
    def _delta(va, vb):
        d = round(vb - va, 2)
        pct = round((vb - va) / va * 100.0, 1) if va else None
        return d, pct

    note_base = ("[МОДЕЛЬ] %s; сравнение «%s» vs «%s»"
                 % (PROFILE_LABEL_RU, label_a, label_b))
    rows = []
    for key, ru in (("effective_dps_vs_shields", "DPS по щитам цели"),
                    ("effective_dps_vs_hull", "DPS по корпусу цели"),
                    ("total_ammo_units", "Суммарный запас боекомплекта, ед.")):
        va = float(dmg_a.get(key) or 0.0)
        vb = float(dmg_b.get(key) or 0.0)
        d, pct = _delta(va, vb)
        rows.append((ru, va, vb, d, pct, note_base))
    wa = len(dmg_a.get("warnings") or ())
    wb = len(dmg_b.get("warnings") or ())
    d, pct = _delta(wa, wb)
    rows.append(("Предупреждений расчёта", wa, wb, d, pct,
                 "общие предупреждения: %s" % "; ".join(
                     str(w) for w in (dmg_b.get("warnings") or ()))))
    return rows
