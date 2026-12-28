"""Токен-гонка уведомления о долгом поиске + офлайн-уведомление
(вердикт 03 §5.2, этап 04, EXEC-04-E).

Покрытие (§5.2 тесты 1-5 + инстр. §1 п.4):
  1) старый токен -> баллуна нет, _search_t0 НОВОГО поиска не сброшен;
  2) совпал токен + >= SEARCH_NOTIFY_MIN_S -> баллун (регресс);
  3) устаревший quick-check (чужой seq) -> _region_running/кнопка нового
     поиска не тронуты (побочные эффекты ПОСЛЕ seq-guard);
  4) офлайн > порога -> баллун (обе ветки: пусто/найдено);
  5) в гибриде _on_fast_local_finished баллуна НЕ даёт;
  6) сценарий инстр. §1 п.4: запуск A затем B — финал старого A не шлёт
     чужой баллун и не гасит маркер B; финал B — ровно один баллун.

Запуск из корня проекта:
    python app/tests/test_search_notify_token.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_notifytoken_ud_")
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
    win.show()
    app.processEvents()
    t0 = time.time()
    while (win._search_running or win._region_running
           or win._mining_running) and time.time() - t0 < 10:
        app.processEvents()
        time.sleep(0.05)
    app.processEvents()
    msgs = []
    win.region_tray_message.connect(lambda t, x: msgs.append((t, x)))
    return win, msgs


def test_stale_token_silent_and_marker_kept():
    """Пункт 1 + 6 (часть A): запуск A (токен 4), затем B (токен 5, маркер
    _search_t0 поставлен). Финал старого A с токеном 4 — молчит и НЕ гасит
    маркер нового поиска B."""
    win, msgs = _make_win()
    try:
        # Поиск A завершился (токен 4), затем запущен поиск B (токен 5)
        win._search_token = 5
        win._search_t0 = time.monotonic() - 10.0  # маркер поиска B (> порога)
        win._notify_long_search_finished("Финал старого поиска", token=4)
        check(not msgs, "старый токен — баллуна нет: %s" % msgs)
        check(win._search_t0 is not None,
              "маркер НОВОГО поиска не сброшен чужим финалом")
        # Финал B с совпавшим токеном — ровно один баллун
        win._notify_long_search_finished("Контрактов найдено: 5", token=5)
        check(len(msgs) == 1, "финал B — один баллун: %s" % msgs)
        check("Контрактов найдено: 5" in msgs[0][1],
              "текст баллуна B: %s" % (msgs[0],))
        check(win._search_t0 is None, "маркер сброшен после финала B")
        # Повторный вызов без маркера — без дубля (регресс 28.12)
        win._notify_long_search_finished("дубль", token=5)
        check(len(msgs) == 1, "повтор без маркера — без дубля")
    finally:
        win.close()


def test_token_match_below_threshold():
    """Пункт 2 (регресс): токен совпал, но поиск короче порога — молчим."""
    win, msgs = _make_win()
    try:
        win._search_token = 1
        win._search_t0 = time.monotonic() - 2.0  # < SEARCH_NOTIFY_MIN_S
        win._notify_long_search_finished("Контрактов найдено: 1", token=1)
        check(not msgs, "короткий поиск — без уведомления")
        check(win._search_t0 is None, "маркер сброшен даже без баллуна")
    finally:
        win.close()


def test_stale_quick_check_does_not_touch_new_state():
    """Пункт 3: устаревший quick-check (чужой seq) нового поиска НЕ трогает:
    _region_running, блокировку кнопки и индикатор (побочные эффекты после
    seq-guard — вердикт §5.2 п.7)."""
    win, msgs = _make_win()
    try:
        # Новый поиск идёт: seq=7,region_running, кнопка заблокирована
        win._quick_seq = 7
        win._region_running = True
        win.region_search_btn.setEnabled(False)
        # Устаревший результат quick-check поиска с seq=6
        win._on_quick_check_finished({"seq": 6, "status": "ok",
                                      "loops_items": []})
        check(win._region_running is True,
              "_region_running нового поиска не тронут устаревшим финалом")
        check(not win.region_search_btn.isEnabled(),
              "кнопка нового поиска остаётся заблокированной")
        # Актуальный seq — побочные эффекты срабатывают
        win._on_quick_check_finished({"seq": 7, "status": "ok",
                                      "loops_items": []})
        check(win._region_running is False,
              "актуальный quick-check завершил поиск")
        check(win.region_search_btn.isEnabled(),
              "кнопка разблокирована актуальным финалом")
    finally:
        win.close()


def test_offline_notifications_both_branches():
    """Пункт 4: офлайн > порога -> баллун в обеих ветках: пусто (нет кэша)
    и найдено (контракты)."""
    win, msgs = _make_win()
    try:
        # --- Ветка «пусто»: нет сохранённого кэша
        win._quick_mode_snapshot = "offline"
        win._search_token += 1
        win._quick_token = win._search_token
        win._search_t0 = time.monotonic() - 10.0
        win._offline_read_ctx = {"anchor": "HIP 97950", "radius": 20.0,
                                 "only_anchor": False,
                                 "area_mode": "anchor", "area_jumps": 3,
                                 "cfg": None}
        win._on_offline_cache_read({"seq": win._quick_seq, "cache": None})
        check(any("сохранённых данных нет" in x for _t, x in msgs),
              "офлайн-пусто: баллун «сохранённых данных нет»: %s" % msgs)
        # --- Ветка «найдено»: FastLocalWorker с контрактами
        from app.window import _RegionRow

        class _O:
            pass

        o = _O()
        o.commodity_name = "Silver"
        o.symbol = "Silver"
        o.category = "Metals"
        o.contraband = "ok"
        o.buy_system_name = "HIP 97950"
        o.buy_station_name = "Hausdorff Holdings"
        o.sell_system_name = "HIP 97950"
        o.sell_station_name = "Ross Silo"
        o.margin_pct = 50.0
        o.volume_t = 2
        o.profit_cr = 1000
        o.hops = 0
        o.distance_ly = 0.0
        o.time_min = 5.0
        o.cr_per_h = 12000.0
        o.data_age_h = 1.0
        o.age_flag = "fresh"
        msgs.clear()
        win._search_token += 1
        win._quick_token = win._search_token
        win._search_t0 = time.monotonic() - 10.0
        win._region_running = False
        win._quick_running = False
        win.region_search_btn.setEnabled(True)
        result = {
            "seq": win._quick_seq, "status": "ok", "error": "",
            "stale_hint": 0, "warnings": [], "cache": None,
            "anchor": "HIP 97950", "radius_ly": 20.0,
            "only_anchor": False, "area_mode": "anchor", "area_jumps": 3,
            "intra_fallback": False, "intra_hidden": 0,
            "fast_local": True, "age_hidden": None, "buy_point": None,
            "offers": [_RegionRow(o, 1000, 2000)],
        }
        win._on_fast_local_finished(result)
        check(any("Контрактов найдено: 1" in x for _t, x in msgs),
              "офлайн-найдено: баллун «Контрактов найдено: 1»: %s" % msgs)
    finally:
        win.close()


def test_hybrid_no_notify_from_phase0():
    """Пункт 5: в гибриде _on_fast_local_finished (фаза 0) баллуна НЕ даёт —
    финал гибрида приходит от quick-check (фаза 1/2)."""
    win, msgs = _make_win()
    try:
        from app.window import _RegionRow

        class _O:
            pass

        o = _O()
        o.commodity_name = "Gold"
        o.symbol = "Gold"
        o.category = "Metals"
        o.contraband = "ok"
        o.buy_system_name = "HIP 97950"
        o.buy_station_name = "Hoffman Installation"
        o.sell_system_name = "HIP 97950"
        o.sell_station_name = "Chamberlain's Rest"
        o.margin_pct = 75.0
        o.volume_t = 2
        o.profit_cr = 3000
        o.hops = 0
        o.distance_ly = 0.0
        o.time_min = 5.0
        o.cr_per_h = 36000.0
        o.data_age_h = 1.0
        o.age_flag = "fresh"
        win._quick_mode_snapshot = "hybrid"
        win._search_token += 1
        win._quick_token = win._search_token
        win._search_t0 = time.monotonic() - 10.0
        win._region_running = False
        win._quick_running = True  # фаза 1 ещё идёт
        result = {
            "seq": win._quick_seq, "status": "ok", "error": "",
            "stale_hint": 0, "warnings": [], "cache": None,
            "anchor": "HIP 97950", "radius_ly": 20.0,
            "only_anchor": False, "area_mode": "anchor", "area_jumps": 3,
            "intra_fallback": False, "intra_hidden": 0,
            "fast_local": True, "age_hidden": None, "buy_point": None,
            "offers": [_RegionRow(o, 1000, 3500)],
        }
        win._on_fast_local_finished(result)
        check(not msgs, "гибрид: фаза 0 не шлёт баллун: %s" % msgs)
        check(win._search_t0 is not None,
              "гибрид: маркер долгого поиска НЕ сброшен фазой 0 "
              "(сбросит финал quick-check)")
    finally:
        win.close()


def test_proceed_offline_sets_token_and_t0():
    """Инстр. §1 п.4 (запуск): _proceed_offline_search фиксирует токен и
    маркер _search_t0 (пустой кэш -> ранняя пустая страница без падения)."""
    win, msgs = _make_win()
    try:
        tok_before = win._search_token
        win._proceed_offline_search()
        check(win._search_token == tok_before + 1,
              "проceed offline: токен инкрементирован")
        check(win._quick_token == win._search_token,
              "проceed offline: _quick_token == _search_token")
        check(win._search_t0 is not None,
              "проceed offline: маркер _search_t0 поставлен")
        # Воркер чтения кэша завершится пустотой (кэша нет) — дождаться
        from PySide6.QtWidgets import QApplication
        application = QApplication.instance()
        t0 = time.time()
        while win._region_running and time.time() - t0 < 10:
            application.processEvents()
            time.sleep(0.05)
        check(not win._region_running, "офлайн-чтение завершилось")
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
    test_stale_token_silent_and_marker_kept()
    test_token_match_below_threshold()
    test_stale_quick_check_does_not_touch_new_state()
    test_offline_notifications_both_branches()
    test_hybrid_no_notify_from_phase0()
    test_proceed_offline_sets_token_and_t0()
    app.processEvents()
    print("OK test_search_notify_token: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())