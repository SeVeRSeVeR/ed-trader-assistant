"""Логирование завершений поиска: строка SEARCH_DONE (вердикт 03 §8.5,
этап 04, EXEC-04-E).

Покрытие (§8.5 + §9.2):
  1) N>0 — одна строка log.info SEARCH_DONE со ВСЕМИ полями шаблона
     (mode/source/anchor/radius/area_mode/only_anchor/age_filter/min_profit/
     min_margin/buy_point/N);
  2) N=0 — строка пишется ВСЕГДА, включая ранние return:
     v1 (no_data / stale_hint=N), регион (no_data / stale_hint=N),
     быстрый путь (no_data), offline без кэша (no_cache);
  3) ошибка — SEARCH_DONE reason=error + additional log.warning;
  4) в гибриде один SEARCH_DONE на поиск (от фазы 0; quick-check не дублирует);
  5) состояние фильтра товара в строку НЕ входит (§2.5).

Мок логгера: unittest.mock.patch на app.window.log.

Запуск из корня проекта:
    python app/tests/test_search_completion_log.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_searchlog_ud_")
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
    return win


def _log_lines(mlog, prefix="SEARCH_DONE:"):
    # log.info вызывается как log.info("%s", line) — ищем строку среди args
    out = []
    for c in mlog.info.call_args_list:
        for a in c.args:
            s = str(a)
            if s.startswith(prefix):
                out.append(s)
                break
    return out


def _fake_region_offer(age_flag="fresh"):
    class _FakeOffer:
        commodity_name = "Silver"
        symbol = "Silver"
        category = "Metals"
        contraband = "ok"
        buy_system_name = "HIP 97950"
        buy_station_name = "Hausdorff Holdings"
        sell_system_name = "HIP 97950"
        sell_station_name = "Ross Silo"
        margin_pct = 50.0
        unit_margin_cr = 500.0
        volume_t = 2
        profit_cr = 1000
        hops = 0
        distance_ly = 0.0
        time_min = 5.0
        cr_per_h = 12000.0
        data_age_h = 1.0
        source = "region"
    o = _FakeOffer()
    o.age_flag = age_flag
    return o


class _CtxBase:
    """Общий контекст поиска для тестов (§8.5 поля)."""

    @staticmethod
    def ctx(source, **kw):
        base = {
            "source": source, "anchor": "HIP 97950", "radius": 20.0,
            "area_mode": "system", "only_anchor": False,
            "age_on": True, "age_val": 24.0,
            "min_profit": 100, "min_margin": 5.0,
            "mode": "hybrid",
        }
        base.update(kw)
        return base


def test_v1_search_done_all_fields():
    """Пункт 1: v1 N>0 — все поля шаблона; N=0 — reason; ошибка — reason=error."""
    import app.window as wm
    win = _make_win()
    try:
        win._v1_search_ctx = _CtxBase.ctx(source="eddb", area_mode="-", radius=0.0,
            anchor="Sol")
        # --- N>0
        offers = []

        class _O:
            pass

        o = _O()
        o.__dict__.update({
            "commodity_name": "Silver", "symbol": "Silver",
            "category": "Metals", "contraband": "ok",
            "buy_station_name": "A", "sell_station_name": "B",
            "buy_station_id": 1, "sell_station_id": 2,
            "margin_pct": 10.0, "unit_margin_cr": 100.0, "volume_t": 2,
            "profit_cr": 200, "hops": 0, "distance_ly": None,
            "time_min": 5.0, "cr_per_h": 2400.0, "data_age_h": 1.0,
            "age_flag": "fresh", "source": "test"})
        offers.append(o)
        with mock.patch.object(wm, "log", mock.Mock()) as mlog:
            win._on_search_finished(offers, "", 0, None)
        lines = _log_lines(mlog)
        check(len(lines) == 1, "одна SEARCH_DONE строка: %s" % lines)
        line = lines[0]
        for field in ("mode=hybrid", "source=eddb", "anchor=Sol",
                      "radius=0", "area_mode=-", "only_anchor=0",
                      "age_filter=24 h", "min_profit=100", "min_margin=5",
                      "buy_point=any", "N=1"):
            check(field in line, "поле %s в строке: %s" % (field, line))
        check("reason=" not in line, "N>0 — без reason")
        # --- N=0 со stale_hint
        with mock.patch.object(wm, "log", mock.Mock()) as mlog:
            win._on_search_finished([], "", 7, None)
        lines = _log_lines(mlog)
        check(len(lines) == 1 and "N=0" in lines[0]
              and "reason=stale_hint=7" in lines[0],
              "N=0 + stale_hint: %s" % lines)
        # --- N=0 без stale_hint
        with mock.patch.object(wm, "log", mock.Mock()) as mlog:
            win._on_search_finished([], "", 0, None)
        lines = _log_lines(mlog)
        check(len(lines) == 1 and "reason=no_data" in lines[0],
              "N=0 без подсказки: %s" % lines)
        # --- ошибка
        with mock.patch.object(wm, "log", mock.Mock()) as mlog:
            win._on_search_finished([], "битый cfg", 0, None)
        lines = _log_lines(mlog)
        check(len(lines) == 1 and "reason=error" in lines[0],
              "ошибка: SEARCH_DONE reason=error: %s" % lines)
        check(any("ошибкой" in str(c.args) for c in mlog.warning.call_args_list),
              "ошибка: additional log.warning")
        # --- фильтр возраста выключен: age_filter=off
        win._v1_search_ctx = _CtxBase.ctx(source="eddb", area_mode="-", radius=0.0,
            anchor="Sol", age_on=False)
        with mock.patch.object(wm, "log", mock.Mock()) as mlog:
            win._on_search_finished(offers, "", 0, None)
        lines = _log_lines(mlog)
        check("age_filter=off" in lines[0], "фильтр выкл: age_filter=off")
        # --- фильтр товара в строку НЕ входит (§2.5)
        win._commodity_filter_text = "silver"
        with mock.patch.object(wm, "log", mock.Mock()) as mlog:
            win._on_search_finished(offers, "", 0, None)
        lines = _log_lines(mlog)
        check("silver" not in lines[0].lower()
              and "фильтр товара" not in lines[0],
              "состояние фильтра товара в SEARCH_DONE не участвует: %s"
              % lines[0])
    finally:
        win._commodity_filter_text = ""
        win.close()


def test_region_search_done():
    """Регион: SEARCH_DONE при N>0 и при N=0 (ранний return), ошибка —
    reason=error."""
    import app.window as wm
    from app.window import _RegionRow
    win = _make_win()
    try:
        win._v2_search_ctx = _CtxBase.ctx("region_cache")
        row = _RegionRow(_fake_region_offer(), 1000, 2000)
        result = {
            "status": "cache_hit", "offers": [row], "error": "",
            "stale_hint": 0, "warnings": [], "cache": None,
            "anchor": "HIP 97950", "radius_ly": 20.0,
            "only_anchor": False, "area_mode": "system", "area_jumps": 3,
            "intra_fallback": False, "intra_hidden": 0,
            "age_hidden": None, "buy_point": None,
        }
        win._region_running = False
        win.region_search_btn.setEnabled(True)
        with mock.patch.object(wm, "log", mock.Mock()) as mlog:
            win._on_region_search_finished(dict(result))
        lines = _log_lines(mlog)
        check(len(lines) == 1, "одна SEARCH_DONE: %s" % lines)
        line = lines[0]
        for field in ("source=region_cache", "anchor=HIP 97950",
                      "radius=20", "area_mode=system", "only_anchor=0",
                      "age_filter=24 h", "buy_point=any", "N=1"):
            check(field in line, "поле %s: %s" % (field, line))
        # N=0 (ранний return в пустую выдачу)
        result_empty = dict(result)
        result_empty["offers"] = []
        result_empty["stale_hint"] = 4
        with mock.patch.object(wm, "log", mock.Mock()) as mlog:
            win._on_region_search_finished(result_empty)
        lines = _log_lines(mlog)
        check(len(lines) == 1 and "N=0" in lines[0]
              and "reason=stale_hint=4" in lines[0],
              "N=0 регион: %s" % lines)
        # ошибка — до раннего return
        result_err = dict(result)
        result_err["error"] = "крах воркера"
        with mock.patch.object(wm, "log", mock.Mock()) as mlog:
            win._on_region_search_finished(result_err)
        lines = _log_lines(mlog)
        check(len(lines) == 1 and "reason=error" in lines[0],
              "ошибка региона: %s" % lines)
    finally:
        win.close()


def test_fast_and_offline_search_done():
    """Быстрый путь (фаза 0 / offline): SEARCH_DONE при N=0 (ранний return,
    reason=no_data) и N>0; offline без кэша — reason=no_cache."""
    import app.window as wm
    from app.window import _RegionRow
    win = _make_win()
    try:
        row = _RegionRow(_fake_region_offer(), 1000, 2000)
        base_result = {
            "seq": win._quick_seq, "status": "ok", "error": "",
            "stale_hint": 0, "warnings": [], "cache": None,
            "anchor": "HIP 97950", "radius_ly": 20.0,
            "only_anchor": False, "area_mode": "system", "area_jumps": 3,
            "intra_fallback": False, "intra_hidden": 0,
            "fast_local": True, "age_hidden": None, "buy_point": None,
            "offers": [row],
        }
        win._region_running = False
        win._quick_running = False
        win.region_search_btn.setEnabled(True)
        # --- hybrid фаза 0: source=fast_cache
        win._quick_mode_snapshot = "hybrid"
        win._v2_search_ctx = _CtxBase.ctx("fast_cache")
        with mock.patch.object(wm, "log", mock.Mock()) as mlog:
            win._on_fast_local_finished(dict(base_result))
        lines = _log_lines(mlog)
        check(len(lines) == 1 and "source=fast_cache" in lines[0]
              and "N=1" in lines[0], "hybrid фаза 0: %s" % lines)
        # --- offline N=0: ранний return, reason=no_data
        win._quick_mode_snapshot = "offline"
        win._v2_search_ctx = _CtxBase.ctx("region_cache")
        empty = dict(base_result)
        empty["offers"] = []
        with mock.patch.object(wm, "log", mock.Mock()) as mlog:
            win._on_fast_local_finished(empty)
        lines = _log_lines(mlog)
        check(len(lines) == 1 and "source=region_cache" in lines[0]
              and "N=0" in lines[0] and "reason=no_data" in lines[0],
              "offline N=0 (ранний return): %s" % lines)
        # --- offline без кэша: reason=no_cache
        win._offline_read_ctx = {"anchor": "HIP 97950", "radius": 20.0,
                                 "only_anchor": False, "cfg": None,
                                 "area_mode": "anchor", "area_jumps": 3}
        win._region_running = True
        with mock.patch.object(wm, "log", mock.Mock()) as mlog:
            win._on_offline_cache_read(
                {"seq": win._quick_seq, "cache": None})
        lines = _log_lines(mlog)
        check(len(lines) == 1 and "N=0" in lines[0]
              and "reason=no_cache" in lines[0],
              "offline без кэша: %s" % lines)
        # --- ошибка быстрого пути: reason=error + log.warning
        err = dict(base_result)
        err["error"] = "крах расчёта"
        with mock.patch.object(wm, "log", mock.Mock()) as mlog:
            win._on_fast_local_finished(err)
        lines = _log_lines(mlog)
        check(len(lines) == 1 and "reason=error" in lines[0],
              "ошибка быстрого пути: %s" % lines)
    finally:
        win.close()


def test_hybrid_single_search_done():
    """Пункт 4: в гибриде один SEARCH_DONE на поиск — от фазы 0; финал
    quick-check (фаза 2) НЕ дублирует строку."""
    import app.window as wm
    win = _make_win()
    try:
        win._quick_mode_snapshot = "hybrid"
        win._v2_search_ctx = _CtxBase.ctx("fast_cache")
        win._region_running = False
        win._quick_running = False
        win.region_search_btn.setEnabled(True)
        with mock.patch.object(wm, "log", mock.Mock()) as mlog:
            # Фаза 0 — пустая (кэша нет в выдаче), но SEARCH_DONE пишется
            empty = {
                "seq": win._quick_seq, "status": "ok", "error": "",
                "stale_hint": 0, "warnings": [], "cache": None,
                "anchor": "HIP 97950", "radius_ly": 20.0,
                "only_anchor": False, "area_mode": "system",
                "area_jumps": 3, "intra_fallback": False,
                "intra_hidden": 0, "fast_local": True,
                "age_hidden": None, "buy_point": None, "offers": [],
            }
            win._on_fast_local_finished(empty)
            # Фаза 2 (quick-check) — НЕ логирует SEARCH_DONE
            win._on_quick_check_finished({"seq": win._quick_seq,
                                          "status": "ok",
                                          "loops_items": []})
        lines = _log_lines(mlog)
        check(len(lines) == 1,
              "гибрид: ровно одна SEARCH_DONE (фаза 0, quick-check молчит): %s"
              % lines)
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
    test_v1_search_done_all_fields()
    test_region_search_done()
    test_fast_and_offline_search_done()
    test_hybrid_single_search_done()
    app.processEvents()
    print("OK test_search_completion_log: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())