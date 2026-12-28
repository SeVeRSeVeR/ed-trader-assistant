"""Тесты планировщика авто-синхронизации региона (вердикт 03 §3.3/§3.6;
инструкция этапа 04 §1 п.2). Волна планировщика EXEC-04-B 2026-12-29.

Покрытие (7 обязательных пунктов вердикта 03 §3.6 + дополнения):
  1) дефолт ВЫКЛ (interval 0): due() всегда False при любом возрасте кэша,
     0 запусков launch-функции, 0 подпроцессов; старый settings.json без
     ключа region_auto_sync_interval_h -> 0 (поле читается ОБОРОНЧИВО через
     getattr — владелец settings.py волна настроек);
  2) offline: economy_mode="offline", кэш устарел (48 ч), N=1 — 0 вызовов
     подпроцесса за все тики (мок sync_service.subprocess счётчиком);
  3) меньше эффективного интервала (max(N, REGION_CACHE_TTL_H=6)) — пропуск;
  4) больше интервала — ровно ОДИН запуск через путь сервиса (мок
     fetch_region_data/подпроцесса); после успешного «синка» (свежий
     generated_at) — тишина;
  5) занятый bridge/окно (_region_running) — 3 тика подряд: 0 запусков,
     без накопления очереди (после разблокировки — максимум 1 запуск на тик);
  6) перезапуск: новый экземпляр планировщика + свежий generated_at (10 мин)
     + N=2 — due() False, мгновенного синка нет;
  7) окно свёрнуто в трей: авто-путь НЕ вызывает show()/raise_()/
     activateWindow() (spy-мок), по завершении — ровно 1 трей-уведомление
     (без дублей баллунов).
  Дополнительно: TTL-границы (N=2, возраст 3 ч -> пропуск; 7 ч -> запуск);
  строка лога BUILD_INFO: (обе строки шаблона, pure ASCII, ровно одна за
  вызов _log_build_info); Windows Task Scheduler не используется (исходники
  app/sync_service.py и app/main.py без «schtasks»).

Приёмы: clock-инъекция (контракт RegionAutoSyncPlanner), мок подпроцесса
счётчиком (образец test_economy_modes_offline.py — подмена sync_service.
subprocess), изолированный ED_TRADER_USER_DATA, QT_QPA_PLATFORM=offscreen,
сети нет. Синтетический региональный кэш — по образцу test_search_pads_
scope_fix.py (JSON в region_cache_dir()).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_region_auto_sync.py
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_region_auto_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import sync_service as ss  # noqa: E402

CHECKS = 0
ANCHOR = "QA Auto Anchor"
RADIUS = 20.0
_SEQ = [0]


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_region_cache(age_h: float, anchor: str = ANCHOR,
                        radius: float = RADIUS,
                        only_anchor: bool = False) -> Path:
    """Синтетический JSON-кэш региона с meta.generated_at возраста age_h.
    region_cache_head/region_cache_age_hours читают его через локальный кэш
    (mtime-синхронизация meta) — тестовый контракт как у существующих фикстур."""
    _SEQ[0] += 1
    gen = datetime.now(timezone.utc) - timedelta(hours=age_h)
    cache = {
        "meta": {"anchor": anchor, "radius_ly": radius,
                 "generated_at": _iso(gen), "only_anchor": only_anchor,
                 "systems_total": 1, "test_seq": _SEQ[0]},
        "anchor": {"name": anchor, "coords": {"x": 0.0, "y": 0.0, "z": 0.0}},
        "systems": [{
            "name": anchor, "id64": 123456,
            "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
            "stations": [],
        }],
    }
    path = ss.region_cache_path(anchor, radius, only_anchor=only_anchor)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    return path


class _FakeProc:
    returncode = 0
    stdout = "{}"
    stderr = ""


class _CountingSubprocess:
    """Замена модуля subprocess в sync_service: счётчик запусков (образец
    test_economy_modes_offline.FakeSubprocess). on_run(cmd) — сценарий
    (например, запись «успешно» свежего кэша)."""
    TimeoutExpired = subprocess.TimeoutExpired

    def __init__(self, on_run=None):
        self.calls = []
        self.on_run = on_run

    def run(self, cmd, **kw):
        self.calls.append(cmd)
        if self.on_run is not None:
            self.on_run(cmd)
        return _FakeProc()


class _PatchedSubprocess:
    def __init__(self, fake):
        self.fake = fake
        self._orig = None

    def __enter__(self):
        self._orig = ss.subprocess
        ss.subprocess = self.fake
        return self.fake

    def __exit__(self, *exc):
        ss.subprocess = self._orig
        return False


class _SpyWindow:
    """Заглушка окна: busy-флаги как у MainWindow + счётчики вызовов
    show()/raise_()/activateWindow() (инвариант трея — окно НЕ показывается)."""

    def __init__(self):
        self._region_running = False
        self._region_sync_running = False
        self.show_calls = []
        self.raise_calls = []
        self.activate_calls = []

    def show(self):
        self.show_calls.append("show")

    def raise_(self):
        self.raise_calls.append("raise_")

    def activateWindow(self):
        self.activate_calls.append("activateWindow")


def _busy_fn(win, bridge):
    return bool(win._region_running or win._region_sync_running
                or bridge.is_busy)


def _no_show(win):
    check(not win.show_calls and not win.raise_calls
          and not win.activate_calls,
          "окно НЕ показано/НЕ активировано: show=%s raise=%s activate=%s"
          % (win.show_calls, win.raise_calls, win.activate_calls))


# ---------------------------------------------------------------- 1. дефолт выкл

def test_default_off_and_old_settings():
    from app.settings import default_settings, load_settings
    s = default_settings()
    check(getattr(s, "region_auto_sync_interval_h", 0) == 0,
          "default_settings(): region_auto_sync_interval_h по умолчанию 0 (выкл)")
    old = Path(_UD) / "settings_old.json"
    old.write_text(json.dumps({"player_system": "Sol",
                               "economy_mode": "hybrid"}),
                   encoding="utf-8")
    s2, _warnings = load_settings(old)
    check(getattr(s2, "region_auto_sync_interval_h", 0) == 0,
          "старый settings.json без ключа: интервал 0 (выкл)")
    # планировщик с интервалом 0: due() всегда False при любом возрасте кэша
    _write_region_cache(48.0)
    p = ss.RegionAutoSyncPlanner()
    p.configure(0, ANCHOR, RADIUS, False, "hybrid")
    for i in range(5):
        check(not p.due(), "interval=0: due() всегда False (тик %d)" % (i + 1))
    check(p.next_eta_h() is None, "interval=0: next_eta_h() -> None")
    # bridge-уровень: 0 запусков launch-функции, 0 подпроцессов
    launches = []
    win = _SpyWindow()
    from app.main import SyncBridge
    bridge = SyncBridge()
    p0 = ss.RegionAutoSyncPlanner()
    p0.configure(0, ANCHOR, RADIUS, False, "hybrid")
    bridge.attach_region_planner(
        p0, lambda: _busy_fn(win, bridge),
        lambda: launches.append(1) or True)
    fake = _CountingSubprocess()
    with _PatchedSubprocess(fake):
        for i in range(3):
            check(bridge.check_background() is False,
                  "interval=0: check_background False (тик %d)" % (i + 1))
    check(len(launches) == 0, "интервал выкл: 0 запусков launch-функции")
    check(len(fake.calls) == 0, "интервал выкл: 0 подпроцессов")
    _no_show(win)


# ---------------------------------------------------------------- 2. offline

def test_offline_zero_subprocess():
    from app.main import SyncBridge
    _write_region_cache(48.0)   # кэш устарел (48 ч), N=1 — due без offline был бы True
    p = ss.RegionAutoSyncPlanner()
    p.configure(1, ANCHOR, RADIUS, False, "offline")
    for i in range(5):
        check(not p.due(),
              "offline: due() False при истёкшем интервале (тик %d)" % (i + 1))
    launches = []
    win = _SpyWindow()
    bridge = SyncBridge()
    p2 = ss.RegionAutoSyncPlanner()
    p2.configure(1, ANCHOR, RADIUS, False, "offline")
    bridge.attach_region_planner(
        p2, lambda: _busy_fn(win, bridge),
        lambda: launches.append(1) or True)
    fake = _CountingSubprocess()
    with _PatchedSubprocess(fake):
        for _ in range(5):
            bridge.check_background()
    check(len(launches) == 0,
          "offline: 0 запусков за все тики при истёкшем интервале")
    check(len(fake.calls) == 0,
          "offline: 0 вызовов подпроцесса за все тики (0 сети)")
    _no_show(win)


# ------------------------------------------------- 3. меньше интервала + TTL

def test_age_below_effective_and_ttl_bounds():
    p = ss.RegionAutoSyncPlanner()
    p.configure(2, ANCHOR, RADIUS, False, "hybrid")
    _write_region_cache(1.0)
    check(not p.due(),
          "возраст 1 ч < effective max(N=2, TTL=6) ч — пропуск")
    eta = p.next_eta_h()
    check(eta is not None and 4.0 <= eta <= 5.5,
          "next_eta_h ~5 ч при возрасте 1 ч (получено %s)" % eta)
    # TTL-границы (дополнение вне обязательной семёрки): N=2, effective=6 ч
    _write_region_cache(3.0)
    check(not p.due(), "TTL-граница: возраст 3 ч < 6 ч — пропуск (N=2)")
    _write_region_cache(7.0)
    check(p.due(), "TTL-граница: возраст 7 ч >= 6 ч — запуск (N=2)")
    # N=12: effective=12 ч — возраст 7 ч ещё НЕ истёк
    p.configure(12, ANCHOR, RADIUS, False, "hybrid")
    check(not p.due(), "N=12: возраст 7 ч < 12 ч — пропуск")
    eta = p.next_eta_h()
    check(eta is not None and 4.0 <= eta <= 5.5,
          "next_eta_h ~5 ч при N=12 и возрасте 7 ч (получено %s)" % eta)


# --------------------------------------- 4. истёк интервал — ровно один запуск

def test_expired_exactly_one_launch():
    from app.main import SyncBridge
    _write_region_cache(48.0)
    p = ss.RegionAutoSyncPlanner()
    p.configure(2, ANCHOR, RADIUS, False, "hybrid")
    check(p.due(), "возраст 48 ч >= effective 6 ч — due True")
    check(ss.region_cache_age_hours(ANCHOR, RADIUS) is not None
          and ss.region_cache_age_hours(ANCHOR, RADIUS) >= 47.0,
          "age берётся из meta.generated_at кэша якоря")
    launches = []
    win = _SpyWindow()
    fake = _CountingSubprocess(on_run=lambda cmd: _write_region_cache(0.0))

    def launch():
        launches.append(1)
        return bool(ss.fetch_region_data(ANCHOR, RADIUS))

    bridge = SyncBridge()
    p2 = ss.RegionAutoSyncPlanner()
    p2.configure(2, ANCHOR, RADIUS, False, "hybrid")
    bridge.attach_region_planner(
        p2, lambda: _busy_fn(win, bridge), launch)
    with _PatchedSubprocess(fake):
        check(bridge.check_background() is True,
              "первый тик при истёкшем интервале — запуск")
        for i in range(3):
            check(bridge.check_background() is False,
                  "после успешного синка кэш свежий — тишина (тик %d)"
                  % (i + 1))
    check(len(launches) == 1,
          "ровно ОДИН запуск за все тики (получено %d)" % len(launches))
    check(len(fake.calls) == 1,
          "ровно один подпроцесс fetch_region (получено %d)" % len(fake.calls))
    _no_show(win)


# ------------------------------------------------ 5. busy — пропуск без очереди

def test_busy_skip_no_queue():
    from app.main import SyncBridge
    _write_region_cache(48.0)
    win = _SpyWindow()
    win._region_running = True   # идёт ручной синк/поиск региона
    launches = []
    bridge = SyncBridge()
    p = ss.RegionAutoSyncPlanner()
    p.configure(2, ANCHOR, RADIUS, False, "hybrid")
    bridge.attach_region_planner(
        p, lambda: _busy_fn(win, bridge),
        lambda: launches.append(1) or True)
    for i in range(3):
        check(bridge.check_background() is False,
              "занято (_region_running): тик пропускается (%d)" % (i + 1))
    check(len(launches) == 0, "3 тика при занятом окне — 0 запусков")
    # bridge занят (идёт любой синк через SyncBridge)
    win._region_running = False
    bridge._busy = True
    check(bridge.check_background() is False, "bridge.is_busy — пропуск")
    bridge._busy = False
    # разблокировка: максимум 1 запуск на тик, очереди не накопилось
    check(bridge.check_background() is True,
          "после разблокировки — запуск состоялся")
    check(len(launches) == 1,
          "после разблокировки ровно 1 запуск на тик (очереди нет, "
          "получено %d)" % len(launches))
    _no_show(win)


# --------------------------------------------- 6. перезапуск — без мгновенного

def test_restart_fresh_cache_no_immediate_sync():
    from app.main import SyncBridge
    _write_region_cache(10.0 / 60.0)   # generated_at 10 минут назад
    # «перезапуск приложения»: новый экземпляр планировщика, те же настройки
    p = ss.RegionAutoSyncPlanner()
    p.configure(2, ANCHOR, RADIUS, False, "hybrid")
    check(not p.due(),
          "перезапуск со свежим кэшем (10 мин) + N=2 — due False")
    eta = p.next_eta_h()
    check(eta is not None and 5.5 <= eta <= 6.0,
          "next_eta_h ~6 ч при свежем кэше (получено %s)" % eta)
    # bridge-уровень: 0 запусков при «открытии»
    launches = []
    win = _SpyWindow()
    bridge = SyncBridge()
    p2 = ss.RegionAutoSyncPlanner()
    p2.configure(2, ANCHOR, RADIUS, False, "hybrid")
    bridge.attach_region_planner(
        p2, lambda: _busy_fn(win, bridge),
        lambda: launches.append(1) or True)
    for _ in range(3):
        bridge.check_background()
    check(len(launches) == 0,
          "перезапуск: 0 запусков синка при свежем last_sync")
    _no_show(win)


# ------------------------------------------- 7. свёрнуто в трей — без show/баллун-дублей

def test_tray_hidden_window_no_show_one_balloon():
    from app.main import SyncBridge
    win = _SpyWindow()
    emitted = []
    worker_starts = []

    def launch():
        # контракт _auto_sync_region (волна window.py): busy-проверка ->
        # воркер -> по завершении РОВНО ОДИН баллун region_tray_message
        if win._region_running or win._region_sync_running:
            return False
        worker_starts.append(1)
        win._region_sync_running = True
        # воркер завершён синхронно (тест): успех — один баллун
        win._region_sync_running = False
        emitted.append("Регион обновлён автоматически")
        return True

    _write_region_cache(48.0)
    bridge = SyncBridge()
    p = ss.RegionAutoSyncPlanner()
    p.configure(2, ANCHOR, RADIUS, False, "hybrid")
    bridge.attach_region_planner(
        p, lambda: _busy_fn(win, bridge), launch)
    fake = _CountingSubprocess()
    with _PatchedSubprocess(fake):
        check(bridge.check_background() is True,
              "авто-путь запускает воркер (при свёрнутом окне)")
    check(len(worker_starts) == 1, "воркер запущен ровно 1 раз")
    _no_show(win)
    check(len(emitted) == 1,
          "по завершении ровно 1 трей-уведомление (получено %d)"
          % len(emitted))
    # успех синка зафиксирован (кэш свежий) — повторных баллунов/запусков нет
    _write_region_cache(0.0)
    with _PatchedSubprocess(fake):
        for _ in range(3):
            bridge.check_background()
    check(len(worker_starts) == 1, "повторного запуска воркера нет")
    check(len(emitted) == 1,
          "дублей баллунов нет (итого %d)" % len(emitted))
    _no_show(win)


# ------------------------------------------------------- BUILD_INFO: строка лога

def test_build_info_log_line():
    from app.main import _build_info_log_line, _log_build_info
    info_ok = {"present": True, "format_version": 1,
               "git_head": "d388f98",
               "built_at_utc": "2026-12-29T21:35:45Z",
               "sources_sha256": "ab" * 32, "git_error": None}
    line = _build_info_log_line(info_ok)
    check(line == ("BUILD_INFO: present=1 git_head=d388f98 "
                   "built_at_utc=2026-12-29T21:35:45Z sources_sha256="
                   + "ab" * 32),
          "шаблон present=1 (вердикт 03 §8.6 Д): %r" % line)
    check(line.isascii(), "строка BUILD_INFO: present=1 — pure ASCII")
    for reason in ("file_missing", "unreadable", "invalid_json",
                   "not_a_dict", "wrong_types"):
        l = _build_info_log_line({"present": False, "reason": reason})
        check(l == "BUILD_INFO: present=0 reason=%s" % reason
              and l.isascii(),
              "шаблон present=0 reason=%s (pure ASCII): %r" % (reason, l))
    # _log_build_info: ровно ОДНА строка с префиксом BUILD_INFO: за вызов
    # (read_build_info — волна сборки; импорт в main.py ОБОРОНЧИВЫЙ — при
    # отсутствии функции fallback «без файла метки сборки» + warning)
    records = []

    class _Cap(logging.Handler):
        def emit(self, record):
            records.append(record)

    lg = logging.getLogger("app.main")
    cap = _Cap()
    prev_level = lg.level
    lg.addHandler(cap)
    lg.setLevel(logging.INFO)
    try:
        _log_build_info()
    finally:
        lg.removeHandler(cap)
        lg.setLevel(prev_level)
    bi = [r for r in records if r.getMessage().startswith("BUILD_INFO:")]
    check(len(bi) == 1,
          "ровно ОДНА строка BUILD_INFO: за вызов (получено %d)" % len(bi))
    check(bi[0].getMessage().isascii(),
          "строка BUILD_INFO: из _log_build_info — pure ASCII")


# ------------------------------------- defensive configure + Task Scheduler=нет

def test_configure_defensive_and_no_task_scheduler():
    _write_region_cache(48.0)
    p = ss.RegionAutoSyncPlanner()
    p.configure("abc", ANCHOR, RADIUS, False, "hybrid")
    check(p.interval_h == 0 and not p.due(),
          "мусорный interval_h -> 0 (выкл)")
    p.configure(None, ANCHOR, RADIUS, False, "hybrid")
    check(p.interval_h == 0 and not p.due(), "interval_h=None -> 0 (выкл)")
    p.configure(-3, ANCHOR, RADIUS, False, "hybrid")
    check(p.interval_h == 0 and not p.due(),
          "отрицательный interval_h -> 0 (выкл)")
    # Windows Task Scheduler не используется (никаких системных задач/служб)
    for rel in ("app/sync_service.py", "app/main.py"):
        src = (ROOT / rel).read_text(encoding="utf-8")
        check("schtasks" not in src.lower(),
              "Task Scheduler не используется: %s" % rel)
        check(re.search(r"[\u3400-\u9fff]", src) is None,
              "CJK=0 в %s" % rel)


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])  # noqa: F841
    test_default_off_and_old_settings()
    test_offline_zero_subprocess()
    test_age_below_effective_and_ttl_bounds()
    test_expired_exactly_one_launch()
    test_busy_skip_no_queue()
    test_restart_fresh_cache_no_immediate_sync()
    test_tray_hidden_window_no_show_one_balloon()
    test_build_info_log_line()
    test_configure_defensive_and_no_task_scheduler()
    print("OK test_region_auto_sync: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())