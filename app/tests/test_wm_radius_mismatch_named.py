"""Ж-4 / `M3-P0H-011` (P0): текст пустого состояния НАЗЫВАЕТ расхождение
радиусов, когда на диске есть кэш того же региона для другого радиуса.

Запуск из корня проекта:
    python app/tests/test_wm_radius_mismatch_named.py

Что было (подтверждено вторым экспертом,
`_expert_reports/night30-qa-verify5.md`): радиус входит в ИМЯ файла кэша
(`region_<slug>_<%g>.json`), поэтому при запросе r=30 синк r=10 «не
находится», и `_on_offline_cache_read` при `cache is None` молча утверждал
«сохранённых данных нет» — хотя на диске лежал свежий синхронизированный
кэш ТОГО ЖЕ региона для r=10. Инвариант сценария требует
`message_should_name_radius_mismatch: true`.

Красный до: строка о расхождении радиусов отсутствовала → первая же
проверка текста падала.

Путь живой: `_proceed_offline_search`-подобный контекст + прямой вызов
`_on_offline_cache_read` с `cache=None`. Каталог кэшей — во ВРЕМЕННОМ
профиле (`region_cache_dir()` следует за `ED_TRADER_USER_DATA`).
"""
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATION_TMP = tempfile.mkdtemp(prefix="ed_radius_mismatch_")
os.environ.setdefault("ED_TRADER_USER_DATA", _ISOLATION_TMP)
_JDIR = Path(_ISOLATION_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CHECKS = 0
ANCHOR = "HIP 97950"


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    assert cond, msg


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
        # На диске — кэш ТОГО ЖЕ региона, но радиуса 10.
        (cdir / "region_hip_97950_10.json").write_text(json.dumps({
            "meta": {"anchor": ANCHOR, "radius_ly": 10.0,
                     "only_anchor": False},
            "anchor": {"name": ANCHOR}, "systems": []}), encoding="utf-8")
        # Файла ИМЕННОГО радиуса (r=30) нет — строгий ключ не найдётся.
        check(not (cdir / "region_hip_97950_30.json").is_file(),
              "фикстура: файл r=30 unexpectedly существует")

        # 1. Публичный хелпер перечисления радиусов.
        check(sync_service.region_cache_radii(ANCHOR) == [10.0],
              "region_cache_radii: факт %r"
              % sync_service.region_cache_radii(ANCHOR))
        check(sync_service.region_cache_radii("НетТакойСистемы") == [],
              "region_cache_radii: чужой якорь должен давать пустой список")

        # 2. Состояние «кэш не найден» создаётся ЯВНО (п.3): полагаться на
        #    load_region_cache_any здесь нельзя — DEF-017 fallback умеет
        #    подставить anchor-кэш, и премиса «r=30 не находится» в
        #    изолированном профиле не воспроизводится детерминированно.

        # 3. Живой путь пустого состояния offline-режима.
        cfg = win._v2_cfg_from_form(30.0)
        check(cfg is not None, "фикстура: корабль не выбран — cfg is None")
        win._quick_seq += 1
        win._offline_read_ctx = {"anchor": ANCHOR, "radius": 30.0,
                                 "only_anchor": False, "cfg": cfg,
                                 "area_mode": "radius", "area_jumps": 3}
        win._on_offline_cache_read({"seq": win._quick_seq, "cache": None})

        text = win._empty_label.text()
        check("других радиусов" in text,
              "пустое состояние НЕ называет расхождение радиусов (Ж-4) — %r"
              % text)
        check("r=10 ly" in text,
              "в тексте нет конкретного радиуса кэша на диске — %r" % text)
        check("30" in text,
              "в тексте не назван радиус поиска — %r" % text)
        check("Нет сохранённых данных" in text,
              "базовый текст ветки потерялся — %r" % text)

        # 4. Контроль: когда расхождения радиусов НЕТ — лишней строки нет.
        (cdir / "region_hip_97950_10.json").unlink()
        win._quick_seq += 1
        win._offline_read_ctx = {"anchor": ANCHOR, "radius": 10.0,
                                 "only_anchor": False, "cfg": cfg,
                                 "area_mode": "radius", "area_jumps": 3}
        win._on_offline_cache_read({"seq": win._quick_seq, "cache": None})
        clean = win._empty_label.text()
        check("других радиусов" not in clean,
              "при отсутствии чужих радиусов строка о расхождении появилась — "
              "%r" % clean)
        check("Нет сохранённых данных" in clean,
              "базовый текст ветки потерялся во втором кейсе — %r" % clean)
    finally:
        win.close()

    print("OK test_wm_radius_mismatch_named: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())