"""Интеграционные тесты оверлея в главное окно и main.py (ночная сессия
2026-12-29, исполнитель OX-3).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_overlay_integration.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и изолированные
ED_TRADER_USER_DATA/ED_JOURNAL_DIR до импорта PySide6/app — образец
test_tracker_ui.py:37-46).

Контракт — вердикт instructions/2026-12-29/reports/06-overlay-consensus.md
(CONSENSUS_REACHED), тест-спека §20 (OX-3):
  1. единственный экземпляр оверлея (повторные включения/выключения не
     плодят второй объект; имена _overlay/_ensure_overlay/show_overlay/
     hide_overlay — контракт моста трея tray.py);
  2. «чистый старт» (§5.1): persisted overlay_enabled=True -> рантайм-копия
     False при создании окна; settings.json НЕ перезаписывается;
  3. синхронизация 0/1/0 (§6): программный _sync_overlay_checkbox -> 0
     вызовов обработчика-инициатора; явный клик -> ровно 1; повторная
     синхронизация тем же значением -> 0;
  4. пуш снимка только при видимом оверлее (§7.4, мок isVisible);
  5. обновление НЕ активирует окно (§3: счётчики show/activateWindow/raise_);
  6. Q5-захват _route_offer_econ (§7.2): 2 ассерта по образцу
     test_tracker_ui.py — захват при взятии маршрута, очистка при сбросе;
  7. U1 (§4.3): обычное закрытие главного окна скрывает оверлей; ветка
     сворачивания в трей оверлей НЕ трогает;
  8. тема «Помощи» об оверлее содержит РЕАЛЬНЫЕ строки UI (сверка с
     исходниками tray.py/window.py/overlay_window.py);
  9. виджеты группы «Оверлей поверх игры»: диапазоны/шаг/суффикс спинбоксов,
     disabled click-through при выключенном оверлее, дефолты блоков,
     группа ВНУТРИ прокручиваемой страницы (высота окна не раздувается).

Сеть не используется; реальные журналы/настройки игрока не трогаются.
"""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ROOT_TMP = tempfile.mkdtemp(prefix="ed_overlay_int_")
os.environ.setdefault("ED_TRADER_USER_DATA",
                      str(Path(_ROOT_TMP) / "userdata"))
os.environ.setdefault("ED_JOURNAL_DIR",
                      str(Path(_ROOT_TMP) / "journal_empty"))
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QCloseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollArea  # noqa: E402

QAPP = QApplication.instance() or QApplication([])

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _fresh_journal_dir():
    d = Path(tempfile.mkdtemp(prefix="journal_", dir=_ROOT_TMP))
    os.environ["ED_JOURNAL_DIR"] = str(d)
    return d


class _Ctx:
    """Контекст теста: окно + рекордеры save_settings/модалок (образец
    test_tracker_ui._Ctx)."""

    def __enter__(self):
        import app.window as wm
        self.wm = wm
        self.saved = []
        self._p_save = mock.patch.object(
            wm, "save_settings", lambda s, path=None: self.saved.append(s))
        self._p_warn = mock.patch.object(wm.QMessageBox, "warning",
                                         lambda *a, **k: None)
        self._p_info = mock.patch.object(wm.QMessageBox, "information",
                                         lambda *a, **k: None)
        self._p_question = mock.patch.object(
            wm.QMessageBox, "question",
            lambda *a, **k: wm.QMessageBox.StandardButton.Yes)
        for p in (self._p_save, self._p_warn, self._p_info, self._p_question):
            p.start()
        self.win = self._make_window()
        return self

    def _make_window(self, settings=None):
        from app.settings import default_settings
        from test_ui_smoke import FakeDataLayer
        return self.wm.MainWindow(FakeDataLayer(),
                                  settings or default_settings(), None)

    def __exit__(self, *exc):
        self.win.close()
        for p in (self._p_question, self._p_info, self._p_warn, self._p_save):
            p.stop()
        return False


def _eco_offer():
    """Duck-typed оффер с economics-полями Q5-захвата (образец
    test_tracker_ui._fake_offer + поля TradeOffer, app/trade_engine.py:140-165)."""
    return SimpleNamespace(
        symbol="Lepidolite", commodity_name="Лепидолит",
        buy_station_name="Hausdorff Holdings", buy_system_name="HIP 97950",
        buy_station_id=111, sell_station_name="X Station",
        sell_system_name="Alpha Centauri", sell_station_id=222,
        unit_margin_cr=1000, margin_pct=12.5, profit_cr=12000,
        time_min=7.0, cr_per_h=1714.0,
        data_date="2026-12-28T00:00:00Z", source="dump", age_flag="fresh",
        # План 06 K-C: возраст ДАННЫХ оффера (TradeOffer.data_age_h).
        data_age_h=5.0)


def _route_state(**over):
    """Валидное состояние active_route (форма — вердикт §4.8, образец
    test_route_tracker._state); дата журнала в имени файла >= started_ts —
    восстановление при старте подтверждено (P4, гарантия G1)."""
    s = {
        "version": 1, "started_ts": "2026-12-29T12:00:00Z",
        "symbol": "lepidolite", "commodity_name": "Лепидолит",
        "buy_station": "Hausdorff Holdings", "buy_system": "HIP 97950",
        "buy_market_id": 111,
        "sell_station": "Chamberlain's Rest", "sell_system": "Alpha Centauri",
        "sell_market_id": 222,
        "planned_t": 12, "step": 1, "status": "active",
        "bought_t": 0, "spent_cr": 0, "sold_t": 0, "revenue_cr": 0,
    }
    s.update(over)
    return s


