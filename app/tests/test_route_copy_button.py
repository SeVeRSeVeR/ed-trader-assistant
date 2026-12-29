"""F2 (пакет фич 2026-12-29, волна 2): кнопка «Копировать маршрут» в панели
деталей маршрута (_open_region_details → _show_text_dialog(copy_route=True)).

Проверки:
  1) в диалоге деталей контракта есть кнопка «Копировать маршрут»;
  2) клик копирует ВЕСЬ текст маршрута (покупка→продажа, товар, расстояния,
     остатки) в буфер обмена — на моке QClipboard (QApplication.clipboard
     подменён записывающей заглушкой, как QDialog.exec в test_session_and_cargo);
  3) обратная связь: region_tray_message окна (через _copy_route_text);
  4) тултип кнопки по стандарту этапа 08: строки ≤85 симв., неразрывные
     токены ≤41, тело ≤450, без «ed.db» и жаргонных паттернов test_tooltips;
  5) диалоги БЕЗ copy_route кнопку НЕ получают (обратная совместимость).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_route_copy_button.py
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_route_copy_ud_")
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


# Стандарт §2 вердикта 08 ((binding-числа из test_tooltips_and_help.py).
MAX_LINE = 85
MAX_TOKEN = 41
MAX_BODY = 450
_JARGON = (
    re.compile(r"[\w/\\]+\.py\b"),
    re.compile(r"\b[a-z]+_[a-z]+_[a-z]+\b"),
    re.compile("вердикт", re.I),
    re.compile(r"\bGAP-\d"),
    re.compile("арбитраж", re.I),
    re.compile(r"\bv1:"),
)


class _FakeClipboard:
    """Мок QClipboard: записывает setText, отдаёт text обратно."""

    def __init__(self):
        self.texts = []

    def setText(self, t):
        self.texts.append(t)

    def text(self):
        return self.texts[-1] if self.texts else ""

    def clear(self):
        self.texts.clear()


class _FixOffer:
    """Duck-typed оффер региона для деталей контракта (атрибуты — как
    InterstellarOffer; образцом служит фикстура test_tooltips_and_help)."""

    commodity_name = "Gold"
    symbol = "gold"
    category = "Metals"
    contraband = ""
    buy_system_name = "HIP 97950"
    buy_station_name = "Abraham Lincoln Port"
    sell_system_name = "Sol"
    sell_station_name = "Wall Terminal"
    margin_pct = 120.0
    unit_margin_cr = 3000
    volume_t = 2
    profit_cr = 6000
    hops = 1
    distance_ly = 12.0
    time_min = 25.0
    cr_per_h = 14400.0
    data_age_h = 1.0
    age_flag = "fresh"
    data_date = "2026-12-29T00:00:00Z"
    source = "fixture"


def _make_win():
    from PySide6.QtWidgets import QApplication
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    app = QApplication.instance() or QApplication([])
    s = default_settings()
    s.player_system = "HIP 97950"
    s.close_to_tray = False
    win = MainWindow(FakeDataLayer(), s, None)
    win.show()
    app.processEvents()
    deadline = time.time() + 5.0
    while getattr(win, "_search_running", False) and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    return win, app


def _run_with_exec_captured(callable_, title_pred):
    """Контекст: QDialog.exec перехвачен (диалог не блокирует), возвращает
    список захваченных QDialog."""
    from PySide6.QtWidgets import QDialog
    opened = []
    orig_exec = QDialog.exec
    QDialog.exec = lambda self: (opened.append(self), 0)[1]
    try:
        callable_()
    finally:
        QDialog.exec = orig_exec
    return [d for d in opened if title_pred(d)], opened


def _clip_patched(fake):
    """Контекст-менеджер: QApplication.clipboard и QGuiApplication.clipboard
    -> мок (window.py использует оба пути: _copy_route_text — QApplication,
    запасная ветка _show_text_dialog — QGuiApplication)."""
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    class _Ctx:
        def __enter__(self):
            self._orig_qapp = QApplication.clipboard
            self._orig_qgui = QGuiApplication.clipboard
            QApplication.clipboard = staticmethod(lambda: fake)
            QGuiApplication.clipboard = staticmethod(lambda: fake)
            return fake

        def __exit__(self, *exc):
            QApplication.clipboard = self._orig_qapp
            QGuiApplication.clipboard = self._orig_qgui
            return False

    return _Ctx()


def _flat(text: str) -> str:
    return text.replace("\u200b", "").replace("\n", "")


def _tokens(text: str):
    return [p for p in re.split(r"[\s\u200b]+", text) if p]


def test_copy_button_in_region_details():
    """F2 п.1-3: детали контракта — кнопка «Копировать маршрут», клик копирует
    полный текст маршрута в буфер (мок QClipboard) + баллун трея."""
    from PySide6.QtWidgets import QApplication, QPushButton, QTextEdit
    import app.window as wmod
    win, app = _make_win()
    try:
        from app.window import _RegionRow
        row = _RegionRow(_FixOffer(), 1000, 4000)
        win._region_offers = [row]
        got = []
        win.region_tray_message.connect(
            lambda title, text: got.append((title, text)))
        # шпион на _show_text_dialog: точный текст, переданный в диалог
        # (toPlainText QTextEdit нормализует \xa0 — сверяем с исходником)
        captured = []
        orig_std = wmod._show_text_dialog

        def _spy(parent, title, text, copy_route=False, extra_widget=None):
            captured.append((title, text, copy_route))
            return orig_std(parent, title, text, copy_route=copy_route,
                            extra_widget=extra_widget)

        wmod._show_text_dialog = _spy
        fake = _FakeClipboard()
        try:
            with _clip_patched(fake):
                diags, _opened = _run_with_exec_captured(
                    lambda: win._open_region_details(0),
                    lambda d: d.windowTitle() == "Детали контракта")
                check(len(diags) == 1, "диалог «Детали контракта» открыт: %d"
                      % len(diags))
                dlg = diags[0]
                btns = [b for b in dlg.findChildren(QPushButton)
                        if b.text() == "Копировать маршрут"]
                check(len(btns) == 1, "кнопка «Копировать маршрут» ровно одна")
                btn = btns[0]
                edit = dlg.findChild(QTextEdit)
                check(edit is not None and edit.toPlainText().strip() != "",
                      "текст деталей непустой")
                check(captured and captured[0][2] is True,
                      "детали контракта вызывают диалог с copy_route=True")
                detail_text = captured[0][1]
                # п.2: клик — полный текст деталей в буфер обмена (мок)
                btn.click()
        finally:
            wmod._show_text_dialog = orig_std
        check(fake.texts and fake.texts[-1] == detail_text,
              "в буфер скопирован ВЕСЬ текст маршрута")
        # смысл по заданию F2: покупка→продажа, товар, расстояния
        copied = _flat(fake.texts[-1])
        for frag in ("Маршрут", "Gold", "ly"):
            check(frag in copied, "копия содержит %r" % frag)
        # п.3: обратная связь (баллун через _copy_route_text)
        check(got and got[0][0] == "Скопировано"
              and "буфер" in got[0][1].lower(),
              "баллун трея отправлен: %s" % (got,))
        # п.4: тултип кнопки — стандарт этапа 08
        tip = btn.toolTip()
        check(bool(tip.strip()), "тултип кнопки непустой")
        for ln in tip.split("\n"):
            check(len(ln) <= MAX_LINE,
                  "строка тултипа ≤%d: %r" % (MAX_LINE, ln[:60]))
        for tok in _tokens(tip):
            check(len(tok) <= MAX_TOKEN,
                  "токен тултипа ≤%d: %r" % (MAX_TOKEN, tok[:50]))
        check(len(_flat(tip)) <= MAX_BODY, "тело тултипа ≤%d" % MAX_BODY)
        check("ed.db" not in tip, "тултип кнопки без «ed.db»")
        for pat in _JARGON:
            check(pat.search(_flat(tip)) is None,
                  "тултип кнопки без жаргона: %r" % pat.pattern)
    finally:
        win.close()


class _FixOfferV1(_FixOffer):
    """v1-оффер для _open_details: дополнительные атрибуты текста формулы
    (legs/id64/станция-id) — как у TradeOffer из trade_engine."""

    legs = 2
    buy_station_id = 100
    sell_station_id = 200
    buy_system_id64 = 1000
    sell_system_id64 = 2000


def test_copy_button_in_v1_details():
    """N1 (вечерний batch 2026-12-29, QA-1B §7.4): v1-модалка деталей
    _open_details тоже имеет кнопку «Копировать маршрут» — тот же механизм,
    что в v2 (_show_text_dialog(copy_route=True)): буфер обмена + баллун
    трея через _copy_route_text; тултип по стандарту этапа 08."""
    from PySide6.QtWidgets import QApplication, QPushButton, QTextEdit
    import app.window as wmod
    win, app = _make_win()
    try:
        o = _FixOfferV1()
        win._offers = [o]
        got = []
        win.region_tray_message.connect(
            lambda title, text: got.append((title, text)))
        # шпион на _offer_details_text: точный исходный текст, который
        # обязан быть скопирован (toPlainText QTextEdit нормализует \xa0)
        captured = []
        orig_static = wmod.MainWindow._offer_details_text

        def _spy(oo, extra=None):
            txt = orig_static(oo, extra)
            captured.append(txt)
            return txt

        win._offer_details_text = staticmethod(_spy)
        fake = _FakeClipboard()
        try:
            with _clip_patched(fake):
                diags, _opened = _run_with_exec_captured(
                    lambda: win._open_details(0),
                    lambda d: d.windowTitle() == "Детали контракта")
                check(len(diags) == 1, "v1-модалка «Детали контракта» открыта: %d"
                      % len(diags))
                dlg = diags[0]
                btns = [b for b in dlg.findChildren(QPushButton)
                        if b.text() == "Копировать маршрут"]
                check(len(btns) == 1,
                      "в v1-модалке кнопка «Копировать маршрут» ровно одна")
                btn = btns[0]
                edit = dlg.findChild(QTextEdit)
                check(edit is not None and edit.toPlainText().strip() != "",
                      "текст деталей v1 непустой")
                # клик — ВЕСЬ текст деталей в буфер (мок QClipboard)
                btn.click()
        finally:
            win._offer_details_text = orig_static
        check(captured and fake.texts and fake.texts[-1] == captured[-1],
              "в буфер скопирован ВЕСЬ текст деталей v1")
        copied = _flat(fake.texts[-1])
        for frag in ("Маршрут", "Gold", "ly"):
            check(frag in copied, "копия v1 содержит %r" % frag)
        # обратная связь: баллун трея через _copy_route_text
        check(got and got[0][0] == "Скопировано"
              and "буфер" in got[0][1].lower(),
              "баллун трея v1 отправлен: %s" % (got,))
        # тултип кнопки — стандарт этапа 08 (те же лимиты, что у v2)
        tip = btn.toolTip()
        check(bool(tip.strip()), "тултип кнопки v1 непустой")
        for ln in tip.split("\n"):
            check(len(ln) <= MAX_LINE,
                  "строка тултипа v1 ≤%d: %r" % (MAX_LINE, ln[:60]))
        for tok in _tokens(tip):
            check(len(tok) <= MAX_TOKEN,
                  "токен тултипа v1 ≤%d: %r" % (MAX_TOKEN, tok[:50]))
        check(len(_flat(tip)) <= MAX_BODY, "тело тултипа v1 ≤%d" % MAX_BODY)
        check("ed.db" not in tip, "тултип кнопки v1 без «ed.db»")
        for pat in _JARGON:
            check(pat.search(_flat(tip)) is None,
                  "тултип кнопки v1 без жаргона: %r" % pat.pattern)
    finally:
        win.close()


def test_copy_button_absent_without_flag():
    """F2 п.5: диалоги без copy_route=True кнопку НЕ получают (образец
    _show_text_dialog для остальных ~20 вызовов не изменился)."""
    from PySide6.QtWidgets import QPushButton
    import app.window as wmod
    win, app = _make_win()
    try:
        diags, _opened = _run_with_exec_captured(
            lambda: wmod._show_text_dialog(win, "Тест", "простой текст"),
            lambda d: d.windowTitle() == "Тест")
        check(len(diags) == 1, "диалог открыт")
        texts = [b.text() for b in diags[0].findChildren(QPushButton)]
        check("Копировать маршрут" not in texts,
              "без copy_route кнопки копирования нет: %s" % texts)
    finally:
        win.close()


def test_copy_button_fallback_no_tray():
    """F2 (запасная ветка): родитель без _copy_route_text — кнопка всё равно
    копирует в буфер (прямой QGuiApplication.clipboard)."""
    from PySide6.QtWidgets import QApplication, QPushButton
    import app.window as wmod
    app = QApplication.instance() or QApplication([])
    check(app is not None, "QApplication создан")
    diags, _opened = _run_with_exec_captured(
        lambda: wmod._show_text_dialog(None, "Тест2", "маршрут X -> Y",
                                       copy_route=True),
        lambda d: d.windowTitle() == "Тест2")
    check(len(diags) == 1, "диалог с родитель=None открыт")
    btn = next(b for b in diags[0].findChildren(QPushButton)
               if b.text() == "Копировать маршрут")
    fake = _FakeClipboard()
    with _clip_patched(fake):
        btn.click()
    check(fake.texts == ["маршрут X -> Y"],
          "запасная ветка копирует прямо в буфер: %s" % fake.texts)


def test_flash_copy_feedback_double_click_guard():
    """QA-1B (edge, вечерний batch 2026-12-29): двойное нажатие кнопки
    «Копировать маршрут» в пределах таймера 2.5 с — исходный текст НЕ
    теряется: кнопка гарантированно возвращается к нему (раньше второй
    клик в окне таймера сохранял «Скопировано ✓» как «старый» текст —
    кнопка оставалась в нём навсегда). Таймер перезапускается от
    последнего нажатия."""
    from PySide6.QtWidgets import QApplication, QPushButton
    from app.window import _flash_copy_feedback
    app = QApplication.instance() or QApplication([])
    check(app is not None, "QApplication создан")
    btn = QPushButton("Копировать маршрут")
    _flash_copy_feedback(btn, interval_ms=60)
    check(btn.text() == "Скопировано ✓", "первое нажатие — обратная связь")
    # второе нажатие В ПРЕДЕЛАХ таймера (edge QA-1B)
    _flash_copy_feedback(btn, interval_ms=60)
    check(btn.text() == "Скопировано ✓",
          "второе нажатие в пределах таймера — фидбэк активен")
    t0 = time.time()
    while btn.text() != "Копировать маршрут" and time.time() - t0 < 3.0:
        app.processEvents()
        time.sleep(0.005)
    check(btn.text() == "Копировать маршрут",
          "QA-1B: таймер вернул ИСХОДНЫЙ текст (кнопка не «залипла»): %s"
          % btn.text())
    # нажатие после сброса — снова работает (полный цикл)
    _flash_copy_feedback(btn, interval_ms=60)
    check(btn.text() == "Скопировано ✓", "нажатие после сброса — фидбэк")
    t0 = time.time()
    while btn.text() != "Копировать маршрут" and time.time() - t0 < 3.0:
        app.processEvents()
        time.sleep(0.005)
    check(btn.text() == "Копировать маршрут", "второй цикл сброса завершён")


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("PASS: %s" % t.__name__)
    print("OK: %s — %d проверок" % (Path(__file__).name, CHECKS))
    return 0


if __name__ == "__main__":
    sys.exit(main())