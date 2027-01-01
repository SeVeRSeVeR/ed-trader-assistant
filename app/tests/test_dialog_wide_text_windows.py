"""Модальные окна текста открываются ШИРОКИМИ (запрос пользователя 2027-01-01).

Жалоба: «Обоснование и ограничения фита» и «Карточка корабля» открывались
узкими — текст сразу не видно. Причина: общий просмотрщик `_show_text_dialog`
задавал `text_edit.setMinimumWidth(640)`, переносы считал от 620 px и
заканчивал `dlg.adjustSize()` — окно открывалось узким (по зонду на том же
тексте и экране 1920×1040: ДО — 278 px шириной, ПОСЛЕ — 876 и 1648 px).

Что проверяется:
1. Хелпер `_text_dialog_width_plan`: короткие строки -> ширина не меньше
   базовой (820); длинные строки -> ширина растёт по длине строки; потолок
   ~85% ширины рабочей области экрана (очень длинные таблицы окно за экран
   не уводят).
2. ЖИВОЙ `_show_text_dialog` на экране 1920x1040 (патч `availableGeometry`
   держится на ВСЁ время показа и проверок — иначе при `show()` окно увидит
   виртуальный экран 800×800 и ограничит ширину): оба названных окна широкие,
   высота в пределах экрана, весь текст виден без прокрутки, кнопка
   «Закрыть» внутри клиентской области.
3. ЖИВОЙ `_show_text_dialog` на экране 1366x720 (малый экран): ширина
   НЕ превышает ширину экрана, высота ≤ 720 (потолок UX-A6 сохранён).
4. Проврезки единого пути: оба названных окна идут через `_show_text_dialog`,
   а `_open_details` (v1 «Детали контракта») и `_open_mining_details`
   («Детали места добычи») используют тот же план ширины.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_dialog_wide_text_windows.py
"""
from __future__ import annotations

import inspect
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_wide_dlg_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JDIR = Path(_UD) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtGui import QFontMetrics, QScreen  # noqa: E402
from PySide6.QtWidgets import (QApplication, QDialog, QPushButton,  # noqa: E402
                              QTextEdit)

CHECKS = 0
QAPP = None


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    assert cond, "FAIL: %s" % msg


CARD_TEXT = "\n".join([
    "Корабль: Python Mk II",
    "Масса без груза: 1040,5 т",
    "Масса с грузом: 1072,5 т",
    "Дальность прыжка (пустой / полный): 32,4 / 30,1 ly",
    "Запас топлива: 16 т, расход на прыжок: 2,4 т",
])

BASIS_TEXT = "\n".join([
    "Шаблон: «Торговец максимум» — Type-9 Heavy", "",
    "Обоснование механики:",
    "Базовый расчёт учитывает массу сухого корпуса, установленную защиту и "
    "броню, распределение классов компонентов, рейтинг гравитационного "
    "фактора и ограничения посадочных площадок станции.",
    "Ограничения: расчёт не учитывает инженерные улучшения двигателей "
    "(эффективность, масса), фактическую дальность с полным баком по правилу "
    "E/D, лицензии на посещение начальных систем и репутацию с фракциями "
    "станций внутри выбранного охвата поиска.",
    "Рекомендация: перед дальним рейсом сверьте дальность прыжка в игре на "
    "экране «Энергия и масса» вкладки «Оснащение (фит)» и проверьте наличие "
    "площадки L на целевой станции.",
])


@contextmanager
def _patched_screen(w, h):
    orig_avail = QScreen.availableGeometry
    QScreen.availableGeometry = lambda self: QRect(0, 0, w, h)
    try:
        yield
    finally:
        QScreen.availableGeometry = orig_avail


def _open_shown(title, text):
    """Открыть живую модалку и ПОКАЗАТЬ её (патч exec удерживает окно)."""
    import app.window as wmod
    captured = []
    orig_exec = QDialog.exec

    def fake_exec(self):
        captured.append(self)
        return 0

    QDialog.exec = fake_exec
    try:
        wmod._show_text_dialog(None, title, text)
    finally:
        QDialog.exec = orig_exec
    check(len(captured) == 1, "должна открыться ровно одна модалка: %d" % len(captured))
    d = captured[0]
    d.show()
    QAPP.processEvents()
    return d