def _journal_with_route_date():
    """Каталог журнала с Journal.2026-12-29T120000.01.log (пустой файл:
    дата в ИМЕНИ файла подтверждает восстановление маршрута)."""
    jd = _fresh_journal_dir()
    (jd / "Journal.2026-12-29T120000.01.log").write_text("", encoding="utf-8")
    return jd


class _CoordsDataLayer:
    """Duck-typed DataLayer: get_systems с КООРДИНАТАМИ для дистанции цели
    оверлея (P4: кэш _system_xyz делает РОВНО ОДИН вызов за окно)."""

    def __init__(self, systems):
        self._systems = systems

    def get_systems(self):
        return self._systems


# =========================================================================
# 1. Единственный экземпляр + контракт имён моста трея
# =========================================================================

def test_single_instance_repeated_show_hide():
    with _Ctx() as c:
        win = c.win
        # Контракт OX-2/tray.py: имена обязаны существовать на MainWindow.
        check(callable(getattr(win, "_ensure_overlay", None)),
              "MainWindow._ensure_overlay существует")
        check(callable(getattr(win, "show_overlay", None))
              and callable(getattr(win, "hide_overlay", None)),
              "обёртки show_overlay()/hide_overlay() существуют")
        check(hasattr(win, "_overlay"), "атрибут MainWindow._overlay существует")
        check(win._overlay is None, "до первого включения оверлей не создан")

        ov1 = win._ensure_overlay()
        ov2 = win._ensure_overlay()
        check(ov1 is ov2, "повторный _ensure_overlay — ТОТ ЖЕ объект")
        check(win._overlay is ov1, "атрибут _overlay хранит экземпляр")

        # Повторные включения/выключения не плодят второй объект.
        for _ in range(3):
            win.show_overlay()
            check(ov1.isVisible(), "оверлей видим после show_overlay")
            check(win._overlay is ov1, "экземпляр тот же после показа")
            win.hide_overlay()
            check(not ov1.isVisible(), "оверлей скрыт после hide_overlay")
        check(win._overlay is ov1, "цикл show/hide x3 — экземпляр единственный")
        # hide до создания — no-op (не роняет).
        win2_hidden = c._make_window()
        try:
            win2_hidden.hide_overlay()
            check(win2_hidden._overlay is None,
                  "hide_overlay без оверлея — no-op, экземпляр не создан")
        finally:
            win2_hidden.close()
        ov1.deleteLater()


# =========================================================================
# 2. «Чистый старт» (§5.1): persisted true -> рантайм False
# =========================================================================

def test_clean_start_persisted_true_runtime_false():
    from app.settings import default_settings
    s = default_settings()
    s.overlay_enabled = True
    with _Ctx() as c:
        win = c._make_window(settings=s)
        try:
            check(s.overlay_enabled is False,
                  "«чистый старт»: рантайм-копия overlay_enabled сброшена "
                  "в False при создании окна")
            check(c.saved == [],
                  "settings.json при старте НЕ перезаписан (save_settings "
                  "не вызывался)")
            check(not win.set_overlay_enabled_chk.isChecked(),
                  "чекбокс «Показывать оверлей поверх игры» при старте "
                  "выключен")
            check(win._overlay is None,
                  "оверлей при старте не создан (ленивое включение)")
        finally:
            win.close()


# =========================================================================
# 3. Синхронизация 0/1/0 (§6): blockSignals + visibility_changed
# =========================================================================

def test_sync_anti_recursion_0_1_0():
    with _Ctx() as c:
        win = c.win
        chk = win.set_overlay_enabled_chk
        toggles = {"n": 0}
        chk.toggled.connect(
            lambda _c: toggles.__setitem__("n", toggles["n"] + 1))

        # Программная синхронизация — 0 вызовов обработчика-инициатора.
        win._sync_overlay_checkbox(True)
        check(chk.isChecked(), "программная синхронизация(True) — чекбокс "
                               "отмечен")
        check(toggles["n"] == 0,
              "программная синхронизация -> 0 вызовов toggled (антирекурсия)")
        # Повторная синхронизация тем же значением — 0 новых вызовов.
        win._sync_overlay_checkbox(True)
        check(toggles["n"] == 0,
              "повторная синхронизация тем же значением -> 0 вызовов")
        # Программная синхронизация в False — тоже 0 (дальше явный клик
        # из ВЫКЛЮЧЕНного состояния: setChecked(True) реально меняет значение).
        win._sync_overlay_checkbox(False)
        check(toggles["n"] == 0 and not chk.isChecked(),
              "программная синхронизация(False) -> 0 вызовов toggled")

        # Явный клик — ровно 1 вызов; обработчик показал оверлей.
        chk.setChecked(True)
        check(toggles["n"] == 1, "явный клик -> ровно 1 вызов toggled")
        check(win._settings.overlay_enabled is True,
              "обработчик-инициатор записал overlay_enabled=True")
        check(win._overlay is not None and win._overlay.isVisible(),
              "обработчик показал единственный оверлей")
        # Синхронизация из emit visibility_changed(True) чекбокс НЕ дёрнула
        # повторно (counter == 1 после show).

        # Скрытие через оверлей (кнопка/трей зовут hide_overlay): emit
        # visibility_changed(False) гасит чекбокс программно — toggled 0.
        win._overlay.hide_overlay()
        check(not chk.isChecked(),
              "скрытие оверлея -> чекбокс синхронизирован в False")
        check(toggles["n"] == 1,
              "скрытие оверлея НЕ вызывает обработчик-инициатор (петли нет)")

        # Чекбокс уже False (синхронизация скрытия) — явные клики ВКЛ/ОТКЛ:
        # по одному вызову на клик.
        chk.setChecked(True)
        check(toggles["n"] == 2, "явный клик (включение) -> 2-й вызов toggled")
        chk.setChecked(False)
        check(toggles["n"] == 3, "явный клик (снятие) -> 3-й вызов toggled")
        check(win._settings.overlay_enabled is False,
              "обработчик записал overlay_enabled=False")
        check(not win._overlay.isVisible(), "оверлей скрыт")


