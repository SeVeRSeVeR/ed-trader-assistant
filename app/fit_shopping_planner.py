# -*- coding: utf-8 -*-
"""app/fit_shopping_planner.py — планировщик «Подобрать закуп» (заказ W5-J2,
night-fit 2027-01-02).

Чистый модуль: БЕЗ Qt и БЕЗ сети. Все станции берутся из локального кэша
equipment_engine.plan_shopping (cache_db.equip_fetch_joined); расширение
охвата при непокрытых позициях делается вызывающей стороной через ПЕРЕДАННУЮ
функцию-загрузчик `fetch(anchor_name, radius_ly)` (в боевом окно передаёт
обёртку над sync_service.fetch_equipment_data; в тестах — мок без сети).
Жадный set-cover плана закупки НЕ переписывается — используется как есть.

Публичные функции:
- best_tier_index(rows, *, higher_is_better=True) — индекс «выгодной»
  ступени: минимум CR за единицу прироста ключевой метрики
  (delta_step_cost_cr / delta_metric; fallback — cost_cr). None, если
  кандидатов нет (строка Loadout и ступени без данных не участвуют).
- plan_with_auto_radius(...) — plan_shopping с авто-расширением радиуса
  r -> r*factor (до radius_max_ly, лимит шагов max_steps) при непокрытых
  позициях; радиус растёт только через fetch-загрузчик.
- build_shopping_plan_and_route(...) — обвязка «кнопки Подобрать закуп» для
  app/window.py: план (с авто-радиусом) + маршрут route_order + готовые
  тексты plan_text/route_text. При свежем кэше и fetch=None работает
  полностью без сети.
"""
from __future__ import annotations

from app import equipment_engine, route_order

# Радиус/шаги авто-расширения по умолчанию (DOD W5-J2 п.1: r*1.5, до ~100 ly,
# лимит шагов).
DEFAULT_FACTOR = 1.5
DEFAULT_RADIUS_MAX_LY = 100.0
DEFAULT_MAX_AUTO_STEPS = 4


