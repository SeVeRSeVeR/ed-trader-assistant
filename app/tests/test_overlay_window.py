"""UI-тесты окна оверлея поверх игры (ночная сессия 2026-12-29, исполнитель OX-1).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_overlay_window.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и изолированные
ED_TRADER_USER_DATA/ED_JOURNAL_DIR до импорта PySide6/app — конвенция
test_tracker_ui.py:41-47).

Контракт — вердикт instructions/2026-12-29/reports/06-overlay-consensus.md
(CONSENSUS_REACHED), тест-спека §20:
  A. статический контракт флагов/атрибутов (маски ВКЛЮЧЕНИЯ, не равенство);
  B. спай-тест «обновление не активирует» (счётчики show/activateWindow/raise_);
  C. жизненный цикл: hide-only, таймер stop при hide, closeEvent-страховка;
  D. прозрачность: alpha round(255*(1-t/100)) через grab(), контраст WCAG по
     сетке TRANSP_GRID ИЗ КОНСТАНТ МОДУЛЯ + регресс границ;
  geometry/elide: длинные строки — эллипс + тултип, метки внутри границ,
     100 % и 150 % масштаб, ширина 280 px;
  clamp: (9999,9999)/(-500,100)/(100,-900) -> окно внутри availableGeometry;
  click-through: атрибут + подпись-путь-возврата в заголовке (fits в полосу
     при 150 % и 280 px);
  без сети: статический скан источника + рантайм-ловушки socket/subprocess.

Урок O1 (вердикт, test-спека C): singleShot-дедлайны разносить >=50 мс —
в данных тестах singleShot НЕ используются вовсе.
Сеть не используется; реальные журналы/настройки игрока не трогаются.
"""
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ROOT_TMP = tempfile.mkdtemp(prefix="ed_overlay_win_")
os.environ.setdefault("ED_TRADER_USER_DATA",
                      str(Path(_ROOT_TMP) / "userdata"))
os.environ.setdefault("ED_JOURNAL_DIR",
                      str(Path(_ROOT_TMP) / "journal_empty"))
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QFontMetrics, QGuiApplication, QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.overlay_window import (  # noqa: E402
    BASE_RGB, CLOSE_BTN_SIZE_PX, CLOSE_BTN_TOOLTIP, HINT_CLICK_THROUGH,
    OVERLAY_REPAINT_MS, OVERLAY_WINDOW_FLAGS, OVERLAY_WIDTH_MAX,
    OVERLAY_WIDTH_MIN, TEXT_RGB, TITLE_NO_ROUTE, TRANSP_GRID, TRANSP_MAX_PCT,
    TRANSP_STEP_PCT, OverlaySnapshot, OverlayWindow, alpha_for_pct,
    clamp_position)
from app.settings import default_settings  # noqa: E402

QAPP = QApplication.instance() or QApplication([])
W = Qt.WindowType
A = Qt.WidgetAttribute

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _app_pump(n=3):
    for _ in range(n):
        QAPP.processEvents()


# --------------------------------------------------------------- фабрики
_SETTINGS_DEFAULTS = dict(
    overlay_enabled=False, overlay_click_through=False,
    overlay_show_route=True, overlay_show_status=True,
    overlay_show_cargo=False, overlay_show_age=False,
    overlay_x=None, overlay_y=None, overlay_font_scale_pct=100,
    overlay_transparency_pct=0)


def _settings(**over):
    """AppSettings с полями оверлея вердикта §5. Поля добавляет OX-2
    параллельно — ставим через setattr (модуль читает getattr с дефолтами)."""
    s = default_settings()
    data = dict(_SETTINGS_DEFAULTS)
    data.update(over)
    for k, v in data.items():
        setattr(s, k, v)
    return s


def _snapshot(**over):
    base = dict(
        built_at=datetime.now(timezone.utc),
        route_active=False, route_step=None, route_status=None,
        route_lines=(), commodity_name=None,
        buy_station=None, buy_system=None, sell_station=None,
        sell_system=None, planned_t=None,
        plan_profit_cr=None, plan_margin_pct=None, plan_time_min=None,
        econ_source=None, econ_data_date=None,
        econ_age_flag=None, econ_data_age_h=None,
        bought_t=None, spent_cr=None, sold_t=None, revenue_cr=None,
        cargo_capacity_t=None, cargo_used_t=None,
        balance_cr=None, fuel_main_t=None, fuel_reserve_t=None,
        status_ts=None, position_system=None, position_station=None,
        last_event=None, last_event_ts=None)
    base.update(over)
    return OverlaySnapshot(**base)


