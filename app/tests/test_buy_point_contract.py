"""Контракт точки закупки — уровень окна (вердикт 03 §8.2, S3-r2 OI-3 пп.3-10,
этап 04, EXEC-04-E). Слой настроек (пп.1-2: дефолт "any", валидация
_buy_point_mode) покрыт test_settings_stage04.py — здесь НЕ дублируется.

Покрытие:
  3) резолв "ok" -> id ЭТОГО источника + плашка «Закупка только на: …»;
  4) "not_found" (Carvalho Deposits на синтетическом кэше HIP 97950 из
     5 станций) -> fallback + дословный текст + log.warning, тихого
     поведения нет;
  5) "ambiguous" — две станции с одинаковым именем в ОДНОЙ системе ->
     fallback + текст коллизии;
  6) коллизия между РАЗНЫМИ системами не смешивается;
  7) no_docked -> отдельный текст;
  8) разные id-пространства: MarketID журнала (игровое) НЕ приравнивается
     к EDSM-id источника; id в результате — id источника; fast-источник —
     id игрового MarketID;
  9) "any" — сужения нет ни в одном режиме (home_station_id=None в cfg
     v2-поиска; buy_point_mode доходит до воркера); "my_station" — резолв;
  10) _grouped_warning_lines на >20 одинаковых предупреждений -> <=5 примеров
      + счётчик; _on_fast_local_finished при непустом result["warnings"]
      пишет в search_notes_label и лог (мок); тексты region_note_label
      не изменены (F-TR-2).

K-1 регресс (QA-этап 04 круг 1, исправление EXEC-04-E): единый сброс
побочного эффекта to_trade_config в _v2_cfg_from_form при "any" —
  11) прямая проверка _v2_cfg_from_form: "any" -> home_station_id=None;
      "my_station" -> идентитет станции игрока НЕ сбрасывается;
  12) offline-путь (_proceed_offline_search -> _offline_read_ctx["cfg"])
      и hybrid фаза 0 (_proceed_hybrid_search -> _hybrid_read_ctx["cfg"]):
      при "any" home_station_id=None; при "my_station" идентитет сохранён;
  13) _recalc_region_view: cfg уходит в _compute_region_offers с
      home_station_id=None при "any" (мок-перехват);
  14) уровень движка: find_interstellar_offers при home_station_id=None
      НЕ сужает закупку до станции игрока (демо сужения при != None).

Запуск из корня проекта:
    python app/tests/test_buy_point_contract.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_buypoint_ud_")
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
    return {"symbol": symbol, "name": symbol, "category": "Metals",
            "buy_price": buy, "sell_price": sell,
            "supply": (50 if buy > 0 else 0),
            "demand": (50 if sell > 0 else 0)}


def _st_cache(sid, name, coms):
    ts = _iso_now()
    return {"id": sid, "name": name, "type": "Outpost",
            "landing_pads": {"large": False, "medium": True, "small": True},
            "market_update_time": ts, "data_date": ts,
            "prohibited_commodities": [], "commodities": coms}


def _synth_cache(system="HIP 97950"):
    """Синтетический региональный кэш HIP 97950 (5 станций — образец
    test_search_pads_scope_fix) + выгодная пара Silver H->R для system-охвата."""
    return {
        "meta": {"anchor": system, "radius_ly": 20.0,
                 "generated_at": _iso_now(), "only_anchor": True},
        "anchor": {"name": system, "coords": {"x": 0, "y": 0, "z": 0}},
        "systems": [{"name": system, "id64": 2557619442410,
                     "coords": {"x": 0, "y": 0, "z": 0},
                     "stations": [
                         _st_cache(3221821696, "Hausdorff Holdings",
                                   [_com("Silver", buy=1000),
                                    _com("Gold", buy=2000)]),
                         _st_cache(3221821952, "Hoffman Installation",
                                   [_com("Gold", buy=2000)]),
                         _st_cache(43790, "Sellings Holdings",
                                   [_com("Copper", buy=500)]),
                         _st_cache(87580, "Ross Silo",
                                   [_com("Silver", sell=1500),
                                    _com("SurvivalEquipment", sell=3731)]),
                         _st_cache(84792, "Chamberlain's Rest",
                                   [_com("SurvivalEquipment", buy=564),
                                    _com("Gold", sell=3500)])]}],
    }


def _cache_list(cache):
    from app.window import _cache_station_list
    return _cache_station_list(cache)


def _patch_journal(loc):
    """Подмена journal_tracker.read_current_location на фикстуру."""
    import app.window as wm
    orig = wm.journal_tracker.read_current_location
    wm.journal_tracker.read_current_location = lambda *a, **k: loc
    return orig


def _wait_idle(win, app, timeout=10.0):
    import time as _t
    t0 = _t.time()
    while (win._search_running or win._region_running
           or win._mining_running) and _t.time() - t0 < timeout:
        app.processEvents()
        _t.sleep(0.05)
    app.processEvents()


# ------------------------------------------------------------------ пп. 3-8


def test_resolve_ok_and_plate():
    """Пункт 3: резолв "ok" -> id ЭТОГО источника + плашка «Закупка только
    на: …» (дословно §8.2 Д)."""
    from app.window import (_buy_point_resolve_in_cache,
                             _buy_point_note_and_log)
    cache = _synth_cache()
    orig = _patch_journal({"system": "HIP 97950",
                           "station": "Chamberlain's Rest",
                           "docked": True, "market_id": 128981216})
    try:
        bp = _buy_point_resolve_in_cache(cache, "HIP 97950")
    finally:
        import app.window as wm
        wm.journal_tracker.read_current_location = orig
    check(bp["status"] == "ok", "статус ok: %s" % bp)
    check(bp["home_station_id"] == 84792,
          "id ЭТОГО источника (EDSM 84792), не журнал: %s"
          % bp["home_station_id"])
    check(bp["station"] == "Chamberlain's Rest"
          and bp["system"] == "HIP 97950", "имя/система резолва")
    note, lw = _buy_point_note_and_log("ok", bp["station"], bp["system"])
    check(note == "Закупка только на: «Chamberlain's Rest» (HIP 97950).",
          "плашка ok дословно: %s" % note)
    check(lw is None, "при ok — без log.warning")


def test_resolve_not_found_verbatim():
    """Пункт 4: Carvalho Deposits (нет в кэше из 5 станций HIP 97950) ->
    not_found + дословный текст + log.warning; тихого поведения нет."""
    from app.window import (_buy_point_resolve_in_cache,
                             _buy_point_note_and_log)
    cache = _synth_cache()
    orig = _patch_journal({"system": "HIP 97950",
                           "station": "Carvalho Deposits",
                           "docked": True, "market_id": None})
    try:
        bp = _buy_point_resolve_in_cache(cache, "HIP 97950")
    finally:
        import app.window as wm
        wm.journal_tracker.read_current_location = orig
    check(bp["status"] == "not_found", "статус not_found: %s" % bp)
    check(bp["home_station_id"] is None, "id=None при not_found")
    note, lw = _buy_point_note_and_log("not_found", bp["station"],
                                       bp["system"])
    check("Carvalho Deposits" in note and "не найдена в источнике цен" in note
          and "расчёт выполнен по всем станциям охвата" in note
          and "обновите данные или выберите «любая станция охвата»" in note,
          "плашка not_found дословно (смыслы §8.2 Д): %s" % note)
    check(lw == ("Точка закупки «Carvalho Deposits» (HIP 97950): не найдена "
                 "в источнике — закупка по всем станциям охвата"),
          "log.warning дословно: %s" % lw)


def test_resolve_ambiguous_and_cross_system():
    """Пп. 5-6: две станции с одинаковым именем в ОДНОЙ системе -> ambiguous
    + текст коллизии; станции с одним именем в РАЗНЫХ системах коллизию не
    создают (вердикт §8.2 В: пример «Bunsen Platform»)."""
    from app.route_tracker import resolve_buy_station
    from app.window import _buy_point_note_and_log
    stations = [
        {"name": "Bunsen Platform", "system": "HIP 97950", "id": 111},
        {"name": "Bunsen Platform", "system": "HIP 97950", "id": 222},
    ]
    journal = {"system": "HIP 97950", "station": "Bunsen Platform",
               "docked": True}
    sid, status, info = resolve_buy_station(journal, stations, "HIP 97950")
    check(status == "ambiguous" and sid is None,
          "коллизия в одной системе: %s %s" % (sid, status))
    check(len(info.get("matches") or []) == 2, "список найденных в info")
    note, lw = _buy_point_note_and_log("ambiguous", info["station"],
                                       info["system"],
                                       len(info["matches"]))
    check("найдена в источнике 2 раз" in note
          and "точка закупки не применена" in note,
          "текст коллизии: %s" % note)
    check(lw and "коллизия имён" in lw, "log.warning коллизии: %s" % lw)
    # 6: то же имя в РАЗНЫХ системах — коллизии нет
    stations2 = [
        {"name": "Bunsen Platform", "system": "HIP 97950", "id": 111},
        {"name": "Bunsen Platform", "system": "Wemowe", "id": 222},
    ]
    sid2, status2, _info2 = resolve_buy_station(journal, stations2,
                                                "HIP 97950")
    check(status2 == "ok" and sid2 == 111,
          "одноимённые станции в РАЗНЫХ системах не коллидируют: %s %s"
          % (sid2, status2))


def test_resolve_no_docked():
    """Пункт 7: no_docked (нет журнала / docked=False) -> отдельный текст
    без угадывания имён (дословно §8.2 Д)."""
    from app.route_tracker import resolve_buy_station
    from app.window import _buy_point_note_and_log
    stations = _cache_list(_synth_cache())
    sid, status, _info = resolve_buy_station(None, stations, "HIP 97950")
    check(status == "no_docked" and sid is None, "нет журнала -> no_docked")
    sid, status, _info = resolve_buy_station(
        {"system": "HIP 97950", "station": "Ross Silo", "docked": False},
        stations, "HIP 97950")
    check(status == "no_docked", "docked=False -> no_docked")
    note, lw = _buy_point_note_and_log("no_docked", "", "")
    check("пришвартовки в журнале нет" in note
          and "расчёт выполнен по всем станциям охвата" in note,
          "текст no_docked: %s" % note)
    check("Ross" not in note and "Chamberlain" not in note,
          "no_docked без угадывания имён станций")
    check(lw and "пришвартовки в журнале нет" in lw,
          "log.warning no_docked: %s" % lw)


def test_resolve_id_spaces_not_mixed():
    """Пункт 8: MarketID журнала (игровое пространство 128981216) НЕ
    приравнивается к EDSM-id источника (84792); в результате — id источника.
    Fast-источник: id — игровой MarketID (нормализованная схема systems)."""
    from app.route_tracker import resolve_buy_station
    from app.window import _cache_station_list
    cache = _synth_cache()
    stations = _cache_list(cache)
    journal = {"system": "HIP 97950", "station": "Chamberlain's Rest",
               "docked": True, "market_id": 128981216}
    sid, status, info = resolve_buy_station(journal, stations, "HIP 97950")
    check(status == "ok", "резолв по имени+системе (не по id): %s" % status)
    check(sid == 84792,
          "id ЭТОГО источника (84792), MarketID журнала НЕ подменяет id: %s"
          % sid)
    check(info.get("market_id_journal") == 128981216,
          "MarketID журнала — только доп. сверка в info")
    # Fast-источник (нормализатор quick_check): id = игровой MarketID
    fast_cache = {"meta": {"source": "fast"},
                  "systems": [{"name": "HIP 97950", "stations": [
                      {"id": 128981216, "name": "Chamberlain's Rest"},
                      {"id": 3221821696, "name": "Hausdorff Holdings"}]}]}
    f_stations = _cache_station_list(fast_cache)
    sid2, status2, _i2 = resolve_buy_station(journal, f_stations,
                                             "HIP 97950")
    check(status2 == "ok" and sid2 == 128981216,
          "fast-источник: id — игровой MarketID этого источника: %s %s"
          % (sid2, status2))


# ------------------------------------------------------------------ п. 9


def test_any_mode_no_narrowing_window():
    """Пункт 9: "any" — молчаливого сужения нет НИ В ОДНОМ режиме:
    cfg v2-поиска получает home_station_id=None; buy_point_mode доходит
    до воркера; player_station_id в памяти НЕ сужает v2. "my_station" —
    резолв по journalsкому имени+системе."""
    from PySide6.QtCore import QRunnable, QObject, Signal
    from PySide6.QtWidgets import QApplication
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    app = QApplication.instance() or QApplication([])
    s = default_settings()
    s.player_system = "HIP 97950"
    s.player_station_id = 84792   # станция игрока — НО режим "any"
    s.close_to_tray = False
    win = MainWindow(FakeDataLayer(), s, None)
    try:
        win.show()
        _wait_idle(win, app)
        check(win._buy_point_mode_value() == "any",
              "дефолт buy_point_mode == 'any'")
        check(win._buy_point_resolve(_synth_cache(), "HIP 97950") is None,
              "при 'any' резолв НЕ выполняется (сужения нет)")
        # cfg v2-поиска: home_station_id=None во всех area_mode
        import app.window as wm
        captured: dict = {}

        class _FakeWorker(QRunnable, QObject):
            finished = Signal(object)

            def __init__(self, anchor, radius, cfg, **kw):
                super().__init__()
                QObject.__init__(self)
                captured["cfg"] = cfg
                captured["kw"] = kw

            def run(self):
                pass  # ничего не эммитим — обработчики не вызываются

        orig_worker = wm.RegionWorker
        orig_active = win._active_workers
        win._active_workers = []
        wm.RegionWorker = _FakeWorker
        try:
            win.region_anchor_combo.setCurrentText("HIP 97950")
            win.region_radius_spin.setValue(20)
            for amode in ("anchor", "system", "radius", "jumps"):
                win.area_mode_combo.setCurrentIndex(
                    win.area_mode_combo.findData(amode))
                win._proceed_region_search()
                check(captured["cfg"].home_station_id is None,
                      "area_mode=%s: cfg.home_station_id=None (побочный "
                      "эффект to_trade_config снят)" % amode)
                check(captured["kw"].get("buy_point_mode") == "any",
                      "area_mode=%s: buy_point_mode дошёл до воркера"
                      % amode)
        finally:
            wm.RegionWorker = orig_worker
            win._active_workers = orig_active
        # "my_station" — резолв по journalsкому имени+системе
        s.buy_point_mode = "my_station"
        orig = _patch_journal({"system": "HIP 97950", "station": "Ross Silo",
                               "docked": True})
        try:
            bp = win._buy_point_resolve(_synth_cache(), "HIP 97950")
        finally:
            import app.window as wm2
            wm2.journal_tracker.read_current_location = orig
        check(bp is not None and bp["status"] == "ok"
              and bp["home_station_id"] == 87580,
              "'my_station': резолв по journalsкому имени+системе: %s" % bp)
        check(bp["note"].startswith("Закупка только на:"),
              "плашка ok: %s" % bp["note"])
    finally:
        win.close()


# ------------------------------------------------- K-1 регресс (пп. 11-14)


def _mk_window(app, mode="any"):
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    s = default_settings()
    s.player_system = "HIP 97950"
    s.player_station_id = 84792   # станция игрока — id-пространство кэша
    s.buy_point_mode = mode
    s.close_to_tray = False
    win = MainWindow(FakeDataLayer(), s, None)
    win.show()
    _wait_idle(win, app)
    win.region_anchor_combo.setCurrentText("HIP 97950")
    win.region_radius_spin.setValue(20)
    return win, s


def test_v2_cfg_reset_direct():
    """Пункт 11 (K-1): _v2_cfg_from_form — единый сброс побочного эффекта
    to_trade_config при "any"; "my_station" НЕ затронут (идентитет станции
    игрока сохраняется)."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    win, s = _mk_window(app, "any")
    try:
        cfg = win._v2_cfg_from_form(20.0)
        check(cfg is not None, "cfg построен из формы")
        check(cfg.home_station_id is None,
              "'any': home_station_id=None — побочный эффект "
              "to_trade_config снят в _v2_cfg_from_form (вердикт §8.2 Г), "
              "факт: %r" % (cfg.home_station_id if cfg else None,))
        s.buy_point_mode = "my_station"
        cfg2 = win._v2_cfg_from_form(20.0)
        check(cfg2 is not None and cfg2.home_station_id == 84792,
              "'my_station': home_station_id — идентитет станции игрока "
              "(НЕ None): %r" % (cfg2.home_station_id if cfg2 else None,))
    finally:
        win.close()