def main():
    global QAPP
    import app.window as wmod

    QAPP = QApplication.instance() or QApplication([])

    # 1. Хелпер плана ширины (на большом экране 1920x1040).
    with _patched_screen(1920, 1040):
        fm = QFontMetrics(wmod.QFont("Consolas"))
        inner_short, _pl = wmod._text_dialog_width_plan(CARD_TEXT, fm)
        inner_long, _pl2 = wmod._text_dialog_width_plan(BASIS_TEXT, fm)
        inner_huge, _pl3 = wmod._text_dialog_width_plan("x" * 2000, fm)
    check(inner_short >= wmod._TEXT_DIALOG_MIN_INNER_W,
          "ширина короткого текста не ниже базовой: %d" % inner_short)
    check(inner_long > inner_short,
          "длинные строки должны расширять окно: %d -> %d"
          % (inner_short, inner_long))
    check(inner_huge <= int(1920 * 0.85) - 40,
          "потолок ширины по рабочей области: %d" % inner_huge)

    # 2. Экран 1920x1040 — оба названных окна широкие и весь текст виден.
    with _patched_screen(1920, 1040):
        d = _open_shown("Карточка корабля", CARD_TEXT)
        try:
            check(d.width() >= 850,
                  "«Карточка корабля» открывается широкой: %d (ожидалось ≥850)"
                  % d.width())
            check(d.height() <= 1040,
                  "высота карточки в пределах экрана: %d" % d.height())
            ed = d.findChildren(QTextEdit)[0]
            check(ed.verticalScrollBar().maximum() == 0,
                  "карточка: весь текст виден без прокрутки (max=%d)"
                  % ed.verticalScrollBar().maximum())
            btns = [b for b in d.findChildren(QPushButton)
                    if b.objectName() == "dialogCloseBtn"]
            check(len(btns) == 1, "кнопка «Закрыть» одна и на месте")
            b = btns[0]
            check(b.mapTo(d, b.rect().bottomRight()).y() <= d.height(),
                  "кнопка «Закрыть» внутри клиентской области диалога")
        finally:
            d.close()
            d.deleteLater()

        d = _open_shown("Обоснование и ограничения фита", BASIS_TEXT)
        try:
            check(d.width() >= 1200,
                  "«Обоснование» открывается широким: %d (ожидалось ≥1200)"
                  % d.width())
            check(d.height() <= 1040,
                  "высота «Обоснования» в пределах экрана: %d" % d.height())
            ed = d.findChildren(QTextEdit)[0]
            check(ed.verticalScrollBar().maximum() == 0,
                  "«Обоснование»: весь текст виден без прокрутки (max=%d)"
                  % ed.verticalScrollBar().maximum())
        finally:
            d.close()
            d.deleteLater()

    # 3. Малый экран 1366x720: ширина в пределах экрана, высота с потолком.
    with _patched_screen(1366, 720):
        d = _open_shown("Обоснование и ограничения фита", BASIS_TEXT)
        try:
            check(d.width() <= 1366,
                  "на экране 1366 ширина окна не больше экрана: %d" % d.width())
            check(d.height() <= 720,
                  "на экране 1366x720 высота диалога ≤ 720 (UX-A6): %d" % d.height())
        finally:
            d.close()
            d.deleteLater()

    # 4. Адаптивность (запрос пользователя 2027-01-01: вертикальный монитор
    #    и, наоборот, 2K/4K, где окно не должно быть во всю ширину).
    # 4a. Вертикальные (портретные) мониторы: окно почти во всю ширину с
    #     небольшими отступами от краёв (не 15% ширины пустоты).
    wide_text = "\n".join(["Шаблон: тест", "Обоснование механики:"] +
                          ["Очень длинная строка объяснения механики с массой "
                           "корпуса и ограничениями посадочных площадок станции "
                           "при полной загрузке корабля тяжёлым товаром."] * 10)
    for avail_w, avail_h in [(1080, 1920), (1440, 2560)]:
        with _patched_screen(avail_w, avail_h):
            d = _open_shown("Обоснование и ограничения фита", wide_text)
            try:
                check(d.width() >= avail_w - 60,
                      "портрет %d: окно использует ширину с отступами 28 px: "
                      "%d (ожидалось ≥%d)" % (avail_w, d.width(), avail_w - 60))
                check(d.width() <= avail_w,
                      "портрет %d: окно в пределах ширины экрана: %d"
                      % (avail_w, d.width()))
                check(d.height() <= avail_h,
                      "портрет %d: высота окна в пределах экрана: %d"
                      % (avail_h, d.height()))
                ed = d.findChildren(QTextEdit)[0]
                check(ed.verticalScrollBar().maximum() == 0,
                      "портрет %d: текст виден без прокрутки (max=%d)"
                      % (avail_w, ed.verticalScrollBar().maximum()))
            finally:
                d.close()
                d.deleteLater()

    # 4b. Большие экраны 2K и 4K: окно НЕ растягивается во всю ширину — есть
    #     внешний потолок (_TEXT_DIALOG_MAX_INNER_W + 56).
    cap_max_outer = wmod._TEXT_DIALOG_MAX_INNER_W + 56
    for avail_w, avail_h in [(2560, 1400), (3840, 2120)]:
        with _patched_screen(avail_w, avail_h):
            d = _open_shown("Обоснование и ограничения фита", wide_text)
            try:
                check(d.width() <= cap_max_outer,
                      "экран %d: ширина окна не выше потолка %d: %d"
                      % (avail_w, cap_max_outer, d.width()))
                check(d.width() <= int(avail_w * 0.70),
                      "экран %d: окно заметно уже ширины монитора («не во всю "
                      "ширину»): %d" % (avail_w, d.width()))
            finally:
                d.close()
                d.deleteLater()

    # 5. Проврезки единого пути.
    src_win = inspect.getsource(wmod.MainWindow)
    check('_show_text_dialog(self, "Карточка корабля"' in src_win,
          "окно «Карточка корабля» должно идти через _show_text_dialog")
    check('_show_text_dialog(self, "Обоснование и ограничения фита"' in src_win,
          "окно «Обоснование и ограничения фита» должно идти через "
          "_show_text_dialog (единый путь правки)")
    src_open = inspect.getsource(wmod.MainWindow._open_details)
    check("_text_dialog_width_plan(" in src_open
          and "_apply_text_dialog_width(" in src_open,
          "«Детали контракта» (v1) должны использовать новый план ширины")
    src_mine = inspect.getsource(wmod.MainWindow._open_mining_details)
    check("_text_dialog_width_plan(" in src_mine
          and "_apply_text_dialog_width(" in src_mine,
          "«Детали места добычи» должны использовать новый план ширины")
    src_show = inspect.getsource(wmod._show_text_dialog)
    check("_apply_text_dialog_width(" in src_show,
          "общий просмотрщик должен применять ширину по содержимому")

    print("OK test_dialog_wide_text_windows: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())