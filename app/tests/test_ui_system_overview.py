# -*- coding: utf-8 -*-
"""UI-тесты пассивного виджета «Текущая система» (задача W4-J3, пачка 4B).

Offscreen Qt, изолированный профиль, ни одного exec() и ни одного сетевого
вызова: данные подаются фикстурами, все действия наружу перехватываются
ловушками сигналов. Файлы watchlist и журнал игры не пишутся и не читаются.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_TMP = tempfile.TemporaryDirectory(prefix="ed_ui_sys_overview_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "userdata")
JDIR = Path(_TMP.name) / "journal"
JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(JDIR)

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ui_system_overview import SystemOverviewWidget  # noqa: E402

FAILURES = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def tip_clean(tip: str) -> str:
    return tip.replace("\u200b", "").replace("\n", "").lower()


def fixture_overview():
    return {
        "system_name": "Alpha Centauri",
        "fss_summary": {
            "status_ru": "FSS: Progress = 100%, тел BodyCount = 7 "
                         "(время 2027-01-01T08:00:00Z)",
        },
        "signals_by_group": [
            {"key": "mining", "title_ru": "Добыча / астероиды",
             "caveat": None,
             "items": [
                 {"label": "Астероиды", "signal_name": "$ASTEROID;",
                  "signal_type": "Asteroid",
                  "timestamp": "2027-01-01T08:00:00Z",
                  "age_text": "5 часов назад"},
                 {"label": "Лунные ресурсы", "signal_name": None,
                  "signal_type": "Body", "timestamp": None,
                  "age_text": "неизвестно"},
             ]},
            {"key": "uss", "title_ru": "Неопознанные силовые сигнатуры",
             "caveat": "USS — не гарантированный бой: содержимое неизвестно "
                       "до сканирования",
             "items": [
                 {"label": "USS Signal", "signal_name": "$USS;",
                  "signal_type": "UnidentifiedSignal",
                  "timestamp": "2027-01-02T07:00:00Z",
                  "age_text": "1 час назад"},
             ]},
        ],
        "scanned_bodies": [],
        "dss_completed_bodies": [],
        "notes": ["дистанция в LS в журнале отсутствует — возраст сигналов "
                  "считается по времени репорта"],
        "known_stations": None,
        "missions": None,
        "files_read": ["Journal.2027-01-01.log"],
    }


def fixture_watch_result():
    return {
        "status": "partial_errors",
        "hits": [
            {"symbol": "int_drones", "name": "IntelliDrone",
             "station_name": "Harbinger Gateway",
             "system_name": "Alpha Centauri", "market_id": 1,
             "price_kind": "merc_coins", "price_cr": None,
             "price_merc_coins": 450, "price_text": "450 Merc Coins",
             "unmatched_catalog": False,
             "report_timestamp": "2027-01-02T05:00:00Z",
             "report_age_hours": 3.0, "report_age_text": "3 часа назад",
             "dedup_key": "k1", "is_new": True, "cls": "Standard",
             "rating": None},
            {"symbol": "hpt_plasma", "name": "Plasma Accelerator",
             "station_name": "Darwin Circle",
             "system_name": "Alpha Centauri", "market_id": 2,
             "price_kind": "cr", "price_cr": 1135,
             "price_merc_coins": None, "price_text": "1 135 CR",
             "unmatched_catalog": False,
             "report_timestamp": "2027-01-01T20:00:00Z",
             "report_age_hours": 12.0, "report_age_text": "12 часов назад",
             "dedup_key": "k2", "is_new": False, "cls": "Standard",
             "rating": None},
        ],
        "station_summaries": [],
        "station_errors": [],
        "meta": {"stations_available": 4, "stations_planned": 3,
                 "stations_checked": 2},
        "stopped": False,
        "note_ru": "DISCLAIMER: подтверждения по репортам EDDN; пустой "
                   "результат не доказывает отсутствие модуля на станции — "
                   "витрина может измениться",
    }


def main():
    app = QApplication.instance() or QApplication([])

    # --- 1. Создание виджета, две внутренние вкладки ---
    w = SystemOverviewWidget()
    w.resize(1000, 700)
    app.processEvents()
    ok(w.tabs.count() == 2, "две внутренние вкладки")
    ok(w.tabs.tabText(0) == "Обзор системы (по журналу)",
       "заголовок вкладки обзора дословно")
    ok(w.tabs.tabText(1) == "Отслеживание модулей (Watchlist)",
       "заголовок вкладки Watchlist дословно")

    refresh_trap = []
    import_trap = []
    w.refresh_overview_requested.connect(lambda: refresh_trap.append(1))
    w.import_outfitting_requested.connect(lambda: import_trap.append(1))

    # --- 2. set_overview_data: 3 сигнала, тултип группы uss ---
    data = fixture_overview()
    w.set_overview_data(data)
    app.processEvents()
    ok(w.signals_table.rowCount() == 3,
       "таблица показывает 3 строки сигналов при всех галочках")
    uss_cb = w.group_checkboxes.get("uss")
    ok(uss_cb is not None, "чекбокс группы uss создан")
    uss_tip = tip_clean(uss_cb.toolTip())
    ok(bool(uss_tip), "тултип чекбокса uss непустой")
    ok("не гарантированный бой" in uss_tip,
       "тултип uss содержит суть caveat про неизвестное содержимое")
    ok("FSS" in w.fss_label.text(), "fss_summary.status_ru показан дословно")
    ok("Alpha Centauri" in w.system_label.text(), "имя системы в шапке")

    # --- 3. Фильтрация чекбоксов БЕЗ сигнала наружу ---
    w.group_checkboxes["mining"].setChecked(False)
    app.processEvents()
    ok(w.signals_table.rowCount() == 1,
       "снятие галочки mining уменьшает таблицу до 1 строки (USS)")
    ok(refresh_trap == [],
       "refresh_overview_requested НЕ эмитится при фильтрации (ловушка пуста)")
    w.group_checkboxes["mining"].setChecked(True)
    app.processEvents()
    ok(w.signals_table.rowCount() == 3,
       "возврат галочки восстанавливает 3 строки")
    ok(refresh_trap == [], "ловушка refresh по-прежнему пуста")
    ok(w.signals_table.item(0, 0).data(Qt.UserRole) is not None,
       "UserRole первого столбца — словарь сигнала")

    # --- 4. Статус импорта + 1 эмит import_outfitting_requested ---
    w.set_overview_status("Файл Outfitting.json не найден", warning=True)
    ok(w.overview_status_label.text() == "Файл Outfitting.json не найден",
       "статус обзора показывает переданный текст")
    w.import_btn.click()
    ok(len(import_trap) == 1,
       "клик кнопки импорта эмитит import_outfitting_requested ровно 1 раз")
    w.refresh_btn.click()
    ok(len(refresh_trap) == 1, "клик «Обновить» эмитит refresh ровно 1 раз")

    # --- 5. station_lines / mission_lines видны; «не переданы» при None ---
    data2 = fixture_overview()
    data2["station_lines"] = ["Harbinger Gateway", "Darwin Circle"]
    data2["mission_lines"] = ["Задание: Доставка в Darwin Circle",
                              "Задание: Разведка Alpha Centauri"]
    w.set_overview_data(data2)
    app.processEvents()
    ok("Harbinger Gateway" in w.stations_panel.toPlainText(),
       "station_lines видны в панели станций")
    ok("Доставка в Darwin Circle" in w.missions_panel.toPlainText(),
       "mission_lines видны в панели заданий")
    data3 = fixture_overview()  # known_stations=None, mission_lines нет
    w.set_overview_data(data3)
    app.processEvents()
    st_text = w.stations_panel.toPlainText()
    ok(bool(st_text.strip()), "панель станций не пуста при None")
    ok("не переданы" in st_text, "панель станций говорит о непереданных данных")
    ok("0 станций" not in st_text, "нет выдуманного «0 станций»")

    # --- 6. Вкладка Watchlist: режимы комбобокса и смена подсказки ---
    w.tabs.setCurrentIndex(1)
    app.processEvents()
    ok(w.preset_combo.currentData() == "custom", "режим по умолчанию custom")
    hint_custom = w.preset_hint_label.text()
    idx_merc = w.preset_combo.findData("merc_coins")
    w.preset_combo.setCurrentIndex(idx_merc)
    app.processEvents()
    ok(w.preset_hint_label.text() != hint_custom
       and bool(w.preset_hint_label.text()),
       "текст подсказки пресета меняется при смене режима")
    w.preset_combo.setCurrentIndex(0)
    app.processEvents()

    check_trap = []
    stop_trap = []
    wl_trap = []
    w.watch_check_requested.connect(lambda p: check_trap.append(p))
    w.watch_stop_requested.connect(lambda: stop_trap.append(1))
    w.watchlist_changed.connect(lambda syms: wl_trap.append(list(syms)))

    w.set_watchlist_entries([("INT_X", "IntelliDrone"), "Hpt_A"])
    ok(w.watchlist_symbols() == ["INT_X", "Hpt_A"],
       "set_watchlist_entries: пары (symbol,label) и строки приняты")

    w.check_btn.click()
    ok(len(check_trap) == 1 and check_trap[0]["mode"] == "custom",
       "клик проверки при режиме custom: mode == 'custom'")
    ok(check_trap[0]["custom_symbols"] == ["INT_X", "Hpt_A"],
       "custom_symbols равен текущему списку символов")
    ok(check_trap[0]["online_requested"] is True
       and check_trap[0]["max_stations"] == w.max_stations_spin.value(),
       "online_requested=True и max_stations из спинбокса")
    w.preset_combo.setCurrentIndex(idx_merc)
    w.check_btn.click()
    ok(check_trap[-1]["mode"] == "merc_coins",
       "при режиме merc_coins в параметрах mode == 'merc_coins'")

    # --- 7. Добавление / дубль / удаление с подсчётом эмиттов ---
    n_emit = len(wl_trap)
    w.symbol_input.setText("int_x")  # дубль 'INT_X' в другом регистре
    w.add_btn.click()
    app.processEvents()
    ok(w.watch_list.count() == 2, "дубль в другом регистре не добавлен")
    ok(len(wl_trap) == n_emit, "дубль не эмитит watchlist_changed")
    ok("уже в списке" in w.watch_status_label.text(),
       "при дубле статус «этот символ уже в списке»")
    w.symbol_input.setText("NEW_SYM")
    w.add_btn.click()
    app.processEvents()
    ok(w.watch_list.count() == 3
       and w.watchlist_symbols()[-1] == "NEW_SYM",
       "новый символ добавлен в конец списка")
    ok(len(wl_trap) == n_emit + 1, "добавление эмитит watchlist_changed 1 раз")
    ok(wl_trap[-1] == ["INT_X", "Hpt_A", "NEW_SYM"],
       "сигнал несёт полный актуальный список символов")
    w.watch_list.setCurrentRow(0)
    w.remove_btn.click()
    app.processEvents()
    ok(w.watch_list.count() == 2 and wl_trap[-1] == ["Hpt_A", "NEW_SYM"],
       "удаление выбранного уменьшает список и эмитит остаток")

    # --- 8. add_symbols(['A','a','B']) при пустом списке ---
    w2 = SystemOverviewWidget()
    wl2_trap = []
    w2.watchlist_changed.connect(lambda syms: wl2_trap.append(list(syms)))
    added = w2.add_symbols(["A", "a", "B"])
    ok(added == ["A", "B"], "add_symbols вернул 2 реально добавленных")
    ok(w2.watchlist_symbols() == ["A", "B"], "итоговый список из 2 символов")
    ok(len(wl2_trap) == 1, "add_symbols эмитит watchlist_changed один раз")
    w2.close()
    w2.deleteLater()

    # --- 9. set_busy по isEnabled; остановка ---
    w.set_busy(True)
    ok(not w.check_btn.isEnabled() and w.stop_btn.isEnabled(),
       "set_busy(True): проверка отключена, «Остановить» включена")
    w.stop_btn.click()
    ok(len(stop_trap) == 1, "клик «Остановить» эмитит watch_stop_requested")
    w.set_busy(False)
    ok(w.check_btn.isEnabled() and not w.stop_btn.isEnabled(),
       "set_busy(False): кнопка проверки снова активна")

    # --- 10. set_watch_status при пустой таблице ---
    w.set_watch_status("Проверка пропущена: включён режим "
                       "«Только сохранённые данные (без сети)»")
    ok(w.results_table.rowCount() == 0, "при пустом списке таблица пуста")
    ok(w.watch_status_label.text().startswith("Проверка пропущена"),
       "текст статуса равен переданному")

    # --- 11. set_watch_results: цены дословно, дисклеймер, UserRole ---
    res = fixture_watch_result()
    w.set_watch_results(res)
    app.processEvents()
    ok(w.results_table.rowCount() == 2, "таблица заполнена двумя строками")
    p0 = w.results_table.item(0, 2).text()
    p1 = w.results_table.item(1, 2).text()
    ok(p0 == "450 Merc Coins", "цена хита 1 дословно «450 Merc Coins»")
    ok(p1 == "1 135 CR", "цена хита 2 дословно «1 135 CR»")
    ok("ARX" not in p0 + p1, "в ценах нет «ARX»")
    disc = w.disclaimer_label.text()
    ok(not w.disclaimer_label.isHidden(),
       "метка дисклеймера видна при непустом результате")
    ok("disclaimer" in disc.lower() or "edd" in disc.lower(),
       "метка дисклеймера содержит текст note_ru")
    ok("не доказывает" in disc.lower(),
       "дисклеймер содержит «не доказывает»")
    hit0 = w.results_table.item(0, 0).data(Qt.UserRole)
    ok(isinstance(hit0, dict) and hit0.get("symbol") == "int_drones",
       "исходный словарь хита доступен через UserRole строки")
    ok(w.results_table.item(0, 4).text() == "новое",
       "is_new=True отображается как «новое»")
    ok("проверено станций 2 из 3" in w.watch_status_label.text(),
       "краткая сводка meta в строке статуса")

    # stopped — префикс
    res2 = fixture_watch_result()
    res2["stopped"] = True
    w.set_watch_results(res2)
    ok(w.watch_status_label.text().startswith(
        "Проверка остановлена пользователем: "),
       "при stopped статус начинается с префикса остановки")

    # --- 12. Тултипы основных кнопок непустые ---
    for btn_name, btn in (("refresh", w.refresh_btn),
                          ("import", w.import_btn),
                          ("check", w.check_btn),
                          ("stop", w.stop_btn),
                          ("add", w.add_btn),
                          ("remove", w.remove_btn)):
        ok(bool(btn.toolTip()), "тултип кнопки %s непустой" % btn_name)

    # --- 13. Вкладки работают после resize(1000,700) ---
    w.tabs.setCurrentIndex(0)
    w.tabs.setCurrentIndex(1)
    app.processEvents()
    ok(w.tabs.currentIndex() == 1, "переключение вкладок после resize работает")

    w.close()
    w.deleteLater()
    app.processEvents()


if __name__ == "__main__":
    try:
        main()
    finally:
        try:
            _TMP.cleanup()
        except OSError:
            pass
    print("RESULT: %s (%d провалов)" % ("OK — все тесты зелёные"
                                         if not FAILURES else "FAIL",
                                         len(FAILURES)))
    sys.exit(1 if FAILURES else 0)