"""app/overlay_window.py — окно оверлея поверх игры (ночная сессия 2026-12-29,
этап 06; контракт — вердикт instructions/2026-12-29/reports/06-overlay-consensus.md,
CONSENSUS_REACHED).

Состав модуля (вердикт §1): класс OverlayWindow(QWidget), frozen dataclass
OverlaySnapshot и все константы стиля/сеток (TEXT_RGB, BASE_RGB, TRANSP_MAX_PCT,
TRANSP_STEP_PCT, TRANSP_GRID, OVERLAY_REPAINT_MS) — единый модуль, отдельными
файлами НЕ плодим.

Красные линии (вердикт §1, §14):
  - модуль НЕ импортирует app/window (данные — аргументом-снимком от окна);
  - оверлей — пассивный отображатель: без сети, без запуска внешних команд,
    без файлового I/O (тест «без сети» — app/tests/test_overlay_window.py);
  - настройки не читаются из системного реестра — только через переданный
    объект (app/settings.py); поля читаются через getattr с дефолтами §5.

Жизненный цикл (вердикт §4): только hide()/show(); closeEvent -> event.ignore()
+ hide_overlay(); repaint-QTimer (OVERLAY_REPAINT_MS=5000) создан НЕ запущен,
start в show_overlay, stop в hide_overlay и в _stop_timers (aboutToQuit);
метод обновления данных НИКОГДА не вызывает show/activateWindow/raise_.

Прозрачность (вердикт §9): ТОЛЬКО RGBA-подложка BASE_RGB с
alpha=round(255*(1-t/100)) в paintEvent; setWindowOpacity ЗАПРЕЩЁН;
WA_TranslucentBackground ставится в конструкторе НАВСЕГДА и не переключается.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
                               QWidget)

from app.age_scale import AGE_LABELS, age_flag, age_text, age_tooltip
from app.equipment_engine import age_hours_from_iso
from app.route_tracker import STALE_MINUTES

# ---------------------------------------------------------------- константы
# Палитра вердикта §9.3 (единый источник для теста контраста).
TEXT_RGB = (232, 232, 232)          # #e8e8e8 — ЕДИНСТВЕННЫЙ цвет текста
BASE_RGB = (0x2B, 0x2E, 0x33)       # #2b2e33 — подложка контейнера
TRANSP_MAX_PCT = 25                 # жёсткий диапазон ползунка 0–25 %
TRANSP_STEP_PCT = 5                 # шаг UI 5 %
TRANSP_GRID = tuple(range(0, TRANSP_MAX_PCT + 1, TRANSP_STEP_PCT))
OVERLAY_REPAINT_MS = 5000           # КОНСТАНТА КОДА, не поле настроек (§4.1)

# Флаги окна (вердикт §2.1): выставляются ТОЛЬКО в конструкторе; на видимом
# окне setWindowFlags() НЕ вызывать (пересоздаёт окно, visible=False).
OVERLAY_WINDOW_FLAGS = (
    Qt.WindowType.Tool
    | Qt.WindowType.FramelessWindowHint
    | Qt.WindowType.WindowStaysOnTopHint
    | Qt.WindowType.WindowDoesNotAcceptFocus
)

# Геометрия (вердикт §10.1, §11.1).
OVERLAY_WIDTH_DEFAULT = 340
OVERLAY_WIDTH_MIN = 280
OVERLAY_WIDTH_MAX = 460
OVERLAY_SCREEN_WIDTH_FRACTION = 0.45   # потолок min(460, 0.45*ширина экрана)
OVERLAY_EDGE_MARGIN_PX = 24            # отступ позиции по умолчанию от краёв
HEADER_HEIGHT_PX = 22                  # drag-handle заголовка
CLOSE_BTN_SIZE_PX = 20                 # кнопка «Скрыть» в заголовке
LINE_SPACING_PX = 3                    # межстрочный интервал
MARGIN_SIDES_PX = 8                    # отступы лево/право
MARGIN_TOP_BOTTOM_PX = 6               # отступы верх/низ
COMPACT_MARGIN_SIDES_PX = 4            # 80–99 % масштаба — только отступы
COMPACT_MARGIN_TB_PX = 3

# Тексты (вердикт §7 B0, §12.3 — формулировки дословно).
TITLE_NO_ROUTE = "Маршрут не выбран — откройте помощник"
TITLE_ROUTE = "Маршрут"
TITLE_PLAN = "План"
HINT_CLICK_THROUGH = "клик сквозь — скрыть: меню трея"
CLOSE_BTN_TOOLTIP = "Скрыть оверлей — вернуть можно из трея или «Настроек»"
CLOSE_BTN_GLYPH = "×"
STALE_HINT = " данные могут быть устарели"   # порог STALE_MINUTES (§8 п.4)


def alpha_for_pct(pct: int) -> int:
    """Alpha подложки по формуле вердикта §9.2: round(255*(1-t/100)).
    Python round() — банкерское (t=10 -> 229.5 -> 230)."""
    return round(255 * (1 - pct / 100))


def _clamp_int(value, lo: int, hi: int, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(lo, min(hi, value))


def _parse_iso(ts):
    """ISO-метка журнала/дамп-таймстемп -> aware datetime (UTC); None — нет/битая.
    Локальная копия конвенции route_tracker._parse_ts ('Z' -> '+00:00')."""
    if not ts or not isinstance(ts, str):
        return None
    try:
        dt = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _fmt_t(value) -> str:
    if value is None:
        return "—"
    return ("%g" % value).replace(".", ",")


def _fmt_cr(value) -> str:
    if value is None:
        return "—"
    return "%s CR" % format(int(round(value)), ",d").replace(",", " ")


def _fmt_pct(value) -> str:
    if value is None:
        return "—"
    return ("%g" % value).replace(".", ",")


def _age_str_sec(age_sec: float) -> str:
    """Возраст события в лексике панели трекера: «N с/мин/ч назад»
    (та же форма, что route_tracker._age_str — порог/лексика вердикта §8 п.4)."""
    if age_sec < 0:
        age_sec = 0.0
    if age_sec < 60:
        return "%d с" % int(age_sec)
    minutes = int(age_sec // 60)
    if minutes < 60:
        return "%d мин" % minutes
    return "%d ч" % (minutes // 60)


def clamp_position(x: int, y: int, w: int, h: int, screens=None):
    """Clamp позиции окна в availableGeometry экранов (вердикт §11.3).

    1) экран с максимальной площадью пересечения прямоугольника (x,y,w,h) с
       availableGeometry; если пересечений нет — primaryScreen().availableGeometry()
       и левый верхний угол с отступом OVERLAY_EDGE_MARGIN_PX;
    2) x = min(max(x, scr.left()), scr.right()+1-w); y — аналогично.
    Возвращает (x, y)."""
    screens = screens or QGuiApplication.screens()
    if not screens:
        return x, y
    rect_x2, rect_y2 = x + w, y + h
    best, best_area = None, 0
    for scr in screens:
        avail = scr.availableGeometry()
        ix = max(0, min(rect_x2, avail.right() + 1) - max(x, avail.left()))
        iy = max(0, min(rect_y2, avail.bottom() + 1) - max(y, avail.top()))
        area = ix * iy
        if area > best_area:
            best, best_area = scr, area
    if best is None or best_area == 0:
        avail = (QGuiApplication.primaryScreen() or screens[0]).availableGeometry()
        return (avail.left() + OVERLAY_EDGE_MARGIN_PX,
                avail.top() + OVERLAY_EDGE_MARGIN_PX)
    avail = best.availableGeometry()
    x = min(max(x, avail.left()), avail.right() + 1 - w)
    y = min(max(y, avail.top()), avail.bottom() + 1 - h)
    return x, y


# ---------------------------------------------------------------- снимок
@dataclass(frozen=True)
class OverlaySnapshot:
    """Срез данных для оверлея (вердикт §7.3) — строит ОКНО (_build_overlay_snapshot,
    зона OX-3); оверлей только отображает. Все поля nullable — деградация честная,
    выдумки нет."""
    built_at: datetime                 # aware UTC — когда ОКНО построило срез
    # --- B0–B2: маршрут ---
    route_active: bool                 # _route_tracker is not None and state
    route_step: int | None             # 1 | 2 | None — короткие строки «Шаг i/2»
    route_status: str | None           # "active"|"done"|"unmatched"|None
    route_lines: tuple[str, ...]       # ПОЛНЫЕ строки status_text() — тултип
    commodity_name: str | None
    buy_station: str | None
    buy_system: str | None
    sell_station: str | None
    sell_system: str | None
    planned_t: float | None
    # --- B3: плановая экономика (None, если захват Q5 не сделан/после
    #     перезапуска — блок честно молчит о марже) ---
    plan_profit_cr: int | None
    plan_margin_pct: float | None
    plan_time_min: float | None        # [ОЦЕНКА] — пометку ставит оверлей
    econ_source: str | None            # age_scale.SOURCE_* того же оффера, что в окне
    econ_data_date: str | None         # ISO-время ДАННЫХ (dump_date / market ts)
    # --- B3-факт (из RouteTracker.state, доступно ВСЕГДА при route_active) ---
    bought_t: float | None
    spent_cr: int | None
    sold_t: float | None
    revenue_cr: int | None
    # --- B4: трюм ---
    cargo_capacity_t: float | None     # None — capacity недоступна
    cargo_used_t: float | None         # None — Cargo.json нет (found=False)
    # --- B5–B6: статус и позиция ---
    balance_cr: int | None
    fuel_main_t: float | None
    fuel_reserve_t: float | None
    status_ts: str | None              # timestamp Status.json — «снимок <ts>»
    position_system: str | None
    position_station: str | None
    last_event: str | None             # «Docked»/«FSDJump»/...
    last_event_ts: str | None          # timestamp последнего события журнала

    def free_cargo_t(self) -> float | None:
        if self.cargo_capacity_t is None or self.cargo_used_t is None:
            return None
        return self.cargo_capacity_t - self.cargo_used_t


# ---------------------------------------------------------------- окно
class OverlayWindow(QWidget):
    """Оверлей поверх игры: top-level Tool-окно без родителя (вердикт §1–§2).

    Единственный экземпляр создаёт и хранит MainWindow._overlay (зона OX-3);
    этот класс — чистый виджет: данные получает аргументом-снимком, настройки —
    объектом AppSettings через apply_settings().
    """

    visibility_changed = Signal(bool)   # ЕДИНЫЙ источник истины о видимости

    def __init__(self) -> None:
        super().__init__(None, OVERLAY_WINDOW_FLAGS)
        # Атрибуты — ТОЛЬКО в конструкторе (§2.2): ShowWithoutActivating —
        # показ не активирует окно; TranslucentBackground — НАВСЕГДА (док. Qt:
        # не переключать после show); WA_DeleteOnClose НЕ ставим.
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setObjectName("OverlayWindow")

        self._settings = None
        self._snapshot: OverlaySnapshot | None = None
        self._transp_pct = 0
        self._font_scale_pct = 100
        self._click_through = False
        self._show_route = True
        self._show_status = True
        self._show_cargo = False
        self._show_age = False
        self.drag_offset = QPoint(0, 0)     # обнуляется в release и при hide
        self._dragging = False
        self._press_global = QPoint(0, 0)
        self._press_pos = QPoint(0, 0)
        self._has_saved_pos = False
        self._full_text: dict[QLabel, str] = {}

        self._build_ui()
        self._apply_width()

        self._repaint_timer = QTimer(self)
        self._repaint_timer.setInterval(OVERLAY_REPAINT_MS)
        self._repaint_timer.timeout.connect(self._overlay_repaint)
        # СОЗДАН, НЕ запущен (§4.1): start в show_overlay, stop в hide_overlay.
        app = QGuiApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._stop_timers)

    # -- UI -----------------------------------------------------------------
    def _build_ui(self) -> None:
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(MARGIN_SIDES_PX, MARGIN_TOP_BOTTOM_PX,
                                        MARGIN_SIDES_PX, MARGIN_TOP_BOTTOM_PX)
        self._layout.setSpacing(LINE_SPACING_PX)

        # Заголовок: drag-handle 22 px, B0-текст, подсказка click-through,
        # кнопка «Скрыть» 20×20 (вердикт §10.1, §12.3).
        header = QWidget(self)
        header.setFixedHeight(HEADER_HEIGHT_PX)
        header.setCursor(Qt.CursorShape.SizeAllCursor)
        hbox = QHBoxLayout(header)
        hbox.setContentsMargins(0, 0, 0, 0)
        hbox.setSpacing(4)
        self._title_label = QLabel(TITLE_NO_ROUTE, header)
        self._title_label.setCursor(Qt.CursorShape.SizeAllCursor)
        self._hint_label = QLabel(HINT_CLICK_THROUGH, header)
        self._hint_label.setCursor(Qt.CursorShape.SizeAllCursor)
        self._hint_label.setVisible(False)
        self._close_btn = QPushButton(CLOSE_BTN_GLYPH, header)
        self._close_btn.setFixedSize(CLOSE_BTN_SIZE_PX, CLOSE_BTN_SIZE_PX)
        self._close_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)   # все дети NoFocus
        self._close_btn.setToolTip(CLOSE_BTN_TOOLTIP)
        self._close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_btn.clicked.connect(self.hide_overlay)
        hbox.addWidget(self._title_label)
        hbox.addWidget(self._hint_label)
        hbox.addStretch(1)
        hbox.addWidget(self._close_btn)
        self._layout.addWidget(header)
        self._header = header

        # Блоки данных (вердикт §7). B1 — единственный с переносом на 2 строки
        # (§10.3); остальные — строгая одна строка + эллипс + тултип.
        def _line_label(text=""):
            lbl = QLabel(text, self)
            lbl.setWordWrap(False)
            lbl.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            lbl.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
            self._layout.addWidget(lbl)
            return lbl

        self._step_label = QLabel("", self)          # B1
        self._step_label.setWordWrap(True)
        self._step_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._layout.addWidget(self._step_label)
        self._buy_label = _line_label()              # B2 покупка
        self._sell_label = _line_label()             # B2 продажа
        self._plan_label = _line_label()             # B3
        self._cargo_label = _line_label()            # B4
        self._status_label = _line_label()           # B5
        self._position_label = _line_label()         # B6
        self._age_label = _line_label()              # B7
        self._line_labels = (self._buy_label, self._sell_label, self._plan_label,
                             self._cargo_label, self._status_label,
                             self._position_label, self._age_label)

    def _apply_width(self) -> None:
        """Ширина: дефолт 340, диапазон [280,460], потолок min(460, 0.45*ширины
        экрана) (вердикт §10.1)."""
        screens = QGuiApplication.screens()
        screen_w = 1920
        primary = QGuiApplication.primaryScreen()
        if primary is not None:
            screen_w = primary.availableGeometry().width() or \
                primary.geometry().width()
        elif screens:
            screen_w = screens[0].geometry().width()
        cap = int(OVERLAY_SCREEN_WIDTH_FRACTION * screen_w)
        width = min(OVERLAY_WIDTH_DEFAULT, cap)
        width = max(OVERLAY_WIDTH_MIN, min(width, OVERLAY_WIDTH_MAX))
        self.setFixedWidth(width)

    # -- настройки ----------------------------------------------------------
    def apply_settings(self, settings) -> None:
        """Применение AppSettings (вердикт §3, §5, §9–§12): прозрачность (только
        alpha подложки + update()), шрифт/отступы, позиция, click-through,
        переключатели блоков. НЕ setWindowFlags, НЕ toggle
        WA_TranslucentBackground на видимом окне, НЕ show()."""
        self._settings = settings
        self._transp_pct = _clamp_int(
            getattr(settings, "overlay_transparency_pct", 0),
            0, TRANSP_MAX_PCT, 0)
        self._font_scale_pct = _clamp_int(
            getattr(settings, "overlay_font_scale_pct", 100), 80, 150, 100)
        self._show_route = bool(getattr(settings, "overlay_show_route", True))
        self._show_status = bool(getattr(settings, "overlay_show_status", True))
        self._show_cargo = bool(getattr(settings, "overlay_show_cargo", False))
        self._show_age = bool(getattr(settings, "overlay_show_age", False))

        self._apply_margins()
        self._apply_fonts()
        self.set_click_through(
            bool(getattr(settings, "overlay_click_through", False)))

        # Позиция: сохранённая (clamp) или правый нижний угол с отступом 24 px
        # (вердикт §11.1); move скрытого окна допустим (не adjustSize!).
        x = getattr(settings, "overlay_x", None)
        y = getattr(settings, "overlay_y", None)
        if isinstance(x, int) and not isinstance(x, bool) \
                and isinstance(y, int) and not isinstance(y, bool):
            self._has_saved_pos = True
            self._move_clamped(x, y)
        else:
            self._has_saved_pos = False
            self._move_default_corner()

        if self._snapshot is not None and self.isVisible():
            self._render_blocks()
        if self.isVisible():
            # Смена масштаба/контента в видимом состоянии: adjustSize -> clamp.
            self.adjustSize()
            self._clamp_to_screens()
        self._elide_labels()
        self.update()   # перерисовка подложки (alpha) — без атрибутов/флагов

    def _apply_margins(self) -> None:
        """80–99 % масштаба — только отступы/плотность (компакт-режим), текст
        не уменьшается (вердикт §10.2)."""
        if self._font_scale_pct < 100:
            self._layout.setContentsMargins(COMPACT_MARGIN_SIDES_PX,
                                            COMPACT_MARGIN_TB_PX,
                                            COMPACT_MARGIN_SIDES_PX,
                                            COMPACT_MARGIN_TB_PX)
        else:
            self._layout.setContentsMargins(MARGIN_SIDES_PX, MARGIN_TOP_BOTTOM_PX,
                                            MARGIN_SIDES_PX, MARGIN_TOP_BOTTOM_PX)

    def _base_point_size(self) -> int:
        pt = QGuiApplication.instance().font().pointSize() \
            if QGuiApplication.instance() is not None else 9
        if pt is None or pt <= 0:
            pt = 9
        return pt

    def _text_point_size(self) -> int:
        """Эффективный масштаб ТЕКСТА = clamp(scale, 100 %, 150 %) (вердикт
        §10.2): текст оверлея НЕ ниже кегля основного окна."""
        eff = max(100, self._font_scale_pct)
        pt = int(round(self._base_point_size() * eff / 100.0))
        return max(1, pt)

    def _apply_fonts(self) -> None:
        pt = self._text_point_size()
        base = QFont()
        base.setPointSize(pt)
        bold = QFont()
        bold.setPointSize(pt)
        bold.setBold(True)
        self._title_label.setFont(bold)
        for lbl in self._line_labels:
            lbl.setFont(base)
        self._step_label.setFont(base)
        fm = QFontMetrics(base)
        # B1 — максимум 2 строки (§10.3).
        self._step_label.setMaximumHeight(2 * fm.height())
        self._fit_hint_font()

    def _fit_hint_font(self) -> None:
        """Подпись click-through влезает в полосу заголовка БЕЗ эллипса (вердикт
        §12.3: эллипс в заголовке недопустим — это инструкция по спасению).
        При нехватке места допустим уменьшенный кегль служебной подсказки
        (смысл сохраняется; на offscreen fallback-шрифт шире обычного —
        нижний порог 6 pt)."""
        available = self._hint_available_width()
        pt = self._text_point_size()
        font = QFont()
        while pt > 6:
            font.setPointSize(pt)
            self._hint_label.setFont(font)
            if QFontMetrics(font).horizontalAdvance(HINT_CLICK_THROUGH) <= available:
                return
            pt -= 1
        font.setPointSize(6)
        self._hint_label.setFont(font)

    def _hint_available_width(self) -> int:
        content = max(1, self.width() - 2 * self._layout.contentsMargins().left())
        return content

    def _sync_header_visibility(self) -> None:
        """Состояние полосы заголовка: при click-through подпись-путь-возврата
        ЗАМЕЩняет заголовок B0 и кнопку (§12.3: «заголовок показывает
        компактную подпись» — путь возврата виден без наведения мыши);
        при выключенном click-through — B0-заголовок и кнопка «Скрыть»."""
        self._title_label.setVisible(self._show_route and not self._click_through)
        self._hint_label.setVisible(self._click_through)
        self._close_btn.setVisible(not self._click_through)

    def set_click_through(self, on: bool) -> None:
        """Click-through (вердикт §12): ТОЛЬКО атрибут WA_TransparentForMouseEvents
        — без пересоздания окна."""
        self._click_through = bool(on)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents,
                          self._click_through)
        self._sync_header_visibility()
        self._fit_hint_font()

    # -- видимость / жизненный цикл ------------------------------------------
    def show_overlay(self) -> None:
        """Показ (вердикт §3): clamp -> show -> repaint-таймер. БЕЗ
        activateWindow()/raise_() — фокус игры не краётся."""
        if self._snapshot is not None:
            # Скрытый оверлей хранит кэш снимка (§11.1): первое обновление
            # рендерит актуальные данные немедленно, без мигания.
            self._render_blocks()
        self._clamp_to_screens()
        self.show()
        self.adjustSize()          # легально: окно уже видимо (§10.2)
        if not getattr(self, "_has_saved_pos", False):
            # Дефолт «правый нижний угол» пересчитываем по фактической высоте
            # после adjustSize (до show высота по sizeHint устарела).
            self._move_default_corner()
        self._clamp_to_screens()   # повторный clamp после adjustSize (§11.3в)
        self._elide_labels()
        self._repaint_timer.start()
        self.visibility_changed.emit(True)

    def hide_overlay(self) -> None:
        """Скрытие (вердикт §3): НИКОГДА close(); позиция и кэш снимка
        НЕ сбрасываются; drag_offset обнуляется («призрачного» drag не остаётся)."""
        self._repaint_timer.stop()
        self._dragging = False
        self.drag_offset = QPoint(0, 0)
        self.hide()
        self.visibility_changed.emit(False)

    def closeEvent(self, event) -> None:
        """Страховка (вердикт §4.2): оверлей НИКОГДА не «закрывается» — скрывается.
        close() последнего видимого окна может триггернуть
        quitOnLastWindowClosed=True; WA_DeleteOnClose не ставился, но ignore()
        защищает и от уничтожения C++-объекта."""
        event.ignore()
        self.hide_overlay()

    def _stop_timers(self) -> None:
        """aboutToQuit (§4.1): останавливаются ТОЛЬКО таймеры — без close/hide."""
        self._repaint_timer.stop()

    def _overlay_repaint(self) -> None:
        """Слот repaint-QTimer (OVERLAY_REPAINT_MS=5000, §3): перерисовка
        последнего снимка — пересчёт возрастной лексики («N назад») из
        timestamp'ов кэшированного self._snapshot; БЕЗ чтения данных;
        _snapshot is None -> no-op."""
        if self._snapshot is None:
            return
        self._render_blocks(now=datetime.now(timezone.utc))

    def paintEvent(self, event) -> None:
        """Подложка (вердикт §9.2): RGBA BASE_RGB с alpha=round(255*(1-t/100)).
        setWindowOpacity ЗАПРЕЩЁН (семантика «вся плоскость» ломает контраст
        текста); текст — непрозрачный (§9.3)."""
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), QColor(BASE_RGB[0], BASE_RGB[1],
                                                 BASE_RGB[2],
                                                 alpha_for_pct(self._transp_pct)))
        finally:
            painter.end()

    # -- перетаскивание за заголовок (вердикт §11.2) ----------------------------
    def mousePressEvent(self, event) -> None:
        """Захват за полосу заголовка 22 px. При click-through события до окна
        не доходят (WA_TransparentForMouseEvents) — проверка здесь вторая,
        defensive. Окно не активируется: WindowDoesNotAcceptFocus +
        WA_ShowWithoutActivating."""
        if self._click_through:
            event.ignore()
            return
        pos = event.position().toPoint()
        if event.button() == Qt.MouseButton.LeftButton \
                and 0 <= pos.y() < HEADER_HEIGHT_PX:
            self._dragging = True
            self._press_global = event.globalPosition().toPoint()
            self._press_pos = self.pos()
            # Смещение точки захвата относительно позиции окна (в глобальных
            # координатах — по event.globalPosition(); локальная позиция
            # курсора не содержит смещения окна).
            self.drag_offset = self._press_global - self.pos()
            event.accept()
            return
        event.ignore()

    def mouseMoveEvent(self, event) -> None:
        if not self._dragging or \
                not (event.buttons() & Qt.MouseButton.LeftButton):
            event.ignore()
            return
        target = event.globalPosition().toPoint() - self.drag_offset
        self._move_clamped(target.x(), target.y())
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if not self._dragging:
            event.ignore()
            return
        self._dragging = False
        self._clamp_to_screens()   # финальный clamp (§11.3а)
        if self._settings is not None:
            # Сохранение позиции в настройки (объект передан через
            # apply_settings; поля overlay_x/overlay_y — раздел 5 вердикта).
            self._settings.overlay_x = self.x()
            self._settings.overlay_y = self.y()
            self._has_saved_pos = True
        self.drag_offset = QPoint(0, 0)   # «призрачного» drag не остаётся
        event.accept()

    # -- позиция / эллипс ------------------------------------------------------
    def _clamp_to_screens(self) -> None:
        """Clamp текущей позиции в availableGeometry (§11.3). Размер: у видимого
        окна — size(), у скрытого — sizeHint() (adjustSize на скрытом НЕ
        вызываем — мусорная геометрия, §10.2)."""
        if self.isVisible():
            w, h = self.width(), self.height()
        else:
            hint = self.sizeHint()
            w = self.width() or hint.width()
            h = self.height() or hint.height()
        x, y = clamp_position(self.x(), self.y(), w, h)
        self.move(x, y)

    def _move_clamped(self, x: int, y: int) -> None:
        hint = self.sizeHint()
        w = self.width() or hint.width()
        h = self.height() or hint.height()
        cx, cy = clamp_position(x, y, w, h)
        self.move(cx, cy)

    def _move_default_corner(self) -> None:
        """Правый нижний угол primary-экрана, отступ 24 px (вердикт §11.1)."""
        primary = QGuiApplication.primaryScreen()
        screens = QGuiApplication.screens()
        if primary is None and not screens:
            return
        scr = primary or screens[0]
        avail = scr.availableGeometry()
        w = self.width() or self.sizeHint().width()
        h = self.height() or self.sizeHint().height()
        x = avail.right() + 1 - OVERLAY_EDGE_MARGIN_PX - w
        y = avail.bottom() + 1 - OVERLAY_EDGE_MARGIN_PX - h
        self._move_clamped(x, y)

    def _elide_labels(self) -> None:
        """Эллипс длинных строк (вердикт §10.3): все однострочные метки —
        ElideRight в ширину метки; полный текст — в тултипе (self._full_text).
        B1 (перенос на 2 строки) и заголовок-подсказка click-through (эллипс в
        заголовке недопустим, §12.3) через этот путь НЕ обрезаются."""
        for label in (self._title_label,) + self._line_labels:
            full = self._full_text.get(label)
            if not full or not label.isVisible():
                continue
            avail = label.width()
            if avail <= 0:
                continue
            fm = label.fontMetrics()
            if fm.horizontalAdvance(full) > avail:
                label.setText(fm.elidedText(full,
                                            Qt.TextElideMode.ElideRight, avail))
            elif label.text() != full:
                label.setText(full)

    # -- данные ---------------------------------------------------------------
    def refresh_from_snapshot(self, snapshot) -> None:
        """Единственная точка входа окна в оверлей (вердикт §3): кэширует
        self._snapshot и рендерит видимые блоки. snapshot is None — no-op;
        если скрыт — тихое обновление кэша БЕЗ show; НИКОГДА
        show()/activateWindow()/raise_()."""
        if snapshot is None:
            return
        self._snapshot = snapshot
        if self.isVisible():
            self._render_blocks()
            self._elide_labels()

    # -- рендер блоков ---------------------------------------------------------
    def _set_line(self, label: QLabel, text: str, visible: bool,
                  tooltip: str | None = None) -> None:
        label.setVisible(bool(visible) and bool(text))
        if not text:
            return
        self._full_text[label] = text
        label.setText(text)
        label.setToolTip(tooltip if tooltip is not None else text)

    def _render_blocks(self, now: datetime | None = None) -> None:
        """Композиция коротких строк B0–B7 из кэшированного снимка (вердикт §7).
        Длинные строки — эллипс + тултип (§10.3); штамы возраста ВНУТРИ блоков —
        всегда при наличии данных блока, независимо от overlay_show_age (§7.1)."""
        snap = self._snapshot
        if snap is None:
            for lbl in (self._title_label, self._step_label) + self._line_labels:
                lbl.setText("")
                lbl.setVisible(False)
            return
        now = now or datetime.now(timezone.utc)

        # B0 — заголовок (переключатель overlay_show_route; при click-through
        # полосу занимает подпись-путь-возврата — _sync_header_visibility).
        self._sync_header_visibility()
        if self._show_route:
            if not snap.route_active:
                title = TITLE_NO_ROUTE
            elif snap.route_status == "done":
                title = TITLE_PLAN
            else:
                title = TITLE_ROUTE
            # Видимостью заголовка владеет _sync_header_visibility (click-through
            # может замещать его подписью-путью-возврата).
            self._full_text[self._title_label] = title
            self._title_label.setText(title)
            self._title_label.setToolTip(title)

        route_on = self._show_route and snap.route_active
        # B1 — текущий шаг: максимум 2 строки, тултип — полный status_text().
        full_tip = "\n".join(snap.route_lines) if snap.route_lines else None
        if route_on:
            self._set_line(self._step_label, self._step_text(snap), True,
                           tooltip=full_tip)
        else:
            self._step_label.setVisible(False)

        # B2 — товар и станции покупки/продажи.
        if route_on and snap.commodity_name:
            buy = None
            if snap.buy_station:
                buy = "Купить: %s — %s%s" % (
                    snap.commodity_name, snap.buy_station,
                    " (%s)" % snap.buy_system if snap.buy_system else "")
            sell = None
            if snap.sell_station:
                sell = "Продать: %s — %s%s" % (
                    snap.commodity_name, snap.sell_station,
                    " (%s)" % snap.sell_system if snap.sell_system else "")
            self._set_line(self._buy_label, buy or "", bool(buy))
            self._set_line(self._sell_label, sell or "", bool(sell))
        else:
            self._buy_label.setVisible(False)
            self._sell_label.setVisible(False)

        # B3 — плановая маржа/прибыль + оценка времени; БЕЗ захвата Q5 — только
        # трекер-факты; ни того, ни другого — блок молчит (§7).
        plan_txt, plan_tip = self._plan_text(snap, now)
        self._set_line(self._plan_label, plan_txt, bool(plan_txt),
                       tooltip=plan_tip)
        if plan_txt:
            # Якорь возраста снимка цен — тултип «Показано время: …» (P3).
            if snap.econ_source:
                try:
                    self._plan_label.setToolTip(
                        "%s\n%s" % (plan_tip or plan_txt,
                                    age_tooltip(snap.econ_source)))
                except ValueError:
                    pass

        # B4 — трюм (дефолт ВЫКЛ, binding ГЧ 1).
        cargo_txt = self._cargo_text(snap)
        self._set_line(self._cargo_label, cargo_txt,
                       self._show_cargo and bool(cargo_txt))

        # B5 — баланс/топливо: «снимок Status.json <timestamp>», не «обновлено»
        # (§8 п.3); штамп возраста — всегда при наличии данных блока (§7.1).
        status_txt = self._status_text(snap)
        self._set_line(self._status_label, status_txt,
                       self._show_status and bool(status_txt))

        # B6 — позиция из журнала: «N назад» от last_event_ts, порог
        # STALE_MINUTES — та же константа, что в панели окна (§8 п.4).
        pos_txt = self._position_text(snap, now)
        self._set_line(self._position_label, pos_txt,
                       self._show_status and bool(pos_txt))

        # B7 — отдельная строка возраста локальных цен (дефолт ВЫКЛ, ГЧ 1);
        # говорит только о ВРЕМЕНИ ДАННЫХ (§8 п.2).
        age_txt, age_tip = self._age_text(snap, now)
        self._set_line(self._age_label, age_txt,
                       self._show_age and bool(age_txt), tooltip=age_tip)

        self._elide_labels()

    def _step_text(self, snap: OverlaySnapshot) -> str:
        if snap.route_status == "done":
            return "Маршрут выполнен"
        if snap.route_step == 2:
            parts = ["Шаг 2/2 — продать до %s т" % _fmt_t(snap.planned_t)]
            if snap.sell_station:
                parts[0] += " на «%s»%s" % (
                    snap.sell_station,
                    " (%s)" % snap.sell_system if snap.sell_system else "")
            return parts[0]
        if snap.route_step == 1:
            parts = ["Шаг 1/2 — купить"]
            if snap.commodity_name:
                parts[0] += " «%s»" % snap.commodity_name
            if snap.planned_t is not None:
                parts[0] += " %s т" % _fmt_t(snap.planned_t)
            if snap.buy_station:
                parts[0] += " на «%s»%s" % (
                    snap.buy_station,
                    " (%s)" % snap.buy_system if snap.buy_system else "")
            return parts[0]
        return ""

    def _plan_text(self, snap: OverlaySnapshot, now: datetime):
        """B3: план (если есть захват Q5) иначе трекер-факты; якорь возраста
        снимка цен — всегда при наличии econ_data_date (§7.1, §8 п.5)."""
        if snap.plan_profit_cr is not None:
            txt = "План: %s" % _fmt_cr(snap.plan_profit_cr)
            if snap.plan_margin_pct is not None:
                txt += " (%s %%)" % _fmt_pct(snap.plan_margin_pct)
            if snap.planned_t is not None:
                txt += ", %s т" % _fmt_t(snap.planned_t)
            if snap.plan_time_min is not None:
                txt += ", оценка %s мин [ОЦЕНКА]" % _fmt_t(snap.plan_time_min)
            anchor = self._price_age_anchor(snap, now)
            if anchor:
                txt += " — %s" % anchor
            return txt, txt
        facts = []
        if snap.bought_t is not None and snap.spent_cr is not None:
            facts.append("куплено %s т за %s" % (
                _fmt_t(snap.bought_t), _fmt_cr(snap.spent_cr)))
        if snap.sold_t is not None and snap.revenue_cr is not None:
            facts.append("продано %s т за %s" % (
                _fmt_t(snap.sold_t), _fmt_cr(snap.revenue_cr)))
        if facts:
            txt = "Факт: %s" % "; ".join(facts)
            return txt, txt
        return "", ""

    def _price_age_anchor(self, snap: OverlaySnapshot, now: datetime) -> str:
        """Якорь возраста цен для строк B3/B7: age_scale — единый источник
        (§8 п.1); «N назад» от econ_data_date, числа маржи НЕ пересчитываются."""
        if not snap.econ_data_date or not snap.econ_source:
            return ""
        try:
            return "цены: %s" % age_text(snap.econ_source,
                                         snap.econ_data_date, now)
        except ValueError:
            return ""

    def _cargo_text(self, snap: OverlaySnapshot) -> str:
        free = snap.free_cargo_t()
        if snap.cargo_capacity_t is not None and snap.cargo_used_t is not None:
            return "Трюм: занято %s из %s т (свободно %s т)" % (
                _fmt_t(snap.cargo_used_t), _fmt_t(snap.cargo_capacity_t),
                _fmt_t(free))
        if snap.cargo_capacity_t is not None:
            return "Трюм: вместимость %s т — данных о грузе нет" % \
                _fmt_t(snap.cargo_capacity_t)
        return "Трюм: данных нет"

    def _status_text(self, snap: OverlaySnapshot) -> str:
        parts = []
        if snap.balance_cr is not None:
            parts.append("Баланс: %s" % _fmt_cr(snap.balance_cr))
        if snap.fuel_main_t is not None:
            fuel = "топливо: %s т" % _fmt_t(snap.fuel_main_t)
            if snap.fuel_reserve_t is not None:
                fuel += " (+резерв %s т)" % _fmt_t(snap.fuel_reserve_t)
            parts.append(fuel)
        if not parts:
            return ""
        stamp = snap.status_ts or "—"
        return "%s — снимок Status.json %s" % ("; ".join(parts), stamp)

    def _position_text(self, snap: OverlaySnapshot, now: datetime) -> str:
        loc = snap.position_system
        if loc and snap.position_station:
            loc = "%s, %s" % (loc, snap.position_station)
        if not loc and not snap.last_event:
            return ""
        head = loc or "Позиция: нет данных"
        if not snap.last_event:
            return head
        dt = _parse_iso(snap.last_event_ts)
        if dt is None:
            return "%s — событие %s (время события недоступно)" % (
                head, snap.last_event)
        age_sec = (now - dt).total_seconds()
        txt = "%s — событие %s (%s назад)" % (
            head, snap.last_event, _age_str_sec(age_sec))
        if age_sec >= STALE_MINUTES * 60:
            txt += STALE_HINT
        return txt

    def _age_text(self, snap: OverlaySnapshot, now: datetime):
        """B7: «Цены: <уровень> — снимок цен от <fmt_data_date>»; «возраст
        неизвестен» — неизменный контракт д3 (P4)."""
        if not snap.econ_data_date:
            if snap.econ_source:
                return "", ""
            return "", ""
        try:
            hours = age_hours_from_iso(snap.econ_data_date, now)
        except ValueError:
            hours = None
        flag = age_flag(hours)
        txt = "Цены: %s — снимок цен от %s" % (AGE_LABELS[flag],
                                               snap.econ_data_date)
        tip = txt
        if snap.econ_source:
            try:
                tip = "%s\n%s" % (txt, age_tooltip(snap.econ_source))
            except ValueError:
                pass
        return txt, tip


