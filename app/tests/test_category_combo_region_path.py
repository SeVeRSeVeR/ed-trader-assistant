"""DEF-008 (вердикт 04 §3): комбо категорий — ЕДИНСТВЕННЫЙ источник истины;
override продублирован во ВСЕ поисковые пути (region/sync_first — дыра,
run_search, _v2_cfg_from_form) + restore из settings.search_categories.

Покрытие (кейсы D4-репро F1-F4, def008_category_combo.json):
  F1 restore: свежее окно при settings.search_categories=[Metals] — комбо
     показывает Metals (программная установка под blockSignals; повторная
     заселка состояние виджета сохраняет);
  F2 sync_first/region-путь: _proceed_region_search применяет комбо к cfg
     (RegionWorker получает categories=frozenset({Metals})) — ранее
     override НЕ дублировался в region-путь;
  F3 offline/v2: _v2_cfg_from_form подхватывает комбо (не регрессировать —
     offline-путь использует тот же хелпер);
  F4 «Любая» ЯРКО снимает фильтр: при ЛЕГАСИ settings.categories=[Metals]
     и комбо «Любая» cfg.categories is None во всех трёх путях
     (контракт M2-V1CAT-009: lubaya_means_no_filter=true).

Легаси-поле settings.categories НЕ мигрируется и НЕ удаляется — neutralize
override'ом (образец test_search_category_filter_f8.py).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_category_combo_region_path.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_cat_combo_ud_")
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


def _make_win(**settings_over):
    from PySide6.QtWidgets import QApplication
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    app = QApplication.instance() or QApplication([])
    s = default_settings()
    s.player_system = "HIP 97950"
    s.close_to_tray = False
    for k, v in settings_over.items():
        setattr(s, k, v)
    win = MainWindow(FakeDataLayer(), s, None)
    win.tabs.setCurrentWidget(win.search_tab)
    win.show()
    app.processEvents()
    t0 = time.time()
    while (win._search_running or win._region_running
           or win._mining_running) and time.time() - t0 < 10:
        app.processEvents()
        time.sleep(0.05)
    app.processEvents()
    return win


def _select_category(win, data):
    combo = win.search_category_combo
    idx = combo.findData(data)
    assert idx >= 0, "категория %r не в комбо" % data
    combo.setCurrentIndex(idx)


def _close_win(win):
    """Закрытие окна с остановкой таймеров. closeEvent НЕ гасит
    _recalc_timer — оставшийся debounce через ~700 мс вызывал бы
    _auto_rerun_filtered уже после закрытия (и при глобальном патче
    SearchWorker/RegionWorker — в чужом тест-кейсе)."""
    from PySide6.QtWidgets import QApplication
    for name in ("_recalc_timer", "_journal_timer", "_bg_timer",
                 "_coverage_debounce", "_activity_timer"):
        timer = getattr(win, name, None)
        if timer is not None:
            try:
                timer.stop()
            except RuntimeError:
                pass
    win.close()
    QApplication.processEvents()


class _CapRegionWorker:
    """Фабрика FakeWorker: захватывает cfg из _proceed_region_search."""

    @staticmethod
    def make(captured):
        from PySide6.QtCore import QRunnable, QObject, Signal

        class FakeWorker(QRunnable, QObject):
            finished = Signal(object)

            def __init__(self, anchor, radius_ly, cfg, **kw):
                super().__init__()
                QObject.__init__(self)
                self.anchor = anchor
                self.radius_ly = radius_ly
                self.cfg = cfg
                self.kw = kw
                captured.append({"anchor": anchor, "radius": radius_ly,
                                 "cfg": cfg, "kw": kw})

            def run(self):
                pass

        return FakeWorker


class _CapSearchWorker:
    """Фабрика FakeWorker: захватывает (cfg, pad_filter) из run_search
    (образец test_search_category_filter_f8._CapWorker)."""

    @staticmethod
    def make(captured):
        from PySide6.QtCore import QRunnable, QObject, Signal

        class FakeWorker(QRunnable, QObject):
            finished = Signal(list, str, int, object)

            def __init__(self, rows, cfg, stations, pad_filter):
                super().__init__()
                QObject.__init__(self)
                self.rows = rows
                self.cfg = cfg
                self.stations = stations
                self.pad_filter = pad_filter
                self.unknown_pad_names = []
                captured.append(cfg)

            def run(self):
                pass

        return FakeWorker


def test_f1_restore_from_settings():
    """F1: свежее окно при settings.search_categories=[Metals] — комбо
    восстанавливает Metals (первый валидный элемент); повторная заселка
    состояние виджета сохраняет; пустые settings — «Любая»."""
    win = _make_win(search_categories=["Metals"])
    try:
        combo = win.search_category_combo
        check(combo.currentData() == "Metals",
              "свежее окно: комбо «Любая» при settings=[Metals] "
              "(currentData=%r)" % (combo.currentData(),))
        check("Metals" in combo.currentText(),
              "видимый текст комбо содержит Metals: %r" % combo.currentText())
        check(win._settings.search_categories == ["Metals"],
              "restore НЕ перезаписал settings.search_categories: %s"
              % win._settings.search_categories)
        # Повторная заселка (пересборка данных) — состояние виджета
        win._populate_search_category_combo()
        check(combo.currentData() == "Metals",
              "повторная заселка сохраняет выбор: %r" % (combo.currentData(),))
    finally:
        _close_win(win)
    # Пустые settings — «Любая» (контракт F8 :124 не сломан)
    win2 = _make_win()
    try:
        check(win2.search_category_combo.currentData() is None,
              "пустые settings -> «Любая»")
    finally:
        _close_win(win2)


def test_f2_region_path_applies_combo():
    """F2: _proceed_region_search (sync_first-дыра) применяет комбо к cfg —
    RegionWorker получает categories=frozenset({Metals})."""
    import app.window as wm
    win = _make_win()
    captured: list = []
    original = wm.RegionWorker
    wm.RegionWorker = _CapRegionWorker.make(captured)
    try:
        win.region_anchor_combo.setCurrentText("HIP 97950")
        _select_category(win, "Metals")
        win._proceed_region_search()
        check(len(captured) == 1, "RegionWorker запущен: %d" % len(captured))
        cfg = captured[0]["cfg"]
        check(cfg.categories == frozenset({"Metals"}),
              "sync_first: комбо «Metals» не применено к cfg region-поиска "
              "(categories=%s)" % (cfg.categories,))
    finally:
        wm.RegionWorker = original
        _close_win(win)


def test_f3_v2_cfg_applies_combo():
    """F3: _v2_cfg_from_form (offline/hybrid/пересчёт) подхватывает комбо —
    поведение прежних путей НЕ регрессирует."""
    win = _make_win()
    try:
        _select_category(win, "Metals")
        cfg = win._v2_cfg_from_form(20.0)
        check(cfg is not None and cfg.categories == frozenset({"Metals"}),
              "v2: комбо «Metals» -> categories=%s"
              % (getattr(cfg, "categories", None),))
        _select_category(win, None)
        cfg2 = win._v2_cfg_from_form(20.0)
        check(cfg2 is not None and cfg2.categories is None,
              "v2: «Любая» -> categories=None")
    finally:
        _close_win(win)


def test_f4_lubaya_removes_legacy_filter():
    """F4: «Любая» ЯРКО снимает фильтр — при ЛЕГАСИ settings.categories=
    [Metals] и комбо «Любая» cfg.categories is None во всех трёх путях
    (run_search, _proceed_region_search, _v2_cfg_from_form)."""
    import app.window as wm
    win = _make_win(categories=["Metals"])
    captured_cfgs: list = []
    captured_region: list = []
    original_search = wm.SearchWorker
    original_region = wm.RegionWorker
    wm.SearchWorker = _CapSearchWorker.make(captured_cfgs)
    wm.RegionWorker = _CapRegionWorker.make(captured_region)
    try:
        # «Любая» в комбо (дефолт) — легаси-поле настроек НЕ должно
        # просачиваться в поисковый cfg (контракт M2-V1CAT-009).
        check(win.search_category_combo.currentData() is None,
              "преусловие: комбо «Любая»")
        check(list(win._settings.categories or []) == ["Metals"],
              "преусловие: легаси settings.categories=[Metals]")
        # 1) run_search (v1).Fake-воркер не эмитит finished — проверка
        # сразу после вызова (пумп событий здесь лишь пропустил бы чужие
        # таймеры закрытых окон F1-F3 через глобальный патч SearchWorker).
        win.run_search()
        check(len(captured_cfgs) == 1, "run_search запустил воркер")
        check(captured_cfgs[0].categories is None,
              "«Любая» + settings.categories=[Metals] -> run_search: "
              "categories=%s (фильтр НЕ снят)"
              % (captured_cfgs[0].categories,))
        # 2) _proceed_region_search (region-путь)
        win.region_anchor_combo.setCurrentText("HIP 97950")
        win._proceed_region_search()
        check(len(captured_region) == 1, "region-путь запустил воркер")
        check(captured_region[0]["cfg"].categories is None,
              "«Любая» + settings.categories=[Metals] -> region-путь: "
              "categories=%s" % (captured_region[0]["cfg"].categories,))
        # 3) _v2_cfg_from_form (offline/hybrid/пересчёт)
        cfg = win._v2_cfg_from_form(20.0)
        check(cfg is not None and cfg.categories is None,
              "«Любая» + settings.categories=[Metals] -> v2: "
              "categories=%s" % (getattr(cfg, "categories", None),))
    finally:
        wm.SearchWorker = original_search
        wm.RegionWorker = original_region
        _close_win(win)


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    # Санкция ГЧ 2026-12-30 (волна W3): под run_all env ED_TRADER_USER_DATA
    # уже задан (общий профиль) — setdefault НЕ изолирует, и закрытие окна
    # сохраняло settings.json (categories/strict_stock) в общий профиль,
    # отравляя последующие subprocess-тесты (test_cli: cli search наследовал
    # фильтр -> 0 предложений -> rc=2). Прецедент: test_ui_smoke (:446-453) —
    # save_settings патчится; тест не должен писать в профиль вообще.
    import app.window as _wm
    _orig_save = _wm.save_settings
    _wm.save_settings = lambda s, path=None: None
    try:
        test_f1_restore_from_settings()
        test_f2_region_path_applies_combo()
        test_f3_v2_cfg_applies_combo()
        test_f4_lubaya_removes_legacy_filter()
    finally:
        _wm.save_settings = _orig_save
    app.processEvents()
    print("OK test_category_combo_region_path: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())