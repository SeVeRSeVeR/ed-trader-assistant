"""Тест изоляции репозиторных путей (вердикт 04 W1-B, инцидент STATE [35]).

Контракт (карточка W1-B вердикта 04, дословно D3 §2.2): «ED_TRADER_USER_DATA
задан -> ВСЕ рантайм-записи (выходы rebuild/sync, sync_state.json, логи,
snapshots) — под профилем; репозиторий только чтение. Env не задан
(продакшн/дистрибутив) — поведение без изменений». Дatasets-источники
(coriolis/fdevids/ed_commons) остаются чтением из репозитория; дефолты
DataLayer — «сначала профиль, репозиторий-fallback».

Части (последовательно; P2 пускает build_db — НЕ в параллельной волне):
  P1 (константы): подпроцесс с env — импорты sync_common/build_db/
     sync_service -> STATE_FILE/DB/LOG_FILE/LOCK_FILE под профилем; ROOT
     остаётся репозиторием (пути скриптов). Красный до: проба
     consilium-d3/results/probe_paths.json уже зафиксировала репозиторный
     резолв (STATE_FILE_under_profile=False, DB_under_profile=False).
  P2 (поведение): env задан (свежий профиль); снимки sha256+mtime репозиторных
     knowledge/ed.db, data/sync_state.json, logs/sync.log; запуск
     `python tools/knowledge/build_db.py --skip-fetch` подпроцессом с env
     (сеть не нужна); assert rc=0, <профиль>/knowledge/ed.db создан
     (ships=49), профильный sync_state (ed_db ok) и лог со строкой
     «Изоляция профиля активна»; репозиторные файлы НЕ изменились.
  P3 (data_layer): env задан; профильного ed.db нет -> читается репозиторный
     канон; профильный ed.db присутствует -> читается профильный.

Запуск из корня проекта:
    python app/tests/test_repo_path_isolation.py
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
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

# Изоляция профиля: ЖЁСТКО до импортов app/sync_common (образец
# test_rebuild_isolation.py:46-51 — под run_all общий временный каталог
# принадлежит другим тестам).
_ISO_TMP = tempfile.mkdtemp(prefix="w1b_repo_iso_")
PROFILE = Path(_ISO_TMP) / "profile"
os.environ["ED_TRADER_USER_DATA"] = str(PROFILE)
_JDIR = Path(_ISO_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(_JDIR)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REPO_DB = ROOT / "knowledge" / "ed.db"
REPO_STATE = ROOT / "data" / "sync_state.json"
REPO_SYNC_LOG = ROOT / "logs" / "sync.log"

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _under_profile(p) -> bool:
    return PROFILE in Path(p).parents


# ---------------------------------------------------------------------- P1

_CHILD_CODE = r"""
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
sys.path.insert(0, str(root / "tools" / "sync"))
sys.path.insert(0, str(root / "tools" / "knowledge"))
sys.path.insert(0, str(root))
import sync_common as sc
import build_db as bd
from app import sync_service as ss
def s(p):
    return str(Path(p))
