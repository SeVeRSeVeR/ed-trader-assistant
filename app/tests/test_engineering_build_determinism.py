# -*- coding: utf-8 -*-
"""Тест детерминизма сборщика tools/build/build_engineering_dataset.py.

Вердикт 07 §5.1 / §3.3:
  - два прогона сборщика в режиме --input <фикстура> на одинаковый вход ->
    БАЙТОВО идентичный выход (filecmp, shallow=False);
  - перемешанный порядок записей входа (фиксированный seed random.Random) ->
    то же содержание (сортировка fdname + sort_keys в json.dump); единственное
    легитимное отличие — meta.input_sha256 (provenance-хеш БАЙТОВ файла
    входа: у перемешанного файла он другой) — проверяется отдельно;
  - сетевой режим при --input недостижим: сборщик не имеет сетевой ветки —
    статическая проверка исходника (нет imports requests/socket/urllib,
    нет urlopen);
  - временные метки в выводе — ТОЛЬКО из CLI-параметров (--commit-sha,
    --fetched-at; generated_at == fetched_at), внутри скрипта now() нет.

Фикстура app/tests/fixtures/engineering_sample/blueprints_sample.json
минимальна (5 записей из 81, дословно), GAPS ED-6 красная линия не
нарушается (репозиторий личный; публичная выкладка запрещена; при любой
публичной выкладке фикстура удаляется вместе с датасетом). Провенанс
фикстуры (§5.2 оговорка 2): EDCD/coriolis-data, commit
25e03553ca3b3f565859afd1cd7c03227793b170, input_sha256
cba5a11fc7728e0d1da63fcbbc8d9dfedf9fbc51c99692ee187c7bf0293b3fa1
(снимок 2026-04-24; записи извлечены из _scratch/night29-07-data/
blueprints.json — свежая загрузка 2026-12-29, SHA-256 сверен ЛИЧНО и
совпал с ожидаемым; побайтово идентичен копии _scratch/night29-07-p1/).

Дополнительно (если входной снимок на месте): пересборка из
_scratch/night29-07-data/blueprints.json с параметрами из meta закоммиченного
датасета должна воспроизвести его байт-в-байт (защита «ручное редактирование
выходного JSON ЗАПРЕЩЕНО», вердикт §3.3). При отсутствии снимка — SKIP.

Сеть не используется: сборщик по спецификации БЕЗ сети; подпроцессы
запускаются с таймаутом.

Запуск: python app/tests/test_engineering_build_determinism.py — exit 0/1.
"""
from __future__ import annotations

import filecmp
import hashlib
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "tools" / "build" / "build_engineering_dataset.py"
FIXTURE = ROOT / "app" / "tests" / "fixtures" / "engineering_sample" / "blueprints_sample.json"
COMMITTED = ROOT / "data" / "engineering" / "engineering_modifications.json"
SCRATCH_INPUT = ROOT / "_scratch" / "night29-07-data" / "blueprints.json"

CHECKS = 0
FAILED = 0
COMMIT_SHA = "25e03553ca3b3f565859afd1cd7c03227793b170"
FETCHED_AT = "2026-12-29"


def check(name: str, cond: bool, detail: str = "") -> None:
    global CHECKS, FAILED
    CHECKS += 1
    if cond:
        print("  OK   %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s %s" % (name, detail))


def run_builder(input_dir: Path, out_path: Path) -> int:
    cmd = [sys.executable, str(BUILDER),
           "--input", str(input_dir), "--out", str(out_path),
           "--commit-sha", COMMIT_SHA, "--fetched-at", FETCHED_AT]
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True,
                          text=True, encoding="utf-8", errors="replace",
                          timeout=120)
    if proc.returncode != 0:
        print(proc.stdout)
        print(proc.stderr)
    return proc.returncode


def make_input_dir(tmp: Path, blueprints: dict, tag: str) -> Path:
    indir = tmp / ("in_%s" % tag)
    indir.mkdir(parents=True, exist_ok=True)
    (indir / "blueprints.json").write_text(
        json.dumps(blueprints, ensure_ascii=False, indent=1), encoding="utf-8")
    return indir


