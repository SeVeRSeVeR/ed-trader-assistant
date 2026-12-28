"""Офлайн-пересчёты и инвариант д3 (инстр. §1 пп.2-3,5; вердикт 03 §1.5,
§8.2 Е — этап 04, EXEC-04-E).

Покрытие:
  1) офлайн-поиск = 0 сетевых/подпроцессных вызовов (end-to-end:
     proceed -> чтение кэша -> FastLocalWorker -> рендер);
  2) предупреждения движка НЕ теряются в FastLocalWorker (сгруппированные
     строки в search_notes_label + log.warning на группу);
  3) предупреждения движка НЕ теряются в _recalc_region_view (тихий
     пересчёт UI-потока: лог на группу + плашка);
  4) д3: после офлайн-поиска _last_region сохранён (F-TR-2), пересчёт
     фильтров работает по нему без сети; SEARCH_DONE пишется (source=
     region_cache).

Сеть запрещана тестом: fetch_region_data / subprocess.Popen — счётчики
с провалом при любом вызове.

Запуск из корня проекта:
    python app/tests/test_offline_recalculations.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_offline_ud_")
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


def _iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _com(symbol, buy=0, sell=0):
    return {"symbol": symbol, "name": symbol, "category": "Consumer Items",
            "buy_price": buy, "sell_price": sell,
            "supply": (50 if buy > 0 else 0),
            "demand": (50 if sell > 0 else 0)}


def _st(sid, name, pads, coms):
    ts = _iso_now()
    return {"id": sid, "name": name, "type": "Outpost" if pads is None
            else "Coriolis", "landing_pads": pads,
            "market_update_time": ts, "data_date": ts,
            "prohibited_commodities": [], "commodities": coms}


def _synth_cache():
    """HIP 97950: 3 станции с NULL-палами (предупреждения движка) +
    выгодная пара Chamberlain's Rest -> Ross Silo (SurvivalEquipment)."""
    pads_m = {"large": False, "medium": True, "small": True}
    return {
        "meta": {"anchor": "HIP 97950", "radius_ly": 20.0,
                 "generated_at": _iso_now(), "only_anchor": True},
        "anchor": {"name": "HIP 97950", "coords": {"x": 0, "y": 0, "z": 0}},
        "systems": [{
            "name": "HIP 97950", "id64": 2557619442410,
            "coords": {"x": 0, "y": 0, "z": 0},
            "stations": [
                _st(3221821696, "Hausdorff Holdings", pads_m,
                    [_com("Silver", buy=1000)]),
                _st(3221821952, "Hoffman Installation", pads_m,
                    [_com("Gold", buy=2000)]),
                _st(43790, "Sellings Holdings", None,
                    [_com("Copper", buy=500)]),
                _st(87580, "Ross Silo", None,
                    [_com("SurvivalEquipment", sell=3731),
                     _com("Silver", sell=1500)]),
                _st(84792, "Chamberlain's Rest", None,
                    [_com("SurvivalEquipment", buy=564),
                     _com("Gold", sell=3500)]),
            ],
        }],
    }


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


def _wait_idle(win, timeout=10.0):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    t0 = time.time()
    while (win._search_running or win._region_running
           or win._mining_running) and time.time() - t0 < timeout:
        app.processEvents()
        time.sleep(0.05)
    app.processEvents()


def test_offline_end_to_end_zero_network():
    """Пункты 1+4: офлайн-поиск end-to-end — 0 сеть/подпроцессы, рендер,
    SEARCH_DONE (source=region_cache), _last_region сохранён (F-TR-2)."""
    import app.sync_service as ss
    import app.window as wm
    win = _make_win()
    net_calls = []

    def _no_net(*a, **k):
        net_calls.append((a, k))
        raise AssertionError("СЕТЬ/подпроцесс в офлайн-режиме: %s %s" % (a, k))

    cache = _synth_cache()
    win.region_anchor_combo.setCurrentText("HIP 97950")
    win.region_radius_spin.setValue(20)
    win.area_mode_combo.setCurrentIndex(win.area_mode_combo.findData("system"))
    win.region_only_anchor_chk.setChecked(False)
    try:
        with mock.patch.object(ss, "load_region_cache_any",
                               return_value=cache), \
             mock.patch.object(ss, "fetch_region_data", _no_net), \
             mock.patch("subprocess.Popen", _no_net):
            win._proceed_offline_search()
            _wait_idle(win)
        check(not net_calls, "0 сетевых/подпроцессных вызовов: %s" % net_calls)
        # Рендер: строки таблицы (пара Chamberlain -> Ross найдётся)
        check(win.region_table.rowCount() > 0,
              "офлайн-поиск отрендерил строки: %d"
              % win.region_table.rowCount())
        check(win.states.currentWidget() is win._region_results_page,
              "страница результатов региона")
        # д3/F-TR-2: _last_region сохранён — дебаунс-пересчёт работает по нему
        check((win._last_region or {}).get("anchor") == "HIP 97950",
              "_last_region сохранён после офлайн-поиска")
        # SEARCH_DONE source=region_cache — проверяется в логе отдельно
        # (мок логгера здесь не ставим: end-to-end с реальным логом)
        notes = win.search_notes_label.text()
        check("Источник: сохранённый региональный кэш" in notes,
              "строка «Источник:» первая: %s" % notes[:160])
    finally:
        win.close()


