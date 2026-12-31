"""Корень D-6, сценарий `M6-SRC-001` (P1): диагностика причин пустой выдачи
по ФОРМЕ подключена во ВСЕХ ветках `_show_region_empty`.

Запуск из корня проекта:
    python app/tests/test_wm_d6_empty_cause_all_branches.py

Что было (подтверждено вторым экспертом,
`_expert_reports/night30-qa-verify5.md`): `_empty_cause_lines()` вызывалась
только в ветке «разные охваты» (`amode != "anchor"`), поэтому в anchor-
ветках (`only_a=True` и radius) игрок при пустой выдаче НЕ видел, какие
именно фильтры формы её обрезают — хотя пороги лежат в его же форме.

Что проверяется: при включённых фильтрах формы (мин. прибыль, мин. маржа,
строгий спрос/наличие) текст пустого состояния содержит соответствующую
строку диагностики во ВСЕХ трёх ветках.

Красный до: на коде до фикса ветки `elif only_a`/`else` не вызывали
`_empty_cause_lines()` → проверка «диагностика видна» падала.

Сеть не используется; профиль — временный (изоляция как у run_all.py).
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATION_TMP = tempfile.mkdtemp(prefix="ed_wm_d6_")
os.environ.setdefault("ED_TRADER_USER_DATA", _ISOLATION_TMP)
_JDIR = Path(_ISOLATION_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CHECKS = 0

BRANCHES = (
    ("anchor_only", {"only_anchor": True, "area_mode": "anchor",
                     "anchor": "HIP 97950", "radius_ly": 10.0}),
    ("radius", {"only_anchor": False, "area_mode": "anchor",
                "anchor": "HIP 97950", "radius_ly": 10.0}),
    ("jumps", {"only_anchor": False, "area_mode": "jumps",
               "anchor": "HIP 97950", "radius_ly": 10.0, "area_jumps": 3}),
)


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    assert cond, msg


def main():
    from PySide6.QtWidgets import QApplication

    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    app = QApplication.instance() or QApplication([])
    win = MainWindow(FakeDataLayer(), default_settings(), None)
    try:
        # Фильтры формы, по которым `_empty_cause_lines` даёт строки.
        win.min_profit_edit.setValue(5000)
        win.min_margin_edit.setValue(25)
        win.strict_stock_chk.setChecked(True)
        win.region_max_hops_spin.setValue(3)

        for name, result in BRANCHES:
            win._show_region_empty(dict(result))
            text = win._empty_label.text()
            check(text, "%s: пустое состояние пусто" % name)
            check("Мин. прибыль" in text,
                  "%s: в пустом состоянии нет диагностики фильтра "
                  "«Мин. прибыль, CR» — %r" % (name, text))
            check("Мин. маржа" in text,
                  "%s: нет диагностики фильтра «Мин. маржа» — %r"
                  % (name, text))
            check("в наличии" in text,
                  "%s: нет диагностики строгого наличия — %r" % (name, text))
            # Базовая строка ветки должна остаться на месте (фикс не
            # подменяет текст ветки, а только дополняет).
            if name == "anchor_only":
                check("Внутрисистемных контрактов" in text,
                      "anchor_only: базовая строка ветки потеряна — %r" % text)
            elif name == "radius":
                check("Межзвёздных контрактов в радиусе" in text,
                      "radius: базовая строка ветки потеряна — %r" % text)

        # Контроль: при ВЫКЛЮЧЕННЫХ фильтрах диагностика не добавляется
        # (фикс не должен плодить пустые строки).
        win.min_profit_edit.setValue(0)
        win.min_margin_edit.setValue(0)
        win.strict_stock_chk.setChecked(False)
        win._show_region_empty(dict(BRANCHES[0][1]))
        clean = win._empty_label.text()
        check("Мин. прибыль" not in clean,
              "при выключенном фильтре диагностика мин. прибыли появилась — "
              "%r" % clean)
    finally:
        win.close()

    print("OK test_wm_d6_empty_cause_all_branches: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())