def test_any_mode_offline_hybrid_paths():
    """Пункт 12 (K-1): offline-путь (_proceed_offline_search) и hybrid
    фаза 0 (_proceed_hybrid_search) — cfg в _offline_read_ctx /
    _hybrid_read_ctx при "any" получает home_station_id=None; при
    "my_station" идентитет станции игрока сохраняется (воркеры применяют
    свой replace после резолва самодостаточно)."""
    from PySide6.QtCore import QRunnable, QObject, Signal
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    win, s = _mk_window(app, "any")
    try:
        import app.window as wm

        class _FakeRead(QRunnable, QObject):
            finished = Signal(object)

            def __init__(self, *a, **kw):
                super().__init__()
                QObject.__init__(self)

            def run(self):
                pass  # finished НЕ эммитим — обработчики чтения не зовутся

        orig = wm.RegionCacheReadWorker
        wm.RegionCacheReadWorker = _FakeRead
        try:
            win._proceed_offline_search()
            cfg_off = win._offline_read_ctx["cfg"]
            check(cfg_off.home_station_id is None,
                  "offline-путь ('any'): _offline_read_ctx['cfg']"
                  ".home_station_id=None (K-1), факт: %r"
                  % (cfg_off.home_station_id,))
            win._region_running = False
            win.region_search_btn.setEnabled(True)
            win._proceed_hybrid_search()
            cfg_hyb = win._hybrid_read_ctx["cfg"]
            check(cfg_hyb.home_station_id is None,
                  "hybrid фаза 0 ('any'): _hybrid_read_ctx['cfg']"
                  ".home_station_id=None (K-1), факт: %r"
                  % (cfg_hyb.home_station_id,))
            # регресс "my_station": идентитет станции игрока НЕ сбрасывается
            s.buy_point_mode = "my_station"
            win._region_running = False
            win.region_search_btn.setEnabled(True)
            win._proceed_offline_search()
            check(win._offline_read_ctx["cfg"].home_station_id == 84792,
                  "offline-путь ('my_station'): home_station_id — "
                  "идентитет станции игрока: %r"
                  % (win._offline_read_ctx["cfg"].home_station_id,))
        finally:
            wm.RegionCacheReadWorker = orig
        win._region_running = False
        win.region_search_btn.setEnabled(True)
    finally:
        win.close()


