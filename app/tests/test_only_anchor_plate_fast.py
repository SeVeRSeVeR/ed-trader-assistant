"""app/tests/test_only_anchor_plate_fast.py — DEF-003 (вердикт 04 §3):
ONLY_ANCHOR_PLATE недостижим в fast/offline-пути + thin-ветка лжёт про петли.

Покрывает (планы D2/D4 объединены, каноническое имя D5):
  (1) хелпер `_anchor_only_scope_note` — ОДИН алгоритм для всех трёх путей
      рендера заметки охвата (v2 / recalc / fast-offline): условие
      `(amode in ("radius","jumps")) and only_anchor and
      _cache_only_anchor_systems(cache, anchor)`; anchor-карточки (GRID-005/006)
      — плашка НЕПРИМЕНИМА по замыслу;
  (2) offline-путь: radius + only_anchor + кэш только с якорем → заметка
      содержит «только система якоря» (раньше — только age-метка);
  (3) hybrid radius/jumps + непустые петли + таблица фазы 0 → честная плашка
      «Найдено N петель сервера вне выбранного охвата» + кнопка
      «Показать петли сервера» (видна, нажимается; таблица охвата НЕ
      заменяется молча); раньше thin-текст лжал «петель не найдено»;
  (4) thin-текст параметризован по охвату (фразы am_titles вместо hardcode
      «В радиусе %g ly»): system/jumps — свои фразы; anchor — прежняя;
  (5) пустая страница + найденные петли (radius) — итоговый текст НЕ
      утверждает «петель не найдено».

Изоляция: офлайн, без сети; ED_TRADER_USER_DATA/ED_JOURNAL_DIR — временный
каталог (setdefault ДО импорта app). Хелперы окна — из
test_quick_activity_pairing (_make_win/_FakeWorker/check). knowledge/ed.db
и data/ — только чтение.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_only_anchor_plate_fast.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_anchor_plate_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app" / "tests"))

from test_quick_activity_pairing import (  # noqa: E402
    _FakeWorker, _make_win, check)


def _qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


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


def _anchor_only_cache() -> dict:
    """Кэш региона с ОДНОЙ системой (якорь) — клетка 6/8 матрицы охвата."""
    return {"meta": {"anchor": "HIP 97950", "radius_ly": None,
                     "generated_at": "", "source": "test", "stats": {}},
            "anchor": {"name": "HIP 97950"},
            "systems": [{"name": "HIP 97950", "id64": None,
                         "coords": None,
                         "stations": [{"id": 1, "name": "Chamberlain's Rest",
                                       "type": None, "landing_pads": None,
                                       "market_update_time": None,
                                       "data_date": None,
                                       "prohibited_commodities": None,
                                       "commodities": [
                                           {"symbol": "Gold", "name": "Gold",
                                            "category": "", "buy_price": 40000,
                                            "sell_price": 44000,
                                            "demand": 100, "supply": 0}]}]}]}


def _phase2_on_results(win, area_mode: str, only_a: bool = False):
    """Состояние перед фазой 2: таблица фазы 0 на экране (страница
    результатов), снимок режима совпадает, seq/токен свежие."""
    from app.window import _RegionRow
    win.region_radius_spin.setValue(10.0)
    win._quick_mode_snapshot = win._economy_mode()
    win._quick_seq = 1
    win._quick_token = win._search_token
    win._search_t0 = None
    win._region_area_mode = area_mode
    win._v2_search_ctx = {"area_mode": area_mode, "only_anchor": only_a}
    row0 = _RegionRow(_fake_offer("Gold", "HIP 97950", "Wailtsu"),
                      46000, 48000)
    win._region_offers = [row0]
    win._populate_region_results([row0])
    win.states.setCurrentWidget(win._region_results_page)
    return _RegionRow, row0


# ------------------------------------------------- (1) хелпер (единый алгоритм)


def test_anchor_only_scope_note_helper():
    """Хелпер `_anchor_only_scope_note` существует и ОДИН алгоритм:
    radius/jumps + only_anchor + кэш только с якорем -> ONLY_ANCHOR_PLATE;
    иначе None (anchor/system-охваты, галочка ВЫКЛ, чужой/пустой кэш)."""
    import app.window as wm
    helper = getattr(wm, "_anchor_only_scope_note", None)
    check(helper is not None,
          "хелпер _anchor_only_scope_note существует (единый алгоритм "
          "для всех трёх путей рендера)")
    cache = _anchor_only_cache()
    check(helper(cache, "HIP 97950", 10.0, True, "radius")
          == wm.ONLY_ANCHOR_PLATE,
          "radius + only_anchor + anchor-only кэш -> ONLY_ANCHOR_PLATE")
    check(helper(cache, "HIP 97950", 10.0, True, "jumps")
          == wm.ONLY_ANCHOR_PLATE, "jumps — так же")
    check(helper(cache, "HIP 97950", 10.0, False, "radius") is None,
          "галочка ВЫКЛ -> плашки нет")
    check(helper(cache, "HIP 97950", 10.0, True, "anchor") is None,
          "anchor-охват -> плашка НЕПРИМЕНИМА (GRID-005/006 — не дублировать)")
    check(helper(cache, "HIP 97950", 10.0, True, "system") is None,
          "system-охват -> плашки нет")
    two_sys = {"systems": [{"name": "HIP 97950"}, {"name": "Wailtsu"}]}
    check(helper(two_sys, "HIP 97950", 10.0, True, "radius") is None,
          "в кэше есть чужие системы -> плашки нет")
    check(helper({}, "HIP 97950", 10.0, True, "radius") is None,
          "пустой кэш -> False из _cache_only_anchor_systems")
    check(helper(None, "HIP 97950", 10.0, True, "radius") is None,
          "кэш=None -> плашки нет")


# ------------------------------------------------- (2) offline-путь (fast)


def test_offline_radius_only_anchor_note():
    """Кейс (a): offline radius + only_anchor + anchor-only кэш — заметка
    fast-пути содержит «только система якоря» (раньше fast-путь плашку
    НЕ рендерил — недостижимость)."""
    win, app = _make_win()
    try:
        from app.window import _RegionRow
        win._quick_seq = 1
        win._quick_age_note = ("Показаны сохранённые данные региона "
                               "(возраст неизвестен).")
        win._on_fast_local_finished({
            "seq": 1, "status": "ok", "error": "", "stale_hint": 0,
            "warnings": [], "cache": _anchor_only_cache(),
            "anchor": "HIP 97950", "radius_ly": 10.0,
            "only_anchor": True, "area_mode": "radius", "area_jumps": 3,
            "intra_fallback": False, "intra_hidden": 0,
            "fast_local": True, "age_hidden": None, "buy_point": None,
            "offers": [_RegionRow(_fake_offer("Gold"), 40000, 44000)],
        })
        app.processEvents()
        note = win.region_note_label.text()
        check("только система якоря" in note,
              "заметка fast/offline-пути содержит «только система якоря»: "
              "%r" % note[:160])
        check("Показаны сохранённые данные региона" in note,
              "age-метка не потеряна (плашка НЕ заменяет заметку молча): %r"
              % note[:160])
    finally:
        win.close()


# ------------------------------------------------- (3) петли при radius/jumps


def test_hybrid_radius_loops_plate_and_button():
    """Кейс (b): hybrid radius + 2 петли сервера + таблица фазы 0 —
    честная плашка «Найдено 2 петли сервера вне выбранного охвата» +
    кнопка «Показать петли сервера» видна; таблица НЕ заменяется молча;
    по клику — петли (заметка «лучшие петли… межзвёздные»)."""
    import app.window as wm
    win, app = _make_win()
    try:
        _RegionRow, row0 = _phase2_on_results(win, "radius")
        loop1 = _fake_offer("Silver", "Wailtsu", "Col 285 Sector")
        loop2 = _fake_offer("Gold", "Vafthruva", "Ross 154")
        with mock.patch.object(
                wm.quick_check, "normalize_loops",
                lambda items, cfg, **kw: {
                    "loops": [],
                    "rows": [(loop1, 100, 200), (loop2, 300, 400)]}):
            win._on_quick_check_finished(
                {"seq": 1, "status": "ok", "loops_items": [{}, {}],
                 "detail": ""})
        app.processEvents()
        plate = win.quick_plate_label.text()
        check("Найдено 2 петли сервера" in plate,
              "честная плашка «найдено 2 петли»: %r" % plate[:160])
        check("петель не найдено" not in plate.lower(),
              "thin-текст НЕ лжёт про петли при radius-охвате: %r"
              % plate[:160])
        check(win.quick_plate.isVisible(), "плашка видна на экране")
        check(win.quick_plate_btns.count() == 1,
              "кнопка одна: «Показать петли сервера»")
        btn = win.quick_plate_btns.itemAt(0).widget()
        check(btn is not None and btn.text() == "Показать петли сервера",
              "подпись кнопки петель: %r"
              % (btn.text() if btn is not None else None))
        check(len(win._region_offers) == 1
              and win._region_offers[0] is row0,
              "таблица охвата НЕ заменена петлями молча")
        win._quick_show_loops_clicked()
        app.processEvents()
        check(len(win._region_offers) == 2,
              "по явному клику петли показаны: %d" % len(win._region_offers))
        notes = win.search_notes_label.text()
        check("лучшие петли" in notes and "межзвёздные" in notes,
              "заметка источника про петли: %r" % notes[:160])
    finally:
        win.close()


def test_hybrid_jumps_loops_plate_and_button():
    """Охват jumps + 2 петли — та же честная плашка + кнопка."""
    import app.window as wm
    win, app = _make_win()
    try:
        win.area_jumps_spin.setValue(2)
        _phase2_on_results(win, "jumps")
        loop1 = _fake_offer("Silver", "Wailtsu", "Col 285 Sector")
        loop2 = _fake_offer("Gold", "Vafthruva", "Ross 154")
        with mock.patch.object(
                wm.quick_check, "normalize_loops",
                lambda items, cfg, **kw: {
                    "loops": [],
                    "rows": [(loop1, 100, 200), (loop2, 300, 400)]}):
            win._on_quick_check_finished(
                {"seq": 1, "status": "ok", "loops_items": [{}, {}],
                 "detail": ""})
        app.processEvents()
        plate = win.quick_plate_label.text()
        check("Найдено 2 петли сервера" in plate,
              "честная плашка при jumps-охвате: %r" % plate[:160])
        check(win.quick_plate_btns.count() == 1,
              "кнопка «Показать петли сервера» есть")
    finally:
        win.close()


def test_hybrid_empty_page_loops_found_honest_text():
    """Пустая страница (фаза 0 пуста) + radius + 2 петли — итоговый текст
    НЕ утверждает «петель не найдено» и называет число петель."""
    import app.window as wm
    win, app = _make_win()
    try:
        win._quick_mode_snapshot = win._economy_mode()
        win._quick_seq = 1
        win._quick_token = win._search_token
        win._search_t0 = None
        win._region_area_mode = "radius"
        win._v2_search_ctx = {"area_mode": "radius", "only_anchor": False}
        win._region_offers = []
        win.states.setCurrentWidget(win._empty_page)
        loop1 = _fake_offer("Silver", "Wailtsu", "Col 285 Sector")
        loop2 = _fake_offer("Gold", "Vafthruva", "Ross 154")
        with mock.patch.object(
                wm.quick_check, "normalize_loops",
                lambda items, cfg, **kw: {
                    "loops": [],
                    "rows": [(loop1, 100, 200), (loop2, 300, 400)]}):
            win._on_quick_check_finished(
                {"seq": 1, "status": "ok", "loops_items": [{}, {}],
                 "detail": ""})
        app.processEvents()
        label = win._empty_label.text()
        check("Найдено 2 петли" in label,
              "честное число петель на пустой странице: %r" % label[:160])
        check("петель не найдено" not in label.lower(),
              "пустая страница НЕ лжёт «петель не найдено»: %r"
              % label[:160])
    finally:
        win.close()


# ------------------------------------------------- (4) thin-текст по охвату


def test_thin_plate_scope_phrases():
    """Thin-плашка параметризована по охвату (фразы am_titles вместо
    hardcode «В радиусе %g ly»): system/jumps — свои фразы; radius и
    anchor — прежняя фраза «В радиусе %g ly»."""
    win, app = _make_win()
    try:
        # system: «В текущей системе «…» …»
        _phase2_on_results(win, "system")
        win._on_quick_check_finished(
            {"seq": 1, "status": "ok", "loops_items": [], "detail": ""})
        app.processEvents()
        plate = win.quick_plate_label.text()
        check("В текущей системе «HIP 97950»" in plate,
              "thin-текст system-охвата: %r" % plate[:180])
        check("В радиусе 10 ly" not in plate,
              "hardcode «В радиусе %%g ly» НЕ применяется к system: %r"
              % plate[:180])
        # jumps: «В пределах N прыжков …»
        win.area_jumps_spin.setValue(2)
        _phase2_on_results(win, "jumps")
        win._on_quick_check_finished(
            {"seq": 1, "status": "ok", "loops_items": [], "detail": ""})
        app.processEvents()
        plate = win.quick_plate_label.text()
        check("В пределах 2 прыжков от «HIP 97950»" in plate,
              "thin-текст jumps-охвата: %r" % plate[:180])
        # radius: прежняя фраза (косметика не ломает контракт)
        _phase2_on_results(win, "radius")
        win._on_quick_check_finished(
            {"seq": 1, "status": "ok", "loops_items": [], "detail": ""})
        app.processEvents()
        plate = win.quick_plate_label.text()
        check("В радиусе 10 ly онлайн-петель не найдено" in plate,
              "thin-текст radius-охвата прежний: %r" % plate[:180])
    finally:
        win.close()


def main() -> int:
    _qapp()
    test_anchor_only_scope_note_helper()
    test_offline_radius_only_anchor_note()
    test_hybrid_radius_loops_plate_and_button()
    test_hybrid_jumps_loops_plate_and_button()
    test_hybrid_empty_page_loops_found_honest_text()
    test_thin_plate_scope_phrases()
    import test_quick_activity_pairing as _nbr
    print("OK test_only_anchor_plate_fast: %d checks" % _nbr.CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())