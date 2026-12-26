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
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import sync_service
from app.sync_service import (BackgroundEconomySync, configure_logging,
                              economy_age_hours, get_status)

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


def main():
    live = "--live" in sys.argv[1:]
    with tempfile.TemporaryDirectory() as td:
        test_configure_logging(Path(td) / "app_test.log")
        _close_app_logger()
    test_get_status_real()
    test_economy_age()
    test_due_injected_clock()
    test_run_if_due_offline()
    if live:
        live_ships()
    else:
        print("(--live не задан: реальный run_sync('ships') пропущен)")
    print("OK test_sync_service: %d checks%s" % (CHECKS, " (LIVE)" if live else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())