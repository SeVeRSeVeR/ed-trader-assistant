"""Self-check тесты app/sync_service.py (без pytest; запуск из корня:
   python app/tests/test_sync_service.py [--live]

Offline-часть (по умолчанию): get_status()/economy_age_hours() на реальном
data/sync_state.json; BackgroundEconomySync.due()/run_if_due() на инъецированном
clock (без сети и подпроцессов); configure_logging на tmp-файле.

--live: ОДИН реальный запуск run_sync('ships') (подпроцесс tools/sync/fetch_ships.py,
сеть) + проверка статуса ok в sync_state.json и записи в logs/app.log.
Реальный economy-прогон в тест НЕ входит (данные проектаrefreshятся отдельно).
"""
import logging
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import sync_service
from app.sync_service import (BackgroundEconomySync, SyncResult,
                              configure_logging, economy_age_hours, get_status)

CHECKS = 0
T0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


class FakeClock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, hours):
        self.t = self.t + timedelta(hours=hours)


def test_get_status_real():
    st = get_status()
    check(isinstance(st, dict) and st, "sync_state.json прочитан, непустой")
    for key in ("ed_commons_ships", "coriolis_modules", "fdevids_csv",
                "spansh_economy", "ed_db"):
        entry = st.get(key)
        check(isinstance(entry, dict), "ключ '%s' присутствует" % key)
        check(entry.get("status") in ("ok", "partial", "error"),
              "'%s': status валиден (%r)" % (key, entry.get("status")))
        check(entry.get("last_sync"), "'%s': last_sync непустой" % key)


def test_economy_age():
    age = economy_age_hours()
    check(age is not None and age > 0, "economy_age_hours() > 0 (получено %r)" % age)
    check(economy_age_hours({}) is None, "пустой state -> None")
    check(economy_age_hours({"spansh_economy": {"data_date": "битое"}}) is None,
          "битый data_date -> None")


def test_due_injected_clock():
    # A: синк только что был -> не due
    clock = FakeClock(T0)
    bg = BackgroundEconomySync(clock=clock)
    state = {"spansh_economy": {"last_sync": T0.strftime("%Y-%m-%dT%H:%M:%SZ")}}
    check(bg.due(state) is False, "сразу после синка: due()=False")

    # B: прошло 13 ч при интервале 12 ч -> due
    clock = FakeClock(T0)
    bg = BackgroundEconomySync(clock=clock)
    state = {"spansh_economy": {
        "last_sync": (T0 - timedelta(hours=13)).strftime("%Y-%m-%dT%H:%M:%SZ")}}
    check(bg.due(state) is True, "13 ч при интервале 12 ч: due()=True")

    # C: min_interval блокирует ранний повтор фонового запуска
    bg._last_bg_run = T0  # фоновый запуск только что стартовал
    check(bg.due(state) is False, "мин. порог 6 ч: ранний повтор заблокирован")

    # D: с момента фонового запуска прошло 7 ч -> due снова
    bg._last_bg_run = T0 - timedelta(hours=7)
    check(bg.due(state) is True, "7 ч после фонового запуска: due()=True")

    # E: синка никогда не было -> due (первый фоновый запуск)
    bg = BackgroundEconomySync(clock=FakeClock(T0))
    check(bg.due({}) is True, "спansh_economy отсутствует: due()=True")

    # F: кастомные интервалы + продвижение clock (дефолт 12/6 ч — [ОЦЕНКА] из
    # economy_update_cadence §4; здесь интервалы масштабированы для скорости)
    clock = FakeClock(T0)
    bg = BackgroundEconomySync(interval_hours=1.0, min_interval_hours=0.5, clock=clock)
    state = {"spansh_economy": {"last_sync": T0.strftime("%Y-%m-%dT%H:%M:%SZ")}}
    check(bg.due(state) is False, "0 ч < 1 ч интервала: False")
    clock.advance(1.5)
    check(bg.due(state) is True, "1.5 ч >= 1 ч интервала: True")
    bg._last_bg_run = clock.t          # имитация фонового запуска в этот момент
    clock.advance(0.3)                 # T0+1.8ч: от запуска 0.3 ч < 0.5 ч порога
    check(bg.due(state) is False, "0.3 ч < 0.5 ч мин. порога: повтор заблокирован")
    clock.advance(0.2)                 # T0+2.0ч: от запуска 0.5 ч >= порога
    check(bg.due(state) is True, "0.5 ч >= 0.5 ч порога и 2 ч >= 1 ч: True")


