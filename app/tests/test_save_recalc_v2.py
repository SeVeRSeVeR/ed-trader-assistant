"""DEF-021 (вердикт 04 §3 + §6.4, GAPS-M5-2): «Сохранить» НЕ вырывает
пользователя со страницы v2-результатов.

Дословная ветка вердикта (§6.4): «если перед сохранением актуальной была
страница v2-результатов -> _recalc_region_view() (сети 0), run_search() НЕ
вызывается; иначе — run_search() как сейчас; если _last_region отсутствует
-> run_search()». Тултип save_btn — tooltip_updated_fix_04: что именно
пересчитывается при сохранении.

Кейсы (карточка DEF-021):
  1) v2-поиск (мок-кэш, радиус) -> строки видны -> вкладка «Настройки» ->
     изменить капитал -> save_btn.click(): спай _recalc_region_view == 1;
     run_search НЕ вызван; капитал подхвачен (_load_filters синхронизирует
     capital_edit до пересчёта);
  2) «v2 не показана» (другая страница, _last_region есть): статус-текст
     содержит честную фразу «таблица «От текущей точки» обновится при
     следующем поиске»; _recalc_region_view не вызывался;
  3) v2-страница актуальна, но _last_region отсутствует: recalc вернул
     False -> run_search() как сейчас;
  4) сеть: 0 вызовов (tripwire subprocess) во всех кейсах;
  5) тултип save_btn — пересчёт видимой выдачи (регион — по локальному
     кэшу без сети; контрактный поиск — полным поиском).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_save_recalc_v2.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_save_recalc_ud_")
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


class _CountingSubprocess:
    """Модуль-заглушка sync_service.subprocess: любой вызов = сетевой
    вызов; raise — случайный запуск падает громко. TimeoutExpired —
    НАСТОЯЩИЙ класс subprocess (sync_service ловит его в except-ветках)."""
    PIPE = -1
    STDOUT = -1
    TimeoutExpired = subprocess.TimeoutExpired

    def __init__(self, counter):
        self._counter = counter

    def run(self, *a, **k):
        self._counter.append(("run", a[:2]))
        raise AssertionError("сетевой подпроцесс вызван: %s" % (a[:2],))

    def Popen(self, *a, **k):
        self._counter.append(("Popen", a[:2]))
        raise AssertionError("Popen вызван: %s" % (a[:2],))


def _isolated_sync(td):
    from app import sync_service
    calls = []
    orig = (sync_service.ROOT, sync_service.STATE_FILE,
            sync_service.subprocess)
    sync_service.ROOT = Path(td)
    sync_service.STATE_FILE = Path(td) / "sync_state.json"
    sync_service.subprocess = _CountingSubprocess(calls)

    def restore():
        (sync_service.ROOT, sync_service.STATE_FILE,
         sync_service.subprocess) = orig
    return calls, restore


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
    """Выгодная пара Chamberlain's Rest -> Ross Silo (образцом
    test_offline_recalculations._synth_cache)."""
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
    return win, app


def _spies(win):
    """Спай _recalc_region_view (делегирование реальному) + run_search."""
    recalc_calls: list = []
    search_calls: list = []
    orig_recalc = win._recalc_region_view
    orig_search = win.run_search

    def _recalc(*a, **kw):
        recalc_calls.append(1)
        return orig_recalc(*a, **kw)

    win._recalc_region_view = _recalc
    win.run_search = lambda *a, **kw: search_calls.append(1)

    def restore():
        win._recalc_region_view = orig_recalc
        win.run_search = orig_search
    return recalc_calls, search_calls, restore


def _prepare_v2(win, app):
    """v2-страница актуальна: _last_region с кэшем + строки отрендерены."""
    idx = win.area_mode_combo.findData("system")
    check(idx >= 0, "area_mode «system» есть в комбо")
    win.area_mode_combo.setCurrentIndex(idx)
    win._last_region = {"anchor": "HIP 97950", "radius": 20.0,
                        "cache": _synth_cache()}
    win._last_region_params = ("HIP 97950", 20.0)
    win.states.setCurrentWidget(win._region_results_page)
    ok = win._recalc_region_view()
    app.processEvents()
    return ok


def test_save_recalc_v2_page():
    """Кейс 1: v2-страница актуальна -> save пересчитывает v2 (recalc==1),
    run_search НЕ вызывается; капитал подхвачен."""
    win, app = _make_win()
    with tempfile.TemporaryDirectory() as td:
        calls, restore_sync = _isolated_sync(td)
        ok = _prepare_v2(win, app)
        check(ok and win._region_offers,
              "преусловие: v2-строки отрендерены (ok=%s, rows=%d)"
              % (ok, len(win._region_offers)))
        recalc_calls, search_calls, restore_spies = _spies(win)
        try:
            win.tabs.setCurrentWidget(win.settings_tab)
            win.set_capital_edit.setText("777777")
            win.save_btn.click()
            app.processEvents()
            check(recalc_calls == [1],
                  "v2-страница: _recalc_region_view вызван %d раз (ожидание "
                  "1)" % len(recalc_calls))
            check(search_calls == [],
                  "v2-страница: run_search вызван %d раз (не должен — "
                  "выдёргивает со страницы v2)" % len(search_calls))
            check(win._settings.capital_cr == 777777,
                  "капитал сохранён: %s" % win._settings.capital_cr)
            check(win.capital_edit.text() == "777777",
                  "капитал подхвачен в capital_edit (пересчёт взял новый "
                  "капитал): %r" % win.capital_edit.text())
            check(not calls, "сеть: 0 вызовов: %s" % calls)
        finally:
            restore_spies()
            restore_sync()
            win.tabs.setCurrentWidget(win.search_tab)
            win.close()


def test_save_honest_status_when_v2_not_current():
    """Кейс 2: v2 не показана (другая страница), _last_region есть ->
    статус-текст с честной фразой; recalc НЕ вызывался."""
    win, app = _make_win()
    with tempfile.TemporaryDirectory() as td:
        calls, restore_sync = _isolated_sync(td)
        ok = _prepare_v2(win, app)
        check(ok, "преусловие: v2-строки отрендерены")
        # «v2 не показана»: текущая страница — v1-результаты
        win.states.setCurrentWidget(win._results_page)
        win._last_region = {"anchor": "HIP 97950", "radius": 20.0,
                            "cache": _synth_cache()}
        recalc_calls, search_calls, restore_spies = _spies(win)
        try:
            win.tabs.setCurrentWidget(win.settings_tab)
            win.save_btn.click()
            app.processEvents()
            status = win.settings_status.text()
            check("обновится при следующем поиске" in status,
                  "честная фраза в статусе отсутствует: %r" % status[:200])
            check(recalc_calls == [],
                  "v2 не показана: _recalc_region_view вызван %d раз"
                  % len(recalc_calls))
            check(len(search_calls) == 1,
                  "v2 не показана: run_search как сейчас (%d)"
                  % len(search_calls))
            check(not calls, "сеть: 0 вызовов: %s" % calls)
        finally:
            restore_spies()
            restore_sync()
            win.tabs.setCurrentWidget(win.search_tab)
            win.close()


def test_save_no_last_region_runs_search():
    """Кейс 3: v2-страница актуальна, но _last_region отсутствует ->
    recalc вернул False -> run_search() как сейчас."""
    win, app = _make_win()
    with tempfile.TemporaryDirectory() as td:
        calls, restore_sync = _isolated_sync(td)
        win._last_region = None
        win.states.setCurrentWidget(win._region_results_page)
        recalc_calls, search_calls, restore_spies = _spies(win)
        try:
            win.tabs.setCurrentWidget(win.settings_tab)
            win.save_btn.click()
            app.processEvents()
            check(len(recalc_calls) == 1,
                  "recalc попробован (вернул False без кэша): %d"
                  % len(recalc_calls))
            check(len(search_calls) == 1,
                  "_last_region отсутствует -> run_search как сейчас: %d"
                  % len(search_calls))
            check(not calls, "сеть: 0 вызовов: %s" % calls)
        finally:
            restore_spies()
            restore_sync()
            win.tabs.setCurrentWidget(win.search_tab)
            win.close()


def test_save_btn_tooltip_updated():
    """tooltip_updated_fix_04: тултип save_btn называет пересчёт видимой
    выдачи (регион — по локальному кэшу без сети; контрактный поиск —
    полным поиском); стандарт тултипов ≤450 зн."""
    win, app = _make_win()
    try:
        tip = win.save_btn.toolTip()
        flat = tip.replace("\u200b", "").replace("\n", "")
        check(("пересчитывает" in flat or "пересчитать" in flat)
              and "видимую выдачу" in flat,
              "тултип: пересчёт видимой выдачи назван: %r" % flat[:200])
        check("кэшу" in flat and "сети" in flat,
              "тултип: регион — по локальному кэшу без сети: %r"
              % flat[:200])
        check(len(flat) <= 450, "тултип ≤450 зн.: %d" % len(flat))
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
    test_save_recalc_v2_page()
    test_save_honest_status_when_v2_not_current()
    test_save_no_last_region_runs_search()
    test_save_btn_tooltip_updated()
    app.processEvents()
    print("OK test_save_recalc_v2: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())