"""DEF-012 (вердикт 04 §3): offline-гейт / _network_btns — покрытие полное.

Покрытие (карточка DEF-012, кейсы V4 `_scratch/night30-lab/verify-v4/
results/DEF-012.json`):
  1) 4 кнопки зарегистрированы в _network_btns (eq_sync_btn, eq_force_btn,
     ft_sync_plan_btn, mining_force_btn — тултип сохранён ДО подмены):
     в offline disabled + тултип == OFFLINE_NETWORK_TIP; mining_search_btn
     АКТИВЕН (матрица M5-MIN-002 — cache-first, НЕ гасить);
  2) внутренние гейты: sync_equipment_and_search / sync_fit_shopping_and_plan
     в offline — статусный текст + выход БЕЗ спавна; run_mining_search в
     offline блокирует refresh=True НА ВХОДЕ; refresh=False остаётся
     cache-first (allow_network=False в fetch_mining_data);
  3) зонд покрытия: offline -> _start_coverage_check возвращает False БЕЗ
     спавна (инвариант zero_spawn_triggers: sphere_probe_anchor_change);
  4) busy-митигация: _eq_running/_mining_running в
     _update_network_buttons_enabled (eq/ft/mining-группы, как region);
  5) sync_service.fetch_mining_data: kwarg allow_network — при False и
     отсутствии свежего охвата честный status="offline" БЕЗ спавна;
     свежий охват -> cache_hit при любом allow_network.
Контроль: в hybrid те же вызовы спавнят (моки). Сеть запрещена: tripwire
на subprocess (счётчик с провалом при любом вызове).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_offline_gate_buttons.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_offline_gate_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_window_stage05_ui import _make_win, _same_after_denorm  # noqa: E402

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


class _CountingSubprocess:
    """Модуль-заглушка sync_service.subprocess: любой вызов = сетевой
    вызов; raise — случайный запуск падает громко (образец
    test_ui_economy_modes). TimeoutExpired — НАСТОЯЩИЙ класс subprocess:
    sync_service ловит `except subprocess.TimeoutExpired`, и без атрибута
    заглушки tripwire'овый AssertionError маскировался бы AttributeError."""
    PIPE = -1
    STDOUT = -1
    TimeoutExpired = subprocess.TimeoutExpired

    def __init__(self, counter):
        self._counter = counter

    def run(self, *a, **k):
        self._counter.append(("run", a[:2]))
        raise AssertionError("сетевой подпроцесс вызван: %s" % (a[:2],))

    def Popen(self, *a, **k):
        self._counter.append(("Popen", a[:2]))
        raise AssertionError("Popen вызван: %s" % (a[:2],))


def _isolated_sync(td):
    """Подмена ROOT/STATE_FILE/subprocess на временные. Возвращает
    (counter, restore_fn)."""
    from app import sync_service
    calls = []
    orig = (sync_service.ROOT, sync_service.STATE_FILE,
            sync_service.subprocess)
    sync_service.ROOT = Path(td)
    sync_service.STATE_FILE = Path(td) / "sync_state.json"
    sync_service.subprocess = _CountingSubprocess(calls)

    def restore():
        (sync_service.ROOT, sync_service.STATE_FILE,
         sync_service.subprocess) = orig
    return calls, restore


def _fake_worker_class(captured, name):
    """Класс-заглушка воркера: считывает конструктор, run() — no-op."""
    from PySide6.QtCore import QRunnable, QObject, Signal

    class _W(QRunnable, QObject):
        finished = Signal(object)

        def __init__(self, *a, **kw):
            super().__init__()
            QObject.__init__(self)
            self.kwargs = kw
            captured.append(name)

        def run(self):
            pass

    return _W


