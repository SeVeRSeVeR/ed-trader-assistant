"""Тест: пересборка ed.db в temp-каталог НЕ трогает пользовательские данные
и проектные файлы (этап 02; вердикт 01 §10.2 файл 3; уточнение H5 r2 OI-4;
регламент §9 п.6).

Запуск из корня проекта:
    python app/tests/test_rebuild_isolation.py

Механика: ED_TRADER_USER_DATA -> выделенный temp-каталог УСТАНАВЛИВАЕТСЯ ЖЁСТКО
ДО импорта build_db/sync_common (образец test_build_db_acceptance_robust.py:
29-34; жёстко, а не setdefault — под run_all общий временный каталог
принадлежит другим тестам). В temp-user-create:
  - data/local_cache.db — sqlite с таблицей-маркером;
  - data/economy/region_fake.json — валидный JSON region-кэша с systems=[];
  - data/economy/market_store.db — sqlite с таблицей-маркером.
Затем sha256+mtime всех файлов temp-каталога и копия проектного
data/sync_state.json; прогон build(skip_fetch=True) (temp-каталог БД,
sc.STATE_FILE подменён копией проектного sync_state).

Ассерты (вердикт §10.2 файл 3):
  (i)   ВСЕ файлы temp-user-каталога, существовавшие до сборки — sha256 БЕЗ
        изменений (local_cache.db, region_fake.json, market_store.db);
  (ii)  допустим ТОЛЬКО additive-добор проектных region-файлов при not exists
        (sync_common.py:56-61): новые файлы data/economy побайтово равны
        соответствующим файлам проектного data/economy;
  (iii) local_cache.db — hash неизменен БЕЗОСЛОВНО;
  (iv)  проектный data/sync_state.json — байт-в-байт равен снимку (подмена
        STATE_FILE перекрывает запись ключа ed_db полностью);
  (v)   проектный knowledge/ed.db — sha256 не изменился (сборка шла в temp).
"""
import hashlib
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
_ISO_TMP = tempfile.mkdtemp(prefix="ed_rebuild_iso_")
USER_DIR = Path(_ISO_TMP) / "user_data"
os.environ["ED_TRADER_USER_DATA"] = str(USER_DIR)
_JDIR = Path(_ISO_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(_JDIR)

ROOT = Path(__file__).resolve().parents[2]
PROJ_DB = ROOT / "knowledge" / "ed.db"
PROJ_STATE = ROOT / "data" / "sync_state.json"
PROJ_ECON = ROOT / "data" / "economy"

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _load_build_db():
    spec = importlib.util.spec_from_file_location(
        "build_db_rebuild_iso_test",
        ROOT / "tools" / "knowledge" / "build_db.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _snapshot(root_dir):
    """Относительный путь -> (sha256, mtime) по всем файлам каталога."""
    out = {}
    for p in sorted(Path(root_dir).rglob("*")):
        if p.is_file():
            out[p.relative_to(root_dir).as_posix()] = (_sha(p), p.stat().st_mtime)
    return out


def _mk_marker_db(path, table):
    con = sqlite3.connect(str(path))
    try:
        con.execute("CREATE TABLE %s (id INTEGER PRIMARY KEY, note TEXT)" % table)
        con.execute("INSERT INTO %s (note) VALUES ('marker')" % table)
        con.commit()
    finally:
        con.close()


def _run_temp_build(mod, know_dir, state_copy):
    """build(skip_fetch=True) в temp-каталог БД с подменой ВСЕХ проектных
    записей (KNOWLEDGE/DB/DB_TMP, sc.STATE_FILE, sc.log, mod._rel-fallback —
    см. test_ship_bulkheads_db.py:_run_temp_build)."""
    orig = (mod.KNOWLEDGE, mod.DB, mod.DB_TMP,
            mod.sc.STATE_FILE, mod.sc.log, mod._rel)
    mod.KNOWLEDGE = know_dir
    mod.DB = know_dir / "ed.db"
    mod.DB_TMP = know_dir / "ed.db.tmp"
    mod.sc.STATE_FILE = state_copy
    mod.sc.log = lambda *a, **k: None
    orig_rel = mod._rel

    def _safe_rel(path):
        try:
            return orig_rel(path)
        except ValueError:
            return str(path)

    mod._rel = _safe_rel
    try:
        return mod.build(skip_fetch=True)
    finally:
        (mod.KNOWLEDGE, mod.DB, mod.DB_TMP,
         mod.sc.STATE_FILE, mod.sc.log, mod._rel) = orig


def main() -> int:
    # temp-user-create: фиктивные пользовательские файлы ДО сборки.
    (USER_DIR / "data" / "economy").mkdir(parents=True, exist_ok=True)
    _mk_marker_db(USER_DIR / "data" / "local_cache.db", "local_marker")
    _mk_marker_db(USER_DIR / "data" / "economy" / "market_store.db", "market_marker")
    (USER_DIR / "data" / "economy" / "region_fake.json").write_text(
        json.dumps({"meta": {"generated_at": "2026-12-29T00:00:00Z"},
                    "systems": []}), encoding="utf-8")

    snap_before = _snapshot(USER_DIR)
    check({"data/local_cache.db", "data/economy/region_fake.json",
           "data/economy/market_store.db"} <= set(snap_before),
          "temp-user-create: три фиктивных файла созданы")
    state_before = PROJ_STATE.read_bytes()
    sha_db_before = _sha(PROJ_DB)

    mod = _load_build_db()
    with tempfile.TemporaryDirectory(prefix="ed_rebuild_iso_build_") as td:
        td = Path(td)
        state_copy = td / "sync_state.json"
        shutil.copy2(PROJ_STATE, state_copy)
        _run_temp_build(mod, td / "knowledge", state_copy)

        # (v) проектный ed.db не тронут (сборка шла в temp).
        check(_sha(PROJ_DB) == sha_db_before,
              "проекный knowledge/ed.db: sha256 изменился")
        # (iv) проектный sync_state байт-в-байт (прочие ключи и ed_db).
        check(PROJ_STATE.read_bytes() == state_before,
              "проектный data/sync_state.json: байты изменились")

        snap_after = _snapshot(USER_DIR)
        # (i) все существовавшие файлы — sha256 без изменений.
        changed = sorted(k for k, v in snap_before.items()
                         if snap_after.get(k, (None,))[0] != v[0])
        check(not changed, "user-файлы с изменившимся sha256: %s" % (changed,))
        # (iii) local_cache.db — безусловно.
        check(snap_after["data/local_cache.db"][0] == snap_before["data/local_cache.db"][0],
              "local_cache.db: hash изменился")
        # (ii) допустим ТОЛЬКО additive-добор проектных region-файлов при not
        # exists (sync_common.py:56-61): новые файлы == байты проектных.
        new_files = sorted(set(snap_after) - set(snap_before))
        allowed = {f.name for f in PROJ_ECON.glob("region_*.json")}
        if (PROJ_ECON / "market_store.db").is_file():
            allowed.add("market_store.db")
        stray = [k for k in new_files if Path(k).name not in allowed]
        check(not stray, "посторонние новые файлы в user-каталоге: %s" % (stray,))
        for k in new_files:
            proj_f = PROJ_ECON / Path(k).name
            check(_sha(USER_DIR / k) == _sha(proj_f),
                  "additive-добор %s не побайтово равен проектному %s" % (k, proj_f))

    shutil.rmtree(_ISO_TMP, ignore_errors=True)
    print("OK test_rebuild_isolation: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())