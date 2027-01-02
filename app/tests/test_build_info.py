"""Тесты метки сборки BUILD_INFO (вердикт 03 §8.6 И; инструкция 04 §1б п.4/6).

Покрытие:
- read_build_info: валидный / битый JSON / битый UTF-8 / не-словарь / нет
  ключей и неверные типы / отсутствующий файл; явный путь (файл и каталог);
  путь по умолчанию; никогда не бросает; 0 subprocess/сети в рантайме;
- compute_sources_sha256: фикстура == независимый пересчёт (формула дословно
  из вердикта 03 §8.6 Б); текущие исходники == пересчёт; FileNotFoundError на
  отсутствующий файл; make_dist.py использует ТУ ЖЕ общую реализацию;
- make_dist.py: choose_eddb (кандидат больше / корень больше / ничья по дате),
  read_eddb_stats, process_alive (мок tasklist), отказ ДО rmtree и запись
  BUILD_INFO.json после ed.db (порядок в main), _write_build_info;
- APP_VERSION == "1.7.2" — синхронно с .iss (подъёмы 02.01.2027: 1.7.0 — follow-up сессия, ссылка Coriolis/EDSY, профили целей, трекер инженеров, источники дефицита, community goals; 1.7.1 — волна U1, minor UX + бейдж «Merc»; 1.7.2 — E3, издержки топлива + пресеты фильтров; предыдущий подъём 1.6.0 — ночная сессия night-fit).

Запуск: `python app/tests/test_build_info.py` (из корня проекта).
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import types
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.version_info import (APP_VERSION, BUILD_SOURCES,  # noqa: E402
                              RELEASE_NOTES, compute_sources_sha256,
                              read_build_info)

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _load_make_dist():
    """Загружает tools/build/make_dist.py как модуль (скрипт вне пакета)."""
    spec = importlib.util.spec_from_file_location(
        "make_dist_under_test", ROOT / "tools" / "build" / "make_dist.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _independent_sources_sha256(repo_root: Path) -> str:
    """Независимый пересчёт ДОСЛОВно по формуле вердикта 03 §8.6 Б — без
    импорта compute_sources_sha256 (порядок: window.py, trade_engine.py;
    разделители «<rel-путь>:» + строчный hex + "\\n")."""
    window = (repo_root / "app" / "window.py").read_bytes()
    trade = (repo_root / "app" / "trade_engine.py").read_bytes()
    return hashlib.sha256(
        b"app/window.py:" + hashlib.sha256(window).hexdigest().encode("ascii") + b"\n"
        + b"app/trade_engine.py:" + hashlib.sha256(trade).hexdigest().encode("ascii")
        + b"\n").hexdigest()


def _valid_marker(**over):
    d = {"format_version": 1, "git_head": "d388f98",
         "built_at_utc": "2026-12-29T21:35:45Z", "sources_sha256": "ab" * 32}
    d.update(over)
    return d


def main():
    global CHECKS
    md = _load_make_dist()

    # -- APP_VERSION / BUILD_SOURCES ---------------------------------------
    check(APP_VERSION == "1.7.2", 'APP_VERSION == "1.7.2" (синхронно с .iss)')
    check(BUILD_SOURCES == ("app/window.py", "app/trade_engine.py"),
          "BUILD_SOURCES: фиксированный порядок файлов по вердикту 03 §8.6 Б")

    # -- инвариант RELEASE_NOTES: новые версии ПЕРВЫМИ, последняя == текущая
    # (publish_update_meta берёт [-1] как новую; окно печатает reversed())
    check(bool(RELEASE_NOTES) and RELEASE_NOTES[-1][0] == APP_VERSION,
          "RELEASE_NOTES[-1] == APP_VERSION (новая версия последняя в списке)")
    _ver_dates = [v for v, _d, _b in RELEASE_NOTES]
    check(len(set(_ver_dates)) == len(_ver_dates),
          "RELEASE_NOTES: версии не дублируются")

    # -- read_build_info: валидный/битый/отсутствующий/не-словарь/типы ------
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / "BUILD_INFO.json").write_text(
            json.dumps(_valid_marker()), encoding="utf-8")
        expected_ok = {"present": True, "format_version": 1,
                       "git_head": "d388f98",
                       "built_at_utc": "2026-12-29T21:35:45Z",
                       "sources_sha256": "ab" * 32, "git_error": None}
        for arg in (td, tdp / "BUILD_INFO.json", str(tdp / "BUILD_INFO.json")):
            check(read_build_info(arg) == expected_ok,
                  "read_build_info(%r): валидный маркер → present=True со всеми полями"
                  % (arg,))
        (tdp / "BUILD_INFO.json").write_text(
            json.dumps(_valid_marker(git_error="git rc=128")), encoding="utf-8")
        check(read_build_info(tdp)["git_error"] == "git rc=128",
              "git_error сохраняется при наличии")
        (tdp / "custom.json").write_text(json.dumps(_valid_marker()), encoding="utf-8")
        check(read_build_info(tdp / "custom.json")["present"] is True,
              "явный путь к файлу с нестандартным именем")
        (tdp / "BUILD_INFO.json").write_text("{not json", encoding="utf-8")
        check(read_build_info(tdp) == {"present": False, "reason": "invalid_json"},
              "битый JSON → invalid_json")
        (tdp / "BUILD_INFO.json").write_bytes(b"\xff\xfe\x00\x01bad")
        check(read_build_info(tdp)["reason"] == "invalid_json",
              "битый UTF-8 → invalid_json (без исключения)")
        for payload in ("[1, 2, 3]", '"text"', "42", "null"):
            (tdp / "BUILD_INFO.json").write_text(payload, encoding="utf-8")
            check(read_build_info(tdp)["reason"] == "not_a_dict",
                  "не-словарь %s → not_a_dict" % payload)
        (tdp / "BUILD_INFO.json").write_text(
            json.dumps({"format_version": 1, "git_head": "x"}), encoding="utf-8")
        check(read_build_info(tdp)["reason"] == "wrong_types",
              "отсутствие обязательных ключей → wrong_types")
        wrong = [
            ("format_version=str", _valid_marker(format_version="1")),
            ("format_version=bool", _valid_marker(format_version=True)),
            ("git_head=int", _valid_marker(git_head=123)),
            ("built_at_utc=None", _valid_marker(built_at_utc=None)),
            ("sources_sha256=list", _valid_marker(sources_sha256=[])),
            ("git_error=int", _valid_marker(git_error=5)),
        ]
        for label, w in wrong:
            (tdp / "BUILD_INFO.json").write_text(json.dumps(w), encoding="utf-8")
            check(read_build_info(tdp)["reason"] == "wrong_types",
                  "неверный тип: %s → wrong_types" % label)
        empty = tdp / "empty"
        empty.mkdir()
        check(read_build_info(empty) == {"present": False, "reason": "file_missing"},
              "пустой каталог → file_missing")
        check(read_build_info(tdp / "nope" / "BUILD_INFO.json")["reason"] == "file_missing",
              "отсутствующий файл → file_missing")

    # Путь по умолчанию (path=None): корень репозитория — маркера обычно НЕТ;
    # функция никогда не бросает.
    res = read_build_info()
    check(isinstance(res, dict) and isinstance(res.get("present"), bool),
          "read_build_info() без пути — dict с ключом present")
    if not (ROOT / "BUILD_INFO.json").exists():
        check(res == {"present": False, "reason": "file_missing"},
              "запуск из исходников: маркера в корне нет → честный file_missing")

    # -- 0 subprocess/сети в пути чтения (вердикт 03 §8.6 Г, 03a §2Д п.2) ---
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / "BUILD_INFO.json").write_text(json.dumps(_valid_marker()), encoding="utf-8")
        saved = (subprocess.run, subprocess.Popen, os.system, socket.socket)

        def _boom(*a, **k):
            raise AssertionError("read_build_info вызвал subprocess/сеть")
        try:
            subprocess.run = _boom
            subprocess.Popen = _boom
            os.system = _boom
            socket.socket = _boom
            info = read_build_info(tdp)
        finally:
            subprocess.run, subprocess.Popen, os.system, socket.socket = saved
        check(info["present"] is True,
              "read_build_info: 0 subprocess/сети в рантайме (моки не сработали)")

    # -- compute_sources_sha256: фикстура и текущие исходники ---------------
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / "app").mkdir()
        (tdp / "app" / "window.py").write_bytes(b"# window W\n")
        (tdp / "app" / "trade_engine.py").write_bytes(b"# trade T\n")
        check(compute_sources_sha256(tdp) == _independent_sources_sha256(tdp),
              "формула на фикстуре == независимый пересчёт (дословно вердикт 03 §8.6 Б)")
        h1 = compute_sources_sha256(tdp)
        (tdp / "app" / "window.py").write_bytes(b"# trade T\n")
        (tdp / "app" / "trade_engine.py").write_bytes(b"# window W\n")
        check(compute_sources_sha256(tdp) != h1,
              "подмена содержимого местами меняет хеш (разделители имён защищают)")
        (tdp / "app" / "trade_engine.py").unlink()
        try:
            compute_sources_sha256(tdp)
            check(False, "отсутствующий файл обязан давать FileNotFoundError")
        except FileNotFoundError:
            CHECKS += 1

    cur_indep = _independent_sources_sha256(ROOT)
    check(cur_indep == compute_sources_sha256(ROOT),
          "пересчёт на ТЕКУЩИХ исходниках совпадает с compute_sources_sha256")
    check(md.compute_sources_sha256 is compute_sources_sha256,
          "make_dist.py использует ту же общую реализацию (вердикт 03 §8.6 Б)")
    check(md.compute_sources_sha256(ROOT) == cur_indep,
          "формула make_dist.py == независимый пересчёт на текущих исходниках")

    # -- choose_eddb (вердикт 03 §8.1 Г: кандидат больше/корень больше/ничья) --
    check(md.choose_eddb((500, "2026-12-27T00:00:00Z"),
                         (101, "2026-12-20T00:00:00Z")) == "root",
          "choose_eddb: корень больше → root")
    check(md.choose_eddb((10, "2026-12-20T00:00:00Z"),
                         (101, "2026-12-27T00:00:00Z")) == "dist",
          "choose_eddb: кандидат больше → dist")
    check(md.choose_eddb((101, "2026-12-28T00:00:00Z"),
                         (101, "2026-12-27T00:00:00Z")) == "root",
          "choose_eddb: ничья по числу → новее data_date (root)")
    check(md.choose_eddb((101, "2026-12-26T00:00:00Z"),
                         (101, "2026-12-27T00:00:00Z")) == "dist",
          "choose_eddb: ничья по числу → новее data_date (dist)")
    check(md.choose_eddb((None, None), (None, None)) == "none",
          "choose_eddb: оба отсутствуют → none (WARN у вызывающего кода)")
    check(md.choose_eddb((None, None), (101, "d")) == "dist"
          and md.choose_eddb((500, "d"), (None, None)) == "root",
          "choose_eddb: нет корня → кандидат; нет кандидата → корень")

    # -- read_eddb_stats на фикстуре ----------------------------------------
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "fixture.db"
        con = sqlite3.connect(str(p))
        con.execute("CREATE TABLE econ_markets (system_id64 INTEGER, data_date TEXT)")
        con.executemany("INSERT INTO econ_markets VALUES (?, ?)",
                        [(1, "2026-12-27T09:08:27Z"), (2, "2026-12-28T00:00:00Z")])
        con.commit()
        con.close()
        check(md.read_eddb_stats(p) == (2, "2026-12-28T00:00:00Z"),
              "read_eddb_stats: COUNT и MAX(data_date) с фикстуры")
        check(md.read_eddb_stats(Path(td) / "absent.db") == (None, None),
              "read_eddb_stats: отсутствующий файл → (None, None)")
        bad = Path(td) / "bad.db"
        bad.write_bytes(b"not a database")
        check(md.read_eddb_stats(bad) == (None, None),
              "read_eddb_stats: битый файл → (None, None) (без исключения)")

    # -- process_alive: мок tasklist (вердикт 03 §8.1 Г(0)) ------------------
    real_subprocess = md.subprocess
    fake_running = types.SimpleNamespace(
        run=lambda *a, **k: types.SimpleNamespace(
            stdout=b"\r\nImage Name                     PID\r\n"
                    b"EDTraderAssistant.exe             12340 Console\r\n"),
        SubprocessError=subprocess.SubprocessError)
    fake_idle = types.SimpleNamespace(
        run=lambda *a, **k: types.SimpleNamespace(
            stdout=b"INFO: No tasks are running which match the specified criteria.\r\n"),
        SubprocessError=subprocess.SubprocessError)

    def _raise_oserror(*a, **k):
        raise OSError("tasklist недоступен")
    fake_broken = types.SimpleNamespace(run=_raise_oserror,
                                        SubprocessError=subprocess.SubprocessError)
    try:
        md.subprocess = fake_running
        check(md.process_alive() is True,
              "process_alive: exe найден в tasklist → True")
        md.subprocess = fake_idle
        check(md.process_alive() is False,
              "process_alive: задач нет → False (INFO-строка имени не содержит)")
        md.subprocess = fake_broken
        check(md.process_alive() is False,
              "process_alive: ошибка tasklist → False, сборка не блокируется")
    finally:
        md.subprocess = real_subprocess

    # Порядок в main(): отказ ДО rmtree; BUILD_INFO.json после ed.db
    # (вердикт 03 §8.1 Г(0) и §8.6 В).
    src = (ROOT / "tools" / "build" / "make_dist.py").read_text(encoding="utf-8")
    check(src.index("if process_alive():") < src.index("shutil.rmtree(bundle)"),
          "проверка tasklist ДО rmtree (отказ до удалений)")
    check(src.index("choice = choose_eddb(root_stats")
          < src.index("_write_build_info(bundle)"),
          "BUILD_INFO.json пишется после копирования ed.db")

    # -- _write_build_info: реальный маркер в временном бандле ---------------
    with tempfile.TemporaryDirectory() as td:
        bundle = Path(td) / "bundle"
        bundle.mkdir()
        md._write_build_info(bundle)
        info = json.loads((bundle / "BUILD_INFO.json").read_text(encoding="utf-8"))
        check(info.get("format_version") == 1, "BUILD_INFO: format_version == 1")
        check(isinstance(info.get("git_head"), str) and info["git_head"],
              "BUILD_INFO: git_head — непустая строка из фактического git")
        if info["git_head"] == "unknown":
            check(isinstance(info.get("git_error"), str) and info["git_error"],
                  "BUILD_INFO: сбой git → git_error с краткой причиной")
        else:
            check("git_error" not in info,
                  "BUILD_INFO: ключ git_error присутствует ТОЛЬКО при сбое git")
        check(re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z",
                           info.get("built_at_utc", "")),
              "BUILD_INFO: built_at_utc — ISO-8601 UTC %Y-%m-%dT%H:%M:%SZ")
        check(info.get("sources_sha256") == cur_indep,
              "BUILD_INFO: sources_sha256 == пересчёт на текущих исходниках")
        check(re.fullmatch(r"[0-9a-f]{64}", info.get("sources_sha256", "")),
              "BUILD_INFO: sources_sha256 — 64-символьный hex, строчные")

    print("OK test_build_info: %d checks" % CHECKS)


if __name__ == "__main__":
    main()