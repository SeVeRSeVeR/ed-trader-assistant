"""app/fit_damage_base.py — базовое разложение урона по типам для фита корабля
(заказ W1-J1, instructions/2027-01-02-fit-tiers/NIGHT-GOAL-INSTRUCTION.md §4.1,
волна 2027-01-02).

Отличие от app/combat_math.py (сырая агрегация aggregate_dps — остаётся как есть,
этим заказом НЕ меняется):
- здесь выполняется «модельно-чистое» разложение: базовые доли T/K/E
  нормализуются к сумме 1 (базовый PvE DPS орудия равен его sustained DPS и не
  раздувается); абсолютный урон 'A' выносится отдельным каналом;
  анти-гoидная компонента 'X' — отдельным полем x_component_dps (не прибавляется
  к базовому DPS и не удваивает его); неизвестные ключи не отбрасываются молча
  (other_components + warnings);
- группы добычи и небоевые группы в боевой агрегат не входят и возвращаются в
  `skipped` с причиной (пользователь видит, что модуль пропущен как добывающий,
  а не «потерян»).

Цикл урона — готовая combat_math._sustained_dps(module, extra)
(app/combat_math.py:113): у снарядного оружия damage*clip/(clip*fireint+reload),
у непрерывных лучей (без fireint) колонка modules.damage уже является DPS
(ловушка D7). Вторая формула sustained DPS не пишется.

MINING_NONCOMBAT_GROUPS — сверено с фактическими значениями колонки `grp`
таблицы modules в knowledge/ed.db (только чтение, mode=ro) 2027-01-02:
  'ml'  — Mining Laser / Mining Lance;
  'abl' — Abrasion Blaster;
  'mvr' — Mining Volley Repeater;
  'scl' — Seismic Charge Launcher;
  'sdm' — Sub-Surface Displacement Missile / Extraction Missile.
Набор зафиксирован в тесте app/tests/test_fit_damage_base.py на реальной ed.db.

Типы урона в ed.db: T — термический, K — кинетический, E — ВЗРЫВНОЙ (не
«эмпульсный»! единый источник русских подписей — DAMAGE_TYPE_RU), A —
абсолютный (игнорирует сопротивления, отдельный канал урона), X —
анти-гoидная компонента (учитывается против целей Thargoid, не складывается
с уроном по обычным кораблям).

Метка модели: расчёт цикла по каталожным данным (ed.db), без
попаданий/плавания/промахов, без резистов цели и без модели проникновения
брони (piercing/щит/корпус не моделируются). Контракт: без Qt и без сети;
ed.db только чтение (mode=ro) и только для добора extra_json по symbol, если
в позиции нет разобранного extra (образец combat_math._module_extra).
"""
from __future__ import annotations

from dataclasses import dataclass

from app import combat_math

# Единый источник русских подписей типов урона (для UI): E — ВЗРЫВНОЙ,
# НЕ «эмпульсный» (заказ W1-J1, DOD п.п. 3–4).
DAMAGE_TYPE_RU = {"T": "термический", "K": "кинетический", "E": "взрывной", "A": "абсолютный"}

BASE_TYPES = ("T", "K", "E")  # базовые типы урона против обычных кораблей
A_TYPE = "A"                  # абсолютный — отдельный канал урона
X_KEY = "X"                   # анти-гoидная компонента — отдельное поле

# Шахтёрские/небоевые группы (сверено с фактическими grp в modules таблицы
# knowledge/ed.db, mode=ro, 2027-01-02): ml, abl, mvr, scl, sdm.
MINING_NONCOMBAT_GROUPS = ("abl", "mvr", "scl", "sdm", "ml")

# Пояснение X-компоненты (заказ W1-J1, DOD п.3, формулировка дословная).
X_COMPONENT_NOTE = ("анти-гoидное усиление (учитывается против целей Thargoid, "
                    "не складывается с уроном по обычным кораблям)")

# Метка модели расчёта (заказ W1-J1, DOD п.4).
DAMAGE_BASE_NOTE = ("Расчёт цикла по каталожным данным (ed.db): без попаданий/"
                    "плавания/промахов, без резистов цели и без модели "
                    "проникновения брони (piercing/щит/корпус не моделируются).")


@dataclass(frozen=True)
class DamageBaseSummary:
    """Результат базового разложения урона.

    total_base_dps — сумма базовых каналов T+K+E+A (X НЕ входит, без удвоения);
    per_type — {'T','K','E','A': DPS} (округление до 0.01);
    x_component_dps — сумма dps*доля X по оружию (отдельно, не в базовом DPS);
    other_components — {неизвестный ключ damagedist: DPS} (не отброшен молча);
    per_weapon — [{name, cls, rating, symbol, dps, base_dps, piercing, ammo,
                   shares, contrib {T,K,E,A}, x_dps}];
    skipped — [{name, symbol, reason}] — что пропущено и почему;
    warnings — честные предупреждения (нет damage, пустой боевой набор,
    неизвестные ключи и т.п.);
    note — метка модели."""
    total_base_dps: float
    per_type: dict
    x_component_dps: float
    other_components: dict
    per_weapon: list
    skipped: list
    warnings: tuple
    note: str = DAMAGE_BASE_NOTE


