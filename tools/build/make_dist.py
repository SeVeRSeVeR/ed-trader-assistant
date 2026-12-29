"""Сборка Windows-дистрибутива «Помощник торговца — Elite Dangerous».

Запуск из корня проекта: `python tools/build/make_dist.py`.
Результат: `dist/EDTraderAssistant/EDTraderAssistant.exe` (onedir, без консоли)
+ данные проекта РЯДОМ с exe: knowledge/ (MD-источники + ed.db), data/ (снимки,
sync_state), tools/ (sync-скрипты для кнопок синхронизации), guide/ (меню
«Открыть гайд»), logs/ (создаётся). Приложение в packaged-режиме берёт корень
от каталога exe (app/paths.py), поэтому данные должны лежать рядом с exe.

Требует установленный PyInstaller (pip install pyinstaller; в app/requirements
НЕ включается — это инструмент сборки, не runtime-зависимость приложения).

Метка сборки и покрытие ed.db (вердикт 03 §8.1 Г, §8.6; этап 04):
- в КОРЕНЬ бандла пишется BUILD_INFO.json (git_head из фактического git,
  built_at_utc, sources_sha256 по неизменным исходникам в момент сборки);
  формула sources_sha256 — ЕДИНАЯ реализация app/version_info.py
  (импортируется ниже, чтобы скрипт и проверка не разошлись);
- ed.db выбирается между корневым и предыдущим dist-кандидатом (больше
  COUNT(econ_markets); ничья — новее MAX(data_date)); выбранная база, число
  рынков и дата печатаются в stdout сборки; содержимое БД не редактируется.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
# Единая общая реализация формулы sources_sha256 (вердикт 03 §8.6 Б):
# make_dist.py импортирует её из app/version_info.py. Модуль не импортирует Qt.
from app.version_info import compute_sources_sha256  # noqa: E402

DIST = ROOT / "dist"
NAME = "EDTraderAssistant"
# данные, копируемые рядом с exe (относительно корня проекта)
DATA_DIRS = ("knowledge", "data", "tools", "guide")
APP_PROC_NAME = "EDTraderAssistant.exe"


def merge_sync_state(saved: dict, cur: dict) -> dict:
    """Слияние старого dist-состояния (saved) с проектным (cur): по каждому
    ключу побеждает запись с БОЛЕЕ СВЕЖИМ last_sync (ISO-метки лексикографически
    сравнимы). Инцидент 28.12.2026: проектное старое состояние (экономика от
    27.12) затирало более свежую dist-запись — только что собранная сборка
    показывала «Экономика: устарело 32.5 ч», хотя пользователь синкался
    минутами раньше в предыдущей сборке.
    edsm_region безусловно берётся из saved (прежний контракт); ключи, отсутствующие
    в cur, тоже берутся из saved."""
    merged = dict(cur or {})
    for k, v in (saved or {}).items():
        if not isinstance(v, dict):
            continue
        cur_v = merged.get(k)
        if k == "edsm_region" or not isinstance(cur_v, dict) \
                or str(v.get("last_sync") or "") > str(cur_v.get("last_sync") or ""):
            merged[k] = v
    return merged


def process_alive() -> bool:
    """Жив ли процесс EDTraderAssistant.exe (шаг (0) вердикта 03 §8.1 Г).

    Крестик по окну НЕ останавливает приложение (сворачивает в трей) —
    живой процесс блокирует exe и ed.db (WinError 5). Ошибка tasklist
    (отсутствие/таймаут) — WARN и False: сборка не блокируется из-за
    сброса средства диагностики.
    """
    try:
        res = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq %s" % APP_PROC_NAME],
            capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        print("WARN: tasklist недоступен (%s) — проверка живого процесса пропущена" % e)
        return False
    out = (res.stdout or b"").decode("utf-8", errors="replace").lower()
    return APP_PROC_NAME.lower() in out


def read_eddb_stats(db_path: Path) -> tuple:
    """Read-only (mode=ro) статистика ed.db: (COUNT(*), MAX(data_date)) по
    econ_markets; файл отсутствует или любая ошибка → (None, None) + WARN
    (шаг (2) вердикта 03 §8.1 Г). Содержимое БД не изменяется.
    """
    if not db_path.exists():
        return (None, None)
    try:
        uri = "file:///" + quote(str(db_path.resolve()).replace("\\", "/"),
                                 safe="/:") + "?mode=ro"
        con = sqlite3.connect(uri, uri=True)
        try:
            n = con.execute("SELECT COUNT(*) FROM econ_markets").fetchone()[0]
            d = con.execute("SELECT MAX(data_date) FROM econ_markets").fetchone()[0]
            return (int(n), str(d) if d is not None else None)
        finally:
            con.close()
    except (OSError, sqlite3.Error) as e:
        print("WARN: чтение ed.db %s не удалось: %s" % (db_path, e))
        return (None, None)


def choose_eddb(root_stats: tuple, old_stats: tuple) -> str:
    """Выбор ed.db для бандла (шаг (6) вердикта 03 §8.1 Г).

    root_stats/old_stats — (число_рынков, data_date) либо (None, None)
    (отсутствует/ошибка чтения). Побеждает большее COUNT(econ_markets);
    ничья — новее MAX(data_date) (ISO-метки лексикографически сравнимы);
    при равных/отсутствующих датах — корень (стабильный дефолт). Нет
    корня → кандидат (предыдущий dist); отсутствуют оба → "none" (вызывающий
    код печатает WARN). Возвращает "root" | "dist" | "none".
    """
    rc, rd = root_stats
    oc, od = old_stats
    if rc is None and oc is None:
        return "none"
    if rc is None:
        return "dist"
    if oc is None:
        return "root"
    if rc != oc:
        return "root" if rc > oc else "dist"
    if (rd or "") > (od or ""):
        return "root"
    if (od or "") > (rd or ""):
        return "dist"
    return "root"


def _git_head() -> tuple:
    """(git_head, git_error) — `git rev-parse --short HEAD` в момент сборки
    (вердикт 03 §8.6 А/В). При любой ошибке/таймауте → ("unknown", краткая
    str-причина без traceback); сборка НЕ падает.
    """
    try:
        res = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                             cwd=str(ROOT), capture_output=True, timeout=10)
        head = (res.stdout or b"").decode("ascii", errors="replace").strip()
        if res.returncode != 0 or not head:
            err = (res.stderr or b"").decode("utf-8", errors="replace").strip()
            return "unknown", (err or "git rc=%d" % res.returncode)[:200]
        return head, None
    except (OSError, subprocess.SubprocessError) as e:
        return "unknown", str(e)[:200]


def _write_build_info(bundle: Path) -> None:
    """BUILD_INFO.json в КОРЕНЬ бандла (вердикт 03 §8.6 А/В): пишется после
    копирования ed.db и чистки рантайм-остатков, перед финальными print.
    Ключ git_error присутствует ТОЛЬКО при сбое git. Файл отсутствует в
    исходниках BUILD_SOURCES → FileNotFoundError из compute_sources_sha256
    (явное падение сборки).
    """
    git_head, git_error = _git_head()
    if git_error:
        print("WARN: git недоступен (%s) — git_head=unknown" % git_error)
    info = {
        "format_version": 1,
        "git_head": git_head,
        "built_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sources_sha256": compute_sources_sha256(ROOT),
    }
    if git_error:
        info["git_error"] = git_error
    out = bundle / "BUILD_INFO.json"
    out.write_text(json.dumps(info, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print("ok: записан %s (git_head=%s, sources_sha256=%s...)"
          % (out, git_head, info["sources_sha256"][:12]))


def main() -> int:
    bundle = DIST / NAME
    # (0) вердикт 03 §8.1 Г: проверка живого процесса ДО любых удалений —
    # живой процесс блокирует exe и ed.db (WinError 5).
    if process_alive():
        print("FAIL: %s запущен. Закройте помощник полностью "
              "(через трей — Выход) и повторите сборку." % APP_PROC_NAME)
        return 2
    # Защитный бэкап в памяти (сами настройки и кэши живут в %LOCALAPPDATA%, но
    # если рядом со старым exe остались legacy-файлы — перенесём их обратно).
    saved_settings: bytes | None = None
    saved_sync: dict = {}
    sp = bundle / "app" / "settings.json"
    if sp.exists():
        saved_settings = sp.read_bytes()
    jp = bundle / "data" / "sync_state.json"
    if jp.exists():
        try:
            saved_sync = json.loads(jp.read_text(encoding="utf-8"))
        except Exception:
            saved_sync = {}
    # (2) вердикт 03 §8.1 Г: ro-чтение старого dist-ed.db + копия во tempfile
    # ДО rmtree — для сравнения покрытия на шаге (6).
    old_db = bundle / "knowledge" / "ed.db"
    old_eddb_stats = read_eddb_stats(old_db)
    old_eddb_tmp: Path | None = None
    if old_db.exists():
        try:
            fd, tmp_name = tempfile.mkstemp(prefix="eddb_old_", suffix=".db")
            os.close(fd)
            old_eddb_tmp = Path(tmp_name)
            shutil.copy2(old_db, old_eddb_tmp)
        except OSError as e:
            print("WARN: не удалось скопировать старый dist-ed.db в tempfile: %s" % e)
            old_eddb_tmp = None
    if bundle.exists():
        shutil.rmtree(bundle)
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--windowed", "--onedir",
        "--name", NAME,
        "--paths", str(ROOT),
        "--distpath", str(DIST),
        "--workpath", str(ROOT / "build"),
        "--specpath", str(ROOT / "build"),
        str(ROOT / "app" / "main.py"),
    ]
    print("=== PyInstaller ===")
    print(" ".join(cmd))
    rc = subprocess.run(cmd, cwd=str(ROOT)).returncode
    if rc != 0:
        print("FAIL: PyInstaller rc=%d" % rc)
        return rc
    exe = bundle / (NAME + ".exe")
    if not exe.exists():
        print("FAIL: exe не найден: %s" % exe)
        return 1
    for rel in DATA_DIRS:
        src = ROOT / rel
        if not src.exists():
            print("WARN: нет %s — пропускаю" % rel)
            continue
        dst = bundle / rel
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", "ed.db", "region_*.json", "engineering"))
            # region_*.json — рантайм-кэш региона (TTL 6 ч, .gitignore): в дистрибутив
            # не включаем; регион синхронизируется при первом запуске (зонд покрытия)
            # engineering — data/engineering/ (справочник инженерных модификаций,
            # данные IP Frontier Developments, GAPS ED-32): в публичный бандл НЕ
            # включаем (вердикт 07 §2.2 мера 2; регрессия —
            # app/tests/test_engineering_dist_exclusion.py)
        print("ok: скопирован %s/" % rel)
    # (6) вердикт 03 §8.1 Г: покрытие ed.db — победитель копируется в бандл;
    # содержимое БД руками не редактируется (только ro-статистика выше).
    try:
        root_stats = read_eddb_stats(ROOT / "knowledge" / "ed.db")
        choice = choose_eddb(root_stats, old_eddb_stats)
        n1, d1 = root_stats
        n2, d2 = old_eddb_stats
        label = {"root": "корень", "dist": "предыдущий dist", "none": "нет"}[choice]
        print("ed.db покрытие: корень %s рынков (data_date %s) vs предыдущий dist "
              "%s (%s) — выбран: %s"
              % (n1 if n1 is not None else "—", d1 or "—",
                 n2 if n2 is not None else "—", d2 or "—", label))
        if choice == "none" or (choice == "dist" and old_eddb_tmp is None):
            print("WARN: ed.db недоступен (корень: %s, предыдущий dist: %s)"
                  % ("есть" if n1 is not None else "нет",
                     "есть" if n2 is not None else "нет"))
        else:
            src_db = (ROOT / "knowledge" / "ed.db") if choice == "root" else old_eddb_tmp
            dst_db = bundle / "knowledge" / "ed.db"
            dst_db.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_db, dst_db)
    finally:
        if old_eddb_tmp is not None:
            try:
                old_eddb_tmp.unlink()
            except OSError:
                pass
    if saved_settings is not None:
        dst_s = bundle / "app" / "settings.json"
        dst_s.parent.mkdir(parents=True, exist_ok=True)
        dst_s.write_bytes(saved_settings)
    if saved_sync:
        dst_j = bundle / "data" / "sync_state.json"
        try:
            cur = json.loads(dst_j.read_text(encoding="utf-8")) if dst_j.exists() else {}
        except Exception:
            cur = {}
        cur = merge_sync_state(saved_sync, cur)
        dst_j.write_text(json.dumps(cur, ensure_ascii=False, indent=2),
                         encoding="utf-8")
    # Рантайм-остатки тестовых запусков не должны попадать в дистрибутив:
    # .app.lock с чужого хоста молча завершает packaged-приложение с кодом 1
    # на ПК пользователя (инцидент 28.12.2026); логи — личный журнал запуска.
    stale_lock = bundle / ".app.lock"
    if stale_lock.exists():
        stale_lock.unlink()
        print("ok: удалён рантайм-лок .app.lock")
    for lg in (bundle / "logs").glob("*.log"):
        lg.unlink()
    (bundle / "logs").mkdir(exist_ok=True)
    # Метка сборки BUILD_INFO.json — после копирования ed.db и чистки
    # рантайм-остатков, перед финальными print (вердикт 03 §8.6 В).
    _write_build_info(bundle)
    print("=== дистрибутив готов ===")
    print(exe)
    print("Запуск: двойной клик по exe или %s" % exe)
    print("Данные рядом с exe: knowledge/ data/ tools/ guide/ logs/")
    return 0


if __name__ == "__main__":
    sys.exit(main())