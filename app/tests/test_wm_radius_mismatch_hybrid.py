"""Ж-4 / `M3-P0H-011` (P0), QA-раунд 3: строка о расхождении радиусов
печатается НЕ только в offline-ветке, но и в ГИБРИДНЫХ ветках пустого
состояния.

Основание — `_expert_reports/night30-qa-plan-r3.md` (замечание 1) и два
согласия `night30-qa-plan-r3-agree-gch.md` / `-agree-v2.md`: условие
«включить гибридную ветку фазы 0 (`app/window.py`) в вызовы хелпера
`_radius_mismatch_line` наряду с терминальным путём». Тот же класс ложного
утверждения («сохранённых данных нет») достижим и в гибриде, поэтому он
включён в фикс, а не отложен.

Что проверяется:
1. Хелпер `_radius_mismatch_line(anchor, radius)`: при кэше другого
   радиуса на диске — строка с конкретным радиусом; при отсутствии чужих
   радиусов — пустая строка (без лишнего текста).
2. ЖИВОЙ путь гибридной фазы 0 (`_on_hybrid_cache_read`, `cache=None`):
   видимый текст содержит и базовое «Сохранённых данных нет», и строку о
   расхождении радиусов. Фаза 1 при этом НЕ запускается (guard
   `_quick_running`) — 0 сетевых вызовов.
3. Проврезка терминального гибридного пути: в теле метода
   `_on_quick_check_finished` есть вызов `_radius_mismatch_line` рядом с
   текстом «онлайн-петель не найдено». Проверка по исходному тексту
   (метод запускает воркеры и в offscreen-тесте не воспроизводим без сети).

Красный до: до фикса раунда 3 хелпер существовал только в offline-ветке —
проверки 1 (вызов из гибрида) и 3 падали.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_wm_radius_mismatch_hybrid.py
"""
import inspect
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_radius_hybrid_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JDIR = Path(_UD) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app" / "tests"))

CHECKS = 0
ANCHOR = "HIP 97950"


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    assert cond, msg


def _write_other_radius_cache(cdir):
    (cdir / "region_hip_97950_10.json").write_text(json.dumps({
        "meta": {"anchor": ANCHOR, "radius_ly": 10.0, "only_anchor": False},
        "anchor": {"name": ANCHOR}, "systems": []}), encoding="utf-8")


def main():
    from PySide6.QtWidgets import QApplication

    from app import sync_service
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    app = QApplication.instance() or QApplication([])
    win = MainWindow(FakeDataLayer(), default_settings(), None)
    try:
        cdir = sync_service.region_cache_dir()
        cdir.mkdir(parents=True, exist_ok=True)

        # 1. Хелпер: чужой радиус на диске.
        _write_other_radius_cache(cdir)
        line = win._radius_mismatch_line(ANCHOR, 30.0)
        check("других радиусов" in line,
              "хелпер НЕ называет расхождение радиусов — %r" % line)
        check("r=10 ly" in line, "хелпер не называет радиус кэша — %r" % line)
        check("30" in line, "хелпер не называет радиус поиска — %r" % line)

        # 2. Контроль: чужих радиусов нет — строки нет (пустая строка).
        (cdir / "region_hip_97950_10.json").unlink()
        check(win._radius_mismatch_line(ANCHOR, 30.0) == "",
              "без чужих радиусов хелпер должен возвращать пустую строку")

        # 3. ЖИВОЙ путь гибридной фазы 0 (cache=None).
        cfg = win._v2_cfg_from_form(30.0)
        check(cfg is not None, "фикстура: корабль не выбран — cfg is None")
        _write_other_radius_cache(cdir)
        win._quick_seq += 1
        win._hybrid_read_ctx = {
            "anchor": ANCHOR, "radius": 30.0, "only_anchor": False,
            "cfg": cfg, "area_mode": "radius", "area_jumps": 3,
            "ttl_s": 6 * 3600, "token": None,
        }
        # Guard фазы 1: `_quick_running=True` → метод выходит ДО запуска
        # `QuickCheckWorker`, поэтому в тесте 0 сетевых вызовов.
        win._quick_running = True
        win._on_hybrid_cache_read({"seq": win._quick_seq, "cache": None})
        text = win._empty_label.text()
        check("Сохранённых данных нет" in text,
              "базовый текст гибридной фазы 0 потерялся — %r" % text)
        check("других радиусов" in text,
              "гибридная фаза 0 НЕ называет расхождение радиусов (Ж-4, "
              "раунд 3) — %r" % text)
        check("r=10 ly" in text,
              "в тексте гибридной фазы 0 нет радиуса кэша на диске — %r" % text)

        # 4. Контроль фазы 0: без чужого радиуса лишней строки нет.
        (cdir / "region_hip_97950_10.json").unlink()
        win._quick_seq += 1
        win._on_hybrid_cache_read({"seq": win._quick_seq, "cache": None})
        clean = win._empty_label.text()
        check("других радиусов" not in clean,
              "без чужих радиусов строка о расхождении появилась — %r" % clean)
        check("Сохранённых данных нет" in clean,
              "базовый текст фазы 0 потерялся во втором кейсе — %r" % clean)

        # 5. Проврезка терминального гибридного пути (воркеры не запускаем).
        src = inspect.getsource(MainWindow._on_quick_check_finished)
        check("_radius_mismatch_line(" in src,
              "терминальный гибридный путь НЕ зовёт `_radius_mismatch_line`")
        check("онлайн-петель не найдено" in src,
              "якорь терминального текста потерялся — проверка не про тот метод")
    finally:
        win._quick_running = False
        win.close()

    print("OK test_wm_radius_mismatch_hybrid: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())