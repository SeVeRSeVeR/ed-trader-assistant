"""Волна WM-D, корень D-2 — intra-fallback отсутствует в `FastLocalWorker`.

Блок «кэш содержит ТОЛЬКО систему якоря, а галочка only_anchor снята —
считаем внутрисистемные сделки и явно подписываем» существует ТОЛЬКО в
`RegionWorker.run` (app/window.py:1993-2014). В `FastLocalWorker.run`
(:2084-2132) его нет, признак зашит в `False` в `_emit` (:2079), а хендлер
`_on_fast_local_finished` (:5396-5515) `intra_fallback` не читает вовсе
(читает только `_on_region_search_finished` :6466-6472).

`FastLocalWorker` вызывают ТРИ места: :5115 (offline), :5312 (гибрид,
TTL-пропуск онлайн-фазы), :5949 (пересчёт фазы 0) — фикс обязан покрывать
ВСЕ три (правка вынесена в ОДНУ функцию рядом с `_compute_region_offers`,
ветки не разъезжаются).

Сценарии матрицы: M1-CA-005 (P1), M3-P0H-012 (P1) — offline-путь; здесь
покрыты offline + гибрид (:5312) + фаза 0 (:5949).

ЛОВУШКА воспроизведения (обязательно к учёту): дефолт `strict_stock=True`
(app/settings.py:88) отсеивает пару Sellings Holdings → Ross Silo (Silver,
supply=0 на строке покупки) — без контролов сценария прогон даёт 1 пару
вместо 2. Тесты задают контролы ЯВНО (strict_stock=False,
strict_demand=False — controls M1-CA-005).

Красный до правки: все три теста (offline-путь даёт пустой экран вместо
2 intra-строк с пометкой fallback).

Сеть запрещана: QuickCheckWorker фаза 1 — мок (никогда не эммитит);
fetch_region_data / subprocess.Popen — tripwire с падением.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_wm_d2_intra_fallback_fast.py
"""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Изоляция WM-D (задание волны): профиль задаётся ДО импортов app.*.
_ROOT = Path(__file__).resolve().parents[2]
_PROFILES = _ROOT / "_scratch" / "night30-lab" / "profiles" / "WM-D"
_UD = _PROFILES / "user_data"
_JD = _PROFILES / "journal"
os.environ.setdefault("ED_TRADER_USER_DATA", str(_UD))
os.environ.setdefault("ED_JOURNAL_DIR", str(_JD))

ROOT = _ROOT
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_PADS = {"large": False, "medium": True, "small": True}


def _st(sid, name, coms):
    ts = _iso_now()
    return {"id": sid, "name": name, "type": "Outpost",
            "landing_pads": _PADS, "market_update_time": ts,
            "data_date": ts, "prohibited_commodities": [],
            "commodities": coms}


def _anchor_only_cache():
    """HIP 97950 — ЕДИНСТВЕННАЯ система кэша (anchor-only, после «Только
    система якоря» / импорта Market.json; meta.fallback_source=
    'anchor_import' — DEF-017). Ожидаемые intra-пары (M1-CA-005/
    M3-P0H-012): Chamberlain's Rest → Ross Silo (Gold) и Sellings
    Holdings → Ross Silo (Silver). ЛОВУШКА: у Sellings строка покупки
    Silver с supply=0 — дефолт strict_stock=True отсеял бы её (1 пара
    вместо 2); контролы сценария strict_stock=False задаются явно."""
    return {
        "meta": {"anchor": "HIP 97950", "radius_ly": 10.0,
                 "generated_at": _iso_now(), "only_anchor": True,
                 "fallback_source": "anchor_import"},
        "anchor": {"name": "HIP 97950", "coords": {"x": 0, "y": 0, "z": 0}},
        "systems": [
            {"name": "HIP 97950", "id64": 2557619442410,
             "coords": {"x": 0, "y": 0, "z": 0},
             "stations": [
                 _st(84792, "Chamberlain's Rest",
                     [{"symbol": "Gold", "name": "Gold",
                       "category": "Metals", "buy_price": 2000,
                       "sell_price": 0, "supply": 50}]),
                 _st(43790, "Sellings Holdings",
                     [{"symbol": "Silver", "name": "Silver",
                       "category": "Metals", "buy_price": 500,
                       "sell_price": 0, "supply": 0}]),
                 _st(87580, "Ross Silo",
                     [{"symbol": "Gold", "name": "Gold",
                       "category": "Metals", "buy_price": 0,
                       "sell_price": 3500, "demand": 50},
                      {"symbol": "Silver", "name": "Silver",
                       "category": "Metals", "buy_price": 0,
                       "sell_price": 1500, "demand": 50}]),
             ]},
        ],
    }


