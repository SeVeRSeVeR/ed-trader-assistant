"""app/tests/test_hybrid_fast_fixes.py — фиксы быстрого режима 2026-12-29.

Покрывает три блока фиксов (window.py):
  (1) _quick_fail_reason — честный маппинг причины плашки: WinError 10060
      (таймаут соединения подпроцесса) -> «таймаут»; guard sync_service
      («быстрый запрос экономики уже идёт») -> «проверка уже идёт»;
      detail про MarketID -> «MarketID станции не задан». Раньше все три
      попадали в общий fallback «ошибка сервера».
  (2) _cache_covers_anchor + fallback ветки «fast» RegionCacheReadWorker:
      fast-кэш БЕЗ систем якоря (таймауты верификации не донесли станции
      HIP 97950) -> подстановка region-кэша того же якоря/радиуса + флаг
      fast_fallback_region; если region-кэш тоже не покрывает якорь —
      fast-кэш остаётся, флаг НЕ ставится.
  (3) UI-guard фазы 1: пока ПРЕДЫДУЩАЯ онлайн-проверка идёт
      (_quick_running=True), новый поиск НЕ запускает второй подпроцесс
      (раньше guard sync_service вернул error — в UI это выглядело
      плашкой «ошибка сервера»); вместо этого честная заметка +
      разблокировка кнопки (инвариант 6). Устаревший финал старого
      поиска сбрасывает _quick_running (иначе guard блокировал бы все
      последующие поиски вечно).

Изоляция: офлайн, без сети и реальных потоков; ED_TRADER_USER_DATA —
временный каталог (локальная БД отсутствует -> fast_overall_age_h =
(None, 0), TTL-шлюз пропускается при ttl_s=None). Хелнеры окна — из
test_quick_activity_pairing (_make_win/_FakeWorker/_start_hybrid_phase1).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_hybrid_fast_fixes.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_hybrid_fixes_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app" / "tests"))

from test_quick_activity_pairing import (  # noqa: E402
    _FakeWorker, _make_win, _start_hybrid_phase1, check)


def _qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _cache(systems: list) -> dict:
    return {"meta": {"anchor": "x", "radius_ly": None, "generated_at": "",
                     "source": "test", "stats": {}},
            "anchor": {"name": "x"}, "systems": systems}


def _sys(name: str, stations: list) -> dict:
    return {"name": name, "id64": None, "coords": None,
            "stations": stations}


def _st(name: str) -> dict:
    return {"id": 1, "name": name, "type": None, "landing_pads": None,
            "market_update_time": None, "data_date": None,
            "prohibited_commodities": None, "commodities": [
                {"symbol": "Gold", "name": "Gold", "category": "",
                 "buy_price": 40000, "sell_price": 44000,
                 "demand": 100, "supply": 0}]}


# ------------------------------------------------- (1) маппинг причины

def test_quick_fail_reason_mapping():
    """FIX 2026-12-29: таймаут соединения / guard двойного запуска /
    MarketID — НЕ «ошибка сервера»."""
    from app.window import _quick_fail_reason
    check(_quick_fail_reason(
        "URLError: <urlopen error [WinError 10060]>") == "таймаут",
        "WinError 10060 -> таймаут")
    check(_quick_fail_reason("subprocess timed out after 30 s") == "таймаут",
          "timed out -> таймаут")
    check(_quick_fail_reason("быстрый запрос экономики уже идёт — "
                             "дождитесь завершения") == "проверка уже идёт",
          "guard sync_service -> «проверка уже идёт»")
    check(_quick_fail_reason("MarketID станции игрока не задан — сядьте на "
                             "станцию") == "MarketID станции не задан или "
                                          "некорректен",
          "MarketID detail -> конфигурация, не сервер")
    check(_quick_fail_reason("near_market_id не является корректным "
                             "MarketID: None") == "MarketID станции не задан "
                                                  "или некорректен",
          "некорректный MarketID — тот же честный маппинг (P5 ревью)")
    check(_quick_fail_reason("URLError: <urlopen error [WinError 10061] "
                             "connection refused>") == "нет сети",
          "WinError 10061 -> нет сети")
    check(_quick_fail_reason("подпроцесс завершился с rc=3") == "ошибка "
                             "сервера",
          "неизвестная причина -> ошибка сервера (fallback сохранён)")
    check(_quick_fail_reason("") == "ошибка сервера", "пустой detail")


# ------------------------------------- (2) _cache_covers_anchor + fallback

def test_cache_covers_anchor():
    from app.window import _cache_covers_anchor
    cache = _cache([_sys("HIP 97950", [_st("Chamberlain's Rest")])])
    check(_cache_covers_anchor(cache, "HIP 97950") is True, "якорь есть")
    check(_cache_covers_anchor(cache, "hip 97950") is True,
          "регистронезависимо")
    check(_cache_covers_anchor(cache, "Vafthruva") is False,
          "другой системы нет")
    check(_cache_covers_anchor(
        _cache([_sys("HIP 97950", [])]), "HIP 97950") is False,
        "станций нет -> не покрывает")
    check(_cache_covers_anchor(None, "HIP 97950") is False, "кэш None")
    check(_cache_covers_anchor(cache, "") is False, "пустой якорь")


def test_worker_fast_fallback_region():
    """fast-кэш без якоря + region-кэш с якорем -> подстановка + флаг."""
    import app.window as wm
    fast = _cache([_sys("Vafthruva", [_st("Some Port")])])
    region = _cache([_sys("HIP 97950", [_st("Chamberlain's Rest")])])
    worker = wm.RegionCacheReadWorker("fast", "HIP 97950", 10.0,
                                      ttl_s=None)
    got = []
    worker.finished.connect(lambda b: got.append(b))
    with mock.patch.object(wm.quick_check, "load_fast_region_cache",
                           lambda *a, **kw: fast), \
            mock.patch.object(wm.sync_service, "load_region_cache_any",
                              lambda *a, **kw: region):
        worker.run()
    check(len(got) == 1, "сигнал finished доставлен")
    base = got[0]
    check(base.get("fast_fallback_region") is True, "флаг fallback")
    check(base["cache"] is region, "кэш заменён на region-кэш")


def test_worker_fast_keeps_cache_when_no_better():
    """region-кэш тоже не покрывает якорь -> fast-кэш остаётся, флага нет."""
    import app.window as wm
    fast = _cache([_sys("Vafthruva", [_st("Some Port")])])
    other = _cache([_sys("Wailtsu", [_st("Other Port")])])
    worker = wm.RegionCacheReadWorker("fast", "HIP 97950", 10.0,
                                      ttl_s=None)
    got = []
    worker.finished.connect(lambda b: got.append(b))
    with mock.patch.object(wm.quick_check, "load_fast_region_cache",
                           lambda *a, **kw: fast), \
            mock.patch.object(wm.sync_service, "load_region_cache_any",
                              lambda *a, **kw: other):
        worker.run()
    base = got[0]
    check("fast_fallback_region" not in base, "флаг fallback НЕ поставлен")
    check(base["cache"] is fast, "fast-кэш сохранён")


def test_worker_fast_keeps_cache_when_anchor_covered():
    """fast-кэш ПОКРЫВАЕТ якорь -> region-кэш НЕ читается (вызов бы
    сломал тест через счётчик)."""
    import app.window as wm
    fast = _cache([_sys("HIP 97950", [_st("Chamberlain's Rest")])])
    calls = []
    worker = wm.RegionCacheReadWorker("fast", "HIP 97950", 10.0,
                                      ttl_s=None)
    got = []
    worker.finished.connect(lambda b: got.append(b))

    def _boom(*a, **kw):
        calls.append(1)
        return None

    with mock.patch.object(wm.quick_check, "load_fast_region_cache",
                           lambda *a, **kw: fast), \
            mock.patch.object(wm.sync_service, "load_region_cache_any",
                              _boom):
        worker.run()
    base = got[0]
    check(not calls, "region-кэш при покрытом якоре НЕ читается")
    check("fast_fallback_region" not in base, "флага нет")
    check(base["cache"] is fast, "fast-кэш сохранён")


# ------------------------------------------------- (3) UI-guard фазы 1

def test_phase1_guard_blocks_double_launch():
    """Пока предыдущая онлайн-проверка идёт, новый поиск НЕ регистрирует
    фазу 1 (второй подпроцесс не запускается): честная заметка + кнопка
    разблокирована. Устаревший финал старого поиска сбрасывает флаг —
    следующий поиск может запустить фазу 1."""
    import app.window as wm
    win, app = _make_win()
    fake = _FakeWorker.make()
    with mock.patch.object(wm, "RegionCacheReadWorker", fake), \
            mock.patch.object(wm, "QuickCheckWorker", fake):
        try:
            _start_hybrid_phase1(win, seq=1)   # _quick_running=True, owner=1
            check(win._quick_running is True, "преусловие: фаза 1 идёт")
            # Повторный вход во время проверки (реальный UI-путь):
            win.search_mode_region_rb.setChecked(True)
            app.processEvents()
            win._reset_strict_filters()        # _quick_seq -> 2
            app.processEvents()
            check(win._quick_seq == 2, "_quick_seq == 2 после повторного "
                                       "входа")
            win.region_search_btn.setEnabled(False)  # как в _proceed_*
            # Фаза 0 поиска №2 (cache=None — пустое состояние N-12):
            win._on_hybrid_cache_read(
                {"seq": win._quick_seq, "cache": None, "age_h": None,
                 "unknown_n": 0, "fresh": None})
            app.processEvents()
            check(getattr(win, "_quick_activity_seq", None) == 1,
                  "guard: фаза 1 нового поиска НЕ зарегистрирована "
                  "(владелец остался seq=1)")
            check(win.region_search_btn.isEnabled(),
                  "инвариант 6: кнопка поиска разблокирована")
            check("уже идёт" in win.region_note_label.text(),
                  "честная заметка о идущей проверке: %r"
                  % win.region_note_label.text())
            # Старый quick-воркер (seq=1) завершился — устарел:
            win._on_quick_check_finished(
                {"seq": 1, "status": "ok", "stations_ok": 0, "detail": ""})
            app.processEvents()
            check(win._quick_running is False,
                  "устаревший финал сбросил _quick_running (иначе guard "
                  "блокировал бы поиски вечно)")
            # Следующий поиск может запустить фазу 1 штатно (фаза 0 поиска
            # №2 эмулированно завершена — busy-guard _region_running снят):
            win._region_running = False
            win._reset_strict_filters()        # _quick_seq -> 3
            app.processEvents()
            check(win._quick_seq == 3, "_quick_seq == 3 перед третьим входом")
            win._on_hybrid_cache_read(
                {"seq": win._quick_seq, "cache": None, "age_h": None,
                 "unknown_n": 0, "fresh": None})
            app.processEvents()
            check(getattr(win, "_quick_activity_seq", None) == 3,
                  "после сброса флага новый поиск регистрирует фазу 1")
            check(win._quick_running is True, "фаза 1 запущена")
        finally:
            win.close()


def test_hybrid_fallback_note():
    """fast_fallback_region в результате чтения -> честная заметка о
    источнике данных фазы 0 (region-кэш вместо fast-кэша) + TTL-пропуск
    НЕ применяется даже при свежем fast-TTL (P6 ревью: fresh=не-None —
    без фикса 4б ttl_skip_online True и фаза 1 НЕ запускалась бы)."""
    import app.window as wm
    from datetime import datetime, timezone
    win, app = _make_win()
    fake = _FakeWorker.make()
    with mock.patch.object(wm, "RegionCacheReadWorker", fake), \
            mock.patch.object(wm, "QuickCheckWorker", fake):
        try:
            region = _cache([_sys("HIP 97950", [_st("Chamberlain's Rest")])])
            win._quick_seq = 1
            win._hybrid_read_ctx = {"anchor": "HIP 97950", "radius": 10.0,
                                    "only_anchor": False,
                                    "cfg": win._v2_cfg_from_form(10.0),
                                    "area_mode": "system", "area_jumps": 3,
                                    "ttl_s": 600.0,
                                    "token": win._search_token}
            win._quick_running = False
            win._on_hybrid_cache_read(
                {"seq": 1, "cache": region, "age_h": None, "unknown_n": 0,
                 "fresh": {"fetched_at":
                           datetime.now(timezone.utc).isoformat()},
                 "fast_fallback_region": True})
            app.processEvents()
            note = win._quick_age_note or ""
            check("кэш региона" in note,
                  "заметка о fallback на region-кэш: %r" % note)
            check("Без сети: онлайн-проверка выполнялась" not in note,
                  "TTL-заметка о пропуске НЕ добавлена (fallback отключает "
                  "TTL-пропуск)")
            check(win._quick_running is True,
                  "при fallback TTL-пропуск НЕ применяется — фаза 1 "
                  "запущена (онлайн-обновление цен)")
        finally:
            win.close()


def test_hybrid_phase0_empty_shows_searching_state():
    """FIX 2026-12-29 (жалоба пользователя): в гибриде фаза 0 пуста и фаза
    1 (онлайн-проверка) ЕЩЁ идёт — показывается промежуточное состояние
    «идёт онлайн-проверка», а НЕ финальное «не найдено» (поиск не завершён,
    сообщение сбивало с толку рядом со статус-баром «Быстрая проверка
    цен…»). Когда фаза 1 НЕ идёт — финальное сообщение как прежде."""
    import app.window as wm
    win, app = _make_win()
    try:
        win._quick_mode_snapshot = "hybrid"
        win._quick_running = True      # фаза 1 идёт
        win._region_running = False    # фаза 0 завершилась
        result = {
            "seq": win._quick_seq, "status": "ok", "error": "",
            "stale_hint": 0, "warnings": [], "cache": None,
            "anchor": "HIP 97950", "radius_ly": 10.0,
            "only_anchor": False, "area_mode": "system", "area_jumps": 3,
            "intra_fallback": False, "intra_hidden": 0,
            "fast_local": True, "age_hidden": None, "buy_point": None,
            "offers": [],
        }
        win._on_fast_local_finished(result)
        app.processEvents()
        label = win._empty_label.text()
        check("онлайн-проверка" in label and "идёт" in label,
              "промежуточное состояние «идёт онлайн-проверка»: %r" % label)
        check("не найдено" not in label.lower(),
              "финальное «не найдено» НЕ показано при идущей фазе 1")
        check(win.states.currentWidget() is win._empty_page,
              "страница пустого состояния отображается")
        # Фаза 1 НЕ идёт — финальное сообщение (прежнее поведение).
        win._quick_running = False
        win._on_fast_local_finished(result)
        app.processEvents()
        label2 = win._empty_label.text()
        check("не найдено" in label2.lower(),
              "финальное сообщение без идущей фазы 1: %r" % label2)
    finally:
        win.close()


def _fake_offer(symbol: str = "Gold", buy_sys: str = "Vafthruva",
                sell_sys: str = "Wailtsu"):
    class _O:
        pass

    o = _O()
    o.commodity_name = symbol
    o.symbol = symbol
    o.category = "Metals"
    o.contraband = "ok"
    o.buy_system_name = buy_sys
    o.buy_station_name = "Gentle Platform"
    o.sell_system_name = sell_sys
    o.sell_station_name = "Barreiros Depot"
    o.margin_pct = 30.0
    o.volume_t = 2
    o.profit_cr = 1000
    o.hops = 1
    o.distance_ly = 2.6
    o.time_min = 5.0
    o.cr_per_h = 12000.0
    o.data_age_h = 1.0
    o.age_flag = "fresh"
    return o


def _phase2_state(win, area_mode: str, phase0_rows: list):
    """Состояние перед фазой 2: seq совпадает, режим не менялся, токен
    свежий (уведомление молчит), таблица/страницы по ситуации фазы 0."""
    from app.window import _RegionRow
    win._quick_mode_snapshot = win._economy_mode()
    win._quick_seq = 1
    win._quick_token = win._search_token
    win._search_t0 = None
    win._region_area_mode = area_mode
    win._region_offers = list(phase0_rows)
    if phase0_rows:
        win._populate_region_results(phase0_rows)
        win.states.setCurrentWidget(win._region_results_page)
    else:
        win.states.setCurrentWidget(win._empty_page)
    return _RegionRow


def test_phase2_system_coverage_keeps_phase0_table():
    """FIX 2026-12-29 (скриншот пользователя): охват «В текущей системе» +
    петли сервера (межзвёздные) — таблица фазы 0 НЕ заменяется автоматически:
    плашка + кнопка «Показать петли сервера»; по клику таблица заменяется
    и заметка источника становится честной («лучшие петли… межзвёздные»,
    а не «сделки в текущей системе»)."""
    import app.window as wm
    win, app = _make_win()
    try:
        _RegionRow = _phase2_state(win, "system", [])
        row0 = _RegionRow(_fake_offer("Silver"), 34000, 49000)
        win._region_offers = [row0]
        win._populate_region_results([row0])
        win.states.setCurrentWidget(win._region_results_page)
        loop_offer = _fake_offer("Gold")
        with mock.patch.object(
                wm.quick_check, "normalize_loops",
                lambda items, cfg, **kw: {
                    "loops": [], "rows": [(loop_offer, 46000, 56000)]}):
            win._on_quick_check_finished(
                {"seq": 1, "status": "ok", "loops_items": [{}],
                 "detail": ""})
        app.processEvents()
        check("межзвёздные" in win.quick_plate_label.text(),
              "плашка о межзвёздных петлях: %r" % win.quick_plate_label.text())
        check(win.quick_plate_btns.count() == 1,
              "кнопка «Показать петли сервера» на плашке")
        check(len(win._region_offers) == 1
              and win._region_offers[0] is row0,
              "таблица фазы 0 НЕ заменена петлями")
        check(win.states.currentWidget() is win._region_results_page,
              "остались на странице результатов")
        check(win.quick_plate.isVisible(),
              "плашка «Показать петли сервера» видна НА ЭКРАНЕ (не только "
              "в памяти — безусловный _hide_quick_plate её скрывал)")
        # Явный клик — петЛИ показываются, заметка честная.
        win._quick_show_loops_clicked()
        app.processEvents()
        check(len(win._region_offers) == 1
              and win._region_offers[0] is not row0,
              "по клику таблица заменена петлями")
        notes = win.search_notes_label.text()
        check("лучшие петли" in notes and "межзвёздные" in notes,
              "заметка источника про петли: %r" % notes)
        check("в текущей системе «" not in notes,
              "старая заметка фазы 0 про охват НЕ осталась")
    finally:
        win.close()


def test_phase2_system_coverage_empty_phase0_renders_loops():
    """Охват «В текущей системе», фаза 0 пуста (нет систем якоря в кэше) —
    петли сервера рендерятся как лучшая выдача, но заметка честно говорит
    «лучшие петли… межзвёздные», а не «сделки в текущей системе»."""
    import app.window as wm
    win, app = _make_win()
    try:
        _RegionRow = _phase2_state(win, "system", [])
        loop_offer = _fake_offer("Gold")
        with mock.patch.object(
                wm.quick_check, "normalize_loops",
                lambda items, cfg, **kw: {
                    "loops": [], "rows": [(loop_offer, 46000, 56000)]}):
            win._on_quick_check_finished(
                {"seq": 1, "status": "ok", "loops_items": [{}],
                 "detail": ""})
        app.processEvents()
        check(len(win._region_offers) == 1, "петли отрендерены")
        check(win.states.currentWidget() is win._region_results_page,
              "страница результатов")
        notes = win.search_notes_label.text()
        check("лучшие петли" in notes and "межзвёздные" in notes,
              "честная заметка источника: %r" % notes)
    finally:
        win.close()


def test_stale_finish_respects_owner():
    """P1 ревью: устаревший финал НЕ снимает флаг занятости, если фазу 1
    уже зарегистрировал НОВЫЙ поиск (owner != stale_seq) — иначе guard
    двойного запуска обходился и третий поиск стартовал бы второй
    QuickCheckWorker при идущем первом."""
    import app.window as wm
    win, app = _make_win()
    try:
        # Фаза 1 НОВОГО поиска (owner=2) идёт; запоздал финал seq=1.
        win._activity_start("quick", "Быстрая проверка цен «HIP 97950»")
        win._quick_seq = 2
        win._quick_activity_seq = 2
        win._quick_running = True
        win._on_quick_check_finished(
            {"seq": 1, "status": "ok", "stations_ok": 0, "detail": ""})
        app.processEvents()
        check(win._quick_running is True,
              "флаг принадлежит новому поиску (owner=2) — НЕ снят")
        check(win._quick_activity_seq == 2, "владелец owner=2 не тронут")
        # Финал от СОБСТВЕННОГО владельца (owner=1 при seq=2) — снимает.
        win._quick_activity_seq = 1
        win._on_quick_check_finished(
            {"seq": 1, "status": "ok", "stations_ok": 0, "detail": ""})
        app.processEvents()
        check(win._quick_running is False,
              "финал владельца снял флаг (иначе guard блокировал бы "
              "поиски вечно)")
        check(win._quick_activity_seq is None, "владелец сброшен")
    finally:
        win.close()


try:  # pytest-запуск
    import pytest

    @pytest.fixture(autouse=True)
    def _qt_app():
        _qapp()
except ImportError:
    pass


class _Sig:
    def __init__(self):
        self.slots = []

    def connect(self, cb):
        self.slots.append(cb)

    def emit(self, *a):
        for cb in list(self.slots):
            cb(*a)


class _PoolSync:
    """Синхронный QThreadPool-заменитель: запускает воркер сразу и локально."""

    def __init__(self):
        self.started = []

    def start(self, w):
        self.started.append(w)
        if hasattr(w, "run"):
            w.run()


def test_phase2_anchor_scope_never_auto_replaces_with_loops():
    """2026-12-30 (скриншот пользователя): охват «Покупка в системе-якоре»
    (особенно с «Только система якоря») после онлайн-проверки показывал
    чужие системы (Wailtsu / Col 285 Sector) вместо сделок якоря. Петли
    сервера не заменяют таблицу; показ — только явным кликом."""
    import app.window as wm
    from app.window import _scope_title_text
    win, app = _make_win()
    try:
        check(_scope_title_text("anchor", True) ==
              "Покупка в системе-якоре (только система якоря)",
              "подпись охвата anchor + only_anchor")
        for only_a in (False, True):
            win._v2_search_ctx = {"area_mode": "anchor",
                                  "only_anchor": only_a}
            win.region_only_anchor_chk.setChecked(only_a)
            _RegionRow = _phase2_state(win, "anchor", [])
            row0 = _RegionRow(
                _fake_offer("Gold", "HIP 97950", "HIP 97950"), 46000, 48000)
            win._region_offers = [row0]
            win._populate_region_results([row0])
            win.states.setCurrentWidget(win._region_results_page)
            loop_offer = _fake_offer("Silver", "Wailtsu", "Col 285 Sector")
            with mock.patch.object(
                    wm.quick_check, "normalize_loops",
                    lambda items, cfg, **kw: {
                        "loops": [], "rows": [(loop_offer, 100, 200)]}):
                win._on_quick_check_finished(
                    {"seq": 1, "status": "ok", "loops_items": [{}],
                     "detail": ""})
            app.processEvents()
            check(len(win._region_offers) == 1
                  and win._region_offers[0] is row0,
                  "таблица охвата anchor (only_a=%s) НЕ заменена петлями"
                  % only_a)
            check(win.quick_plate.isVisible()
                  and win.quick_plate_btns.count() == 1,
                  "плашка с кнопкой петель видна (only_a=%s)" % only_a)
            check("Покупка в системе-якоре" in win.quick_plate_label.text(),
                  "подпись плашки называет реальный охват, а не «текущую "
                  "систему»")
            win._quick_show_loops_clicked()
            app.processEvents()
            check(win._region_offers[0].offer is loop_offer,
                  "по явному клику петля отображается")
            check("Покупка в системе-якоре" in win.search_notes_label.text(),
                  "заметка петель называет выбранный охват честно")
        check("ВНУТРИ" in win.region_only_anchor_chk.toolTip()
              and "Покупке в системе-якоре" in
              win.region_only_anchor_chk.toolTip(),
              "тултип галочки объясняет сделки внутри якоря")
    finally:
        win.close()


def test_phase2_anchor_empty_phase0_no_foreign_loops():
    """Охват anchor, фаза 0 пуста — межзвёздные петли из других систем
    НЕ подсовываются как «лучшая выдача» (сохраняется пустое состояние
    выбранного охвата)."""
    import app.window as wm
    win, app = _make_win()
    try:
        _phase2_state(win, "anchor", [])
        win._v2_search_ctx = {"area_mode": "anchor", "only_anchor": True}
        loop_offer = _fake_offer("Silver", "Wailtsu", "Col 285 Sector")
        with mock.patch.object(
                wm.quick_check, "normalize_loops",
                lambda items, cfg, **kw: {
                    "loops": [], "rows": [(loop_offer, 100, 200)]}):
            win._on_quick_check_finished(
                {"seq": 1, "status": "ok", "loops_items": [{}], "detail": ""})
        app.processEvents()
        check(not win._region_offers,
              "чужие системы не появились вместо пустой выдачи охвата")
        check(win.states.currentWidget() is win._empty_page,
              "осталось честное пустое состояние выбранного охвата")
    finally:
        win.close()


def test_phase0_price_refresh_flow_and_guards():
    """После онлайн-проверки фаза 0 пересчитывается на свежем кэше (только
    при реально обновлённых рынках, только в hybrid), фаза 1 повторно НЕ
    запускается; после пересчёта плашка петель остаётся поверх таблицы, а
    seq-guard отбрасывает устаревшие ответы."""
    import app.window as wm
    from PySide6.QtCore import QThreadPool
    win, app = _make_win()
    pool = _PoolSync()
    read_insts = []

    class _FakeRead:
        def __init__(self, kind, anchor, radius_ly, only_anchor=False,
                     max_age_h=None, ttl_s=None, seq=0):
            self.seq = seq
            self.finished = _Sig()
            read_insts.append(self)

    class _FakeFastLocal:
        made = []

        def __init__(self, cache, anchor, radius_ly, cfg, only_anchor=False,
                     area_mode="anchor", area_jumps=3, seq=0,
                     buy_point_mode="any"):
            self.seq = seq
            self.area_mode = area_mode
            self.only_anchor = only_anchor
            self.finished = _Sig()
            _FakeFastLocal.made.append(self)

    try:
        with mock.patch.object(QThreadPool, "globalInstance",
                               lambda: pool), \
                mock.patch.object(wm, "RegionCacheReadWorker", _FakeRead), \
                mock.patch.object(wm, "FastLocalWorker", _FakeFastLocal):
            win._quick_mode_snapshot = "offline"
            check(win._start_phase0_price_refresh(
                {"persisted": {"markets": 3}, "stations_ok": 3}, "") is False,
                "вне hybrid-режима пересчёт не запускается")
            win._quick_mode_snapshot = "hybrid"
            check(win._start_phase0_price_refresh(
                {"persisted": {"markets": 0}, "stations_ok": 0}, "") is False,
                "без свежих рынков пересчёт не запускается (0 лишних чтений)")
            check(not pool.started and not read_insts,
                  "воркеры при отказе шлюза не стартовали")

            win._hybrid_read_ctx = {
                "anchor": "HIP 97950", "radius": 10.0, "only_anchor": True,
                "area_mode": "anchor", "area_jumps": 3, "cfg": object()}
            win._quick_seq = 4
            ok = win._start_phase0_price_refresh(
                {"persisted": {"markets": 4}, "stations_ok": 5},
                "плашка петель охвата")
            check(ok and len(pool.started) == 1 and len(read_insts) == 1,
                  "при свежих рынках запущено чтение кэша ровно один раз")
            check(pool.started[0] is read_insts[0],
                  "стартовал воркер чтения кэша (пул вызван напрямую, фаза 1 "
                  "QuickCheckWorker не перезапускается)")

            # Прочитан кэш -> создан FastLocalWorker с параметрами охвата.
            win._on_phase0_refresh_read({
                "seq": 4, "cache": {"systems": []}, "age_h": 0.25,
                "unknown_n": 0})
            check(len(_FakeFastLocal.made) == 1
                  and _FakeFastLocal.made[0].area_mode == "anchor"
                  and _FakeFastLocal.made[0].only_anchor is True,
                  "FastLocalWorker получил охват поиска (не чужие петли)")
            check("Цены обновлены онлайн-проверкой" in win._quick_age_note,
                  "_quick_age_note обновлён возрастом свежих рынков: %r"
                  % win._quick_age_note)

            # Финал пересчёта: штатный рендер фазы 0 + плашка петель поверх.
            rctx_res = {"seq": 4, "offers": ["fresh_row"], "error": ""}

            def _fake_fin(res):
                win._region_offers = list(res["offers"])
                win.states.setCurrentWidget(win._region_results_page)

            with mock.patch.object(win, "_on_fast_local_finished",
                                   side_effect=_fake_fin) as m_fin:
                win._on_phase0_refresh_finished(rctx_res)
                check(m_fin.call_count == 1,
                      "результат пересчёта проходит штатный рендер фазы 0")
                check(win.quick_plate.isVisible()
                      and win.quick_plate_label.text()
                      == "плашка петель охвата",
                      "плашка петель восстановлена поверх свежей таблицы")
                # Пустой пересчёт -> пустая страница без висячей плашки:
                win._on_phase0_refresh_finished(
                    dict(rctx_res, offers=[]))
                # _fake_fin поставил results page, но _region_offers пуст —
                # плашка должна быть скрыта.
                check(not win.quick_plate.isVisible(),
                      "без строк плашка петель не висит над пустой страницей")
                # Устаревший seq — рендер вообще не вызывается:
                m_fin.reset_mock()
                win._on_phase0_refresh_finished(dict(rctx_res, seq=3))
                check(m_fin.call_count == 0,
                      "устаревший финал пересчёта отброшен seq-guard")
    finally:
        win.close()


def test_auto_rerun_keeps_phase0_scope_table():
    """Второй путь подмены (2026-12-30): при показанной таблице охвата и
    заполненном _quick_last правка трюма/капитала НЕ должна заменять её
    межзвёздными петлями; пересчёт петель — только если петли реально
    показаны на экране."""
    win, app = _make_win()
    try:
        from app.window import _RegionRow
        win.tabs.setCurrentWidget(win.search_tab)
        win._search_running = False
        win._region_running = False
        win._mining_running = False
        o0 = _fake_offer("Gold", "HIP 97950", "HIP 97950")
        row0 = _RegionRow(o0, 100, 200)
        win._region_offers = [row0]
        win.states.setCurrentWidget(win._region_results_page)
        win._last_region = {"anchor": "HIP 97950", "radius": 10.0,
                            "cache": {"systems": [{"name": "HIP 97950"}]}}
        win._quick_last = {"loops_items": [{}]}
        check(win._showing_server_loops() is False,
              "по source предмета охвата видно, что это НЕ петли сервера")
        with mock.patch.object(win, "_rerun_quick_normalized") as m_rl, \
                mock.patch.object(win, "_recalc_region_view",
                                  return_value=True) as m_rv:
            win._auto_rerun_filtered()
            check(m_rl.call_count == 0 and m_rv.call_count == 1,
                  "при таблице охвата пересчитан охват, а не петли сервера")
        # Когда пользователь ЯВНО показал петли сервера — пересчитываем их:
        win._region_offers = [row0]
        win._region_offers[0].offer.source = "fast:loops"
        check(win._showing_server_loops() is True,
              "строка fast:loops распознана как показанные петли")
        with mock.patch.object(win, "_rerun_quick_normalized") as m_rl:
            win._auto_rerun_filtered()
            check(m_rl.call_count == 1,
                  "для показанных петель штатный пересчёт петель работает")
    finally:
        win.close()


def main() -> int:
    _qapp()
    test_quick_fail_reason_mapping()
    test_cache_covers_anchor()
    test_worker_fast_fallback_region()
    test_worker_fast_keeps_cache_when_no_better()
    test_worker_fast_keeps_cache_when_anchor_covered()
    test_phase1_guard_blocks_double_launch()
    test_hybrid_fallback_note()
    test_stale_finish_respects_owner()
    test_hybrid_phase0_empty_shows_searching_state()
    test_phase2_system_coverage_keeps_phase0_table()
    test_phase2_system_coverage_empty_phase0_renders_loops()
    test_phase2_anchor_scope_never_auto_replaces_with_loops()
    test_phase2_anchor_empty_phase0_no_foreign_loops()
    test_phase0_price_refresh_flow_and_guards()
    test_auto_rerun_keeps_phase0_scope_table()
    import test_quick_activity_pairing as _nbr
    print("OK test_hybrid_fast_fixes: %d checks" % _nbr.CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())