def test_click_through_enable_follows_visibility():
    """UX-A5 (вердикт 05 §2а): enabled чекбокса «Пропускать клики мыши
    сквозь оверлей» follows фактическую видимость оверлея — включая пути
    мимо чекбокса (трей/кнопка оверлея): visibility_changed — ЕДИНЫЙ
    источник истины о видимости (вердикт 06 §6). Красный до:
    _sync_overlay_checkbox делает только setChecked — setEnabled не
    вызывается, и при включении оверлея через трей чекбокс click-through
    остаётся disabled («кнопка сломана»)."""
    with _Ctx() as c:
        win = c.win
        chk_main = win.set_overlay_enabled_chk
        chk_ct = win.set_overlay_click_through_chk
        toggles = {"n": 0}
        chk_main.toggled.connect(
            lambda _c: toggles.__setitem__("n", toggles["n"] + 1))

        # (1) Исходное состояние: оверлей выключен — click-through disabled.
        check(not chk_main.isChecked(), "исходно: оверлей выключен")
        check(not chk_ct.isEnabled(),
              "исходно: click-through disabled (оверлей выключен)")

        # (2) Путь трея/кнопки: _sync_overlay_checkbox(True) -> enabled И
        # checked, счётчик toggled НЕ вырос (антирекурсия).
        win._sync_overlay_checkbox(True)
        check(chk_ct.isEnabled(),
              "UX-A5: sync(True) -> click-through enabled")
        check(chk_main.isChecked(), "sync(True) -> главный чекбокс отмечен")
        check(toggles["n"] == 0,
              "sync -> 0 вызовов toggled (антирекурсия сохранена)")

        # (3) Реальный путь: show_overlay() -> enabled; hide_overlay() ->
        # disabled (emit visibility_changed, как у трея и кнопки оверлея).
        win.show_overlay()
        check(chk_ct.isEnabled(),
              "UX-A5: show_overlay -> click-through enabled")
        win.hide_overlay()
        check(not chk_ct.isEnabled(),
              "UX-A5: hide_overlay -> click-through disabled")
        check(not chk_main.isChecked(),
              "hide_overlay -> главный чекбокс синхронизирован в False")

        # (4) Явный клик чекбокса: setChecked(True) -> enabled;
        # setChecked(False) -> disabled.
        chk_main.setChecked(True)
        check(toggles["n"] == 1, "явный клик -> ровно 1 вызов toggled")
        check(chk_ct.isEnabled(),
              "UX-A5: включение чекбокса -> click-through enabled")
        check(win._overlay is not None and win._overlay.isVisible(),
              "включение -> оверлей создан и видим")
        chk_main.setChecked(False)
        check(toggles["n"] == 2, "снятие -> 2-й вызов toggled")
        check(not chk_ct.isEnabled(),
              "UX-A5: выключение чекбокса -> click-through disabled")
        if win._overlay is not None:
            win._overlay.deleteLater()


# =========================================================================
# 4-5. Пуш снимка: только видимому; обновление не активирует окно
# =========================================================================

def test_push_only_when_overlay_visible():
    from app.overlay_window import OverlaySnapshot
    with _Ctx() as c:
        win = c.win
        ov = win._ensure_overlay()
        pushed = []
        ov.refresh_from_snapshot = lambda snap: pushed.append(snap)

        # Скрытый оверлей (мок isVisible=False) — пуш НЕ происходит.
        ov.isVisible = lambda: False
        win._push_overlay_snapshot()
        check(pushed == [], "скрытый оверлей: пуш снимка — no-op")
        win._poll_journal_location()
        check(pushed == [], "тик журнала при скрытом оверлее: пуша нет")

        # Видимый оверлей (мок isVisible=True) — пуш на каждый вызов.
        ov.isVisible = lambda: True
        win._push_overlay_snapshot()
        check(len(pushed) == 1 and isinstance(pushed[0], OverlaySnapshot),
              "видимый оверлей: пуш — OverlaySnapshot")
        win._poll_journal_location()
        check(len(pushed) == 2,
              "конец _poll_journal_location пушит снимок (видимый оверлей)")

        # Без оверлея вообще — no-op, не роняет.
        win3 = c._make_window()
        try:
            win3._overlay = None
            win3._push_overlay_snapshot()
            win3._poll_journal_location()
            check(True, "пуш/тик без оверлея — no-op без исключения")
        finally:
            win3.close()
        ov.deleteLater()


def test_update_does_not_activate_window():
    with _Ctx() as c:
        win = c.win
        win.show_overlay()          # реальный показ (offscreen)
        ov = win._overlay
        check(ov.isVisible(), "оверлей видим после show_overlay")
        # Спай-счётчики Python-вызовов show/activateWindow/raise_ (§3:
        # обновление НЕ вызывает show/activateWindow/raise_).
        counts = {"show": 0, "activateWindow": 0, "raise_": 0}
        orig = {name: getattr(ov, name) for name in counts}

        def _make_spy(name):
            def spy(*a, **k):
                counts[name] += 1
                return orig[name](*a, **k)
            return spy

        for name in counts:
            setattr(ov, name, _make_spy(name))
        for _ in range(3):
            win._push_overlay_snapshot()
            win._poll_journal_location()
        check(counts == {"show": 0, "activateWindow": 0, "raise_": 0},
              "обновление снимка не активирует окно: %s" % counts)
        check(ov.isVisible(), "видимость не менялась обновлениями")
        win.hide_overlay()
        ov.deleteLater()


