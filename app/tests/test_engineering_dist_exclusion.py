# -*- coding: utf-8 -*-
"""Тест-ловушка регрессии: data/engineering/ НЕ копируется в бандл make_dist.py.

Вердикт 07 §2.2 мера 3 (владелец EXEC-07-DATA, §8): после прогона make_dist.py
в бандле НЕТ инженерного JSON — иначе мера 2 (ignore-паттерн `engineering`,
строки ~243-244) может молча сломаться при рефакторинге make_dist.py.

ПОЛНУЮ сборку НЕ запускаем (дорого и недопустимо в тесте): читаем
ignore-паттерн из исходника tools/build/make_dist.py через ast и имитируем
копирование data/ (и соседних DATA_DIRS) во временную папку тем же
shutil.copytree + shutil.ignore_patterns. Образец структуры —
app/tests/test_install_hygiene.py / app/tests/test_build_info.py.

Сеть не используется.

Запуск: python app/tests/test_engineering_dist_exclusion.py — exit 0/1.
"""
from __future__ import annotations

import ast
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAKE_DIST = ROOT / "tools" / "build" / "make_dist.py"

CHECKS = 0
FAILED = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global CHECKS, FAILED
    CHECKS += 1
    if cond:
        print("  OK   %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s %s" % (name, detail))


def extract_ignore_patterns(src: str) -> list:
    """Все строковые литералы вызовов shutil.ignore_patterns(...) в исходнике."""
    patterns = []
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "ignore_patterns":
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    patterns.append(arg.value)
    return patterns


def main() -> int:
    if not MAKE_DIST.is_file():
        print("FAIL: нет %s" % MAKE_DIST)
        return 1
    src = MAKE_DIST.read_text(encoding="utf-8")

    # 1. Ignore-паттерн содержит "engineering" (мера 2 вердикта §2.2).
    patterns = extract_ignore_patterns(src)
    check("в ignore_patterns(make_dist.py) есть паттерн 'engineering'",
          "engineering" in patterns, "паттерны: %r" % patterns)
    check("DATA_DIRS содержит 'data' (контекст копирования)",
          re.search(r"DATA_DIRS\s*=\s*\([^)]*\"data\"", src) is not None)

    # 2. Имитация копирования: data/engineering/ НЕ попадает в бандл,
    #    остальные файлы data/ — попадают (ловушка не «ломает» сборку молча).
    with tempfile.TemporaryDirectory(prefix="ed_dist_excl_") as td:
        fake_root = Path(td)
        (fake_root / "data" / "engineering").mkdir(parents=True)
        (fake_root / "data" / "engineering" / "engineering_modifications.json").write_text(
            "{}", encoding="utf-8")
        (fake_root / "data" / "sync_state.json").write_text("{}", encoding="utf-8")
        (fake_root / "data" / "economy").mkdir()
        (fake_root / "data" / "economy" / "systems.json").write_text("[]", encoding="utf-8")
        (fake_root / "knowledge").mkdir()
        (fake_root / "knowledge" / "ed.db").write_bytes(b"dumpy")
        (fake_root / "guide").mkdir()
        (fake_root / "guide" / "beginner-guide.html").write_text("<html>", encoding="utf-8")

        bundle = fake_root / "bundle"
        for rel in ("knowledge", "data", "guide"):
            srcdir = fake_root / rel
            dst = bundle / rel
            shutil.copytree(srcdir, dst,
                            ignore=shutil.ignore_patterns(*patterns))
        eng = bundle / "data" / "engineering"
        check("имитация: data/engineering/ ОТСУТСТВУЕТ в бандле", not eng.exists())
        check("имитация: data/sync_state.json скопирован",
              (bundle / "data" / "sync_state.json").is_file())
        check("имитация: data/economy/systems.json скопирован",
              (bundle / "data" / "economy" / "systems.json").is_file())
        check("имитация: knowledge/ed.db исключён (существующий паттерн не сломан)",
              not (bundle / "knowledge" / "ed.db").exists())
        check("имитация: guide/ скопирован",
              (bundle / "guide" / "beginner-guide.html").is_file())

    # 3. Сам датасет на месте (иначе ловушка проверялась бы нечем).
    check("data/engineering/engineering_modifications.json существует в проекте",
          (ROOT / "data" / "engineering" / "engineering_modifications.json").is_file())

    print("test_engineering_dist_exclusion: %d checks, %d провалов"
          % (CHECKS, FAILED))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())