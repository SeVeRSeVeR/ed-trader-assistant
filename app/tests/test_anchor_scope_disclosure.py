"""app/tests/test_anchor_scope_disclosure.py — DEF-019 (вердикт 04 §3,
волна W4; имя — D5-карточка; имена D2/D4 «дубликаты» НЕ вводить).

Дефект — ВИДИМОСТЬ (движок НЕ менять, include_intra=bool(only_anchor) :1255
не трогать): при охвате «Покупка в системе-якоре» + галочка «Только система
якоря» игрок НЕ видит, что сейчас считаются сделки внутри системы якоря.

Фикс (Ж-9/GOAL §4, раздел 6.1 вердикта):
  1. Яркий QLabel region_scope_mode_label (палитра + bold, НЕ _muted_style)
     «Сейчас считается: сделки внутри системы якоря (0 прыжков)» — виден
     при amode==anchor && галочка ON, иначе hidden;
  2. Переименование пункта комбо при toggle: ON+anchor -> «Покупка в
     системе-якоре (внутри системы, 0 прыжков)», OFF -> дефолт «Покупка в
     системе-якоре (от текущей точки)»; ПРЕФИКС сохранён;
  3. Хелпер _scope_title_text("anchor", True) НЕ МЕНЯЕТСЯ — строгое
     равенство «Покупка в системе-якоре (только система якоря)»
     (test_hybrid_fast_fixes.py:528) сохраняется.

Красный ДО: яркой строки «Сейчас считается…» нет — скан QLabel окна:
0 совпадений (прогон V4; репро D4 def019_anchor_only.json).

Изоляция: offscreen; ED_TRADER_USER_DATA/ED_JOURNAL_DIR — временный
каталог (setdefault ДО импорта app); knowledge/ed.db — только чтение;
сеть/реестр не нужны.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_anchor_scope_disclosure.py
"""
from __future__ import annotations

import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_anchor_disc_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app" / "tests"))

from test_quick_activity_pairing import _make_win  # noqa: E402

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _bright_labels(win):
    """Скан ВСЕХ QLabel окна на яркий текст Disclosure (DEF-019)."""
    from PySide6.QtWidgets import QLabel
    out = []
    for lbl in win.findChildren(QLabel):
        if "Сейчас считается" in (lbl.text() or ""):
            out.append(lbl)
    return out


def test_bright_line_visible_anchor_only():
    """Яркая строка видна при anchor + галочка ON (не мелкая метка, не
    тултип): текст дословный, bold, палитровая цвет (без color:-override)."""
    win, app = _make_win()
    try:
        # Яркая строка живёт на странице выдачи — делаем её активной.
        win.states.setCurrentWidget(win._region_results_page)
        win.region_only_anchor_chk.setChecked(True)
        app.processEvents()
        found = _bright_labels(win)
        check(bool(found),
              "яркой строки «Сейчас считается…» нет (скан QLabel — "
              "%d совпадений)" % len(found))
        lbl = found[0]
        check(lbl.text() == "Сейчас считается: сделки внутри системы якоря "
                            "(0 прыжков)",
              "текст яркой строки дословен (Ж-9): %s" % lbl.text())
        check(lbl.isVisible(), "яркая строка видна при anchor + галочка ON")
        check(bool(lbl.font().bold()),
              "яркая строка — bold (палитра + bold)")
        check("color:" not in (lbl.styleSheet() or ""),
              "стиль НЕ _muted_style/_amber (цвет палитры): %s"
              % lbl.styleSheet())
        # Внутренние коды/жаргон в новой подписи запрещены (§10 п.4).
        for code in ("F-", "§", "DEF-", "UXV", "M5-"):
            check(code not in lbl.text(),
                  "яркая строка без внутреннего кода %r: %s" % (code,
                                                                lbl.text()))
    finally:
        win.close()


def test_bright_line_hidden_otherwise():
    """Скрыта при галочка OFF и при охвате != anchor."""
    win, app = _make_win()
    try:
        chk = win.region_only_anchor_chk
        combo = win.area_mode_combo
        # Страница выдачи активна (иначе isVisible неинформативен).
        win.states.setCurrentWidget(win._region_results_page)
        # OFF + anchor — скрыта.
        chk.setChecked(False)
        app.processEvents()
        for lbl in _bright_labels(win):
            check(not lbl.isVisible(),
                  "яркая строка скрыта при галочка OFF")
        # ON + охват system — скрыта (раскрывается ТОЛЬКО anchor-охват).
        chk.setChecked(True)
        combo.setCurrentIndex(1)  # «В текущей системе»
        app.processEvents()
        for lbl in _bright_labels(win):
            check(not lbl.isVisible(),
                  "яркая строка скрыта при охвате != anchor (system)")
        # Обратно: anchor + ON — снова видна.
        combo.setCurrentIndex(0)  # «Покупка в системе-якоре»
        app.processEvents()
        chk.setChecked(True)  # no-op если уже ON — синхронизируем явно
        app.processEvents()
        vis = [lbl for lbl in _bright_labels(win) if lbl.isVisible()]
        check(bool(vis), "яркая строка снова видна при anchor + ON")
    finally:
        win.close()


def test_combo_rename_on_toggle():
    """Пункт комбо переименовывается при toggle (префикс сохранён;
    хелпер _scope_title_text НЕ меняется — строгое равенство)."""
    from app.window import _scope_title_text
    win, app = _make_win()
    try:
        chk = win.region_only_anchor_chk
        combo = win.area_mode_combo
        check(combo.itemText(0) == "Покупка в системе-якоре (от текущей "
                                  "точки)",
              "дефолт пункта комбо (OFF): %s" % combo.itemText(0))
        chk.setChecked(True)
        app.processEvents()
        check(combo.itemText(0) == "Покупка в системе-якоре (внутри "
                                   "системы, 0 прыжков)",
              "ON + anchor: переименование комбо: %s" % combo.itemText(0))
        check(combo.itemText(0).startswith("Покупка в системе-якоре"),
              "префикс «Покупка в системе-якоре» сохранён: %s"
              % combo.itemText(0))
        chk.setChecked(False)
        app.processEvents()
        check(combo.itemText(0) == "Покупка в системе-якоре (от текущей "
                                   "точки)",
              "OFF: дефолт восстановлен: %s" % combo.itemText(0))
        # Хелпер НЕ меняется (строгое равенство test_hybrid_fast_fixes:528).
        check(_scope_title_text("anchor", True) ==
              "Покупка в системе-якоре (только система якоря)",
              'хелпер _scope_title_text("anchor", True) без изменений')
        check(_scope_title_text("anchor", False) ==
              "Покупка в системе-якоре",
              'хелпер _scope_title_text("anchor", False) без изменений')
        # currentData охвата НЕ сменился переименованием (движок не тронут).
        check(combo.currentData() == "anchor",
              "currentData комбо == anchor (setData не трогали)")
    finally:
        win.close()


if __name__ == "__main__":
    test_bright_line_visible_anchor_only()
    test_bright_line_hidden_otherwise()
    test_combo_rename_on_toggle()
    print("OK test_anchor_scope_disclosure: %d checks" % CHECKS)