_FULL_SNAP = dict(
    route_active=True, route_step=1, route_status="active",
    route_lines=("Активный маршрут: шаг 1/2 — купить «Lepidolite» "
                 "(symbol Lepidolite), план 120 т на «Hausdorff Holdings» "
                 "(HIP 97950) -> продать на «Opara Vision» (Alpha Centauri).",
                 "Последнее событие журнала: Docked (5 мин назад)."),
    commodity_name="Lepidolite", buy_station="Hausdorff Holdings",
    buy_system="HIP 97950", sell_station="Opara Vision",
    sell_system="Alpha Centauri", planned_t=120.0,
    plan_profit_cr=250000, plan_margin_pct=12.5, plan_time_min=18.0,
    econ_source="dump_date",
    econ_data_date=(datetime.now(timezone.utc)
                    - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    bought_t=0.0, spent_cr=0, sold_t=0.0, revenue_cr=0,
    cargo_capacity_t=40.0, cargo_used_t=12.0,
    balance_cr=1500000, fuel_main_t=32.0, fuel_reserve_t=8.0,
    status_ts="2026-12-29T08:00:00Z", position_system="HIP 97950",
    position_station="Hausdorff Holdings", last_event="Docked",
    last_event_ts=(datetime.now(timezone.utc)
                   - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ"))


def _full_snapshot():
    return _snapshot(**_FULL_SNAP)


# --------------------------------------------------------------- WCAG (§9.4)
def _lin(c):
    c = c / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _lum(rgb):
    r, g, b = (_lin(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a, b):
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _composite(bg, fg, alpha):
    return tuple(round(f * alpha + b * (1.0 - alpha)) for f, b in zip(fg, bg))


# =========================================================================
# A. статический контракт флагов/атрибутов (вердикт §2)
# =========================================================================

def test_static_contract_flags_attributes():
    ov = OverlayWindow()
    try:
        f = int(ov.windowFlags())
        # Маски ВКЛЮЧЕНИЯ (платформенные биты — не равенство, O1 r1 §1.2).
        for bit, name in ((W.Tool, "Tool"),
                          (W.FramelessWindowHint, "FramelessWindowHint"),
                          (W.WindowStaysOnTopHint, "WindowStaysOnTopHint"),
                          (W.WindowDoesNotAcceptFocus,
                           "WindowDoesNotAcceptFocus")):
            check(f & int(bit), "флаг %s ВКЛЮЧЁН (0x%08x)" % (name, f))
            check(int(OVERLAY_WINDOW_FLAGS) & int(bit),
                  "константа OVERLAY_WINDOW_FLAGS содержит %s" % name)
        check(ov.testAttribute(A.WA_ShowWithoutActivating),
              "WA_ShowWithoutActivating=True с конструктора")
        check(ov.testAttribute(A.WA_TranslucentBackground),
              "WA_TranslucentBackground=True с конструктора (НАВСЕГДА)")
        check(not ov.testAttribute(A.WA_DeleteOnClose),
              "WA_DeleteOnClose НЕ поставлен (binding ГЧ 4)")
        check(ov.parentWidget() is None, "окно БЕЗ родителя (§1)")
        check(ov.focusPolicy() == Qt.FocusPolicy.NoFocus,
              "окно: FocusPolicy.NoFocus")
        # close() -> страховка: объект жив, повторный show работает (проба 6 O1)
        ov.show_overlay()
        _app_pump()
        check(ov.isVisible(), "show_overlay -> видимо")
        ov.close()
        _app_pump()
        check(not ov.isVisible(), "close() -> скрыт (closeEvent: ignore+hide)")
        ov.show_overlay()
        _app_pump()
        check(ov.isVisible(), "повторный show после close — объект жив")
        ov.hide_overlay()
    finally:
        ov.deleteLater()


# =========================================================================
# B. спай-тест «обновление не активирует» (вердикт §3, §4.1, проба 8 O1)
# =========================================================================

class _SpyOverlay(OverlayWindow):
    """Счётчики show/activateWindow/raise_ (образец _SpyWindow,
    test_region_auto_sync.py:139-157)."""

    def __init__(self):
        super().__init__()
        self.show_calls = 0
        self.raise_calls = 0
        self.activate_calls = 0

    def show(self, *args):
        self.show_calls += 1
        super().show(*args)

    def raise_(self, *args):
        self.raise_calls += 1
        super().raise_(*args)

    def activateWindow(self, *args):
        self.activate_calls += 1
        super().activateWindow(*args)


def test_refresh_never_activates():
    ov = _SpyOverlay()
    try:
        ov.apply_settings(_settings())
        snap = _full_snapshot()
        # Скрытый: refresh — тихое обновление кэша БЕЗ show.
        ov.refresh_from_snapshot(snap)
        _app_pump()
        check(ov.show_calls == 0 and ov.raise_calls == 0
              and ov.activate_calls == 0,
              "refresh скрытого: show/raise/activate == 0/0/0")
        check(not ov.isVisible(), "refresh скрытого НЕ поднимает окно")
        check(ov._snapshot is snap, "кэш снимка обновлён скрытым refresh")

        ov.show_overlay()
        _app_pump()
        check(ov.show_calls == 1, "show_overlay -> ровно 1 show()")
        check(ov.activate_calls == 0 and ov.raise_calls == 0,
              "show_overlay БЕЗ activateWindow/raise_ (фокус игры не краётся)")
        check(ov.isVisible(), "видим после show_overlay")

        # 5 refresh на видимом — счётчики НЕ изменились, видимость НЕ менялась.
        for _ in range(5):
            ov.refresh_from_snapshot(_full_snapshot())
            _app_pump()
        check(ov.show_calls == 1 and ov.raise_calls == 0
              and ov.activate_calls == 0,
              "5x refresh на видимом: 0 новых show/raise/activate")
        check(ov.isVisible(), "видимость не менялась refresh-циклом")
        check(ov.focusWidget() is None, "focusWidget() is None (фокус не крали)")

        # Цикл show/hide x5 — объект жив (WA_DeleteOnClose не ставился).
        for _ in range(5):
            ov.show_overlay()
            ov.hide_overlay()
        _app_pump()
        check(not ov.isVisible(), "после цикла show/hide окно скрыто")
        check(ov.show_calls == 6, "show() == 1 + 5 циклов (объект жив)")
    finally:
        ov.deleteLater()


# =========================================================================
# C. жизненный цикл: таймер, сигналы, closeEvent, hide не сбрасывает (§4)
# =========================================================================

def test_lifecycle_timer_signals_hide_preserves_state():
    ov = OverlayWindow()
    try:
        s = _settings(overlay_x=200, overlay_y=150)
        ov.apply_settings(s)
        check(not ov._repaint_timer.isActive(),
              "repaint-QTimer создан НЕ запущен (§4.1)")
        check(ov._repaint_timer.interval() == OVERLAY_REPAINT_MS,
              "интервал таймера == OVERLAY_REPAINT_MS")
        check(OVERLAY_REPAINT_MS == 5000, "OVERLAY_REPAINT_MS == 5000 (§4.1)")

        events = []
        ov.visibility_changed.connect(events.append)

        snap = _full_snapshot()
        ov.refresh_from_snapshot(snap)      # до показа — тихий кэш
        pos_before = (ov.x(), ov.y())
        ov.show_overlay()
        _app_pump()
        check(events == [True], "visibility_changed.emit(True) при показе")
        check(ov._repaint_timer.isActive(), "start() в show_overlay")

        # repaint-слот: пересчёт «N назад» из кэша, без чтения данных.
        ov._overlay_repaint()
        check("назад" in ov._position_label.toolTip(),
              "_overlay_repaint пересчитал возраст позиции")

        ov.hide_overlay()
        _app_pump()
        check(events == [True, False], "visibility_changed.emit(False) при hide")
        check(not ov._repaint_timer.isActive(), "stop() в hide_overlay")
        check((ov.x(), ov.y()) == pos_before,
              "hide НЕ сбрасывает позицию (§11.1)")
        check(ov._snapshot is snap, "hide НЕ сбрасывает кэш снимка")
        check(ov.drag_offset == QPoint(0, 0), "drag_offset обнуляется при hide")

        # _stop_timers: только таймеры, БЕЗ hide/close (§4.1).
        ov.show_overlay()
        ov._stop_timers()
        check(not ov._repaint_timer.isActive(), "_stop_timers остановил таймер")
        check(ov.isVisible(), "_stop_timers НЕ скрывает окно")
        ov._overlay_repaint()   # no-op не падает и не показывает окно
        check(ov.isVisible(), "repaint после _stop_timers не трогает видимость")

        # close() на видимом оверлее: объект жив, приложение живо, окно скрыто.
        ev2 = []
        ov.visibility_changed.connect(ev2.append)
        ov.close()
        _app_pump()
        check(not ov.isVisible(), "close() -> hide (страховка §4.2)")
        check(ev2 == [False], "скрытие через closeEvent эмитит False")
        ov.refresh_from_snapshot(None)      # snapshot is None — no-op
        check(ov._snapshot is snap, "refresh(None) — no-op, кэш цел")
        ov.hide_overlay()
    finally:
        ov.deleteLater()


def test_drag_and_persistence():
    ov = OverlayWindow()
    try:
        s = _settings(overlay_x=200, overlay_y=150)
        ov.apply_settings(s)
        ov.show_overlay()
        _app_pump()
        start = QPoint(ov.x(), ov.y())
        press_local = QPointF(50, 10)          # полоса заголовка 22 px
        press_global = QPointF(start.x() + 50, start.y() + 10)
        ev = QMouseEvent(QMouseEvent.Type.MouseButtonPress, press_local,
                         press_global, Qt.MouseButton.LeftButton,
                         Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier)
        ov.mousePressEvent(ev)
        check(ov.drag_offset == press_global.toPoint() - start,
              "drag_offset = точка захвата - позиция окна (§11.2)")

        move_global = QPointF(start.x() + 100, start.y() + 60)
        ev2 = QMouseEvent(QMouseEvent.Type.MouseMove,
                          QPointF(100, 60), move_global,
                          Qt.MouseButton.LeftButton,
                          Qt.MouseButton.LeftButton,
                          Qt.KeyboardModifier.NoModifier)
        ov.mouseMoveEvent(ev2)
        _app_pump()
        expected = QPoint(start.x() + 50, start.y() + 50)
        check(QPoint(ov.x(), ov.y()) == expected,
              "перетаскивание сдвинуло окно на delta (%s != %s)"
              % ((ov.x(), ov.y()), (expected.x(), expected.y())))

        ev3 = QMouseEvent(QMouseEvent.Type.MouseButtonRelease,
                          QPointF(100, 60), move_global,
                          Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                          Qt.KeyboardModifier.NoModifier)
        ov.mouseReleaseEvent(ev3)
        check(ov.drag_offset == QPoint(0, 0),
              "drag_offset обнуляется в mouseReleaseEvent")
        check(s.overlay_x == ov.x() and s.overlay_y == ov.y(),
              "позиция сохранена в настройки (§11.2а)")

        # Press ВНЕ заголовка drag не начинается.
        ev4 = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(50, 80),
                          QPointF(start.x() + 50, start.y() + 80),
                          Qt.MouseButton.LeftButton,
                          Qt.MouseButton.LeftButton,
                          Qt.KeyboardModifier.NoModifier)
        ov.mousePressEvent(ev4)
        check(ov.drag_offset == QPoint(0, 0),
              "press вне заголовка: drag не начат")

        # При click-through drag отключён (события не доходят — §12.1).
        ov.set_click_through(True)
        ov.mousePressEvent(ev)
        check(ov.drag_offset == QPoint(0, 0),
              "click-through: drag не работает")
        ov.set_click_through(False)
        ov.hide_overlay()
    finally:
        ov.deleteLater()


# =========================================================================
# D. прозрачность: alpha-формула, grab(), контраст (§9)
# =========================================================================

def test_transparency_constants_and_alpha_formula():
    check(TRANSP_GRID == (0, 5, 10, 15, 20, 25), "TRANSP_GRID == (0,5,..,25)")
    check(TRANSP_MAX_PCT == 25 and TRANSP_STEP_PCT == 5,
          "TRANSP_MAX_PCT=25, TRANSP_STEP_PCT=5")
    expect = {0: 255, 5: 242, 10: 230, 15: 217, 20: 204, 25: 191}
    for t, a in expect.items():
        check(alpha_for_pct(t) == a,
              "alpha_for_pct(%d) == %d (round банкерское, §9.2)" % (t, a))
    for t in range(0, 26):
        check(0.75 <= 1.0 - t / 100.0, "alpha >= 0.75 при любом целом 0-25")


def test_contrast_grid_from_module_constants():
    # Сетка БЕРЁТСЯ ИЗ КОНСТАНТ РЕАЛИЗАЦИИ (§9.4) — не копия.
    backgrounds = [(255, 255, 255), (200, 200, 205), (128, 128, 128),
                   (40, 40, 50)]
    for pct in TRANSP_GRID:
        alpha = 1.0 - pct / 100.0
        check(0.75 <= alpha <= 1.0, "alpha в [0.75,1.0] при %d%%" % pct)
        for bg in backgrounds:
            eff = _composite(bg, BASE_RGB, alpha)
            c = _contrast(TEXT_RGB, eff)
            check(c >= 4.5, "контраст %.2f >= 4.5 (pct=%d, bg=%s)"
                  % (c, pct, bg))
    # Регресс границ: за пределами допуска контраст ДОЛЖЕН упасть ниже 4.5.
    c70 = _contrast(TEXT_RGB, _composite((255, 255, 255), BASE_RGB, 0.70))
    check(c70 < 4.5, "регресс: alpha=0.70 -> контраст %.2f < 4.5" % c70)


def test_alpha_grab_and_no_window_opacity():
    ov = OverlayWindow()
    try:
        flags0 = int(ov.windowFlags())
        for t in TRANSP_GRID:
            ov.apply_settings(_settings(overlay_transparency_pct=t))
            ov.show()
            _app_pump(5)
            img = ov.grab().toImage()
            pc = img.pixelColor(2, 2)   # угол в полях подложки (margins 8/6)
            expect_a = alpha_for_pct(t)
            check(pc.alpha() == expect_a,
                  "grab(): t=%d%% -> alpha %d == %d (точный)"
                  % (t, pc.alpha(), expect_a))
            # Цветовые каналы: premultiplied-alpha даёт ±1 округление (§9.2).
            for got, exp in zip((pc.red(), pc.green(), pc.blue()), BASE_RGB):
                check(abs(got - exp) <= 1,
                      "grab(): RGB канал %d ~ %d (±1)" % (got, exp))
            ov.hide()
        # Смена t — только update(): флаги/атрибуты/windowOpacity НЕ меняются.
        check(int(ov.windowFlags()) == flags0,
              "смена прозрачности НЕ трогала windowFlags")
        check(ov.testAttribute(A.WA_TranslucentBackground),
              "WA_TranslucentBackground не переключался")
        check(ov.testAttribute(A.WA_ShowWithoutActivating),
              "WA_ShowWithoutActivating не переключался")
        check(ov.windowOpacity() == 1.0,
              "setWindowOpacity НЕ использовался (windowOpacity == 1.0)")
    finally:
        ov.deleteLater()


# =========================================================================
# Clamp позиции (§11.3): обязательные тройки + окно/кнопка внутри экрана
# =========================================================================

def _inside_any_screen(rect_top_left, w, h):
    for scr in QGuiApplication.screens():
        avail = scr.availableGeometry()
        x, y = rect_top_left
        if (x >= avail.left() and y >= avail.top()
                and x + w <= avail.right() + 1 and y + h <= avail.bottom() + 1):
            return True
    return False


def test_clamp_required_triples():
    w, h = 340, 150
    for (x, y) in ((9999, 9999), (-500, 100), (100, -900)):
        cx, cy = clamp_position(x, y, w, h)
        check(_inside_any_screen((cx, cy), w, h),
              "clamp(%d,%d) -> (%d,%d): окно внутри availableGeometry"
              % (x, y, cx, cy))
    # Частичное пересечение — clamp по границам экрана (не fallback).
    cx, cy = clamp_position(700, 100, w, h)
    check(cx <= 800 + 1 - w, "clamp(700,100): x <= right+1-w (%d)" % cx)
    cx2, cy2 = clamp_position(-100, 100, w, h)
    check(cx2 >= 0, "clamp(-100,100): x >= left (%d)" % cx2)


def test_clamp_through_overlay_and_button_on_screen():
    for (x, y) in ((9999, 9999), (-500, 100), (100, -900)):
        ov = OverlayWindow()
        try:
            ov.apply_settings(_settings(overlay_x=x, overlay_y=y))
            ov.show_overlay()
            _app_pump(5)
            w, h = ov.width(), ov.height()
            check(_inside_any_screen((ov.x(), ov.y()), w, h),
                  "overlay (%d,%d): окно ЦЕЛИКОМ внутри экрана (%dx%d)"
                  % (x, y, w, h))
            # Кнопка «Скрыть» кликабельна/на экране (absolute-координаты).
            btn_tl = ov._close_btn.mapTo(ov, QPoint(0, 0))
            abs_tl = (ov.x() + btn_tl.x(), ov.y() + btn_tl.y())
            check(_inside_any_screen(abs_tl, 20, 20),
                  "overlay (%d,%d): кнопка «Скрыть» внутри экрана" % (x, y))
            check(not ov._close_btn.isHidden(),
                  "кнопка «Скрыть» видна при click-through=False")
            ov.hide_overlay()
        finally:
            ov.deleteLater()


def test_font_scale_150_adjustsize_stays_on_screen():
    ov = OverlayWindow()
    try:
        ov.apply_settings(_settings(overlay_font_scale_pct=100))
        ov.show_overlay()
        _app_pump(5)
        pos_before = (ov.x(), ov.y())
        ov.apply_settings(_settings(overlay_font_scale_pct=150,
                                    overlay_x=pos_before[0],
                                    overlay_y=pos_before[1]))
        _app_pump(5)
        check(ov.isVisible(), "видимое состояние сохранено (без show)")
        check(_inside_any_screen((ov.x(), ov.y()), ov.width(), ov.height()),
              "после 150 %% + adjustSize позиция всё ещё на экране")
        # Текст НЕ ниже кегля основного окна при любом масштабе 80-150
        # (эффективный масштаб ТЕКСТА = clamp(scale, 100 %, 150 %), §10.2).
        base_pt = QAPP.font().pointSize()
        for scale in (80, 100, 150):
            ov.apply_settings(_settings(overlay_font_scale_pct=scale))
            pt = ov._step_label.font().pointSize()
            check(pt >= base_pt,
                  "кегль текста %d >= кегля окна %d (scale=%d)"
                  % (pt, base_pt, scale))
        ov.hide_overlay()
    finally:
        ov.deleteLater()


# =========================================================================
# Геометрия/эллипс/тултип (§10.3): «BD-12 3456 6 A a» + длинная станция
# =========================================================================

_LONG_SNAP = dict(
    route_active=True, route_step=1, route_status="active",
    route_lines=("Активный маршрут: шаг 1/2 — купить «BD-12 3456 6 A a» "
                 "(symbol BD-12 3456 6 A a), план 120 т."),
    commodity_name="BD-12 3456 6 A a",
    buy_station="Hausdorff Holdings Platform Ultimate Engineering Name",
    buy_system="HIP 97950",
    sell_station="Opara Vision Installation", sell_system="Alpha Centauri",
    planned_t=120.0)


def test_elide_tooltip_geometry_100_and_150():
    for scale in (100, 150):
        ov = OverlayWindow()
        try:
            ov.setFixedWidth(280)   # минимальная ширина вердикта §10.1
            ov.apply_settings(_settings(overlay_font_scale_pct=scale))
            ov.show_overlay()
            _app_pump(5)
            ov.refresh_from_snapshot(_snapshot(**_LONG_SNAP))
            _app_pump(5)
            # Окно <= 460 px и <= 45 % экрана.
            scr_w = QGuiApplication.primaryScreen().availableGeometry().width()
            check(ov.width() <= OVERLAY_WIDTH_MAX,
                  "scale=%d: ширина %d <= %d" % (scale, ov.width(),
                                                 OVERLAY_WIDTH_MAX))
            check(ov.width() <= int(0.45 * scr_w) or ov.width()
                  <= OVERLAY_WIDTH_MIN,
                  "scale=%d: ширина %d <= 45%% экрана (%d)"
                  % (scale, ov.width(), int(0.45 * scr_w)))
            # Метки НЕ переполняют окно: geometry внутри границ.
            labels = [ov._title_label, ov._step_label] + list(ov._line_labels)
            for lbl in labels:
                if not lbl.isVisible():
                    continue
                g = lbl.geometry()
                check(g.left() >= 0 and g.right() <= ov.width(),
                      "scale=%d: %r geometry [%d..%d] внутри окна (%d)"
                      % (scale, lbl.objectName() or lbl.text()[:12],
                         g.left(), g.right(), ov.width()))
            # Длинная строка B2: тултип == полный текст, отображение — эллипс.
            buy_full = ("Купить: BD-12 3456 6 A a — Hausdorff Holdings "
                        "Platform Ultimate Engineering Name (HIP 97950)")
            check(ov._buy_label.toolTip() == buy_full,
                  "scale=%d: тултип B2 == полный текст" % scale)
            fm = ov._buy_label.fontMetrics()
            avail = ov._buy_label.width()
            check(fm.horizontalAdvance(buy_full) > avail,
                  "scale=%d: полный текст шире доступного (%d > %d)"
                  % (scale, fm.horizontalAdvance(buy_full), avail))
            check(ov._buy_label.text() != buy_full
                  and fm.horizontalAdvance(ov._buy_label.text()) <= avail,
                  "scale=%d: отображение — эллипс в ширину метки" % scale)
            # B1 — единственный блок с переносом на максимум 2 строки.
            check(ov._step_label.wordWrap(),
                  "scale=%d: B1 wordWrap=True" % scale)
            # N-6 (план 06): запас высоты — лидбокс + descenders
            # (boundingRect), НЕ только 2*fm.height().
            _fm = QFontMetrics(ov._step_label.font())
            _br = max(0, _fm.boundingRect("ЙЩЭЪjbpgdq").height()
                      - _fm.height())
            check(ov._step_label.maximumHeight()
                  == _fm.height() + max(_fm.height(), _fm.lineSpacing())
                  + _br,
                  "scale=%d: B1 maximumHeight == height+lineSpacing+запас"
                  % scale)
            check(ov._step_label.maximumHeight()
                  >= 2 * _fm.height(),
                  "scale=%d: запас высоты B1 не меньше 2*fm.height()" % scale)
            check(ov._step_label.toolTip()
                  == "\n".join(_LONG_SNAP["route_lines"]),
                  "scale=%d: тултип B1 == полный status_text" % scale)
            ov.hide_overlay()
        finally:
            ov.deleteLater()


def test_default_width_rules():
    from app.overlay_window import OVERLAY_WIDTH_DEFAULT
    ov = OverlayWindow()
    try:
        scr_w = QGuiApplication.primaryScreen().availableGeometry().width()
        cap = min(OVERLAY_WIDTH_MAX, int(0.45 * scr_w))
        check(OVERLAY_WIDTH_MIN <= ov.width() <= cap,
              "ширина %d в [%d, min(%d, 45%% экрана=%d)]"
              % (ov.width(), OVERLAY_WIDTH_MIN, OVERLAY_WIDTH_MAX, cap))
        check(ov.width() == min(OVERLAY_WIDTH_DEFAULT, cap),
              "дефолт 340 (или потолок экрана)")
    finally:
        ov.deleteLater()


# =========================================================================
# Click-through: атрибут + подпись-путь-возврата (§12)
# =========================================================================

def test_click_through_toggle_and_hint():
    ov = OverlayWindow()
    try:
        flags0 = int(ov.windowFlags())
        ov.apply_settings(_settings(overlay_click_through=False))
        check(not ov.testAttribute(A.WA_TransparentForMouseEvents),
              "click-through=False: атрибут снят")
        check(ov._close_btn.toolTip() == CLOSE_BTN_TOOLTIP,
              "тултип кнопки «Скрыть» дословно (§12.3)")
        check(ov._hint_label.isHidden(),
              "подсказка click-through скрыта по умолчанию")

        ov.apply_settings(_settings(overlay_click_through=True))
        check(ov.testAttribute(A.WA_TransparentForMouseEvents),
              "click-through=True: WA_TransparentForMouseEvents выставлен")
        check(ov._close_btn.isHidden(),
              "кнопка «Скрыть» гасится при click-through")
        check(not ov._hint_label.isHidden(),
              "заголовок показывает путь возврата через трей")
        check(ov._hint_label.text() == HINT_CLICK_THROUGH,
              "подпись дословно: «%s»" % HINT_CLICK_THROUGH)
        check(int(ov.windowFlags()) == flags0,
              "click-through НЕ менял windowFlags (без пересоздания окна)")
        check(ov.testAttribute(A.WA_TranslucentBackground),
              "WA_TranslucentBackground не переключался")

        # Снятие возвращает кнопку (§12.1: управление на том же месте).
        pos_before = (ov.x(), ov.y())
        ov.apply_settings(_settings(overlay_click_through=False))
        check(not ov._close_btn.isHidden() and ov._hint_label.isHidden(),
              "снятие click-through вернуло кнопку, подсказка скрыта")
        check((ov.x(), ov.y()) == pos_before,
              "позиция НЕ сбрасывалась переключением")
    finally:
        ov.deleteLater()


def test_click_through_hint_fits_at_150_pct_width_280():
    """Кейс вердикта §12.3/задания: текст влезает в полосу заголовка при
    150 % масштабе и ширине 280 px (допущен уменьшенный кегль служебной
    подсказки; смысл сохранён; эллипс в заголовке недопустим)."""
    ov = OverlayWindow()
    try:
        ov.setFixedWidth(280)
        ov.apply_settings(_settings(overlay_click_through=True,
                                    overlay_font_scale_pct=150))
        ov.show_overlay()
        _app_pump(5)
        hint = ov._hint_label
        check(hint.isVisible(), "подсказка видима при click-through")
        fm = hint.fontMetrics()
        adv = fm.horizontalAdvance(HINT_CLICK_THROUGH)
        check(adv <= hint.width(),
              "подсказка влезает в полосу: %d <= %d px (кегль %d pt)"
              % (adv, hint.width(), hint.font().pointSize()))
        g = hint.geometry()
        check(g.right() <= ov.width() and g.left() >= 0,
              "подсказка внутри границ окна")
        check(hint.text() == HINT_CLICK_THROUGH,
              "текст НЕ обрезан (эллипс в заголовке недопустим)")
        ov.hide_overlay()
    finally:
        ov.deleteLater()


# =========================================================================
# Блоки B0-B7: compositions, переключатели, честность (§7, §8)
# =========================================================================

def test_blocks_content_and_toggles():
    ov = OverlayWindow()
    try:
        s = _settings(overlay_show_cargo=True, overlay_show_age=True)
        ov.apply_settings(s)
        ov.show_overlay()
        _app_pump(5)
        snap = _full_snapshot()
        ov.refresh_from_snapshot(snap)
        _app_pump(3)

        # Длине строки обрисовываются эллипсом в ширину окна (проверяется в
        # geometry-тесте) — состав СОДЕРЖИМОГО сверяем по полному тексту
        # (тултип == полный текст, вердикт §10.3).
        check(ov._title_label.text() == "Маршрут", "B0: активный маршрут")
        # B1: полный шаг из сырых полей — в _full_text/тултипе; ОТОБРАЖЕНИЕ
        # может нести эллипс «…» при переполнении 2 строк (план 06 N-6).
        step_full = ov._full_text[ov._step_label]
        check(step_full.startswith("Шаг 1/2 — купить «Lepidolite»"),
              "B1: короткий шаг из сырых полей (полный текст): %s" % step_full)
        check(ov._step_label.text().startswith("Шаг 1/2"),
              "B1: отображение начинается с шага: %r" % ov._step_label.text())
        check("Купить: Lepidolite — Hausdorff Holdings (HIP 97950)"
              == ov._buy_label.toolTip(), "B2: строка покупки (полный текст)")
        check("Продать: Lepidolite — Opara Vision (Alpha Centauri)"
              == ov._sell_label.toolTip(), "B2: строка продажи (полный текст)")
        plan = ov._plan_label.toolTip().splitlines()[0]
        check(plan.startswith("План: 250 000 CR (12,5 %), 120 т, "
                              "оценка 18 мин [ОЦЕНКА]"),
              "B3: план + [ОЦЕНКА]: %s" % plan)
        check("цены: свежие" in plan,
              "B3: якорь возраста снимка цен ВСЕГДА (§7.1): %s" % plan)
        check("Трюм: занято 12 из 40 т (свободно 28 т)"
              == ov._cargo_label.toolTip(), "B4: трюм (полный текст)")
        check(ov._status_label.toolTip() ==
              "Баланс: 1 500 000 CR; топливо: 32 т (+резерв 8 т) — "
              "снимок Status.json 2026-12-29T08:00:00Z", "B5: баланс/топливо")
        pos = ov._position_label.toolTip()
        check(pos.startswith("HIP 97950, Hausdorff Holdings — событие "
                             "Docked (5 мин назад)"), "B6: позиция: %s" % pos)
        check(not pos.endswith("данные могут быть устарели"),
              "B6: 5 мин < STALE_MINUTES — без пометки устаревания")
        age = ov._age_label.toolTip().splitlines()[0]
        check(age.startswith("Цены: свежие") and "снимок цен от " in age,
              "B7: строка возраста: %s" % age)
        # N-4 (план 06 §2): дата — человеческий формат fmt_data_date,
        # сырого ISO с T/Z в тексте нет.
        check(not re.search(r"\d[TZ]", age),
              "N-4: B7 без сырого ISO T/Z: %s" % age)

        # B6 устаревание: 30 мин >= STALE_MINUTES=15.
        from app.route_tracker import STALE_MINUTES
        check(STALE_MINUTES == 15, "STALE_MINUTES == 15 (route_tracker.py:65)")
        old_ts = (datetime.now(timezone.utc)
                  - timedelta(minutes=STALE_MINUTES + 15)
                  ).strftime("%Y-%m-%dT%H:%M:%SZ")
        ov.refresh_from_snapshot(_snapshot(**dict(_FULL_SNAP,
                                                  last_event_ts=old_ts)))
        _app_pump(3)
        check(ov._position_label.toolTip()
              .endswith("данные могут быть устарели"),
              "B6: >= 15 мин — «данные могут быть устарели»")

        # B0: done -> «План»; не выбран -> TITLE_NO_ROUTE.
        ov.refresh_from_snapshot(_snapshot(**dict(_FULL_SNAP,
                                                  route_status="done")))
        check(ov._title_label.text() == "План", "B0: done -> «План»")
        ov.refresh_from_snapshot(_snapshot())
        check(ov._title_label.toolTip() == TITLE_NO_ROUTE,
              "B0: маршрут не выбран — дословно (полный текст в тултипе)")
        check(ov._step_label.isHidden() and ov._buy_label.isHidden()
              and ov._sell_label.isHidden() and ov._plan_label.isHidden(),
              "B1-B3 скрыты без маршрута")

        # Переключатели блоков: show_route=False прячет B0-B3 (K-B плана 06:
        # гейт В ОБЕИХ ветках «План»/«Факт»); штамы возраста ВНУТРИ B5/B6 НЕ
        # регулируются overlay_show_age (§7.1, ГЧ 1).
        s2 = _settings(overlay_show_route=False, overlay_show_cargo=False,
                       overlay_show_age=False)
        ov.apply_settings(s2)
        ov.refresh_from_snapshot(_full_snapshot())
        _app_pump(3)
        check(ov._title_label.isHidden() and ov._step_label.isHidden()
              and ov._buy_label.isHidden(),
              "show_route=False: B0-B3 скрыты")
        # K-B: ветка «План» (захват Q5 есть) — B3 скрыт И пуст.
        check(ov._plan_label.isHidden(),
              "K-B: show_route=False — B3 «План» скрыт")
        check(ov._plan_label.text() == "",
              "K-B: show_route=False — текст B3 пуст: %r"
              % ov._plan_label.text())
        check("снимок Status.json" in ov._status_label.toolTip(),
              "штамп B5 ВСЕГДА при данных блока (§7.1)")
        check("назад" in ov._position_label.toolTip(),
              "штамп B6 ВСЕГДА при данных блока (§7.1)")
        check(ov._age_label.isHidden(),
              "show_age=False: отдельная строка B7 скрыта (дефолт ГЧ 1)")
        check(ov._cargo_label.isHidden(),
              "show_cargo=False: B4 скрыт (дефолт ГЧ 1)")

        # B3 без захвата Q5 — только трекер-факты; блок молчит о марже.
        ov.apply_settings(_settings())
        ov.refresh_from_snapshot(_snapshot(
            route_active=True, route_step=1, route_status="active",
            bought_t=40.0, spent_cr=480000, sold_t=None, revenue_cr=None))
        _app_pump(3)
        check(ov._plan_label.toolTip() == "Факт: куплено 40 т за 480 000 CR",
              "B3 без захвата: трекер-факты: %s" % ov._plan_label.toolTip())
        check("CR (" not in ov._plan_label.toolTip()
              and "ОЦЕНКА" not in ov._plan_label.toolTip(),
              "B3 без захвата НЕ выдумывает маржу")

        # K-B: ветка «Факт» (трекер-факты, без захвата Q5) тоже гейтится.
        facts_snap = _snapshot(
            route_active=True, route_step=1, route_status="active",
            bought_t=40.0, spent_cr=480000, sold_t=None, revenue_cr=None)
        ov.apply_settings(_settings(overlay_show_route=False))
        ov.refresh_from_snapshot(facts_snap)
        _app_pump(3)
        check(ov._plan_label.isHidden() and ov._plan_label.text() == "",
              "K-B: show_route=False — B3 «Факт» скрыт и пуст: %r"
              % ov._plan_label.text())

        # Пустой снимок — честные «данных нет»/пусто (настройки по умолчанию:
        # после K-B-кейса show_route снова ВКЛ).
        ov.apply_settings(_settings())
        ov.refresh_from_snapshot(_snapshot())
        _app_pump(3)
        check(ov._title_label.toolTip() == TITLE_NO_ROUTE, "пустой: B0")
        check(ov._status_label.isHidden() and ov._position_label.isHidden(),
              "пустой: B5/B6 скрыты (данных нет)")
        ov.hide_overlay()
    finally:
        ov.deleteLater()


def test_snapshot_helpers():
    snap = _snapshot(cargo_capacity_t=40.0, cargo_used_t=12.0)
    check(snap.free_cargo_t() == 28.0, "free_cargo_t: capacity - used")
    check(_snapshot(cargo_capacity_t=40.0).free_cargo_t() is None,
          "free_cargo_t: used=None -> None")
    check(_snapshot(cargo_used_t=12.0).free_cargo_t() is None,
          "free_cargo_t: capacity=None -> None")
    # frozen dataclass — попытка записи падает (FrozenInstanceError —
    # подкласс AttributeError в CPython; ловим broadly).
    try:
        snap.built_at = datetime.now(timezone.utc)
        raise AssertionError("FAIL: OverlaySnapshot НЕ frozen")
    except AttributeError:
        check(True, "OverlaySnapshot frozen: запись поля отвергнута")


# =========================================================================
# K-C (план 06 §1): возраст цен — приоритет флага оффера, реальные source,
# согласованность «окно aged/unknown/stale — оверлей тот же флаг» (§8 п.6)
# =========================================================================

def _iso(hours_ago: float) -> str:
    return (datetime.now(timezone.utc)
            - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_econ_age_offer_flag_priority_consistency():
    """§8 п.6 вердикта 05: снимок с econ_age_flag='stale' и
    econ_data_age_h=30.0 — B3/B7 показывают ровно «stale»-формулировку и
    «30 ч назад» БЕЗ пересчёта по data_date (дата в фикстуре сознательно
    «свежая» — пересчёт дал бы противоположный флаг)."""
    ov = OverlayWindow()
    try:
        ov.apply_settings(_settings(overlay_show_age=True))
        ov.show_overlay()
        _app_pump(5)
        ov.refresh_from_snapshot(_snapshot(
            route_active=True, route_step=1, route_status="active",
            plan_profit_cr=1000, econ_source="region:spansh",
            econ_data_date=_iso(1.0),
            econ_age_flag="stale", econ_data_age_h=30.0))
        _app_pump(3)
        plan = ov._plan_label.toolTip().splitlines()[0]
        check("устарело, 30 ч назад" in plan,
              "K-C: B3 — флаг оффера + «30 ч назад»: %s" % plan)
        check("свежие" not in plan,
              "K-C: пересчёт по data_date НЕ выполнен (приоритет флаг)")
        age = ov._age_label.toolTip().splitlines()[0]
        check(age.startswith("Цены: устарело, 30 ч назад"),
              "K-C: B7 — тот же флаг: %s" % age)
        # Оговорка UXO-5 (binding): при наличии флага тултип берёт описание
        # из нового kind offer_data_date («время данных оффера экономики» —
        # econ_data_date), а не из неизвестного source «region:spansh».
        for lbl, tag in ((ov._plan_label, "B3"), (ov._age_label, "B7")):
            tip = lbl.toolTip()
            check("Показано время" in tip and "econ_data_date" in tip,
                  "K-C: %s тултип — описание kind offer_data_date: %s"
                  % (tag, tip.splitlines()[-1]))
            check("region" not in tip.splitlines()[-1],
                  "K-C: %s — source «region:*» НЕ замаплен в тултип" % tag)
        ov.hide_overlay()
    finally:
        ov.deleteLater()


def test_econ_age_real_sources_never_silent():
    """Регрессия ValueError-глушения (_price_age_anchor раньше глотал
    исключение и молчал): реальные source кода — «region:spansh»
    (trade_engine.py:581/:809), путь БД, «cargo_sell» (game_session.py:449)
    — якорь ИЛИ «возраст неизвестен», НИКОГДА не пустая строка."""
    for src in ("region:spansh", "knowledge/ed.db", "cargo_sell"):
        ov = OverlayWindow()
        try:
            ov.apply_settings(_settings(overlay_show_age=True))
            ov.show_overlay()
            _app_pump(5)
            ov.refresh_from_snapshot(_snapshot(
                route_active=True, route_step=1, route_status="active",
                plan_profit_cr=1000, econ_source=src,
                econ_data_date=_iso(3.0)))
            _app_pump(3)
            plan = ov._plan_label.toolTip().splitlines()[0]
            check("— цены: " in plan,
                  "K-C source=%r: якорь B3 НЕ пуст: %s" % (src, plan))
            tail = plan.split("— цены: ", 1)[1].strip()
            check(tail != "", "K-C source=%r: якорь непустой" % src)
            age = ov._age_label.text()
            check(age.startswith("Цены: "),
                  "K-C source=%r: B7 непустой: %s" % (src, age))
            # Неизвестный age_scale kind — честный fallback (P4), маппинг
            # region:* -> market_price запрещён: возраст не заявляется.
            check("возраст неизвестен" in tail,
                  "K-C source=%r: fallback «возраст неизвестен»: %s"
                  % (src, tail))
            check("возраст неизвестен" in age,
                  "K-C source=%r: B7 fallback: %s" % (src, age))
            ov.hide_overlay()
        finally:
            ov.deleteLater()


def test_econ_age_unknown_flag_and_known_flag_without_hours():
    """«возраст неизвестен» — при флаге оффера 'unknown' (битое/отсутствующее
    время, контракт д3/P4); известный флаг без data_age_h — подпись без
    числа (дату покажет fmt_data_date в B7)."""
    ov = OverlayWindow()
    try:
        ov.apply_settings(_settings(overlay_show_age=True))
        ov.show_overlay()
        _app_pump(5)
        ov.refresh_from_snapshot(_snapshot(
            route_active=True, route_step=1, route_status="active",
            plan_profit_cr=1000, econ_source="cargo_sell",
            econ_data_date=_iso(2.0),
            econ_age_flag="unknown", econ_data_age_h=None))
        _app_pump(3)
        plan = ov._plan_label.toolTip().splitlines()[0]
        check("цены: возраст неизвестен" in plan,
              "K-C: флаг 'unknown' — «возраст неизвестен»: %s" % plan)
        check(ov._age_label.text().startswith("Цены: возраст неизвестен"),
              "K-C: B7 при флаге 'unknown': %s" % ov._age_label.text())
        # Известный флаг, часов нет — подпись БЕЗ числа, НЕ «неизвестен».
        ov.refresh_from_snapshot(_snapshot(
            route_active=True, route_step=1, route_status="active",
            plan_profit_cr=1000, econ_source="dump_date",
            econ_data_date=_iso(2.0),
            econ_age_flag="fresh", econ_data_age_h=None))
        _app_pump(3)
        plan = ov._plan_label.toolTip().splitlines()[0]
        check("цены: свежие" in plan and "назад" not in plan.split(
            "— цены: ", 1)[1],
              "K-C: флаг без часов — подпись без числа: %s" % plan)
        ov.hide_overlay()
    finally:
        ov.deleteLater()


def test_econ_age_same_text_as_window():
    """§8 п.6: согласованность «тот же age_text, что в окне» — для известного
    source_kind (dump_date) и той же метки оверлей рендерит ровно то, что
    age_scale.age_text (окно потребляет те же расчётные поля)."""
    from app.age_scale import age_text
    ts = _iso(3.0)
    ov = OverlayWindow()
    try:
        ov.apply_settings(_settings())
        ov.show_overlay()
        _app_pump(5)
        ov.refresh_from_snapshot(_snapshot(
            route_active=True, route_step=1, route_status="active",
            plan_profit_cr=1000, econ_source="dump_date",
            econ_data_date=ts))
        _app_pump(3)
        plan = ov._plan_label.toolTip().splitlines()[0]
        tail = plan.split("— цены: ", 1)[1]
        expected = age_text("dump_date", ts, datetime.now(timezone.utc))
        check(tail == expected,
              "§8 п.6: оверлей «%s» == age_text окна «%s»" % (tail, expected))
        ov.hide_overlay()
    finally:
        ov.deleteLater()


def test_b7_no_raw_iso_after_fmt_move():
    """N-4: при econ_data_date='2026-12-28T20:10:38Z' текст B7 —
    человекочитаемый формат, сырых T/Z-adjacency нет."""
    ov = OverlayWindow()
    try:
        ov.apply_settings(_settings(overlay_show_age=True))
        ov.show_overlay()
        _app_pump(5)
        ov.refresh_from_snapshot(_snapshot(
            econ_source="dump_date", econ_data_date="2026-12-28T20:10:38Z"))
        _app_pump(3)
        age = ov._age_label.toolTip().splitlines()[0]
        check("2026-12-28T20:10:38Z" not in age,
              "N-4: сырой ISO отсутствует: %s" % age)
        check(not re.search(r"\d[TZ]", age),
              "N-4: T/Z-adjacency нет: %s" % age)
        check("28.12.2026 20:10 UTC" in age,
              "N-4: формат fmt_data_date: %s" % age)
        ov.hide_overlay()
    finally:
        ov.deleteLater()


# =========================================================================
# K-A (план 06 §1): ЯВНЫЙ цвет TEXT_RGB — пиксельный зонд ОТРИСОВАННЫХ
# глифов при светлой палитре (образец _scratch/night29-06-uxo2/
# uxo2_audit.py::rendered_color_section, offscreen grab())
# =========================================================================

def _glyph_color(img, plate, x0=4, x1=336, y0=24, y1=160):
    """Самый частый цвет НЕПРОЗРАЧНЫХ пикселей области меток, заметно
    отличный от подложки (ядро глифа). grab() отдаёт
    ARGB32_Premultiplied: полупрозрачные пиксели подложки (alpha<255) —
    НЕ глифы (текст оверлея непрозрачен, вердикт §9.3); AA-края глифов
    тоже имеют alpha<255 и в ядро не попадают."""
    from collections import Counter
    cnt = Counter()
    for y in range(y0, min(y1, img.height())):
        for x in range(x0, min(x1, img.width())):
            pc = img.pixelColor(x, y)
            if pc.alpha() == 255:
                cnt[pc.getRgb()[:3]] += 1
    for color, _n in cnt.most_common(8):
        if sum(abs(a - b) for a, b in zip(color, plate)) > 60:
            return color
    return None


def test_rendered_glyph_color_text_rgb_light_palette():
    """K-A: при СВЕТЛОЙ палитре ОС (дефолт Windows) глифы оверлея отрисованы
    цветом TEXT_RGB (#e8e8e8) — палитра ОС на текст НЕ влияет; контраст
    отрисованного текста против композита подложки >= 4.5 на всей сетке
    TRANSP_GRID. Пиксели — ИЗ РЕНДЕРА (grab()), не палитра виджета."""
    from PySide6.QtGui import QColor, QPalette
    saved = QAPP.palette()
    try:
        for pct in TRANSP_GRID:
            pal = QPalette(saved)
            pal.setColor(QPalette.ColorRole.Window, QColor(240, 240, 240))
            pal.setColor(QPalette.ColorRole.WindowText, QColor(0, 0, 0))
            QAPP.setPalette(pal)
            ov = OverlayWindow()
            try:
                ov.apply_settings(_settings(overlay_transparency_pct=pct))
                ov.refresh_from_snapshot(_full_snapshot())
                ov.show_overlay()
                _app_pump(5)
                img = ov.grab().toImage()
                plate = _composite((255, 255, 255), BASE_RGB,
                                   1.0 - pct / 100.0)
                glyph = _glyph_color(img, plate)
                check(glyph is not None,
                      "K-A pct=%d: глифы отрисованы в области меток" % pct)
                for got, exp in zip(glyph, TEXT_RGB):
                    check(abs(got - exp) <= 1,
                          "K-A pct=%d: канал глифа %d ~ TEXT_RGB %d (±1)"
                          % (pct, got, exp))
                c = _contrast(glyph, plate)
                check(c >= 4.5,
                      "K-A pct=%d: контраст ОТРИСОВАННОГО текста %.2f >= 4.5"
                      % (pct, c))
                ov.hide_overlay()
            finally:
                ov.deleteLater()
        # Смена системной темы ПОСЛЕ создания окна: палитра ОС переключилась
        # на тёмную — цвет текста оверлея всё равно TEXT_RGB.
        dark = QPalette(saved)
        dark.setColor(QPalette.ColorRole.Window, QColor(32, 34, 37))
        dark.setColor(QPalette.ColorRole.WindowText, QColor(239, 240, 241))
        QAPP.setPalette(dark)
        ov = OverlayWindow()
        try:
            ov.apply_settings(_settings())
            ov.refresh_from_snapshot(_full_snapshot())
            ov.show_overlay()
            _app_pump(5)
            img = ov.grab().toImage()
            plate = _composite((5, 6, 12), BASE_RGB, 1.0)
            glyph = _glyph_color(img, plate)
            check(glyph is not None
                  and all(abs(g - e) <= 1 for g, e in zip(glyph, TEXT_RGB)),
                  "K-A: смена палитры ОС после создания — глифы TEXT_RGB: %s"
                  % (glyph,))
            ov.hide_overlay()
        finally:
            ov.deleteLater()
    finally:
        QAPP.setPalette(saved)


# =========================================================================
# K-D (план 06 §1): эллипс B0 — по ширине ПОЛОСЫ + пересчёт при смене текста
# =========================================================================

def test_title_elide_by_strip_and_recompute_on_change():
    """Длинный TITLE_NO_ROUTE при узкой геометрии (280 px, 150 %) -> короткий
    заголовок рендерится ПОЛНЫМ (эллипс не кэшируется в текст виджета);
    geometry().right() <= width() полосы при 100 % и 150 % (§10.3)."""
    for scale in (100, 150):
        ov = OverlayWindow()
        try:
            ov.setFixedWidth(280)
            ov.apply_settings(_settings(overlay_font_scale_pct=scale))
            ov.show_overlay()
            _app_pump(5)
            # Длинный заголовок (маршрут не выбран).
            ov.refresh_from_snapshot(_snapshot())
            _app_pump(5)
            fm = ov._title_label.fontMetrics()
            avail = ov._title_available_width()
            check(0 < avail <= ov.width() - CLOSE_BTN_SIZE_PX,
                  "K-D scale=%d: полоса заголовка %d px (минус кнопка 20)"
                  % (scale, avail))
            if fm.horizontalAdvance(TITLE_NO_ROUTE) > avail:
                check(ov._title_label.text().endswith("…")
                      or ov._title_label.text() != TITLE_NO_ROUTE,
                      "K-D scale=%d: длинный заголовок эллипсован по полосе"
                      % scale)
            # Геометрия: метка внутри границ окна (§10.3).
            g = ov._title_label.geometry()
            check(g.left() >= 0 and g.right() <= ov.width(),
                  "K-D scale=%d: geometry.right()=%d <= width=%d"
                  % (scale, g.right(), ov.width()))
            # Короткий заголовок ПОСЛЕ длинного — полный текст, НЕ «Марш…».
            ov.refresh_from_snapshot(_full_snapshot())
            _app_pump(5)
            check(ov._title_label.text() == "Маршрут",
                  "K-D scale=%d: короткий заголовок полный: %r"
                  % (scale, ov._title_label.text()))
            check(ov._title_label.toolTip() == "Маршрут",
                  "K-D scale=%d: тултип полный" % scale)
            # И обратно: длинный снова эллипсуется от исходного полного
            # текста (пересчёт при каждой смене, не кэш).
            ov.refresh_from_snapshot(_snapshot())
            _app_pump(5)
            check(ov._full_text[ov._title_label] == TITLE_NO_ROUTE,
                  "K-D scale=%d: _full_text хранит исходный полный текст"
                  % scale)
            if fm.horizontalAdvance(TITLE_NO_ROUTE) > avail:
                check(ov._title_label.text() != TITLE_NO_ROUTE,
                      "K-D scale=%d: повторный эллипс от полного текста" % scale)
            ov.hide_overlay()
        finally:
            ov.deleteLater()


# =========================================================================
# N-6 (план 06 §2): B1 — маркер «…» при переполнении 2-й строки + запас
# высоты (фикстур-переполнение по образцу long_snapshot(), _scratch/
# night29-06-uxo2/uxo2_fixture.py r1)
# =========================================================================

def _overflow_step_snapshot():
    """B1 с заведомым переполнением 2 строк (образец long_snapshot r1)."""
    return _snapshot(
        route_active=True, route_step=1, route_status="active",
        route_lines=("Шаг 1/2 — купить «BD-12 3456 6 A a» 120 т на «Hausdorff "
                     "Holdings Platform Ultimate Engineering Name» (HIP "
                     "97950), станция в трёх парсеках от точки прыжка.",
                     "Последнее событие журнала: Docked (5 мин назад)."),
        commodity_name="BD-12 3456 6 A a",
        buy_station="Hausdorff Holdings Platform Ultimate Engineering Name",
        buy_system="HIP 97950", sell_station="Opara Vision",
        sell_system="Alpha Centauri", planned_t=120.0)


def test_step_label_elipsis_and_height_margin():
    for scale in (100, 150):
        ov = OverlayWindow()
        try:
            ov.setFixedWidth(280)
            ov.apply_settings(_settings(overlay_font_scale_pct=scale))
            ov.show_overlay()
            _app_pump(5)
            from app.overlay_window import _wrap_lines
            ov.refresh_from_snapshot(_overflow_step_snapshot())
            _app_pump(5)
            lbl = ov._step_label
            fm = lbl.fontMetrics()
            full = ov._full_text[lbl]
            wrapped = _wrap_lines(fm, full, lbl.width())
            # Фикстур ЗАВЕДОМА переполняет 2 строки (иначе кейс не тестовый).
            check(len(wrapped) > 2,
                  "N-6 scale=%d: фикстур переполняет 2 строки (%d строк)"
                  % (scale, len(wrapped)))
            check(lbl.height() <= lbl.maximumHeight(),
                  "N-6 scale=%d: height %d <= maximumHeight %d"
                  % (scale, lbl.height(), lbl.maximumHeight()))
            check(lbl.text().endswith("…") and lbl.text().count("\n") == 1,
                  "N-6 scale=%d: переполнение — маркер «…» на 2-й строке: %r"
                  % (scale, lbl.text()))
            # Тултип == полный status_text (не обрезанный display).
            check(lbl.toolTip() == "\n".join(
                _overflow_step_snapshot().route_lines),
                  "N-6 scale=%d: тултип == полный status_text" % scale)
            # Эллипс НЕ кэшируется: смена текста пересчитывается от полного
            # исходного (короткий «Маршрут выполнен» — без «…» и без хвоста
            # предыдущего эллипса).
            ov.refresh_from_snapshot(_snapshot(route_active=True,
                                               route_status="done"))
            _app_pump(5)
            check(lbl.text() == "Маршрут выполнен",
                  "N-6 scale=%d: смена текста — пересчёт от полного: %r"
                  % (scale, lbl.text()))
            ov.hide_overlay()
        finally:
            ov.deleteLater()


# =========================================================================
# Настройки через переданный объект: дефолты вердикта и деградация (§5)
# =========================================================================

def test_settings_defaults_and_garbage():
    ov = OverlayWindow()
    try:
        # Пустой объект БЕЗ полей оверлея — getattr-дефолты вердикта §5.
        ov.apply_settings(SimpleNamespace())
        check(ov._transp_pct == 0, "дефолт прозрачности 0")
        check(ov._font_scale_pct == 100, "дефолт масштаба 100")
        check(ov._show_route and ov._show_status,
              "дефолты show_route/show_status True")
        check(not ov._show_cargo and not ov._show_age,
              "дефолты show_cargo/show_age False (binding ГЧ 1)")
        check(not ov._click_through
              and not ov.testAttribute(A.WA_TransparentForMouseEvents),
              "дефолт click-through False")
        # Мусор вне диапазона — clamp без raise (валидация в settings.py — OX-2).
        ov.apply_settings(_settings(overlay_transparency_pct=-5,
                                    overlay_font_scale_pct=999))
        check(0 <= ov._transp_pct <= TRANSP_MAX_PCT,
              "transparency=-5 -> в диапазоне (%d)" % ov._transp_pct)
        check(80 <= ov._font_scale_pct <= 150,
              "scale=999 -> в диапазоне (%d)" % ov._font_scale_pct)
        ov.apply_settings(_settings(overlay_transparency_pct=True))
        check(ov._transp_pct == 0, "bool в int-поле — дефолт, не 1")
    finally:
        ov.deleteLater()


# =========================================================================
# Модуль без сети (§1 красная линия; тест-спека «без сети», O2 r1 §5)
# =========================================================================

def test_module_source_has_no_network_or_window_import():
    src = (ROOT / "app" / "overlay_window.py").read_text(encoding="utf-8")
    for bad in ("requests", "urllib", "socket", "subprocess", "QSettings",
                "from app.window", "import app.window", "from app import window"):
        check(bad not in src, "модуль не содержит %r" % bad)
    check("setWindowOpacity(" not in src,
          "setWindowOpacity НЕ вызывается (§9.2)")
    # Зависимости модуля — только Qt и локальные чистые модули вердикта.
    import ast
    tree = ast.parse(src)
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module)
    allowed_prefixes = ("PySide6", "app.age_scale", "app.equipment_engine",
                        "app.route_tracker", "app.ui_format", "__future__",
                        "dataclasses", "datetime", "logging")
    for m in mods:
        check(any(m == p or m.startswith(p + ".") for p in allowed_prefixes),
              "импорт модуля %r в допустимом наборе" % m)


def test_no_network_runtime_traps():
    import socket
    import subprocess as sp
    net_attempts = []
    proc_attempts = []

    def _net_trap(*args, **kwargs):
        net_attempts.append((args, kwargs))
        raise AssertionError("сеть в оверлее запрещена (§14)")

    def _proc_trap(*args, **kwargs):
        proc_attempts.append((args, kwargs))
        raise AssertionError("внешние команды в оверлее запрещены")

    orig = (socket.socket, socket.create_connection, socket.getaddrinfo,
            sp.Popen, sp.run)
    socket.socket = _net_trap
    socket.create_connection = _net_trap
    socket.getaddrinfo = _net_trap
    sp.Popen = _proc_trap
    sp.run = _proc_trap
    try:
        ov = OverlayWindow()
        try:
            ov.apply_settings(_settings(overlay_show_cargo=True))
            ov.show_overlay()
            _app_pump()
            # N=3 цикла: refresh на видимом + processEvents + прямой repaint.
            for _ in range(3):
                ov.refresh_from_snapshot(_full_snapshot())
                _app_pump(3)
                ov._overlay_repaint()
                _app_pump()
            ov.hide_overlay()
            ov.show_overlay()
            _app_pump()
            ov.hide_overlay()
        finally:
            ov.deleteLater()
        check(net_attempts == [], "0 сетевых попыток за прогон")
        check(proc_attempts == [], "0 попыток запуска внешних команд")
    finally:
        (socket.socket, socket.create_connection, socket.getaddrinfo,
         sp.Popen, sp.run) = orig[:5]


# =========================================================================
# API допускает единственный экземпляр (решение о единственности — зона OX-3)
# =========================================================================

def test_api_allows_lazy_single_instance_pattern():
    a = OverlayWindow()
    b = OverlayWindow()   # модуль не запрещает создание; единственность
    try:                      # обеспечивает MainWindow._ensure_overlay (OX-3)
        check(a.parentWidget() is None and b.parentWidget() is None,
              "оба окна без родителя")
        a.show_overlay()
        a.hide_overlay()
        check(not b.isVisible(), "второй экземпляр не затронут циклом первого")
    finally:
        a.deleteLater()
        b.deleteLater()


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("OK: %s" % t.__name__)
    print("RESULT: PASS — %d проверок в %d тестах" % (CHECKS, len(tests)))
    return 0


if __name__ == "__main__":
    sys.exit(main())