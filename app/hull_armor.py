"""Чистые расчёты брони/массы корпуса с bulkhead (вердикт этапа 01 §5,
instructions/2026-12-29/reports/01-hull-db-consensus.md; исполнение EXEC-02-CORE).

Модуль НЕ читает БД и НЕ делает сетевых запросов: сырые значения (baseArmour,
hullMass, hullboost, mass) передаёт потребитель — из ed.db (ship_bulkheads:
только СЫРЫЕ значения hullboost/mass) или локальных data/coriolis/ships/*.json.
Формулы в константы не зашиваем (вердикт §5).

Первоисточник формул: EDCD/coriolis, master (fetch 2026-12-29):
- src/app/shipyard/Calculations.js:616 — итоговая броня bulkhead;
- src/app/shipyard/Calculations.js:628-631 — слой HRP (промилле / 10000);
- src/app/shipyard/Calculations.js:649 — итог (bulkhead + HRP);
- src/app/shipyard/Module.js:1015-1017 — getHullBoost возвращает сырое
  значение JSON (0.8/1.52/2.5);
- src/app/shipyard/Ship.js:1551-1557 — unladenMass = hullMass + масса bulkhead.

Игровая сверка не выполнена (CLIENT_CHECKS этапа 02/12) — до её выполнения
слово «точно» в любых метках не использовать.
"""
from __future__ import annotations


def bulkhead_armor(base_armour: float, hullboost: float) -> float:
    """Итоговая броня корпуса = baseArmour * (1 + hullboost).

    hullboost — ПРИБАВКА К ЕДИНИЦЕ (не множитель и не процент): сырое значение
    модуля (Lightweight Alloy 0.8, Reinforced Alloy 1.52, Military Grade
    Composite 2.5).

    Источник: EDCD/coriolis master src/app/shipyard/Calculations.js:616
    (`ship.baseArmour + (ship.baseArmour * ship.bulkheads.m.getHullBoost())`);
    Module.js:1015-1017 (getHullBoost). Игровая сверка не выполнена.
    """
    return float(base_armour) * (1.0 + float(hullboost))


def hull_mass_with_bulkhead(hull_mass_t: float, bulkhead_mass_t: float) -> float:
    """Масса корпуса = hullMass + масса bulkhead.

    Масса ПРИБАВЛЯЕТСЯ СВЕРХУ hullMass — удвоения нет; Lightweight Alloy
    (mass=0) даёт ту же массу, что и голый корпус.

    Источник: EDCD/coriolis master src/app/shipyard/Ship.js:1551-1557
    (`unladenMass = this.hullMass; ... unladenMass += this.bulkheads.m.getMass()`).
    Игровая сверка не выполнена.
    """
    return float(hull_mass_t) + float(bulkhead_mass_t)


def hrp_armor(base_armour: float, hullboost_permille: float) -> float:
    """Слой HRP (Hull Reinforcement Packages) = baseArmour * промилле / 10000.

    Промилле: значение модуля делится на 10000. В базовую модель HRP не входит
    (вердикт §5.2) — параметр по умолчанию 0 у total_armor.

    Источник: EDCD/coriolis master src/app/shipyard/Calculations.js:628-631
    (`armourReinforcement += ship.baseArmour * slot.m.getModValue('hullboost')
    / 10000`). Игровая сверка не выполнена.
    """
    return float(base_armour) * float(hullboost_permille) / 10000.0


def total_armor(base_armour: float, hullboost: float,
                hrp_hullboost_permille: float = 0.0) -> float:
    """Итоговая броня = bulkhead_armor + hrp_armor.

    HRP в базовую модель не входит — параметр по умолчанию 0.

    Источник: EDCD/coriolis master src/app/shipyard/Calculations.js:649
    (`total: armourBulkheads + armourReinforcement`). Игровая сверка не выполнена.
    """
    return (bulkhead_armor(base_armour, hullboost)
            + hrp_armor(base_armour, hrp_hullboost_permille))