def _positive_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0


def aggregate_damage_base(positions, db_path=None) -> DamageBaseSummary:
    """Базовое разложение урона по типам для установленного оружия фита.

    positions — список позиций (формат fit_engine.build_fit; группа слота `grp`
    берётся из позиции или из module); db_path — только для добора extra_json
    по symbol, если в позиции нет разобранного extra (по умолчанию —
    knowledge/ed.db, mode=ro). Оружие без damagedist и позиции fitted=False
    в боевой агрегат не входят; модули шахтёрских/небоевых групп
    (MINING_NONCOMBAT_GROUPS) возвращаются в skipped с причиной."""
    warnings: list = []
    base_acc = {t: 0.0 for t in BASE_TYPES}
    a_acc = 0.0
    x_acc = 0.0
    other_acc: dict = {}
    per_weapon: list = []
    skipped: list = []

    for p in positions or []:
        if not isinstance(p, dict):
            continue
        module = p.get("module") or {}
        name = module.get("name") or p.get("label") or "?"
        symbol = p.get("symbol") or module.get("symbol")
        if not p.get("fitted", True):
            skipped.append({"name": name, "symbol": symbol,
                            "reason": "позиция не установлена (fitted=False)"})
            continue
        grp = p.get("grp") or module.get("grp")
        if grp in MINING_NONCOMBAT_GROUPS:
            skipped.append({"name": name, "symbol": symbol,
                            "reason": "шахтёрская/небоевая группа '%s' (добывающий "
                                      "лазер/абразивный излучатель/сейсмика и т.п.) — в боевой "
                                      "DPS не включается" % grp})
            continue
        extra = combat_math._module_extra(p, db_path)
        damagedist = extra.get("damagedist")
        if not isinstance(damagedist, dict) or not damagedist:
            skipped.append({"name": name, "symbol": symbol,
                            "reason": "не боевое оружие: damagedist в данных отсутствует"})
            if p.get("kind") == "hardpoint":
                warnings.append("оружие «%s» — damagedist в данных ed.db отсутствует, "
                                "DPS не агрегирован (не выдумывается)" % name)
            continue
        dps, reason = combat_math._sustained_dps(module, extra)
        if dps is None:
            skipped.append({"name": name, "symbol": symbol,
                            "reason": "нет данных урона: %s" % reason})
            warnings.append("оружие «%s» — %s, DPS не агрегирован" % (name, reason))
            continue
        shares: dict = {}
        for k, v in damagedist.items():
            if _positive_num(v):
                shares[str(k)] = shares.get(str(k), 0.0) + float(v)
        base_sum = sum(shares.get(t, 0.0) for t in BASE_TYPES)
        contrib = {t: (dps * shares.get(t, 0.0) / base_sum if base_sum > 0 else 0.0)
                   for t in BASE_TYPES}
        if base_sum <= 0:
            warnings.append("оружие «%s» — нет положительных долей базовых типов "
                            "T/K/E, базовый PvE DPS = 0 (прочие каналы посчитаны отдельно)"
                            % name)
        a_dps = dps * shares.get(A_TYPE, 0.0)
        x_dps = dps * shares.get(X_KEY, 0.0)
        for t in BASE_TYPES:
            base_acc[t] += contrib[t]
        a_acc += a_dps
        x_acc += x_dps
        for k, v in shares.items():
            if k not in BASE_TYPES and k != A_TYPE and k != X_KEY:
                other_acc[k] = other_acc.get(k, 0.0) + dps * v
                warnings.append("оружие «%s» — неизвестный ключ damagedist '%s': вынесен "
                                "отдельно в other_components (не отброшен молча)" % (name, k))
        contrib_out = {t: round(contrib[t], 2) for t in BASE_TYPES}
        contrib_out[A_TYPE] = round(a_dps, 2)
        per_weapon.append({
            "name": name, "cls": p.get("cls"), "rating": p.get("rating"),
            "symbol": symbol, "dps": round(dps, 2),
            "base_dps": round(sum(contrib.values()), 2),
            "piercing": extra.get("piercing"), "ammo": extra.get("ammo"),
            "shares": dict(shares), "contrib": contrib_out,
            "x_dps": round(x_dps, 2),
        })

    per_type = {t: round(base_acc[t], 2) for t in BASE_TYPES}
    per_type[A_TYPE] = round(a_acc, 2)
    other = {k: round(v, 2) for k, v in sorted(other_acc.items())}
    total = round(sum(per_type.values()), 2)
    if not per_weapon:
        warnings.append("в фите нет оружия с damagedist — боевой агрегат пуст "
                        "(честно: выдуманные DPS не показываются)")
    return DamageBaseSummary(
        total_base_dps=total, per_type=per_type,
        x_component_dps=round(x_acc, 2), other_components=other,
        per_weapon=per_weapon, skipped=skipped, warnings=tuple(warnings),
        note=DAMAGE_BASE_NOTE)