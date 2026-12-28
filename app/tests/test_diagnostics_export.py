"""Тесты модуля диагностики app/diagnostics.py (вердикт 05 §8 + §11.5,
кейсы E5-r1 §6.2 пп.1-7 и E4-r2 §5.2 (а)-(д)).

Все фикстуры — искусственные данные во ВРЕМЕННЫХ папках (tempfile); реальный
профиль/логи игрока НЕ трогаются. Модуль вызывается на явно переданных путях,
сеть заблокирована (socket.socket -> raise) + статический скан исходника.
Запуск: python app/tests/test_diagnostics_export.py (из корня проекта).
"""
from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import diagnostics as diag  # noqa: E402
from app.version_info import APP_VERSION, read_build_info  # noqa: E402

CHECKS = 0
WHITELIST = {"logs/app.log.tail", "logs/sync.log.tail", "sync_state.json",
             "settings.json", "diagnostics-summary.json"}
BANNED_SUBSTRINGS = ("token", "credentials", "secret", "password")


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    assert cond, msg


def make_ships_db(path: Path, rows: int = 3) -> int:
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE ships (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("CREATE TABLE modules (id INTEGER PRIMARY KEY)")
    conn.executemany("INSERT INTO ships (name) VALUES (?)",
                     [("ship-%d" % i,) for i in range(rows)])
    conn.commit()
    conn.close()
    return rows


def make_fixtures(root: Path, big_log: bool = True) -> dict:
    """Полный набор источников в tmp-каталоге; возвращает пути."""
    root.mkdir(parents=True, exist_ok=True)
    logs = root / "logs"
    logs.mkdir(exist_ok=True)
    paths = {
        "app_log": logs / "app.log",
        "sync_log": logs / "sync.log",
        "sync_state": root / "sync_state.json",
        "settings": root / "settings.json",
        "ed_db": root / "knowledge" / "ed.db",
        "lock": root / ".app.lock",
        "build_info": root / "BUILD_INFO.json",
        "out_zip": root / "out" / "diagnostics.zip",
    }
    if big_log:
        # ~3 МБ чистого ASCII: хвост <= 512 КБ, последняя строка — маркер.
        line = "2026-12-29 10:00:00 INFO service heartbeat line %07d ok\n"
        with open(paths["app_log"], "w", encoding="ascii") as f:
            i = 0
            written = 0
            while written < 3 * 1024 * 1024:
                s = line % i
                f.write(s)
                written += len(s)
                i += 1
            f.write("FINAL_TAIL_MARKER_LINE_20261229\n")
    else:
        paths["app_log"].write_text("app log строка 1\n", encoding="utf-8")
    paths["sync_log"].write_text("sync log: economy ok\n" * 100,
                                 encoding="utf-8")
    paths["sync_state"].write_text(json.dumps(
        {"spansh_economy": {"status": "ok", "last_sync": "2026-12-29T00:00:00Z"}},
        ensure_ascii=False), encoding="utf-8")
    paths["settings"].write_text(json.dumps(
        {"player_system": "Sol", "economy_mode": "hybrid",
         "saved_searches": [{"from": "Sol", "to": "Alpha Centauri"}]},
        ensure_ascii=False), encoding="utf-8")
    paths["ed_db"].parent.mkdir(exist_ok=True)
    ships_rows = make_ships_db(paths["ed_db"])
    paths["build_info"].write_text(json.dumps({
        "format_version": 1, "git_head": "0" * 40,
        "built_at_utc": "2026-12-29T00:00:00Z", "sources_sha256": "f" * 64,
    }), encoding="utf-8")
    paths["out_zip"].parent.mkdir(exist_ok=True)
    return {"paths": paths, "ships_rows": ships_rows}


def collect_all(fx: dict, **overrides) -> dict:
    p = dict(fx["paths"])
    p.update(overrides)
    return diag.collect_diagnostics(
        out_zip=p["out_zip"], settings_path=p["settings"],
        sync_state_path=p["sync_state"], app_log_path=p["app_log"],
        sync_log_path=p["sync_log"], ed_db_path=p["ed_db"],
        lock_path=p["lock"], build_info_path=p["build_info"],
    )


def test_zip_namelist_whitelist(tmp: Path):
    fx = make_fixtures(tmp / "wl")
    summary = collect_all(fx)
    with zipfile.ZipFile(fx["paths"]["out_zip"]) as zf:
        names = set(zf.namelist())
        check(names == WHITELIST,
              "namelist — РОВНО 5 имён белого списка, получено %r" % sorted(names))
        for name in names:
            low = name.lower()
            check(".exe" not in low and ".app.lock" not in low,
                  "в zip нет .exe/.app.lock: %r" % name)
            for bad in BANNED_SUBSTRINGS:
                check(bad not in low, "имя записи без %r: %r" % (bad, name))
        raw_summary = zf.read("diagnostics-summary.json").decode("utf-8")
        for bad in BANNED_SUBSTRINGS:
            check(bad not in raw_summary.lower(),
                  "содержимое summary без подстроки %r" % bad)
    check(summary["sync_state_found"] is True and summary["notes"] == [],
          "полные фикстуры: sync_state_found=True, notes пуст: %r"
          % summary["notes"])


def test_log_tail_limit_512k(tmp: Path):
    fx = make_fixtures(tmp / "tail")
    collect_all(fx)
    with zipfile.ZipFile(fx["paths"]["out_zip"]) as zf:
        tail = zf.read("logs/app.log.tail")
    check(len(tail) <= 512 * 1024,
          "хвост app.log <= 512 КБ, получено %d байт" % len(tail))
    text = tail.decode("utf-8", errors="replace")
    check("FINAL_TAIL_MARKER_LINE_20261229" in text,
          "хвост заканчивается концом файла (последняя строка исходника есть)")
    check(len(text.splitlines()) > 100, "хвост — многострочный срез, не огарок")
    # sync.log 100 КБ (< лимита) — попал целиком
    with zipfile.ZipFile(fx["paths"]["out_zip"]) as zf:
        stail = zf.read("logs/sync.log.tail")
    check(stail == fx["paths"]["sync_log"].read_bytes(),
          "sync.log меньше лимита — в zip его полный текст (побайтово)")


def test_json_entries_valid(tmp: Path):
    fx = make_fixtures(tmp / "json")
    collect_all(fx)
    with zipfile.ZipFile(fx["paths"]["out_zip"]) as zf:
        for name in zf.namelist():
            if name.endswith(".json"):
                data = json.loads(zf.read(name).decode("utf-8"))
                check(isinstance(data, dict),
                      "%s: json.loads валиден, корень dict" % name)


def test_db_not_copied_metadata_only(tmp: Path):
    fx = make_fixtures(tmp / "dbmeta")
    summary = collect_all(fx)
    with zipfile.ZipFile(fx["paths"]["out_zip"]) as zf:
        names = zf.namelist()
        check(not any(n.endswith(".db") or "ed.db" in n for n in names),
              "БД НЕ копируется в zip: %r" % names)
    db = summary["db_status"]
    check(db["exists"] is True, "db_status.exists=True")
    check(db["size_bytes"] == fx["paths"]["ed_db"].stat().st_size,
          "db_status.size_bytes == размер файла")
    check(db["tables"] is not None and "ships" in db["tables"]
          and "modules" in db["tables"],
          "db_status.tables из sqlite_master: %r" % db["tables"])
    check(db["ships_count"] == fx["ships_rows"],
          "db_status.ships_count == числу строк фикстурной ships")
    check(db["error"] is None, "здоровая БД: error=None")


def test_db_broken_db_status(tmp: Path):
    fx = make_fixtures(tmp / "dbbroken", big_log=False)
    fx["paths"]["ed_db"].write_bytes(b"this is NOT a database at all")
    summary = collect_all(fx)  # НЕ падает
    db = summary["db_status"]
    check(db["exists"] is True and db["error"],
          "битая БД: сбор завершился, db_status.error заполнен: %r" % db["error"])
    check(db["ships_count"] is None, "битая БД: ships_count=None")
    fx2 = make_fixtures(tmp / "dbmissing", big_log=False)
    fx2["paths"]["ed_db"].unlink()
    summary2 = collect_all(fx2)
    check(summary2["db_status"]["exists"] is False
          and summary2["db_status"]["error"],
          "отсутствующая БД: exists=False + error, сбор без исключения")


def test_logs_missing_no_exception(tmp: Path):
    fx = make_fixtures(tmp / "missing", big_log=False)
    p = fx["paths"]
    p["app_log"].unlink()
    p["sync_log"].unlink()
    p["sync_state"].unlink()
    p["settings"].unlink()
    summary = collect_all(fx)  # БЕЗ исключения
    joined = " | ".join(summary["notes"])
    for marker in ("app.log не найден", "sync.log не найден",
                   "sync_state не найден", "settings.json не найден"):
        check(marker in joined, "notes содержат %r: %r" % (marker, joined))
    check(summary["sync_state_found"] is False, "sync_state_found=False")
    with zipfile.ZipFile(p["out_zip"]) as zf:
        check(set(zf.namelist()) == {"diagnostics-summary.json"},
              "при всех пропавших источниках в zip только summary: %r"
              % zf.namelist())


def test_no_network_sockets(tmp: Path):
    fx = make_fixtures(tmp / "net")
    real_socket = socket.socket

    def blocked(*a, **k):
        raise AssertionError("сетевой вызов в модуле диагностики!")

    socket.socket = blocked
    try:
        summary = collect_all(fx)
    finally:
        socket.socket = real_socket
    check(summary["sync_state_found"] is True,
          "при заблокированном socket.socket сбор проходит")
    src = (ROOT / "app" / "diagnostics.py").read_text(encoding="utf-8")
    for banned in ("import urllib", "import requests", "import socket",
                   "import http.client", "from urllib", "from requests",
                   "from socket", "from http"):
        check(banned not in src,
              "diagnostics.py: нет «%s» (статический скан)" % banned)
    check(not re.search(r"[\u3400-\u9fff]", src),
          "diagnostics.py: CJK-символов нет")
    # Анкор: build_info СТРОГО через готовую read_build_info, своего
    # парсера BUILD_INFO.json нет (json.loads в модуле не используется).
    check("from app.version_info import" in src and "read_build_info" in src,
          "diagnostics.py импортирует read_build_info из app.version_info")
    check("json.loads" not in src,
          "diagnostics.py: своего парсера BUILD_INFO.json нет (json.loads)")


def test_build_info_key_always_present(tmp: Path):
    # (1) валидный BUILD_INFO.json
    fx = make_fixtures(tmp / "bi_ok")
    summary = collect_all(fx)
    expected = read_build_info(fx["paths"]["build_info"])
    check(expected["present"] is True, "фикстура BUILD_INFO валидна")
    check(summary["build_info"] == expected,
          "summary['build_info'] == read_build_info(path): %r"
          % summary["build_info"])
    # (2) файла нет
    fx2 = make_fixtures(tmp / "bi_missing", big_log=False)
    fx2["paths"]["build_info"].unlink()
    s2 = collect_all(fx2)
    check(s2["build_info"] == {"present": False, "reason": "file_missing"},
          "BUILD_INFO отсутствует: %r" % s2["build_info"])
    # (3) битый
    fx3 = make_fixtures(tmp / "bi_broken", big_log=False)
    fx3["paths"]["build_info"].write_text("{ this is not json",
                                          encoding="utf-8")
    s3 = collect_all(fx3)
    check(s3["build_info"].get("reason") == "invalid_json",
          "BUILD_INFO битый: reason=invalid_json: %r" % s3["build_info"])
    # ключ присутствует в ВСЕХ случаях — и в dict, и в JSON-строке zip
    for s in (summary, s2, s3):
        check("build_info" in s, "ключ build_info есть в summary")
    with zipfile.ZipFile(fx["paths"]["out_zip"]) as zf:
        check('"build_info"' in zf.read("diagnostics-summary.json")
              .decode("utf-8"), "ключ build_info есть в JSON-строке summary")


def test_summary_fields(tmp: Path):
    fx = make_fixtures(tmp / "fields", big_log=False)
    p = fx["paths"]
    # лок ОТСУТСТВУЕТ -> app_lock_exists=False
    s1 = collect_all(fx)
    check(s1["app_lock_exists"] == p["lock"].exists(),
          "app_lock_exists == lock_path.exists() (лока нет)")
    p["lock"].write_text("lock", encoding="utf-8")
    s2 = collect_all(fx)
    check(s2["app_lock_exists"] is True and p["lock"].exists(),
          "app_lock_exists == lock_path.exists() (лок создан)")
    check(s1["app_version"] == APP_VERSION,
          "app_version == version_info.APP_VERSION (%r)" % APP_VERSION)
    ts = datetime.fromisoformat(s1["timestamp_utc"])
    check(ts.tzinfo is not None, "timestamp_utc — ISO с таймзоной (UTC)")
    check(s1["python_version"] == sys.version.split()[0]
          and s1["platform"] == sys.platform,
          "python_version/platform из sys")
    check(s1["frozen"] == bool(getattr(sys, "frozen", False)),
          "frozen == getattr(sys, 'frozen', False)")
    check(s1["exe_path"] == sys.executable, "exe_path == sys.executable")
    # возвращённый dict побайтово эквивалентен записи в zip
    with zipfile.ZipFile(p["out_zip"]) as zf:
        check(json.loads(zf.read("diagnostics-summary.json")
                         .decode("utf-8")) == s2,
              "summary в zip == возвращённый dict")


def test_settings_bytes_equal(tmp: Path):
    fx = make_fixtures(tmp / "settings", big_log=False)
    original = ('{"player_system": "Sol", "note": "кириллица и № 42 — '
                'побайтово"}').encode("utf-8")
    fx["paths"]["settings"].write_bytes(original)
    collect_all(fx)
    with zipfile.ZipFile(fx["paths"]["out_zip"]) as zf:
        check(zf.read("settings.json") == original,
              "settings.json в zip побайтово равен входному")


def test_save_path_only_mocked(tmp: Path):
    """Модульный аналог (д) E4-r2 §5.2: архив создаёт ТОЛЬКО по пути out_zip;
    вне него (в пределах тестового дерева) ни одного нового файла."""
    fx = make_fixtures(tmp / "onlypath")

    def snapshot(root: Path) -> set:
        return {str(p.relative_to(root)) for p in root.rglob("*")
                if p.is_file()}

    before = snapshot(tmp / "onlypath")
    collect_all(fx)
    after = snapshot(tmp / "onlypath")
    new_files = after - before
    check(new_files == {str(fx["paths"]["out_zip"].relative_to(tmp / "onlypath"))},
          "создан только out_zip, новых файлов нет: %r" % sorted(new_files))


def test_corrupt_utf8_tail(tmp: Path):
    fx = make_fixtures(tmp / "corrupt", big_log=False)
    fx["paths"]["app_log"].write_bytes(
        b"head line\nbroken \xff\xfe byte\nFINAL_LINE_CORRUPT\n")
    summary = collect_all(fx)  # битый UTF-8 НЕ роняет сбор
    with zipfile.ZipFile(fx["paths"]["out_zip"]) as zf:
        tail = zf.read("logs/app.log.tail").decode("utf-8")
    check("FINAL_LINE_CORRUPT" in tail and "\ufffd" in tail,
          "битый байт заменён (errors=replace), остальные строки целы: %r"
          % tail)
    check(summary["notes"] == [], "корректный лог — без notes")


def test_default_zip_name():
    name = diag.default_zip_name()
    check(re.fullmatch(r"ed-diagnostics-\d{8}-\d{4}-v\d+\.\d+\.\d+\.zip",
                       name), "default_zip_name по шаблону: %r" % name)
    check(not (set(name) & set('\\/:*?"<>|')),
          "в имени нет символов \\ / : * ? \" < > |: %r" % name)
    fixed = diag.default_zip_name(datetime(2026, 12, 29, 5, 30))
    check(fixed == "ed-diagnostics-20261229-0530-v%s.zip" % APP_VERSION,
          "явное время -> дословный паттерн: %r" % fixed)
    check(re.fullmatch(r"ed-diagnostics-\d{8}-\d{4}-v2\.0\.0\.zip",
                       diag.default_zip_name(app_version="2.0.0")),
          "кастомный app_version подставляется в шаблон")
    fixed2 = diag.default_zip_name(datetime(2026, 1, 2, 3, 4), app_version="9.9")
    check(fixed2 == "ed-diagnostics-20260102-0304-v9.9.zip",
          "кастомная версия: %r" % fixed2)


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for fn in tests:
        import inspect
        if inspect.signature(fn).parameters:
            with tempfile.TemporaryDirectory(prefix="ed_diag_test_") as td:
                fn(Path(td))
        else:
            fn()
        print("  OK:", fn.__name__)
    print("OK test_diagnostics_export: %d checks, %d тестов"
          % (CHECKS, len(tests)))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as exc:
        print("FAIL test_diagnostics_export: %s" % exc)
        sys.exit(1)