# =========================================================================
# 6. Q5-захват _route_offer_econ (§7.2): 2 ассерта по образцу test_tracker_ui
# =========================================================================

def test_q5_capture_on_take_and_clear_on_reset():
    _fresh_journal_dir()
    with _Ctx() as c:
        win = c.win
        win.search_cargo_spin.setValue(12)
        win._region_offers = [SimpleNamespace(offer=_eco_offer())]
        check(win._route_offer_econ is None,
              "до взятия маршрута _route_offer_econ — None")

        win._tracker_take_from_row("region", 0)
        # АССЕРТ 1: захват при взятии маршрута.
        check(win._route_offer_econ is not None,
              "Q5: _route_offer_econ заполнен при взятии маршрута")
        check(win._route_offer_econ.get("profit_cr") == 12000
              and win._route_offer_econ.get("margin_pct") == 12.5
              and win._route_offer_econ.get("data_date") == "2026-12-28T00:00:00Z"
              and win._route_offer_econ.get("source") == "dump",
              "Q5: economics-поля оффера захвачены дословно")
        # K-C (план 06 §1): data_age_h захвачен и доезжает до снимка.
        check(win._route_offer_econ.get("data_age_h") == 5.0,
              "K-C: Q5-захват содержит data_age_h оффера")
        snap = win._build_overlay_snapshot()
        check(snap.plan_profit_cr == 12000 and snap.plan_margin_pct == 12.5
              and snap.route_active,
              "снимок: B3-план из захвата + route_active")
        check(snap.econ_age_flag == "fresh" and snap.econ_data_age_h == 5.0,
              "K-C: снимок несёт econ_age_flag/econ_data_age_h оффера")

        win._tracker_reset_clicked()
        # АССЕРТ 2: очистка при сбросе маршрута.
        check(win._route_offer_econ is None,
              "Q5: _route_offer_econ очищен при сбросе маршрута")
        snap2 = win._build_overlay_snapshot()
        check(snap2.plan_profit_cr is None and not snap2.route_active,
              "снимок после сброса: B3 молчит о марже, маршрут не активен")
        # Персист формата этапа 03 не тронут: active_route сброшен штатно.
        check(getattr(win._settings, "active_route", None) is None,
              "сброс маршрута сохранил контракт active_route (этап 03)")


def test_q5_capture_defensive_without_econ_fields():
    """Duck-typed оффер БЕЗ economics-полей (образец test_tracker_ui):
    getattr-дефолты — взятие не падает, B3 молчит о марже."""
    _fresh_journal_dir()
    with _Ctx() as c:
        win = c.win
        offer = SimpleNamespace(
            symbol="Lepidolite", commodity_name="Лепидолит",
            buy_station_name="Hausdorff Holdings", buy_system_name="HIP 97950",
            buy_station_id=111, sell_station_name="X Station",
            sell_system_name="Alpha Centauri", sell_station_id=222)
        win.search_cargo_spin.setValue(12)
        win._region_offers = [SimpleNamespace(offer=offer)]
        win._tracker_take_from_row("region", 0)
        check(win._route_tracker is not None,
              "маршрут взят и без economics-полей оффера")
        snap = win._build_overlay_snapshot()
        check(snap.plan_profit_cr is None,
              "B3 без захвата: плановая маржа — None (честное молчание)")
        check(snap.route_active and snap.bought_t == 0.0,
              "страховка B3: трекер-факты в снимке есть всегда")


# =========================================================================
# 6b. План 06 N-7/N-8: первый показ — высота по контенту; пуш после «взять»
# =========================================================================

def test_first_show_height_matches_content_not_stale():
    """N-7 (план 06 §2): пуш снимка В КЭШ до show_overlay() — первый показ
    рендерит актуальные данные и честную высоту по контенту (дефект: показ
    без данных -> устаревшая высота, push после show не делает adjustSize);
    adjustSize+clamp выполняет уже ВИДИМЫЙ оверлей (§10.2)."""
    _fresh_journal_dir()
    with _Ctx() as c:
        win = c.win
        # Эталон: оверлей БЕЗ данных — высота первого показа «пустого» окна.
        win.show_overlay()
        ov_empty = win._overlay
        for _ in range(5):
            QAPP.processEvents()
        h_empty = ov_empty.height()
        win.hide_overlay()

        win.search_cargo_spin.setValue(12)
        win._region_offers = [SimpleNamespace(offer=_eco_offer())]
        win._tracker_take_from_row("region", 0)     # маршрут + Q5-захват
        # Спай show_overlay оверлея: снимок ДОЛЖЕН быть уже в кэше.
        seen = {}
        orig_show = ov_empty.show_overlay

        def _spy_show():
            seen["snap_at_show"] = ov_empty._snapshot
            return orig_show()

        ov_empty.show_overlay = _spy_show
        win.show_overlay()                          # ПЕРВЫЙ показ с данными
        for _ in range(5):
            QAPP.processEvents()
        ov = win._overlay
        check(ov is ov_empty and ov.isVisible(),
              "оверлей видим после первого показа")
        snap_at_show = seen.get("snap_at_show")
        check(snap_at_show is not None
              and snap_at_show.route_active
              and snap_at_show.plan_profit_cr == 12000,
              "N-7: пуш снимка В КЭШ ДО show_overlay() (на момент show "
              "кэш уже содержит маршрут и B3-план)")
        check(ov._title_label.text() == "Маршрут",
              "N-7: первый показ отрендерил контент (B0), не пустой окна")
        hint_h = ov.sizeHint().height()
        check(ov.height() == hint_h,
              "N-7: высота после первого показа == sizeHint по контенту "
              "(%d == %d) — adjustSize на видимом окне" % (ov.height(), hint_h))
        check(ov.height() > h_empty,
              "N-7: высота с контентом %d больше пустого первого показа %d"
              % (ov.height(), h_empty))
        win.hide_overlay()
        ov.deleteLater()


