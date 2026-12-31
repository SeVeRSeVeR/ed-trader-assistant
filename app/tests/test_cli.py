"""Self-check app/cli.py (пакет D, 06a §2/§3). БЕЗ сети: sync проверяется
только на уровне валидации аргументов (реальный run_sync — приёмка главного
агента, не этот файл). Запуск: `python app/tests/test_cli.py` (из корня
проекта) или через `python app/tests/run_all.py`.

Проверяется: search --json на реальных данных Sol (валидный JSON, непустой при
--max-age-h <горизонт по возрасту снапшота Sol>), табличный режим, коды
возврата (0 ok / 1 error / 2 partial),
status, валидация аргументов sync, прямой запуск `python app/cli.py`,
гигиена импортов (БЕЗ Qt/сети в cli.py).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

# Изоляция профиля (вердикт 05 §6.4 п.3, образец test_app_extras.py:33-38):
# setdefault ДО ЛЮБЫХ импортов app и до вызова main — при прямом запуске
# `python app/tests/test_cli.py` тест НЕ читает/НЕ пишет реальный профиль
# LOCALAPPDATA; setdefault сохраняет env, заданный run_all.py, а run_cli
# наследует os.environ — подпроцессы изолированы так же.
_ISOLATION_TMP = tempfile.mkdtemp(prefix="ed_test_cli_")
os.environ.setdefault("ED_TRADER_USER_DATA", _ISOLATION_TMP)
_CLI_JDIR = Path(_ISOLATION_TMP) / "empty_journal"
_CLI_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_CLI_JDIR))

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    assert cond, msg


def run_cli(*argv, expect=None, script=False):
    """Запуск CLI подпроцессом из корня проекта; expect — ожидаемый exit-код."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    if script:
        cmd = [sys.executable, str(ROOT / "app" / "cli.py"), *argv]
    else:
        cmd = [sys.executable, "-m", "app.cli", *argv]
    proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    if expect is not None:
        check(proc.returncode == expect,
              "argv=%s: ожидался exit %d, получен %d\nstdout: %s\nstderr: %s"
              % (argv, expect, proc.returncode,
                 proc.stdout[-400:], proc.stderr[-400:]))
    return proc


def sol_age_horizon_h():
    """Горизонт --max-age-h, покрывающий ФАКТИЧЕСКИЙ возраст рынка Sol.

    Time-bomb (WM-D/D-7): в тесте было зашито `--max-age-h 100`, а снапшот
    рынка в data/economy/snapshots/ лежит в репозитории и стареет. Когда его
    возраст превысил 100 ч (2027-01-01 ~01:35 UTC), фильтр возраста отсеивал
    ВСЕ строки Sol -> count=0 -> CLI возвращает 2 (partial) вместо 0, и тест
    краснел без единой правки кода. Утверждение «CLI находит контракты на
    реальных данных Sol» сохраняется дословно; меняется только то, что окно
    возраста выводится из возраста данных (+24 ч запаса), а не из константы.
    Возвращает max(100, возраст_самого_свежего_снапшота + 24).
    """
    from datetime import datetime, timezone
    from app.data_layer import DataLayer
    horizon = 100
    try:
        data = DataLayer()
        try:
            sol = next(s for s in data.get_systems() if s.name == "Sol")
            dates = [r.data_date for r in data.get_market_rows(sol.id64)
                     if r.data_date]
        finally:
            data.close()
        if dates:
            newest = max(datetime.fromisoformat(d.replace("Z", "+00:00"))
                         for d in dates)
            age_h = (datetime.now(timezone.utc) - newest).total_seconds() / 3600
            horizon = max(100, int(age_h) + 24)
    except Exception:  # noqa: BLE001 — нет данных: остаётся базовый порог
        pass
    return horizon


def expected_status_rc():
    """Независимый расчёт ожидаемого exit-кода status по sync_state.json:
    any error -> 1; elif any partial -> 2; else 0."""
    state_file = ROOT / "data" / "sync_state.json"
    if not state_file.exists():
        return 1
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
    except Exception:
        return 1
    statuses = [str(e.get("status")) for e in state.values()
                if isinstance(e, dict)]
    if not statuses:
        return 1
    if "error" in statuses:
        return 1
    if "partial" in statuses:
        return 2
    return 0