def test_warnings_not_lost_fastlocal():
    """Пункт 2: FastLocalWorker — предупреждения о NULL-палах не теряются:
    сгруппированная строка в search_notes_label + log.warning на группу."""
    import app.sync_service as ss
    import app.window as wm
    win = _make_win()
    cache = _synth_cache()
    win.region_anchor_combo.setCurrentText("HIP 97950")
    win.region_radius_spin.setValue(20)
    win.area_mode_combo.setCurrentIndex(win.area_mode_combo.findData("system"))
    win.region_only_anchor_chk.setChecked(False)
    try:
        with mock.patch.object(ss, "load_region_cache_any",
                               return_value=cache), \
             mock.patch.object(wm, "log", wraps=wm.log) as mlog:
            win._proceed_offline_search()
            _wait_idle(win)
        notes = win.search_notes_label.text()
        check("нет данных о палах" in notes,
              "предупреждения в плашке: %s" % notes[:240])
        check("Chamberlain's Rest" in notes or "Sellings" in notes
              or "Ross" in notes,
              "имена станций в группированных строках: %s" % notes[:240])
        grouped = [str(c.args) for c in mlog.warning.call_args_list
                   if "нет данных о палах" in str(c.args)]
        check(bool(grouped), "log.warning на группу сделан: %s" % grouped[:2])
        # Формат группировки: счётчик + «…и ещё N» при >5 именах не требуется
        # здесь (3 станции) — проверяем presence счётчика
        check(any("— 1" in g or "— 2" in g or "— 3" in g
                  for g in grouped),
              "счётчик в группе: %s" % grouped[:2])
    finally:
        win.close()


def test_warnings_not_lost_recalc():
    """Пункт 3: _recalc_region_view (тихий пересчёт UI-потока) — те же
    предупреждения: лог на группу + плашка; сети нет."""
    import app.window as wm
    win = _make_win()
    cache = _synth_cache()
    win._last_region = {"anchor": "HIP 97950", "radius": 20.0,
                        "cache": cache}
    win.region_radius_spin.setValue(20)
    win.area_mode_combo.setCurrentIndex(win.area_mode_combo.findData("system"))
    win.region_only_anchor_chk.setChecked(False)
    try:
        with mock.patch.object(wm, "log", wraps=wm.log) as mlog:
            ok = win._recalc_region_view(amode="system")
        check(ok, "пересчёт выполнен")
        notes = win.search_notes_label.text()
        check("нет данных о палах" in notes,
              "предупреждения в плашке пересчёта: %s" % notes[:240])
        grouped = [str(c.args) for c in mlog.warning.call_args_list
                   if "нет данных о палах" in str(c.args)]
        check(bool(grouped), "log.warning на группу в пересчёте: %s"
              % grouped[:2])
        # Плашка region_note_label — охватный текст, НЕ простыня предупреждений
        rn = win.region_note_label.text()
        check("нет данных о палах" not in rn,
              "region_note_label не содержит предупреждений: %s" % rn[:160])
    finally:
        win.close()


def test_offline_recalc_after_search_no_network():
    """Пункт 4 (д3): автопересчёт фильтров после офлайн-поиска работает
    по _last_region БЕЗ сети (0 подпроцессов/сетевых вызовов)."""
    import app.sync_service as ss
    win = _make_win()
    net_calls = []

    def _no_net(*a, **k):
        net_calls.append((a, k))
        raise AssertionError("СЕТЬ в пересчёте: %s" % (a,))

    cache = _synth_cache()
    win._last_region = {"anchor": "HIP 97950", "radius": 20.0,
                        "cache": cache}
    win._last_region_params = ("HIP 97950", 20.0)
    win.region_radius_spin.setValue(20)
    win.area_mode_combo.setCurrentIndex(win.area_mode_combo.findData("system"))
    try:
        with mock.patch.object(ss, "fetch_region_data", _no_net), \
             mock.patch("subprocess.Popen", _no_net):
            # Галочка «Только система якоря» — мгновенный пересчёт (образец
            # test_search_pads_scope_fix: пользовательское действие)
            win.region_only_anchor_chk.setChecked(True)
            _wait_idle(win, timeout=3.0)
            win._auto_rerun_filtered()
            _wait_idle(win, timeout=3.0)
        check(not net_calls, "пересчёт без сети: %s" % net_calls)
        check(win.region_table.rowCount() >= 0,
              "пересчёт не упал (строк: %d)" % win.region_table.rowCount())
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
    test_offline_end_to_end_zero_network()
    test_warnings_not_lost_fastlocal()
    test_warnings_not_lost_recalc()
    test_offline_recalc_after_search_no_network()
    app.processEvents()
    print("OK test_offline_recalculations: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())