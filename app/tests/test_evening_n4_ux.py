"""UX-правки вечернего batch 2026-12-29, волна B, задача N4.

Целевое покрытие по отчётам _expert_reports/evening-ux-1.md и
evening-ux-2.md (правка за правкой):
  1) К-5.1 (UX-2): тема «17. Режимы экономики» в offline-ветке советует
     СНАЧАЛА сменить режим экономики, затем синхронизация (ранее — совет
     нажать задизейбленную кнопку);
  2) тултип виджета графика (price_chart): явная \n-структура, строки
     ≤78 зн. (стандарт проекта; ранее — одна строка 124 зн.);
  3) «Сбросить фильтры» сбрасывает ВСЕ фильтры строки «Активные фильтры»,
     включая F8-контролы (категория -> «Любая», строгая пала -> выкл);
  4) «Активные фильтры»: категория — RU-имя (i18n), строгая пала НЕ
     выводится в region-режиме, где чекбокс ни на что не влияет;
     смена режима radio-кнопкой обновляет строку;
  5) bg_status_label в offline-режиме честен: «приостановлена», а не
     «следующая через <12 ч» (гейт main.py блокирует таймер всегда);
  6) NOT_CONFIGURED_MESSAGE и строка состояния F1 — без репозиторного
     жаргона (tools/publish, %LOCALAPPDATA%, settings.json);
  7) ось Y графика: единица «CR» у min/max; кламп подписей X-оси по
     границам виджета (_x_label_x);
  8) гайд 17.14: глубина истории — 14 снимков на ключ и 30 дней
     (факты tools/sync/market_store.py: _HISTORY_KEEP/_HISTORY_MAX_AGE_DAYS).

Данные — синтетика/FakeDataLayer; реальная БД и сеть не трогаются.
Запуск из корня проекта: python app/tests/test_evening_n4_ux.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_n4_ux_ud_")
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
    app.processEvents()
    t0 = time.time()
    while (win._search_running or win._region_running
           or win._mining_running) and time.time() - t0 < 10:
        app.processEvents()
        time.sleep(0.05)
    app.processEvents()
    return win


def _help_topic(win, num_prefix):
    for title, text in win._help_topics:
        if title.startswith(num_prefix):
            return title, text
    raise AssertionError("тема %r не найдена" % num_prefix)


# 1) К-5.1: offline-ветка темы 17 — сначала смена режима, потом синк.
def test_topic17_offline_advice():
    win = _make_win()
    try:
        _title, text = _help_topic(win, "17. Режимы экономики")
        check("сначала переключите режим" in text
              and "экономики" in text,
              "тема 17: совет starts со смены режима экономики")
        check("кнопки синхронизации задизейблены" in text
              and "приостановлена" in text,
              "тема 17: offline-ветка честно говорит о блокировке")
        check("Чтобы обновить цены, нажмите «Синхронизировать регион»"
              not in text,
              "тема 17: старого совета нажать задизейбленную кнопку нет")
        # порядок шагов: смена режима ДО «Синхронизировать регион»
        i_mode = text.find("переключите режим")
        i_sync = text.find("«Синхронизировать регион»")
        check(0 <= i_mode < i_sync,
              "тема 17: смена режима раньше синхронизации (%s < %s)"
              % (i_mode, i_sync))
    finally:
        win.close()


# 2)+7) price_chart: тултип ≤78 зн./строка, «CR» у min/max, кламп X-оси.
def test_chart_tooltip_and_axes():
    from app.price_chart import PriceHistoryChart, _axis_ticks, _x_label_x
    from datetime import datetime, timedelta, timezone
    ts = lambda d: datetime.now(timezone.utc) - timedelta(days=d)
    w = PriceHistoryChart()
    tip = w.toolTip()
    lines = tip.split("\n")
    check(len(lines) >= 2, "тултип графика — многострочный: %r" % tip[:60])
    check(all(len(ln) <= 78 for ln in lines),
          "тултип графика: все строки ≤78 зн.: %s"
          % [len(ln) for ln in lines])
    ticks = _axis_ticks([(ts(1), 100, 300)], 160)
    labels = [t[0] for t in ticks]
    check(labels[0].endswith(" CR") and labels[2].endswith(" CR"),
          "ось Y: «CR» у min/max: %s" % labels)
    check(not labels[1].endswith(" CR"), "ось Y: центр без «CR»: %s" % labels)
    # кламп подписей X-оси (Р-4.1): последняя точка у правого края
    check(_x_label_x(472, 480) == 400, "последняя дата: кламп по w-80")
    check(_x_label_x(56, 480) == 16, "первая дата: x-40 без отрицания")
    check(_x_label_x(240, 480) == 200, "середина: без клампа")
    check(_x_label_x(500, 100) == 20, "узкий виджет: кламп до 0..w-width")
    w.close()


# 3) «Сбросить фильтры» сбрасывает и F8-контролы.
def test_reset_includes_f8_controls():
    win = _make_win()
    try:
        combo = win.search_category_combo
        idx = combo.findData("Metals")
        assert idx >= 0, "категория Metals не в комбо"
        combo.setCurrentIndex(idx)
        win.strict_landing_chk.setChecked(True)
        win.strict_stock_chk.setChecked(True)
        check(combo.currentData() == "Metals"
              and win.strict_landing_chk.isChecked(),
              "предусловие: F8-фильтры включены")
        win._reset_strict_filters()
        check(combo.currentData() is None
              and combo.currentText() == "Любая",
              "сброс: категория -> «Любая»")
        check(not win.strict_landing_chk.isChecked(),
              "сброс: строгая пала выключена")
        check(not win.strict_stock_chk.isChecked()
              and not win.strict_demand_chk.isChecked(),
              "сброс: строгие галочки выключены (прежнее поведение)")
        check("категория:" not in win.active_filters_label.text()
              and "палы" not in win.active_filters_label.text(),
              "после сброса строка активных фильтров без F8-пунктов: %s"
              % win.active_filters_label.text())
        check(win._settings.search_categories == []
              and win._settings.ship_strict_landing is False,
              "сброс F8-контролов записан в настройки")
    finally:
        win.close()


# 4) строка активных фильтров: RU-имя категории + честность палы по режимам.
def test_active_filters_label_modes():
    win = _make_win()
    try:
        combo = win.search_category_combo
        idx = combo.findData("Metals")
        assert idx >= 0
        combo.setCurrentIndex(idx)
        check("категория: Металлы (Metals)" in win.active_filters_label.text(),
              "категория — RU-имя + код (как пункт комбо): %s"
              % win.active_filters_label.text())
        win.strict_landing_chk.setChecked(True)
        # дефолт settings.search_ui_mode == "region"
        check(win.search_mode_region_rb.isChecked(),
              "предусловие: region-режим по умолчанию")
        check("только палы моего корабля" not in
              win.active_filters_label.text(),
              "region-режим: пала не показана (не влияет)")
        win.search_mode_v1_rb.setChecked(True)
        check("только палы моего корабля" in win.active_filters_label.text(),
              "обычный режим: пала показана после смены radio-кнопки")
    finally:
        win.close()


# 5) bg_status_label в offline честен.
class _FakeBridge:
    def background_info(self):
        return {"due": False, "running": False}


def test_bg_status_offline_honest():
    win = _make_win()
    try:
        win._bridge = _FakeBridge()
        win._settings.economy_mode = "hybrid"
        win._update_bg_status()
        check("следующая через <12 ч" in win.bg_status_label.text(),
              "hybrid: прежнее честное «не требуется»: %s"
              % win.bg_status_label.text())
        win._settings.economy_mode = "offline"
        win._update_bg_status()
        txt = win.bg_status_label.text()
        check("приостановлена" in txt and "следующая через" not in txt,
              "offline: «приостановлена», без обещания таймера: %s" % txt)
        check("без сети" in txt, "offline: назван режим: %s" % txt)
        # смена режима через комбо «Настройки» обновляет метку сразу
        win._settings.economy_mode = "hybrid"
        win._update_bg_status()
        check("приостановлена" not in win.bg_status_label.text(),
              "обратный переход: обещание вернулось")
    finally:
        win.close()


# 6) пользовательские строки F1 — без внутреннего жаргона.
def test_f1_strings_without_jargon():
    from app.update_check import NOT_CONFIGURED_MESSAGE
    msg = NOT_CONFIGURED_MESSAGE % "1.2.0"
    for bad in ("tools/publish", "LOCALAPPDATA", "settings.json",
                "publish_update_meta"):
        check(bad not in msg, "NOT_CONFIGURED_MESSAGE без «%s»" % bad)
    check("37. Проверка обновлений" in msg,
          "NOT_CONFIGURED_MESSAGE отсылает к теме 37")
    win = _make_win()
    try:
        win._settings.update_check_url = ""
        win._update_check_status_label()
        txt = win.update_check_status.text()
        for bad in ("update_check_url", "settings.json"):
            check(bad not in txt, "строка состояния F1 без «%s»: %s" % (bad, txt))
        check("37. Проверка обновлений" in txt,
              "строка состояния F1 ссылается на тему 37: %s" % txt)
    finally:
        win.close()


# 8) гайд 17.14 согласован с фактами market_store.py (14 снимков / 30 дней).
def test_guide_history_facts():
    html = (ROOT / "guide" / "beginner-guide.html").read_text(encoding="utf-8")
    store = (ROOT / "tools" / "sync" / "market_store.py").read_text(
        encoding="utf-8")
    check("_HISTORY_KEEP = 14" in store and "_HISTORY_MAX_AGE_DAYS = 30"
          in store, "факты market_store.py: 14 снимков / 30 дней")
    check("14 последних снимков на пару система — станция — товар "
          "и не старше 30 дней" in html,
          "гайд 17.14: формулировка приведена к фактам")
    check("~14 снимков" not in html and "не старше двух недель" not in html,
          "гайд: старой формулировки («~14 снимков», «двух недель») нет")


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    failures = 0
    for t in tests:
        try:
            t()
            print("ok:", t.__name__)
        except AssertionError as exc:
            failures += 1
            print("FAIL:", t.__name__, exc)
    print("test_evening_n4_ux: %d checks, %d failures" % (CHECKS, failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())