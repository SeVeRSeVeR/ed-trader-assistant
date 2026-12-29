# -*- coding: utf-8 -*-
"""Детерминированный сборщик справочного датасета инженерных модификаций.

Спецификация — вердикт 07 §3.3 (instructions/2026-12-29/reports/
07-engineering-consensus.md, СТАТУС CONSENSUS_REACHED):
  --input <dir>     каталог с сырыми снимками источника (нужен
                    modifications/blueprints.json; скачивание — ОТДЕЛЬНЫЙ шаг
                    в _scratch/, сборщик НЕ ходит в сеть);
  --out <path>      путь выходного JSON;
  --commit-sha      commit coriolis-data (явный CLI-параметр, НЕ now());
  --fetched-at      дата снятия снимка (явный CLI-параметр, НЕ now());
  --dataset-date    (опционально) дата данных commit-а, по умолчанию
                    2026-04-24 — факт вердикта §6 для commit 25e0355...

Выход: data/engineering/engineering_modifications.json + печать SHA-256
результата в stdout. Детерминизм: json.dump(sort_keys=True, indent=2,
ensure_ascii=False); никаких internal-timestamps (единственные временные
метки — CLI-параметры fetched_at/dataset_date); blueprints сортируются по
fdname, eddb_groups — сортированный список. Одинаковый вход + одинаковые
параметры -> БАЙТОВО идентичный выход. Ручное редактирование выходного
JSON ЗАПРЕЩЕНО (вердикт §3.3).

eddb_groups — маппинг source `modulename` на `modules.grp` ed.db
(таблица P1 r1 §4.1, SQL-проверка 2026-12-29; ed.db открывается СТРОГО
mode=ro и закрывается). Special-case (вердикт §3.1, binding):
  - Bulkheads/Armour -> ["ship_bulkheads"] (таблица ed.db, не modules.grp);
  - Weapon -> флаг "generic_weapon": true (решение исполнителя: флаг
    вместо перечня 43 hardpoint grp; тест целостности проверяет
    «grp существует в modules.grp ЛИБО запись помечена универсальной»).
Значения features копируются из источника ДОСЛОВНО, без конвертации
(вердикт §3.1 OI-3); порядок границ пар НЕ min/max — НЕ сортируется.

ED-35 (GAPS, решение EXEC-F3 2026-12-29): дубль fdname Weapon_Overcharged
в источнике (ключи MC_Overcharged id 88 и Weapon_Overcharged id 103) НЕ
дедуплицируется — это ДВЕ РАЗНЫЕ игровые модификации с общим journal-
символом: Multi-cannon-вариант имеет штраф Clip Size (-0.03..-0.15 g1-g5),
общий вариант — нет; сверка EDCommons (файл meta.cross_check, in-game
4.5.x): Clip Size только у Multi-cannon из 7 типов оружия. Задокументировано
в meta.known_discrepancies; сборщик печатает INFO о дублях fdname в stdout.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EDDB_PATH = ROOT / "knowledge" / "ed.db"
INPUT_FILENAME = "blueprints.json"
INPUT_LABEL = "modifications/blueprints.json"

# --- meta: дословные строки вердикта 07 (§2.4 source_license, §3 scope и др.) ---

SOURCE_LICENSE = (
    "Frontier Developments plc: All Data and associated JSON files are "
    "intellectual property and copyright of Frontier Developments plc "
    "(EDCD/coriolis-data LICENSE.md, "
    "https://github.com/EDCD/coriolis-data/blob/master/LICENSE.md, "
    "read 2026-12-29; repo license: NOASSERTION). This file is a minimal "
    "derived reference slice for PERSONAL/LOCAL use only. Public "
    "redistribution of this dataset, and any installer or build containing "
    "engineering numbers derived from it, is PROHIBITED until written "
    "permission of Frontier Developments plc (GAPS ED-6 red line; ED-32)."
)

PURPOSE = ("Справочные диапазоны инженерных модификаций. "
           "БЕЗ пересчёта характеристик фита (OI-6).")

SCOPE = ("81 blueprint coriolis-data (грейды 1-5; исключения: ShieldCellBank_* 1-4, "
         "три Ammo capacity — только 1, CargoRack_IncreasedCapacity — только 5). "
         "НЕ покрыто: Guardian/merc-модификации; наборы по данным Inara "
         "(2026-12-29, [не проверено] в игре): Power Plant 'Heat Efficient', "
         "DSS 'Long range detailed', MRP 'Heavy Duty'.")

SINGLE_SOURCE_NOTICE = (
    "Односторонний источник: третий независимый числовой источник недоступен "
    "(Fandom/Wayback — недоступны, 2026-12-29). Частичная сверка с EDCommons "
    "(in-game 4.5.x, 2026-12-21) по 14 из 81 blueprint: значения = "
    "max-границы coriolis. Полный текст пометки в UI обязателен (OI-5).")

CROSS_CHECK = {
    "source": "uruskan/EDCommons facts/blueprints.json",
    "commit_sha": "23f856add5e90a83571d1d03bd0045c224290b72",
    "date": "2026-12-21",
    "input_sha256": "991310a8e310af13a1cf711bfe7fcb2a6541319663456114a45e1a5312dd3a56",
    "role": ("только офлайн-сверка (compare_sources.py); НЕ источник значений "
             "датасета (license=null, OI-4)"),
    "coverage": "14 из 81 blueprint",
}

KNOWN_DISCREPANCIES = [
    {
        "blueprint": "ShieldGenerator_Reinforced",
        "issue": ("thermres: coriolis [0,0.045]..[0.135,0.165] (бонус) vs "
                  "EDCommons 'Thermal Resistance' -4%..-9% (штраф, g3-g5); "
                  "All Resistances округлены вверх"),
        "status": ("unresolved; в UI по этой модификации обязательна пометка "
                   "расхождения (OI-2)"),
    },
    {
        "blueprint": "Weapon_Overcharged",
        "issue": ("дубль fdname в источнике coriolis-data — СОЗНАТЕЛЬНО "
                  "сохранён, НЕ дедуплицирован (GAPS ED-35, решение EXEC-F3 "
                  "2026-12-29): это ДВЕ РАЗНЫЕ игровые модификации с общим "
                  "journal-символом. Запись с ключом источника "
                  "MC_Overcharged (id 88) — вариант Multi-cannon со "
                  "штрафом Clip Size (coriolis clip -0.03..-0.15, g1-g5); "
                  "запись с ключом Weapon_Overcharged (id 103) — общий "
                  "вариант без clip. Сверка EDCommons (файл meta.cross_check, "
                  "in-game 4.5.x, 2026-12-21): 7 записей оружия с символом "
                  "Weapon_Overcharged, Clip Size только у Multi-cannon "
                  "(-3%..-15%); остальные поля (damage/distdraw/thermload/"
                  "components) двух записей coriolis идентичны. "
                  "Дедупликация потеряла бы один из реальных вариантов или "
                  "неверно применила clip ко всему оружию."),
        "status": ("сохранено дословно (вердикт 07 §3.1 «данные НЕ правим»); "
                   "UI-справка показывает обе записи — это два разных "
                   "варианта модификации, а не ошибка датасета"),
    },
    {
        "blueprint": "*",
        "issue": ("семантика features не документирована источником: mass — "
                  "смешанные единицы (доли или тонны), rof — конвенция знака "
                  "coriolis vs EDCommons"),
        "status": "показывать сырые [min,max] без конвертации (OI-3)",
    },
]

BUILDER_LABEL = ("tools/build/build_engineering_dataset.py "
                 "(детерминированный, спецификация вердикта 07 §3.3)")

DEFAULT_DATASET_DATE = "2026-04-24"  # дата данных commit 25e0355 (вердикт §6)

# --- маппинг modulename -> имя modules в ed.db (P1 r1 §4.1, SQL-проверено) ---
# Ключи — lower() имён источника (coriolis `modulename`, включая опечатку
# источника «Auto field mainentance unit» — НЕ исправляется в данных, §3.1).
ALIAS_TO_EDDB_NAME = {
    "frame shift drive": "Frame Shift Drive",
    "fsd": "Frame Shift Drive",
    "frame shift drive interdictor": "Frame Shift Drive Interdictor",
    "fsdi": "Frame Shift Drive Interdictor",
    "shield generator": "Shield Generator",
    "shields": "Shield Generator",
    "shield booster": "Shield Booster",
    "shield cell bank": "Shield Cell Bank",
    "scb": "Shield Cell Bank",
    "power distributor": "Power Distributor",
    "distributor": "Power Distributor",
    "power plant": "Power Plant",
    "thrusters": "Thrusters",
    "engines": "Thrusters",
    "sensors": "Sensors",
    "detailed surface scanner": "Detailed Surface Scanner",
    "dss": "Detailed Surface Scanner",
    "hull reinforcement": "Hull Reinforcement Package",
    "hull reinforcement package": "Hull Reinforcement Package",
    "hrp": "Hull Reinforcement Package",
    "life support": "Life Support",
    "fuel scoop": "Fuel Scoop",
    "cargo rack": "Cargo Rack",
    "expanded capacity cargo rack": "Cargo Rack",
    "refinery": "Refinery",
    "collector limpet controller": "Collector Limpet Controller",
    "fuel transfer limpet controller": "Fuel Transfer Limpet Controller",
    "hatch breaker limpet controller": "Hatch Breaker Limpet Controller",
    "prospector limpet controller": "Prospector Limpet Controller",
    "point defence": "Point Defence",
    "chaff launcher": "Chaff Launcher",
    "heat sink launcher": "Heat Sink Launcher",
    "wake scanner": "Frame Shift Wake Scanner",
    "frame shift wake scanner": "Frame Shift Wake Scanner",
    "kill warrant scanner": "Kill Warrant Scanner",
    "kws": "Kill Warrant Scanner",
    "cargo scanner": "Cargo Scanner",
    "electronic counter measures": "Electronic Countermeasure",
    "ecm": "Electronic Countermeasure",
    "auto field mainentance unit": "Auto Field-Maintenance Unit",
    "afmu": "Auto Field-Maintenance Unit",
}
# special-case (вердикт §3.1): брони корпуса живут в таблице ship_bulkheads
BULKHEAD_ALIASES = {"bulkheads", "armour"}
# пробелы маппинга (P1 r1 §4.1, GAPS-7): аналога в ed.db modules нет
KNOWN_UNMAPPED = {"manifest scanner"}# --- загрузка снимка источника и маппинг групп ---

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_module_grp_map(eddb_path: Path) -> dict:
    """lower(name modules.name) -> множество grp. ed.db СТРОГО mode=ro."""
    con = sqlite3.connect("file:%s?mode=ro" % eddb_path.as_posix(), uri=True)
    try:
        rows = con.execute("SELECT DISTINCT name, grp FROM modules").fetchall()
    finally:
        con.close()
    grp_map = {}
    for name, grp in rows:
        if not name or not grp:
            continue
        grp_map.setdefault(name.lower(), set()).add(grp)
    return grp_map


def resolve_eddb_groups(modulename, grp_map):
    """(eddb_groups, generic_weapon, unmapped) по source `modulename` (массив).

   Weapon -> generic_weapon=True, eddb_groups пусто (вердикт §3.1: флаг ИЛИ
    перечень hardpoint grp — выбран флаг, решение исполнителя с тестом
    целостности). Bulkheads/Armour -> ["ship_bulkheads"].
    """
    groups = set()
    generic = False
    unmapped = []
    for raw_name in modulename:
        key = raw_name.lower()
        if key in BULKHEAD_ALIASES:
            groups.add("ship_bulkheads")
        elif key == "weapon":
            generic = True
        elif key in KNOWN_UNMAPPED:
            unmapped.append(raw_name)
        else:
            eddb_name = ALIAS_TO_EDDB_NAME.get(key, raw_name)
            grps = grp_map.get(eddb_name.lower())
            if grps:
                groups.update(grps)
            else:
                unmapped.append(raw_name)
    return sorted(groups), generic, unmapped


def build_dataset(input_dir: Path, commit_sha: str, fetched_at: str,
                  dataset_date: str) -> dict:
    src_path = input_dir / INPUT_FILENAME
    if not src_path.is_file():
        raise SystemExit("FAIL: нет входного файла %s" % src_path)
    blueprints = json.loads(src_path.read_text(encoding="utf-8"))
    if not isinstance(blueprints, dict) or not blueprints:
        raise SystemExit("FAIL: %s — ожидался непустой dict blueprints" % src_path)
    grp_map = load_module_grp_map(ROOT / "knowledge" / "ed.db")

    out_blueprints = []
    all_unmapped = set()
    n_generic = 0
    for fdname in sorted(blueprints):
        rec = blueprints[fdname]
        groups, generic, unmapped = resolve_eddb_groups(
            rec.get("modulename", []), grp_map)
        all_unmapped.update(unmapped)
        if generic:
            n_generic += 1
        item = {
            "fdname": rec.get("fdname", fdname),
            "name": rec.get("name"),
            "module_names": rec.get("modulename"),
            "eddb_groups": groups,
            "grades": rec.get("grades"),
        }
        if generic:
            item["generic_weapon"] = True
        out_blueprints.append(item)

    meta = {
        "schema_version": 1,
        "dataset_kind": "engineering_modifications_reference",
        "purpose": PURPOSE,
        "personal_use_only": True,
        "source_repo": "https://github.com/EDCD/coriolis-data",
        "source_url": ("https://raw.githubusercontent.com/EDCD/coriolis-data/"
                       "master/modifications/blueprints.json"),
        "source_license": SOURCE_LICENSE,
        "source_license_url": ("https://raw.githubusercontent.com/EDCD/coriolis-data/"
                               "master/LICENSE.md"),
        "dataset_date": dataset_date,
        "commit_sha": commit_sha,
        "fetched_at": fetched_at,
        "input_sha256": [sha256_file(src_path)],
        "input_files": ["%s (%d bytes)" % (INPUT_LABEL, src_path.stat().st_size)],
        "scope": SCOPE,
        "single_source_notice": SINGLE_SOURCE_NOTICE,
        "cross_check": CROSS_CHECK,
        "known_discrepancies": KNOWN_DISCREPANCIES,
        "builder": BUILDER_LABEL,
        "generated_at": fetched_at,
    }
    print("blueprints: %d (generic_weapon: %d)" % (len(out_blueprints), n_generic))
    fd_counts: dict = {}
    for item in out_blueprints:
        fd = str(item.get("fdname") or "")
        fd_counts[fd] = fd_counts.get(fd, 0) + 1
    dups = sorted(k for k, v in fd_counts.items() if v > 1)
    if dups:
        print("INFO: дубль fdname (%s) — сохранён СОЗНАТЕЛЬНО: две разные "
              "игровые модификации с общим journal-символом (Multi-cannon с "
              "clip vs общий вариант), см. meta.known_discrepancies "
              "(GAPS ED-35, EXEC-F3)" % ", ".join(dups))
    if all_unmapped:
        print("WARN: unmapped modulename (нет в ed.db modules, P1 r1 §4.1/GAPS-7): %s"
              % ", ".join(sorted(all_unmapped)))
    return {"meta": meta, "blueprints": out_blueprints}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Сборщик data/engineering/engineering_modifications.json "
                    "(вердикт 07 §3.3; БЕЗ сети, БЕЗ now())")
    ap.add_argument("--input", required=True,
                    help="каталог с сырыми снимками источника (нужен blueprints.json)")
    ap.add_argument("--out", required=True, help="путь выходного JSON")
    ap.add_argument("--commit-sha", required=True, dest="commit_sha",
                    help="commit coriolis-data (источник снимка)")
    ap.add_argument("--fetched-at", required=True, dest="fetched_at",
                    help="дата снятия снимка (YYYY-MM-DD)")
    ap.add_argument("--dataset-date", dest="dataset_date",
                    default=DEFAULT_DATASET_DATE,
                    help="дата данных commit-а (по умолчанию %s — вердикт §6)"
                         % DEFAULT_DATASET_DATE)
    args = ap.parse_args(argv)

    dataset = build_dataset(Path(args.input), args.commit_sha, args.fetched_at,
                            args.dataset_date)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(dataset, sort_keys=True, indent=2, ensure_ascii=False)
    out_path.write_text(text + "\n", encoding="utf-8", newline="\n")
    print("written: %s" % out_path)
    print("sha256: %s" % hashlib.sha256(
        (text + "\n").encode("utf-8")).hexdigest())
    return 0


if __name__ == "__main__":
    sys.exit(main())