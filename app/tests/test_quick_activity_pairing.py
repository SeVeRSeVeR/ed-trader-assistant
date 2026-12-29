"""app/tests/test_quick_activity_pairing.py — FIX-09-1 (ревью night29-09).

План: instructions/2026-12-29/reports/09-review-fix-plan.md (§FIX-09-1,
R9-1/N-1). Дефект: `_on_quick_check_finished` при отбросе устаревшего
результата по seq-guard (`_quick_seq` не совпал) делал ранний return ДО
`_activity_finish("quick")` — запись «quick» оставалась в реестре
`_activities` бессрочно: статус-бар показывал «Быстрая проверка цен … (N с)»
с растущим счётчиком, `_activity_timer` (1 Гц) не останавливался.
Репро (проверен ГЧ лично): _scratch/night29-09-r1/repro_quick_activity_stuck.py.

Покрытие:
  (1) отброс по seq-guard: состояние hybrid-фазы 1 (поиск №1, «quick»
      зарегистрирован), повторный вход через реальный UI-путь
      `_reset_strict_filters` (busy-guard run_region_search проверяет только
      `_region_running` — пропускает, `_quick_seq` инкрементируется),
      доставка устаревшего результата (seq=1) — «quick» ОТСУТСТВУЕТ в
      `_activities`, реестр пуст, `_activity_timer` не active, метка
      статус-бара очищена;
  (2) ключ-владелец с seq: устаревший финал (старый seq) НЕ гасит индикатор
      НОВОГО поиска, уже зарегистрировавшего фазу 1 с новым seq (реальный
      обработчик `_on_hybrid_cache_read` с синтетическим результатом фазы 0,
      cache=None — пустое состояние N-12, затем фаза 1);
  (3) фолбэк владельца-None: запись, зарегистрированная прямым
      `_activity_start` (путь репро-скрипта), тоже гасится запоздавшим
      финалом — в боевом потоке вет недостижима (штатная регистрация фазы 1
      ВСЕГДА ставит владельца).

Изоляция: офлайн, без сети и реальных потоков — RegionCacheReadWorker и
QuickCheckWorker заменены no-op заглушками; ED_TRADER_USER_DATA/
ED_JOURNAL_DIR — временный каталог (setdefault ДО импорта app, как в
run_all.py:36-45 и соседних test_window_*.py). knowledge/ed.db и data/ —
только чтение.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_quick_activity_pairing.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_quick_pair_ud_")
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
    CHECKS += 1
    if not cond:
        raise AssertionError(msg)


def _qapp():
    from PySide6.QtCore import QObject, QRunnable, Signal
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


class _FakeWorker:
    """Фабрика no-op замены воркера (QRunnable+QObject): сигнал finished
    есть, run() пуст — QThreadPool не выполняет работы и не трогает сеть."""

    @staticmethod
    def make():
        from PySide6.QtCore import QObject, QRunnable, Signal

        class _W(QRunnable, QObject):
            finished = Signal(object)

            def __init__(self, *a, **kw):
                super().__init__()
                QObject.__init__(self)  # PySide6 6.12: база инициализировать явно

            def run(self):
                pass

        return _W


def _make_win():
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    app = _qapp()
    s = default_settings()
    s.player_system = "HIP 97950"
    s.close_to_tray = False
    win = MainWindow(FakeDataLayer(), s, None)
    win.show()
    app.processEvents()
    win.region_anchor_combo.setCurrentText("HIP 97950")
    if win.ship_combo.currentData() is None and win.ship_combo.count() > 0:
        win.ship_combo.setCurrentIndex(0)
    app.processEvents()
    return win, app


def _start_hybrid_phase1(win, seq: int):
    """Состояние hybrid-фазы 1 как в window.py:3968-3974: фаза 0 завершена,
    quick-воркер поиска №seq идёт, «quick» зарегистрирован с владельцем seq."""
    win._region_running = False   # window.py:3987 — фаза 0 завершилась
    win._quick_running = True     # window.py:3968 — фаза 1 (quick) идёт
    win._quick_seq = seq
    win._activity_start("quick",
                        "Быстрая проверка цен «HIP 97950»… до 30 сек")
    # Место регистрации владельца (window.py, фаза 1 — FIX-09-1):
    win._quick_activity_seq = seq


# ------------------------------------------------- (1) отброс seq-guard


def test_stale_quick_finish_clears_indicator():
    """FIX-09-1 ядро: устаревший финал QuickCheckWorker (seq != _quick_seq)
    отбрасывается seq-guard'ом (результат НЕ показывается), но ПАРНОЕ
    `_activity_finish("quick")` выполняется — реестр пуст, таймер остановлен,
    метка статус-бара очищена."""
    import app.window as wm
    win, app = _make_win()
    fake = _FakeWorker.make()
    with mock.patch.object(wm, "RegionCacheReadWorker", fake), \
            mock.patch.object(wm, "QuickCheckWorker", fake):
        try:
            _start_hybrid_phase1(win, seq=1)
            check("quick" in win._activities,
                  "преусловие: «quick» зарегистрирован (поиск №1)")
            check(win._activity_timer.isActive(),
                  "преусловие: таймер индикаторов активен")

            # Повторный вход во время фазы 1 через РЕАЛЬНЫЙ UI-путь:
            # «Сбросить фильтры» -> run_region_search (busy-guard проверяет
            # только _region_running=False — пропускает) -> _quick_seq += 1.
            win.search_mode_region_rb.setChecked(True)   # режим «От текущей точки»
            app.processEvents()
            seq_before = win._quick_seq
            win._reset_strict_filters()
            app.processEvents()
            check(win._quick_seq == seq_before + 1,
                  "повторный вход: _quick_seq инкрементирован (%d -> %d)"
                  % (seq_before, win._quick_seq))

            # Старый quick-воркер (seq=1) завершился — результат устарел.
            win._on_quick_check_finished(
                {"seq": 1, "status": "ok", "stations_ok": 0, "detail": ""})
            app.processEvents()

            check("quick" not in win._activities,
                  "FIX-09-1: после seq-guard отброса «quick» НЕ должен "
                  "оставаться в _activities (иначе индикатор залипает)")
            check(not win._activities,
                  "реестр активностей пуст после отброса")
            check(not win._activity_timer.isActive(),
                  "таймер индикаторов остановлен при пустом реестре")
            check(not win._activity_label.text() or win._activity_label.isHidden(),
                  "метка статус-бара очищена: %r"
                  % win._activity_label.text())
        finally:
            win.close()


# ------------------------------------- (2) владелец-ключ с seq (не гасить чужой)


def test_stale_finish_keeps_new_search_indicator():
    """Ключ-владелец с seq: индикатор НОВОГО поиска (фаза 1 зарегистрирована
    с новым seq через реальный `_on_hybrid_cache_read`) НЕ гасится
    запоздавшим финалом старого поиска (seq=1)."""
    import app.window as wm
    win, app = _make_win()
    fake = _FakeWorker.make()
    with mock.patch.object(wm, "RegionCacheReadWorker", fake), \
            mock.patch.object(wm, "QuickCheckWorker", fake):
        try:
            _start_hybrid_phase1(win, seq=1)

            # Повторный вход: _quick_seq -> 2 (фаза 0 поиска №2 — fake-воркер,
            # результат доставляем синтетически ниже).
            win.search_mode_region_rb.setChecked(True)
            app.processEvents()
            win._reset_strict_filters()
            app.processEvents()
            check(win._quick_seq == 2, "_quick_seq == 2 после повторного входа")

            # Фаза 0 поиска №2 завершилась (реальный обработчик): cache=None —
            # пустое состояние N-12, затем фаза 1 регистрирует «quick»
            # с владельцем seq=2 (window.py + FIX-09-1).
            # Guard фазы 1 (фикс 2026-12-29): пока ПРЕДЫДУЩАЯ онлайн-
            # проверка идёт (_quick_running=True), фаза 1 нового поиска НЕ
            # запускается. Здесь эмулируем, что предыдущая проверка
            # завершилась (флаг сброшен) — новый поиск регистрирует фазу 1.
            win._quick_running = False
            win._on_hybrid_cache_read(
                {"seq": win._quick_seq, "cache": None, "age_h": None,
                 "unknown_n": 0, "fresh": None})
            app.processEvents()
            check("quick" in win._activities,
                  "новая фаза 1: «quick» зарегистрирован (поиск №2)")
            check(getattr(win, "_quick_activity_seq", None) == 2,
                  "владелец записи — новый seq (2), не старый")

            # Запоздавший финал поиска №1 (seq=1) — НЕ трогает индикатор №2.
            win._on_quick_check_finished(
                {"seq": 1, "status": "ok", "stations_ok": 0, "detail": ""})
            app.processEvents()
            check("quick" in win._activities,
                  "устаревший финал (seq=1) не гасит индикатор нового "
                  "поиска (seq=2) — ключ-владелец с seq")
            check(win._activity_timer.isActive(),
                  "таймер активен — новая быстрая проверка ещё идёт")
            # P7 ревью: устаревший финал (owner=2 != stale_seq=1) НЕ снимает
            # флаг занятости — он принадлежит фазе 1 нового поиска.
            check(win._quick_running is True,
                  "устаревший финал не снял _quick_running нового поиска")
        finally:
            win.close()


# --------------------------- (3) запись без владельца (путь репро-эмуляции)


def test_stale_finish_clears_ownerless_record():
    """Фолбэк FIX-09-1: если «quick» зарегистрирован БЕЗ владельца (прямой
    `_activity_start` вне штатной регистрации фазы 1 — путь репро-скрипта
    _scratch/night29-09-r1/repro_quick_activity_stuck.py), запоздавший
    устаревший финал запись гасит. В боевом потоке вет недостижима: штатная
    регистрация фазы 1 ВСЕГДА ставит владельца (_quick_activity_seq)."""
    import app.window as wm
    win, app = _make_win()
    fake = _FakeWorker.make()
    with mock.patch.object(wm, "RegionCacheReadWorker", fake), \
            mock.patch.object(wm, "QuickCheckWorker", fake):
        try:
            win._region_running = False
            win._quick_running = True
            win._quick_seq = 1
            win._activity_start("quick",
                                "Быстрая проверка цен «HIP 97950»… до 30 сек")
            # Владельца НЕ ставим — эмуляция DIRECT-регистрации (как в репро).
            win.search_mode_region_rb.setChecked(True)
            app.processEvents()
            win._reset_strict_filters()
            app.processEvents()
            check(win._quick_seq == 2, "_quick_seq == 2 после повторного входа")

            win._on_quick_check_finished(
                {"seq": 1, "status": "ok", "stations_ok": 0, "detail": ""})
            app.processEvents()
            check("quick" not in win._activities,
                  "запись без владельца гасится устаревшим финалом")
            check(not win._activity_timer.isActive(),
                  "таймер остановлен при пустом реестре")
        finally:
            win.close()


try:  # pytest-запуск: QApplication создаётся в _make_win, фикстура — для паритета
    import pytest

    @pytest.fixture(autouse=True)
    def _qt_app():
        _qapp()
except ImportError:
    pass


def main() -> int:
    test_stale_quick_finish_clears_indicator()
    test_stale_finish_keeps_new_search_indicator()
    test_stale_finish_clears_ownerless_record()
    print("OK test_quick_activity_pairing: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())