def main():
    import app.cli as cli

    # Горизонт возраста покрывает фактический возраст снапшота Sol (WM-D/D-7).
    age_h = str(sol_age_horizon_h())

    # --- 1. search --json на реальных данных Sol ---
    proc = run_cli("search", "--system", "Sol", "--max-age-h", age_h,
                   "--limit", "5", "--json", expect=0)
    payload = json.loads(proc.stdout)  # валидный JSON — иначе тут упадёт
    check(payload["count"] > 0 and payload["offers"],
          "search --json: пустой результат на данных Sol (max-age-h=%s)" % age_h)
    check(payload["system"] == "Sol", "search --json: system != Sol")
    check(payload["total"] >= payload["count"],
          "search --json: total < count")
    offer = payload["offers"][0]
    for key in ("route", "commodity", "margin", "volume_t", "profit_cr",
                "cr_per_h", "time_min", "data_age_h", "age_flag", "data_date",
                "source"):
        check(key in offer, "search --json: в offer нет поля %r" % key)
    check(isinstance(payload.get("disclaimer"), list) and payload["disclaimer"],
          "search --json: нет дисклеймера M5")
    check(any("цены в игре могут отличаться" in line
              for line in payload["disclaimer"]),
          "search --json: дисклеймер M5 не про динамичность цен")

    # --- 2. search табличный режим ---
    proc = run_cli("search", "--system", "Sol", "--max-age-h", age_h,
                   "--limit", "5", expect=0)
    check("Найдено" in proc.stdout, "search table: нет строки 'Найдено'")
    check("→" in proc.stdout, "search table: нет маршрутов '→'")
    check("CR/ч" in proc.stdout, "search table: нет колонки CR/ч")

    # --- 3. пустой результат -> exit 2 (partial) ---
    proc = run_cli("search", "--system", "Sol", "--max-age-h", age_h,
                   "--min-profit-pct", "999999", "--json", expect=2)
    check(json.loads(proc.stdout)["count"] == 0,
          "search empty: count != 0 при unreachable-фильтре")

    # --- 4. ошибки -> exit 1 ---
    run_cli("search", "--system", "ThereIsNoSuchSystem", "--json", expect=1)
    run_cli("search", "--ship", "FzzNoSuchShip", "--json", expect=1)
    run_cli("search", "--mode", "wat", expect=1)  # choices argparse -> 1

    # --- 5. режим station: с --station-id работает, без него — 1 ---
    from app.data_layer import DataLayer
    from app.settings import load_settings
    data = DataLayer()
    sol = next(s for s in data.get_systems() if s.name == "Sol")
    stations = [st for st in data.get_stations(sol.id64)
                if st.pads_large or st.pads_medium or st.pads_small]
    check(stations, "data: в Sol нет пригодных станций")
    home_id = stations[0].station_id
    data.close()
    proc = run_cli("search", "--system", "Sol", "--mode", "station",
                   "--station-id", str(home_id), "--max-age-h", age_h,
                   "--json", expect=0)
    p = json.loads(proc.stdout)
    check(p["filters"]["mode"] == "from_station",
          "station mode: маппинг 'station' -> 'from_station' не сработал")
    settings, _ = load_settings()
    if settings.player_station_id is None:
        run_cli("search", "--system", "Sol", "--mode", "station", expect=1)
    else:
        run_cli("search", "--system", "Sol", "--mode", "station",
                "--max-age-h", age_h, "--json")  # rc 0/2 — не проверяем жёстко

    # --- 6. sync: только валидация аргументов (БЕЗ сети) ---
    run_cli("sync", expect=1)                      # без модуля
    run_cli("sync", "--module", "bogus", expect=1)  # неизвестный модуль
    run_cli("sync", "--help", expect=0)
    # CR-17/U6: help --max-age-h объясняет None-семантику точно
    # (дефолт настроек теперь None — фильтр возраста выключен по умолчанию)
    proc_help = run_cli("search", "--help", expect=0)
    check("по умолчанию из настроек" in proc_help.stdout
          and "без фильтра возраста" in proc_help.stdout,
          "CR-17: help --max-age-h: «по умолчанию из настроек» + "
          "«без фильтра возраста»")
    for name in ("ships", "modules", "economy", "coords", "all"):
        check(cli.resolve_sync_module(name) == name,
              "resolve_sync_module(%r) != %r" % (name, name))
    check(cli.resolve_sync_module("bogus") is None,
          "resolve_sync_module('bogus') != None")
    check(cli.resolve_sync_module(None) is None
          and cli.resolve_sync_module("") is None,
          "resolve_sync_module(None/'') != None")

    # --- 7. status ---
    # W1-F (вердикт 04 §2.2, контракт W1-B): под изоляцией get_status() читает
    # ТОЛЬКО профильный STATE_FILE — repo-fallback рантайм-состояния убран
    # (репозиторный data/sync_state.json — не источник рантайм-состояния).
    # Посев профиля копией репозиторного sync_state.json (репозиторий —
    # только чтение) выполняется, если профильное состояние отсутствует/пусто;
    # чужие записи профиля (run_all: общий профиль) НЕ перезаписываются.
    _repo_state = ROOT / "data" / "sync_state.json"
    _profile_state = (Path(os.environ["ED_TRADER_USER_DATA"])
                      / "data" / "sync_state.json")
    if _repo_state.is_file():
        _cur = None
        if _profile_state.is_file():
            try:
                _cur = json.loads(_profile_state.read_text(encoding="utf-8"))
            except Exception:
                _cur = None
        if not (isinstance(_cur, dict) and _cur):
            _profile_state.parent.mkdir(parents=True, exist_ok=True)
            _profile_state.write_bytes(_repo_state.read_bytes())
    rc_expected = expected_status_rc()
    proc = run_cli("status", expect=rc_expected)
    check("экономика (Spansh)" in proc.stdout, "status: нет модуля экономики")
    check("Экономика: данные от" in proc.stdout, "status: нет возраста экономики")
    check("Версия данных:" in proc.stdout, "status: нет версии данных")
    check(cli.main(["status"]) == rc_expected,
          "in-process cli.main(['status']) != ожидаемого rc")
    check(cli.main(["sync"]) == 1, "in-process cli.main(['sync']) != 1")

    # --- 8. exit-коды статусов (юнит) ---
    check(cli.exit_for_status("ok") == 0
          and cli.exit_for_status("partial") == 2
          and cli.exit_for_status("error") == 1
          and cli.exit_for_status("что-то") == 1,
          "exit_for_status: маппинг не 0/2/1")

    # --- 9. прямой запуск скриптом (бутстрап sys.path) ---
    run_cli("status", expect=rc_expected, script=True)

    # --- 10. гигиена: в cli.py нет Qt и сетевых импортов ---
    src = (ROOT / "app" / "cli.py").read_text(encoding="utf-8")
    for banned in ("PySide6", "urllib", "requests", "socket"):
        check(banned not in src,
              "cli.py содержит запрещённый импорт/строку %r" % banned)

    print("OK test_cli: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as exc:
        print("FAIL test_cli: %s" % exc)
        sys.exit(1)