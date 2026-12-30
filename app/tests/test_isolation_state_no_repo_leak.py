"""Тест W1-F: рантайм-состояние sync_state НЕ просачивается из репозитория
в изолированном режиме (фикс repo-fallback в app/sync_service.py, вердикт 04
§2.1-2.2 + контракт W1-B «репозиторий только чтение»).

Проблема (найдена W1-E): get_status() через _state_candidates() добавлял
репозиторный data/sync_state.json как fallback даже при активном изоляции
(ED_TRADER_USER_DATA задан). Репозиторный sync_state содержит рантайм-записи
живого приложения (fast_economy и т.п.) — при пустом/незаписанном профильном
STATE_FILE это состояние просачивалось в изолированные UI-тесты
(предсуществующее падение test_ui_economy_modes.py::test_sync_tab_fast_row:
метка fast_economy показывала «0 станций от HIP 97950» вместо
«ещё не использовались»).

Контракт: при заданном ED_TRADER_USER_DATA (изоляция активна) ВСЕ
рантайм-чтения/записи состояния — под профилем; репозиторий — только
чтение канонических ДАТАСЕТОВ (data_read_path и т.п.), НЕ рантайм-состояния.
Без env — поведение без изменений: репозиторный STATE_FILE читается как
раньше (STATE_FILE + repo fallback совпадают в один репозиторный путь).

Части:
  (a) env задан, профильный STATE_FILE пуст/отсутствует -> get_status() == {}
      (репозиторный sync_state с рантайм-записью НЕ подхватывается;
      repo-путь отсутствует в _state_candidates()).
  (b) env задан, профильный STATE_FILE непустой -> читается профильный.
  (c) БЕЗ env (подпроцесс) -> репозиторный STATE_FILE в кандидатах и
      читается как прежде (поведение не изменено).

Запуск из корня проекта:
    PYTHONIOENCODING=utf-8 python app/tests/test_isolation_state_no_repo_leak.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# Изоляция профиля: ЖЁСТКО до импортов app.sync_service (STATE_FILE/APP_LOG
# резолвятся на уровне модуля — образец test_repo_path_isolation.py:47-55).
_ISO_TMP = tempfile.mkdtemp(prefix="w1f_state_iso_")
PROFILE = Path(_ISO_TMP) / "profile"
os.environ["ED_TRADER_USER_DATA"] = str(PROFILE)
_JDIR = Path(_ISO_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(_JDIR)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import sync_service as ss  # noqa: E402

REPO_STATE = ROOT / "data" / "sync_state.json"

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


# ---------------------------------------------------------------------- (a)

def part_a_empty_profile_no_repo_leak():
    """(a) изоляция активна, профильный STATE_FILE пуст/нет -> get_status() {}.

    Репозиторный data/sync_state.json (рантайм-записи живого приложения)
    НЕ должен просачиваться: repo-путь отсутствует в _state_candidates()."""
    check(bool(os.environ.get("ED_TRADER_USER_DATA")),
          "(a) env ED_TRADER_USER_DATA задан (изоляция активна)")
    check(PROFILE in ss.STATE_FILE.parents,
          "(a) STATE_FILE под профилем: %s" % ss.STATE_FILE)
    check(REPO_STATE.is_file(),
          "(a) репозиторный sync_state существует (источник утечки): %s"
          % REPO_STATE)

    # Страховка осмысленности пробы: репозиторный state НЕПУСТОЙ (иначе
    # (a) проходила бы тривиально).
    repo_data = json.loads(REPO_STATE.read_text(encoding="utf-8"))
    check(isinstance(repo_data, dict) and repo_data,
          "(a) репозиторный sync_state непуст (есть рантайм-записи)")

    # repo-фолбэк не должен быть кандидатом чтения в изоляции
    candidates = ss._state_candidates()
    check(all(REPO_STATE != c for c in candidates),
          "(a) репозиторный sync_state НЕ в _state_candidates(): %s"
          % [str(c) for c in candidates])

    # (a1) профильный STATE_FILE отсутствует
    if ss.STATE_FILE.exists():
        ss.STATE_FILE.unlink()
    got = ss.get_status()
    check(got == {},
          "(a1) пустой профиль (файла нет) -> get_status() == {}, получено: %s"
          % json.dumps(got, ensure_ascii=False)[:300])

    # (a2) профильный STATE_FILE существует, но пуст ({} / пустой dict)
    ss.STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    ss.STATE_FILE.write_text("{}", encoding="utf-8")
    got = ss.get_status()
    check(got == {},
          "(a2) пустой профильный STATE_FILE ({}) -> get_status() == {}, "
          "получено: %s"
          % (json.dumps(got, ensure_ascii=False)[:300],))
    ss.STATE_FILE.unlink()
    check(ss.ISOLATION_ACTIVE,
          "(a) ss.ISOLATION_ACTIVE True при заданном env")


# ---------------------------------------------------------------------- (b)

def part_b_profile_state_read():
    """(b) изоляция активна, профильный STATE_FILE непустой -> читается
    профильный (repo-фолбэк не нужен и не участвует)."""
    marker = {"fast_economy": {"mode": "quick", "anchor": "Profile-Star",
                               "within_ly": 10.0, "stations_ok": 3,
                               "status": "ok",
                               "ts": "2026-12-30T00:00:00Z",
                               "last_sync": "2026-12-30T00:00:00Z"}}
    ss.STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    ss.STATE_FILE.write_text(json.dumps(marker), encoding="utf-8")
    got = ss.get_status()
    check(got == marker,
          "(b) непустой профильный STATE_FILE читается профильный: %s"
          % json.dumps(got, ensure_ascii=False)[:300])
    ss.STATE_FILE.unlink()


# ---------------------------------------------------------------------- (c)

_CHILD_CODE = r"""
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
sys.path.insert(0, str(root))
from app import sync_service as ss
def s(p):
    return str(Path(p))
