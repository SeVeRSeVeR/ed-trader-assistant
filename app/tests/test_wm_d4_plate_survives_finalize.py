"""Корень D-4 (QA-раунд 2027-01-01): плашка «только система якоря»
выживает финализацию заметки в гибридном пути.

Запуск из корня проекта:
    python app/tests/test_wm_d4_plate_survives_finalize.py

КОНФЛИКТ, который закрывается (корень D-4, P0 `M1-GRID-016`/`M1-GRID-022`):
`DEF-003` + матрица (`invariant.note_contains = ["только система якоря"]`,
`anchor_only_plate_all_paths`) требуют, чтобы плашка `ONLY_ANCHOR_PLATE`
была видна и в гибридном пути; clause механики `DEF-004` предписывал
финализацию как замену ВСЕГО текста `region_note_label`, а в гибридном
пути плашка и checking-строка «Проверяем свежие цены онлайн…» лежат в
ОДНОМ этом виджете — плашка гарантированно стиралась.

Фикс (`app/window.py`, `_finalize_quick_note`): удаляется РОВНО ТА строка,
остальное содержимое метки сохраняется. Ниже проверяются ОБЕ стороны
конфликта одновременно: checking-строка не выживает (цель DEF-004) И
плашка выживает (требование DEF-003).

Красный до: на коде до фикса `_finalize_quick_note` заменял всю метку на
`_quick_age_note` → проверка «плашка выживает» падала
(`note_contains=false` после финализации) — воспроизведено живьём
аналитиком D-4 (`_expert_reports/night30-qa-r2-d4.md`).

Сеть не используется; профиль — временный (изоляция как у run_all.py).
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATION_TMP = tempfile.mkdtemp(prefix="ed_wm_d4_")
os.environ.setdefault("ED_TRADER_USER_DATA", _ISOLATION_TMP)
_JDIR = Path(_ISOLATION_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CHECKS = 0
PLATE = "Закупка только на: «Kamara Metallurgic Facility» (HIP 97950)."
CHECKING = "Проверяем свежие цены онлайн… (обычно до 30 секунд)"
AGE = "Кэш региона «HIP 97950» r=10: кэш скачан за последние 6 ч."


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    assert cond, msg


def _build_note():
    """Тот же порядок склейки, что в гибридном пути `_on_fast_result`:
    plate + age_note + checking (см. app/window.py)."""
    note = AGE
    note = (note + "\n" + CHECKING).strip()
    return (PLATE + "\n" + note).strip()


def main():
    from PySide6.QtWidgets import QApplication

    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    app = QApplication.instance() or QApplication([])
    win = MainWindow(FakeDataLayer(), default_settings(), None)
    try:
        label = win.region_note_label

        # --- 1. исходное состояние гибридного пути ---
        label.setText(_build_note())
        label.setVisible(True)
        win._quick_age_note = AGE
        text = label.text()
        check(PLATE in text, "фикстура: плашки нет в исходном тексте")
        check(CHECKING in text, "фикстура: checking-строки нет в тексте")

        # --- 2. вызов финализации (начало финальной секции фазы 1) ---
        win._finalize_quick_note()
        after = label.text()

        # Цель DEF-004: checking-строка НЕ выживает.
        check(CHECKING not in after,
              "DEF-004 нарушен: checking-строка выжила финализацию — %r"
              % after)
        # Требование DEF-003 / инвариант anchor_only_plate_all_paths.
        check(PLATE in after,
              "DEF-003 нарушен (корень D-4): плашка «только система якоря» "
              "стёрта финализацией — %r" % after)
        # Age-заметка тоже сохраняется (её стирание — та же потеря).
        check(AGE in after,
              "D-4: возраст кэша стёрт финализацией — %r" % after)
        check(not label.isHidden(),
              "D-4: метка скрыта (setVisible(False)), хотя содержимое "
              "непустое — %r" % after)

        # --- 3. идемпотентность: повторный вызов ничего не меняет ---
        before_again = label.text()
        win._finalize_quick_note()
        check(label.text() == before_again,
              "D-4: повторная финализация изменила текст — %r -> %r"
              % (before_again, label.text()))

        # --- 4. пустая итоговая заметка -> метка скрывается (DEF-004) ---
        label.setText(CHECKING)
        label.setVisible(True)
        win._quick_age_note = ""
        win._finalize_quick_note()
        check(label.text() == "",
              "DEF-004: при пустой итоговой заметке текст не очищен — %r"
              % label.text())
        check(label.isHidden(),
              "DEF-004: метка должна скрываться при пустом тексте")

        # --- 5. метка без checking-строки не трогается вообще ---
        label.setText(PLATE)
        label.setVisible(True)
        win._quick_age_note = AGE
        win._finalize_quick_note()
        check(label.text() == PLATE,
              "финализация тронула метку без checking-строки — %r"
              % label.text())
    finally:
        win.close()

    print("OK test_wm_d4_plate_survives_finalize: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())