def test_recalc_region_view_and_engine_demo():
    """Пункты 13-14 (K-1): _recalc_region_view при "any" отдаёт cfg с
    home_station_id=None в _compute_region_offers (мок-перехват); уровень
    движка — find_interstellar_offers при home_station_id=None НЕ сужает
    закупку до станции игрока (демо сужения при != None — QA-образец)."""
    from dataclasses import replace as dc_replace
    from unittest import mock
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    win, _s = _mk_window(app, "any")
    try:
        win.area_mode_combo.setCurrentIndex(
            win.area_mode_combo.findData("anchor"))
        win._last_region = {"anchor": "HIP 97950", "cache": _synth_cache()}
        import app.window as wm
        captured: dict = {}

        def _fake_compute(cache_, cfg, **kw):
            captured["cfg"] = cfg
            return [], 0

        with mock.patch.object(wm, "_compute_region_offers", _fake_compute):
            ok = win._recalc_region_view("anchor")
        check(ok is True, "пересчёт выполнен")
        check(captured.get("cfg") is not None
              and captured["cfg"].home_station_id is None,
              "_recalc_region_view ('any'): cfg.home_station_id=None "
              "(K-1), факт: %r"
              % (captured.get("cfg").home_station_id
                 if captured.get("cfg") else None,))
        # уровень движка: сужение только при home_station_id != None
        from app.trade_engine import find_interstellar_offers
        cache = _synth_cache()
        cfg_any = win._v2_cfg_from_form(20.0)
        check(cfg_any is not None and cfg_any.home_station_id is None,
              "cfg формы при 'any' — home_station_id=None (предусловие демо)")
        offers_none = find_interstellar_offers(
            cache, dc_replace(cfg_any, home_station_id=None),
            include_intra=True)
        offers_narrow = find_interstellar_offers(
            cache, dc_replace(cfg_any, home_station_id=84792),
            include_intra=True)
        check(bool(offers_none),
              "синтетика даёт offers при home_station_id=None")
        check(len(offers_narrow) < len(offers_none),
              "движок сужает закупку при home_station_id != None "
              "(демо побочного эффекта): %d vs %d"
              % (len(offers_narrow), len(offers_none)))
        buys_none = {o.buy_station_name for o in offers_none}
        check(len(buys_none) > 1,
              "при home_station_id=None закупка НЕ сужена до станции "
              "игрока: %s" % sorted(buys_none))
    finally:
        win.close()