def test_due_error_retry():
    """CR-6: неудачный синк (status=error) — повтор разрешается раньше
    полного интервала, но не чаще min_interval_hours."""
    state_error = {"spansh_economy": {
        "last_sync": T0.strftime("%Y-%m-%dT%H:%M:%SZ"), "status": "error"}}
    bg = BackgroundEconomySync(clock=FakeClock(T0))
    check(bg.due(state_error) is True,
          "CR-6: последний синк с error -> due (повтор через min_interval)")
    bg._last_bg_run = T0
    check(bg.due(state_error) is False,
          "CR-6: min_interval (6 ч) всё ещё защищает от дублей")
    clock = FakeClock(T0)
    clock.advance(7)
    bg2 = BackgroundEconomySync(clock=clock)
    bg2._last_bg_run = T0
    check(bg2.due(state_error) is True,
          "CR-6: после min_interval — повтор разрешён")
    # контроль: status=ok и свежий last_sync -> не due (прежее поведение)
    bg3 = BackgroundEconomySync(clock=FakeClock(T0))
    state_ok = {"spansh_economy": {
        "last_sync": T0.strftime("%Y-%m-%dT%H:%M:%SZ"), "status": "ok"}}
    check(bg3.due(state_ok) is False, "CR-6 контроль: ok + свежий синк -> не due")


def test_note_launch_base():
    """CR-11: note_launch() определён в БАЗОВОМ BackgroundEconomySync."""
    bg = BackgroundEconomySync(clock=FakeClock(T0))
    check(hasattr(bg, "note_launch"), "CR-11: note_launch() есть в базе")
    bg.note_launch()
    check(bg._last_bg_run == T0, "CR-11: note_launch() фиксирует момент запуска")


def test_naive_timestamps():
    """CR-10: naive-метка (без Z) считается UTC — без TypeError."""
    dt = sync_service._parse_iso("2026-12-27T12:00:00")
    check(dt is not None and dt.tzinfo is not None,
          "CR-10: _parse_iso naive -> tz-aware UTC")
    age = economy_age_hours({"spansh_economy": {"data_date": "2026-12-26T11:00:00"}})
    check(age is not None, "CR-10: economy_age_hours на naive data_date не падает")


def test_module_all_status_and_rebuild():
    """CR-2: 'all' не пересобирает БД второй раз; статус 'all' — агрегат
    статусов модулей (худший), а не rc подпроцесса."""
    orig = (sync_service._run_subprocess, sync_service._run_build,
            sync_service.get_status)
    try:
        sync_service._run_subprocess = lambda script, timeout_s: (1, "ok", "")
        build_calls = []
        sync_service._run_build = lambda timeout_s: (
            build_calls.append(timeout_s), (0, "", ""))[1]
        state = {"ed_commons_ships": {"status": "ok"},
                 "coriolis_modules": {"status": "error"},
                 "spansh_economy": {"status": "ok"}}
        sync_service.get_status = lambda: state
        res = sync_service.run_sync("all")
        check(res.status == "error",
              "CR-2: 'all' = худший статус модулей (error при ok+error), не rc")
        check(not build_calls, "CR-2: 'all' НЕ вызывает rebuild_db повторно")
        # 'economy' при ok — пересборка ровно один раз
        sync_service.get_status = lambda: {"spansh_economy": {"status": "ok"}}
        res = sync_service.run_sync("economy")
        check(len(build_calls) == 1, "CR-2: 'economy' -> rebuild_db ровно 1 раз")
        check(res.status == "ok", "CR-2: 'economy' ok")
        # агрегат: partial + ok -> partial; все ok -> ok
        sync_service.get_status = lambda: {
            "ed_commons_ships": {"status": "partial"},
            "spansh_economy": {"status": "ok"}}
        check(sync_service._status_from_state("all", sync_service.get_status(),
                                              0) == "partial",
              "CR-2: агрегат partial+ok -> partial")
    finally:
        (sync_service._run_subprocess, sync_service._run_build,
         sync_service.get_status) = orig


def test_rebuild_protocol_cr1():
    """CR-1: с фейковым build-колбэком — до/после пересборки соединение
    пересоздано и кэш пуст; при ошибке пересборки приложение работает
    на старой БД."""
    from app.data_layer import DataLayer
    dl = DataLayer()
    ships_before = dl.get_ships()          # прогрев кэша
    check(dl._cache, "кэш прогрет до теста")
    orig = (sync_service._run_subprocess, sync_service._run_build,
            sync_service.get_status)
    try:
        sync_service._run_subprocess = lambda script, timeout_s: (0, "", "")
        sync_service.get_status = lambda: {"spansh_economy": {"status": "ok"}}
        seen = {}

        def fake_build_ok(timeout_s):
            # в момент сборки соединение освобождено, кэш пуст
            seen["conn_during_build"] = dl._conn
            seen["cache_during_build"] = dict(dl._cache)
            return (0, "ok", "")

        sync_service._run_build = fake_build_ok
        res = sync_service.run_sync("economy", data_layer=dl)
        check(res.status == "ok", "CR-1: economy ok при успешной сборке")
        check(seen["conn_during_build"] is None,
              "CR-1: во время пересборки соединение закрыто (release)")
        check(seen["cache_during_build"] == {},
              "CR-1: во время пересборки кэш пуст")
        check(dl._conn is not None, "CR-1: после пересборки соединение пересоздано")
        check(dl._cache == {}, "CR-1: после пересборки кэш пуст")
        check(dl.get_ships() == ships_before,
              "CR-1: следующие запросы видят данные (старую БД до пересборки)")
        # ошибка пересборки -> приложение продолжает работать на старой БД
        def fake_build_fail(timeout_s):
            return (1, "", "сборка упала")

        sync_service._run_build = fake_build_fail
        res = sync_service.run_sync("economy", data_layer=dl)
        # статус результата — статус модуля economy (ok); сбой пересборки
        # виден в detail-маркере rebuild_db (run_sync его добавляет)
        check("[rebuild_db error" in res.detail,
              "CR-1: сбой пересборки добавлен в detail, получено: %r"
              % res.detail[-200:])
        check(dl._conn is not None and dl.get_ships() == ships_before,
              "CR-1: при ошибке пересборки приложение работает на старой БД")
        # data_layer=None — прежний путь (CLI), без падений
        res = sync_service.run_sync("economy")
        check("[rebuild_db error" in res.detail,
              "CR-1: data_layer=None не мешает статусу и маркеру rebuild_db")
    finally:
        (sync_service._run_subprocess, sync_service._run_build,
         sync_service.get_status) = orig
    dl.close()


