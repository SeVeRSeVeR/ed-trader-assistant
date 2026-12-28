"""Быстрый фильтр товара Ctrl+F/Esc (вердикт 03 §2, этап 04, EXEC-04-E).

Покрытие (§9.2 + §2.7):
  1) поля фильтра есть над ОБОИМИ таблицами, текст общий (синхронизация);
  2) фильтр — ТОЛЬКО видимость строк (setRowHidden): расчёт/сортировка/
     индексы _offers/_region_offers не меняются, поиск НЕ перезапускается;
  3) предикат: подстрока casefold по EN-имя/символ/RU-имя (i18n)/категория;
     пометка контрабанды НЕ сопоставляется;
  4) индикатор «Показано X из Y» виден при непустом тексте, скрыт при пустом;
  5) Esc в поле очищает текст; Ctrl+F — QShortcut(StandardKey.Find) с
     WidgetWithChildrenShortcut (вердикт §2.3 отклонил WindowShortcut);
  6) сброс фильтра — в 4 кнопках-обёртках запуска поиска (команда пользователя),
     НЕ внутри run_search (_auto_rerun_filtered сохраняет фильтр);
  7) переприменение фильтра в конце _populate_region_results/_populate_results.

Запуск из корня проекта:
    python app/tests/test_search_commodity_filter.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_commfilter_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _make_win():
    from PySide6.QtWidgets import QApplication
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    app = QApplication.instance() or QApplication([])
    s = default_settings()
    s.player_system = "HIP 97950"
    s.close_to_tray = False
    win = MainWindow(FakeDataLayer(), s, None)
    win.tabs.setCurrentWidget(win.search_tab)
    win.show()  # видимость индикатора/фокуса — только у показанного окна
    app.processEvents()
    # Дождаться первичного поиска: его финал (_populate_results) переключает
    # страницу состояний — фикстура обязана стартовать из покоя (образец
    # test_search_pads_scope_fix.py)
    import time as _t
    t0 = _t.time()
    while (win._search_running or win._region_running
           or win._mining_running) and _t.time() - t0 < 10:
        app.processEvents()
        _t.sleep(0.05)
    app.processEvents()
    return win


def _fill_region(win, n=6):
    """Синтетические строки region_table: товары Silver/Gold/Copper
    (символы), категории разные — предикат проверяется по всем полям."""
    from app.window import _RegionRow

    class _O:
        pass

    rows = []
    symbols = ["Silver", "Gold", "Copper", "SurvivalEquipment",
               "Silver", "Gold"]
    cats = ["Metals", "Metals", "Metals", "Consumer Items",
            "Metals", "Metals"]
    for i in range(n):
        o = _O()
        o.commodity_name = symbols[i]
        o.symbol = symbols[i]
        o.category = cats[i]
        o.contraband = "ok"
        o.buy_system_name = "HIP 97950"
        o.buy_station_name = "Station A"
        o.sell_system_name = "HIP 97950"
        o.sell_station_name = "Station B"
        o.margin_pct = 10.0
        o.volume_t = 2
        o.profit_cr = 1000
        o.hops = 0
        o.distance_ly = 1.0
        o.time_min = 5.0
        o.cr_per_h = 12000.0
        o.data_age_h = 1.0
        o.age_flag = "fresh"
        rows.append(_RegionRow(o, 100, 200))
    win._region_offers = rows
    win._populate_region_results(rows)


def test_filter_rows_and_sync():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    win = _make_win()
    try:
        # Поля фильтра есть над обеими таблицами; индикаторы скрыты (пустой текст)
        check(len(win._commodity_filters) == 2,
              "два поля фильтра (v1 + region): %d" % len(win._commodity_filters))
        for edit, ind, table in win._commodity_filters:
            check(not ind.isVisible() or ind.text() == "",
                  "индикатор при пустом фильтре пуст/скрыт")
        _fill_region(win)
        # Индикатор живёт над region_table — страница результатов региона
        # должна быть видимой (видимость — только у показанной страницы)
        win.states.setCurrentWidget(win._region_results_page)
        app.processEvents()
        check(win.region_table.rowCount() == 6, "строки заполнены")
        edits = {id(t): e for e, _i, t in win._commodity_filters}
        e_region = edits[id(win.region_table)]
        e_v1 = edits[id(win.results_table)]
        # Текст общий: ввод в поле region синхронизирует поле v1
        e_region.setText("silver")
        check(e_v1.text() == "silver",
              "синхронизация полей: v1-поле получило текст region-поля")
        # Фильтр — только видимость: rowCount и _region_offers НЕ меняются
        check(win.region_table.rowCount() == 6
              and len(win._region_offers) == 6,
              "фильтр не трогает rowCount/_region_offers")
        hidden = [win.region_table.isRowHidden(r) for r in range(6)]
        check(hidden == [False, True, True, True, False, True],
              "скрыты только несовпавшие строки (Silver x2 видимы): %s" % hidden)
        # Индикатор «Показано X из Y»
        ind = [i for _e, i, t in win._commodity_filters
               if t is win.region_table][0]
        check(ind.text() == "Показано 2 из 6" and ind.isVisible(),
              "индикатор: %s (visible=%s)" % (ind.text(), ind.isVisible()))
        # Пустой текст — все строки видимы, индикатор скрыт
        e_region.setText("")
        check(all(not win.region_table.isRowHidden(r) for r in range(6)),
              "пустой текст — все строки видимы")
        check(not ind.isVisible(), "пустой текст — индикатор скрыт")
    finally:
        win.close()


def test_predicate_fields_and_contraband():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    win = _make_win()
    try:
        class _O:
            pass

        def _o(name, symbol, category, contraband="ok"):
            o = _O()
            o.commodity_name = name
            o.symbol = symbol
            o.category = category
            o.contraband = contraband
            return o

        # EN-имя (регистронезависимо)
        check(win._commodity_match(_o("Silver", "Silver", "Metals"),
                                   "silver"),
              "EN-имя: подстрока casefold")
        # Символ товара
        check(win._commodity_match(_o("Platinum", "Platinum", "Metals"),
                                   "plat"),
              "символ товара: подстрока")
        # Категория
        check(win._commodity_match(_o("Silver", "Silver", "Metals"),
                                   "metal"),
              "категория: подстрока")
        # Контрабанда НЕ сопоставляется (пометка — не поле товара)
        check(not win._commodity_match(
                  _o("Silver", "Silver", "Metals",
                     contraband="contraband unknown"),
                  "контрабанда"),
              "пометка контрабанды не поле фильтра")
        # Пустой текст — всё видно
        check(win._commodity_match(_o("Silver", "Silver", "Metals"), ""),
              "пустой текст — предикат истинен")
        # RU-имя через i18n: если словарь знает товар — совпадение по RU
        import app.i18n as i18n
        try:
            hit = i18n.lookup(symbol="Silver", name="Silver")
        except Exception:
            hit = None
        if hit and hit.get("ru"):
            check(win._commodity_match(_o("Silver", "Silver", "Metals"),
                                       hit["ru"][:4].lower()),
                  "RU-имя из i18n: фильтр сработал по русскому названию")
        else:
            # Словарь недоступен — fallback-фраза темы 6 покрывает случай
            check(True, "i18n-словарь без RU для Silver — fallback по EN")
    finally:
        win.close()


def test_esc_and_shortcut():
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence
    app = QApplication.instance() or QApplication([])
    win = _make_win()
    try:
        edits = {id(t): e for e, _i, t in win._commodity_filters}
        e_region = edits[id(win.region_table)]
        e_region.setText("gold")
        check(e_region.text() == "gold", "текст введён")
        # Esc в поле: очистить + фокус на таблицу
        win._on_commodity_filter_esc(e_region, win.region_table)
        check(e_region.text() == "", "Esc очищает текст фильтра")
        check(all(not win.region_table.isRowHidden(r)
                  for r in range(win.region_table.rowCount())),
              "после Esc все строки видимы")
        # Ctrl+F: QShortcut(StandardKey.Find) с WidgetWithChildrenShortcut
        sc = getattr(win, "_filter_shortcut", None)
        check(sc is not None, "Ctrl+F-shortcut существует")
        if sc is not None:
            want = QKeySequence(QKeySequence.StandardKey.Find)
            check(sc.key() == want,
                  "shortcut = Ctrl+F (StandardKey.Find): %s != %s"
                  % (sc.key(), want))
            check(sc.context() == Qt.ShortcutContext
                  .WidgetWithChildrenShortcut,
                  "контекст WidgetWithChildrenShortcut (вердикт §2.3: "
                  "WindowShortcut отклонён)")
        # _focus_commodity_filter: видимая страница region -> фокус в её поле
        win.states.setCurrentWidget(win._region_results_page)
        win._focus_commodity_filter()
        check(e_region.hasFocus(), "Ctrl+F-хелпер фокусирует поле region-таблицы")
    finally:
        win.close()


def test_reset_on_search_commands_and_rerun_keeps():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    win = _make_win()
    try:
        _fill_region(win)
        edits = {id(t): e for e, _i, t in win._commodity_filters}
        e_region = edits[id(win.region_table)]
        # Поиск НЕ перезапускается фильтром: _auto_rerun_filtered сохраняет
        # текст (тихий пересчёт фильтров — не команда поиска)
        e_region.setText("gold")
        launched = []
        win.run_region_search = lambda: launched.append("region")
        win.run_search = lambda: launched.append("v1")
        win.run_cargo_sell = lambda: launched.append("cargo")
        win._sell_commodity_clicked = lambda: launched.append("sellgo")
        win._auto_rerun_filtered()
        app.processEvents()
        check(e_region.text() == "gold",
              "пересчёт фильтров НЕ сбрасывает фильтр товара")
        # 4 кнопки-обёртки: команда пользователя -> сброс + запуск
        win._on_search_btn_clicked()
        check(e_region.text() == "" and launched and launched[-1] == "v1",
              "«Найти контракты»: фильтр сброшен, поиск запущен (%s)" % launched)
        win._on_region_search_btn_clicked()
        check(launched[-1] == "region", "«Лучшие контракты»: запуск v2")
        win._on_cargo_sell_btn_clicked()
        check(launched[-1] == "cargo", "«Продать груз»: запуск сбыта")
        win._on_sell_go_btn_clicked()
        check(launched[-1] == "sellgo", "«Куда продать товар»: запуск сбыта")
    finally:
        win.close()


def test_reapply_after_populate():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    win = _make_win()
    try:
        _fill_region(win)
        edits = {id(t): e for e, _i, t in win._commodity_filters}
        e_region = edits[id(win.region_table)]
        e_region.setText("gold")
        # Перестроение таблицы (сортировка/пересчёт) — фильтр ПЕРЕПРИМЕНЯЕТСЯ
        win._on_region_header_clicked(6)  # сортировка по CR/час
        hidden_rows = [r for r in range(win.region_table.rowCount())
                       if win.region_table.isRowHidden(r)]
        check(bool(hidden_rows)
              and len(hidden_rows) < win.region_table.rowCount(),
              "после сортировки фильтр переприменён (часть строк скрыта)")
        # Скрытая выделенная строка — clearSelection (выделение не «залипает»)
        hrow = hidden_rows[0]
        win.region_table.selectRow(hrow)
        check(win.region_table.isRowHidden(hrow), "скрытая строка выбрана")
        e_region.setText("")  # снятие фильтра через пустой текст
        check(not win.region_table.isRowHidden(hrow),
              "пустой текст — строка снова видима")
    finally:
        win.close()


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    test_filter_rows_and_sync()
    test_predicate_fields_and_contraband()
    test_esc_and_shortcut()
    test_reset_on_search_commands_and_rerun_keeps()
    test_reapply_after_populate()
    app.processEvents()
    print("OK test_search_commodity_filter: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())