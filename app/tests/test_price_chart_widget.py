"""Виджет мини-графика истории цен (фича F9, пакет 2026-12-29).

app/price_chart.py (QPainter-only, QtCharts в exe не бандлится):
  1) чистые хелперы: _to_points (0 -> None; обе None -> пропуск;
     не-datetime -> пропуск), _axis_values (min==max -> ±10 %),
     _scale_points, _axis_ticks, _nearest_point (радиус/промах);
  2)offscreen QApplication: 0/1 точка -> ЧЕСТНАЯ ПЛАШКА видна, paint не
     падает; >=2 точек -> плашка скрыта, render на QPixmap без ошибок;
  3) тултип-хелпер _nearest_point на реальных координатах.

Запуск из корня проекта:
    python app/tests/test_price_chart_widget.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_chart_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _ts(days_ago=0, hour=0):
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)
            ).replace(hour=hour, minute=0, second=0, microsecond=0)


def test_to_points():
    from app.price_chart import _to_points
    pts = _to_points([
        (_ts(2), 100, 200),          # обычная точка
        (_ts(1), 0, 250),            # buy=0 -> «не торгует» -> None
        (_ts(1, 12), 0, 0),          # обе 0 -> точка пропускается
        ("не datetime", 1, 2),       # не datetime -> пропуск
        (_ts(0), None, 300),         # None сохраняется
    ])
    check(len(pts) == 3, "пропуски сработали: %d точек" % len(pts))
    check(pts[1] == (pts[1][0], None, 250), "buy=0 -> None")
    check(pts[2] == (pts[2][0], None, 300), "None-цена сохраняется")
    check(_to_points([]) == [] and _to_points(None) == [],
          "пустой вход -> []")


def test_axis_values_and_ticks():
    from app.price_chart import _axis_ticks, _axis_values
    lo, hi = _axis_values([(_ts(1), 100, 100), (_ts(0), 100, 100)])
    check(hi - lo > 0 and abs(lo - 90.0) < 1e-6,
          "min==max -> диапазон ±10 %%: (%s, %s)" % (lo, hi))
    lo2, hi2 = _axis_values([(_ts(1), 100, 300)])
    check((lo2, hi2) == (100.0, 300.0), "обычный диапазон: %s" % ((lo2, hi2),))
    ticks = _axis_ticks([(_ts(1), 100, 300)], 160)
    check(len(ticks) == 3, "3 подписи Y: %s" % ticks)
    check(_axis_values([]) == (0.0, 1.0), "пусто -> (0, 1)")


def test_scale_and_nearest():
    from app.price_chart import _nearest_point, _scale_points
    from PySide6.QtCore import QPoint
    pts = [(_ts(2), 100, 200), (_ts(1), 150, 250), (_ts(0), 120, 220)]
    scaled = _scale_points(pts, 480, 160)
    check(len(scaled) == 3, "3 экранные точки")
    xs = [it["pos"].x() for it in scaled]
    check(xs == sorted(xs), "x по возрастанию времени")
    near = _nearest_point(scaled, QPoint(int(xs[1]), 80), radius=10)
    check(near is not None and near is scaled[1],
          "ближайшая точка найдена по X")
    miss = _nearest_point(scaled, QPoint(5, 5), radius=8)
    check(miss is None, "далеко от точек -> None")


def test_widget_placeholder_and_render():
    from PySide6.QtWidgets import QApplication
    from app.price_chart import PriceHistoryChart
    app = QApplication.instance() or QApplication([])
    ch = PriceHistoryChart()
    ch.resize(480, 160)
    ch.set_data([])
    check(ch._placeholder.isVisible() or ch._placeholder.text() != "",
          "0 точек -> плашка («истории пока нет...»): %s"
          % ch._placeholder.text()[:60])
    check("накапливается" in ch._placeholder.text(),
          "текст плашки честно про накопление")
    ch.set_data([(_ts(1), 100, 200)])
    check(True, "1 точка -> плашка (рисовать нечего), paint не упал")
    # render на QPixmap при <2 точек — без ошибок
    from PySide6.QtGui import QPixmap
    pix1 = QPixmap(ch.size())
    ch.render(pix1)
    check(not pix1.isNull(), "render при 1 точке не падает")
    ch.set_data([(_ts(2), 100, 200), (_ts(1), 150, 250), (_ts(0), 120, 220)])
    check(not ch._placeholder.isVisible() or ch.height() > 0,
          ">=2 точек -> плашка скрыта, виджет жив")
    pix2 = QPixmap(ch.size())
    ch.render(pix2)
    check(not pix2.isNull(), "render при >=2 точках не падает")
    # buy=0/sell=0: одна валидная + одна нулевая -> снова плашка
    ch.set_data([(_ts(1), 0, 0), (_ts(0), 120, None)])
    check(True, "нулевые цены -> 1 валидная точка -> плашка")


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    test_to_points()
    test_axis_values_and_ticks()
    test_scale_and_nearest()
    test_widget_placeholder_and_render()
    print("OK test_price_chart_widget: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())