def test_take_row_pushes_snapshot_immediately():
    """N-8 (план 06 §2): успех _tracker_take_from_row пушит снимок НЕМЕДЛЕННО
    (без ожидания _poll_journal_location / тика журнала до 15 с)."""
    _fresh_journal_dir()
    with _Ctx() as c:
        win = c.win
        win.show_overlay()                 # реальный показ (offscreen)
        ov = win._overlay
        pushed = []
        orig = ov.refresh_from_snapshot

        def _spy(snap):
            pushed.append(snap)
            return orig(snap)

        ov.refresh_from_snapshot = _spy
        polls = []
        orig_poll = win._poll_journal_location
        win._poll_journal_location = lambda: polls.append(1)
        win.search_cargo_spin.setValue(12)
        win._region_offers = [SimpleNamespace(offer=_eco_offer())]
        n_before = len(pushed)
        win._tracker_take_from_row("region", 0)
        check(polls == [],
              "N-8: пуш НЕ ждёт _poll_journal_location")
        fresh = [s for s in pushed[n_before:] if s is not None]
        check(bool(fresh),
              "N-8: «взять строку» запушило снимок сразу (%d пушей)"
              % len(fresh))
        check(any(s.plan_profit_cr == 12000 for s in fresh),
              "N-8: свежий снимок с plan_profit_cr=12000 НЕМЕДЛЕННО")
        check(all(s.econ_age_flag == "fresh" and s.econ_data_age_h == 5.0
                  for s in fresh if s.route_active),
              "N-8: в свежем снимке K-C-поля оффера")
        win.hide_overlay()
        win._poll_journal_location = orig_poll
        ov.deleteLater()


# =========================================================================
# 7. U1 (§4.3): обычное закрытие скрывает оверлей; трей-ветка не трогает
# =========================================================================

def test_u1_normal_close_hides_overlay_tray_branch_does_not():
    with _Ctx() as c:
        win = c.win
        ov = win._ensure_overlay()
        win.show_overlay()
        check(ov.isVisible(), "оверлей видим до закрытия")
        calls = []
        orig_hide = ov.hide_overlay

        def spy_hide():
            calls.append(1)
            orig_hide()

        ov.hide_overlay = spy_hide
        wm = c.wm
        orig_tray = wm.QSystemTrayIcon.isSystemTrayAvailable
        try:
            # Ветка ОБЫЧНОГО закрытия (close_to_tray=False): оверлей скрыт.
            win._settings.close_to_tray = False
            ev = QCloseEvent()
            win.closeEvent(ev)
            check(ev.isAccepted(), "обычное закрытие: событие принято")
            check(calls == [1], "U1: hide_overlay оверлея вызван при закрытии")
            check(not ov.isVisible(), "U1: оверлей скрыт после закрытия окна")

            # Ветка сворачивания в трей: оверлей НЕ трогается (§4.3).
            win.show()
            win.show_overlay()
            check(ov.isVisible(), "оверлей снова видим")
            calls.clear()
            wm.QSystemTrayIcon.isSystemTrayAvailable = \
                staticmethod(lambda: True)
            win._settings.close_to_tray = True
            ev2 = QCloseEvent()
            win.closeEvent(ev2)
            check(not ev2.isAccepted(), "трей-ветка: событие проигнорировано")
            check(calls == [], "трей-ветка: оверлей НЕ тронут")
            check(ov.isVisible(), "трей-ветка: оверлей остаётся видимым")
            win.hide()
        finally:
            wm.QSystemTrayIcon.isSystemTrayAvailable = orig_tray
        ov.deleteLater()


def test_about_to_quit_stops_overlay_timers():
    """aboutToQuit — остановка таймера оверлея БЕЗ close/hide (§4.1/§15.3):
    окно не скрывается и не закрывается, repaint-таймер остановлен."""
    with _Ctx() as c:
        win = c.win
        win.show_overlay()
        ov = win._overlay
        check(ov._repaint_timer.isActive(), "repaint-таймер запущен при показе")
        win._stop_timers_on_quit()
        check(not ov._repaint_timer.isActive(),
              "aboutToQuit: repaint-таймер оверлея остановлен")
        check(ov.isVisible(), "aboutToQuit: оверлей НЕ скрывается и не "
                              "закрывается (процесс уничтожит окна сам)")
        win.hide_overlay()
        ov.deleteLater()


# =========================================================================
# 8. Тема «Помощи»: реальные строки UI (§13/§15.3)
# =========================================================================

