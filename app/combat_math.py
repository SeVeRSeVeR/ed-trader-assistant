"""app/combat_math.py — СЫРАЯ агрегация DPS по типам урона T/K/E по оружию фита
(06B волна 5B, пункт 19; консенсус-карточка № 19 в
instructions/2026-12-28/reports/06-functional-consensus.md, N2-6 ограниченная
версия, арбитраж 10 — P2-опция).

Что это ТАКОЕ и чем НЕ является:
- это арифметическая агрегация сырых полей каталога ed.db (modules.damage,
  extra_json.damagedist / fireint / clip / reload) по составу фита;
- БЕЗ модели проникновения брони/резистов противника (piercing/щит/корпус не
  моделируются) — полная боевая модель отложена (R2);
- модельных выводов НЕ делает: «какое оружие лучше» из этих чисел не следует.

Формула (документированное буквальное чтение полей ed.db, сверено 2026-12-28):
- оружие с fireint (снарядное/очередное): sustained_dps =
      damage × clip / (clip × fireint + reload)
  (цикл = очередь из clip выстрелов с интервалом fireint + перезарядка reload;
  clip отсутствует/1 — один выстрел, reload=0 — без перезарядки);
- оружие БЕЗ fireint (непрерывные лучи/лазеры): у таких модулей колонка
  modules.damage уже является DPS (ловушка D7, сверена в fit_engine.py:620 —
  «damage у лучей = DPS, у кинетики = урон/выстрел»), поэтому dps = damage;
- вклад типа: для каждой записи damagedist {тип: коэффициент} —
  per_type[тип] += sustained_dps × коэффициент (сырое применение: коэффициенты
  берутся как есть; если сумма > 1, например {E:1, X:1} у AX-ракет, урон
  каждого типа засчитывается полностью — это чтение данных, а не нормализация).

Типы в ed.db (инвентарь N2): T, K, E + встречавшиеся X, AX, A. Per-тип агрегат
всегда содержит ключи T/K/E (0.0 при отсутствии); прочие ключи агрегируются
КАК ЕСТЬ с предупреждением в warnings (не выдумываем и не отбрасываем).

Оружие — из состава фита: переданные позиции (формат fit_engine.build_fit:
'fitted', 'module' с разобранным 'extra'). Позиция без 'fitted'-ключа считается
установленной (соглашение fit_cost.compute_fit_cost). Установленная hardpoint-
позиция без damagedist в данных — честное предупреждение (не выдумываем DPS).

Контракт модуля: без Qt и без сети; IO — только чтение ed.db (mode=ro) при
передаче db_path для добора данных по symbol (основной путь — extra уже в
позициях фита).
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from app.paths import project_root

DEFAULT_DB_PATH = project_root() / "knowledge" / "ed.db"

# ОБЯЗАТЕЛЬНАЯ пометка (карточка 19, п. «д» приёмки):
DPS_CAVEAT = ("СЫРАЯ агрегация: БЕЗ учёта брони/резистов противника, без модели "
              "проникновения (piercing/щит/корпус не моделируются). Числа — "
              "каталожные (ed.db), не игровым замером; сравнивать между собой "
              "можно только порядок величины, не «эффективность» оружия.")

# Основной тип урона для ключей per_type (карточка 19: T/K/E).
CORE_TYPES = ("T", "K", "E")
_TYPE_LABELS = {"T": "Термический (T)", "K": "Кинетический (K)", "E": "Фракционный (E)"}


def type_label(t: str) -> str:
    return _TYPE_LABELS.get(t, "Тип «%s» (как в ed.db)" % t)


@dataclass(frozen=True)
class DpsSummary:
    """Результат сырой агрегации DPS.

    per_type — {тип: DPS} (ключи T/K/E всегда присутствуют; прочие ключи
    damagedist агрегируются как есть); total — сумма всех типов;
    per_weapon — [(name, dps, type_str)] по установленному оружию фита;
    note — обязательная пометка «без учёта брони/резистов противника» +
    формула; warnings — честные пропуски (оружие без damagedist и т.п.)."""
    per_type: dict
    total: float
    per_weapon: list
    note: str
    warnings: tuple = ()


def _fmt_dps(v: float) -> str:
    return "%.1f" % v


def _module_extra(position: dict, db_path=None) -> dict:
    """extra_json позиции фита: готовый module['extra'] (каталог DataLayer),
    иначе — чтение ed.db modules по symbol (mode=ro; битые/отсутствующие данные
    — пустой dict, DPS не выдумывается)."""
    module = position.get("module") or {}
    extra = module.get("extra")
    if isinstance(extra, dict) and extra:
        return extra
    symbol = position.get("symbol") or module.get("symbol")
    if not symbol:
        return {}
    db = Path(db_path) if db_path else DEFAULT_DB_PATH
    try:
        con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            row = con.execute(
                "SELECT extra_json FROM modules WHERE lower(symbol) = lower(?) "
                "LIMIT 1", (str(symbol),)).fetchone()
        finally:
            con.close()
        if row and row[0]:
            obj = json.loads(row[0])
            return obj if isinstance(obj, dict) else {}
    except (sqlite3.Error, ValueError, OSError):
        pass
    return {}


def _sustained_dps(module: dict, extra: dict) -> tuple[float | None, str | None]:
    """(sustained DPS, причина «нет данных») по колонкам damage/fireint/clip/
    reload (extra — разобранный extra_json позиции). None+причина — данные
    отсутствуют (честно, не выдумываем)."""
    damage = module.get("damage")
    if not isinstance(damage, (int, float)) or isinstance(damage, bool) or damage <= 0:
        return None, "колонка damage пуста/отсутствует"
    fireint = extra.get("fireint")
    if isinstance(fireint, (int, float)) and not isinstance(fireint, bool) and fireint > 0:
        clip = extra.get("clip")
        clip_n = int(clip) if isinstance(clip, (int, float)) and not isinstance(clip, bool) \
            and int(clip) >= 1 else 1
        reload_s = extra.get("reload")
        reload_n = float(reload_s) if isinstance(reload_s, (int, float)) \
            and not isinstance(reload_s, bool) and reload_s > 0 else 0.0
        cycle = clip_n * float(fireint) + reload_n
        if cycle <= 0:
            return None, "fireint/clip/reload дают нулевой цикл"
        return float(damage) * clip_n / cycle, None
    # Без fireint — непрерывное оружие: damage уже является DPS (ловушка D7).
    return float(damage), None


def _type_order_key(t: str) -> tuple:
    try:
        return (CORE_TYPES.index(t), t)
    except ValueError:
        return (len(CORE_TYPES), t)


def aggregate_dps(positions, db_path=None) -> DpsSummary:
    """Сырая агрегация DPS по оружию фита.

    positions — список позиций (формат fit_engine.build_fit); учитываются
    установленные позиции, у которых в данных есть damagedist (оружие).
    db_path используется только для добора extra_json по symbol, если в
    позиции нет разобранного extra (по умолчанию — knowledge/ed.db, mode=ro)."""
    warnings: list[str] = []
    per_type: dict = {t: 0.0 for t in CORE_TYPES}
    per_weapon: list = []

    for p in positions or []:
        if not isinstance(p, dict) or not p.get("fitted", True):
            continue
        module = p.get("module") or {}
        extra = _module_extra(p, db_path)
        damagedist = extra.get("damagedist")
        if not isinstance(damagedist, dict) or not damagedist:
            if p.get("kind") == "hardpoint":
                warnings.append("оружие «%s» — damagedist в данных ed.db отсутствует, "
                                "DPS не агрегирован (не выдумывается)"
                                % (p.get("label") or module.get("name") or "?"))
            continue
        dps, reason = _sustained_dps(module, extra)
        if dps is None:
            warnings.append("оружие «%s» — %s, DPS не агрегирован"
                            % (p.get("label") or module.get("name") or "?", reason))
            continue
        for t, coeff in damagedist.items():
            if not isinstance(coeff, (int, float)) or isinstance(coeff, bool) or coeff <= 0:
                continue
            per_type[str(t)] = per_type.get(str(t), 0.0) + dps * float(coeff)
        name = "%s [%s %s]" % (module.get("name") or p.get("label") or "оружие",
                               p.get("cls"), p.get("rating"))
        type_str = "+".join(sorted((str(t) for t in damagedist), key=_type_order_key))
        per_weapon.append((name, round(dps, 2), type_str))

    extra_keys = sorted(t for t in per_type if t not in CORE_TYPES)
    if extra_keys:
        warnings.append("damagedist содержит ключ(и) типов кроме T/K/E: %s — "
                        "агрегированы как есть по данным ed.db (сырое чтение)"
                        % ", ".join(extra_keys))
    if not per_weapon:
        warnings.append("в фите нет оружия с данными damagedist — агрегат пуст "
                        "(честно: выдуманные DPS не показываются)")

    for t in CORE_TYPES:
        per_type[t] = round(per_type.get(t, 0.0), 2)
    for t in extra_keys:
        per_type[t] = round(per_type[t], 2)
    total = round(sum(per_type.values()), 2)

    return DpsSummary(
        per_type=per_type, total=total, per_weapon=per_weapon,
        note=DPS_CAVEAT, warnings=tuple(warnings))


def format_dps_text(summary: DpsSummary) -> str:
    """Текст сводки с ОБЯЗАТЕЛЬНОЙ пометкой «без учёта брони/резистов
    противника» (карточка 19, п. «д»)."""
    lines: list[str] = ["Сырой DPS по типам урона (оружие фита):"]
    if not summary.per_weapon:
        lines.append("Оружие с данными damagedist не найдено — DPS не агрегирован.")
    else:
        lines.append("Оружие (%d):" % len(summary.per_weapon))
        for name, dps, type_str in summary.per_weapon:
            lines.append("  • %s — %s DPS (%s)" % (name, _fmt_dps(dps), type_str))
    lines.append("Итого по типам:")
    for t in list(CORE_TYPES) + [k for k in sorted(summary.per_type) if k not in CORE_TYPES]:
        lines.append("  %s: %s DPS" % (type_label(t), _fmt_dps(summary.per_type.get(t, 0.0))))
    lines.append("Суммарно: %s DPS" % _fmt_dps(summary.total))
    lines.append(summary.note)
    if summary.warnings:
        lines.extend("Примечание: %s" % w for w in summary.warnings)
    return "\n".join(lines)