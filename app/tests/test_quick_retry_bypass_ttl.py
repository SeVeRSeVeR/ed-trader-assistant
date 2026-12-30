"""DEF-018 (вердикт 04 §3 + §6.2 Ж-7): кнопка «Повторить онлайн-проверку»
ДЕЛАЕТ заявленное — принудительный онлайн-повтор в обход TTL-шлюза фазы 1
(one-shot-флаг _retry_bypass_ttl); phase 0 не трогается; при смене режима
экономики плашка скрывается, а retry в offline не заявляет онлайн.

Покрытие (карточка DEF-018, кейсы ДВУХВЕТОВНЫЕ D5-r1):
  1) test_retry_forces_network_call — интеграционный: hybrid, свежий fast
     кэш (~5 мин при TTL 30), мок fetch_economy_fast со счётчиком:
     обычный поиск в пределах TTL — 0 вызовов (контроль M3-TTL-001);
     клик retry — +1 вызов. ДО фикса: 0 вызовов после retry + заметка
     «Без сети: онлайн-проверка выполнялась…» (красный прогон V4);
  2) test_retry_bypass_phase1_unit — детерминированный: _quick_retry_clicked
     поднимает one-shot-флаг; _on_hybrid_cache_read потребляет его — фаза 1
     запускается (индикатор: _quick_running + QuickCheckWorker создан),
     TTL-заметка НЕ добавляется; СЛЕДУЮЩЙ обычный вход — TTL-шлюз снова
     работает (bypass только от явной кнопки);
  3) test_retry_offline_guard — offline (режим сменился после показа
     плашки): retry НЕ поднимает bypass, повторный offline-поиск + честная
     заметка «онлайн-проверка недоступна» (§6.2 б);
  4) test_mode_change_hides_plate — _on_economy_mode_changed скрывает
     quick-плашку (§6.2 а — ПЕРВИЧНЫЙ фикс пересечения 1).

Guard двойного запуска фазы 1 НЕ обходится (bypass только TTL-условия).
Сеть — ТОЛЬКО моки; subprocess tripwire (счётчик с провалом).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_quick_retry_bypass_ttl.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_retry_ttl_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_quick_activity_pairing as _tqap  # noqa: E402
from test_quick_activity_pairing import _make_win  # noqa: E402

check = _tqap.check


def _qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def wait_until(cond, timeout=10.0):
    app = _qapp()
    t0 = time.time()
    while not cond() and time.time() - t0 < timeout:
        app.processEvents()
        time.sleep(0.01)
    return cond()


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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


def _two_system_fast(seed_date):
    """Системы в форме срезов verify.stations (образец
    test_ui_economy_modes._two_system_fast)."""
    return [{
        "name": "Sol", "id64": 100, "x": 0.0, "y": 0.0, "z": 0.0,
        "stations": [{
            "id": 1, "name": "Abraham Station", "type": "Orbis",
            "landing_pads": {"large": True, "medium": True, "small": True},
            "market_update_time": seed_date, "data_date": seed_date,
            "prohibited_commodities": [], "source": "spansh_station",
            "x": 0.0, "y": 0.0, "z": 0.0,
            "commodities": [
                {"symbol": "silver", "name": "Silver", "category": "metals",
                 "buy_price": 10000, "sell_price": 12500, "demand": 0,
                 "supply": 900}]}]},
        {"name": "Alpha Centauri", "id64": 200, "x": 4.4, "y": 0.0, "z": 0.0,
         "stations": [{
             "id": 2, "name": "Daedalus", "type": "Coriolis",
             "landing_pads": {"large": True, "medium": True, "small": True},
             "market_update_time": seed_date, "data_date": seed_date,
             "prohibited_commodities": [], "source": "spansh_station",
             "x": 4.4, "y": 0.0, "z": 0.0,
             "commodities": [
                 {"symbol": "silver", "name": "Silver", "category": "metals",
                  "buy_price": 10500, "sell_price": 0, "demand": 0,
                  "supply": 700}]}]}]


def _verify_stations(seed_date):
    out = []
    for sysrec in _two_system_fast(seed_date):
        for st in sysrec["stations"]:
            sl = dict(st)
            sl["system_name"] = sysrec["name"]
            sl["system_id64"] = sysrec["id64"]
            out.append(sl)
    return out


def _seed_fast_cache(fetched_age_h):
    """Свежий fast-кэш на диске (fetched ~fetched_age_h назад) — образцом
    test_ui_economy_modes._seed_fast_cache."""
    from app import cache_db, sync_service
    db = sync_service.local_cache_db_path()
    db.parent.mkdir(parents=True, exist_ok=True)
    fetched_at = (datetime.now(timezone.utc)
                  - timedelta(hours=fetched_age_h)).strftime(
                      "%Y-%m-%dT%H:%M:%SZ")
    cache_db.upsert_fast_prices(db, _two_system_fast(_now_iso()),
                                fetched_at=fetched_at,
                                source="spansh_station")
    return db


def _make_win_integration():
    """Окно с якорем Sol (FakeDataLayer.get_systems -> Sol)."""
    from PySide6.QtWidgets import QApplication
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    app = QApplication.instance() or QApplication([])
    s = default_settings()
    s.player_system = "Sol"
    s.player_market_id = 128981216
    s.economy_mode = "hybrid"
    s.quick_check_ttl_min = 30
    s.close_to_tray = False
    win = MainWindow(FakeDataLayer(), s, None)
    win.show()
    app.processEvents()
    return win, app


def test_retry_forces_network_call():
    """Интеграционный кейс (карточка): свежий fast-кэш + мок
    fetch_economy_fast; обычный поиск в пределах TTL — 0 вызовов
    (контроль); клик retry — +1 вызов (обход TTL-шлюза)."""
    from app import sync_service
    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        _seed_fast_cache(fetched_age_h=5.0 / 60.0)  # ~5 мин при TTL 30
        seed_date = _now_iso()
        fe_calls = []

        def fake_fe(*a, **k):
            fe_calls.append(a)
            return {"status": "ok", "detail": "мок", "duration_s": 0.1,
                    "result": {"status": "ok", "detail": "",
                               "loops": {"n": 0, "within": 30, "items": []},
                               "loops_error": None,
                               "verify": {"requested": 2, "attempted": 2,
                                          "done": 2, "note": None,
                                          "stations": _verify_stations(
                                              seed_date),
                                          "errors": []},
                               "meta": {}}}

        orig_fe = sync_service.fetch_economy_fast
        sync_service.fetch_economy_fast = fake_fe
        win, app = _make_win_integration()
        try:
            # Обычный поиск при СВЕЖЕМ кэше: онлайн-проверка пропускается
            # (0 вызовов — поведение M3-TTL-001 НЕ трогаем).
            win.run_region_search()
            check(wait_until(
                lambda: not win._region_running and not win._quick_running,
                timeout=15), "обычный поиск (TTL-шлюз) завершился")
            check(len(fe_calls) == 0,
                  "обычный поиск при свежем кэше: 0 сетевых вызовов "
                  "(итого %d)" % len(fe_calls))
            check("Без сети" in (win._quick_age_note or ""),
                  "TTL-заметка обычного поиска: %r"
                  % (win._quick_age_note or "")[:160])
            # КНОПКА retry (Ж-7): заявленный принудительный онлайн-повтор —
            # +1 вызов fetch_economy_fast (обход TTL-шлюза).
            win._quick_retry_clicked()
            check(wait_until(
                lambda: not win._region_running and not win._quick_running,
                timeout=15), "retry (фаза 1) завершился")
            check(len(fe_calls) == 1,
                  "0 сетевых вызовов после retry при свежем кэше (итого %d "
                  "при ожидании 1); заметка: %r"
                  % (len(fe_calls), win.region_note_label.text()[:160]))
            check(not calls, "0 сетевых подпроцессов: %s" % calls)
        finally:
            sync_service.fetch_economy_fast = orig_fe
            restore()
            win.close()


def test_retry_bypass_phase1_unit():
    """Детерминированный кейс: retry поднимает one-shot-флаг; обработчик
    чтения кэша потребляет его — фаза 1 запускается (индикатор), TTL-
    заметка НЕ добавляется; СЛЕДУЮЩЙ обычный вход — TTL-шлюз снова
    работает (bypass только от явной кнопки)."""
    import app.window as wm
    from PySide6.QtCore import QRunnable, QObject, Signal
    win, app = _make_win()

    class _AnyFake(QRunnable, QObject):
        finished = Signal(object)

        def __init__(self, *a, **kw):
            super().__init__()
            QObject.__init__(self)

        def run(self):
            pass

    quick_made: list = []

    class _QFake(QRunnable, QObject):
        finished = Signal(object)

        def __init__(self, *a, **kw):
            super().__init__()
            QObject.__init__(self)
            quick_made.append(kw)

        def run(self):
            pass

    with mock.patch.object(wm, "RegionCacheReadWorker", _AnyFake), \
            mock.patch.object(wm, "FastLocalWorker", _AnyFake), \
            mock.patch.object(wm, "QuickCheckWorker", _QFake):
        try:
            win._settings.economy_mode = "hybrid"
            win._quick_mode_snapshot = "hybrid"
            cache = {"meta": {"anchor": "HIP 97950"},
                     "anchor": {"name": "HIP 97950"}, "systems": []}
            fresh = {"fetched_at": datetime.now(timezone.utc).isoformat()}
            # --- retry при СВЕЖЕМ fast-кэше ---
            win._quick_retry_clicked()
            app.processEvents()
            check(getattr(win, "_retry_bypass_ttl", None) is True,
                  "retry не поднял one-shot-флаг _retry_bypass_ttl")
            check(win._hybrid_read_ctx is not None,
                  "retry запустил hybrid-поиск (ctx чтения задан)")
            win._on_hybrid_cache_read(
                {"seq": win._quick_seq, "cache": cache, "age_h": None,
                 "unknown_n": 0, "fresh": fresh})
            app.processEvents()
            check(len(quick_made) == 1,
                  "bypass: фаза 1 не запущена (QuickCheckWorker создан %d "
                  "раз)" % len(quick_made))
            check(win._quick_running is True,
                  "bypass: индикатор фазы 1 не установлен (_quick_running "
                  "TTL-шлюз не обошёл)")
            check("Без сети: онлайн-проверка выполнялась"
                  not in (win._quick_age_note or ""),
                  "bypass: TTL-заметка добавлена (не должна): %r"
                  % (win._quick_age_note or "")[:160])
            check(getattr(win, "_retry_bypass_ttl", False) is False,
                  "флаг потреблён и сброшен обработчиком")
            # --- СЛЕДУЮЩЙ обычный вход в пределах TTL: шлюз РАБОТАЕТ ---
            win._quick_running = False
            win._region_running = False
            win._quick_activity_seq = None
            win.run_region_search()  # ОБЫЧНЫЙ поиск (не retry)
            app.processEvents()
            win._on_hybrid_cache_read(
                {"seq": win._quick_seq, "cache": cache, "age_h": None,
                 "unknown_n": 0, "fresh": fresh})
            app.processEvents()
            check(len(quick_made) == 1,
                  "обычный поиск в пределах TTL: фаза 1 НЕ запущена "
                  "(QuickCheckWorker создан %d раз)" % len(quick_made))
            check("Без сети: онлайн-проверка выполнялась"
                  in (win._quick_age_note or ""),
                  "обычный поиск: TTL-заметка на месте: %r"
                  % (win._quick_age_note or "")[:160])
        finally:
            win._quick_running = False
            win.close()


def test_retry_offline_guard():
    """Offline-защита (§6.2 б): если режим экономики сменился после показа
    плашки (offline) — retry НЕ заявляет онлайн: повторный offline-поиск +
    честная заметка «онлайн-проверка недоступна», bypass НЕ поднят."""
    win, app = _make_win()
    try:
        win._settings.economy_mode = "offline"
        win._quick_mode_snapshot = "hybrid"
        rerun: list = []
        win.run_region_search = lambda *a, **kw: rerun.append(1)
        win._quick_retry_clicked()
        app.processEvents()
        check(rerun == [1],
              "offline retry: повторный поиск не запущен: %s" % rerun)
        check(getattr(win, "_retry_bypass_ttl", False) is False,
              "offline retry: bypass-флаг поднят (не должен)")
        check("онлайн-проверка недоступна"
              in (win.region_note_label.text() or "").lower(),
              "offline retry: честная заметка отсутствует: %r"
              % win.region_note_label.text()[:160])
    finally:
        win.close()


def test_mode_change_hides_plate():
    """Пересечение 1 (первичный фикс §6.2 а): смена режима экономики
    СКРЫВАЕТ quick-плашку — кнопка «Повторить онлайн-проверку» не
    остаётся лгать после перехода в offline."""
    win, app = _make_win()
    try:
        # плашка живёт НАД таблицей региональных результатов — видимость
        # корректна только на активной странице v2 (образец
        # test_ui_economy_modes: «плашка видна»)
        win.states.setCurrentWidget(win._region_results_page)
        win._show_quick_plate(
            "warn", "Тест плашки быстрых режимов",
            buttons=[("Повторить онлайн-проверку", win._quick_retry_clicked)])
        app.processEvents()
        check(win.quick_plate.isVisible(), "преусловие: плашка видна")
        idx = win.set_economy_combo.findData("offline")
        check(idx >= 0, "преусловие: режим offline в комбо")
        win.set_economy_combo.setCurrentIndex(idx)
        app.processEvents()  # currentIndexChanged -> _on_economy_mode_changed
        check(not win.quick_plate.isVisible(),
              "плашка НЕ скрыта при смене режима экономики (кнопка retry "
              "продолжает лгать)")
        check(win._settings.economy_mode == "offline",
              "режим сохранён в settings")
    finally:
        win._settings.economy_mode = "hybrid"
        win.close()


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    app = _qapp()
    test_retry_forces_network_call()
    test_retry_bypass_phase1_unit()
    test_retry_offline_guard()
    test_mode_change_hides_plate()
    app.processEvents()
    print("OK test_quick_retry_bypass_ttl: %d checks" % _tqap.CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())