def test_help_topic_contains_real_ui_strings():
    with _Ctx() as c:
        win = c.win
        topic = next((t for t in win._help_topics
                      if t[0].startswith("35.")), None)
        check(topic is not None, "тема «35. Оверлей поверх игры …» есть")
        title, text = topic

        tray_src = (ROOT / "app" / "tray.py").read_text(encoding="utf-8")
        window_src = (ROOT / "app" / "window.py").read_text(encoding="utf-8")
        from app.overlay_window import CLOSE_BTN_TOOLTIP, HINT_CLICK_THROUGH

        # Пункты трея — строки идентичны реальным tray.py.
        check('"Показать оверлей"' in tray_src
              and '"Скрыть оверлей"' in tray_src,
              "трей: реальные строки пунктов «Показать/Скрыть оверлей»")
        check("Показать оверлей" in text and "Скрыть оверлей" in text,
              "«Помощь»: пункты трея названы идентично tray.py")
        check('"Выход"' in tray_src and "«Выход»" in text,
              "«Помощь»: пункт трея «Выход» идентичен tray.py")

        # Чекбоксы/группа «Настроек» — идентичны реальному UI окна.
        chk_label = win.set_overlay_enabled_chk.text()
        ct_label = win.set_overlay_click_through_chk.text()
        check(chk_label == "Показывать оверлей поверх игры"
              and chk_label in text,
              "«Помощь»: чекбокс «%s» назван идентично UI" % chk_label)
        check(ct_label == "Пропускать клики мыши сквозь оверлей"
              and ct_label in text,
              "«Помощь»: чекбокс «%s» назван идентично UI" % ct_label)
        check('QGroupBox("Оверлей поверх игры")' in window_src
              and "Оверлей поверх игры" in text,
              "«Помощь»: группа «Оверлей поверх игры» идентична UI")

        # Кнопка оверлея и подпись click-through — строки модуля оверлея.
        check(CLOSE_BTN_TOOLTIP in text,
              "«Помощь»: тултип кнопки «×» идентичен CLOSE_BTN_TOOLTIP")
        check(HINT_CLICK_THROUGH in text,
              "«Помощь»: подпись «%s» идентична HINT_CLICK_THROUGH"
              % HINT_CLICK_THROUGH)

        # Честное ограничение режима окна игры (§13.2 дословно — ключевые
        # формулировки вердикта).
        for frag in ("Почему оверлей может быть не виден поверх игры",
                     "Options → Graphics → Display",
                     "Borderless", "Windowed", "Fullscreen",
                     "Desktop Window Manager",
                     "запрещено правилами игры"):
            check(frag in text, "«Помощь» §13.2: содержит «%s»" % frag)

        # Как включить/выключить — все способы по факту реализации; честный
        # возраст локальных данных.
        for frag in ("КАК ВКЛЮЧИТЬ", "КАК ВЫКЛЮЧИТЬ", "чистый старт",
                     "ЛОКАЛЬНЫЕ", "данные могут быть устарели",
                     "снимок Status.json"):
            check(frag in text, "«Помощь»: содержит «%s»" % frag)

        # N-1 (план 06 §2): способ 4 — честная формулировка при
        # close_to_tray=True (крестик НЕ завершает программу по умолчанию).
        check("«Выход» в меню трея — программа завершается полностью" in text,
              "N-1: способ 4 — «Выход» в трея завершает программу полностью")
        check("Сворачивать в трей при закрытии" in text
              and "в «Программе»" in text,
              "N-1: оговорка про «Сворачивать в трей при закрытии» в "
              "«Программе»")
        check("закрытие главного окна — программа завершается" not in text,
              "N-1: утверждение «закрытие главного окна — программа "
              "завершается» ОТСУТСТВУЕТ")
        check("оверлей останется виден" in text
              and "способами 1–3" in text,
              "N-1: оверлей останется виден — скрывать способами 1–3")
        # Реальный элемент UI назван точно (сверка с виджетом окна).
        tray_chk = win.set_close_to_tray_chk.text()
        check(tray_chk.startswith("Сворачивать в трей при закрытии"),
              "N-1: чекбокс трея существует: %r" % tray_chk)
        # N-2: цитата без просклоненного «Настройках».
        check("в «Настройках»" not in text,
              "N-2: подстрока «в «Настройках»» отсутствует")
        check("на вкладке «Настройки»" in text,
              "N-2: отсылка «на вкладке «Настройки»»")
        # N-3: «скрыто» — дословно вердикта §13.2.
        check("может быть скрыто" in text,
              "N-3: «может быть скрыто» присутствует")
        check("может быть скрыт." not in text,
              "N-3: «может быть скрыт.» отсутствует")

        # P4 (EXEC-P4, ГЧ 9): тема 35 дополнена строкой «следующая цель» —
        # лексики из РЕАЛЬНЫХ строк UI (единый источник GOAL_UNMATCHED_HINT
        # route_tracker), названия чекбоксов идентичны UI (G7).
        from app.overlay_window import GOAL_UNMATCHED_LINE
        route_chk_label = win.set_overlay_show_route_chk.text()
        check(route_chk_label == "Показывать на оверлее маршрут и план"
              and route_chk_label in text,
              "P4: чекбокс «%s» назван идентично UI" % route_chk_label)
        check(GOAL_UNMATCHED_LINE in text,
              "P4: формулировка «не засчитан» идентична строке цели оверлея")
        check("Дальше: " in text, "P4: префикс «Дальше: » есть в теме")
        check("Дальше" in win.set_overlay_show_route_chk.toolTip(),
              "P4: тултип чекбокса маршрутного блока упоминает «Дальше»")

        # Тема доступна в оглавлении через фильтр (не вне карты).
        win.help_filter_edit.setText("оверлей")
        titles = [win.help_list.item(i).text()
                  for i in range(win.help_list.count())]
        check(any(t.startswith("35.") for t in titles),
              "тема 35 видна в оглавлении «Помощи» (фильтр «оверлей»): %s"
              % titles)
        win.help_filter_edit.setText("")


# =========================================================================
# 9. Виджеты группы «Оверлей поверх игры» и прокручиваемая страница
# =========================================================================

