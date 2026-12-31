"""Согласованность видимого утверждения «По умолчанию …» с фактическим дефолтом.

Запуск из корня проекта:
    python app/tests/test_tooltip_default_consistency.py

Корень (находка M5-SET-008, QA-05A §(г), срез 75b357d): тултип чекбокса
«Следить за положением из журнала игры» утверждал «По умолчанию выключено»,
тогда как дефолт `settings.journal_auto_follow = True` (app/settings.py:116) —
видимый текст лгал игроку о поведении при первом запуске.

Проверка ОБЩАЯ, а не точечная: у каждого QCheckBox окна, чей тултип содержит
фразу «По умолчанию выключено»/«По умолчанию включено», состояние чекбокса на
дефолтных настройках ДОЛЖНО совпадать с утверждением. Так тест ловит и смену
дефолта в `settings.py` без обновления текста, и обратный случай.

Сеть не используется; профиль — временный (изоляция как у run_all.py).
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATION_TMP = tempfile.mkdtemp(prefix="ed_tooltip_default_")
os.environ.setdefault("ED_TRADER_USER_DATA", _ISOLATION_TMP)
_JDIR = Path(_ISOLATION_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    assert cond, msg


OFF_PHRASE = "По умолчанию выключено"
ON_PHRASE = "По умолчанию включено"


def main():
    from PySide6.QtWidgets import QApplication, QCheckBox

    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    app = QApplication.instance() or QApplication([])
    settings = default_settings()

    # Дефолты, которые проверяются поимённо (и которые лгали/могли соврать).
    check(settings.journal_auto_follow is True,
          "дефолт settings.journal_auto_follow должен быть True "
          "(app/settings.py:116)")
    check(settings.autostart_with_windows is False,
          "дефолт settings.autostart_with_windows должен быть False")

    win = MainWindow(FakeDataLayer(), settings, None)
    try:
        # 1. Точечная проверка корня находки: тултип не противоречит дефолту.
        tip = win.journal_auto_chk.toolTip()
        check(tip, "journal_auto_chk: тултип пуст")
        check(ON_PHRASE in tip,
              "journal_auto_chk: при дефолте True тултип обязан говорить "
              "«По умолчанию включено», факт: %r" % tip)
        check(OFF_PHRASE not in tip,
              "journal_auto_chk: тултип утверждает «По умолчанию выключено» "
              "при дефолте True — видимый текст лжёт")
        check(win.journal_auto_chk.isChecked(),
              "journal_auto_chk: на дефолтных настройках галочка должна быть "
              "включена")

        # 2. Автозапуск: дефолт False -> та же фраза «выключено» (или её нет).
        tip_auto = win.set_autostart_chk.toolTip()
        if ON_PHRASE in tip_auto:
            check(False, "set_autostart_chk: тултип утверждает «включено» "
                         "при дефолте False — %r" % tip_auto)

        # 3. ОБЩАЯ проверка по всему окну: ни один чекбокс не противоречит
        #    своему видимому состоянию на дефолтных настройках.
        boxes = win.findChildren(QCheckBox)
        check(boxes, "в окне не найдено ни одного QCheckBox — тест бесполезен")
        bad = []
        for cb in boxes:
            tip_cb = cb.toolTip() or ""
            if OFF_PHRASE in tip_cb and cb.isChecked():
                bad.append(("выключено/включён", cb.objectName()
                            or cb.text()[:40]))
            elif ON_PHRASE in tip_cb and not cb.isChecked():
                bad.append(("включено/выключен", cb.objectName()
                            or cb.text()[:40]))
        check(not bad,
              "тултип противоречит состоянию на дефолтах: %s" % bad)
    finally:
        win.close()

    print("OK test_tooltip_default_consistency: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())