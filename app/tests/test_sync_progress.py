"""Тесты: прогресс синхронизаций в UI + подавление консольных окон
подпроцессов (запрос пользователя 2026-12-28).

Запуск из корня проекта:
    python app/tests/test_sync_progress.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и временные ED_TRADER_USER_DATA/
ED_JOURNAL_DIR до импорта PySide6/app — изоляция как у run_all.py).

Покрытие:
  1. все точки запуска sync-подпроцессов (Popen-путь _run_tracked, run-
     fallback для моков, taskkill в _force_kill) на Windows получают
     CREATE_NO_WINDOW — консольное окно поверх GUI не моргает;
  2. вкладка «Синхронизация» имеет полосу прогресса (objectName
     sync_progress_bar) и строку статуса (sync_status_label); в покое скрыты;
  3. _on_sync_started -> полоса видна + текст + таймер прошедшего времени;
     _on_sync_finished -> полоса скрыта + итоговый статус со временем;
     региональный синк — тот же контракт;
  4. якоря проводки: sync_started подключён в __init__, обработчики
     прогресса вызываются из всех четырёх точек (модули/регион);
  5. трей-уведомления (tray.py) не затрагиваются — тест их не трогает.

Сеть — ТОЛЬКО моки (подпроцессы не запускаются: заглушка raises).
"""
import inspect
import os
import re
import subprocess as real_sp
import sys
import tempfile
import types
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATION_TMP = tempfile.mkdtemp(prefix="ed_sync_progress_")
os.environ.setdefault("ED_TRADER_USER_DATA", _ISOLATION_TMP)
_JDIR = Path(_ISOLATION_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

IS_WIN = sys.platform == "win32"
# Ожидаемый флаг: константа зафиксирована в sync_service при импорте
# (на не-Windows platforms getattr вернул то же дефолтное значение).
from app import sync_service as ss  # noqa: E402

NO_CONSOLE_FLAG = ss._CREATE_NO_WINDOW

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


# ------------------------------------------------- 1. kwargs спавна


def test_popen_no_console_window():
    """Popen-путь _run_tracked (реальное окружение): creationflags с
    CREATE_NO_WINDOW на Windows; на других платформах флаг не передаётся."""
    recorded = {}

    class FakeProc:
        pid = 4242
        returncode = 0

        def communicate(self, timeout=None):
            return ("out", "err")

    def fake_popen(cmd, **kw):
        recorded["cmd"] = list(cmd)
        recorded.update(kw)
        return FakeProc()

    class FakeMod:
        # run — ОРИГИНАЛ: условие Popen-пути в _run_tracked
        run = ss._ORIG_SUBPROC_RUN
        Popen = staticmethod(fake_popen)
        PIPE = real_sp.PIPE
        STDOUT = real_sp.STDOUT
        CompletedProcess = real_sp.CompletedProcess
        TimeoutExpired = real_sp.TimeoutExpired

    orig = ss.subprocess
    ss.subprocess = FakeMod
    try:
        proc = ss._run_tracked([sys.executable, "script.py"], 5)
    finally:
        ss.subprocess = orig
    check((proc.returncode, proc.stdout, proc.stderr) == (0, "out", "err"),
          "Popen-путь: результат как у CompletedProcess")
    check(recorded.get("cmd") == [sys.executable, "script.py"],
          "Popen-путь: cmd передан: %s" % recorded.get("cmd"))
    if IS_WIN:
        check(bool(recorded.get("creationflags", 0) & NO_CONSOLE_FLAG),
              "Popen-путь: CREATE_NO_WINDOW передан: %s" % recorded)
    else:
        check("creationflags" not in recorded,
              "не-Windows: creationflags не передаётся: %s" % recorded)


def test_run_fallback_no_console_window():
    """run-fallback (мок-модуль БЕЗ Popen): те же kwargs + CREATE_NO_WINDOW."""
    recorded = {}

    def fake_run(cmd, **kw):
        recorded["cmd"] = list(cmd)
        recorded.update(kw)
        return types.SimpleNamespace(returncode=0, stdout="o", stderr="e")

    class FakeMod:
        run = staticmethod(fake_run)

    orig = ss.subprocess
    ss.subprocess = FakeMod
    try:
        proc = ss._run_tracked(["a", "b"], 7)
    finally:
        ss.subprocess = orig
    check((proc.returncode, proc.stdout, proc.stderr) == (0, "o", "e"),
          "run-fallback: результат")
    check(recorded.get("cmd") == ["a", "b"], "run-fallback: cmd передан")
    if IS_WIN:
        check(bool(recorded.get("creationflags", 0) & NO_CONSOLE_FLAG),
              "run-fallback: CREATE_NO_WINDOW передан: %s" % recorded)
    else:
        check("creationflags" not in recorded,
              "не-Windows: creationflags не передаётся: %s" % recorded)


def test_force_kill_taskkill_no_console_window():
    """_force_kill -> taskkill (win32 fallback): тоже без консольного окна."""

    calls = []

    class RecMod:
        @staticmethod
        def run(cmd, **kw):
            calls.append((list(cmd), kw))
            return real_sp.CompletedProcess(cmd, 0, "", "")

    class BadProc:
        pid = 777

        def terminate(self):
            pass

        def wait(self, timeout=None):
            raise real_sp.TimeoutExpired(cmd="x", timeout=timeout or 0)

        def kill(self):
            pass

    orig = ss.subprocess
    ss.subprocess = RecMod
    try:
        ss._force_kill(BadProc())  # контракт: не бросает
    finally:
        ss.subprocess = orig
    if IS_WIN:
        check(len(calls) == 1 and calls[0][0][:1] == ["taskkill"],
              "taskkill вызван один раз: %s" % calls)
        check(bool(calls[0][1].get("creationflags", 0) & NO_CONSOLE_FLAG),
              "taskkill: CREATE_NO_WINDOW передан: %s" % calls[0][1])
    else:
        check(calls == [], "не-Windows: taskkill не вызывается")


# ------------------------------------------------- 2. якоря проводки


def test_wiring_source_anchors():
    """Статические якоря: все точки запуска и все обработчики прогресса
    связаны (прецедент test_all_workers_use_run_tracked)."""
    from app import window as wm

    src_run = inspect.getsource(ss._run_tracked)
    check(src_run.count("**_spawn_kwargs()") == 2,
          "_run_tracked: _spawn_kwargs в Popen И run-fallback")
    check("**_spawn_kwargs()" in inspect.getsource(ss._force_kill),
          "_force_kill: taskkill с _spawn_kwargs")

    src_init = inspect.getsource(wm.MainWindow.__init__)
    check("sync_started.connect(self._on_sync_started)" in src_init,
          "__init__: bridge.sync_started подключён к _on_sync_started")
    check("_sync_progress_start"
          in inspect.getsource(wm.MainWindow._start_region_sync_worker),
          "регион-старт: прогресс показывается")
    check("_sync_progress_finish"
          in inspect.getsource(wm.MainWindow._on_region_sync_finished),
          "регион-финиш: прогресс завершается")
    check("_sync_progress_finish"
          in inspect.getsource(wm.MainWindow._on_sync_finished),
          "модуль-финиш: прогресс завершается")


# ------------------------------------------------- 3. UI-прогресс


def _isolated_sync(td):
    """Подмена ROOT/STATE_FILE/subprocess на временные (прецедент
    test_ui_economy_modes._isolated_sync). Возвращает (calls, restore)."""
    calls = []

    class NoSubprocess:
        def run(self, *a, **k):
            calls.append(("run", a[:1]))
            raise AssertionError("подпроцесс не должен запускаться: %s"
                                 % (a[:1],))

        def Popen(self, *a, **k):
            calls.append(("Popen", a[:1]))
            raise AssertionError("Popen не должен запускаться: %s"
                                 % (a[:1],))

    orig = (ss.ROOT, ss.STATE_FILE, ss.subprocess)
    ss.ROOT = Path(td)
    ss.STATE_FILE = Path(td) / "sync_state.json"
    ss.subprocess = NoSubprocess

    def restore():
        ss.ROOT, ss.STATE_FILE, ss.subprocess = orig
    return calls, restore


def test_ui_progress_flow():
    """Вкладка «Синхронизация»: виджеты прогресса есть, в покое скрыты;
    старт модуля показывает полосу + текст + таймер; финал — скрывает
    полосу и замораживает итоговый статус со временем."""
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        try:
            win = MainWindow(FakeDataLayer(), default_settings(), None)
            try:
                bar = win.sync_progress_bar
                lbl = win.sync_status_label
                check(bar.objectName() == "sync_progress_bar",
                      "objectName полосы прогресса")
                check(lbl.objectName() == "sync_status_label",
                      "objectName строки статуса")
                check(bar.isHidden() and lbl.isHidden(),
                      "в покое прогресс скрыт")
                check(win._activity_label.isHidden(),
                      "глобальный индикатор в покое скрыт")

                win._on_sync_started("ships")
                check(not bar.isHidden(), "после старта полоса видна")
                check(lbl.text().startswith("Синхронизация «Корабли»…")
                      and "оценка ~1 мин" in lbl.text(),
                      "текст старта с примерной оценкой: %s" % lbl.text())
                check(win._activity_timer.isActive(),
                      "таймер активностей запущен")
                act = win._activity_label
                check(not act.isHidden() and "Корабли" in act.text(),
                      "глобальный индикатор виден и дублирует текст: %s"
                      % act.text())
                win._sync_elapsed_tick()
                check(re.search(r"\(\d+ с\)", lbl.text()),
                      "тик добавляет прошедшее время: %s" % lbl.text())

                from types import SimpleNamespace
                win._on_sync_finished(SimpleNamespace(
                    module="ships", status="ok", rc=0, detail="",
                    duration_s=2.0))
                check(bar.isHidden(), "после завершения полоса скрыта")
                check("завершена" in lbl.text() and "статус ok" in lbl.text(),
                      "итоговый текст: %s" % lbl.text())
                check(re.search(r"\(\d+ с\)$", lbl.text()),
                      "итог с общим временем: %s" % lbl.text())
                check(not win._activity_timer.isActive(),
                      "таймер активностей остановлен после финала")
                check(act.isHidden(),
                      "глобальный индикатор скрыт после финала")
                check(not calls, "UI-прогресс без подпроцессов: %s" % calls)
            finally:
                win.close()
        finally:
            restore()


def test_ui_region_progress():
    """Региональный синк: старт показывает прогресс, финал — итоговый
    статус региона (полоса скрыта, текст с якорем и статусом)."""
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        try:
            win = MainWindow(FakeDataLayer(), default_settings(), None)
            try:
                win._sync_progress_start(
                    "Синхронизация региона «HIP 97950» (r=10 ly)…")
                check(not win.sync_progress_bar.isHidden(),
                      "регион: полоса видна во время синка")
                check(not win._activity_label.isHidden(),
                      "регион: глобальный индикатор виден")
                win._on_region_sync_finished({
                    "status": "ok", "anchor": "HIP 97950",
                    "radius_ly": 10.0, "duration_s": 3.0,
                    "cache": None, "detail": ""})
                check(win.sync_progress_bar.isHidden(),
                      "регион: полоса скрыта после финала")
                check(win._activity_label.isHidden(),
                      "регион: глобальный индикатор скрыт после финала")
                txt = win.sync_status_label.text()
                check("региона «HIP 97950»" in txt
                      and "завершена" in txt and "статус ok" in txt,
                      "регион: итоговый текст: %s" % txt)
                check(re.search(r"\(\d+ с\)$", txt),
                      "регион: итог со временем: %s" % txt)
                check(not calls, "регион-прогресс без подпроцессов: %s" % calls)
            finally:
                win.close()
        finally:
            restore()


def test_activity_registry_and_estimates():
    """Глобальный индикатор: реестр активностей (первая + «+N»), скрытие по
    пустому реестру, остановка таймера; примерные оценки времени."""
    from app import window as wm
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    check(wm._region_sync_estimate(1.0, True) == "~10 сек",
          "оценка региона: only_anchor")
    check(wm._region_sync_estimate(8.0, False) == "~1–2 мин", "оценка r=8")
    check(wm._region_sync_estimate(30.0, False) == "~5–10 мин", "оценка r=30")
    check(wm.SYNC_ESTIMATES.get("all") == "~2–3 мин", "оценка 'all'")
    check(set(wm.SYNC_ESTIMATES) >= {"ships", "modules", "economy",
                                     "coords", "all"},
          "ключи оценок модулей")

    win = MainWindow(FakeDataLayer(), default_settings(), None)
    try:
        check(win._activity_label.isHidden(), "в покое индикатор скрыт")
        win._activity_start("a1", "Операция A")
        win._activity_start("a2", "Операция B")
        check(not win._activity_label.isHidden(), "индикатор виден")
        check("Операция A" in win._activity_label.text()
              and "+1" in win._activity_label.text(),
              "первая операция + счётчик: %s" % win._activity_label.text())
        win._activity_finish("a1")
        check("Операция B" in win._activity_label.text()
              and "+1" not in win._activity_label.text(),
              "после удаления первой: %s" % win._activity_label.text())
        win._activity_finish("a2")
        check(win._activity_label.isHidden(), "пустой реестр — скрыт")
        check(not win._activity_timer.isActive(), "таймер остановлен")
    finally:
        win.close()


def test_activity_hooks_wiring():
    """Якоря проводки: каждая длительная операция стартует индикатор и
    завершает его в своём обработчике (прецедент test_wiring_source_anchors)."""
    from app import window as wm
    pairs = (
        ("_on_hybrid_cache_read", '_activity_start("quick"'),
        ("_on_quick_check_finished", '_activity_finish("quick")'),
        ("_schedule_db_rebuild", '_activity_start("db_rebuild"'),
        ("_on_db_rebuilt", '_activity_finish("db_rebuild")'),
        ("_route_refresh_clicked", '_activity_start("route_refresh"'),
        ("_on_route_refresh_finished", '_activity_finish("route_refresh")'),
        ("sync_equipment_and_search", '_activity_start('),
        ("sync_fit_shopping_and_plan", '_activity_start('),
        ("_on_equip_sync_finished", '_activity_finish("equip")'),
        ("run_mining_search", '_activity_start('),
        ("_on_mining_finished", '_activity_finish("mining")'),
        ("_start_region_sync_worker", "_sync_progress_start"),
        ("_on_region_sync_finished", "_sync_progress_finish"),
        ("_on_sync_started", "_sync_progress_start"),
        ("_on_sync_finished", "_sync_progress_finish"),
    )
    for name, needle in pairs:
        src = inspect.getsource(getattr(wm.MainWindow, name))
        check(needle in src, "%s: %s" % (name, needle))


# ------------------------------------------------- запуск


def main() -> int:
    test_popen_no_console_window()
    test_run_fallback_no_console_window()
    test_force_kill_taskkill_no_console_window()
    test_wiring_source_anchors()
    test_activity_hooks_wiring()

    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    test_ui_progress_flow()
    test_ui_region_progress()
    test_activity_registry_and_estimates()

    print("OK test_sync_progress: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())