def test_overlay_settings_widgets():
    with _Ctx() as c:
        win = c.win
        # Прозрачность: QSpinBox 0-25, singleStep 5, суффикс « %» (§9.1).
        spin = win.set_overlay_transparency_spin
        check(spin.minimum() == 0 and spin.maximum() == 25
              and spin.singleStep() == 5 and spin.suffix() == " %",
              "прозрачность: диапазон 0-25, шаг 5, суффикс « %%»")
        check(spin.value() == 0, "прозрачность: дефолт 0")
        # Шрифт: 80-150 (§10.2), тултип обязателен.
        fs = win.set_overlay_font_spin
        check(fs.minimum() == 80 and fs.maximum() == 150,
              "шрифт оверлея: диапазон 80-150")
        check("80–99 %" in fs.toolTip() and "отступы" in fs.toolTip(),
              "шрифт оверлея: тултип про 80–99 % (только отступы)")
        # N-5 (план 06 §2): полфразы про увеличение шрифта.
        check("100–150 %" in fs.toolTip()
              and "увеличивает шрифт" in fs.toolTip(),
              "N-5: тултип шрифта содержит «100–150 % увеличивает шрифт»")
        check(fs.value() == 100, "шрифт оверлея: дефолт 100")
        # N-5: плейсхолдер «<уровень>» заменён живой формулировкой AGE_LABELS.
        age_tip = win.set_overlay_show_age_chk.toolTip()
        check("<уровень>" not in age_tip,
              "N-5: плейсхолдер «<уровень>» отсутствует")
        check("свежие / возможно устарело / устарели" in age_tip,
              "N-5: живая формулировка уровней возраста: %s" % age_tip)
        # Блоки B0-B7: дефолты (§5, binding ГЧ 1).
        check(win.set_overlay_show_route_chk.isChecked(),
              "блок «маршрут и план» — по умолчанию ВКЛ")
        check(win.set_overlay_show_status_chk.isChecked(),
              "блок «статус и позиция» — по умолчанию ВКЛ")
        check(not win.set_overlay_show_cargo_chk.isChecked(),
              "блок «трюм» — по умолчанию ВЫКЛ (ГЧ 1)")
        check(not win.set_overlay_show_age_chk.isChecked(),
              "блок «возраст цен» — по умолчанию ВЫКЛ (ГЧ 1)")
        # Click-through disabled при выключенном оверлее (§5/§12.1).
        check(not win.set_overlay_click_through_chk.isEnabled(),
              "click-through: disabled при overlay_enabled=False")
        check("трее" in win.set_overlay_click_through_chk.toolTip(),
              "click-through: тултип §12.2 (путь возврата — трей/галочка)")
        # Тултип чекбокса оверлея — текст §13.1 (режимы экрана игры).
        tip = win.set_overlay_enabled_chk.toolTip()
        check("Borderless" in tip and "Windowed" in tip
              and "Options → Graphics → Display" in tip,
              "тултип чекбокса оверлея — режимы экрана (§13.1)")

        # Группа ВНУТРИ прокручиваемой страницы: высота окна не раздувается
        # (структурная гарантия — QScrollArea в цепочке родителей).
        w = win.set_overlay_enabled_chk
        scroll_found = False
        while w is not None:
            if isinstance(w, QScrollArea):
                scroll_found = True
                break
            w = w.parentWidget()
        check(scroll_found,
              "группа «Оверлей поверх игры» внутри QScrollArea вкладки "
              "«Настройки» (высота окна не раздувается)")


def test_overlay_view_controls_apply_and_save():
    """Переключатели блоков/спинбоксы: запись в настройки + применение к
    созданному оверлею (скрытому — тихое обновление, без show)."""
    with _Ctx() as c:
        win = c.win
        ov = win._ensure_overlay()
        win.set_overlay_show_cargo_chk.setChecked(True)
        check(win._settings.overlay_show_cargo is True,
              "блок «трюм»: запись в настройки")
        check(ov._show_cargo is True,
              "блок «трюм»: применён к оверлею (apply_settings)")
        check(not ov.isVisible(), "применение настроек НЕ показывает оверлей")
        win.set_overlay_transparency_spin.setValue(15)
        check(win._settings.overlay_transparency_pct == 15,
              "прозрачность: запись в настройки")
        check(ov._transp_pct == 15, "прозрачность: применена к оверлею")
        win.set_overlay_font_spin.setValue(120)
        check(win._settings.overlay_font_scale_pct == 120,
              "шрифт: запись в настройки")
        check(len(c.saved) >= 3, "каждое изменение сохраняет настройки")
        # Click-through: только атрибут, без пересоздания окна.
        win.set_overlay_click_through_chk.setEnabled(True)
        win.set_overlay_click_through_chk.setChecked(True)
        check(win._settings.overlay_click_through is True,
              "click-through: запись в настройки")
        check(ov.testAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents),
              "click-through: WA_TransparentForMouseEvents выставлен")
        ov.deleteLater()


# =========================================================================
# 10. P4 «следующая цель» (EXEC-P4): G1/G2b/G3/G5 рантайм + билдер
# =========================================================================

def test_g1_clean_start_with_restored_route():
    """G1: persisted overlay_enabled=True + валидный active_route -> после
    конструктора: оверлей НЕ создан, рантайм-копия False, settings НЕ
    перезаписан, трекер восстановлен (критичная связка EXEC-P4 ГЧ 8)."""
    from app.settings import default_settings
    s = default_settings()
    s.overlay_enabled = True
    s.active_route = _route_state()
    _journal_with_route_date()
    with _Ctx() as c:
        win = c._make_window(settings=s)
        try:
            check(win._overlay is None,
                  "G1: оверлей при старте НЕ создан (ленивое включение "
                  "даже с восстановленным маршрутом)")
            check(s.overlay_enabled is False,
                  "G1: рантайм-копия overlay_enabled сброшена в False "
                  "(«чистый старт»)")
            check(c.saved == [],
                  "G1: settings.json при старте НЕ перезаписан "
                  "(save_settings не вызывался)")
            check(win._route_tracker is not None,
                  "G1: трекер восстановлен (журнал >= started_ts)")
        finally:
            win.close()


