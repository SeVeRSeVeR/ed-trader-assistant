# -*- coding: utf-8 -*-
"""Регресс-тест «гигиены установки» (инцидент 28.12.2026, ПК пользователя).

Симптом: packaged-приложение на чужом ПК завершалось молча с кодом 1 —
в переносную папку попал .app.lock (singleton QLockFile), созданный на
ДРУГОМ хосте; QLockFile считает чужой лок занятым навсегда, а main()
выходил из-за него ДО инициализации логирования (пустой logs/app.log).

Проверки:
1. app/main.py: configure_logging() вызывается РАНЬШЕ acquire_singleton(),
   а ветка «лок занят» логирует причину (не молчаливый return 1);
2. tools/build/make_installer.py: clean_dist_runtime() удаляет .app.lock
   и logs/*.log, не трогая остальные файлы папки;
3. tools/build/make_dist.py: в тексте сборки есть очистка .app.lock и
   логов из дистрибутива;
4. tools/build/make_dist.py: merge_sync_state() — по ключу побеждает запись
   с более свежим last_sync (инцидент 28.12.2026: сборка затирала свежее
   dist-состояние проектным старым).

Запуск: python app/tests/test_install_hygiene.py — exit 0 при зелёных
проверках.
"""
from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parents[2]
CHECKS = 0
FAILED = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global CHECKS, FAILED
    CHECKS += 1
    if cond:
        print(f"  OK   {name}")
    else:
        FAILED += 1
        print(f"  FAIL {name} {detail}")


def main() -> int:
    src = (ROOT / "app" / "main.py").read_text(encoding="utf-8")

    # 1. Порядок инициализации в main(): логирование до singleton'а.
    m = re.search(r"def main\(.*?\n(?=\ndef |\nclass |\nif __name__)", src, re.S)
    body = m.group(0) if m else ""
    i_log = body.find("configure_logging()")
    i_lock = body.find("acquire_singleton()")
    check("main(): configure_logging найден", i_log >= 0)
    check("main(): acquire_singleton найден", i_lock >= 0)
    check("configure_logging РАНЬШЕ acquire_singleton",
          0 <= i_log < i_lock, f"log={i_log} lock={i_lock}")
    check("ветка «лок занят» логирует причину",
          re.search(r"if lock is None:\s*\n\s*log\.error", body) is not None)
    check("нет молчаливого «return 1» без лога в ветке лока",
          "if lock is None:\n        return 1" not in body)

    # 2. clean_dist_runtime() в make_installer.py.
    sys.path.insert(0, str(ROOT / "tools" / "build"))
    try:
        import make_installer  # type: ignore
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td)
            (bundle / "logs").mkdir()
            (bundle / "_internal").mkdir()
            (bundle / ".app.lock").write_text("OTHERHOST user 1 1 0")
            (bundle / "logs" / "app.log").write_text("x")
            (bundle / "logs" / "keep.txt").write_text("keep")
            (bundle / "_internal" / "a.dll").write_bytes(b"\x00")
            removed = make_installer.clean_dist_runtime(bundle)
            check("clean_dist_runtime: .app.lock удалён",
                  not (bundle / ".app.lock").exists())
            check("clean_dist_runtime: logs/*.log удалён",
                  not (bundle / "logs" / "app.log").exists())
            check("clean_dist_runtime: logs/keep.txt сохранён",
                  (bundle / "logs" / "keep.txt").exists())
            check("clean_dist_runtime: _internal не тронут",
                  (bundle / "_internal" / "a.dll").exists())
            check("clean_dist_runtime: возвращает список удалённых",
                  isinstance(removed, list) and len(removed) == 2)
    finally:
        sys.path.remove(str(ROOT / "tools" / "build"))
        sys.modules.pop("make_installer", None)

    # 3. make_dist.py: защитная очистка рантайм-остатков.
    md = (ROOT / "tools" / "build" / "make_dist.py").read_text(encoding="utf-8")
    check("make_dist: очистка .app.lock присутствует",
          ".app.lock" in md and "unlink" in md)
    check("make_dist: очистка logs/*.log присутствует",
          re.search(r"logs.*glob\(\"\*\.log\"\)|glob\('\*\.log'\)", md) is not None)

    # 4. make_dist.merge_sync_state(): по ключу побеждает более свежий
    # last_sync (инцидент 28.12.2026: сборка затирала свежее dist-состояние
    # проектным старым — баннер «Экономика: устарело» на старте приложения).
    sys.path.insert(0, str(ROOT / "tools" / "build"))
    try:
        import make_dist  # type: ignore
        saved = {
            "spansh_economy": {"status": "ok",
                               "last_sync": "2026-12-28T12:09:39Z",
                               "data_date": "2026-12-28T12:01:21Z"},
            "edsm_region": {"status": "ok",
                            "last_sync": "2026-12-27T16:56:20Z"},
            "ed_commons_ships": {"status": "ok",
                                 "last_sync": "2026-12-26T00:00:00Z"},
            "fast_economy": {"status": "ok"},
        }
        cur = {
            "spansh_economy": {"status": "ok",
                               "last_sync": "2026-12-27T03:42:34Z",
                               "data_date": "2026-12-27T03:35:56Z"},
            "ed_commons_ships": {"status": "ok",
                                 "last_sync": "2026-12-28T11:56:00Z"},
            "ed_db": {"status": "ok", "last_sync": "2026-12-28T11:56:21Z"},
        }
        merged = make_dist.merge_sync_state(saved, cur)
        check("merge: свежее last_sync побеждает (spansh_economy из saved)",
              merged["spansh_economy"].get("data_date") == "2026-12-28T12:01:21Z")
        check("merge: старый saved проигрывает свежим cur (ed_commons_ships)",
              merged["ed_commons_ships"].get("last_sync") == "2026-12-28T11:56:00Z")
        check("merge: edsm_region безусловно из saved",
              merged["edsm_region"].get("last_sync") == "2026-12-27T16:56:20Z")
        check("merge: ключ только в saved сохраняется (fast_economy)",
              "fast_economy" in merged)
        check("merge: ключ только в cur сохраняется (ed_db)",
              merged["ed_db"].get("last_sync") == "2026-12-28T11:56:21Z")
        check("merge: saved без last_sync проигрывает датированному cur",
              make_dist.merge_sync_state(
                  {"x": {"status": "ok"}},
                  {"x": {"status": "ok", "last_sync": "2026-12-28T00:00:00Z"}},
              )["x"].get("last_sync") == "2026-12-28T00:00:00Z")
    finally:
        sys.path.remove(str(ROOT / "tools" / "build"))
        sys.modules.pop("make_dist", None)

    print(f"Итого проверок: {CHECKS}, провалено: {FAILED}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())