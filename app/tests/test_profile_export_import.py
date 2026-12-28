"""E2E экспорт/импорт профиля между ДВУМЯ временными профилями (волна д1).

Файл вердикта 03 §6.7 (тесты блока д1, пункты 1-6): два временных профиля
(ED_TRADER_USER_DATA -> временные каталоги в _scratch/night29-04-A/):
  (1) экспорт профиля A — zip существует, manifest валиден, все SHA-256
      совпадают;
  (2) целостность снимка — PRAGMA integrity_check == 'ok', число строк
      region_cache равно исходному, таблицы из манифеста присутствуют;
  (3) импорт в профиль B с ИСПОРЧЕННЫМ хешем -> отказ, профиль B не
      изменён НИ В ОДНОМ файле (SHA-256 до/после);
  (4) валидный импорт -> бэкап profile_backup_* создан и содержит исходные
      файлы B;
  (5) инъекция сбоя os.replace на втором файле -> профиль не полуобновлён;
  (6) автозапуск: мок app.autostart — 0 вызовов enable/disable.
Плюс §6.4: пакет с валидным active_route -> у получателя active_route
is None.

UI-часть (кнопки с точными подписями, моки QFileDialog, недоступность
кнопки «Импорт…» при идущем синке) — в test_app_extras.py (владелец S4,
волна UI); здесь только модульный уровень.

Запуск из корня проекта:
    python -m pytest app/tests/test_profile_export_import.py
или прямой запуск: python app/tests/test_profile_export_import.py
"""
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_BASE = Path(__file__).resolve().parents[2] / "_scratch" / "night29-04-A"
_BASE.mkdir(parents=True, exist_ok=True)
_TMP = tempfile.mkdtemp(prefix="profile_e2e_", dir=str(_BASE))
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP) / "ud_default")
_JDIR = Path(_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(_JDIR)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import cache_db, profile_transfer as pt
from app.settings import default_settings, load_settings, save_settings

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _tree_hashes(root: Path) -> dict:
    out = {}
    for p in sorted(Path(root).rglob("*")):
        if p.is_file() and not any("profile_backup_" in part
                                   for part in p.relative_to(root).parts):
            out[str(p.relative_to(root))] = _sha(p)
    return out


VALID_ROUTE = {
    "version": 1, "started_ts": "2026-12-29T10:00:00Z", "symbol": "gold",
    "buy_station": "Hoffman Installation", "buy_system": "Alpha Centauri",
    "sell_station": "Chamberlain's Rest", "sell_system": "Sol",
    "planned_t": 100, "step": 1, "status": "active",
}


def _make_profile(root: Path, *, rows: int, player_system: str,
                  active_route: dict | None = None) -> Path:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    s = default_settings()
    s.player_system = player_system
    s.ship_name = "Keelback"
    s.active_route = dict(active_route) if active_route else None
    save_settings(s, pt.settings_path(root))
    dbp = pt.local_cache_db_path(root)
    dbp.parent.mkdir(parents=True, exist_ok=True)
    con = cache_db._connect(dbp)
    cache_db._ensure_schema(con)
    for i in range(rows):
        con.execute(
            "INSERT OR REPLACE INTO region_cache (cache_key, anchor, "
            "meta_json, payload_json) VALUES (?,?,?,?)",
            ("k%d" % i, "Anchor%d" % i, "{}", '{"systems": []}'))
    con.execute(
        "INSERT OR REPLACE INTO fast_markets (system_key, station_key, "
        "system_name, station_name, fetched_at, source) "
        "VALUES ('s1','st1','Sys','St','2026-12-29T00:00:00Z','test')")
    con.commit()
    con.close()
    eco = pt.economy_dir(root)
    eco.mkdir(parents=True, exist_ok=True)
    (eco / "region_anchor_a_30.json").write_text(
        '{"meta": {"anchor": "Anchor A"}}', encoding="utf-8")
    (eco / "region_anchor_b_anchor.json").write_text(
        '{"meta": {"anchor": "Anchor B"}}', encoding="utf-8")
    return root


def _export_a(root_a: Path, name: str) -> Path:
    zp = Path(_TMP) / name
    pt.export_profile(root_a, zp)
    return zp


# ---------------------------------------------------------- (1) экспорт A

def test_1_export_profile_a():
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A", rows=12, player_system="Sol",
                               active_route=VALID_ROUTE)
        zp = _export_a(root_a, "e2e_a.zip")
        check(zp.exists(), "(1) zip экспорта существует: %s" % zp)
        check(zp.name == "e2e_a.zip", "путь задан вызывающим (диалог — волна UI)")
        with zipfile.ZipFile(zp) as zf:
            names = set(zf.namelist())
            man = json.loads(zf.read("manifest.json").decode("utf-8"))
        check(man["format_version"] == 1, "(1) manifest.format_version == 1")
        check(man["created_at"].endswith("Z"),
              "(1) created_at — ISO-8601 UTC: %s" % man["created_at"])
        check(man["cache_schema_version"] == 1,
              "(1) cache_schema_version == 1")
        check(set(man["tables"]) >= {"region_cache", "fast_markets"},
              "(1) tables: %s" % man["tables"])
        check({f["path"] for f in man["files"]} ==
              {"settings.json", "local_cache.db",
               "economy/region_anchor_a_30.json",
               "economy/region_anchor_b_anchor.json"},
              "(1) состав files по вердикту §6.2: %s"
              % [f["path"] for f in man["files"]])
        with zipfile.ZipFile(zp) as zf:
            for entry in man["files"]:
                check(hashlib.sha256(zf.read(entry["path"])).hexdigest()
                      == entry["sha256"],
                      "(1) SHA-256 совпадает: %s" % entry["path"])
                check(entry["size_bytes"] == zf.getinfo(entry["path"]).file_size,
                      "(1) size_bytes: %s" % entry["path"])
        # НЕ переносимые файлы отсутствуют (§6.2)
        check("ed.db" not in names and not any(
            n.startswith("ed.db") for n in names), "(1) ed.db НЕ в пакете")
        check(not any("market_store" in n or "sync_state" in n for n in names),
              "(1) market_store.db/sync_state.json НЕ в пакете")
        check(not any(n.startswith(".app.lock") or n.startswith("logs/")
                      for n in names), "(1) .app.lock/logs НЕ в пакете")


