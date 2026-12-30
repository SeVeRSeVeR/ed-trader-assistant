"""app/tests/test_region_note_cleanup.py — DEF-004 (вердикт 04 §3):
очистка region_note_label / персистенция обещаний.

Покрывает (планы D2/D4 объединены, каноническое имя D5):
  (1) хелпер `_finalize_quick_note()` — строка «Проверяем свежие цены
      онлайн…» снимается ВО ВСЕХ терминальных ветках фазы 1 (M3-HON-001:
      currently_failing=[B_error, C_thin] — закрываются): error с строками,
      thin, scope_keep, рендер петель;
  (2) MS-001 (M3-MS-001): смена режима экономики во время прогона — честный
      текст БЕЗ словосочетания «синхрониза-» (дословно вердикт §6.5);
  (3) HON-002 (M3-HON-002): scope-ветка с пустой страницей — итоговый текст
      НЕ оставляет обещание «результат появится автоматически» после
      завершения проверки.

Изоляция: офлайн, без сети; ED_TRADER_USER_DATA/ED_JOURNAL_DIR — временный
каталог (setdefault ДО импорта app). Хелперы окна — из
test_quick_activity_pairing (_make_win/_FakeWorker/check). knowledge/ed.db
и data/ — только чтение.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_region_note_cleanup.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_note_cleanup_ud_")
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

CHECKING = "Проверяем свежие цены онлайн… (обычно до 30 секунд)"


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


def _phase2_state(win, area_mode: str, phase0_rows: list):
    """Состояние перед фазой 2 (образец test_hybrid_fast_fixes): seq
    совпадает, режим не менялся, токен свежий; строки фазы 0 — по ситуации."""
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


def _checking_note_on(win):
    """Промежуточная строка фазы 0 зафиксирована (фаза 1 идёт)."""
    win._quick_age_note = "Показаны сохранённые данные (возраст до 1.0 ч)."
    win.region_note_label.setText(
        "Показаны сохранённые данные (возраст до 1.0 ч).\n" + CHECKING)
    win.region_note_label.setVisible(True)


def _summary(**kw):
    base = {"seq": 1, "status": "ok", "stations_ok": 0,
            "stations_attempted": 0, "verify_requested": 0,
            "verify_note": "", "detail": ""}
    base.update(kw)
    return base


# ------------------------------------------------- (1) закрывающая строка


def test_finalize_helper_exists():
    """Хелпер `_finalize_quick_note` существует (единая финализация
    заметки — вердикт 04 §5 п.4)."""
    import app.window as wm
    check(getattr(wm.MainWindow, "_finalize_quick_note", None) is not None,
          "хелпер _finalize_quick_note существует")


def test_checking_line_cleared_error_with_offers():
    """M3-HON-001 кейс Б + M3-P1R-001: фаза 0 непустая + фаза 1 error —
    плашка ошибки есть, строка «Проверяем свежие цены онлайн…» СНЯТА."""
    win, app = _make_win()
    try:
        _RegionRow = _phase2_state(win, "anchor", [])
        row0 = _RegionRow(_fake_offer("Gold"), 46000, 48000)
        win._region_offers = [row0]
        win._populate_region_results([row0])
        win.states.setCurrentWidget(win._region_results_page)
        _checking_note_on(win)
        win._on_quick_check_finished(
            _summary(status="error", detail="URLError: нет сети (мок)"))
        app.processEvents()
        check("Онлайн-проверка не удалась" in win.quick_plate_label.text(),
              "плашка ошибки: %r" % win.quick_plate_label.text()[:140])
        note = win.region_note_label.text()
        check(CHECKING not in note,
              "после error-финала заметка НЕ содержит «Проверяем свежие "
              "цены онлайн…»: %r" % note[:160])
    finally:
        win.close()


def test_checking_line_cleared_thin():
    """M3-HON-001 кейс В: thin-ветка (петель нет) — строка СНЯТА, плашка 3
    на месте."""
    win, app = _make_win()
    try:
        _RegionRow = _phase2_state(win, "anchor", [])
        row0 = _RegionRow(_fake_offer("Gold"), 46000, 48000)
        win._region_offers = [row0]
        win._populate_region_results([row0])
        win.states.setCurrentWidget(win._region_results_page)
        _checking_note_on(win)
        win._on_quick_check_finished(_summary(loops_items=[]))
        app.processEvents()
        check("онлайн-петель не найдено" in win.quick_plate_label.text(),
              "thin-плашка 3: %r" % win.quick_plate_label.text()[:140])
        note = win.region_note_label.text()
        check(CHECKING not in note,
              "после thin-финала заметка НЕ содержит «Проверяем свежие цены "
              "онлайн…»: %r" % note[:160])
    finally:
        win.close()


def test_checking_line_cleared_scope_keep():
    """M3-HON-001 кейс А: scope_keep (охват anchor + петли) — строка СНЯТА
    (единственная ветка 1.5.3 — регресс)."""
    import app.window as wm
    win, app = _make_win()
    try:
        _RegionRow = _phase2_state(win, "anchor", [])
        row0 = _RegionRow(_fake_offer("Gold", "HIP 97950", "HIP 97950"),
                         46000, 48000)
        win._region_offers = [row0]
        win._populate_region_results([row0])
        win.states.setCurrentWidget(win._region_results_page)
        _checking_note_on(win)
        loop_offer = _fake_offer("Silver", "Wailtsu", "Col 285 Sector")
        with mock.patch.object(
                wm.quick_check, "normalize_loops",
                lambda items, cfg, **kw: {
                    "loops": [], "rows": [(loop_offer, 100, 200)]}):
            win._on_quick_check_finished(
                _summary(loops_items=[{}]))
        app.processEvents()
        check("Покупка в системе-якоре" in win.quick_plate_label.text(),
              "плашка scope_keep: %r" % win.quick_plate_label.text()[:140])
        note = win.region_note_label.text()
        check(CHECKING not in note,
              "scope_keep: строка СНЯТА: %r" % note[:160])
        check("Показаны сохранённые данные" in note,
              "scope_keep: итоговая заметка = age-метка: %r" % note[:160])
    finally:
        win.close()


def test_checking_line_cleared_loops_render():
    """M3-HON-001 кейс Г: system + пустая фаза 0 + петли — заметка
    заменяется сводкой петель (расхождения нет — регресс)."""
    import app.window as wm
    win, app = _make_win()
    try:
        _phase2_state(win, "system", [])
        _checking_note_on(win)
        loop_offer = _fake_offer("Gold")
        with mock.patch.object(
                wm.quick_check, "normalize_loops",
                lambda items, cfg, **kw: {
                    "loops": [], "rows": [(loop_offer, 46000, 56000)]}):
            win._on_quick_check_finished(
                _summary(loops_items=[{}]))
        app.processEvents()
        note = win.region_note_label.text()
        check(CHECKING not in note,
              "рендер петель: строка СНЯТА: %r" % note[:160])
    finally:
        win.close()


# ------------------------------------------------- (2) MS-001: смена режима


def test_mode_switch_note_no_sync_claim():
    """M3-MS-001 (F-M3-4): смена режима во время прогона — итоговый текст
    НЕ вводит в заблуждение: словосочетание «синхрониза-» НЕ допускается
    (дословно вердикт 04 §6.5)."""
    win, app = _make_win()
    try:
        _phase2_state(win, "anchor", [])
        _checking_note_on(win)
        win._quick_mode_snapshot = "hybrid"
        win._settings.economy_mode = "offline"   # режим сменили во время
        win._on_quick_check_finished(
            _summary(status="error", detail="URLError: нет сети (мок)"))
        app.processEvents()
        note = win.region_note_label.text()
        check("синхрониза" not in note.lower(),
              "текст смены режима БЕЗ «синхронизации»: %r" % note[:160])
        check(note.strip() != "", "заметка непустая (честный итог)")
        check("Режим экономики изменён" in note,
              "текст называет реальное событие (смена режима): %r"
              % note[:160])
    finally:
        win.close()


# ------------------------------------------------- (3) HON-002: пустая страница


def test_hon002_scope_keep_empty_page_no_auto_promise():
    """M3-HON-002: scope-ветка с пустой страницей — после финала итоговый
    текст НЕ оставляет обещание «результат появится автоматически»
    (проверка уже завершена)."""
    import app.window as wm
    win, app = _make_win()
    try:
        _phase2_state(win, "anchor", [])
        # Промежуточное состояние: фаза 0 пуста, фаза 1 ещё шла.
        win._show_region_searching_empty("HIP 97950")
        check("автоматически" in win._empty_label.text(),
              "преусловие: обещание «автоматически» на пустой странице")
        loop_offer = _fake_offer("Silver", "Wailtsu", "Col 285 Sector")
        with mock.patch.object(
                wm.quick_check, "normalize_loops",
                lambda items, cfg, **kw: {
                    "loops": [], "rows": [(loop_offer, 100, 200)]}):
            win._on_quick_check_finished(
                _summary(loops_items=[{}]))
        app.processEvents()
        label = win._empty_label.text()
        check("автоматически" not in label,
              "после финала обещание «автоматически» СНЯТО: %r"
              % label[:180])
        check(label.strip() != "" and "завершена" in label.lower(),
              "честный итоговый текст на пустой странице: %r"
              % label[:180])
    finally:
        win.close()


def main() -> int:
    _qapp()
    test_finalize_helper_exists()
    test_checking_line_cleared_error_with_offers()
    test_checking_line_cleared_thin()
    test_checking_line_cleared_scope_keep()
    test_checking_line_cleared_loops_render()
    test_mode_switch_note_no_sync_claim()
    test_hon002_scope_keep_empty_page_no_auto_promise()
    import test_quick_activity_pairing as _nbr
    print("OK test_region_note_cleanup: %d checks" % _nbr.CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())