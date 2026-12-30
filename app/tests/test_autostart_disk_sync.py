"""app/tests/test_autostart_disk_sync.py — DEF-015 (вердикт 04 §3, волна W4).

Автозапуск: диск НЕ расходится с памятью при обоих сбоях (инварианты
M4-AUTO-002/M5-SET-010 + требование 04: «диск консистентен с памятью»).
Тест ассертит РЕЗУЛЬТАТ (корректировка спеки D5-r1): после отказа реестра
settings.json на диске БЕЗ autostart_with_windows=true
(disk_memory_divergence=false), чекбокс/память откатаны, модалка показана;
спай порядка вызовов условный (ожидаемая последовательность save -> enable
-> откат -> компенсный save — фраза «enable сначала» снята). Ветка отказа
САМОГО save: симметричный откат памяти+чекбокса (блок D3-r1, консенсус C1).

Реестр Windows НЕ пишется: autostart.enable/disable подменены (точки подмены
reg=/мок — docstring app/autostart.py; образец
_scratch/night30-lab/verify-v4/verify_def_v4.py::verify_def015). save_settings
под контрольным спаем (прецедент test_ui_smoke:446-453) с записью В ОБРАТНЫЙ
временный профиль — реальный профиль/реестр теста не касаются.

Красный ДО: `disk_memory_divergence=true: на диске autostart_with_windows=
true при откатанном чекбоксе` (прогон V4/EXB-OBS-3); ветка save-отказа —
чекбокс НЕ откатан.

Изоляция: offscreen; ED_TRADER_USER_DATA/ED_JOURNAL_DIR — собственный
временный каталог (переопределение ДО импорта app — тест полностью
герметичен даже под run_all); knowledge/ed.db — только чтение.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_autostart_disk_sync.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Переопределение (НЕ setdefault): тест герметичен и под run_all — свои
# чтения/записи профиля только в собственный временный каталог.
_UD = tempfile.mkdtemp(prefix="ed_autostart_disk_ud_")
os.environ["ED_TRADER_USER_DATA"] = _UD
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = _JD

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app" / "tests"))

from test_ui_smoke import FakeDataLayer  # noqa: E402

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _make_win():
    from PySide6.QtWidgets import QApplication
    from app.settings import default_settings
    from app.window import MainWindow
    app = QApplication.instance() or QApplication([])
    s = default_settings()
    s.player_system = "HIP 97950"
    s.close_to_tray = False
    win = MainWindow(FakeDataLayer(), s, None)
    app.processEvents()
    return win, s, app


def test_registry_failure_disk_consistency():
    """Отказ реестра при включении: компенсный save откатывает ДИСК на
    старое значение; чекбокс/память откатаны; модалка показана."""
    from PySide6.QtWidgets import QMessageBox
    import app.autostart as autostart
    import app.window as wm

    win, settings, app = _make_win()
    try:
        chk = win.set_autostart_chk
        check(bool(chk.isChecked()) is False,
              "дефолт автозапуска выключен (settings False)")

        order: list = []
        mem_at_save: list = []
        real_save = wm.save_settings
        disk_file = Path(_UD) / "settings.json"

        def spy_save(s, path=None):
            order.append("save_settings")
            mem_at_save.append(bool(s.autostart_with_windows))
            # Контрольный спай: запись В ОБРАТНЫЙ профиль (реальный save
            # не трогает реестр; реестр подменён ниже).
            disk_file.write_text(
                json.dumps({"autostart_with_windows":
                            bool(s.autostart_with_windows)}),
                encoding="utf-8")

        enable_calls: list = []

        def fake_enable(*a, **kw):
            order.append("autostart.enable")
            enable_calls.append(1)
            raise OSError("мок-реестр: отказ SetValueEx")

        modals: list = []
        with mock.patch.object(wm, "save_settings", spy_save), \
                mock.patch.object(autostart, "enable", fake_enable), \
                mock.patch.object(QMessageBox, "warning",
                                  lambda *a, **k: modals.append(a)):
            chk.setChecked(True)
            app.processEvents()

        # РЕЗУЛЬТАТ (не порядок): диск консистентен с откатанной памятью.
        disk = json.loads(disk_file.read_text(encoding="utf-8"))
        divergence = (disk.get("autostart_with_windows") is True
                      and settings.autostart_with_windows is False)
        check(not divergence,
              "disk_memory_divergence=false: на диске autostart_with_windows="
              "%s при откатанном чекбоксе" % disk.get("autostart_with_windows"))
        check(bool(chk.isChecked()) is False,
              "чекбокс откатан (blockSignals-откат)")
        check(settings.autostart_with_windows is False,
              "память откатана (settings.autostart_with_windows=False)")
        check(bool(modals), "модалка предупреждения показана")
        check(modals and "Не удалось изменить автозапуск" in str(modals[0]),
              "текст модалки про отказ автозапуска: %s"
              % (str(modals[0]) if modals else ""))
        check(len(enable_calls) == 1, "реестр (мок) вызван один раз")
        # Спай порядка условный: save ДО enable и компенсный save ПОСЛЕ
        # отката (память на момент компенсного save уже откатана).
        check(order[:2] == ["save_settings", "autostart.enable"],
              "порядок: save -> enable (вердикт: порядок НЕ переворачивать): %s"
              % order)
        check(order.count("save_settings") == 2,
              "компенсный save после отката (2 записи): %s" % order)
        check(mem_at_save == [True, False],
              "компенсный save пишет СТАРОЕ значение (память откатана): %s"
              % mem_at_save)
        check("Не удалось сохранить" not in win.settings_status.text(),
              "статус-текст НЕ про сбой сохранения (сбой был на реестре): %s"
              % win.settings_status.text())
    finally:
        win.close()


def test_save_failure_symmetric_rollback():
    """Отказ САМОГО save_settings: симметричный откат памяти+чекбокса
    (блок D3-r1); реестр НЕ дёргается (порядок память -> файл -> реестр)."""
    import app.autostart as autostart
    import app.window as wm

    win, settings, app = _make_win()
    try:
        chk = win.set_autostart_chk

        def fail_save(s, path=None):
            raise OSError("мок-диск: нет прав на запись")

        enable_calls: list = []
        disable_calls: list = []
        with mock.patch.object(wm, "save_settings", fail_save), \
                mock.patch.object(
                    autostart, "enable",
                    lambda *a, **k: enable_calls.append(1)), \
                mock.patch.object(
                    autostart, "disable",
                    lambda *a, **k: disable_calls.append(1)):
            chk.setChecked(True)
            app.processEvents()

        check(bool(chk.isChecked()) is False,
              "отказ save: чекбокс откатан (симметрично ветке реестра)")
        check(settings.autostart_with_windows is False,
              "отказ save: память откатана (рассинхронства нет)")
        check(not enable_calls and not disable_calls,
              "отказ save: реестр НЕ вызван (порядок память -> файл -> реестр)")
        check("Не удалось сохранить" in win.settings_status.text(),
              "статус-текст про отказ сохранения: %s"
              % win.settings_status.text())
    finally:
        win.close()


if __name__ == "__main__":
    test_registry_failure_disk_consistency()
    test_save_failure_symmetric_rollback()
    print("OK test_autostart_disk_sync: %d checks" % CHECKS)