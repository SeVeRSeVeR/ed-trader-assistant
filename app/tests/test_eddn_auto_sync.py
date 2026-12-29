"""Тесты догрузки цен EDDN по расписанию (EXEC-P3, major batch 2026-12-29).

Замыкание N7: после КАЖДОЙ успешной синки региона (статус ok/partial) при
включённой настройке eddn_auto_sync окно запускает модуль eddn_prices через
существующий путь bridge.sync('eddn_prices', background=True).

Покрытие (план анализа major-p3-analysis §3е):
  1) дефолт ВЫКЛ: default_settings().eddn_auto_sync is False; старый
     settings.json без поля -> False; не-bool (JSON и прямая мутация) ->
     False + warning (не raise);
  2) включённая настройка + online + успешная синка региона (ok И partial) ->
     ровно ОДИН вызов bridge.sync('eddn_prices', background=True); 0
     подпроцессов sync_service из UI-потока (мок-счётчик);
  3) настройка выкл -> 0 вызовов;
  4) offline (economy_mode='offline') даже с включённой настройкой -> 0;
  5) статус error (auto-путь, без модалки) и cache_hit -> 0 вызовов;
  6) bridge занят (is_busy / sync вернул False) -> пропуск без очереди,
     исключение НЕ наружу;
  7) исключение самого bridge.sync НЕ роняет хвост
     _on_region_sync_finished (баллун авто-пути после триггера emitted);
  8) UI-smoke offscreen: чекбокс «Догружать цены EDDN по расписанию»
     существует, по умолчанию СНЯТ; переключение -> значение в _settings И
     в settings.json на диске (немедленное сохранение); перезагрузка ->
     состояние восстановлено (blockSignals-путь).

Приёмы: изолированный ED_TRADER_USER_DATA, QT_QPA_PLATFORM=offscreen,
duck-typed мок-bridge счётчиком, FakeDataLayer из test_ui_smoke, синтетические
результаты региона. Сети нет.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_eddn_auto_sync.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_eddn_auto_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QObject, Signal  # noqa: E402

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


class _FakeBridge(QObject):
    """Duck-typed SyncBridge: счётчик вызовов sync() + сценарии
    (busy / raise). Сигналы sync_started/sync_finished обязательны — окно
    подключает их в конструкторе. region_planner отсутствует —
    getattr-обороны окна (_push_region_planner_context)."""
    sync_started = Signal(str)
    sync_finished = Signal(object)

    def __init__(self, busy=False, raises=False):
        super().__init__()
        self.is_busy = busy
        self.raises = raises
        self.calls = []

    def sync(self, module, background=False):
        self.calls.append((module, background))
        if self.raises:
            raise RuntimeError("bridge boom")
        return not self.is_busy


class _FakeProc:
    returncode = 0
    stdout = "{}"
    stderr = ""


class _CountingSubprocess:
    """Замена модуля subprocess в sync_service: счётчик запусков (образец
    test_region_auto_sync._CountingSubprocess)."""
    TimeoutExpired = subprocess.TimeoutExpired

    def __init__(self):
        self.calls = []

    def run(self, cmd, **kw):
        self.calls.append(cmd)
        return _FakeProc()


def _region_result(status="ok", auto=True):
    """Синтетический результат RegionSyncWorker для
    _on_region_sync_finished (контракт: status/anchor/radius_ly/auto/cache)."""
    return {
        "status": status, "anchor": "Sol", "radius_ly": 20.0,
        "auto": auto, "duration_s": 1.0,
        "cache": {"meta": {"generated_at": None}, "systems": []},
    }


def _make_window(bridge=None, **overrides):
    """Offscreen MainWindow с FakeDataLayer; overrides — поля settings
    (eddn_auto_sync / economy_mode). close_to_tray=False (образец
    test_fetch_eddn.test_ui_sync_dialog_and_labels)."""
    from PySide6.QtWidgets import QApplication
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    QApplication.instance() or QApplication([])  # noqa: F841
    s = default_settings()
    s.close_to_tray = False
    for k, v in overrides.items():
        setattr(s, k, v)
    return MainWindow(FakeDataLayer(), s, bridge)


# ------------------------------------------------- 1. дефолт ВЫКЛ + валидация

def test_default_off_and_validation():
    from app.settings import _validate_values, default_settings, load_settings
    s = default_settings()
    check(s.eddn_auto_sync is False,
          "default_settings(): eddn_auto_sync по умолчанию False (выкл)")
    old = Path(_UD) / "settings_old_eddn.json"
    old.write_text(json.dumps({"player_system": "Sol",
                               "economy_mode": "hybrid"}),
                   encoding="utf-8")
    s2, _w = load_settings(old)
    check(s2.eddn_auto_sync is False,
          "старый settings.json без поля eddn_auto_sync -> False")
    bad = Path(_UD) / "settings_bad_eddn.json"
    bad.write_text(json.dumps({"player_system": "Sol",
                               "eddn_auto_sync": "yes"}),
                   encoding="utf-8")
    s3, w3 = load_settings(bad)
    check(s3.eddn_auto_sync is False
          and any("eddn_auto_sync" in w for w in w3),
          "не-bool в JSON -> False + warning (получено %r, warning'и %s)"
          % (s3.eddn_auto_sync, w3))
    s4 = default_settings()
    s4.eddn_auto_sync = "yes"   # прямая мутация в обход _coerce
    warns = []
    _validate_values(s4, warns)
    check(s4.eddn_auto_sync is False
          and any("eddn_auto_sync" in w for w in warns),
          "прямая мутация не-bool -> _validate_values: False + warning")


# ------------------------- 2. включено + online + успех региона — ровно ОДИН

def test_trigger_enabled_online_success_one_call():
    from app import sync_service as ss
    bridge = _FakeBridge()
    win = _make_window(bridge=bridge, eddn_auto_sync=True)
    try:
        orig = ss.subprocess
        fake = _CountingSubprocess()
        ss.subprocess = fake
        try:
            win._on_region_sync_finished(_region_result(status="ok"))
            check(bridge.calls == [("eddn_prices", True)],
                  "ok + включено + online: ровно ОДИН вызов "
                  "('eddn_prices', background=True) (получено %s)"
                  % bridge.calls)
            check(len(fake.calls) == 0,
                  "0 подпроцессов sync_service из UI-потока (мок bridge; "
                  "получено %d)" % len(fake.calls))
            # partial — ТОЖЕ успех для триггера (каждая успешная синка)
            bridge.calls.clear()
            win._on_region_sync_finished(_region_result(status="partial"))
            check(bridge.calls == [("eddn_prices", True)],
                  "partial + включено: ровно ОДИН вызов (получено %s)"
                  % bridge.calls)
        finally:
            ss.subprocess = orig
    finally:
        win.close()


# ------------------------------------------------------- 3. настройка выкл

def test_trigger_disabled_zero_calls():
    bridge = _FakeBridge()
    win = _make_window(bridge=bridge, eddn_auto_sync=False)
    try:
        win._on_region_sync_finished(_region_result(status="ok"))
        check(bridge.calls == [],
              "настройка выкл: 0 вызовов eddn (получено %s)" % bridge.calls)
    finally:
        win.close()


# ------------------------------------------------------------- 4. offline

def test_trigger_offline_zero_calls():
    bridge = _FakeBridge()
    win = _make_window(bridge=bridge, eddn_auto_sync=True,
                       economy_mode="offline")
    try:
        win._on_region_sync_finished(_region_result(status="ok"))
        check(bridge.calls == [],
              "offline даже с включённой настройкой: 0 вызовов "
              "(получено %s)" % bridge.calls)
    finally:
        win.close()


# ------------------------------------------- 5. error и cache_hit — не успех

def test_trigger_error_and_cache_hit_zero_calls():
    bridge = _FakeBridge()
    win = _make_window(bridge=bridge, eddn_auto_sync=True)
    try:
        emitted = []
        win.region_tray_message.connect(lambda t, m: emitted.append(t))
        # error (auto-путь: баллун + return ДО триггера; модалки нет)
        win._on_region_sync_finished(_region_result(status="error"))
        check(bridge.calls == [],
              "статус error: 0 вызовов eddn (получено %s)" % bridge.calls)
        check(len(emitted) == 1,
              "error auto: ровно 1 трей-уведомление (получено %d)"
              % len(emitted))
        # cache_hit (ручной путь) — не «успешная синка», триггер молчит
        win._on_region_sync_finished(
            _region_result(status="cache_hit", auto=False))
        check(bridge.calls == [],
              "статус cache_hit: 0 вызовов eddn (получено %s)"
              % bridge.calls)
    finally:
        win.close()


# --------------------------------------------- 6. busy — пропуск без очереди

def test_trigger_busy_skip_no_exception():
    bridge = _FakeBridge(busy=True)
    win = _make_window(bridge=bridge, eddn_auto_sync=True)
    try:
        win._on_region_sync_finished(_region_result(status="ok"))
        check(bridge.calls == [],
              "bridge.is_busy: sync НЕ вызывается, пропуск без очереди "
              "(получено %s)" % bridge.calls)
    finally:
        win.close()
    # гонка: is_busy False, но sync вернул False — исключение НЕ наружу
    bridge2 = _FakeBridge(busy=False)
    bridge2.sync = lambda module, background=False: (
        bridge2.calls.append((module, background)), False)[1]
    win2 = _make_window(bridge=bridge2, eddn_auto_sync=True)
    try:
        win2._on_region_sync_finished(_region_result(status="ok"))
        check(bridge2.calls == [("eddn_prices", True)],
              "sync вернул False: вызов состоялся, окно НЕ упало")
    finally:
        win2.close()


# ------------------- 7. исключение bridge.sync НЕ роняет хвост обработчика

def test_trigger_exception_does_not_break_tail():
    bridge = _FakeBridge(raises=True)
    win = _make_window(bridge=bridge, eddn_auto_sync=True)
    try:
        emitted = []
        win.region_tray_message.connect(lambda t, m: emitted.append(t))
        # хвост _on_region_sync_finished ПОСЛЕ триггера: баллун авто-пути.
        # Если исключение триггера наружу — хвост не выполнится.
        win._on_region_sync_finished(_region_result(status="ok"))
        check(bridge.calls == [("eddn_prices", True)],
              "вызов sync состоялся (исключение — внутри мок-bridge)")
        check(len(emitted) == 1,
              "хвост обработчика выполнен: баллун авто-пути emitted "
              "(получено %d)" % len(emitted))
    finally:
        win.close()


# ------------------------------- 8. UI-smoke: чекбокс, дефолт, сохранение

def test_ui_smoke_checkbox_default_and_persist():
    from PySide6.QtWidgets import QApplication
    from app.settings import _default_settings_path, default_settings, \
        load_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    QApplication.instance() or QApplication([])  # noqa: F841
    # ФАКТИЧЕСКИЙ путь настроек (run_all isolation: ED_TRADER_USER_DATA
    # может быть задан агрегатором). Базовое состояние — ЯВНО default
    # (дефолт ВЫКЛ): closeEvent окна silent-save'ит настройки на диск,
    # поэтому «дефолт снят» проверяем от default_settings(), а не от
    # возможного состояния общего settings.json (дефолт из файла покрывает
    # test_default_off_and_validation).
    sp = _default_settings_path()
    s = default_settings()
    s.close_to_tray = False
    check(s.eddn_auto_sync is False,
          "default_settings(): eddn_auto_sync False (выкл)")
    win1 = MainWindow(FakeDataLayer(), s, None)
    try:
        chk = getattr(win1, "set_eddn_auto_sync_chk", None)
        check(chk is not None,
              "чекбокс set_eddn_auto_sync_chk существует (вкладка "
              "«Настройки»)")
        if chk is None:
            return
        check(chk.text().startswith("Догружать цены EDDN по расписанию"),
              "подпись чекбокса: %s" % chk.text())
        check(not chk.isChecked(), "по умолчанию СНЯТ (выкл)")
        check(bool(chk.toolTip()) and "edgalaxydata" in chk.toolTip(),
              "тултип есть и называет архив-источник")
        check("25 станций" in chk.toolTip(),
              "тултип честно про лимит «до 25 станций за прогон»")
        # переключение -> НЕМЕДЛЕННОЕ сохранение в settings.json
        chk.setChecked(True)
        check(win1._settings.eddn_auto_sync is True,
              "переключение: значение в рантайм-настройках")
        check(sp.exists()
              and json.loads(sp.read_text(encoding="utf-8"))
              .get("eddn_auto_sync") is True,
              "переключение: eddn_auto_sync=true в settings.json на диске")
    finally:
        win1.close()
    # окно 2: перезагрузка — состояние восстановлено (blockSignals-путь)
    s2, _w2 = load_settings()
    check(s2.eddn_auto_sync is True,
          "перезагрузка settings.json: eddn_auto_sync True")
    win2 = MainWindow(FakeDataLayer(), s2, None)
    try:
        chk2 = getattr(win2, "set_eddn_auto_sync_chk", None)
        check(chk2 is not None and chk2.isChecked(),
              "новое окно: чекбокс ОТМЕЧЕН (восстановление из настроек)")
    finally:
        win2.close()


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    test_default_off_and_validation()
    test_trigger_enabled_online_success_one_call()
    test_trigger_disabled_zero_calls()
    test_trigger_offline_zero_calls()
    test_trigger_error_and_cache_hit_zero_calls()
    test_trigger_busy_skip_no_exception()
    test_trigger_exception_does_not_break_tail()
    test_ui_smoke_checkbox_default_and_persist()
    print("OK test_eddn_auto_sync: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())