print(json.dumps({
    "ISOLATION_ACTIVE": ss.ISOLATION_ACTIVE,
    "STATE_FILE": s(ss.STATE_FILE),
    "candidates": [s(c) for c in ss._state_candidates()],
    "status_nonempty": bool(ss.get_status()),
}, ensure_ascii=False))
"""


def part_c_no_env_repo_unchanged():
    """(c) БЕЗ env — репозиторный STATE_FILE читается как прежде.

    Отдельный подпроцесс: env ED_TRADER_USER_DATA удалён ДО импорта
    sync_service (STATE_FILE резолвится на уровне модуля)."""
    proc = subprocess.run(
        [sys.executable, "-c", _CHILD_CODE, str(ROOT)],
        cwd=str(ROOT),
        env={k: v for k, v in os.environ.items()
             if k not in ("ED_TRADER_USER_DATA", "ED_JOURNAL_DIR")},
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120)
    check(proc.returncode == 0,
          "(c) подпроцесс без env rc=0 (stderr: %s)" % proc.stderr[-400:])
    got = json.loads(proc.stdout)
    check(got["ISOLATION_ACTIVE"] is False,
          "(c) ISOLATION_ACTIVE False без env: %r" % got["ISOLATION_ACTIVE"])
    check(Path(got["STATE_FILE"]) == REPO_STATE,
          "(c) STATE_FILE == репозиторный путь без env: %s" % got["STATE_FILE"])
    check(str(REPO_STATE) in got["candidates"],
          "(c) репозиторный sync_state в кандидатах без env: %s"
          % got["candidates"])
    check(got["status_nonempty"],
          "(c) get_status() читает репозиторный sync_state как прежде")


def main() -> int:
    try:
        part_a_empty_profile_no_repo_leak()
        print("OK (a): изоляция активна, пустой профиль -> get_status() {}, "
              "repo-утечки нет (%d checks)" % CHECKS)
        part_b_profile_state_read()
        print("OK (b): непустой профильный STATE_FILE читается (%d checks)"
              % CHECKS)
        part_c_no_env_repo_unchanged()
        print("OK (c): без env репозиторный STATE_FILE читается как прежде "
              "(%d checks)" % CHECKS)
    finally:
        shutil.rmtree(_ISO_TMP, ignore_errors=True)
    print("OK test_isolation_state_no_repo_leak: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())