# ------------------------------------------------------------------ п. 10


def test_grouped_warnings_and_fast_local():
    """Пункт 10: >20 одинаковых предупреждений -> <=5 примеров + счётчик;
    _on_fast_local_finished при непустом warnings пишет в search_notes_label
    и лог (мок); region_note_label (F-TR-2) не содержит предупреждений."""
    from unittest import mock
    from PySide6.QtWidgets import QApplication
    from app.settings import default_settings
    from app.window import MainWindow, _grouped_warning_lines
    from test_ui_smoke import FakeDataLayer
    app = QApplication.instance() or QApplication([])
    s = default_settings()
    s.player_system = "HIP 97950"
    s.close_to_tray = False
    win = MainWindow(FakeDataLayer(), s, None)
    try:
        win.show()
        _wait_idle(win, app)
        # >20 одинаковых предупреждений. Эталон — дословно экранная строка
        # v2-движка (UX-A1, вердикт 05 §2а: ренейм «нет данных о палах» —
        # глосс термина + следствие «корабль может не сесть»; подстрока
        # «нет данных о палах» сохранена намеренно — запинена в тестах
        # других волн).
        warns = ["Станция 'Станция %d': нет данных о палах (посадочных "
                 "площадках) — допущена в расчёт без проверки; корабль "
                 "может не сесть" % i for i in range(25)]
        lines = _grouped_warning_lines(warns)
        check(len(lines) == 1, "одна группа шаблона: %s" % lines)
        check("— 25" in lines[0], "счётчик 25 в группе: %s" % lines[0])
        check("Станция 0»" in lines[0] and "Станция 4»" in lines[0]
              and "Станция 5»" not in lines[0],
              "показаны первые 5 имён: %s" % lines[0])
        check("и ещё 20" in lines[0], "«…и ещё 20»: %s" % lines[0])
        # _on_fast_local_finished с warnings: плашка + лог (мок)
        cache = _synth_cache()
        from app.trade_engine import TradeConfig
        from app.window import (_compute_region_offers, _price_index,
                                _RegionRow, rank_interstellar_offers)
        cfg = TradeConfig(ship_name="Sidewinder", cargo_max_t=2, pad_size="S",
                          capital_cr=390_801, max_price_age_h=None,
                          home_station_id=None)
        offers, _ih = _compute_region_offers(cache, cfg, area_mode="system",
                                             only_anchor=False)
        check(bool(offers), "синтетика даёт offers для system-охвата")
        idx = _price_index(cache)
        from app.window import _prices_of
        rows = []
        for o in rank_interstellar_offers(offers)[:1]:
            bp_, sp_ = _prices_of(idx, o)
            rows.append(_RegionRow(o, bp_ or 1000, sp_ or 2000))
        result = {
            "seq": win._quick_seq, "status": "ok", "error": "",
            "stale_hint": 0, "warnings": warns[:6], "cache": cache,
            "anchor": "HIP 97950", "radius_ly": 20.0,
            "only_anchor": False, "area_mode": "system", "area_jumps": 3,
            "intra_fallback": False, "intra_hidden": 0,
            "fast_local": True, "age_hidden": None, "buy_point": None,
            "offers": rows,
        }
        win._region_running = False
        win._quick_running = False
        win.region_search_btn.setEnabled(True)
        import app.window as wm
        with mock.patch.object(wm, "log", mock.Mock()) as mlog:
            win._on_fast_local_finished(result)
        notes = win.search_notes_label.text()
        check("нет данных о палах" in notes,
              "warnings попали в search_notes_label: %s" % notes[:200])
        check(any("нет данных о палах" in str(a)
                  for c in mlog.warning.call_args_list for a in c.args),
              "log.warning на группу сделан: %s"
              % [c.args for c in mlog.warning.call_args_list])
        # F-TR-2: region_note_label — метка возраста/фазы, НЕ предупреждения
        check("нет данных о палах" not in win.region_note_label.text(),
              "region_note_label не содержит warnings (F-TR-2): %s"
              % win.region_note_label.text())
    finally:
        win.close()


