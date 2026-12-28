"""Тесты: устойчивость acceptance build_db к живым дампам Sol + однострочный
захват ошибки (инцидент 28.12.2026: «Синхронизировать всё» → статус
«База данных: ошибка» без причины; порог Sol 900 падал на легитимном
дампе Spansh от 28.12.2026 с 682 строками commodities).

Запуск из корня проекта:
    python app/tests/test_build_db_acceptance_robust.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и временные ED_TRADER_USER_DATA/
ED_JOURNAL_DIR до импорта PySide6/app — изоляция как у run_all.py).

Покрытие:
  1. flat_error сворачивает многострочный текст исключения в одну строку,
     сохраняя ВСЕ причины acceptance (ранее splitlines()[0] обрезал до
     «acceptance провален:» — причины терялись);
  2. guard: build_db.py и run_all.py больше не обрезают ошибку
     splitlines()[0]; run_all использует build_db.flat_error;
  3. guard: порог Sol допускает наблюдённый легитимный минимум (дамп
     28.12.2026 — 682 строки; станция Galileo плавает между ~102 и ~355);
  4. UI: причина ошибки видна в колонке «Детали» строки «База данных»
     вкладки «Синхронизация» (полный текст — в logs/sync.log);
  5. guard: порог ship_bulkheads в коридоре [200, 247] (вердикт 01 §10.1;
     любое обновление coriolis-датасета требует явного пересмотра порога).
"""
import importlib.util
import os
import re
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATION_TMP = tempfile.mkdtemp(prefix="ed_acceptance_robust_")
os.environ.setdefault("ED_TRADER_USER_DATA", _ISOLATION_TMP)
_JDIR = Path(_ISOLATION_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _load_build_db():
    spec = importlib.util.spec_from_file_location(
        "build_db_acceptance_robust_test",
        ROOT / "tools" / "knowledge" / "build_db.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_flat_error_single_line():
    """Многострочное acceptance-исключение -> одна строка со всеми причинами."""
    mod = _load_build_db()
    exc = RuntimeError("acceptance провален:\n  - причина A: 682 < 900\n"
                       "  - причина B: пусто")
    flat = mod.flat_error(exc)
    check("\n" not in flat, "одна строка: %r" % flat)
    check("причина A" in flat and "причина B" in flat,
          "все причины сохранены: %r" % flat)
    check("acceptance провален" in flat, "заголовок сохранён: %r" % flat)
    check(mod.flat_error(RuntimeError("x" * 900), limit=500) == "x" * 500,
          "limit применяется")


def test_no_splitlines_truncation():
    """Guard инцидента: обрезка ошибки до первой строки убрана из обоих
    мест захвата (build_db.main и run_all)."""
    src_build = (ROOT / "tools" / "knowledge" / "build_db.py").read_text(
        encoding="utf-8")
    src_runall = (ROOT / "tools" / "sync" / "run_all.py").read_text(
        encoding="utf-8")
    check("splitlines()[0]" not in src_build,
          "build_db: нет обрезки splitlines()[0]")
    check("splitlines()[0]" not in src_runall,
          "run_all: нет обрезки splitlines()[0]")
    check("build_db.flat_error(" in src_runall,
          "run_all захватывает ошибку через build_db.flat_error")


def test_sol_threshold_tolerates_live_dumps():
    """Порог Sol commodities допускает наблюдённый легитимный минимум и не
    обесценивается: 300 <= порог <= 682 (дамп 28.12.2026, Galileo=102)."""
    src = (ROOT / "tools" / "knowledge" / "build_db.py").read_text(
        encoding="utf-8")
    m = re.search(r"n_sol_com >= (\d+)", src)
    check(m is not None, "порог n_sol_com найден в исходнике")
    th = int(m.group(1))
    check(th <= 682,
          "порог %d допускает легитимный минимум дампа 28.12.2026 (682)" % th)
    check(th >= 300, "порог %d не обесценен (>= 300)" % th)


def test_bulkheads_threshold_guard():
    """Guard порога ship_bulkheads (вердикт 01 §10.1, решение ГЧ OI-7 + H5 r2):
    порог в коридоре [200, 247] — не выше наблюдённых данных (247 строк =
    47x5 + anaconda2 x6 + explorer_nx x6) и не ниже обесценивающего минимума
    (240 = -2.8% от наблюдения, строгже коридора правила 6 db-rules ~[235; 259]);
    240 ∈ коридора. Любое обновление coriolis-датасета требует явного
    пересмотра порога. По образцу test_sol_threshold_tolerates_live_dumps."""
    src = (ROOT / "tools" / "knowledge" / "build_db.py").read_text(
        encoding="utf-8")
    m = re.search(r"n_bulkheads >= (\d+)", src)
    check(m is not None, "порог n_bulkheads найден в исходнике build_db.py")
    th = int(m.group(1))
    check(th <= 247,
          "порог %d не выше наблюдённых данных ship_bulkheads (247)" % th)
    check(th >= 200, "порог %d не обесценен (>= 200)" % th)


def test_ui_error_reason_in_details():
    """«Детали» строки «База данных» при статусе error показывают причину."""
    from app import sync_service as ss
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    state = {"ed_db": {
        "status": "error",
        "last_sync": "2026-12-28T11:56:21Z",
        "rows": {"ships": 49, "modules": 1019, "ship_slots": 1388,
                 "fdev_outfitting": 1260, "econ_systems": 37,
                 "econ_markets": 101, "econ_commodities": 14359},
        "error": "acceptance провален: - экономика Sol: 682 строки, "
                 "порог >= 500",
    }}
    orig = ss.get_status
    ss.get_status = lambda: state
    try:
        win = MainWindow(FakeDataLayer(), default_settings(), None)
        try:
            win._refresh_sync_tab()
            row = None
            for r in range(win.sync_table.rowCount()):
                if win.sync_table.item(r, 0).text() == "База данных":
                    row = r
                    break
            check(row is not None, "строка «База данных» есть в таблице")
            status_txt = win.sync_table.item(row, 1).text()
            detail = win.sync_table.item(row, 3).text()
            check(status_txt == "ошибка", "статус «ошибка»: %s" % status_txt)
            check("экономика Sol: 682" in detail,
                  "причина в деталях: %s" % detail)
            check("таблиц" in detail, "счётчик таблиц сохранён: %s" % detail)
        finally:
            win.close()
    finally:
        ss.get_status = orig


def main() -> int:
    test_flat_error_single_line()
    test_no_splitlines_truncation()
    test_sol_threshold_tolerates_live_dumps()
    test_bulkheads_threshold_guard()

    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    test_ui_error_reason_in_details()

    print("OK test_build_db_acceptance_robust: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())