def test_run_if_due_offline():
    # due()=False -> run_if_due() возвращает None БЕЗ подпроцесса (safe offline)
    clock = FakeClock(T0)
    bg = BackgroundEconomySync(clock=clock)
    orig_get = sync_service.get_status
    sync_service.get_status = lambda: {
        "spansh_economy": {"last_sync": T0.strftime("%Y-%m-%dT%H:%M:%SZ")}}
    try:
        check(bg.run_if_due() is None, "не due -> None, подпроцесс не запущен")
    finally:
        sync_service.get_status = orig_get


def test_configure_logging(tmp_log):
    configure_logging(tmp_log)
    logging.getLogger("app.test").info("проверка tmp-лога")
    text = tmp_log.read_text(encoding="utf-8")
    check("проверка tmp-лога" in text, "configure_logging: строка попала в файл")
    check("T" in text and "[INFO]" in text, "формат ISO [LEVEL] [модуль] сообщение")


def _close_app_logger():
    """Закрыть handlers логгера 'app' — иначе Windows не удалит tmp-файл лога."""
    logger = logging.getLogger("app")
    for h in logger.handlers:
        h.close()
    logger.handlers.clear()
    sync_service._log_configured = False


def live_ships():
    """ОДИН реальный run_sync('ships'): сеть, подпроцесс, logs/app.log."""
    configure_logging(None)  # на реальный logs/app.log (после _close_app_logger в main)
    st_before = get_status().get("ed_commons_ships", {}).get("last_sync")
    t0 = time.monotonic()
    res = sync_service.run_sync("ships")
    print("live: run_sync('ships') rc=%d status=%s duration=%.1fs"
          % (res.rc, res.status, res.duration_s))
    check(res.rc == 0, "ships: rc == 0")
    check(res.status == "ok", "ships: status ok (из sync_state.json)")
    st_after = get_status().get("ed_commons_ships", {}).get("last_sync")
    check(st_after != st_before, "ed_commons_ships.last_sync обновлён (%s -> %s)"
          % (st_before, st_after))
    log_text = sync_service.APP_LOG.read_text(encoding="utf-8")
    recent = log_text[-8000:]
    check("ships" in recent, "logs/app.log: запись про ships есть")
    check(time.monotonic() - t0 < sync_service.DEFAULT_TIMEOUT_S, "в пределах таймаута")


def test_sync_bridge_worker():
    """Регресс NameError (QThreadPool): SyncBridge.sync должен реально запускать
    воркер в пуле потоков (run_sync вызывается), а не падать на старте."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from app.main import SyncBridge
    calls = []
    orig = sync_service.run_sync

    def fake_run_sync(module, data_layer=None):
        calls.append(module)
        return SyncResult(module=module, rc=0, status="ok",
                          detail="fake", duration_s=0.0)

    sync_service.run_sync = fake_run_sync
    try:
        app = QApplication.instance() or QApplication([])
        bridge = SyncBridge()
        check(bridge.sync("ships") is True, "SyncBridge.sync вернул True")
        t0 = time.time()
        while bridge.is_busy and time.time() - t0 < 10:
            app.processEvents()
            time.sleep(0.02)
        check(calls == ["ships"], "воркер вызвал run_sync('ships'): %s" % calls)
        check(not bridge.is_busy, "после завершения bridge не busy")
    finally:
        sync_service.run_sync = orig


def main():
    live = "--live" in sys.argv[1:]
    with tempfile.TemporaryDirectory() as td:
        test_configure_logging(Path(td) / "app_test.log")
        _close_app_logger()
    test_get_status_real()
    test_economy_age()
    test_due_injected_clock()
    test_due_error_retry()
    test_note_launch_base()
    test_naive_timestamps()
    test_module_all_status_and_rebuild()
    test_rebuild_protocol_cr1()
    test_run_if_due_offline()
    test_sync_bridge_worker()
    if live:
        live_ships()
    else:
        print("(--live не задан: реальный run_sync('ships') пропущен)")
    print("OK test_sync_service: %d checks%s" % (CHECKS, " (LIVE)" if live else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())