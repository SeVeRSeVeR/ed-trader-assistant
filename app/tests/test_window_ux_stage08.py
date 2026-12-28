# -*- coding: utf-8 -*-
"""Этап 08 (UX-консенсус, ночь 2026-12-28): приёмочные проверки правок
пакетов 1-6 в app/window.py (+ fit_cost/fit_export для T9).

Гейты-наборы (контраст/геометрия/region_chains/sweep) гоняются отдельно
скриптами в _scratch/; здесь — синхронные юнит-проверки поведения.
Запуск: python app/tests/test_window_ux_stage08.py (из корня проекта).
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _contrast(fg_hex: str, bg_hex: str) -> float:
    """WCAG 2.x ratio (stdlib, как _scratch/night28_ux2_contrast.py)."""
    def _lin(c):
        c /= 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    def _lum(h):
        h = h.lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
        return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)

    l1, l2 = _lum(fg_hex), _lum(bg_hex)
    if l1 < l2:
        l1, l2 = l2, l1
    return (l1 + 0.05) / (l2 + 0.05)


def test_role_colors_palette():
    """Пакет 1 (U2-1..U2-10, арбитраж 8): fg всех ролей >= 4.5 на Window и
    Base обеих тем; cell-пары >= 4.5; API AGE_COLORS/accent не сломан."""
    from app.window import _role_colors, AGE_COLORS, _accent_style
    backgrounds = {"dark": ("#26282b", "#232528"),
                   "light": ("#f0f0f0", "#ffffff")}
    for role in ("success", "warn", "error", "accent", "muted", "unknown"):
        for theme, (win_bg, base_bg) in backgrounds.items():
            fg = _role_colors(role, dark=(theme == "dark"))[0]
            r_win = _contrast(fg, win_bg)
            r_base = _contrast(fg, base_bg)
            check(r_win >= 4.5 and r_base >= 4.5,
                  "%s/%s: fg %s на Window %.2f / Base %.2f >= 4.5"
                  % (role, theme, fg, r_win, r_base))
    for role in ("success", "warn", "error"):
        for theme, (_w, base_bg) in backgrounds.items():
            _fg, cb, cf = _role_colors(role, dark=(theme == "dark"))
            r = _contrast(cf, cb)
            check(r >= 4.5, "%s/%s: cell-пара %s/%s = %.2f >= 4.5"
                  % (role, theme, cb, cf, r))
    # AGE_COLORS API и значения не тронуты (арбитраж 8)
    check(AGE_COLORS["fresh"] in ("#4caf50", "#1b5e20")
          and AGE_COLORS["unknown"] in ("#9aa7b1", "#4b5560"),
          "AGE_COLORS работает (текущая тема)")
    check("#9cc5ff" in _accent_style() or "#1d4ed8" in _accent_style(),
          "_accent_style не сломан (тесты R73-2/test_ui_equipment)")


def test_sync_status_color_roles():
    """Пакет 1 (U2-1/U2-10): _sync_status_color — theme-aware; неизвестный
    статус — muted (был #607080, 3.02 dark)."""
    from app.window import _sync_status_color, _role_colors
    check(_sync_status_color("ok") == _role_colors("success")[0],
          "ok -> success fg")
    check(_sync_status_color("partial") == _role_colors("warn")[0],
          "partial -> warn fg")
    check(_sync_status_color("error") == _role_colors("error")[0],
          "error -> error fg")
    check(_sync_status_color("нет данных") == _role_colors("muted")[0],
          "неизвестный статус -> muted")


def test_stations_prep_phrase_t2():
    """Пакет 4 (T2/U3-2): предложный падеж после «на»."""
    from app.window import stations_prep_phrase
    check(stations_prep_phrase(161) == "161 станции",
          "161 -> «161 станции»: %s" % stations_prep_phrase(161))
    check(stations_prep_phrase(21) == "21 станции", "21 -> «21 станции»")
    check(stations_prep_phrase(2) == "2 станциях", "2 -> «2 станциях»")
    check(stations_prep_phrase(5) == "5 станциях", "5 -> «5 станциях»")
    check(stations_prep_phrase(11) == "11 станциях", "11 -> «11 станциях»")


def test_plural_hops_t13():
    """Пакет 4 (T13/U4-7): «1 хоп / 2 хопа / 5 хопов» в деталях леги."""
    from types import SimpleNamespace
    from app.window import MainWindow
    leg = SimpleNamespace(step=1, system_name="Sol", station_name="Bush",
                          commodity_name="Gold", buy_price=100, sell_price=200,
                          volume_t=10, unit_margin_cr=100, profit_cr=1000,
                          distance_ly=4.4, hops=1, time_min=5.0,
                          data_age_h=2.0, age_flag="fresh", source="test",
                          note=None, contraband="ok")
    txt = MainWindow._chain_leg_details_text(leg, 1, "Sol", "Abraham")
    check("1 хоп, 4.4 ly" in txt, "hops=1 -> «1 хоп»: %s"
          % [l for l in txt.splitlines() if "перелёт" in l])
    leg.hops = 2
    txt = MainWindow._chain_leg_details_text(leg, 1, "Sol", "Abraham")
    check("2 хопа, 4.4 ly" in txt, "hops=2 -> «2 хопа»")
    leg.hops = 5
    txt = MainWindow._chain_leg_details_text(leg, 1, "Sol", "Abraham")
    check("5 хопов, 4.4 ly" in txt, "hops=5 -> «5 хопов»")


def test_plural_positions_t9():
    """Пакет 4 (T9/U3-9): plural_positions в fit_cost (1/2/5)."""
    from app.fit_cost import plural_positions
    check(plural_positions(1) == "1 позиция", "1 позиция")
    check(plural_positions(2) == "2 позиции", "2 позиции")
    check(plural_positions(5) == "5 позиций", "5 позиций")
    check(plural_positions(11) == "11 позиций", "11 позиций")


def test_commodity_mark_u57():
    """Пакет 3 (U5-7): маркер аномальной маржи — текстовый «[!]», не «⚠»."""
    from app.window import _commodity_cell
    cell = _commodity_cell("Gold", "Металлы", 310.0, symbol="gold")
    check(cell.startswith("[!] "), "метка «[!] »: %s" % cell)
    cell_ok = _commodity_cell("Gold", "Металлы", 25.0, symbol="gold")
    check(not cell_ok.startswith("["), "обычная маржа без метки: %s" % cell_ok)


def test_help_sections_p6():
    """Пакет 6 (U4-5): секционные нереализуемые items; фильтр и очистка."""
    from app.settings import default_settings
    from app.window import MainWindow
    from PySide6.QtWidgets import QListWidgetItem
    from PySide6.QtCore import Qt
    from test_ui_smoke import FakeDataLayer
    win = MainWindow(FakeDataLayer(), default_settings(), None)
    try:
        win._filter_help_topics("")
        items = [win.help_list.item(i) for i in range(win.help_list.count())]
        sections = [it for it in items
                    if it.flags() == Qt.ItemFlag.NoItemFlags]
        topics = [it for it in items if it.flags() != Qt.ItemFlag.NoItemFlags]
        check(len(sections) >= 5, "секций >= 5: %d" % len(sections))
        check(len(topics) == len(win._help_topics),
              "все %d тем в списке" % len(win._help_topics))
        check(all(it.data(Qt.ItemDataRole.UserRole) is None
                  for it in sections),
              "у секций нет UserRole (не путаются с темами)")
        win._filter_help_topics("трюм")
        n_filtered = win.help_list.count()
        check(0 < n_filtered < len(items),
              "фильтр сужает список: %d < %d" % (n_filtered, len(items)))
        win._filter_help_topics("")
        check(win.help_list.count() == len(items),
              "очистка возвращает полный список")
    finally:
        win.close()


def test_fit_page_scrollarea_u51():
    """Пакет 3 (U5-1): страница фита в QScrollArea; кнопки ряда sr3 —
    минимум 24 px и фиксированная вертикальная политика."""
    from app.settings import default_settings
    from app.window import MainWindow
    from PySide6.QtWidgets import QScrollArea, QSizePolicy
    from test_ui_smoke import FakeDataLayer
    win = MainWindow(FakeDataLayer(), default_settings(), None)
    try:
        scrolls = win.fit_tab.findChildren(QScrollArea)
        check(len(scrolls) >= 1, "на странице фита есть QScrollArea")
        for name in ("ft_db_plan_btn", "ft_sync_plan_btn", "ft_plan_text_btn",
                     "ft_copy_plan_btn", "ft_route_btn", "ft_export_plan_btn"):
            btn = getattr(win, name)
            check(btn.minimumHeight() >= 24,
                  "%s: minimumHeight %d >= 24" % (name, btn.minimumHeight()))
            check(btn.sizePolicy().verticalPolicy() == QSizePolicy.Policy.Fixed,
                  "%s: вертикальная политика Fixed" % name)
    finally:
        win.close()


def test_anchor_mirroring_u41():
    """Пакет 5 (U4-1, арбитраж 1): двунаправленное зеркалирование галочки и
    радиуса только от пользовательских действий."""
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    win = MainWindow(FakeDataLayer(), default_settings(), None)
    try:
        # поиск -> синк
        win.region_only_anchor_chk.setChecked(True)
        check(win.sync_region_only_anchor_chk.isChecked(),
              "галочка поиска зеркалится на синк")
        check(not win.sync_region_radius_spin.isEnabled(),
              "радиус синка disabled (зеркало)")
        # синк -> поиск
        win.sync_region_only_anchor_chk.setChecked(False)
        check(not win.region_only_anchor_chk.isChecked(),
              "галочка синка зеркалится на поиск")
        check(win.region_radius_spin.isEnabled(),
              "радиус поиска снова enabled")
        # радиус
        win.region_radius_spin.setValue(17)
        check(win.sync_region_radius_spin.value() == 17,
              "радиус поиска -> синк")
        win.sync_region_radius_spin.setValue(9)
        check(win.region_radius_spin.value() == 9,
              "радиус синка -> поиск")
    finally:
        win.close()


def test_strict_filters_persist_u42():
    """Пакет 5 (U4-2, арбитраж 2): персист строгих галочек, строка активных
    фильтров, «Сбросить фильтры»."""
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    settings = default_settings()
    win = MainWindow(FakeDataLayer(), settings, None)
    try:
        check(settings.strict_stock is True and settings.strict_demand is False,
              "дефолты strict_stock=True/strict_demand=False (settings.py)")
        check("только в наличии" in win.active_filters_label.text()
              and not win.active_filters_label.isHidden(),
              "строка активных фильтров при stock=True: %s"
              % win.active_filters_label.text())
        win.strict_demand_chk.setChecked(True)
        check(settings.strict_demand is True,
              "toggled пишет strict_demand в настройки")
        check("строгий спрос" in win.active_filters_label.text(),
              "строка перечисляет обе галочки")
        win._reset_strict_filters()
        check(not win.strict_stock_chk.isChecked()
              and not win.strict_demand_chk.isChecked(),
              "«Сбросить фильтры» снимает обе галочки")
        check(settings.strict_stock is False and settings.strict_demand
              is False, "сброс записан в настройки")
        check(win.active_filters_label.text() == ""
              and win.active_filters_label.isHidden(),
              "строка пуста и скрыта, когда обе выключены")
        # восстановление из настроек
        settings.strict_stock = True
        win._load_filters()
        check(win.strict_stock_chk.isChecked(),
              "_load_filters восстанавливает strict_stock из настроек")
    finally:
        win.close()


def test_copy_route_balloon_u43():
    """Пакет 5 (U4-3): _copy_route_text — буфер + region_tray_message."""
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    win = MainWindow(FakeDataLayer(), default_settings(), None)
    got = []
    win.region_tray_message.connect(lambda title, text: got.append((title, text)))
    try:
        win._copy_route_text("тест маршрута", "Маршрут скопирован в буфер обмена.")
        check(got and got[0][0] == "Скопировано",
              "баллун отправлен: %s" % (got,))
        from PySide6.QtWidgets import QApplication
        check(QApplication.clipboard().text() == "тест маршрута",
              "текст в буфере обмена")
    finally:
        win.close()


def test_sync_wording_u46():
    """Пакет 5 (U4-6): строка возраста — «цены региона ещё не загружались»
    (несопоставимо с «кэш систем: готово» в таблице)."""
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    win = MainWindow(FakeDataLayer(), default_settings(), None)
    try:
        win.region_anchor_combo.setCurrentText("Система нет suchой")
        win._update_sync_region_age_line()
        txt = win.economy_age_label.text()
        check("ещё не синхронизирован" not in txt,
              "старая формулировка убрана: %s" % txt)
        check("цены региона" in txt or "не загружались" in txt,
              "новая формулировка про ЦЕНЫ региона: %s" % txt)
    finally:
        win.close()


def test_primary_buttons_u55():
    """Пакет 2 (U5-5, арбитраж 7): primary-кнопки экранов имеют objectName
    и акцентный стиль; на вкладке цепочек primary-кнопки нет (её нет в UI)."""
    from app.settings import default_settings
    from app.window import MainWindow, _primary_btn_style, _role_colors
    from test_ui_smoke import FakeDataLayer
    win = MainWindow(FakeDataLayer(), default_settings(), None)
    try:
        expect = {
            "search_btn": "primarySearchBtn",
            "region_search_btn": "primarySearchBtn",
            "sync_region_tab_btn": "primarySyncBtn",
            "eq_db_btn": "primaryEquipBtn",
            "ft_db_plan_btn": "primaryFitPlanBtn",
            "mining_search_btn": "primaryMiningBtn",
        }
        for attr, oname in expect.items():
            btn = getattr(win, attr)
            check(btn.objectName() == oname,
                  "%s objectName=%s" % (attr, btn.objectName()))
            check(btn.styleSheet() == _primary_btn_style(),
                  "%s — акцентный стиль" % attr)
        check(_primary_btn_style().find(_role_colors("accent")[0]) >= 0,
              "акцент из палитры, не новый hex")
    finally:
        win.close()


def test_qss_helpers_u54():
    """Пакет 2 (U5-4): хелперы _styled_text_edit/_dialog_close_btn задают
    objectName и единый stylesheet."""
    from app.window import _styled_text_edit, _dialog_close_btn
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    edit = _styled_text_edit(None, "testEdit")
    check(edit.objectName() == "testEdit", "objectName установлен")
    check("color: #e8e8e8" in edit.styleSheet(), "явный цвет текста (U2-5)")
    btn = _dialog_close_btn(None)
    check(btn.objectName() == "dialogCloseBtn", "objectName кнопки")
    check("border: 1px solid #565c63" in btn.styleSheet(),
          "единый stylesheet кнопки")


def test_text_renames_t_list():
    """Пакет 4: дословные замены T3/T6/T7/T8/T11/T12/T14/U4-4."""
    from app.settings import default_settings
    from app.window import MainWindow, MINING_MINERALS
    from test_ui_smoke import FakeDataLayer
    check(any("(LTD)" in label for label, _v in MINING_MINERALS),
          "T8: комбо минерала «(LTD)»")
    win = MainWindow(FakeDataLayer(), default_settings(), None)
    try:
        from PySide6.QtWidgets import QLabel
        labels = [l.text() for l in win.findChildren(QLabel)]
        check(any("Система-якорь:" in t for t in labels),
              "T3: лейбл «Система-якорь:» на «Где купить»")
        check(not any("Система-точка" in t for t in labels),
              "T3: «Система-точка» больше нет")
        check(win.eq_force_btn.text() == "Обновить принудительно",
              "T11: имя кнопки принудительного обновления")
        check(win.sync_region_only_anchor_chk.text()
              == "Синхронизировать только система-якорь",
              "U4-1: имя sync-чекбокса")
        check(win.set_quick_count_spin.toolTip().startswith(
                  "Сколько станций в быстром режиме"),
              "T14: порядок слов тултипа онлайн-проверки")
        # U4-4: «Режим экономики» в настройках; «Режим поиска» — только вкладка
        from PySide6.QtWidgets import QFormLayout
        found_econ = False
        for grp in win.settings_tab.findChildren(QFormLayout):
            for i in range(grp.rowCount()):
                lbl = grp.itemAt(i, QFormLayout.ItemRole.LabelRole)
                if lbl and lbl.widget() and lbl.widget().text() == "Режим экономики":
                    found_econ = True
        check(found_econ, "U4-4: строка «Режим экономики» в настройках")
    finally:
        win.close()


def main():
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print("ok: %s" % t.__name__)
        except AssertionError as exc:
            failed += 1
            print("FAIL %s: %s" % (t.__name__, exc))
    print("UX-STAGE08: %s (%d тестов, %d checks)"
          % ("PASS" if not failed else "FAIL", len(tests), CHECKS))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())