# ------------------------------------------------- (2) целостность снимка

def test_2_snapshot_integrity_after_import():
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A", rows=12, player_system="Sol")
        root_b = _make_profile(Path(td) / "B", rows=4, player_system="Sol")
        zp = _export_a(root_a, "e2e_b.zip")
        res = pt.import_profile(zp, root_b)
        check(res.status == "ok", "(2) импорт ok: %s" % res.error)
        dbp = pt.local_cache_db_path(root_b)
        con = sqlite3.connect(str(dbp))
        try:
            integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
            rows = con.execute(
                "SELECT COUNT(*) FROM region_cache").fetchone()[0]
            tables = {r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            con.close()
        check(integrity == "ok", "(2) PRAGMA integrity_check == ok")
        check(rows == 12, "(2) region_cache: 12 строк источника (получено %d)"
              % rows)
        with zipfile.ZipFile(zp) as zf:
            man = json.loads(zf.read("manifest.json").decode("utf-8"))
        missing = set(man["tables"]) - tables
        check(not missing, "(2) таблицы манифеста присутствуют: %s" % missing)
        # слой данных окна видит импортированные записи (§1а.1 п.4): публичный
        # запрос cache_db (послеоперационные соединения — старого хендла нет)
        data = cache_db.load_region(dbp, "k0", dbp.parent / "economy" /
                                    "no_such_file.json")
        check(data is not None,
              "(2) кэш-запрос после импорта видит импортированную запись")


# --------------------------------------- (3) битый хеш -> профиль B цел

def test_3_broken_hash_reject_profile_b_untouched():
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A", rows=8, player_system="Sol")
        root_b = _make_profile(Path(td) / "B", rows=4,
                               player_system="Other System")
        zp = _export_a(root_a, "e2e_c.zip")
        # испорченный хеш: манифест от пакета A, файл local_cache.db от B
        bad = Path(td) / "e2e_c_bad.zip"
        with zipfile.ZipFile(zp) as zin, zipfile.ZipFile(
                bad, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "local_cache.db":
                    data = pt.local_cache_db_path(root_b).read_bytes()
                zout.writestr(item.filename, data)
        before = _tree_hashes(root_b)
        try:
            pt.import_profile(bad, root_b)
            check(False, "(3) пакет с чужим хешем ДОЛЖЕН отклоняться")
        except pt.PackageError as e:
            check("SHA-256" in str(e), "(3) отказ по SHA-256: %s" % e)
        check(_tree_hashes(root_b) == before,
              "(3) профиль B не изменён НИ В ОДНОМ файле (до == после)")


# ------------------------------------------- (4) бэкап при валидном импорте

def test_4_backup_contains_original_b_files():
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A", rows=8, player_system="Sol")
        root_b = _make_profile(Path(td) / "B", rows=4,
                               player_system="Other System")
        b_files = {p.relative_to(root_b): _sha(p)
                   for p in root_b.rglob("*") if p.is_file()}
        zp = _export_a(root_a, "e2e_d.zip")
        res = pt.import_profile(zp, root_b)
        check(res.status == "ok", "(4) импорт ok")
        check(res.backup_dir is not None and res.backup_dir.exists(),
              "(4) бэкап создан: %s" % res.backup_dir)
        check(res.backup_dir.parent == root_b,
              "(4) бэкап в КОРНЕ профиля — вне заменяемых путей")
        check(res.backup_dir.name.startswith("profile_backup_"),
              "(4) имя profile_backup_<YYYYMMDD_HHMMSS>: %s"
              % res.backup_dir.name)
        for rel, sha in b_files.items():
            bfile = res.backup_dir / rel
            check(bfile.exists() and _sha(bfile) == sha,
                  "(4) бэкап содержит исходный файл B: %s" % rel)
        # позиция игрока перенесена; active_route сброшен (§6.4)
        sB, _w = load_settings(pt.settings_path(root_b))
        check(sB.player_system == "Sol",
              "(4) player_system перенесён из пакета")
        check(sB.active_route is None,
              "(4/§6.4) активный маршрут получателя сброшен в None")


def test_4b_active_route_reset_when_package_has_route():
    """§6.4 тест: импорт пакета с валидным active_route -> у получателя
    active_route is None."""
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A", rows=5, player_system="Sol",
                               active_route=VALID_ROUTE)
        root_b = _make_profile(Path(td) / "B", rows=2, player_system="Sol")
        zp = _export_a(root_a, "e2e_route.zip")
        # контрольный срез: в пакете active_route ЕСТЬ
        with zipfile.ZipFile(zp) as zf:
            sdata = json.loads(zf.read("settings.json").decode("utf-8"))
        check(sdata.get("active_route") is not None,
              "пакет содержит валидный active_route")
        res = pt.import_profile(zp, root_b)
        check(res.status == "ok", "(§6.4) импорт ok")
        sB, _w = load_settings(pt.settings_path(root_b))
        check(sB.active_route is None,
              "(§6.4) у получателя active_route is None")


# ------------------------------------------- (5) инъекция os.replace

def test_5_replace_failure_no_half_state():
    from unittest import mock
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A", rows=9, player_system="Sol")
        root_b = _make_profile(Path(td) / "B", rows=3,
                               player_system="Other System")
        zp = _export_a(root_a, "e2e_e.zip")
        before = _tree_hashes(root_b)
        real_replace = os.replace
        state = {"n": 0}

        def flaky(src, dst, *a, **kw):
            state["n"] += 1
            if state["n"] == 2:
                raise OSError("инъекция: второй os.replace")
            return real_replace(src, dst, *a, **kw)

        with mock.patch("os.replace", side_effect=flaky):
            res = pt.import_profile(zp, root_b)
        check(res.status == "failed", "(5) статус failed")
        check(_tree_hashes(root_b) == before,
              "(5) профиль НЕ полуобновлён: все файлы == предимпортные")
        check(not list(Path(root_b).rglob("*.import_tmp")),
              "(5) временных *.import_tmp не осталось")


# --------------------------------------------- (6) автозапуск НЕ трогается

def test_6_autostart_untouched():
    from unittest import mock
    import app.autostart as autostart
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A", rows=5, player_system="Sol")
        # пакет с autostart_with_windows=True (§6.5)
        s = default_settings()
        s.autostart_with_windows = True
        save_settings(s, pt.settings_path(root_a))
        root_b = _make_profile(Path(td) / "B", rows=2, player_system="Sol")
        zp = _export_a(root_a, "e2e_f.zip")
        calls = {"enable": [], "disable": []}
        with mock.patch.object(
                autostart, "enable",
                side_effect=lambda *a, **k: calls["enable"].append(a)), \
             mock.patch.object(
                autostart, "disable",
                side_effect=lambda *a, **k: calls["disable"].append(a)):
            res = pt.import_profile(zp, root_b)
        check(res.status == "ok", "(6) импорт ok")
        check(calls["enable"] == [] and calls["disable"] == [],
              "(6) 0 вызовов autostart.enable/disable: %s" % calls)
        # поле settings перенесено как данные; приведение чекбокса к
        # реальному реестру ЭТОГО ПК (autostart.is_enabled()) — волна UI
        # (window.py), в модуле profile_transfer записи в реестр НЕТ.
        sB, _w = load_settings(pt.settings_path(root_b))
        check(sB.autostart_with_windows is True,
              "(6) поле settings перенесено (приведение чекбокса — волна UI)")


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print("PASS %s" % t.__name__)
        except AssertionError as e:
            failed += 1
            print("FAIL %s: %s" % (t.__name__, e))
    print("RESULT: %s — %d проверок, %d падений" %
          ("OK" if failed == 0 else "FAIL", CHECKS, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())