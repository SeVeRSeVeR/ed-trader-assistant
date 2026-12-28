"""Тесты модуля app/profile_transfer.py и CACHE_SCHEMA_VERSION (волна д1).

Вердикт 03 §6.2-6.5, §6.7 (тесты CACHE_SCHEMA_VERSION (а)-(г)), инструкция
этапа 04 §1а.1. Покрывает:
  - cache_db: CACHE_SCHEMA_VERSION == 1; user_version==1 после первого
    открытия; user_version=5 -> log.warning и НЕ понижена; user_version=0
    -> 1 при первом открытии;
  - экспорт: ZIP-структура, manifest.json (дословный состав полей), SHA-256,
    снимок local_cache.db через Backup API (проверка на живой WAL-БД с
    открытым соединением-писателем);
  - проверка пакета: битый хеш -> отказ; format_version=2 -> отказ;
    cache_schema_version отсутствует -> отказ; версия пакета 2 -> отказ;
    версия 0 -> разрешён; integrity_check != ok -> отказ; zip-slip путь ->
    отказ; НЕ-словарный settings.json -> отказ;
  - импорт: отмена через confirm -> профиль не тронут; валидный импорт ->
    бэкап profile_backup_* содержит исходные файлы; инъекция сбоя os.replace
    на ВТОРОМ вызове -> профиль ЦЕЛИКОМ старый (никогда половина);
    active_route сбрасывается в None;
  - ЖЕЛЕЗНОЕ правило §6.5: 0 вызовов autostart.enable/disable (мок), в
    исходнике profile_transfer нет winreg/autostart/сети.

Запуск из корня проекта:
    python -m pytest app/tests/test_profile_transfer.py
или прямой запуск: python app/tests/test_profile_transfer.py
"""
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_BASE = Path(__file__).resolve().parents[2] / "_scratch" / "night29-04-A"
_BASE.mkdir(parents=True, exist_ok=True)
_TMP = tempfile.mkdtemp(prefix="profile_transfer_", dir=str(_BASE))
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP) / "ud_default")
_JDIR = Path(_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(_JDIR)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import cache_db, profile_transfer as pt
from app.settings import default_settings, save_settings

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _profile_tree_hashes(root: Path) -> dict:
    """SHA-256 всех файлов профиля (кроме папок profile_backup_*) — до/после."""
    out = {}
    for p in sorted(Path(root).rglob("*")):
        if p.is_file() and not any(
                "profile_backup_" in part
                for part in p.relative_to(root).parts):
            out[str(p.relative_to(root))] = _sha(p)
    return out


def _make_profile(root: Path, *, rows: int = 7, with_settings: bool = True,
                  settings_over: dict | None = None) -> Path:
    """Тестовый профиль: settings.json + local_cache.db (WAL, N строк) +
    region JSON."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    if with_settings:
        s = default_settings()
        s.player_system = "Test System"
        for k, v in (settings_over or {}).items():
            setattr(s, k, v)
        save_settings(s, pt.settings_path(root))
    dbp = pt.local_cache_db_path(root)
    dbp.parent.mkdir(parents=True, exist_ok=True)
    con = cache_db._connect(dbp)
    cache_db._ensure_schema(con)
    for i in range(rows):
        con.execute(
            "INSERT OR REPLACE INTO region_cache (cache_key, meta_json, "
            "payload_json) VALUES (?,?,?)", ("k%d" % i, "{}", "{}"))
    con.commit()
    con.close()
    eco = pt.economy_dir(root)
    eco.mkdir(parents=True, exist_ok=True)
    (eco / "region_test_30.json").write_text(
        '{"meta": {"anchor": "Test"}}', encoding="utf-8")
    return root


def _export(root: Path, name: str = "pkg.zip") -> Path:
    zp = Path(_TMP) / name
    pt.export_profile(root, zp)
    return zp


# ------------------------------------------------- CACHE_SCHEMA_VERSION (а-г)

def test_cache_schema_version_constant():
    check(cache_db.CACHE_SCHEMA_VERSION == 1,
          "CACHE_SCHEMA_VERSION == 1 (константа в cache_db.py)")


def test_schema_version_raised_on_first_open():
    """(а) user_version==1 после первого открытия; (г) версия 0 -> 1."""
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        dbp = Path(td) / "old.db"
        con = sqlite3.connect(dbp)
        con.execute("CREATE TABLE t(a)")
        con.commit()
        check(int(con.execute("PRAGMA user_version").fetchone()[0]) == 0,
              "исходная БД: user_version=0")
        con.close()
        con = cache_db._connect(dbp)
        cache_db._ensure_schema(con)
        uv = int(con.execute("PRAGMA user_version").fetchone()[0])
        con.close()
        check(uv == 1, "user_version=0 -> 1 при первом открытии")


def test_schema_version_newer_not_lowered():
    """(б) user_version=5 -> log.warning, НЕ понижена."""
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        dbp = Path(td) / "future.db"
        con = sqlite3.connect(dbp)
        con.execute("CREATE TABLE t(a)")
        con.execute("PRAGMA user_version = 5")
        con.commit()
        con.close()
        records = []

        class _Handler(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        lg = logging.getLogger("cache_db")
        h = _Handler()
        lg.addHandler(h)
        try:
            con = cache_db._connect(dbp)
            cache_db._ensure_schema(con)
            uv = int(con.execute("PRAGMA user_version").fetchone()[0])
            con.close()
        finally:
            lg.removeHandler(h)
        check(uv == 5, "user_version=5 НЕ понижена (получено %d)" % uv)
        check(any("более новой версии" in m for m in records),
              "log.warning «более новой версии» выведен: %s" % records)


# ------------------------------------------------------------------- экспорт

def test_export_structure_and_hashes():
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root = _make_profile(Path(td) / "A")
        zp = _export(root, "export_struct.zip")
        check(zp.exists() and zipfile.is_zipfile(zp), "zip создан и валиден")
        with zipfile.ZipFile(zp) as zf:
            names = set(zf.namelist())
            check("manifest.json" in names, "manifest.json в архиве")
            check("settings.json" in names, "settings.json в архиве")
            check("local_cache.db" in names, "local_cache.db в архиве")
            check("economy/region_test_30.json" in names,
                  "economy/region_*.json в архиве")
            man = json.loads(zf.read("manifest.json").decode("utf-8"))
        check(man["format_version"] == 1, "manifest format_version == 1")
        check(man["app_version"], "manifest app_version непустой")
        check(man["created_at"].endswith("Z"),
              "manifest created_at — ISO-8601 UTC: %s" % man["created_at"])
        check(man["cache_schema_version"] == 1,
              "manifest cache_schema_version == 1 (снимок user_version)")
        check("region_cache" in man["tables"],
              "manifest tables содержит region_cache: %s" % man["tables"])
        for entry in man["files"]:
            check(pt._check_rel_path(entry["path"]),
                  "путь манифеста безопасен: %s" % entry["path"])
            check(hashlib.sha256(
                zipfile.ZipFile(zp).read(entry["path"])).hexdigest()
                  == entry["sha256"],
                "SHA-256 совпадает: %s" % entry["path"])
            check(entry["size_bytes"] ==
                  zipfile.ZipFile(zp).getinfo(entry["path"]).file_size,
                  "size_bytes совпадает: %s" % entry["path"])


def test_export_default_filename():
    from datetime import datetime
    name = pt.default_export_filename(datetime(2026, 12, 29, 12, 34, 56))
    check(name == "EDTraderExport_20261229_123456.zip",
          "имя пакета EDTraderExport_<YYYYMMDD_HHMMSS>.zip: %s" % name)


def test_export_backup_api_wal_snapshot():
    """Снимок через Backup API живёт даже при открытом соединении-писателе
    (бинарное копирование открытого WAL-файла дало бы битую копию)."""
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root = _make_profile(Path(td) / "A", rows=500)
        dbp = pt.local_cache_db_path(root)
        writer = sqlite3.connect(dbp)          # писатель держит WAL открытым
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("INSERT INTO region_cache (cache_key, meta_json, "
                       "payload_json) VALUES ('k999','{}','{}')")
        writer.commit()                        # данные в -wal, не в main
        zp = Path(td) / "wal.zip"
        pt.export_profile(root, zp)
        with zipfile.ZipFile(zp) as zf:
            snap = Path(td) / "snap.db"
            snap.write_bytes(zf.read("local_cache.db"))
        con = sqlite3.connect(snap)
        integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
        rows = con.execute("SELECT COUNT(*) FROM region_cache").fetchone()[0]
        con.close()
        writer.close()
        check(integrity == "ok", "integrity_check снимка == ok: %s" % integrity)
        check(rows == 501,
              "снимок содержит строки и из WAL (501, получено %d)" % rows)


# ------------------------------------------------------- проверка пакета

def _corrupt_zip(zp: Path, out: Path, member: str, transform) -> Path:
    """Копия zip с подменённым хешем файла member в манифесте."""
    with zipfile.ZipFile(zp) as zf:
        items = {n: zf.read(n) for n in zf.namelist()}
    man = json.loads(items["manifest.json"].decode("utf-8"))
    for entry in man["files"]:
        if entry["path"] == member:
            entry["sha256"] = transform(entry["sha256"])
    items["manifest.json"] = json.dumps(man, ensure_ascii=False).encode("utf-8")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for n, data in items.items():
            zout.writestr(n, data)
    return out


def test_reject_broken_hash_profile_untouched():
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A")
        root_b = _make_profile(Path(td) / "B", rows=3)
        zp = _export(root_a, "hash.zip")
        bad = _corrupt_zip(zp, Path(td) / "bad.zip", "settings.json",
                           lambda h: "0" * 64)
        before = _profile_tree_hashes(root_b)
        try:
            pt.import_profile(bad, root_b)
            check(False, "битый хеш ДОЛЖЕН отклоняться")
        except pt.PackageError as e:
            check("SHA-256" in str(e), "сообщение об отказе: %s" % e)
        after = _profile_tree_hashes(root_b)
        check(before == after,
              "профиль B не изменён НИ В ОДНОМ файле после отказа")
        check(not list(Path(root_b).glob("profile_backup_*")),
              "бэкап при отказе НЕ создаётся (замена не начиналась)")


def test_reject_format_version_2():
    """(в) пакет версии 2 -> отказ; версия 0 -> разрешён."""
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A")
        zp = _export(root_a, "fv.zip")
        out = Path(td) / "fv2.zip"
        with zipfile.ZipFile(zp) as zf:
            items = {n: zf.read(n) for n in zf.namelist()}
        man = json.loads(items["manifest.json"].decode("utf-8"))
        man["format_version"] = 2
        items["manifest.json"] = json.dumps(man).encode("utf-8")
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            for n, data in items.items():
                zout.writestr(n, data)
        try:
            pt.validate_package(out)
            check(False, "format_version=2 ДОЛЖЕН отклоняться")
        except pt.PackageError as e:
            check("format_version" in str(e), "отказ по format_version: %s" % e)


def test_reject_missing_cache_schema_version():
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A")
        zp = _export(root_a, "csv.zip")
        out = Path(td) / "csv2.zip"
        with zipfile.ZipFile(zp) as zf:
            items = {n: zf.read(n) for n in zf.namelist()}
        man = json.loads(items["manifest.json"].decode("utf-8"))
        del man["cache_schema_version"]
        items["manifest.json"] = json.dumps(man).encode("utf-8")
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            for n, data in items.items():
                zout.writestr(n, data)
        try:
            pt.validate_package(out)
            check(False, "пакет БЕЗ cache_schema_version ДОЛЖЕН отклоняться")
        except pt.PackageError as e:
            check("cache_schema_version" in str(e),
                  "отказ по отсутствию версии схемы: %s" % e)


def test_reject_package_schema_version_newer():
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A")
        zp = _export(root_a, "newer.zip")
        out = Path(td) / "newer2.zip"
        with zipfile.ZipFile(zp) as zf:
            items = {n: zf.read(n) for n in zf.namelist()}
        man = json.loads(items["manifest.json"].decode("utf-8"))
        man["cache_schema_version"] = cache_db.CACHE_SCHEMA_VERSION + 1
        items["manifest.json"] = json.dumps(man).encode("utf-8")
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            for n, data in items.items():
                zout.writestr(n, data)
        try:
            pt.validate_package(out)
            check(False, "пакет схемы НОВЕЕ программы ДОЛЖЕН отклоняться")
        except pt.PackageError as e:
            check("более новой версии" in str(e), "отказ: %s" % e)


def test_allow_schema_version_zero():
    """(г) версия пакета 0 -> разрешён валидацией."""
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A")
        # снимок с user_version=0: подменим манифест и саму БД
        dbp = pt.local_cache_db_path(root_a)
        con = sqlite3.connect(dbp)
        con.execute("PRAGMA user_version = 0")
        con.commit()
        con.close()
        zp = _export(root_a, "zero.zip")
        info = pt.validate_package(zp)
        check(info.cache_schema_version == 0,
              "пакет cache_schema_version=0 прошёл проверку")


def test_reject_corrupt_cache_db():
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A")
        zp = _export(root_a, "corrupt_db.zip")
        # подменим local_cache.db в архиве мусором и пересчитаем хеш
        out = Path(td) / "corrupt_db2.zip"
        with zipfile.ZipFile(zp) as zf:
            items = {n: zf.read(n) for n in zf.namelist()}
        junk = b"this is not a sqlite database" * 100
        items["local_cache.db"] = junk
        man = json.loads(items["manifest.json"].decode("utf-8"))
        for entry in man["files"]:
            if entry["path"] == "local_cache.db":
                entry["sha256"] = hashlib.sha256(junk).hexdigest()
                entry["size_bytes"] = len(junk)
        items["manifest.json"] = json.dumps(man).encode("utf-8")
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            for n, data in items.items():
                zout.writestr(n, data)
        try:
            pt.validate_package(out)
            check(False, "битая кэш-БД ДОЛЖНА отклоняться")
        except pt.PackageError as e:
            check("integrity_check" in str(e) or "не открывается" in str(e),
                  "отказ по integrity: %s" % e)


def test_reject_zip_slip_path():
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A")
        zp = _export(root_a, "slip.zip")
        out = Path(td) / "slip2.zip"
        with zipfile.ZipFile(zp) as zf:
            items = {n: zf.read(n) for n in zf.namelist()}
        man = json.loads(items["manifest.json"].decode("utf-8"))
        man["files"].append({"path": "../evil.json", "sha256": "0" * 64,
                             "size_bytes": 2})
        items["manifest.json"] = json.dumps(man).encode("utf-8")
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            for n, data in items.items():
                zout.writestr(n, data)
        try:
            pt.validate_package(out)
            check(False, "путь с '..' ДОЛЖЕН отклоняться")
        except pt.PackageError as e:
            check("путь" in str(e).lower(), "отказ по небезопасному пути: %s" % e)


def test_reject_settings_not_dict():
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A")
        zp = _export(root_a, "notdict.zip")
        out = Path(td) / "notdict2.zip"
        with zipfile.ZipFile(zp) as zf:
            items = {n: zf.read(n) for n in zf.namelist()}
        items["settings.json"] = b"[1, 2, 3]"
        man = json.loads(items["manifest.json"].decode("utf-8"))
        for entry in man["files"]:
            if entry["path"] == "settings.json":
                entry["sha256"] = hashlib.sha256(items["settings.json"]
                                                 ).hexdigest()
                entry["size_bytes"] = len(items["settings.json"])
        items["manifest.json"] = json.dumps(man).encode("utf-8")
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            for n, data in items.items():
                zout.writestr(n, data)
        try:
            pt.validate_package(out)
            check(False, "settings.json-не-словарь ДОЛЖЕН отклоняться")
        except pt.PackageError as e:
            check("JSON-словар" in str(e), "отказ: %s" % e)


def test_not_a_zip():
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        fake = Path(td) / "fake.zip"
        fake.write_text("plain text", encoding="utf-8")
        try:
            pt.validate_package(fake)
            check(False, "не-zip ДОЛЖЕН отклоняться")
        except pt.PackageError as e:
            check("ZIP" in str(e), "отказ по не-zip: %s" % e)


# ------------------------------------------------------------------- импорт

def test_import_cancelled_leaves_profile():
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A")
        root_b = _make_profile(Path(td) / "B", rows=3,
                               settings_over={"player_system": "B System"})
        zp = _export(root_a, "cancel.zip")
        before = _profile_tree_hashes(root_b)
        res = pt.import_profile(zp, root_b, confirm=lambda info: False)
        check(res.status == "cancelled", "confirm=False -> cancelled")
        after = _profile_tree_hashes(root_b)
        check(before == after, "при отмене профиль B не тронут")


def test_import_valid_backup_and_reset():
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        route = {"version": 1, "started_ts": "2026-12-29T10:00:00Z",
                 "symbol": "gold", "buy_station": "X", "buy_system": "Y",
                 "sell_station": "Z", "sell_system": "W", "planned_t": 100,
                 "step": 1, "status": "active"}
        root_a = _make_profile(Path(td) / "A", settings_over={"active_route": route})
        root_b = _make_profile(Path(td) / "B", rows=3)
        # исходное состояние B для сверки бэкапа
        b_files = {p.relative_to(root_b): _sha(p)
                   for p in root_b.rglob("*") if p.is_file()}
        zp = _export(root_a, "valid.zip")
        res = pt.import_profile(zp, root_b)
        check(res.status == "ok", "валидный импорт -> ok: %s" % res.error)
        check(res.backup_dir is not None and res.backup_dir.exists(),
              "бэкап profile_backup_* создан: %s" % res.backup_dir)
        check(res.backup_dir.name.startswith("profile_backup_"),
              "имя бэкапа profile_backup_<timestamp>: %s" % res.backup_dir.name)
        for rel, sha in b_files.items():
            bfile = res.backup_dir / rel
            check(bfile.exists() and _sha(bfile) == sha,
                  "бэкап содержит исходный файл B: %s" % rel)
        # активный маршрут сброшен (§6.4)
        from app.settings import load_settings
        sB, _w = load_settings(pt.settings_path(root_b))
        check(sB.active_route is None,
              "после импорта active_route is None (§6.4)")
        check(sB.player_system == "Test System",
              "позиция игрока перенесена из пакета")


def test_import_backup_dir_collision_counter():
    """Совпадение имени бэкапа до секунды — счётчик _2, _3, ... (§6.3 п.4)."""
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A")
        root_b = _make_profile(Path(td) / "B", rows=2)
        zp = _export(root_a, "coll.zip")
        dirs = []
        for i in range(3):
            res = pt.import_profile(zp, root_b)
            assert res.status == "ok"
            dirs.append(res.backup_dir)
        check(len(set(dirs)) == 3, "3 бэкапа с РАЗНЫМИ путями: %s" % dirs)
        check(any(d.name.endswith("_2") for d in dirs),
              "счётчик _2 при совпадении до секунды: %s" % dirs)


def test_import_os_replace_injection_second_call():
    """Инъекция сбоя os.replace на ВТОРОМ вызове: профиль ЦЕЛИКОМ старый
    (вердикт §6.7 п.5; «никогда половину старых и половину новых»)."""
    from unittest import mock
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A", rows=5)
        root_b = _make_profile(Path(td) / "B", rows=2,
                               settings_over={"player_system": "B System"})
        zp = _export(root_a, "inject.zip")
        before = _profile_tree_hashes(root_b)
        real_replace = os.replace
        calls = {"n": 0}

        def flaky_replace(src, dst, *a, **kw):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("инъекция сбоя: второй os.replace")
            return real_replace(src, dst, *a, **kw)

        with mock.patch("os.replace", side_effect=flaky_replace):
            res = pt.import_profile(zp, root_b)
        check(res.status == "failed", "сбой замены -> status=failed")
        check(res.error and "инъекция" in res.error,
              "ошибка в результате: %s" % res.error)
        after = _profile_tree_hashes(root_b)
        check(before == after,
              "после сбоя профиль ЦЕЛИКОМ старый (хеши до == после)")
        leftovers = list(Path(root_b).rglob("*.import_tmp"))
        check(not leftovers, "оставшихся *.import_tmp нет: %s" % leftovers)


def test_import_no_autostart_no_registry():
    """§6.5: 0 вызовов autostart.enable/disable; winreg не импортируется."""
    from unittest import mock
    import app.autostart as autostart
    with tempfile.TemporaryDirectory(dir=_TMP) as td:
        root_a = _make_profile(Path(td) / "A",
                               settings_over={"autostart_with_windows": True})
        root_b = _make_profile(Path(td) / "B", rows=2)
        zp = _export(root_a, "auto.zip")
        calls = {"enable": [], "disable": []}
        with mock.patch.object(autostart, "enable",
                               side_effect=lambda *a, **k: calls["enable"].append(a)), \
             mock.patch.object(autostart, "disable",
                               side_effect=lambda *a, **k: calls["disable"].append(a)):
            res = pt.import_profile(zp, root_b)
        check(res.status == "ok", "импорт ok")
        check(calls["enable"] == [] and calls["disable"] == [],
              "0 вызовов autostart.enable/disable: %s" % calls)
    _check_banned_imports()


def _check_banned_imports():
    """Статическая проверка исходника: нет winreg/autostart/window/сети."""
    import ast
    src = (ROOT / "app" / "profile_transfer.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    imported: set = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    banned = {"app.autostart", "winreg", "app.window", "urllib",
              "urllib.request", "socket", "requests", "http.client",
              "PySide6"}
    check(not (imported & banned),
          "запрещённые импорты отсутствуют (найдено: %s)"
          % sorted(imported & banned))
    # from app import cache_db -> ImportFrom(module="app"); from
    # app.settings import ... -> ImportFrom(module="app.settings")
    check("app.settings" in imported and "app" in imported,
          "модуль использует cache_db/settings по контракту вердикта: %s"
          % sorted(imported))


def test_module_is_pure_no_window_no_qt():
    """Инвариант §1а.1: модуль НЕ импортирует app.window (проверяется по
    дереву импортов, а не по подстрокам — строка 'app.window' есть в
    docstring-пояснении инварианта)."""
    _check_banned_imports()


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