_EXPECTED_PAIRS = {("Chamberlain's Rest", "Ross Silo", "Gold"),
                   ("Sellings Holdings", "Ross Silo", "Silver")}


def _no_net(*a, **k):
    raise AssertionError("СЕТЬ/подпроцесс в offline-тесте WM-D D-2: %s %s"
                         % (a, k))


def _wait_idle(win, timeout=20.0):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    t0 = time.time()
    while (win._search_running or win._region_running
           or win._mining_running) and time.time() - t0 < timeout:
        app.processEvents()
        time.sleep(0.05)
    app.processEvents()


def _wait_for(pred, timeout=20.0):
    """Ожидание условия рендера (воркеры QThreadPool — сигнал в UI-поток
    только через processEvents)."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    t0 = time.time()
    while not pred() and time.time() - t0 < timeout:
        app.processEvents()
        time.sleep(0.05)
    app.processEvents()


def _wait_offline_render(win, timeout=20.0):
    """Offline-путь: _region_running снят в _on_fast_local_finished."""
    _wait_idle(win, timeout)


def _make_win(strict_off=True):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    s = default_settings()
    s.player_system = "HIP 97950"
    s.buy_point_mode = "any"
    s.close_to_tray = False
    win = MainWindow(FakeDataLayer(), s, None)
    win.show()
    _wait_idle(win)
    win.region_anchor_combo.setCurrentText("HIP 97950")
    win.region_radius_spin.setValue(10)
    win.area_mode_combo.setCurrentIndex(
        win.area_mode_combo.findData("anchor"))
    win.region_only_anchor_chk.setChecked(False)
    if strict_off:
        # ЛОВУШКА strict_stock: контролы сценария M1-CA-005 задаются ЯВНО.
        win.strict_stock_chk.setChecked(False)
        win.strict_demand_chk.setChecked(False)
    return win


def _check_render(win):
    """Общие утверждения рендера intra-fallback (все три call-site)."""
    check(win.states.currentWidget() is win._region_results_page,
          "страница результатов (пустой экран — дефект D-2)")
    check(win.region_table.rowCount() == 2,
          "2 intra-пары (ловушка strict_stock закрыта контролами): %d"
          % win.region_table.rowCount())
    pairs = {(r.offer.buy_station_name, r.offer.sell_station_name,
              r.offer.symbol) for r in win._region_offers}
    check(pairs == _EXPECTED_PAIRS,
          "пары Ch→Ross Gold и Sellings→Ross Silver: %s" % sorted(pairs))
    note = win.region_note_label.text()
    check("внутрисистемные сделки" in note,
          "честная пометка fallback (единый текст): %s" % note)
    check("HIP 97950" in note, "якорь в пометке fallback: %s" % note)


def test_intra_fallback_offline():
    """D-2 / M1-CA-005+M3-P0H-012, call-site window.py:5115 (offline):
    `_proceed_offline_search` → RegionCacheReadWorker → FastLocalWorker →
    `_on_fast_local_finished`. До правки: пустой экран, 0 строк
    (SEARCH_DONE reason=no_data), пометки нет."""
    import app.sync_service as ss
    win = _make_win()
    try:
        with mock.patch.object(ss, "load_region_cache_any",
                               return_value=_anchor_only_cache()), \
             mock.patch.object(ss, "fetch_region_data", _no_net), \
             mock.patch("subprocess.Popen", _no_net):
            win._proceed_offline_search()
            _wait_offline_render(win)
        _check_render(win)
    finally:
        win.close()


def test_intra_fallback_hybrid_phase0():
    """D-2, call-site window.py:5312 (гибрид, фаза 0 по сохранённым
    данным): `_on_hybrid_cache_read` с прочитанным anchor-кэшем →
    FastLocalWorker. QuickCheckWorker (фаза 1) — мок БЕЗ эмита: сети нет,
    фаза 1 в тесте не завершается (это не предмет теста). До правки:
    тот же пустой экран."""
    import app.window as wm
    from PySide6.QtCore import QRunnable, QObject, Signal
    win = _make_win()

    class _FakeQuick(QRunnable, QObject):
        finished = Signal(object)

        def __init__(self, *a, **kw):
            super().__init__()
            QObject.__init__(self)

        def run(self):
            pass  # ничего не эммитим — фаза 1 не финализирует

    try:
        win._quick_seq += 1
        seq = win._quick_seq
        win._hybrid_read_ctx = {
            "anchor": "HIP 97950", "radius": 10.0, "only_anchor": False,
            "cfg": win._v2_cfg_from_form(10.0), "area_mode": "anchor",
            "area_jumps": 3, "ttl_s": 600.0, "token": win._search_token}
        result = {"seq": seq, "kind": "fast", "cache": _anchor_only_cache(),
                  "error": "", "age_h": None, "unknown_n": 0, "fresh": None}
        with mock.patch.object(wm, "QuickCheckWorker", _FakeQuick), \
             mock.patch.object(wm.sync_service, "fetch_region_data", _no_net), \
             mock.patch("subprocess.Popen", _no_net):
            win._on_hybrid_cache_read(result)
            _wait_for(lambda: bool(win._region_offers)
                      or win.states.currentWidget()
                      is win._region_results_page)
        _check_render(win)
    finally:
        win.close()


def test_intra_fallback_phase0_refresh():
    """D-2, call-site window.py:5949 (пересчёт фазы 0 на свежих ценах):
    `_on_phase0_refresh_read` → FastLocalWorker →
    `_on_phase0_refresh_finished` → `_on_fast_local_finished`. До правки:
    тот же пустой экран."""
    import app.window as wm
    from app.trade_engine import TradeConfig
    win = _make_win()
    cfg = TradeConfig(ship_name="Adder", cargo_max_t=30, pad_size="S",
                      capital_cr=1_000_000, max_price_age_h=None,
                      strict_stock=False, strict_demand=False,
                      home_station_id=None)
    try:
        win._quick_seq += 1
        seq = win._quick_seq
        win._phase0_refresh_ctx = {
            "seq": seq, "anchor": "HIP 97950", "radius": 10.0, "cfg": cfg,
            "area_mode": "anchor", "only_anchor": False, "area_jumps": 3,
            "plate_text": ""}
        result = {"seq": seq, "kind": "fast", "cache": _anchor_only_cache(),
                  "error": "", "age_h": None, "unknown_n": 0}
        with mock.patch.object(wm.sync_service, "fetch_region_data",
                               _no_net), \
             mock.patch("subprocess.Popen", _no_net):
            win._on_phase0_refresh_read(result)
            _wait_for(lambda: bool(win._region_offers)
                      or win.states.currentWidget()
                      is win._region_results_page)
        _check_render(win)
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
    test_intra_fallback_offline()
    test_intra_fallback_hybrid_phase0()
    test_intra_fallback_phase0_refresh()
    app.processEvents()
    print("OK test_wm_d2_intra_fallback_fast: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())