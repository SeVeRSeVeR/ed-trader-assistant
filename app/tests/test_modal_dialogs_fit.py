"""Аудит ВСЕХ модальных окон: они помещаются на экране (запрос пользователя).

Причина написания: на первом проходе я поправил только текстовые просмотрщики
и утверждал «прочие окна нормальные», замерив их один раз на одном экране.
Полный аудит показал два РЕАЛЬНЫХ дефекта в других окнах:

1. `SessionPlanDialog` («План сессии») с длинными названиями станций открывался
   ШИРЕ экрана (замер: 1150 px при экране 1080 px) — QComboBox в QFormLayout
   растягивал форму по длиннейшему пункту. `ChainDialog` («Построить сложный
   маршрут») не сжимался уже ~982 px на узком экране 800 px — строка из двух
   радиокнопок в одну линию давала минимум 702 px плюс колонка надписей.
2. Штатные `QMessageBox.information/warning/question` с длинным текстом
   не имеют потолка по высоте и прокрутки: сообщение на 30 строк открывалось
   высотой ~1734 px — кнопка «OK» уходила за экран 1920×1040 и 1366×720
   (в программе такой текст реален: «Позиция и параметры из игры»).

Что проверяется (всё ЖИВОЕ, offscreen, экран задаётся патчем availableGeometry):
A. Формы (`ChainDialog`, `SessionPlanDialog` с длинными названиями станций,
   `SyncDialog`) на портретах 1080×1920 и узком 800×1200 — ширина и высота
   в пределах экрана, все кнопки внутри клиентской области.
B. `app/window.py` использует `SafeMessageBox` (подмена имени модуля).
C. Длинные `information` (список из 15 блоков и 30 строк) на экранах
   1366×720, 1920×1040 и 1080×1920 — окно в пределах экрана, кнопка «OK»
   внутри окна, прокрутка > 0, возврат Ok (настоящий клик по кнопке внутри
   перехваченного exec).
D. `question` с длинным текстом: клик по кнопке «Нет» возвращает
   StandardButton.No (сравнение с Yes ложно), клик по «Да» — StandardButton.Yes.
E. Тестовые моки не сломаны: подмена `PySide6.QtWidgets.QMessageBox.information`
   (статический атрибут базового класса) — и длинный, и короткий текст
   уходит в подменённую функцию; подмена атрибута `information` на самом
   классе модуля (`app.window.QMessageBox`) — тоже перехватывается.
F. Проврезка порога: короткое сообщение классифицируется как короткое
   (`_is_short_message` True), длинное — как длинное.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_modal_dialogs_fit.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_modfit_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JDIR = Path(_UD) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtGui import QScreen  # noqa: E402
from PySide6.QtWidgets import (QApplication, QDialog, QMessageBox as _QtMB,  # noqa: E402
                              QPushButton)

CHECKS = 0
QAPP = None


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    assert cond, "FAIL: %s" % msg


@contextmanager
def _patched_screen(w, h):
    orig = QScreen.availableGeometry
    QScreen.availableGeometry = lambda self: QRect(0, 0, w, h)
    try:
        yield
    finally:
        QScreen.availableGeometry = orig


def _buttons_in_bounds(dlg) -> int:
    out = 0
    for b in dlg.findChildren(QPushButton):
        if b.isVisible() and b.mapTo(dlg, b.rect().bottomRight()).y() > dlg.height():
            out += 1
    return out


def _make_forms():
    import app.window as wmod
    long_st = ("Высокотехнологичная орбитальная станция имени Члена Совета "
               "Корпорации")
    return [
        ("ChainDialog", lambda: wmod.ChainDialog(
            None, "Col 285 Sector FG-D a42-4", long_st, 15.0, 30.0,
            "Type-9 Heavy (трюм 790 т)", "1 234 567 890 CR")),
        ("SessionPlanDialog", lambda: wmod.SessionPlanDialog(
            None, "Col 285 Sector FG-D a42-4",
            [(long_st, 1), ("Другая очень длинная станция", 2)],
            "Type-9 Heavy (трюм 790 т)", "1 234 567 890 CR", long_st)),
        ("SyncDialog", lambda: wmod.SyncDialog(None)),
    ]


def _run_modal(fn, click_index=0, inspect_live=None):
    """Выполнить модальный вызов, перехватив exec у показанного диалога.

    Порядок внутри перехвата важен: СНАЧАЛА показываем диалог и (если задан
    `inspect_live`) проверяем геометрию/прокрутку в ЖИВОМ открытом окне, и
    только потом РЕАЛЬНО нажимаем кнопку (штатные обработчики → done()).
    Проверять окно ПОСЛЕ нажатия нельзя — done() его скрывает."""
    results = []
    orig_exec = QDialog.exec

    def fake_exec(self):
        self.show()
        QAPP.processEvents()
        if inspect_live is not None:
            inspect_live(self)
        btns = [b for b in self.findChildren(QPushButton) if b.isEnabled()]
        # Сортируем кнопки по горизонтальной позиции — порядок добавления
        # в QHBoxLayout соответствует сортировке по x.
        btns.sort(key=lambda b: b.mapTo(self, b.rect().topLeft()).x())
        if 0 <= click_index < len(btns):
            btns[click_index].click()
        r = self.result()
        results.append(r)
        return r

    QDialog.exec = fake_exec
    try:
        rc = fn()
    finally:
        QDialog.exec = orig_exec
    return rc, results


def main():
    global QAPP
    import app.window as wmod
    import app.message_dialogs as md

    QAPP = QApplication.instance() or QApplication([])

    # B. Подмена имени в window.py.
    check(wmod.QMessageBox is md.SafeMessageBox,
          "app/window.py: имя QMessageBox должно указывать на SafeMessageBox")

    # A. Формы на вертикальных и узких экранах.
    for w, h in [(1080, 1920), (800, 1200)]:
        with _patched_screen(w, h):
            for name, maker in _make_forms():
                d = maker()
                try:
                    d.show()
                    QAPP.processEvents()
                    check(d.width() <= w,
                          f"{name} на экране {w}×{h}: ширина {d.width()} > {w}")
                    check(d.height() <= h,
                          f"{name} на экране {w}×{h}: высота {d.height()} > {h}")
                    check(_buttons_in_bounds(d) == 0,
                          f"{name}: кнопки уходят за нижний край окна")
                finally:
                    d.close()
                    d.deleteLater()

    # C. Длинные сообщения — безопасный диалог на разных экранах.
    long_list = "\n\n".join(
        "Параметр %d применён: система «%s» обновлена, корабль «%s»"
        % (i, "HIP 97950", "Python Mk II") for i in range(15))
    long_30 = "\n".join(
        "Строка %02d: подробное описание применённого параметра с названием "
        "системы и станции" % i for i in range(30))

    for w, h in [(1366, 720), (1920, 1040), (1080, 1920)]:
        for label, txt in [("список 15 блоков", long_list), ("30 строк", long_30)]:
            with _patched_screen(w, h):
                seen = []

                def _inspect(d, _seen=seen, _w=w, _h=h, _label=label):
                    from PySide6.QtWidgets import QTextEdit
                    _seen.append("checked")
                    check(d.width() <= _w and d.height() <= _h,
                          f"длинное «{_label}» на {_w}×{_h}: окно "
                          f"{d.width()}×{d.height()} выходит за экран")
                    check(_buttons_in_bounds(d) == 0,
                          f"длинное «{_label}»: кнопка OK за нижним краем окна")
                    eds = d.findChildren(QTextEdit)
                    check(bool(eds), f"длинное «{_label}»: есть поле текста")
                    if eds:
                        ed = eds[0]
                        # Инвариант достижимости текста: либо текст прокручивается,
                        # либо он УЖЕ влезает целиком (прокрутки нет). Окно не должно
                        # при этом быть безмерно выше текста (проверка ниже).
                        reachable = (ed.verticalScrollBar().maximum() > 0
                                     or ed.viewport().height() >= ed.document().size().height())
                        check(reachable,
                              f"длинное «{_label}»: текст недостижим целиком")
                        # Окно не раздуто выше текста (пустоты): внешняя высота
                        # не выше высоты документа + служебные ~200 px.
                        check(d.height() <= ed.document().size().height() + 200,
                              f"длинное «{_label}»: окно раздуто выше текста "
                              f"(окно {d.height()}, документ {ed.document().size().height()})")

                rc, _res = _run_modal(
                    lambda: wmod.QMessageBox.information(
                        None, "Позиция и параметры из игры", txt),
                    inspect_live=_inspect)
                check(len(seen) == 1,
                      f"{label}: проверки в живом открытом окне выполнены")
                check(int(rc) == int(wmod.QMessageBox.StandardButton.Ok),
                      f"длинное «{label}»: возвращён Ok (%s)" % rc)

    # D. question с длинным текстом — Да / Нет возвращаются правильно.
    with _patched_screen(1366, 720):
        rc_yes, _ = _run_modal(
            lambda: wmod.QMessageBox.question(
                None, "Сброс фильтров", long_list), click_index=0)
        rc_no, _ = _run_modal(
            lambda: wmod.QMessageBox.question(
                None, "Сброс фильтров", long_list), click_index=1)
    check(int(rc_yes) == int(wmod.QMessageBox.StandardButton.Yes),
          "question(длинный): клик по первой кнопке возвращает Yes: %s" % rc_yes)
    check(int(rc_no) == int(wmod.QMessageBox.StandardButton.No)
          and rc_no != wmod.QMessageBox.StandardButton.Yes,
          "question(длинный): клик по второй кнопке возвращает No: %s" % rc_no)

    # E. Моки тестов не ломаются (три способа подмены).
    sentinel = _QtMB.StandardButton.Yes
    orig_info = _QtMB.information
    try:
        _QtMB.information = staticmethod(lambda *a, **k: sentinel)
        got_long = wmod.QMessageBox.information(None, "t", long_30)
        got_short = wmod.QMessageBox.information(None, "t", "Короткое сообщение")
        check(got_long == sentinel and got_short == sentinel,
              "мок базового класса PySide6 должен перехватывать и длинный, "
              "и короткий вызовы")
    finally:
        _QtMB.information = orig_info

    orig_attr = wmod.QMessageBox.information
    try:
        wmod.QMessageBox.information = staticmethod(lambda *a, **k: sentinel)
        got = wmod.QMessageBox.information(None, "t", long_30)
        check(got == sentinel,
              "мок атрибута window.QMessageBox.information должен работать")
    finally:
        wmod.QMessageBox.information = orig_attr

    # F. Порог классификации коротких сообщений.
    check(md._is_short_message("Короткое предупреждение в две строки.\nВторая.")
          is True, "короткое сообщение классифицируется как короткое")
    check(md._is_short_message(long_30) is False,
          "длинное сообщение классифицируется как длинное")

    print("OK test_modal_dialogs_fit: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())