print(json.dumps({
    "sc_ROOT": s(sc.ROOT), "sc_DATA": s(sc.DATA), "sc_LOGS": s(sc.LOGS),
    "sc_STATE_FILE": s(sc.STATE_FILE), "sc_LOG_FILE": s(sc.LOG_FILE),
    "bd_ROOT": s(bd.ROOT), "bd_KNOWLEDGE": s(bd.KNOWLEDGE),
    "bd_DB": s(bd.DB), "bd_DB_TMP": s(bd.DB_TMP),
    "bd_LOCK_FILE": s(bd.LOCK_FILE), "bd_SNAPSHOTS": s(bd.SNAPSHOTS),
    "ss_ROOT": s(ss.ROOT), "ss_STATE_FILE": s(ss.STATE_FILE),
    "ss_APP_LOG": s(ss.APP_LOG), "ss_SYNC_DIR": s(ss.SYNC_DIR),
    "ss_BUILD_DB": s(ss.BUILD_DB),
}, ensure_ascii=False))
"""


def part1_constants():
    """P1: константы sync_common/build_db/sync_service под профилем при env."""
    proc = subprocess.run(
        [sys.executable, "-c", _CHILD_CODE, str(ROOT)],
        cwd=str(ROOT), env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120)
    check(proc.returncode == 0,
          "P1: подпроцесс импорта rc=0 (stderr: %s)" % proc.stderr[-400:])
    got = json.loads(proc.stdout)
    # рантайм-записи — под профилем
    for key in ("sc_DATA", "sc_LOGS", "sc_STATE_FILE", "sc_LOG_FILE",
                "bd_KNOWLEDGE", "bd_DB", "bd_DB_TMP", "bd_LOCK_FILE",
                "bd_SNAPSHOTS", "ss_STATE_FILE", "ss_APP_LOG"):
        check(_under_profile(got[key]),
              "P1: %s под профилем: %s (профиль %s)"
              % (key, got[key], PROFILE))
    # источники (ROOT/скрипты) — остаются репозиторием
    check(Path(got["sc_ROOT"]) == ROOT, "P1: sc.ROOT == репозиторий")
    check(Path(got["bd_ROOT"]) == ROOT, "P1: bd.ROOT == репозиторий")
    check(Path(got["ss_ROOT"]) == ROOT, "P1: ss.ROOT == репозиторий (пути скриптов)")
    check(ROOT in Path(got["ss_SYNC_DIR"]).parents, "P1: ss.SYNC_DIR в репозитории")
    check(ROOT in Path(got["ss_BUILD_DB"]).parents, "P1: ss.BUILD_DB в репозитории")


# ---------------------------------------------------------------------- P2

def part2_build_isolated():
    """P2: build_db --skip-fetch под env пишет в профиль; репозиторий цел."""
    repo_files = (REPO_DB, REPO_STATE, REPO_SYNC_LOG)
    before = {}
    for p in repo_files:
        check(p.is_file(), "P2: репозиторный файл существует: %s" % p)
        before[p] = (_sha(p), p.stat().st_mtime)

    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "knowledge" / "build_db.py"),
         "--skip-fetch"],
        cwd=str(ROOT), env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=600)
    check(proc.returncode == 0,
          "P2: build_db --skip-fetch под env: rc=0 (stderr: %s)"
          % proc.stderr[-800:])

    profile_db = PROFILE / "knowledge" / "ed.db"
    check(profile_db.is_file(),
          "P2: <профиль>/knowledge/ed.db создан: %s" % profile_db)
    if profile_db.is_file():
        con = sqlite3.connect(profile_db.resolve().as_uri() + "?mode=ro",
                              uri=True)
        try:
            n_ships = con.execute("SELECT COUNT(*) FROM ships").fetchone()[0]
        finally:
            con.close()
        check(n_ships == 49,
              "P2: профильный ed.db валиден (ships=49, получено %d)" % n_ships)

    profile_state = PROFILE / "data" / "sync_state.json"
    check(profile_state.is_file(),
          "P2: <профиль>/data/sync_state.json создан (марки — в профиль)")
    if profile_state.is_file():
        state = json.loads(profile_state.read_text(encoding="utf-8"))
        check(state.get("ed_db", {}).get("status") == "ok",
              "P2: профильный sync_state: ed_db ok (получено %r)"
              % state.get("ed_db", {}).get("status"))

    profile_log = PROFILE / "logs" / "sync.log"
    check(profile_log.is_file(),
          "P2: <профиль>/logs/sync.log создан (логи — в профиль)")
    if profile_log.is_file():
        log_text = profile_log.read_text(encoding="utf-8")
        check("Изоляция профиля активна" in log_text,
              "P2: строка «Изоляция профиля активна» в профильном логе")

    for p, (sha0, mtime0) in before.items():
        check(p.is_file(), "P2: репозиторный файл на месте после сборки: %s" % p)
        check(_sha(p) == sha0 and p.stat().st_mtime == mtime0,
              "P2: репозиторный файл ИЗМЕНИЛСЯ после сборки под env: %s" % p)


# ---------------------------------------------------------------------- P3

def part3_data_layer():
    """P3: дефолты DataLayer — «сначала профиль, репозиторий-fallback»."""
    from app import data_layer as dl

    fresh = tempfile.mkdtemp(prefix="w1b_p3_")
    old_env = os.environ.get("ED_TRADER_USER_DATA")
    try:
        os.environ["ED_TRADER_USER_DATA"] = fresh
        # (a) профильного ed.db нет -> репозиторный канон.
        layer = dl.DataLayer()
        check(layer.db_path == REPO_DB,
              "P3: без профильного ed.db дефолт db_path == репозиторный канон: %s"
              % layer.db_path)
        check(layer.state_path == REPO_STATE,
              "P3: без профильного state дефолт state_path == репозиторный: %s"
              % layer.state_path)
        con = sqlite3.connect(REPO_DB.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            n_repo = con.execute("SELECT COUNT(*) FROM ships").fetchone()[0]
        finally:
            con.close()
        check(n_repo == 49, "P3: репозиторный канон читается (ships=49)")

        # (b) профильный ed.db есть -> читается профильный.
        (Path(fresh) / "knowledge").mkdir(parents=True, exist_ok=True)
        profile_copy = Path(fresh) / "knowledge" / "ed.db"
        shutil.copy2(REPO_DB, profile_copy)
        layer2 = dl.DataLayer()
        check(layer2.db_path == profile_copy,
              "P3: с профильным ed.db дефолт db_path == профильный: %s"
              % layer2.db_path)
        check(layer2.state_path == REPO_STATE,
              "P3: профильного state нет -> state_path репозиторный: %s"
              % layer2.state_path)
        n_profile = con_rows(profile_copy)
        check(n_profile == 49, "P3: профильный ed.db читается (ships=49)")

        # (c) явный db_path по-прежнему приоритетнее дефолтов.
        layer3 = dl.DataLayer(db_path=REPO_DB)
        check(layer3.db_path == REPO_DB,
              "P3: явный db_path приоритетнее дефолта")
    finally:
        if old_env is not None:
            os.environ["ED_TRADER_USER_DATA"] = old_env
        else:
            os.environ.pop("ED_TRADER_USER_DATA", None)
        shutil.rmtree(fresh, ignore_errors=True)


def con_rows(path):
    con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        return con.execute("SELECT COUNT(*) FROM ships").fetchone()[0]
    finally:
        con.close()


def main() -> int:
    try:
        part1_constants()
        print("OK P1: константы под профилем (%d checks)" % CHECKS)
        part2_build_isolated()
        print("OK P2: сборка под env — профиль записан, репозиторий цел "
              "(%d checks)" % CHECKS)
        part3_data_layer()
        print("OK P3: data_layer профиль-first + repo-fallback")
    finally:
        shutil.rmtree(_ISO_TMP, ignore_errors=True)
    print("OK test_repo_path_isolation: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())