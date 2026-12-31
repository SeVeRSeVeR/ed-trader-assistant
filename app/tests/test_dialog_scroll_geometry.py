# -*- coding: utf-8 -*-
"""app/tests/test_dialog_scroll_geometry.py — UX-A6 (вердикт 05 §2а):
модалки просмотра текста прокручиваемы и ограничены рабочей областью —
на 1366×768 нижний ряд «Копировать маршрут»/«Закрыть» не уходит за экран.

Претензия глазами пользователя: у модалок фиксированная высота текста и
НЕТ прокрутки/потолка по рабочей области — на 1366×768 (доступ ≈720 px)
диалог «Детали контракта» выше экрана, хвост текста и ряд кнопок
недостижимы (Esc закрывает диалог, но НЕ копирует маршрут).

Проверки (среда-независимые: QScreen.availableGeometry monkeypatch'нут
в QRect(0, 0, 1366, 720) — реальный экран не важен):
  1. модалка деталей _open_details с ДЛИННЫМ фикстурным текстом:
     (i) высота диалога ≤ 720;
     (ii) прокрутка работает: verticalScrollBar().maximum() > 0;
     (iii) нижняя граница кнопок «Закрыть»/«Копировать маршрут»
     ≤ высоты клиентской части диалога (кнопки достижимы);
  2. _show_text_dialog с ДЛИННЫМ текстом: потолок ≤ 720 + прокрутка > 0;
  3. _show_text_dialog с КОРОТКИМ текстом: maximum() == 0 (прокрутка
     не нужна, диалог компактный).

Красный до: text.setFixedHeight(n_visual * fm.height() + 20) без
QScrollArea и без потолка по availableGeometry() — модалка деталей
фикстуры ≈902 px при доступе 720 px.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_dialog_scroll_geometry.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_dialog_scroll_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:  # консоль Windows может быть cp1251
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtGui import QScreen  # noqa: E402
from PySide6.QtWidgets import (QApplication, QDialog, QPushButton,  # noqa: E402
                               QScrollArea)

QAPP = QApplication.instance() or QApplication([])

CHECKS = 0
AVAIL_H = 720  # monkeypatch availableGeometry -> 1366x720


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _patch_screen():
    """QScreen.availableGeometry -> QRect(0, 0, 1366, 720) (среда-независимо)."""
    QScreen.availableGeometry = lambda self: QRect(0, 0, 1366, AVAIL_H)


def _make_win():
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    s = default_settings()
    s.player_system = "HIP 97950"
    s.close_to_tray = False
    win = MainWindow(FakeDataLayer(), s, None)
    win.show()
    QAPP.processEvents()
    deadline = time.time() + 5.0
    while getattr(win, "_search_running", False) and time.time() < deadline:
        QAPP.processEvents()
        time.sleep(0.01)
    QAPP.processEvents()
    return win


def _run_with_exec_captured(callable_, title_pred):
    """QDialog.exec перехвачен (диалог не блокирует) — список открытых."""
    opened = []
    orig_exec = QDialog.exec
    QDialog.exec = lambda self: (opened.append(self), 0)[1]
    try:
        callable_()
    finally:
        QDialog.exec = orig_exec
    return [d for d in opened if title_pred(d)]


def _long_text(n_lines=60, line_len=80):
    """Длинный фикстурный текст: заведомо > потолка рабочей области."""
    return "\n".join("СТРОКА %02d " % (i + 1) + "x" * (line_len - 10)
                     for i in range(n_lines))


def _short_text():
    return "Короткий текст.\nВторая строка.\nТретья."


def _scroll_of(dlg):
    areas = dlg.findChildren(QScrollArea)
    return areas[0] if areas else None


def _content_vbar_max(scroll):
    """maximum() вертикального скроллбара КОНТЕНТА модалки. С
    setWidgetResizable(True) внутренний QTextEdit растянут по вьюпорту —
    прокрутку реализует его собственный verticalScrollBar (стандартная
    семантика QScrollArea+QTextEdit); у самой области maximum() == 0."""
    w = scroll.widget()
    if w is None:
        return None
    from PySide6.QtWidgets import QTextEdit
    if isinstance(w, QTextEdit):
        return w.verticalScrollBar().maximum()
    eds = w.findChildren(QTextEdit)
    return eds[0].verticalScrollBar().maximum() if eds else None


def _check_buttons_inside(dlg, names=("Закрыть", "Копировать маршрут")):
    """Нижняя граница именованных кнопок ≤ высоты диалога (клиентской части)."""
    btns = [b for b in dlg.findChildren(QPushButton) if b.text() in names]
    check(len(btns) == len(names),
          "кнопки %s найдены: %s" % (names, [b.text() for b in btns]))
    for b in btns:
        bottom = b.geometry().bottom()
        check(bottom < dlg.height(),
              "кнопка «%s»: низ %d < высоты диалога %d (достижима)"
              % (b.text(), bottom, dlg.height()))


def test_details_modal_fits_and_scrolls():
    """1. v1-модалка «Детали контракта» (_open_details) с длинным текстом:
    высота ≤ 720, прокрутка > 0, кнопки достижимы."""
    import app.window as wmod
    from test_route_copy_button import _FixOfferV1
    _patch_screen()
    win = _make_win()
    try:
        o = _FixOfferV1()
        win._offers = [o]
        long_txt = _long_text()
        win._offer_details_text = staticmethod(
            lambda oo, extra=None: long_txt)
        diags = _run_with_exec_captured(
            lambda: win._open_details(0),
            lambda d: d.windowTitle() == "Детали контракта")
        check(len(diags) == 1, "модалка «Детали контракта» открыта: %d"
              % len(diags))
        dlg = diags[0]
        dlg.show()
        QAPP.processEvents()
        try:
            check(dlg.height() <= AVAIL_H,
                  "UX-A6: высота диалога деталей %d <= %d (рабочая область)"
                  % (dlg.height(), AVAIL_H))
            scroll = _scroll_of(dlg)
            check(scroll is not None,
                  "UX-A6: текст обёрнут в QScrollArea (прокрутка обязательна)")
            if scroll is not None:
                check(_content_vbar_max(scroll) > 0,
                      "UX-A6: длинный текст -> прокрутка работает "
                      "(maximum=%d)" % (_content_vbar_max(scroll) or -1))
            _check_buttons_inside(dlg)
        finally:
            dlg.close()
            dlg.deleteLater()
    finally:
        win.close()


def test_text_dialog_long_text_scrolls():
    """2. _show_text_dialog с длинным текстом: потолок ≤ 720 + прокрутка."""
    import app.window as wmod
    _patch_screen()
    diags = _run_with_exec_captured(
        lambda: wmod._show_text_dialog(None, "Тест", _long_text()),
        lambda d: d.windowTitle() == "Тест")
    check(len(diags) == 1, "модалка открыта: %d" % len(diags))
    dlg = diags[0]
    dlg.show()
    QAPP.processEvents()
    try:
        check(dlg.height() <= AVAIL_H,
              "UX-A6: высота диалога текста %d <= %d"
              % (dlg.height(), AVAIL_H))
        scroll = _scroll_of(dlg)
        check(scroll is not None, "UX-A6: текст обёрнут в QScrollArea")
        if scroll is not None:
            check(_content_vbar_max(scroll) > 0,
                  "UX-A6: длинный текст -> прокрутка > 0")
    finally:
        dlg.close()
        dlg.deleteLater()


def test_text_dialog_short_text_no_scroll():
    """3. _show_text_dialog с коротким текстом: прокрутка НЕ нужна
    (maximum() == 0), диалог компактный."""
    import app.window as wmod
    _patch_screen()
    diags = _run_with_exec_captured(
        lambda: wmod._show_text_dialog(None, "Тест-короткий", _short_text()),
        lambda d: d.windowTitle() == "Тест-короткий")
    check(len(diags) == 1, "модалка открыта: %d" % len(diags))
    dlg = diags[0]
    dlg.show()
    QAPP.processEvents()
    try:
        check(dlg.height() <= AVAIL_H,
              "UX-A6: короткий диалог <= %d: %d" % (AVAIL_H, dlg.height()))
        scroll = _scroll_of(dlg)
        check(scroll is not None, "UX-A6: текст обёрнут в QScrollArea")
        if scroll is not None:
            check(_content_vbar_max(scroll) == 0,
                  "UX-A6: короткий текст -> прокрутка не нужна "
                  "(maximum=%d)" % (_content_vbar_max(scroll) or -1))
    finally:
        dlg.close()
        dlg.deleteLater()


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("OK: %s" % t.__name__)
    print("RESULT: PASS — %d проверок в %d тестах" % (CHECKS, len(tests)))
    return 0


if __name__ == "__main__":
    sys.exit(main())