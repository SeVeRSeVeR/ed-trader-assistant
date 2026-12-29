"""app/price_chart.py — мини-график истории цен (фича F9, пакет 2026-12-29).

ТОЛЬКО QPainter (без QtCharts: в packaged-сборке Qt6Charts.dll НЕ бандлится —
см. build/EDTraderAssistant.spec и _expert_reports/feat-f9-analysis.md §4;
прецедент рисования в проекте — app/overlay_window.py paintEvent).

Виджет PriceHistoryChart:
- set_data(points) — список (datetime, buy_price, sell_price); цена 0
  трактуется как «станция не торгует» (None, семантика data_layer), точка
  с обеими None пропускается;
- точек < 2 — ЧЕСТНАЯ ПЛАШКА («истории пока нет, накапливается с
  следующих синхронизаций»), график не рисуется;
- иначе paintEvent: сетка, две линии (покупка/сбыт), подписи
  осей (даты X; min/center/max цен Y), тултип по ближайшей точке.

Чистые хелперы (_to_points, _scale_points, _axis_values, _nearest_point)
тестируются без Qt-рендера.
"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QLabel, QToolTip, QVBoxLayout, QWidget

from app.tooltip_utils import set_widget_tooltip

PLACEHOLDER_TEXT = (
    "Истории цен пока нет — она накапливается с следующих синхронизаций "
    "региона. График появится после второго снимка цен этой станции."
)

# Цвета — из существующей палитры проекта (новых hex не введено):
# акцент #8fb8d8 (покупка), зелёный #4caf50 (сбыт), фон/текст терминала.
_BUY_COLOR = QColor("#8fb8d8")
_SELL_COLOR = QColor("#4caf50")
_GRID_COLOR = QColor("#565c63")
_TEXT_COLOR = QColor("#e8e8e8")

_MARGIN_L = 56
_MARGIN_R = 8
_MARGIN_T = 8
_MARGIN_B = 22


def _to_points(raw) -> list[tuple[datetime, int | None, int | None]]:
    """(ts, buy, sell) -> нормализованный список точек.

    0 (или отрицательное/мусор) в цене -> None («станция не торгует»,
    семантика data_layer: 0 = НЕ продаётся/НЕ покупает); точка, где обе
    цены None, ПРОПУСКАЕТСЯ (рисовать нечего)."""
    out: list[tuple[datetime, int | None, int | None]] = []
    for item in raw or []:
        try:
            ts, buy, sell = item
        except (TypeError, ValueError):
            continue
        if not isinstance(ts, datetime):
            continue
        b = int(buy) if isinstance(buy, (int, float)) and not \
            isinstance(buy, bool) and int(buy) > 0 else None
        s = int(sell) if isinstance(sell, (int, float)) and not \
            isinstance(sell, bool) and int(sell) > 0 else None
        if b is None and s is None:
            continue
        out.append((ts, b, s))
    return out


def _axis_values(points) -> tuple[float, float]:
    """(min, max) цен по всем непустым значениям buy/sell; при min==max —
    диапазон ±10 % (иначе линия лежала бы на одном пикселе)."""
    vals = [v for _ts, b, s in points for v in (b, s) if v is not None]
    if not vals:
        return 0.0, 1.0
    lo, hi = float(min(vals)), float(max(vals))
    if lo == hi:
        pad = max(1.0, lo * 0.10)
        return lo - pad, hi + pad
    return lo, hi


def _scale_points(points, width: int, height: int) -> list[dict]:
    """Точки -> экранные координаты {pos: QPointF, ts, buy, sell} в
    рабочих границах виджета (x — по порядку снимков, y — по цене)."""
    plot_w = max(1, width - _MARGIN_L - _MARGIN_R)
    plot_h = max(1, height - _MARGIN_T - _MARGIN_B)
    lo, hi = _axis_values(points)
    span = hi - lo if hi > lo else 1.0
    n = len(points)
    out = []
    for i, (ts, b, s) in enumerate(points):
        x = (_MARGIN_L + (plot_w * i / (n - 1) if n > 1 else plot_w / 2.0))
        yb = (_MARGIN_T + plot_h * (1.0 - (b - lo) / span)) \
            if b is not None else None
        ys = (_MARGIN_T + plot_h * (1.0 - (s - lo) / span)) \
            if s is not None else None
        out.append({"pos": QPointF(x, 0), "ts": ts, "buy": b, "sell": s,
                    "buy_y": yb, "sell_y": ys})
    return out


def _axis_ticks(points, height: int) -> list[tuple[str, float]]:
    """Подписи оси Y: (текст, y) — min / центр / max диапазона."""
    lo, hi = _axis_values(points)
    plot_h = max(1, height - _MARGIN_T - _MARGIN_B)
    mid = (lo + hi) / 2.0
    # Единица измерения — у min/max (UX-29 N4, Р-4.3): «CR».
    return [
        ("%d CR" % round(hi), _MARGIN_T),
        ("%d" % round(mid), _MARGIN_T + plot_h / 2.0),
        ("%d CR" % round(lo), _MARGIN_T + plot_h),
    ]


def _x_label_x(cx: int, w: int, width: int = 80) -> int:
    """Левый край прямоугольника подписи даты по X: центр `cx`, ширина
    `width`, кламнится по границам виджета [0, w-width] — иначе первая/
    последняя дата обрезаются краем (UX-29 N4, UX-2 Р-4.1)."""
    return min(max(int(cx) - width // 2, 0), max(0, w - width))


def _nearest_point(scaled: list[dict], pos: QPoint, radius: float = 8.0):
    """Ближайшая к курсору точка (по X) в пределах `radius` px; None — нет."""
    best = None
    best_dx = radius + 1.0
    for item in scaled:
        dx = abs(item["pos"].x() - pos.x())
        if dx < best_dx:
            best_dx = dx
            best = item
    return best if best_dx <= radius else None


class PriceHistoryChart(QWidget):
    """Мини-график цен товара по снимкам (покупка/сбыт), QPainter-only."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(140)
        self.setMaximumHeight(200)
        self.setMinimumWidth(480)
        self.setMouseTracking(True)
        # Стандарт тултипов проекта (этап 08 §2, UX-29 N4): строки ≤78 зн.,
        # нормализация — через set_widget_tooltip (идемпотентна).
        set_widget_tooltip(self,
            "История цен товара по сохранённым снимкам синхронизаций\n"
            "(локальный склад, без сети). Наведите курсор на точку —\n"
            "дата и цены покупки/сбыта.")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self._placeholder = QLabel(PLACEHOLDER_TEXT)
        self._placeholder.setWordWrap(True)
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._placeholder)
        self._points: list = []
        self.set_data([])

    def set_data(self, points) -> None:
        """Принять сырые точки (ts, buy, sell) и перерисоваться."""
        self._points = _to_points(points)
        enough = len(self._points) >= 2
        self._placeholder.setVisible(not enough)
        self.update()

    def paintEvent(self, event):  # noqa: N802 — имя Qt
        if len(self._points) < 2:
            return
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            w, h = self.width(), self.height()
            scaled = _scale_points(self._points, w, h)
            # сетка + подписи Y
            grid_pen = QPen(_GRID_COLOR)
            grid_pen.setWidth(1)
            painter.setPen(grid_pen)
            for _label, y in _axis_ticks(self._points, h):
                painter.drawLine(_MARGIN_L, int(y), w - _MARGIN_R, int(y))
            font = painter.font()
            font.setPointSizeF(max(7.0, font.pointSizeF() - 1.0))
            painter.setFont(font)
            painter.setPen(QPen(_TEXT_COLOR))
            for label, y in _axis_ticks(self._points, h):
                painter.drawText(0, int(y) - 6, _MARGIN_L - 2, 12,
                                 Qt.AlignmentFlag.AlignRight, label)
            # подписи X: первая/средняя/последняя дата
            n = len(scaled)
            for idx in sorted({0, n // 2, n - 1}):
                ts = scaled[idx]["ts"]
                x_rect = _x_label_x(int(scaled[idx]["pos"].x()), w)
                painter.drawText(
                    x_rect, h - _MARGIN_B + 4,
                    80, 14, Qt.AlignmentFlag.AlignCenter,
                    ts.strftime("%d.%m.%y"))
            # линии buy/sell (пропуски None — разрывы линии)
            for key, color in (("buy_y", _BUY_COLOR), ("sell_y", _SELL_COLOR)):
                pen = QPen(color)
                pen.setWidth(2)
                painter.setPen(pen)
                path = QPainterPath()
                started = False
                for item in scaled:
                    y = item[key]
                    if y is None:
                        started = False
                        continue
                    pt = QPointF(item["pos"].x(), y)
                    if not started:
                        path.moveTo(pt)
                        started = True
                    else:
                        path.lineTo(pt)
                painter.drawPath(path)
            # легенда
            painter.setPen(QPen(_BUY_COLOR))
            painter.drawText(_MARGIN_L + 4, _MARGIN_T + 4, "покупка")
            painter.setPen(QPen(_SELL_COLOR))
            painter.drawText(_MARGIN_L + 70, _MARGIN_T + 4, "сбыт")
        finally:
            painter.end()

    def mouseMoveEvent(self, event):  # noqa: N802 — имя Qt
        if len(self._points) < 2:
            return
        scaled = _scale_points(self._points, self.width(), self.height())
        item = _nearest_point(scaled, event.pos())
        if item is None:
            QToolTip.hideText()
            return
        parts = ["%s" % item["ts"].strftime("%d.%m.%Y %H:%M")]
        parts.append("покупка: %s CR" % "{:,}".format(item["buy"])
                     .replace(",", " ") if item["buy"] is not None
                     else "покупка: станция не торгует")
        parts.append("сбыт: %s CR" % "{:,}".format(item["sell"])
                     .replace(",", " ") if item["sell"] is not None
                     else "сбыт: станция не торгует")
        QToolTip.showText(event.globalPos(), "\n".join(parts), self)