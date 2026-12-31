"""Волна WM-D, корень D-1 — плашка точки закупки «Закупка только на …»
печатается безусловно в ветке ok (`_buy_point_note_and_log`,
app/window.py:1549-1555), в том числе при пустой выдаче (M4-MARKET-002,
DEF-002) и когда точка закупки ФАКТИЧЕСКИ НЕ сузила сторону покупки
(M1-BP-013: станция журнала в другой системе — движок честно предупреждает
«домашняя станция id=… не найдена …» и считает покупку по всем станциям
якоря/охвата).

Требуемое поведение (WAVE-D-PROMPT, раздел D-1):
  - «Закупка только на …» — только когда home_station_id действительно
    сузил сторону покупки в фактическом расчёте И выдача непустая;
  - иначе — честная плашка «Точка закупки вне охвата — расчёт по всем
    станциям охвата» (+ факт «вне системы-якоря», если система точки
    известна и отличается от якоря — фрагмент матрицы M1-BP-013);
  - при пустой выдаче ok-плашки нет (DEF-002);
  - offline-ветка пустой выдачи НЕ оставляет ранее поставленную плашку
    (асимметрия очистки: `_on_fast_local_finished` vs
    `_on_region_search_finished:6458`).

Цитирование warning движка РАЗДЕЛЬНО по адресам (тексты РАЗНЫЕ):
  - trade_engine.py:656-658 (find_interstellar_offers, охват anchor):
    «домашняя станция id=%s не найдена в кэше региона — покупка из всех
    станций якоря '%s'»;
  - trade_engine.py:948-949 (find_area_offers, охваты system/radius/jumps):
    «домашняя станция id=%s не найдена в охватах — покупка из всех
    станций охвата».

Сценарии матрицы: M1-BP-013 (P1, охват anchor и system), M4-MARKET-002
(P0, пустая выдача). ОТЛОЖЕНО ДО КОНСИЛИУМА (не чинится здесь): напряжение
clauses «ok-плашка НЕ показывается» / «видимость — после фиксов
DEF-003/004/006» в expected M4-MARKET-002.

Красный до правки: test_bp013_* (ok-плашка на выдаче без сужения),
test_market002_* (ok-плашка на пустой выдаче / выживание плашки).
test_ok_plate_kept_when_narrowed_and_rows и test_note_and_log_unit —
страховка от перелечения (зеленые и до, и после).

Сеть запрещена: load_region_cache_any — мок; fetch_region_data /
subprocess.Popen — tripwire с падением.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_wm_d1_buy_point_plate.py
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
# При запуске через run_all.py переменные уже заданы агрегатором —
# setdefault его значения не перетирает.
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


def _com(symbol, buy=0, sell=0, supply=None, demand=None):
    """Строка рынка: buy>0 — станция ПОКУПАЕТ (supply по умолчанию 50 —
    ловушка strict_stock не срабатывает); sell>0 — ПРОДАЁТ (demand 50)."""
    row = {"symbol": symbol, "name": symbol,
           "category": "Metals" if symbol in ("Gold", "Silver", "Copper",
                                              "Platinum")
           else "Consumer Items"}
    if buy:
        row["buy_price"] = buy
        row["supply"] = 50 if supply is None else supply
    if sell:
        row["sell_price"] = sell
        row["demand"] = 50 if demand is None else demand
    return row


def _bp_cache():
    """HIP 97950 (якорь, 0,0,0): Chamberlain's Rest покупает Gold/SE,
    Hoffman покупает Gold, Ross Silo продаёт Gold/SE, Sellings покупает
    Copper. Соседняя Wailtsu (10 ly): Wailtsu Hub (id 201) продаёт
    Gold/SE — сторона продажи охвата anchor."""
    return {
        "meta": {"anchor": "HIP 97950", "radius_ly": 20.0,
                 "generated_at": _iso_now(), "only_anchor": False},
        "anchor": {"name": "HIP 97950", "coords": {"x": 0, "y": 0, "z": 0}},
        "systems": [
            {"name": "HIP 97950", "id64": 2557619442410,
             "coords": {"x": 0, "y": 0, "z": 0},
             "stations": [
                 _st(84792, "Chamberlain's Rest",
                     [_com("Gold", buy=2000),
                      _com("SurvivalEquipment", buy=564)]),
                 _st(3221821952, "Hoffman Installation",
                     [_com("Gold", buy=2000)]),
                 _st(87580, "Ross Silo",
                     [_com("Gold", sell=3500),
                      _com("SurvivalEquipment", sell=3731)]),
                 _st(43790, "Sellings Holdings", [_com("Copper", buy=500)]),
             ]},
            {"name": "Wailtsu", "id64": 777001,
             "coords": {"x": 10, "y": 0, "z": 0},
             "stations": [
                 _st(201, "Wailtsu Hub",
                     [_com("Gold", sell=4000),
                      _com("SurvivalEquipment", sell=3000)]),
             ]},
        ],
    }


def _kamara_cache():
    """M4-MARKET-002: anchor-кэш из ОДНОЙ станции (Kamara, id 105) —
    внутрисистемных пар физически нет, выдача пуста."""
    return {
        "meta": {"anchor": "HIP 97950", "radius_ly": 10.0,
                 "generated_at": _iso_now(), "only_anchor": True,
                 "fallback_source": "anchor_import"},
        "anchor": {"name": "HIP 97950", "coords": {"x": 0, "y": 0, "z": 0}},
        "systems": [
            {"name": "HIP 97950", "id64": 2557619442410,
             "coords": {"x": 0, "y": 0, "z": 0},
             "stations": [
                 _st(105, "Kamara Metallurgic Facility",
                     [_com("Gold", buy=2000)]),
             ]},
        ],
    }


def _no_net(*a, **k):
    raise AssertionError("СЕТЬ/подпроцесс в offline-тесте WM-D D-1: %s %s"
                         % (a, k))


def _patch_journal(loc):
    import app.window as wm
    orig = wm.journal_tracker.read_current_location
    wm.journal_tracker.read_current_location = lambda *a, **k: loc
    return orig


def _wait_idle(win, timeout=15.0):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    t0 = time.time()
    while (win._search_running or win._region_running
           or win._mining_running) and time.time() - t0 < timeout:
        app.processEvents()
        time.sleep(0.05)
    app.processEvents()


def _make_win(app, mode="my_station"):
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    s = default_settings()
    s.player_system = "HIP 97950"
    s.buy_point_mode = mode
    s.close_to_tray = False
    win = MainWindow(FakeDataLayer(), s, None)
    win.show()
    _wait_idle(win)
    win.region_anchor_combo.setCurrentText("HIP 97950")
    win.region_radius_spin.setValue(10)
    return win


def _setup_form(win, area_mode, only_anchor):
    win.area_mode_combo.setCurrentIndex(
        win.area_mode_combo.findData(area_mode))
    win.region_only_anchor_chk.setChecked(bool(only_anchor))


# ------------------------------------------------------------------ D-1 живой


def test_bp013_anchor_out_of_scope_plate():
    """M1-BP-013 (охват anchor): журнал — «Wailtsu Hub» (Wailtsu), вне
    системы-якоря. Движок предупреждает «…не найдена в кэше региона —
    покупка из всех станций якоря» (trade_engine.py:656-658) и НЕ сужает
    сторону покупки. ok-плашка «Закупка только на …» недопустима (она
    противоречит и warning'у, и выдаче); вместо неё — честная плашка
    «вне охвата» (+ факт «вне системы-якоря» — фрагмент матрицы)."""
    import app.sync_service as ss
    import app.window as wm
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    win = _make_win(app)
    _setup_form(win, "anchor", False)
    orig = _patch_journal({"system": "Wailtsu", "station": "Wailtsu Hub",
                           "docked": True, "market_id": None})
    try:
        with mock.patch.object(ss, "load_region_cache_any",
                               return_value=_bp_cache()), \
             mock.patch.object(ss, "fetch_region_data", _no_net), \
             mock.patch("subprocess.Popen", _no_net):
            win._proceed_offline_search()
            _wait_idle(win)
        notes = win.search_notes_label.text()
        check(win.states.currentWidget() is win._region_results_page,
              "страница результатов (выдача непустая)")
        check(win.region_table.rowCount() > 0,
              "выдача непустая: %d строк" % win.region_table.rowCount())
        buys = {r.offer.buy_station_name for r in win._region_offers}
        check("Wailtsu Hub" not in buys,
              "сторона покупки НЕ сужена до Wailtsu Hub (все покупки — "
              "станции якоря): %s" % sorted(buys))
        check("Закупка только на" not in notes,
              "D-1: ok-плашка недопустима при отсутствии сужения: %s" % notes)
        check("вне охвата" in notes,
              "честная плашка «вне охвата»: %s" % notes)
        check("вне системы-якоря" in notes,
              "факт «вне системы-якоря» (фрагмент матрицы M1-BP-013): %s"
              % notes)
        check("не найдена в кэше региона" in notes,
              "warning движка :656-658 не потерян (текст КЭША РЕГИОНА): %s"
              % notes)
    finally:
        wm.journal_tracker.read_current_location = orig
        win.close()


def test_bp013s_system_out_of_scope_plate():
    """M1-BP-013 (охват system): тот же резолв, другой путь движка —
    find_area_offers предупреждает ИНЫМ текстом «…не найдена в охватах —
    покупка из всех станций охвата» (trade_engine.py:948-949). Плашка —
    та же честная логика (правка в ОДНОМ месте)."""
    import app.sync_service as ss
    import app.window as wm
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    win = _make_win(app)
    _setup_form(win, "system", False)
    orig = _patch_journal({"system": "Wailtsu", "station": "Wailtsu Hub",
                           "docked": True, "market_id": None})
    try:
        with mock.patch.object(ss, "load_region_cache_any",
                               return_value=_bp_cache()), \
             mock.patch.object(ss, "fetch_region_data", _no_net), \
             mock.patch("subprocess.Popen", _no_net):
            win._proceed_offline_search()
            _wait_idle(win)
        notes = win.search_notes_label.text()
        check(win.region_table.rowCount() > 0,
              "выдача непустая (system-охват): %d"
              % win.region_table.rowCount())
        check("Закупка только на" not in notes,
              "D-1: ok-плашка недопустима при отсутствии сужения: %s" % notes)
        check("вне охвата" in notes,
              "честная плашка «вне охвата»: %s" % notes)
        check("не найдена в охватах" in notes,
              "warning движка :948-949 не потерян (текст ОХВАТОВ): %s"
              % notes)
    finally:
        wm.journal_tracker.read_current_location = orig
        win.close()


def test_market002_recalc_empty_no_ok_plate():
    """M4-MARKET-002 (пересчёт при пустой выдаче): anchor-кэш из ОДНОЙ
    станции, журнал пришвартован там, галочка ON — резолв ok, выдача пуста.
    ok-плашка на пустой выдаче НЕ показывается (DEF-002). Плашки «не
    найдена в источнике цен» тоже нет (резолв успешен)."""
    import app.window as wm
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    win = _make_win(app)
    win._last_region = {"anchor": "HIP 97950", "radius": 10.0,
                        "cache": _kamara_cache()}
    _setup_form(win, "anchor", True)
    orig = _patch_journal({"system": "HIP 97950",
                           "station": "Kamara Metallurgic Facility",
                           "docked": True})
    try:
        ok = win._recalc_region_view("anchor")
        notes = win.search_notes_label.text()
        check(ok is True, "пересчёт выполнен")
        check(win.states.currentWidget() is win._empty_page,
              "пустая страница (выдача пуста)")
        check("Закупка только на" not in notes,
              "D-1/DEF-002: ok-плашка на ПУСТОЙ выдаче: %s" % notes)
        check("не найдена в источнике цен" not in notes,
              "резолв успешен — плашки not_found нет (матрица): %s" % notes)
    finally:
        wm.journal_tracker.read_current_location = orig
        win.close()


def test_market002_offline_empty_clears_notes():
    """M4-MARKET-002 (offline-путь, асимметрия очистки): на label заранее
    стоит ok-плашка (как после пересчёта при смене точки закупки); offline-
    поиск с пустой выдачей — пустая ветка `_on_fast_local_finished`
    обязана гасить заметки (симметрично `_on_region_search_finished:6458`),
    иначе плашка ВЫЖИВАЕТ на пустой странице."""
    import app.sync_service as ss
    import app.window as wm
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    win = _make_win(app)
    _setup_form(win, "anchor", True)
    orig = _patch_journal({"system": "HIP 97950",
                           "station": "Kamara Metallurgic Facility",
                           "docked": True})
    stale = "Закупка только на: «Kamara Metallurgic Facility» (HIP 97950)."
    try:
        win._set_search_notes([stale])
        with mock.patch.object(ss, "load_region_cache_any",
                               return_value=_kamara_cache()), \
             mock.patch.object(ss, "fetch_region_data", _no_net), \
             mock.patch("subprocess.Popen", _no_net):
            win._proceed_offline_search()
            _wait_idle(win)
        check(win.states.currentWidget() is win._empty_page,
              "пустая страница")
        notes = win.search_notes_label.text()
        check(stale not in notes and "Закупка только на" not in notes,
              "D-1: пустая выдача НЕ оставляет ok-плашку (асимметрия "
              "очистки закрыта): %s" % notes)
    finally:
        wm.journal_tracker.read_current_location = orig
        win.close()


def test_ok_plate_kept_when_narrowed_and_rows():
    """Страховка от перелечения: my_station — станция В системе якоря
    (Chamberlain's Rest), выдача непустая, движок НЕ предупреждал о промахе
    id — сужение применено, ok-плашка ЧЕСТНА и обязана остаться. (Зелёный
    и до, и после правки.)"""
    import app.sync_service as ss
    import app.window as wm
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    win = _make_win(app)
    _setup_form(win, "anchor", False)
    orig = _patch_journal({"system": "HIP 97950",
                           "station": "Chamberlain's Rest",
                           "docked": True})
    try:
        with mock.patch.object(ss, "load_region_cache_any",
                               return_value=_bp_cache()), \
             mock.patch.object(ss, "fetch_region_data", _no_net), \
             mock.patch("subprocess.Popen", _no_net):
            win._proceed_offline_search()
            _wait_idle(win)
        notes = win.search_notes_label.text()
        check(win.region_table.rowCount() > 0, "выдача непустая")
        buys = {r.offer.buy_station_name for r in win._region_offers}
        check(buys == {"Chamberlain's Rest"},
              "сужение применено: покупки только на Chamberlain's Rest: %s"
              % sorted(buys))
        check("Закупка только на: «Chamberlain's Rest» (HIP 97950)."
              in notes,
              "ok-плашка сохранена при честном сужении: %s" % notes)
        check("вне охвата" not in notes,
              "честная плашка не нужна — сужение применено: %s" % notes)
    finally:
        wm.journal_tracker.read_current_location = orig
        win.close()


# ------------------------------------------------------------------ D-1 юнит


def test_note_and_log_unit():
    """Юнит-уровень `_buy_point_note_and_log` (новые параметры narrowed /
    n_rows / anchor): старый вызов (данных о расчёте нет) — плашка как
    раньше (обратная совместимость с test_buy_point_contract); пустая
    выдача — плашки нет; промах сужения — честная плашка."""
    from app.window import _buy_point_note_and_log
    note, lw = _buy_point_note_and_log("ok", "Wailtsu Hub", "Wailtsu")
    check(note == "Закупка только на: «Wailtsu Hub» (Wailtsu)."
          and lw is None,
          "старый вызов (без narrowed/n_rows) — поведение как раньше: %r"
          % (note,))
    note, lw = _buy_point_note_and_log("ok", "Kamara", "HIP 97950", 0,
                                       n_rows=0)
    check(note is None and lw is None,
          "пустая выдача — ok-плашки нет (DEF-002): %r" % (note,))
    note, lw = _buy_point_note_and_log("ok", "Wailtsu Hub", "Wailtsu", 0,
                                       narrowed=False, n_rows=3,
                                       anchor="HIP 97950")
    check(note is not None and "вне охвата" in note
          and "расчёт по всем станциям охвата" in note
          and "вне системы-якоря «HIP 97950»" in note,
          "честная плашка при промахе сужения: %r" % (note,))
    check(lw is None, "log.warning не дублирует warning движка: %r" % (lw,))
    note, lw = _buy_point_note_and_log("ok", "Chamberlain's Rest",
                                       "HIP 97950", 0, narrowed=True,
                                       n_rows=2, anchor="HIP 97950")
    check(note == "Закупка только на: «Chamberlain's Rest» (HIP 97950).",
          "ок-плашка при сужении и непустой выдаче: %r" % (note,))
    # система станции == якорю — факт «вне системы-якоря» НЕ добавляется
    # (даже при narrowed=False — другой сценарий промаха, напр. палы):
    note, lw = _buy_point_note_and_log("ok", "X Station", "HIP 97950", 0,
                                       narrowed=False, n_rows=3,
                                       anchor="HIP 97950")
    check(note is not None and "вне охвата" in note
          and "вне системы-якоря" not in note,
          "промах внутри якоря — без ложного «вне системы-якоря»: %r"
          % (note,))
    # ветки not_found/ambiguous/no_docked не тронуты (дословно вердикт 03):
    note, lw = _buy_point_note_and_log("not_found", "Carvalho", "Sol",
                                       n_rows=0)
    check(note is not None and "не найдена в источнике цен" in note,
          "not_found не зависит от пустой выдачи: %r" % (note,))


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    test_bp013_anchor_out_of_scope_plate()
    test_bp013s_system_out_of_scope_plate()
    test_market002_recalc_empty_no_ok_plate()
    test_market002_offline_empty_clears_notes()
    test_ok_plate_kept_when_narrowed_and_rows()
    test_note_and_log_unit()
    app.processEvents()
    print("OK test_wm_d1_buy_point_plate: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())