def test_network_btns_registered_and_gated():
    """4 кнопки под offline-гейтом: disabled + единый тултип;
    mining_search_btn НЕ гасится (M5-MIN-002); в hybrid — восстановлены."""
    from app.window import OFFLINE_NETWORK_TIP
    win, app = _make_win()
    try:
        gated = ("eq_sync_btn", "eq_force_btn", "ft_sync_plan_btn",
                 "mining_force_btn")
        # Регистрация в _network_btns (тултип сохранён ДО подмены)
        registered = {id(getattr(win, n)) for n in gated}
        reg_ids = {id(b) for b, _t in getattr(win, "_network_btns", [])}
        check(registered <= reg_ids,
              "4 кнопки зарегистрированы в _network_btns: %s"
              % sorted(n for n in gated if id(getattr(win, n)) not in
                       reg_ids))
        win._settings.economy_mode = "offline"
        win._update_network_buttons_enabled()
        app.processEvents()
        for n in gated:
            btn = getattr(win, n)
            check(not btn.isEnabled(), "%s активен в offline" % n)
            check(_same_after_denorm(btn.toolTip(), OFFLINE_NETWORK_TIP),
                  "%s: тултип не == OFFLINE_NETWORK_TIP: %r"
                  % (n, btn.toolTip()[:80]))
        check(win.mining_search_btn.isEnabled(),
              "mining_search_btn активен в offline (M5-MIN-002 cache-first)")
        # Контроль: в hybrid — восстановлены
        win._settings.economy_mode = "hybrid"
        win._update_network_buttons_enabled()
        app.processEvents()
        for n in gated:
            btn = getattr(win, n)
            check(btn.isEnabled(), "%s активен в hybrid" % n)
            check(btn.toolTip() != OFFLINE_NETWORK_TIP,
                  "%s: обычный тултип восстановлен" % n)
    finally:
        win._settings.economy_mode = "hybrid"
        win._update_network_buttons_enabled()
        win.close()


def test_offline_internal_gates_zero_spawn():
    """Внутренние гейты в offline: 0 спавнов подпроцессов/воркеров +
    честный статусный текст (образец OFFLINE_SYNC_REGION_TEXT)."""
    import app.window as wm
    win, app = _make_win()
    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        eq_spawned: list = []
        mining_spawned: list = []
        sphere_spawned: list = []
        orig_eq = wm.EquipWorker
        orig_mining = wm.MiningWorker
        orig_sphere = wm.SphereCoverageWorker
        wm.EquipWorker = _fake_worker_class(eq_spawned, "equip")
        wm.MiningWorker = _fake_worker_class(mining_spawned, "mining")
        wm.SphereCoverageWorker = _fake_worker_class(sphere_spawned,
                                                     "sphere")
        try:
            win._settings.economy_mode = "offline"
            win.eq_anchor_combo.setCurrentText("HIP 97950")
            win.ft_anchor_combo.setCurrentText("HIP 97950")
            win.mining_anchor_combo.setCurrentText("HIP 97950")
            win.region_anchor_combo.setCurrentText("HIP 97950")
            # 1) sync_equipment_and_search — без спавна, честный статус
            win.sync_equipment_and_search(False)
            app.processEvents()
            check(not eq_spawned,
                  "offline: sync_equipment_and_search спавнит EquipWorker: "
                  "%s" % eq_spawned)
            check("недоступна" in win.eq_status_label.text(),
                  "offline: eq-статус честный: %r"
                  % win.eq_status_label.text()[:120])
            # 2) sync_fit_shopping_and_plan — без спавна
            win.sync_fit_shopping_and_plan(False)
            app.processEvents()
            check(not eq_spawned,
                  "offline: sync_fit_shopping_and_plan спавнит EquipWorker: "
                  "%s" % eq_spawned)
            check("недоступна" in win.ft_plan_status_label.text(),
                  "offline: ft-статус честный: %r"
                  % win.ft_plan_status_label.text()[:120])
            # 3) run_mining_search(refresh=True) — блокировка на входе
            win.run_mining_search(refresh=True)
            app.processEvents()
            check(not mining_spawned,
                  "offline: run_mining_search(refresh=True) спавнит "
                  "MiningWorker: %s" % mining_spawned)
            check("недоступн" in win.mining_status_label.text(),
                  "offline: mining-статус честный: %r"
                  % win.mining_status_label.text()[:120])
            # 4) зонд покрытия (смена якоря) — False БЕЗ спавна
            sphere_before = len(sphere_spawned)
            res = win._start_coverage_check("HIP 97950")
            win._on_coverage_debounce()
            app.processEvents()
            check(res is False,
                  "offline: _start_coverage_check вернул %s (ожидался False "
                  "без спавна)" % res)
            check(len(sphere_spawned) == sphere_before,
                  "sphere-зонд спавнит сеть при смене якоря (delta=%d)"
                  % (len(sphere_spawned) - sphere_before))
            check(not calls, "offline: 0 сетевых подпроцессов: %s" % calls)
        finally:
            wm.EquipWorker = orig_eq
            wm.MiningWorker = orig_mining
            wm.SphereCoverageWorker = orig_sphere
            win._settings.economy_mode = "hybrid"
            win._eq_running = False
            win._mining_running = False
            restore()
            win.close()


