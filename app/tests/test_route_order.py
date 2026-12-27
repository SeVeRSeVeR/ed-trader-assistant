"""Тесты app/route_order.py — упорядочивание остановок плана закупки
nearest-neighbour от якоря + плечи + проверка дальности (06B волна 4A, пункт 7).

Изоляция: координаты остановок — синтетическая фикстура в формате
equipment_engine.plan_shopping (зона equipment_engine.py:700; файл НЕ читается
и НЕ меняется). Helper compute_ship_jump_range читает настоящие data/coriolis
через app.jump_range (только чтение) и пропускается при отсутствии данных.
Запуск: из корня `python -m pytest app/tests/test_route_order.py -q` или
`python app/tests/test_route_order.py` (run_all.py)."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.route_order import (HEURISTIC_NOTE, compute_ship_jump_range,  # noqa: E402
                             order_route, route_text)


def _stop(name, system, xyz, mid=None, cost=0):
    return {"market_id": mid, "station_name": name, "system_name": system,
            "xyz": xyz, "distance_ly": 0.0, "items": [], "stop_cost": cost}


def test_nearest_neighbour_order_and_legs():
    anchor = (0.0, 0.0, 0.0)
    stops = [
        _stop("Far Station", "Alpha", (50.0, 0.0, 0.0), mid=1),
        _stop("Near Station", "Beta", (3.0, 4.0, 0.0), mid=2),   # dist 5 — первая
        _stop("Mid Station", "Gamma", (10.0, 0.0, 0.0), mid=3),  # dist 10 — вторая
    ]
    r = order_route(stops, "Sol", anchor, jump_range_ly=15.0)
    # nearest-neighbour: Near(5) -> Mid(10) -> Far(50-10=40 от Mid)
    assert [s["station_name"] for s in r.order] == \
        ["Near Station", "Mid Station", "Far Station"]
    assert [s["order_index"] for s in r.order] == [1, 2, 3]
    # плечи: якорь->1, 1->2, 2->3 + ОБРАТНОЕ плечо к якорю = 4
    assert len(r.legs) == 4
    assert r.legs[0].from_label == "Sol"
    assert r.legs[-1].to_label.endswith("(обратное плечо)")
    assert r.legs[0].distance_ly == 5.0 and r.legs[0].jumps == 1
    # Near(3,4,0) -> Mid(10,0,0): sqrt(7^2 + 4^2) = sqrt(65) ≈ 8.06
    assert abs(r.legs[1].distance_ly - 8.06) < 0.01
    assert r.legs[1].jumps == 1
    # плечо Mid->Far: 40 ly > 15 -> превышение дальности
    far_leg = r.legs[2]
    assert far_leg.distance_ly == 40.0
    assert far_leg.over_range is True
    assert "ПРЕВЫШЕНИЕ ДАЛЬНОСТИ ПРЫЖКА" in (far_leg.over_range_text or "")
    assert 2 in r.over_range_legs
    # обратное плечо Far(50)->якорь(0): 50 ly, тоже превышение
    assert r.legs[-1].over_range is True
    # пометки честности в тексте
    t = route_text(r)
    assert "эвристика" in t.lower() and "не оптимум" in t.lower()
    assert "[ОЦЕНКА]" in t
    assert HEURISTIC_NOTE in t


def test_legs_distances_exact():
    # проверка арифметики плеч на простой оси
    stops = [_stop("S1", "Sys1", (10.0, 0.0, 0.0), mid=1),
             _stop("S2", "Sys2", (25.0, 0.0, 0.0), mid=2)]
    r = order_route(stops, "Anchor", (0.0, 0.0, 0.0), jump_range_ly=30.0)
    # порядок: S1(10) -> S2(15 от S1); обратное 25
    assert [s["station_name"] for s in r.order] == ["S1", "S2"]
    assert r.legs[0].distance_ly == 10.0 and r.legs[0].jumps == 1
    assert r.legs[1].distance_ly == 15.0 and r.legs[1].jumps == 1
    assert r.legs[2].distance_ly == 25.0 and r.legs[2].jumps == 1
    assert r.total_distance_ly == 50.0
    assert not any(leg.over_range for leg in r.legs)


def test_dedup_same_station_not_allowed():
    stops = [
        _stop("Dup Station", "SysX", (10.0, 0.0, 0.0), mid=7),
        _stop("Dup Station", "SysX", (10.0, 0.0, 0.0), mid=7),  # повтор — отбросить
        _stop("Other", "SysY", (20.0, 0.0, 0.0), mid=8),
    ]
    r = order_route(stops, "Anchor", (0.0, 0.0, 0.0), jump_range_ly=30.0)
    assert len(r.order) == 2
    assert len(r.dedup_notes) == 1
    assert "Повторный заезд" in r.dedup_notes[0]
    assert "Повторный заезд" in route_text(r)


def test_two_stations_same_system_marked_explicitly():
    stops = [
        _stop("Station A", "HIP 97950", (10.0, 0.0, 0.0), mid=1),
        _stop("Station B", "HIP 97950", (12.0, 0.0, 0.0), mid=2),  # ДРУГАЯ станция
    ]
    r = order_route(stops, "Anchor", (0.0, 0.0, 0.0), jump_range_ly=30.0)
    assert len(r.order) == 2
    assert len(r.same_system_notes) == 1
    note = r.same_system_notes[0]
    assert "HIP 97950" in note and "РАЗНЫЕ станции" in note
    assert "стыковки в одной системе" in route_text(r)


def test_unknown_coords_honest():
    stops = [
        _stop("NoCo", "Sys1", None, mid=1),
        _stop("HasCo", "Sys2", (10.0, 0.0, 0.0), mid=2),
    ]
    r = order_route(stops, "Anchor", (0.0, 0.0, 0.0), jump_range_ly=30.0)
    assert len(r.unknown_coords_notes) == 1
    assert "координаты неизвестны" in r.unknown_coords_notes[0]
    # плечо к NoCo — дистанция неизвестна (не выдумывается)
    leg_to_noco = next(l for l in r.legs if "NoCo" in l.to_label)
    assert leg_to_noco.distance_ly is None
    assert r.total_distance_ly is None  # не все плечи известны — суммы нет


def test_no_anchor_coords_order_unchanged():
    stops = [_stop("S1", "Sys1", (10.0, 0.0, 0.0), mid=1),
             _stop("S2", "Sys2", (5.0, 0.0, 0.0), mid=2)]
    r = order_route(stops, "Anchor", None, jump_range_ly=30.0)
    # якорь без координат — порядок НЕ меняется (честно), плечи к якорю — None;
    # плечо между станциями с известными координатами считается
    assert [s["station_name"] for s in r.order] == ["S1", "S2"]
    assert r.legs[0].distance_ly is None   # якорь -> S1
    assert r.legs[1].distance_ly == 5.0    # S1 -> S2 (координаты известны)
    assert r.legs[-1].distance_ly is None  # S2 -> якорь (обратное плечо)
    assert r.total_distance_ly is None     # не все плечи известны — суммы нет


def test_bad_jump_range_rejected():
    for bad in (0, -5.0, None, "15"):
        try:
            order_route([], "Anchor", (0.0, 0.0, 0.0), jump_range_ly=bad)
        except ValueError:
            continue
        raise AssertionError("jump_range_ly=%r должен вызываться ValueError" % (bad,))


def test_empty_stops_honest_text():
    r = order_route([], "Anchor", (0.0, 0.0, 0.0), jump_range_ly=15.0)
    assert r.order == []
    assert "Остановок для объезда нет" in r.text


def test_compute_ship_jump_range_helper():
    data = ROOT / "data" / "coriolis" / "ships"
    if not data.is_dir():
        return  # данных нет — тест пропускается (само-изоляция)
    with tempfile.TemporaryDirectory():
        jr = compute_ship_jump_range("adder")
    assert isinstance(jr, float) and jr > 0


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("ok:", t.__name__)
    print("ROUTE ORDER: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())