def test_g2_runtime_enable_creates_visible_overlay():
    """G2b (рантайм): явное включение обработчиком-инициатором создаёт
    единственный оверлей и показывает его; выключение скрывает (активация
    только существующими путями — чекбокс/трей; статическая часть G2a —
    test_overlay_next_goal.py)."""
    with _Ctx() as c:
        win = c.win
        check(win._overlay is None,
              "G2: до включения оверлей не создан")
        win._toggle_overlay_enabled(True)
        check(win._overlay is not None and win._overlay.isVisible(),
              "G2: явное включение -> оверлей создан и видим")
        check(win._settings.overlay_enabled is True,
              "G2: обработчик записал overlay_enabled=True")
        win._toggle_overlay_enabled(False)
        check(not win._overlay.isVisible(),
              "G2: явное выключение -> оверлей скрыт")
        win._overlay.deleteLater()


def test_g3_hide_stops_repaint_timer_and_push_noop():
    """G3 (рантайм): после hide_overlay repaint-таймер остановлен; пуш
    снимка при скрытом оверлее — no-op (новых таймеров P4 не добавил —
    статическая часть в test_overlay_next_goal.py)."""
    with _Ctx() as c:
        win = c.win
        win._toggle_overlay_enabled(True)
        ov = win._overlay
        check(ov._repaint_timer.isActive(),
              "G3: repaint-таймер активен при видимом оверлее")
        win.hide_overlay()
        check(not ov._repaint_timer.isActive(),
              "G3: hide_overlay остановил repaint-таймер")
        pushed = []
        ov.refresh_from_snapshot = lambda snap: pushed.append(snap)
        win._push_overlay_snapshot()
        check(pushed == [], "G3: пуш no-op при isVisible=False")
        ov.deleteLater()


def test_g5_overlay_not_built_when_disabled():
    """G5: overlay_enabled=False (даже с active_route) — оверлей НЕ
    создан, пуш no-op (регресс ленивого _ensure_overlay)."""
    from app.settings import default_settings
    s = default_settings()
    s.overlay_enabled = False
    s.active_route = _route_state()
    _journal_with_route_date()
    with _Ctx() as c:
        win = c._make_window(settings=s)
        try:
            check(win._overlay is None,
                  "G5: оверлей не создан при overlay_enabled=False")
            check(win._route_tracker is not None,
                  "G5: трекер восстановлен независимо от оверлея")
            win._push_overlay_snapshot()   # не должен создавать и бросать
            check(win._overlay is None,
                  "G5: пуш no-op и оверлей не создан")
        finally:
            win.close()


def test_p4_builder_fills_goal_fields_and_distance():
    """P4 билдер: _build_overlay_snapshot заполняет goal-поля из
    route_tracker.next_goal; дистанция/оценка прыжков — только при
    координатах обеих систем (кэш _system_xyz: один вызов get_systems());
    координат нет — сегмент опущен (честная деградация, план P4 §2.4)."""
    from app.data_layer import SystemInfo
    from app.route_tracker import RouteTracker
    with _Ctx() as c:
        win = c.win
        tr = RouteTracker(_route_state(step=2, bought_t=5.0))
        tr.position = {"system": "HIP 97950", "station": None,
                       "docked": False, "market_id": None}
        win._route_tracker = tr
        snap = win._build_overlay_snapshot()
        check(snap.goal_phase == "sell_travel" and snap.goal_action == "продать",
              "билдер: фаза sell_travel")
        check(snap.goal_remaining_t == 5.0
              and snap.goal_station == "Chamberlain's Rest",
              "билдер: остаток 5 т, целевая станция")
        check(snap.goal_distance_ly is None and snap.goal_jumps_est is None,
              "билдер: координат нет — дистанция опущена (None)")
        # Стаб DataLayer с координатами: HIP 97950 (0,0,0) ->
        # Alpha Centauri (3,4,0) = 5.0 ly; jump_range_ly дефолт 15 ->
        # прыжков = ceil(5/15) = 1.
        win._data = _CoordsDataLayer([
            SystemInfo(id64=1, name="HIP 97950", x=0.0, y=0.0, z=0.0,
                       security="Low Security", data_date="2026-12-29",
                       source="test", verified_at="2026-12-29"),
            SystemInfo(id64=2, name="Alpha Centauri", x=3.0, y=4.0, z=0.0,
                       security="Low Security", data_date="2026-12-29",
                       source="test", verified_at="2026-12-29"),
        ])
        win._system_xyz_cache = None
        snap2 = win._build_overlay_snapshot()
        check(snap2.goal_distance_ly == 5.0,
              "билдер: дистанция 5.0 ly (координаты обеих систем), got %r"
              % snap2.goal_distance_ly)
        check(snap2.goal_jumps_est == 1,
              "билдер: оценка прыжков ceil(5/15)=1, got %r"
              % snap2.goal_jumps_est)
        # at_target (стыковка на целевой станции) — дистанция НЕ нужна:
        # статус позиции уже несут сегменты строки цели.
        tr.position = {"system": "Alpha Centauri",
                       "station": "Chamberlain's Rest", "docked": True,
                       "market_id": 222}
        snap3 = win._build_overlay_snapshot()
        check(snap3.goal_phase == "sell_docked"
              and snap3.goal_at_target is True
              and snap3.goal_distance_ly is None,
              "билдер: at_target — дистанция не вычисляется")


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