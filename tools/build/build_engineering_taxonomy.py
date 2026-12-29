# -*- coding: utf-8 -*-
"""Детерминированный сборщик таксономии применения инженерных модификаторов.

Задача N6 (вечерний batch 2026-12-29, план _expert_reports/evening-n6-analysis.md
§5 п.1): минимальный производный срез coriolis-data `modifications/modifications.json`
(59 записей id/name/type/method/higherbetter) в постоянный `data/engineering/` —
временные дампы `_scratch/night29-07-p2/` могут быть очищены, а калькулятор
`app/engineering_calc.py` должен иметь постоянный источник семантики применения.

Спецификация (те же правила, что и build_engineering_dataset.py, вердикт 07 §3.3):
  --input <dir>      каталог с сырым снимком источника (нужен modifications.json;
                     скачивание — ОТДЕЛЬНЫЙ шаг в _scratch/, сборщик НЕ ходит в сеть);
  --out <path>       путь выходного JSON;
  --commit-sha       commit coriolis-data (явный CLI-параметр, НЕ now());
  --generated-at     дата генерации (явный CLI-параметр, НЕ now());
  --dataset-date     (опционально) дата данных commit-а, по умолчанию 2026-04-24.

Выход: data/engineering/modifications_taxonomy.json + печать SHA-256 в stdout.
Детерминизм: json.dump(sort_keys=True, indent=2, ensure_ascii=False); никаких
internal-timestamps; одинаковый вход + одинаковые параметры -> БАЙТОВО
идентичный выход. Ручное редактирование выходного JSON ЗАПРЕЩЕНО (вердикт 07 §3.3).

ГРАБЛИ источника (замер P2, _expert_reports/night29-07-p2-r1.md §2; закреплены
в meta.notes выходного файла):
  - в таксономии ДВЕ записи с name='damage': ключ 'damage' (id=5,
    percentage/multiplicative — правильная для расчёта) и ключ 'damagedist'
    (id=40, object/overwrite, hidden — ДРУГАЯ модификация). Потребитель должен
    маппить по КЛЮЧУ словаря (имени фичи), НИКОГДА по полю name;
  - часть записей (causres, maxfuel, regen, …) не используется ни одним
    blueprint-фичей датасета — это норма, срез сохраняется целиком.

Лицензионная схема (a) (GAPS ED-6 красная линия / ED-32): числа — IP Frontier
Developments, только личная сборка; dist-игнор `engineering` в
tools/build/make_dist.py покрывает data/engineering/*.json ЦЕЛИКОМ (новый файл
автоматически исключается из публичного бандла).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INPUT_FILENAME = "modifications.json"
INPUT_LABEL = "modifications/modifications.json"
DEFAULT_OUT = ROOT / "data" / "engineering" / "modifications_taxonomy.json"

# Лицензионная строка — дословно из meta датасета
# data/engineering/engineering_modifications.json (та же схема (a)).
SOURCE_LICENSE = (
    "Frontier Developments plc: All Data and associated JSON files are "
    "intellectual property and copyright of Frontier Developments plc "
    "(EDCD/coriolis-data LICENSE.md, "
    "https://github.com/EDCD/coriolis-data/blob/master/LICENSE.md, "
    "read 2026-12-29; repo license: NOASSERTION). This file is a minimal "
    "derived taxonomy slice for PERSONAL/LOCAL use only. Public "
    "redistribution of this file, and any installer or build containing "
    "engineering numbers derived from it, is PROHIBITED until written "
    "permission of Frontier Developments plc (GAPS ED-6 red line; ED-32).")

NOTES = [
    ("Маппинг делать по КЛЮЧУ словаря (имени фичи), НЕ по полю name: в "
     "источнике ДВЕ записи с name='damage' — ключ 'damage' (id=5, "
     "percentage/multiplicative, используется blueprint-фичами) и ключ "
     "'damagedist' (id=40, object/overwrite, hidden, ДРУГАЯ модификация). "
     "Замер P2 2026-12-29."),
    ("Семантика применения — coriolis src/app/shipyard/Module.js:_getModifiedValue "
     "(строки 240-286 дампа master 68c042ca6e): additive result+mod; overwrite "
     "mod; shieldboost/hullboost композиция (1+result)*(1+mod)-1 (267-268); "
     "rof инверсия интервала mod'=1/(1+mod)-1 (272-275); по умолчанию "
     "multiplicative result*(1+mod); burst/burstrof без базы = mod (277-280). "
     "Сопротивления масштабируются от остатка базы (90-94)."),
    ("Часть записей таксономии (causres, chargetime, damagedist, jumpboost, "
     "maxangle, maxfuel, maxmass, minmass, protection, regen, scanrange, "
     "scanrate, shield, shieldaddition) не используется ни одним "
     "blueprint-фичей датасета — срез сохраняется целиком (норма)."),
    ("Значения features в датасете blueprints.json — уже доли/абсолютные "
     "числа (деление ×10000/×100 из UI coriolis к dat-значениям НЕ применяется)."),
]


def build(input_dir: Path, commit_sha: str, generated_at: str,
          dataset_date: str) -> dict:
    src = input_dir / INPUT_FILENAME
    raw = src.read_bytes()
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or not data:
        raise SystemExit("FAIL: %s — ожидался непустой словарь записей" % src)
    modifications: dict = {}
    for key, entry in data.items():
        if not isinstance(key, str) or not isinstance(entry, dict):
            raise SystemExit("FAIL: некорректная запись таксономии: %r" % (key,))
        missing = {"name", "type", "method"} - set(entry)
        if missing:
            raise SystemExit("FAIL: в записи %r нет полей %s" % (key, sorted(missing)))
        out_entry = {
            "id": entry.get("id"),
            "name": str(entry.get("name")),
            "type": str(entry.get("type")),
            "method": str(entry.get("method")),
            "higherbetter": bool(entry.get("higherbetter")),
        }
        if entry.get("hidden"):
            out_entry["hidden"] = True
        modifications[key] = out_entry
    return {
        "modifications": modifications,
        "meta": {
            "builder": ("tools/build/build_engineering_taxonomy.py "
                        "(детерминированный сборщик; выходной JSON не править "
                        "вручную — вердикт 07 §3.3)"),
            "commit_sha": commit_sha,
            "dataset_date": dataset_date,
            "dataset_kind": "engineering_modifications_taxonomy",
            "fetched_at": generated_at,
            "generated_at": generated_at,
            "input_files": ["%s (%d bytes)" % (INPUT_LABEL, len(raw))],
            "input_sha256": [hashlib.sha256(raw).hexdigest()],
            "known_limitations": NOTES,
            "notes": NOTES,
            "personal_use_only": True,
            "purpose": ("Таксономия применения инженерных модификаторов "
                        "(type/method) для калькулятора app/engineering_calc.py "
                        "(задача N6, вечерний batch 2026-12-29)."),
            "schema_version": 1,
            "source_license": SOURCE_LICENSE,
            "source_license_url": ("https://raw.githubusercontent.com/"
                                   "EDCD/coriolis-data/master/LICENSE.md"),
            "source_repo": "https://github.com/EDCD/coriolis-data",
            "source_url": ("https://raw.githubusercontent.com/EDCD/"
                           "coriolis-data/master/modifications/modifications.json"),
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--input", required=True,
                    help="каталог с сырым снимком modifications.json")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--commit-sha", required=True,
                    help="commit coriolis-data (явный параметр)")
    ap.add_argument("--generated-at", required=True, help="дата генерации (ГГГГ-ММ-ДД)")
    ap.add_argument("--dataset-date", default="2026-04-24",
                    help="дата данных commit-а (по умолчанию 2026-04-24)")
    args = ap.parse_args()
    result = build(Path(args.input), args.commit_sha, args.generated_at,
                   args.dataset_date)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(result, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    out_path.write_text(text, encoding="utf-8")
    print("OK: %s (%d записей таксономии)"
          % (out_path, len(result["modifications"])))
    print("SHA-256: %s" % hashlib.sha256(text.encode("utf-8")).hexdigest())
    return 0


if __name__ == "__main__":
    sys.exit(main())