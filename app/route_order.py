"""app/route_order.py — упорядочивание УЖЕ выбранных остановок плана закупки
(06B волна 4A, пункт 7; консенсус-карточка № 7 в
instructions/2026-12-28/reports/06-functional-consensus.md).

Вход — список остановок плана закупки в формате equipment_engine.plan_shopping
(зона equipment_engine.py:700, ЧТЕНИЕ, файл не менялся): каждая остановка — dict
с 'market_id', 'station_name', 'system_name', 'xyz' (кортеж (x, y, z) или None),
'distance_ly', 'items', 'stop_cost'. Остановки ФИКСИРОВАНЫ set-cover'ом плана —
этот модуль лишь упорядочивает их nearest-neighbour от якоря (координата якоря —
позиция журнала), строит плечи «прыжков от предыдущей остановки», обратное плечо
к якорю и проверяет дальность прыжка корабля.

Честность (ОБЩИЕ ТРЕБОВАНИЯ 06B):
- порядок nearest-neighbour — ЭВРИСТИКА, не оптимум (задача коммивояжёра): в
  тексте ОБЯЗАТЕЛЬНА пометка «эвристика порядка, не оптимум»;
- число прыжков на плечо — [ОЦЕНКА]: прямое расстояние / дальность прыжка;
  реальная цепочка систем в игре может потребовать большего и не проверялась;
- превышение дальности прыжка на плече — ЯВНАЯ пометка в тексте и во флагах;
- дедуп: повторный заезд в ту же СТАНЦИЮ не допускается (повтор отбрасывается с
  пометкой); две РАЗНЫЕ станции в одной системе помечаются явно;
- координаты неизвестны — плечо не выдумывается (честная пометка).

Дальность прыжка корабля берётся вызывающей стороной из app.jump_range
(compute_jump_range(...).jump_range_ly) либо через helper compute_ship_jump_range
(тонкая обёртка над app.jump_range — импорт разрешён, файл jump_range не правится).

Контракт модуля: без Qt и без сети; чистые функции + один helper с чтением
data/ (только через app.jump_range).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from pathlib import Path

# ОБЯЗАТЕЛЬНАЯ пометка честности (карточка № 7, ОБЩИЕ ТРЕБОВАНИЯ).
HEURISTIC_NOTE = ("Эвристика порядка (nearest-neighbour от якоря) — не оптимум: "
                  "другой порядок объезда может дать более короткий маршрут.")
JUMPS_ESTIMATE_NOTE = ("Число прыжков на плечо — [ОЦЕНКА]: прямое расстояние / "
                       "дальность прыжка корабля; реальная цепочка систем в игре "
                       "не проверялась.")


def _euclid(a, b) -> float:
    return float(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2) ** 0.5)


def _xyz_of(stop: dict):
    xyz = stop.get("xyz")
    if isinstance(xyz, (tuple, list)) and len(xyz) == 3 \
            and all(isinstance(v, (int, float)) for v in xyz):
        return (float(xyz[0]), float(xyz[1]), float(xyz[2]))
    return None


def _station_key(stop: dict) -> str:
    """Ключ СТАНЦИИ для дедупа: market_id, иначе (station, system) в нижнем регистре."""
    mid = stop.get("market_id")
    if mid is not None:
        return "mid:%s" % mid
    return "sn:%s|%s" % (str(stop.get("station_name") or "").strip().lower(),
                         str(stop.get("system_name") or "").strip().lower())


def _stop_label(stop: dict) -> str:
    return "%s — %s" % (stop.get("station_name") or "?", stop.get("system_name") or "?")


@dataclass(frozen=True)
class RouteLeg:
    """Плечо маршрута: от previous_label к to_label.

    distance_ly/jumps — None, если координаты плеча неизвестны (честно, не
    выдумываются). over_range — прямое расстояние плеча больше дальности прыжка
    корабля (явная пометка в тексте)."""
    from_label: str
    to_label: str
    distance_ly: float | None
    jumps: int | None            # [ОЦЕНКА]: ceil(distance / jump_range_ly)
    over_range: bool
    over_range_text: str | None  # готовая пометка превышения или None


@dataclass(frozen=True)
class RouteOrder:
    """Результат упорядочивания. order — остановы в порядке объезда (копии
    входа с 'order_index'); legs — плечи, ВКЛЮЧАЯ обратное плечо к якорю."""
    order: list = field(default_factory=list)
    legs: list = field(default_factory=list)          # list[RouteLeg]
    total_distance_ly: float | None = None            # сумма известных плеч [ОЦЕНКА]
    over_range_legs: tuple = ()                       # индексы плеч с превышением
    dedup_notes: tuple = ()                           # отброшенные повторные станции
    same_system_notes: tuple = ()                     # явные пометки «две стыковки в одной системе»
    unknown_coords_notes: tuple = ()                  # остановки без координат
    heuristic_note: str = HEURISTIC_NOTE
    text: str = ""


def order_route(stops, anchor_name: str, anchor_xyz, jump_range_ly: float) -> RouteOrder:
    """Nearest-neighbour порядок УЖЕ выбранных остановок от якоря + плечи.

    stops — список остановок плана закупки (формат plan_shopping, см. docstring).
    anchor_name/anchor_xyz — точка отсчёта (позиция журнала): имя и координаты
    (x, y, z) или None. jump_range_ly — дальность прыжка корабля (ly, > 0;
    считается через app.jump_range вызывающей стороной).

    Дедуп: повторная СТАНЦИЯ (market_id или пара station+system) отбрасывается —
    повторный заезд в ту же станцию не допускается; пометка в dedup_notes.
    Две разные станции в одной системе — явная пометка в same_system_notes."""
    if not isinstance(jump_range_ly, (int, float)) \
            or isinstance(jump_range_ly, bool) or jump_range_ly <= 0:
        raise ValueError("jump_range_ly должен быть числом > 0 ly (получено %r)"
                         % (jump_range_ly,))
    dedup_notes: list[str] = []
    unique: list[dict] = []
    seen: set = set()
    for st in stops or []:
        if not isinstance(st, dict):
            continue
        key = _station_key(st)
        if key in seen:
            dedup_notes.append("Повторный заезд в ту же станцию отброшен: %s "
                               "(две записи одной станции в плане — допустима только одна)"
                               % _stop_label(st))
            continue
        seen.add(key)
        unique.append(dict(st))

    anchor_xyz_t = _xyz_of({"xyz": anchor_xyz}) if anchor_xyz is not None else None
    unknown_coords_notes: list[str] = []
    if anchor_xyz_t is None:
        # якорь без координат — порядок не меняем (честно), плечи от якоря не считаем
        ordered = unique
    else:
        remaining = list(unique)
        ordered = []
        cur = anchor_xyz_t
        while remaining:
            best = None
            best_idx = None
            for i, st in enumerate(remaining):
                xyz = _xyz_of(st)
                if xyz is None:
                    continue
                d = _euclid(cur, xyz)
                cand = (d, _stop_label(st), i)
                if best is None or cand < best:
                    best = cand
                    best_idx = i
            if best_idx is None:
                # все оставшиеся без координат — добираем в исходном порядке
                for st in remaining:
                    ordered.append(st)
                remaining = []
                break
            st = remaining.pop(best_idx)
            ordered.append(st)
            cur = _xyz_of(st) or cur

    for i, st in enumerate(ordered, 1):
        st["order_index"] = i
        if _xyz_of(st) is None:
            unknown_coords_notes.append("координаты неизвестны: %s — плечо не "
                                        "рассчитано" % _stop_label(st))

    # явные пометки: две РАЗНЫЕ станции в одной системе
    same_system_notes: list[str] = []
    by_sys: dict = {}
    for st in ordered:
        sys_l = str(st.get("system_name") or "").strip().lower()
        if not sys_l:
            continue
        by_sys.setdefault(sys_l, []).append(st)
    for sys_l, group in by_sys.items():
        if len(group) > 1:
            idxs = ", ".join(str(st.get("order_index")) for st in group)
            same_system_notes.append(
                "Две и более стыковки в одной системе %s (остановки № %s) — это "
                "РАЗНЫЕ станции: посадка выполняется в каждой отдельно."
                % (group[0].get("system_name"), idxs))

    # плечи: якорь -> stop1 -> ... -> stopN -> якорь (обратное плечо)
    legs: list[RouteLeg] = []
    total = 0.0
    total_known = True
    over_idx: list[int] = []
    seq = [(str(anchor_name or "?"), anchor_xyz_t)] + \
          [(_stop_label(st), _xyz_of(st)) for st in ordered] + \
          [(str(anchor_name or "?") + " (обратное плечо)", anchor_xyz_t)]
    for i in range(len(seq) - 1):
        (from_label, p1), (to_label, p2) = seq[i], seq[i + 1]
        if p1 is None or p2 is None:
            legs.append(RouteLeg(from_label, to_label, None, None, False,
                                 "дистанция неизвестна (нет координат)"))
            total_known = False
            continue
        d = _euclid(p1, p2)
        if d <= 1e-9:
            jumps = 0
            over = False
            over_text = None
        else:
            jumps = max(1, math.ceil(d / float(jump_range_ly)))
            over = d > float(jump_range_ly) + 1e-9
            over_text = None
            if over:
                over_text = ("ПРЕВЫШЕНИЕ ДАЛЬНОСТИ ПРЫЖКА: плечо %g ly > дальности "
                             "корабля %g ly — одним прыжком нелетно; %d прыжков "
                             "[ОЦЕНКА] требуют цепочки систем, которая не "
                             "проверялась." % (d, float(jump_range_ly), jumps))
                over_idx.append(len(legs))
            total += d
        legs.append(RouteLeg(from_label, to_label, round(d, 2), jumps, over,
                             over_text))
    total = round(total, 2) if (total_known and ordered) else None

    route = RouteOrder(
        order=ordered, legs=legs, total_distance_ly=total,
        over_range_legs=tuple(over_idx), dedup_notes=tuple(dedup_notes),
        same_system_notes=tuple(same_system_notes),
        unknown_coords_notes=tuple(unknown_coords_notes))
    return replace(route, text=route_text(route))


def route_text(route: RouteOrder) -> str:
    """Текст маршрута для экспорта/диалога: порядок объезда, плечи в прыжках,
    обратное плечо, пометки превышения дальности, дедупа и односистемности,
    ОБЯЗАТЕЛЬная пометка «эвристика порядка, не оптимум»."""
    lines: list[str] = ["Маршрут по плану закупки (порядок объезда остановок):",
                        HEURISTIC_NOTE, ""]
    if not route.order:
        lines.append("Остановок для объезда нет — маршрут не строится.")
        return "\n".join(lines)
    for i, st in enumerate(route.order):
        leg = route.legs[i] if i < len(route.legs) else None
        leg_s = ""
        if leg is not None:
            if leg.distance_ly is None:
                leg_s = " (переход: %s)" % (leg.over_range_text or "дистанция неизвестна")
            else:
                leg_s = " — %g ly от предыдущей остановки, ~%d прыжк. [ОЦЕНКА]" \
                        % (leg.distance_ly, leg.jumps or 0)
                if leg.over_range_text:
                    leg_s += " ВНИМАНИЕ: %s" % leg.over_range_text
        lines.append("%d) %s%s" % (st.get("order_index", i + 1),
                                   _stop_label(st), leg_s))
        if st.get("stop_cost"):
            lines.append("   Позиции остановки: %s CR"
                         % "{:,}".format(int(st["stop_cost"])).replace(",", " "))
    back = route.legs[-1] if route.legs else None
    if back is not None:
        if back.distance_ly is None:
            lines.append("Обратное плечо к якорю (%s): дистанция неизвестна."
                         % back.to_label)
        else:
            s = ("Обратное плечо к якорю (%s): %g ly, ~%d прыжк. [ОЦЕНКА]"
                 % (back.to_label, back.distance_ly, back.jumps or 0))
            if back.over_range_text:
                s += " ВНИМАНИЕ: %s" % back.over_range_text
            lines.append(s)
    if route.total_distance_ly:
        lines.append("Суммарная длина маршрута: ~%g ly [ОЦЕНКА — прямые расстояния "
                     "между точками, без учёта внеполётной навигации]."
                     % route.total_distance_ly)
    for note in route.dedup_notes:
        lines.append("Дедупликация: %s" % note)
    for note in route.same_system_notes:
        lines.append("Внимание: %s" % note)
    for note in route.unknown_coords_notes:
        lines.append("Внимание: %s" % note)
    lines.append(JUMPS_ESTIMATE_NOTE)
    return "\n".join(lines)


def compute_ship_jump_range(ship: str, data_root=None) -> float:
    """Дальность прыжка корабля (ly) через app.jump_range (чтение data/ только
    внутри jump_range; результат — [ОЦЕНКА] для internal-масс, см. jump_range).
    Тонкая обёртка: route_order сам данные корабля не читает."""
    from app import jump_range
    return float(jump_range.compute_jump_range(ship, data_root=data_root).jump_range_ly)