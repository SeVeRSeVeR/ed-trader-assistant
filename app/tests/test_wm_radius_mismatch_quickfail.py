"""Предложение 7 отчёта 06 (`06-final-report.md`): тот же класс Ж-4 достижим
в ветке «онлайн-проверка не удалась» (`region_thin`) — четвёртое место
пустого состояния, где хелпер `_radius_mismatch_line` НЕ вызывался.

Класс Ж-4 / `M3-P0H-011`: радиус входит в ИМЯ файла кэша региона
(`region_<slug>_<%g>.json`), поэтому поиск своего радиуса не находит кэш
другого радиуса. Ветка «онлайн-проверка не удалась (…, и сохранённых данных
нет)» молчала в точности так же, как три уже исправленные: если на диске
лежал кэш ТОГО ЖЕ региона для другого радиуса, утверждение «сохранённых
данных нет» было ложным.

Что проверяется:
1. ЖИВОЙ путь: `_on_quick_check_finished` со статусом "error" при пустой
   странице результатов и пустом `_region_offers` — видимый текст содержит
   и базовое «Онлайн-проверка не удалась», и строку о расхождении радиусов
   с конкретными радиусами. Сеть не вызывается (метод только рендерит).
2. Контроль: без чужого радиуса на диске лишней строки нет, базовый текст
   остаётся.
3. Проврезка: в теле метода есть вызов `_radius_mismatch_line` рядом с
   текстом этой ветки (страховка от переименования).

Красный до: до правки ветка печатала только базовый текст — проверки 1
(строка о расхождении) и 3 падали.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_wm_radius_mismatch_quickfail.py
"""
import inspect
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_radius_qf_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JDIR = Path(_UD) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app" / "tests"))

CHECKS = 0
R_SEARCH = 30.0
R_OTHER = 10.0


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    assert cond, msg


def _slug(name: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in name).strip("_").lower()


def _write_other_radius_cache(cdir, anchor, radius):
    (cdir / ("region_%s_%s.json" % (_slug(anchor), "%g" % radius))).write_text(
        json.dumps({"meta": {"anchor": anchor, "radius_ly": radius,
                             "only_anchor": False},
                    "anchor": {"name": anchor}, "systems": []}),
        encoding="utf-8")


def _run_error_branch(win, seq):
    """Прогон живого пути: онлайн-проверка не удалась, сохранённых данных нет."""
    win._quick_mode_snapshot = win._economy_mode()
    summary = {"seq": seq, "status": "error",
               "detail": "сервер недоступен", "loops_items": []}
    win._on_quick_check_finished(summary)
    return win._empty_label.text()


def main():
    from PySide6.QtWidgets import QApplication

    from app import sync_service
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    app = QApplication.instance() or QApplication([])
    win = MainWindow(FakeDataLayer(), default_settings(), None)
    try:
        anchor = (win.region_anchor_combo.currentText() or "").strip()
        check(bool(anchor), "фикстура: пустой якорь в комбо")
        check(win.states.currentWidget() is not win._region_results_page,
              "фикстура: окно не на пустой странице — ветка region_thin "
              "недостижима")
        check(not win._region_offers,
              "фикстура: _region_offers непустой — ветка region_thin "
              "недостижима")

        cdir = sync_service.region_cache_dir()
        cdir.mkdir(parents=True, exist_ok=True)
        win.region_radius_spin.setValue(R_SEARCH)

        # 1. ЖИВОЙ путь: чужой радиус на диске -> строка о расхождении.
        other = cdir / ("region_%s_%s.json" % (_slug(anchor),
                                              "%g" % R_OTHER))
        _write_other_radius_cache(cdir, anchor, R_OTHER)
        win._quick_seq += 1
        text = _run_error_branch(win, win._quick_seq)
        check("Онлайн-проверка не удалась" in text,
              "базовый текст ветки потерян — %r" % text)
        check("других радиусов" in text,
              "ветка «онлайн-проверка не удалась» НЕ называет расхождение "
              "радиусов (Ж-4, предложение 7) — %r" % text)
        check(("r=%g ly" % R_OTHER) in text,
              "в тексте нет радиуса кэша на диске — %r" % text)
        check(("r=%g" % R_SEARCH) in text or ("%g" % R_SEARCH) in text,
              "в тексте нет радиуса поиска — %r" % text)

        # 2. Контроль: чужого радиуса нет — лишней строки нет.
        other.unlink()
        win._quick_seq += 1
        clean = _run_error_branch(win, win._quick_seq)
        check("других радиусов" not in clean,
              "без чужих радиусов строка о расхождении появилась — %r" % clean)
        check("Онлайн-проверка не удалась" in clean,
              "базовый текст потерялся во втором кейсе — %r" % clean)

        # 3. Проврезка: вызов хелпера в теле метода рядом с этой веткой.
        src = inspect.getsource(MainWindow._on_quick_check_finished)
        check("_radius_mismatch_line(" in src,
              "в `_on_quick_check_finished` нет вызова `_radius_mismatch_line`")
        check("и сохранённых данных " in src,
              "якорь текста ветки потерян — проверка не про ту ветку")
    finally:
        win.close()

    print("OK test_wm_radius_mismatch_quickfail: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())