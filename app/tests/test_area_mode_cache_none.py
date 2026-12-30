"""app/tests/test_area_mode_cache_none.py — DEF-005 (вердикт 04 §3):
`_region_area_mode` теряется при cache=None (гибрид).

Семантика атрибута: «охват ТЕКУЩЕЙ выдачи» — снимок СТАРТА поиска
(`ctx["area_mode"]`, строится при старте), а НЕ живая форма в момент
завершения и НЕ «дефолт как в комбо». Покрывает (план D1 §3.4 + уточнение
C1 п.7, каноническое имя D5):
  (1) юнит: инициализация при построении окна; hybrid + мок-чтение кэша ->
      None при охватах system/radius/jumps/anchor — после
      `_on_hybrid_cache_read` `win._region_area_mode` == охвату формы
      (БЕЗУСЛОВНО, обе ветки cache=None/cache≠None);
  (2) поведенческий (связка с DEF-003): cache=None + непустые петли на
      пустой странице — честный текст с числом петель; авто-рендер петель
      в охвате system НЕ меняется (поведение [З] сохранено);
  (3) регресс: при cache≠None значение перезаписывается результатом
      воркера (:5024) тем же значением — поведение не меняется.

Изоляция: офлайн, без сети; ED_TRADER_USER_DATA/ED_JOURNAL_DIR — временный
каталог (setdefault ДО импорта app). Хелперы окна — из
test_quick_activity_pairing (_make_win/_FakeWorker/check). knowledge/ed.db
и data/ — только чтение.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_area_mode_cache_none.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_area_mode_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app" / "tests"))

from test_quick_activity_pairing import (  # noqa: E402
    _FakeWorker, _make_win, check)


def _qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _fake_offer(symbol: str = "Gold", buy_sys: str = "Vafthruva",
                sell_sys: str = "Wailtsu"):
    class _O:
        pass

    o = _O()
    o.commodity_name = symbol
    o.symbol = symbol
    o.category = "Metals"
    o.contraband = "ok"
    o.buy_system_name = buy_sys
    o.buy_station_name = "Gentle Platform"
    o.sell_system_name = sell_sys
    o.sell_station_name = "Barreiros Depot"
    o.margin_pct = 30.0
    o.volume_t = 2
    o.profit_cr = 1000
    o.hops = 1
    o.distance_ly = 2.6
    o.time_min = 5.0
    o.cr_per_h = 12000.0
    o.data_age_h = 1.0
    o.age_flag = "fresh"
    return o


def _hybrid_ctx(win, scope: str) -> dict:
    """Снимок фазы 0 hybrid как в _proceed_hybrid_search (окно построено,
    ship выбран)."""
    return {"anchor": "HIP 97950", "radius": 10.0, "only_anchor": False,
            "cfg": win._v2_cfg_from_form(10.0),
            "area_mode": scope, "area_jumps": 3, "ttl_s": 600.0,
            "token": win._search_token}


def _set_scope(win, scope: str):
    idx = win.area_mode_combo.findData(scope)
    check(idx >= 0, "комбо охвата содержит %r" % scope)
    win.area_mode_combo.setCurrentIndex(idx)


# ------------------------------------------------- (1) юнит: снимок старта


def test_init_at_construction():
    """Атрибут инициализирован при построении окна (дефолт комбо «anchor»)
    — readers :5228/:5377/:5496 всегда видят актуальный охват."""
    win, app = _make_win()
    try:
        check(getattr(win, "_region_area_mode", None) == "anchor",
              "_region_area_mode инициализирован при построении окна: %r"
              % getattr(win, "_region_area_mode", None))
    finally:
        win.close()


def test_snapshot_cache_none_per_scope():
    """Кейс (1): hybrid, мок-чтение кэша -> None, охваты
    system/radius/jumps/anchor — после `_on_hybrid_cache_read`
    `win._region_area_mode` == охвату формы (БЕЗУСЛОВНО)."""
    import app.window as wm
    win, app = _make_win()
    fake = _FakeWorker.make()
    try:
        with mock.patch.object(wm, "QuickCheckWorker", fake):
            for scope in ("system", "radius", "jumps", "anchor"):
                _set_scope(win, scope)
                win._hybrid_read_ctx = _hybrid_ctx(win, scope)
                win._quick_running = False
                win._quick_seq += 1
                win._on_hybrid_cache_read(
                    {"seq": win._quick_seq, "cache": None, "age_h": None,
                     "unknown_n": 0, "fresh": None})
                app.processEvents()
                check(getattr(win, "_region_area_mode", None) == scope,
                      "_region_area_mode == %r при охвате формы %r "
                      "(cache=None): %r"
                      % (scope, scope, getattr(win, "_region_area_mode",
                                               None)))
    finally:
        win.close()


def test_snapshot_cache_not_none_regression():
    """Кейс (3) регресс: при cache≠None FastLocalWorker стартовал, значение
    затем перезаписывается результатом воркера (:5024) ТЕМ ЖЕ значением —
    поведение не меняется."""
    import app.window as wm
    from PySide6.QtCore import QObject, QRunnable, Signal
    win, app = _make_win()

    class _FakeFast(QRunnable, QObject):
        made = []
        finished = Signal(object)

        def __init__(self, cache, anchor, radius_ly, cfg, only_anchor=False,
                     area_mode="anchor", area_jumps=3, seq=0,
                     buy_point_mode="any"):
            super().__init__()
            QObject.__init__(self)  # PySide6 6.12: база инициализировать явно
            self.area_mode = area_mode
            _FakeFast.made.append(self)

        def run(self):
            pass

    try:
        _FakeFast.made = []
        cache = {"meta": {"source": "test"},
                 "anchor": {"name": "HIP 97950"},
                 "systems": [{"name": "HIP 97950", "stations": []}]}
        with mock.patch.object(wm, "FastLocalWorker", _FakeFast), \
                mock.patch.object(wm, "QuickCheckWorker",
                                  _FakeWorker.make()):
            _set_scope(win, "radius")
            win._hybrid_read_ctx = _hybrid_ctx(win, "radius")
            win._quick_running = False
            win._quick_seq += 1
            win._on_hybrid_cache_read(
                {"seq": win._quick_seq, "cache": cache, "age_h": None,
                 "unknown_n": 0, "fresh": None})
            app.processEvents()
        check(len(_FakeFast.made) == 1
              and _FakeFast.made[0].area_mode == "radius",
              "FastLocalWorker стартовал с охватом формы: %r"
              % (_FakeFast.made[0].area_mode if _FakeFast.made else None))
        check(getattr(win, "_region_area_mode", None) == "radius",
              "снимок старта = охват формы (cache≠None): %r"
              % getattr(win, "_region_area_mode", None))
        # Результат воркера (:5024) — то же значение, конфликта нет.
        win._quick_seq += 1
        win._on_fast_local_finished({
            "seq": win._quick_seq, "status": "ok", "error": "",
            "stale_hint": 0, "warnings": [], "cache": cache,
            "anchor": "HIP 97950", "radius_ly": 10.0,
            "only_anchor": False, "area_mode": "radius",
            "area_jumps": 3, "intra_fallback": False, "intra_hidden": 0,
            "fast_local": True, "age_hidden": None, "buy_point": None,
            "offers": [],
        })
        app.processEvents()
        check(getattr(win, "_region_area_mode", None) == "radius",
              "после результата воркера охват не изменился: %r"
              % getattr(win, "_region_area_mode", None))
    finally:
        win.close()


# ------------------------------------------------- (2) поведенческий (DEF-003)


def test_behavior_cache_none_loops_honest_text():
    """Кейс (2): cache=None + непустые петли на пустой странице (radius) —
    честный итоговый текст с числом петель ( связка с DEF-003 в той же
    волне); охват при этом — из снимка старта (radius, не «anchor»)."""
    import app.window as wm
    win, app = _make_win()
    fake = _FakeWorker.make()
    try:
        with mock.patch.object(wm, "QuickCheckWorker", fake):
            _set_scope(win, "radius")
            win._hybrid_read_ctx = _hybrid_ctx(win, "radius")
            win._quick_running = False
            win._quick_seq += 1
            win._on_hybrid_cache_read(
                {"seq": win._quick_seq, "cache": None, "age_h": None,
                 "unknown_n": 0, "fresh": None})
            app.processEvents()
            check(getattr(win, "_region_area_mode", None) == "radius",
                  "преусловие: охват снимка = radius: %r"
                  % getattr(win, "_region_area_mode", None))
            check(win.states.currentWidget() is win._empty_page,
                  "преусловие: пустая страница N-12")
            win._quick_mode_snapshot = win._economy_mode()
            loop_offer = _fake_offer("Silver", "Wailtsu", "Col 285 Sector")
            loop2 = _fake_offer("Gold", "Vafthruva", "Ross 154")
            with mock.patch.object(
                    wm.quick_check, "normalize_loops",
                    lambda items, cfg, **kw: {
                        "loops": [],
                        "rows": [(loop_offer, 100, 200),
                                 (loop2, 300, 400)]}):
                win._on_quick_check_finished(
                    {"seq": win._quick_seq, "status": "ok",
                     "loops_items": [{}, {}], "detail": ""})
            app.processEvents()
        label = win._empty_label.text()
        check("Найдено 2 петли" in label,
              "честное число петель при cache=None: %r" % label[:180])
        check("петель не найдено" not in label.lower(),
              "ложного «петель не найдено» НЕТ: %r" % label[:180])
    finally:
        win.close()


def test_behavior_system_scope_auto_render_unchanged():
    """Кейс (2) охват system: поведение [З] сохранено — пустая фаза 0 +
    петли рендерятся как лучшая выдача (test_hybrid_fast_fixes:427 НЕ
    меняется этой волной)."""
    import app.window as wm
    win, app = _make_win()
    fake = _FakeWorker.make()
    try:
        with mock.patch.object(wm, "QuickCheckWorker", fake):
            _set_scope(win, "system")
            win._hybrid_read_ctx = _hybrid_ctx(win, "system")
            win._quick_running = False
            win._quick_seq += 1
            win._on_hybrid_cache_read(
                {"seq": win._quick_seq, "cache": None, "age_h": None,
                 "unknown_n": 0, "fresh": None})
            app.processEvents()
            check(getattr(win, "_region_area_mode", None) == "system",
                  "преусловие: охват снимка = system: %r"
                  % getattr(win, "_region_area_mode", None))
            win._quick_mode_snapshot = win._economy_mode()
            loop_offer = _fake_offer("Gold")
            with mock.patch.object(
                    wm.quick_check, "normalize_loops",
                    lambda items, cfg, **kw: {
                        "loops": [], "rows": [(loop_offer, 46000, 56000)]}):
                win._on_quick_check_finished(
                    {"seq": win._quick_seq, "status": "ok",
                     "loops_items": [{}], "detail": ""})
            app.processEvents()
        check(len(win._region_offers) == 1,
              "system + пустая фаза 0: петли отрендерены (поведение [З])")
        check(win.states.currentWidget() is win._region_results_page,
              "страница результатов")
    finally:
        win.close()


def main() -> int:
    _qapp()
    test_init_at_construction()
    test_snapshot_cache_none_per_scope()
    test_snapshot_cache_not_none_regression()
    test_behavior_cache_none_loops_honest_text()
    test_behavior_system_scope_auto_render_unchanged()
    import test_quick_activity_pairing as _nbr
    print("OK test_area_mode_cache_none: %d checks" % _nbr.CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())