def main() -> int:
    if not BUILDER.is_file():
        print("FAIL: нет сборщика %s" % BUILDER)
        return 1
    if not FIXTURE.is_file():
        print("FAIL: нет фикстуры %s" % FIXTURE)
        return 1
    sample = json.loads(FIXTURE.read_text(encoding="utf-8"))

    with tempfile.TemporaryDirectory(prefix="ed_eng_determinism_") as td:
        tmp = Path(td)
        # 1. Два прогона на одинаковый вход -> байт-идентичный выход.
        in_a = make_input_dir(tmp / "a", sample, "a")
        in_b = make_input_dir(tmp / "b", sample, "b")
        out1 = tmp / "out1.json"
        out2 = tmp / "out2.json"
        rc1 = run_builder(in_a, out1)
        rc2 = run_builder(in_b, out2)
        check("сборщик: rc=0 на прогонах 1-2", rc1 == 0 and rc2 == 0,
              "rc1=%d rc2=%d" % (rc1, rc2))
        if out1.is_file() and out2.is_file():
            check("два прогона байт-идентичны (filecmp)",
                  filecmp.cmp(str(out1), str(out2), shallow=False))
        else:
            check("выходные файлы созданы", False)

        # 2. Перемешанный порядок записей входа (фиксированный seed) -> тот же
        #    выход. Нюанс: meta.input_sha256 — provenance-хеш БАЙТОВ файла
        #    входа, у перемешанного файла он обязан отличаться; сравниваем
        #    содержание (blueprints + meta кроме input_sha256) и отдельно
        #    проверяем, что input_sha256 каждого прогона == SHA его входа.
        keys = list(sample.keys())
        random.Random(20261229).shuffle(keys)
        shuffled = {k: sample[k] for k in keys}
        in_c = make_input_dir(tmp / "c", shuffled, "c")
        out3 = tmp / "out3.json"
        rc3 = run_builder(in_c, out3)
        check("сборщик: rc=0 на прогоне с перемешанным входом", rc3 == 0)
        if out1.is_file() and out3.is_file():
            d1 = json.loads(out1.read_text(encoding="utf-8"))
            d3 = json.loads(out3.read_text(encoding="utf-8"))
            check("перемешанный порядок входа -> тот же список blueprints",
                  d1.get("blueprints") == d3.get("blueprints"))
            m1 = dict(d1.get("meta", {}))
            m3 = dict(d3.get("meta", {}))
            h1 = m1.pop("input_sha256", None)
            h3 = m3.pop("input_sha256", None)
            check("перемешанный порядок входа -> та же meta (кроме input_sha256)",
                  m1 == m3)
            sha_a = hashlib.sha256((in_a / "blueprints.json").read_bytes()).hexdigest()
            sha_c = hashlib.sha256((in_c / "blueprints.json").read_bytes()).hexdigest()
            check("meta.input_sha256 каждого прогона == SHA байтов его входа",
                  h1 == [sha_a] and h3 == [sha_c],
                  "h1=%r h3=%r sha_a=%s sha_c=%s" % (h1, h3, sha_a[:12], sha_c[:12]))

        # 3. Временные метки только из CLI (now() внутри нет).
        if out1.is_file():
            meta = json.loads(out1.read_text(encoding="utf-8")).get("meta", {})
            check("meta.commit_sha == CLI --commit-sha",
                  meta.get("commit_sha") == COMMIT_SHA)
            check("meta.fetched_at == CLI --fetched-at",
                  meta.get("fetched_at") == FETCHED_AT)
            check("meta.generated_at == fetched_at (не now())",
                  meta.get("generated_at") == FETCHED_AT)

    # 4. Сетевая ветка сборщика недостижима при --input (статика исходника).
    src = BUILDER.read_text(encoding="utf-8")
    banned = re.findall(r"^\s*(?:import|from)\s+(requests|socket|urllib)\b", src, re.M)
    check("сборщик не импортирует requests/socket/urllib", not banned, str(banned))
    check("в исходнике сборщика нет urlopen", "urlopen" not in src)
    check("в исходнике сборщика нет now()/datetime-timestamp в теле",
          not re.search(r"datetime\.now|time\.time\(\)|date\.today", src))

    # 5. Если входной снимок на месте — воспроизводимость закоммиченного датасета.
    if SCRATCH_INPUT.is_file() and COMMITTED.is_file():
        meta = json.loads(COMMITTED.read_text(encoding="utf-8")).get("meta", {})
        sha_input = hashlib.sha256(SCRATCH_INPUT.read_bytes()).hexdigest()
        check("meta.input_sha256 закоммиченного датасета == SHA снимка _scratch",
              sha_input in (meta.get("input_sha256") or []))
        with tempfile.TemporaryDirectory(prefix="ed_eng_repro_") as td2:
            indir = Path(td2) / "in"
            indir.mkdir()
            shutil.copyfile(SCRATCH_INPUT, indir / "blueprints.json")
            out = Path(td2) / "repro.json"
            cmd = [sys.executable, str(BUILDER), "--input", str(indir),
                   "--out", str(out),
                   "--commit-sha", str(meta.get("commit_sha", COMMIT_SHA)),
                   "--fetched-at", str(meta.get("fetched_at", FETCHED_AT)),
                   "--dataset-date", str(meta.get("dataset_date", "2026-04-24"))]
            proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True,
                                  text=True, encoding="utf-8", errors="replace",
                                  timeout=120)
            check("пересборка из _scratch-снимка: rc=0", proc.returncode == 0,
                  proc.stderr[-300:] if proc.stderr else "")
            if out.is_file():
                check("пересборка БАЙТОВО воспроизводит закоммиченный датасет "
                      "(ручное редактирование запрещено, вердикт §3.3)",
                      filecmp.cmp(str(out), str(COMMITTED), shallow=False))
    else:
        print("  SKIP воспроизводимость закоммиченного датасета "
              "(нет %s или %s)" % (SCRATCH_INPUT, COMMITTED))

    print("test_engineering_build_determinism: %d checks, %d провалов"
          % (CHECKS, FAILED))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())