def test_mining_cache_first_offline_allow_network():
    """refresh=False в offline остаётся cache-first: MiningWorker спавнится
    С allow_network=False; fetch_mining_data без свежего охвата возвращает
    status="offline" — UI маппит в честный текст (без спавна)."""
    import app.window as wm
    win, app = _make_win()
    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        captured: list = []

        def fake_fetch(*a, **kw):
            captured.append(kw)
            return {"status": "offline", "data": None,
                    "detail": ("Режим «Только сохранённые данные (без сети)»:"
                               " свежего охвата сканов нет — сетевой запрос"
                               " недоступен.")}

        orig_fetch = wm.sync_service.fetch_mining_data
        wm.sync_service.fetch_mining_data = fake_fetch
        try:
            win._settings.economy_mode = "offline"
            win.mining_anchor_combo.setCurrentText("HIP 97950")
            win.run_mining_search(refresh=False)
            t0 = time.time()
            while win._mining_running and time.time() - t0 < 10:
                app.processEvents()
                time.sleep(0.02)
            app.processEvents()
            check(len(captured) == 1,
                  "offline cache-first: fetch_mining_data не вызван: %d"
                  % len(captured))
            if captured:
                check(captured[0].get("allow_network") is False,
                      "offline: allow_network не передан False: %s"
                      % captured[0])
            check("без сети" in win.mining_status_label.text().lower()
                  or "недоступн" in win.mining_status_label.text(),
                  "offline: статус mapится в честный текст: %r"
                  % win.mining_status_label.text()[:120])
            check(not calls, "0 сетевых подпроцессов: %s" % calls)
        finally:
            wm.sync_service.fetch_mining_data = orig_fetch
            win._settings.economy_mode = "hybrid"
            win._mining_running = False
            restore()
            win.close()


def test_hybrid_controls_spawn():
    """Контроль: в hybrid те же вызовы спавнят (моки) — гейт НЕ ломает
    не-offline пути; allow_network=True передаётся."""
    import app.window as wm
    win, app = _make_win()
    eq_spawned: list = []
    sphere_spawned: list = []
    captured: list = []
    orig_eq = wm.EquipWorker
    orig_sphere = wm.SphereCoverageWorker
    orig_fetch = wm.sync_service.fetch_mining_data
    wm.EquipWorker = _fake_worker_class(eq_spawned, "equip")
    wm.SphereCoverageWorker = _fake_worker_class(sphere_spawned, "sphere")

    def fake_fetch(*a, **kw):
        captured.append(kw)
        return {"status": "ok", "data": {"meta": {}, "sites": []},
                "detail": "мок"}

    wm.sync_service.fetch_mining_data = fake_fetch
    try:
        win._settings.economy_mode = "hybrid"
        win.eq_anchor_combo.setCurrentText("HIP 97950")
        win.ft_anchor_combo.setCurrentText("HIP 97950")
        win.mining_anchor_combo.setCurrentText("HIP 97950")
        win.sync_equipment_and_search(False)
        app.processEvents()
        check(len(eq_spawned) == 1,
              "hybrid: sync_equipment_and_search спавнит EquipWorker: %s"
              % eq_spawned)
        win._eq_running = False
        win.sync_fit_shopping_and_plan(False)
        app.processEvents()
        check(len(eq_spawned) == 2,
              "hybrid: sync_fit_shopping_and_plan спавнит EquipWorker: %s"
              % eq_spawned)
        win._eq_running = False
        win.run_mining_search(refresh=True)
        t0 = time.time()
        while win._mining_running and time.time() - t0 < 10:
            app.processEvents()
            time.sleep(0.02)
        app.processEvents()
        check(len(captured) == 1 and captured[0].get("allow_network") is True,
              "hybrid: allow_network=True не передан: %s" % captured)
        # Зонд покрытия в hybrid доступен
        res = win._start_coverage_check("HIP 97950")
        check(res is True and len(sphere_spawned) == 1,
              "hybrid: зонд покрытия запускается (res=%s, spawns=%d)"
              % (res, len(sphere_spawned)))
        win._coverage_running = False
    finally:
        wm.EquipWorker = orig_eq
        wm.SphereCoverageWorker = orig_sphere
        wm.sync_service.fetch_mining_data = orig_fetch
        win._eq_running = False
        win._mining_running = False
        win._settings.economy_mode = "hybrid"
        win.close()


