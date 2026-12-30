"""WM3-A (контракт 04 §6): UI-панель «Помощник по игровым заданиям» —
складная группа на вкладке «Поиск контрактов» (разделы Б, А1, А2), честная
строка BOARD_NOTE, «не проверено» вместо «не подходит» без списка модулей,
калькулятор на контрольном примере контракта, офлайн и БЕЗ записи настроек.
Журналы — синтетические, сеть не используется. Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python -m pytest app/tests/test_missions_panel_ui.py -q
или python app/tests/test_missions_panel_ui.py"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

LAB_PROFILE = ROOT / "_scratch" / "night30-lab" / "profiles" / "wm3a"
(LAB_PROFILE / "userdata").mkdir(parents=True, exist_ok=True)
(LAB_PROFILE / "journal").mkdir(parents=True, exist_ok=True)
os.environ["ED_TRADER_USER_DATA"] = str(LAB_PROFILE / "userdata")
os.environ["ED_JOURNAL_DIR"] = str(LAB_PROFILE / "journal")
_f = LAB_PROFILE / "userdata" / "settings.json"
if _f.exists():
    try:
        _f.unlink()
    except OSError:
        pass

import app.window as wm  # noqa: E402
from app import missions_helper  # noqa: E402
from app.data_layer import SystemInfo  # noqa: E402
from app.settings import default_settings  # noqa: E402
from app.window import MainWindow  # noqa: E402
from test_ui_smoke import DATA_DATE, FakeDataLayer  # noqa: E402

WIDGET_NAMES = (
    "missions_group", "missions_refresh_btn", "missions_filter_edit",
    "missions_table", "missions_summary_label", "missions_target_btn",
    "missions_board_note_label", "missions_fit_source_label",
    "missions_types_table", "missions_fit_recalc_btn", "missions_only_fit_chk",
    "missions_reward_spin", "missions_cargo_spin", "missions_target_combo",
    "missions_dist_spin", "missions_backtrack_spin", "missions_calc_btn",
    "missions_result_label",
)
MISSION_COLS = ("Задание", "Куда", "Награда, CR", "Срок", "Груз, т",
                "Прыжки до цели [ОЦЕНКА]")
TYPES_COLS = ("Тип задания", "Пригодность", "Причина / чего не хватает",
              "Что докупить")


def _make_win(dl=None, s=None):
    from PySide6.QtWidgets import QApplication
    qapp = QApplication.instance() or QApplication([])
    win = MainWindow(dl or FakeDataLayer(), s or default_settings(), None)
    return qapp, win


def _wait_missions(qapp, win, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        qapp.processEvents()
        if not getattr(win, "_missions_busy", False):
            return True
        time.sleep(0.01)
    qapp.processEvents()
    return not getattr(win, "_missions_busy", False)


def _accepted(mid=123456, dest="Alpha Centauri", reward=250000, count=4,
              expiry_h=1.0, name="Курьерское задание"):
    now = datetime.now(timezone.utc)
    exp = (now + timedelta(hours=expiry_h)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return json.dumps({
        "timestamp": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "event": "MissionAccepted", "MissionID": mid,
        "LocalisedName": name, "Name": "Mission_Courier_01",
        "DestinationSystem": dest, "DestinationSettlement": "Earl Carriers",
        "Reward": reward, "Count": count, "Expiry": exp}, ensure_ascii=False)


def _write_journal(d, lines):
    p = Path(d) / "Journal.2026-12-31T100000.01.log"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def _headers(table):
    return [table.horizontalHeaderItem(c).text()
            for c in range(table.columnCount())]


def _verdicts(table):
    col = TYPES_COLS.index("Пригодность")
    return [table.item(r, col).text() for r in range(table.rowCount())]


def test_group_exists_collapsed_no_new_tab():
    """Группа существует, заголовок дословен, СВЁРНУТА по умолчанию; новая
    верхнеуровневая вкладка НЕ добавлена."""
    qapp, win = _make_win()
    try:
        for name in WIDGET_NAMES:
            assert hasattr(win, name), \
                "FAIL: WM3-A — виджет %s не реализован" % name
        grp = win.missions_group
        assert grp.title() == "Помощник по игровым заданиям", \
            "FAIL: заголовок группы: %s" % grp.title()
        assert grp.isCheckable()
        assert not grp.isChecked(), "FAIL: группа должна быть свёрнута"
        assert win.tabs.count() == 8, \
            "FAIL: число верхнеуровневых вкладок изменилось: %d" % win.tabs.count()
        assert win.search_tab.isAncestorOf(grp), \
            "FAIL: группа не внутри вкладки «Поиск контрактов»"
        assert win.missions_body.isHidden(), "FAIL: тело группы не скрыто"
        grp.setChecked(True)
        assert not win.missions_body.isHidden(), "FAIL: тело не раскрылось"
        grp.setChecked(False)
        assert win.missions_body.isHidden()
    finally:
        win.close()


def test_widget_labels_and_defaults():
    """Подписи, дефолты и колонки — дословно из контракта §6."""
    qapp, win = _make_win()
    win.missions_group.setChecked(True)
    try:
        for name in WIDGET_NAMES:
            assert hasattr(win, name), \
                "FAIL: WM3-A — виджет %s не реализован" % name
        assert win.missions_refresh_btn.text() == "Обновить из журнала"
        assert win.missions_target_btn.text() == "Показать маршруты до системы цели"
        assert win.missions_fit_recalc_btn.text() == "Пересчитать под текущий фит"
        assert win.missions_only_fit_chk.text() == "Показывать только подходящие"
        assert not win.missions_only_fit_chk.isChecked(), \
            "FAIL: «Показывать только подходящие» должен быть ВЫКЛ"
        assert win.missions_calc_btn.text() == "Рассчитать выгоду"
        assert _headers(win.missions_table) == list(MISSION_COLS)
        assert _headers(win.missions_types_table) == list(TYPES_COLS)
        r = win.missions_reward_spin
        assert (r.minimum(), r.maximum()) == (0.0, 1000000000.0)
        assert r.singleStep() == 10000.0 and r.value() == 100000.0
        c = win.missions_cargo_spin
        assert c.value() == 0.0 and c.maximum() == 2000.0
        b = win.missions_backtrack_spin
        assert (b.minimum(), b.maximum(), b.singleStep()) == (0, 100, 5)
        assert b.value() == 100, "FAIL: дефолт доли обратного плеча — 100"
        d = win.missions_dist_spin
        assert d.value() == 0.0 and d.maximum() == 100000.0
        assert win.missions_target_combo.isEditable()
        assert not win.missions_target_btn.isEnabled(), \
            "FAIL: «Показать маршруты» без выбранной цели — неактивна"
        assert win.missions_result_label.text() == ""
    finally:
        win.close()


def test_board_note_verbatim():
    """Обязательная строка честности — BOARD_NOTE рендерится ЦЕЛИКОМ."""
    qapp, win = _make_win()
    try:
        for name in WIDGET_NAMES:
            assert hasattr(win, name), \
                "FAIL: WM3-A — виджет %s не реализован" % name
        txt = win.missions_board_note_label.text()
        assert txt == missions_helper.BOARD_NOTE, \
            "FAIL: строка честности != BOARD_NOTE: %r" % txt
        assert "Поиск заданий «с досок» не обещается и не реализуется." in txt
    finally:
        win.close()


def test_types_unverified_not_refused():
    """Без списка модулей фита — 7 типов, «не проверено», НИКОГДА «не
    подходит»; пересчёт и галочка не ломают таблицу."""
    qapp, win = _make_win()
    win.missions_group.setChecked(True)
    try:
        for name in WIDGET_NAMES:
            assert hasattr(win, name), \
                "FAIL: WM3-A — виджет %s не реализован" % name
        tbl = win.missions_types_table
        assert tbl.rowCount() == missions_helper.MISSION_TYPE_COUNT == 7
        verdicts = _verdicts(tbl)
        assert missions_helper.VERDICT_NO not in verdicts, \
            "FAIL: «не подходит» без списка модулей: %s" % verdicts
        assert sum(1 for v in verdicts
                   if missions_helper.VERDICT_UNKNOWN in v) >= 5, \
            "FAIL: мало «не проверено»: %s" % verdicts
        win.missions_fit_recalc_btn.click()
        assert tbl.rowCount() == 7
        win.missions_only_fit_chk.setChecked(True)
        assert tbl.rowCount() == 7, \
            "FAIL: галочка скрыла строки без «не подходит»"
        win.missions_only_fit_chk.setChecked(False)
    finally:
        win.close()


def test_calc_control_example():
    """Контрольный пример контракта (r4-x1 :540-598): 1 100 000 CR, 20,0 ly,
    доля 100 % → 2 прыжка, 22,0 мин, 3 000 000 CR/ч; варианты cargo=4 и
    dist=0 — по таблице r4-x1."""
    qapp, win = _make_win()
    win.missions_group.setChecked(True)
    orig_save = wm.save_settings
    wm.save_settings = lambda s, path=None: None
    try:
        for name in WIDGET_NAMES:
            assert hasattr(win, name), \
                "FAIL: WM3-A — виджет %s не реализован" % name
        win.missions_reward_spin.setValue(1100000)
        win.missions_cargo_spin.setValue(0)
        win.missions_dist_spin.setValue(20.0)
        win.missions_backtrack_spin.setValue(100)
        win.missions_calc_btn.click()
        txt = win.missions_result_label.text()
        assert "Награда за задание: 1 100 000 CR" in txt, txt
        assert "CR за тонну: —" in txt, txt
        assert "Число прыжков до цели: 2 (дальность прыжка 15,0 ly из " \
               "настроек)" in txt, txt
        assert "Время цикла: 22,0 мин [ОЦЕНКА]" in txt, txt
        assert "CR/час задания: 3 000 000 CR/ч [ОЦЕНКА]" in txt, txt
        assert "Сравнить не с чем" in txt, \
            "FAIL: пустая выдача — «сравнить не с чем»: %s" % txt
        win.missions_cargo_spin.setValue(4)
        win.missions_calc_btn.click()
        txt = win.missions_result_label.text()
        assert "CR за тонну: 275 000" in txt, txt
        win.missions_dist_spin.setValue(0)
        win.missions_calc_btn.click()
        txt = win.missions_result_label.text()
        assert "Число прыжков до цели: —" in txt, txt
        assert "Время цикла: 9,0 мин [ОЦЕНКА]" in txt, txt
        assert "CR/час задания: 7 333 333 CR/ч [ОЦЕНКА]" in txt, txt
    finally:
        wm.save_settings = orig_save
        win.close()


def test_no_settings_writes_on_panel_actions():
    """Блок НЕ пишет настройки: пересчёт, калькулятор, галочка, фильтр,
    цель-в-якорь — save_settings 0 раз."""
    qapp, win = _make_win()
    win.missions_group.setChecked(True)
    orig_save = wm.save_settings
    save_calls = []
    wm.save_settings = lambda s, path=None: save_calls.append(s)
    try:
        for name in WIDGET_NAMES:
            assert hasattr(win, name), \
                "FAIL: WM3-A — виджет %s не реализован" % name
        win.missions_fit_recalc_btn.click()
        win.missions_calc_btn.click()
        win.missions_only_fit_chk.setChecked(True)
        win.missions_only_fit_chk.setChecked(False)
        win.missions_filter_edit.setText("Alpha")
        assert save_calls == [], \
            "FAIL: настройки записаны на действиях панели: %d" % len(save_calls)
    finally:
        wm.save_settings = orig_save
        win.close()


def test_refresh_synthetic_journal_and_target():
    """Обновление из журнала (воркер, офлайн): строка задания, сводка, срок
    «скоро истекает», «Прыжки до цели» — «—» без координат; кнопка цели
    ставит систему назначения в якорь без записи настроек."""
    with tempfile.TemporaryDirectory() as d:
        os.environ["ED_JOURNAL_DIR"] = d
        try:
            _write_journal(d, [_accepted()])
            qapp, win = _make_win()
            win.missions_group.setChecked(True)
            orig_save = wm.save_settings
            save_calls = []
            wm.save_settings = lambda s, path=None: save_calls.append(s)
            try:
                for name in WIDGET_NAMES:
                    assert hasattr(win, name), \
                        "FAIL: WM3-A — виджет %s не реализован" % name
                win.missions_refresh_btn.click()
                assert _wait_missions(qapp, win), "FAIL: воркер не завершился"
                tbl = win.missions_table
                assert tbl.rowCount() == 1, \
                    "FAIL: строк в таблице: %d" % tbl.rowCount()
                assert tbl.item(0, 1).text() == "Alpha Centauri"
                assert tbl.item(0, 2).text() == "250 000"
                assert tbl.item(0, 5).text() == "—", \
                    "FAIL: без координат прыжки — «—»: %s" % tbl.item(0, 5).text()
                summ = win.missions_summary_label.text()
                assert "Активных заданий: 1" in summ, summ
                assert "с истекающим сроком: 1" in summ, summ
                assert "скоро истекает" in tbl.item(0, 3).text(), \
                    "FAIL: нет пометки «скоро истекает»: %s" % tbl.item(0, 3).text()
                assert "Список восстановлен по событиям журнала" in summ, summ
                assert not win.missions_target_btn.isEnabled(), \
                    "FAIL: без выделения кнопка цели неактивна"
                tbl.selectRow(0)
                qapp.processEvents()
                assert win.missions_target_btn.isEnabled()
                win.missions_target_btn.click()
                assert win.region_anchor_combo.currentText() == "Alpha Centauri"
                assert save_calls == [], \
                    "FAIL: панель записала настройки: %d" % len(save_calls)
            finally:
                wm.save_settings = orig_save
                win.close()
        finally:
            os.environ["ED_JOURNAL_DIR"] = str(LAB_PROFILE / "journal")


def test_refresh_empty_journal_honest_status():
    """Пустой журнал — честный статус, таблица пуста, кнопка цели выключена."""
    with tempfile.TemporaryDirectory() as d:
        os.environ["ED_JOURNAL_DIR"] = d
        try:
            qapp, win = _make_win()
            win.missions_group.setChecked(True)
            try:
                for name in WIDGET_NAMES:
                    assert hasattr(win, name), \
                        "FAIL: WM3-A — виджет %s не реализован" % name
                win.missions_refresh_btn.click()
                assert _wait_missions(qapp, win)
                assert win.missions_table.rowCount() == 0
                summ = win.missions_summary_label.text()
                assert "Файлы журнала игры не найдены" in summ, summ
                assert not win.missions_target_btn.isEnabled()
            finally:
                win.close()
        finally:
            os.environ["ED_JOURNAL_DIR"] = str(LAB_PROFILE / "journal")


def test_filter_edit():
    """Фильтр режет строки таблицы на лету по названию/цели/товару."""
    with tempfile.TemporaryDirectory() as d:
        os.environ["ED_JOURNAL_DIR"] = d
        try:
            _write_journal(d, [
                _accepted(mid=1, dest="Alpha Centauri", name="Курьерское А"),
                _accepted(mid=2, dest="Sol", name="Доставка бобов"),
            ])
            qapp, win = _make_win()
            win.missions_group.setChecked(True)
            try:
                for name in WIDGET_NAMES:
                    assert hasattr(win, name), \
                        "FAIL: WM3-A — виджет %s не реализован" % name
                win.missions_refresh_btn.click()
                assert _wait_missions(qapp, win)
                assert win.missions_table.rowCount() == 2
                win.missions_filter_edit.setText("Alpha")
                assert win.missions_table.rowCount() == 1
                win.missions_filter_edit.setText("бобов")
                assert win.missions_table.rowCount() == 1
                win.missions_filter_edit.setText("zzz-ничего")
                assert win.missions_table.rowCount() == 0
                win.missions_filter_edit.setText("")
                assert win.missions_table.rowCount() == 2
            finally:
                win.close()
        finally:
            os.environ["ED_JOURNAL_DIR"] = str(LAB_PROFILE / "journal")


def test_tooltips_verbatim():
    """Тултипы новых виджетов — дословные фразы из r3.md/r4-x1.md."""
    qapp, win = _make_win()
    try:
        for name in WIDGET_NAMES:
            assert hasattr(win, name), \
                "FAIL: WM3-A — виджет %s не реализован" % name

        def flat(w):
            return (w.toolTip() or "").replace("\n", "")

        checks = (
            (win.missions_group, "Доски заданий в игре и сети не читает"),
            (win.missions_refresh_btn, "Перечитать журнал игры заново"),
            (win.missions_filter_edit, "Фильтр списка принятых заданий"),
            (win.missions_summary_label, "Сводка: сколько заданий принято"),
            (win.missions_target_btn,
             "Поставить систему назначения выбранного задания"),
            (win.missions_fit_source_label,
             "Какие данные используются для проверки типов заданий"),
            (win.missions_fit_recalc_btn, "По таймеру не пересчитывается"),
            (win.missions_only_fit_chk,
             "Скрывать типы заданий, которым оснащение не подходит"),
            (win.missions_reward_spin,
             "Награда за задание с экрана доски в игре"),
            (win.missions_cargo_spin, "Сколько тонн груза нужно перевезти"),
            (win.missions_target_combo,
             "Система назначения из уже синхронизированных систем"),
            (win.missions_dist_spin, "прямо с доски заданий в игре"),
            (win.missions_backtrack_spin,
             "100 % — обратный путь целиком пустой"),
            (win.missions_calc_btn, "Посчитать выгоду задания по цифрам"),
            (win.missions_result_label, "Результат расчёта выгоды задания"),
        )
        for w, frag in checks:
            assert frag in flat(w), \
                "FAIL: тултип без фразы «%s»: %r" % (frag, w.toolTip())
    finally:
        win.close()


def test_not_in_network_btns():
    """Все кнопки панели офлайн — в _network_btns их нет."""
    qapp, win = _make_win()
    try:
        for name in WIDGET_NAMES:
            assert hasattr(win, name), \
                "FAIL: WM3-A — виджет %s не реализован" % name
        for btn in (win.missions_refresh_btn, win.missions_target_btn,
                    win.missions_fit_recalc_btn, win.missions_calc_btn):
            assert btn not in win._network_btns, \
                "FAIL: кнопка «%s» в _network_btns" % btn.text()
    finally:
        win.close()


def test_dist_autofill_from_target_combo():
    """Выбор системы назначения автозаполняет расстояние существующим
    хелпером расстояний (координаты из локальных источников)."""
    class CoordDL(FakeDataLayer):
        def get_systems(self):
            return [SystemInfo(100, "Sol", 0.0, 0.0, 0.0, "High Security",
                               DATA_DATE, "test", DATA_DATE),
                    SystemInfo(200, "Alpha Centauri", 30.0, 40.0, 0.0,
                               "High Security", DATA_DATE, "test", DATA_DATE)]

    qapp, win = _make_win(CoordDL())
    win.missions_group.setChecked(True)
    try:
        for name in WIDGET_NAMES:
            assert hasattr(win, name), \
                "FAIL: WM3-A — виджет %s не реализован" % name
        assert win.missions_target_combo.findText("Alpha Centauri") >= 0, \
            "FAIL: комбо систем назначения не наполнено"
        win.region_anchor_combo.blockSignals(True)
        win.region_anchor_combo.setCurrentText("Sol")
        win.region_anchor_combo.blockSignals(False)
        win.missions_dist_spin.setValue(0)
        win.missions_target_combo.setCurrentText("Alpha Centauri")
        assert win.missions_dist_spin.value() == 50.0, \
            "FAIL: расстояние не автозаполнено: %s" % win.missions_dist_spin.value()
    finally:
        win.close()


def main() -> int:
    tests = [(k, v) for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("PASS %s" % name)
        except AssertionError as exc:
            failed += 1
            print("FAIL %s: %s" % (name, exc))
    print("%s test_missions_panel_ui: %d/%d" %
          ("OK" if not failed else "FAILED", len(tests) - failed, len(tests)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())