def _num(v):
    """Число без bool (для полей строк тиров/меты)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def best_tier_index(rows, *, higher_is_better: bool = True):
    """Индекс «выгодной» ступени в списке строк тиров или None.

    Критерий — минимум CR за Δметрики: у строки-ступени берутся
    `delta_step_cost_cr` (цена докупки шага из предыдущей строки; fallback —
    полная цена `cost_cr`) и `delta_metric` (прирост ключевой метрики к
    предыдущей строке). Строки Loadout (`is_current`/`is_current_loadout`),
    строки без непустого `tier`, а также строки без числовых cost/delta или
    с Δметрики <= 0 (шаг ухудшает метрику) не участвуют.

    Выгодной считается ступень с минимальным отношением cost/|Δметрики|
    (в положительную сторону метрики согласно `higher_is_better`); при
    равенстве выигрывает бОльший |Δметрики>, затем более ранний индекс.
    Индекс — позиция строки в переданном списке (включая смещение строки
    Loadout), как в таблице виджета."""
    best = None
    best_key = None
    for i, row in enumerate(rows or []):
        if not isinstance(row, dict):
            continue
        if row.get("is_current") or row.get("is_current_loadout"):
            continue
        if not row.get("tier"):
            continue
        delta = _num(row.get("delta_metric"))
        cost = _num(row.get("delta_step_cost_cr"))
        if cost is None or cost <= 0:
            cost = _num(row.get("cost_cr"))
        if delta is None or delta == 0 or cost is None or cost <= 0:
            continue
        dm = delta if higher_is_better else -delta
        if dm <= 0:
            continue
        key = (cost / dm, -abs(dm), i)
        if best_key is None or key < best_key:
            best_key = key
            best = i
    return best


def plan_with_auto_radius(positions, db_path, *, anchor_name, anchor_xyz=None,
                          radius_ly=20.0, radius_max_ly=DEFAULT_RADIUS_MAX_LY,
                          factor=DEFAULT_FACTOR, max_steps=DEFAULT_MAX_AUTO_STEPS,
                          fetch=None, **plan_kwargs):
    """plan_shopping с авто-расширением радиуса при непокрытых позициях.

    Порядок: план с исходным `radius_ly`; пока есть `uncovered` и не достигнут
    лимит — радиус растёт r -> min(radius_max_ly, r*factor), между шагами
    вызывается `fetch(anchor_name, radius_ly_new)` (загрузчик кэша; None —
    без загрузки, пересчёт по уже имеющемуся кэшу) и план пересчитывается.
    Стоп также при исчерпании шагов (`max_steps`, включая первый расчёт),
    недостижимом росте радиуса или ошибке координат якоря в meta.

    Возврат — план equipment_engine.plan_shopping с расширенной meta:
    `radius_history` (список пройденных радиусов), `auto_radius_steps`,
    `auto_radius_grew`, `radius_max_ly`, `factor`."""
    radius_ly = float(radius_ly or 0)
    radius_max_ly = float(radius_max_ly)
    factor = float(factor or 0)
    max_steps = max(1, int(max_steps or 1))
    kwargs = dict(plan_kwargs)
    kwargs.setdefault("anchor_xyz", anchor_xyz)
    plan = equipment_engine.plan_shopping(
        positions, db_path, anchor_name=anchor_name, radius_ly=radius_ly,
        **kwargs)
    history = [radius_ly]
    steps = 1
    while plan.get("uncovered") and not (plan.get("meta") or {}).get("error"):
        if steps >= max_steps:
            break
        if factor <= 1.0:
            break
        next_r = min(radius_max_ly, radius_ly * factor)
        if next_r <= radius_ly + 1e-9:
            break
        radius_ly = next_r
        if callable(fetch):
            fetch(anchor_name, radius_ly)
        plan = equipment_engine.plan_shopping(
            positions, db_path, anchor_name=anchor_name, radius_ly=radius_ly,
            **kwargs)
        history.append(radius_ly)
        steps += 1
    meta = dict(plan.get("meta") or {})
    meta.update({"radius_history": history, "auto_radius_steps": steps,
                 "auto_radius_grew": steps > 1,
                 "radius_max_ly": radius_max_ly, "factor": factor})
    result = dict(plan)
    result["meta"] = meta
    return result


def build_shopping_plan_and_route(positions, db_path, *, anchor_name,
                                  anchor_xyz=None, radius_ly=20.0,
                                  radius_max_ly=DEFAULT_RADIUS_MAX_LY,
                                  factor=DEFAULT_FACTOR,
                                  max_auto_steps=DEFAULT_MAX_AUTO_STEPS,
                                  fetch=None, jump_range_ly=15.0,
                                  plan_kwargs=None):
    """Обвязка кнопки «Подобрать закуп» (вызывается из app/window.py).

    Строит план закупки с авто-радиусом (plan_with_auto_radius) и маршрут
    упорядоченных остановок (route_order.order_route), возвращает готовый
    набор для показа/экспорта:

        {"plan": dict, "route": RouteOrder | None,
         "plan_text": str, "route_text": str}

    Сеть не используется сама по себе: станции — из кэша plan_shopping;
    расширение охвата возможно только через переданный `fetch` (при свежем
    кэше передают fetch=None). `plan_kwargs` — прозрачно до
    equipment_engine.plan_shopping (only_system, max_jumps, max_ls,
    ship_pad, catalog_cost_by_symbol, catalog_merc_by_symbol и др.).
    Остановок нет — route/route_text пустые (None/"")."""
    plan = plan_with_auto_radius(
        positions, db_path, anchor_name=anchor_name, anchor_xyz=anchor_xyz,
        radius_ly=radius_ly, radius_max_ly=radius_max_ly, factor=factor,
        max_steps=max_auto_steps, fetch=fetch, **(plan_kwargs or {}))
    stops = plan.get("stops") or []
    route = None
    if stops:
        route = route_order.order_route(stops, anchor_name, anchor_xyz,
                                        jump_range_ly)
    return {"plan": plan, "route": route,
            "plan_text": equipment_engine.shopping_plan_text(plan),
            "route_text": route.text if route is not None else ""}