def test_pads_warning_renamed_ux_a1():
    """UX-A1 (вердикт 05 §2а): экранная строка предупреждения о палах v2
    (якорь) содержит глосс термина и торговое следствие «корабль может не
    сесть»; подстрока «нет данных о палах» сохранена — запинена в тестах
    других волн (синхронный ренейм с пином :535-536). Красный до: старая
    формулировка «допущена без проверки палы» следствия НЕ несёт."""
    from app.trade_engine import TradeConfig, find_interstellar_offers
    cache = _synth_cache()
    cache["systems"][0]["stations"][1]["landing_pads"] = None
    cfg = TradeConfig(ship_name="Sidewinder", cargo_max_t=2, pad_size="S",
                      capital_cr=390_801, max_price_age_h=None,
                      home_station_id=None)
    warns: list = []
    find_interstellar_offers(cache, cfg, on_warning=warns.append)
    check(any("Hoffman Installation" in w
              and "нет данных о палах" in w
              and "корабль может не сесть" in w for w in warns),
          "UX-A1: предупреждение о палах (якорь) — глосс + следствие: %s"
          % warns[:2])
    check(not any("допущена без проверки палы" in w for w in warns),
          "UX-A1: старая формулировка v2 ушла: %s" % warns[:2])


def test_pads_warning_v1_gloss_ux_c1():
    """WM-UX-C1 P2-1 (находки UX-1 F1 / UX-2 P2-UX2-F2): v1-предупреждение
    (find_trades, обычный поиск) несёт тот же глосс «(посадочных площадках)»
    и следствие «корабль может не сесть», что и v2-строки. Подстрока
    «допущена без проверки палы» СОХРАНЕНА — запинена в
    test_search_pads_scope_fix.py:97 и test_trade_engine.py:330 (файлы
    других волн). Красный до: v1-строка глосса/следствия не несла."""
    from app.data_layer import StationInfo
    from app.trade_engine import TradeConfig, find_trades
    iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    st = StationInfo(
        station_id=84792, system_id64=999, station_name="Chamberlain's Rest",
        station_type="Outpost", pads_large=None, pads_medium=None,
        pads_small=None, market_update_time=None, update_time_valid=False,
        data_date=iso, source="test", verified_at=iso)
    cfg = TradeConfig(ship_name="Sidewinder", cargo_max_t=2, pad_size="S",
                      capital_cr=390_801, max_price_age_h=None)
    warns: list = []
    find_trades([], cfg, [st], on_warning=warns.append)
    check(any("Chamberlain's Rest" in w
              and "нет данных о палах (посадочных площадках)" in w
              and "допущена без проверки палы" in w
              and "корабль может не сесть" in w for w in warns),
          "WM-UX-C1 P2-1: v1-предупреждение — глосс + следствие: %s"
          % warns[:2])


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    test_resolve_ok_and_plate()
    test_resolve_not_found_verbatim()
    test_resolve_ambiguous_and_cross_system()
    test_resolve_no_docked()
    test_resolve_id_spaces_not_mixed()
    test_any_mode_no_narrowing_window()
    test_v2_cfg_reset_direct()
    test_any_mode_offline_hybrid_paths()
    test_recalc_region_view_and_engine_demo()
    test_grouped_warnings_and_fast_local()
    test_pads_warning_renamed_ux_a1()
    test_pads_warning_v1_gloss_ux_c1()
    app.processEvents()
    print("OK test_buy_point_contract: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())