def test_busy_mitigation_eq_mining():
    """busy-митигация: во время eq/mining-прогона _update_network_buttons_
    enabled НЕ разблокирует их кнопки (как region-группа)."""
    win, app = _make_win()
    try:
        win._settings.economy_mode = "hybrid"
        win._eq_running = True
        win._mining_running = True
        win._update_network_buttons_enabled()
        app.processEvents()
        check(not win.eq_sync_btn.isEnabled(),
              "busy: eq_sync_btn разблокирован во время eq-прогона")
        check(not win.eq_force_btn.isEnabled(),
              "busy: eq_force_btn разблокирован во время eq-прогона")
        check(not win.ft_sync_plan_btn.isEnabled(),
              "busy: ft_sync_plan_btn разблокирован во время eq-прогона")
        check(not win.mining_force_btn.isEnabled(),
              "busy: mining_force_btn разблокирован во время mining-прогона")
        check(win.mining_search_btn.isEnabled(),
              "busy: mining_search_btn не гасится (M5-MIN-002)")
        win._eq_running = False
        win._mining_running = False
        win._update_network_buttons_enabled()
        app.processEvents()
        check(win.eq_sync_btn.isEnabled() and win.mining_force_btn.isEnabled(),
              "после busy-сброса кнопки снова активны")
    finally:
        win._eq_running = False
        win._mining_running = False
        win._update_network_buttons_enabled()
        win.close()


def test_fetch_mining_data_allow_network():
    """sync_service.fetch_mining_data: kwarg allow_network — при False и нет
    свежего охвата честный status="offline" БЕЗ спавна; свежий охват ->
    cache_hit при любом allow_network; контроль True — спавн состоялся бы."""
    from app import cache_db, sync_service as ss
    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        spawn_calls: list = []

        class _SpawnSentinel(Exception):
            pass

        def fake_tracked(cmd, timeout_s):
            spawn_calls.append(cmd)
            raise _SpawnSentinel("спавн состоялся (мок)")

        orig_tracked = ss._run_tracked
        orig_fresh = cache_db.find_fresh_mining_scan
        orig_rings = cache_db.query_mining_rings
        ss._run_tracked = fake_tracked
        cache_db.find_fresh_mining_scan = lambda *a, **kw: None
        cache_db.query_mining_rings = lambda *a, **kw: []
        try:
            # 1) allow_network=False + нет свежего охвата -> offline, 0 спавнов
            res = ss.fetch_mining_data("HIP 97950", radius_ly=20.0,
                                       allow_network=False)
            check(res.get("status") == "offline",
                  "allow_network=False без охвата: status=%r (ожидался "
                  "offline)" % res.get("status"))
            check(bool(str(res.get("detail") or "").strip()),
                  "offline: detail честный непустой: %r" % res.get("detail"))
            check(not spawn_calls, "offline: спавн состоялся: %s" % spawn_calls)
            check(not calls, "offline: subprocess не трогался: %s" % calls)
            # 2) свежий охват -> cache_hit при allow_network=False
            cache_db.find_fresh_mining_scan = lambda *a, **kw: {
                "x": 0.0, "y": 0.0, "z": 0.0, "radius_ly": 20.0,
                "fetched_at": "2026-12-30T00:00:00Z"}
            res2 = ss.fetch_mining_data("HIP 97950", radius_ly=20.0,
                                        allow_network=False)
            check(res2.get("status") == "cache_hit",
                  "свежий охват -> cache_hit при allow_network=False: %r"
                  % res2.get("status"))
            check(not spawn_calls, "cache_hit: спавна нет: %s" % spawn_calls)
            # 3) контроль: allow_network=True + нет охвата -> спавн состоялся
            cache_db.find_fresh_mining_scan = lambda *a, **kw: None
            try:
                ss.fetch_mining_data("HIP 97950", radius_ly=20.0,
                                     allow_network=True)
            except _SpawnSentinel:
                pass
            check(len(spawn_calls) == 1,
                  "контроль: allow_network=True при пустом кэше спавнит: %d"
                  % len(spawn_calls))
        finally:
            ss._run_tracked = orig_tracked
            cache_db.find_fresh_mining_scan = orig_fresh
            cache_db.query_mining_rings = orig_rings
            restore()


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    test_network_btns_registered_and_gated()
    test_offline_internal_gates_zero_spawn()
    test_mining_cache_first_offline_allow_network()
    test_hybrid_controls_spawn()
    test_busy_mitigation_eq_mining()
    test_fetch_mining_data_allow_network()
    app.processEvents()
    print("OK test_offline_gate_buttons: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())