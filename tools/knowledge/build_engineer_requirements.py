"""Генератор датасета требований инженеров: data/engineer_requirements.json
(заказ F2-A, instructions/2027-01-02-followup/PLAN.md §F2-A, 2027-01-02).

НАЗНАЧЕНИЕ. Датасет — статические требования для трекера разблокировки
инженеров (app/engineer_tracker.py): расположение инженера, условия
приглашения, unlock-задача (предметы/кредиты/ваучеры), специализации с
максимальными Grade, глобальные правила грейдов (пороги прибыли, rolls,
лимиты хранения материалов).

ИСТОЧНИК ИСТИНЫ. knowledge/engineers.md (сводка) и детальные таблицы в
_expert_reports/night-04a-engineers-mechanics.md §1.1 (25 ship) и §3.1
(13 on-foot) — транскрибированы в константы SHIP_ENGINEERS / ONFOOT_ENGINEERS
дословно (условия/специализации — дословный русский текст таблицы 04a).
Идентификаторы EngineerID и system_address/market_id — FDevIDs engineers.csv
(github.com/EDCD/FDevIDs, push репо 2026-12-12; скачан 2027-01-02, 38 строк).
Категории материалов (Raw/Manufactured/Encoded) для резолвящихся имён
подтягиваются из data/fdevids/material.csv через app.material_catalog на
сборке; нерезолвящиеся помечаются category='Unknown' + in_catalog=false.
Выдуманных чисел нет: каждое число имеет источник в таблицах S1/S5 (04a);
спорные значения помечены в поле disputed (Dekker/Ishmaak — суммы ваучеров;
Mel Brandon — Shield Cell Bank G4/G5; Chloe Sedesi — регион).

PROVENANCE (docs/db-rules.md правило 3): каждая запись инженера несёт
source (таблица-источник + первичные источники S1/S4/S5/S6 с датами) и
verified_at (2027-01-02 — дата сверки транскрипции с 04a/engineers.md и
скачивания FDevIDs engineers.csv), НЕ дата запуска скрипта.

ЧЕГО НЕТ В ДАТАСЕРЕ (честные пробелы, см. meta.gaps):
- CR-цены ship-модификаций по grade'ам — не найдены ни в S1, ни в S5
  (GAPS ED-17, путь CLIENT);
- состав материалов каждого grade'а каждого blueprint-а — вне объёма
  (это data/engineering/engineering_modifications.json, задача F2-B/F4);
- on-foot предметы unlock-задач не покрыты журнальным событием Materials
  (Raw/Manufactured/Encoded) — трекер честно даёт 'unknown'.

ИДЕМПОТЕНТНОСТЬ (правило 2 по образцу build_target_profiles.py):
детерминированный вывод (sort_keys, ensure_ascii=False, indent=2, trailing
newline, порядок инженеров фиксирован списками); повторный запуск при
неизменных исходниках даёт побитово идентичный файл. Acceptance внутри
сборки (правило 6, fail-fast): 38 инженеров (25 ship + 13 on-foot), id
уникальны и в диапазонах 300000–300300 / 400001–400013, provenance-поля
непустые у каждой записи, имена совпадают с FDevIDs engineers.csv;
расхождение — exit(1) с сообщением.

Запуск:
    PYTHONIOENCODING=utf-8 python tools/knowledge/build_engineer_requirements.py
    [--output data/engineer_requirements.json]

Stdlib only (+ app.material_catalog для категорий). Сети нет, запись —
только в --output.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

VERIFIED_AT = "2027-01-02"
SCHEMA_VERSION = 1

SOURCE_TABLE_SHIP = (
    "_expert_reports/night-04a-engineers-mechanics.md §1.1 (дословная "
    "транскрипция); knowledge/engineers.md §2")
SOURCE_TABLE_ONFOOT = (
    "_expert_reports/night-04a-engineers-mechanics.md §3.1 (дословная "
    "транскрипция); knowledge/engineers.md §4")
SOURCE_IDS = (
    "FDevIDs engineers.csv (github.com/EDCD/FDevIDs, push 2026-12-12, "
    "скачан 2027-01-02) — EngineerID/system_address/market_id")
SOURCES_META = {
    "S1": ("Fandom EN «Engineers» "
           "(https://elite-dangerous.fandom.com/wiki/Engineers), правка "
           "2026-10-09 (revid 173288): таблицы локаций/условий/unlock, "
           "ребаланс-таблица rolls, пороги прибыли"),
    "S2": "Fandom EN «Materials», правка 2026-07-27: типы/грейды/хранение материалов",
    "S3": "Fandom EN «Synthesis», rev 2026-01-21",
    "S4": SOURCE_IDS,
    "S5": ("EDCommons facts/engineers.json + blueprints.json "
           "(github.com/uruskan/EDCommons), in-game verified игра 4.5.x, "
           "наблюдение 2026-12-21; ❌ лицензия отсутствует (GAPS ED-6) — "
           "только cross-validation"),
    "S6": ("Официальные заметки «Type-8 Update (18.08)» "
           "(https://www.elitedangerous.com/news/updates/4-0-18-08), "
           "релиз 06.08.2024, прочитано 2026-12-27: ребаланс инженерии"),
}

# Имена инженеров — канон FDevIDs engineers.csv (300000–300300 ship,
# 400001–400013 on-foot); сверены с S1/S5 (38 имён совпадают, 04a §4 п.6).
FDEVIDS_IDS = {
    "Didi Vatermann": 300000, "Bill Turner": 300010, "Broo Tarquin": 300030,
    "The Sarge": 300040, "Zacariah Nemo": 300050, "Liz Ryder": 300080,
    "Hera Tani": 300090, "Felicity Farseer": 300100, "Ram Tah": 300110,
    "Lei Cheung": 300120, "Petra Olmanova": 300130,
    "Colonel Bris Dekker": 300140, "Marsha Hicks": 300150,
    "Elvira Martuuk": 300160, "The Dweller": 300180, "Marco Qwent": 300200,
    "Selene Jean": 300210, "Professor Palin": 300220,
    "Lori Jameson": 300230, "Juri Ishmaak": 300250,
    "Tod 'The Blaster' McQuinn": 300260, "Tiana Fortune": 300270,
    "Mel Brandon": 300280, "Etienne Dorn": 300290, "Chloe Sedesi": 300300,
    "Jude Navarro": 400001, "Domino Green": 400002, "Hero Ferrari": 400003,
    "Kit Fowler": 400004, "Wellington Beck": 400005,
    "Terra Velasquez": 400006, "Uma Laszlo": 400007, "Oden Geiger": 400008,
    "Yarden Bond": 400009, "Baltanos": 400010, "Eleanor Bresa": 400011,
    "Rosa Dayette": 400012, "Yi Shen": 400013,
}


def _item(name, count):
    return {"name": name, "count": count}


# 25 ship-инженеров — дословно из 04a §1.1 (колонки: Система/тело, Регион,
# Приглашение, Unlock, Специализация). unlock: items/credits_cr/vouchers.
SHIP_ENGINEERS = [
    {
        "name": 'Tod "The Blaster" McQuinn',
        "system": "Wolf 397", "body": "Trus Madi", "station": "Trophy Camp",
        "region": "Bubble", "requires_permit": False, "known_from_start": True,
        "referral_from": [],
        "invite_ru": "15 bounty vouchers",
        "unlock": {"kind": "vouchers", "items": [], "credits_cr": 100000,
                   "note_ru": "ваучеры на 100 000 CR"},
        "specializations": "Rail Gun G5, Multi-cannon G5, Fragment Cannon G3, "
                           "Cannon G2",
        "disputed": [],
    },
    {
        "name": "Felicity Farseer",
        "system": "Deciat", "body": "6 a", "station": "Farseer Inc",
        "region": "Bubble", "requires_permit": False, "known_from_start": True,
        "referral_from": [],
        "invite_ru": "Explorer ранг Scout+",
        "unlock": {"kind": "items",
                   "items": [_item("Meta-Alloys", 1)], "credits_cr": None,
                   "note_ru": None},
        "specializations": "FSD G5; DSS, Sensors, Thrusters G3; Power Plant, "
                           "FSD Interdictor, Shield Booster G1",
        "disputed": [],
    },
    {
        "name": "Elvira Martuuk",
        "system": "Khun", "body": "5", "station": "Long Sight Base",
        "region": "Bubble", "requires_permit": False, "known_from_start": True,
        "referral_from": [],
        "invite_ru": "полёт ≥300 ly от старта",
        "unlock": {"kind": "items",
                   "items": [_item("Soontill Relics", 3)], "credits_cr": None,
                   "note_ru": None},
        "specializations": "FSD G5; Shield Generator G3; Thrusters G2; "
                           "Shield Cell Bank G1",
        "disputed": [],
    },
    {
        "name": "Liz Ryder",
        "system": "Eurybia", "body": "Makalu",
        "station": "Demolition Unlimited",
        "region": "Bubble", "requires_permit": False, "known_from_start": True,
        "referral_from": [],
        "invite_ru": "репутация Eurybia Blue Mafia Cordial+ + миссия из "
                     "Paradise Hideout",
        "unlock": {"kind": "items",
                   "items": [_item("Landmines", 200)], "credits_cr": None,
                   "note_ru": None},
        "specializations": "Missile Rack, Seeker Missile Rack, Torpedo Pylon "
                           "G5; Mine Launcher G3; HRP, Armour G1",
        "disputed": [],
    },
    {
        "name": "The Dweller",
        "system": "Wyrd", "body": "A 2", "station": "Black Hide",
        "region": "Bubble", "requires_permit": False, "known_from_start": True,
        "referral_from": [],
        "invite_ru": "сделки на 5 Black Markets",
        "unlock": {"kind": "credits", "items": [], "credits_cr": 500000,
                   "note_ru": None},
        "specializations": "Power Distributor G5; Pulse Laser G4; Beam, "
                           "Burst G3",
        "disputed": [],
    },
    {
        "name": "Lei Cheung",
        "system": "Laksak", "body": "A 1", "station": "Trader's Rest",
        "region": "Bubble", "requires_permit": False, "known_from_start": False,
        "referral_from": ["The Dweller"],
        "invite_ru": "торговля ≥50 рынков",
        "unlock": {"kind": "items",
                   "items": [_item("Gold", 200)], "credits_cr": None,
                   "note_ru": None},
        "specializations": "Shield Generator, DSS, Sensors G5; "
                           "Shield Booster G3",
        "disputed": [],
    },
    {
        "name": "Selene Jean",
        "system": "Kuk", "body": "B 3", "station": "Prospector's Rest",
        "region": "Bubble", "requires_permit": False, "known_from_start": False,
        "referral_from": ["Tod \"The Blaster\" McQuinn"],
        "invite_ru": "добыть ≥500 т руды",
        "unlock": {"kind": "items",
                   "items": [_item("Painite", 10)], "credits_cr": None,
                   "note_ru": None},
        "specializations": "Armour G5, HRP G5",
        "disputed": [],
    },
    {
        "name": "Hera Tani",
        "system": "Kuwemaki", "body": "A 3 a", "station": "The Jet's Hole",
        "region": "Bubble", "requires_permit": False, "known_from_start": False,
        "referral_from": ["Liz Ryder"],
        "invite_ru": "Imperial Navy Outsider+",
        "unlock": {"kind": "items",
                   "items": [_item("Kamitra Cigars", 50)], "credits_cr": None,
                   "note_ru": None},
        "specializations": "DSS, Power Plant G5; Power Distributor, "
                           "Sensors G3",
        "disputed": [],
    },
    {
        "name": "Broo Tarquin",
        "system": "Muang", "body": "5 a", "station": "Broo's Legacy",
        "region": "Bubble", "requires_permit": False, "known_from_start": False,
        "referral_from": ["Hera Tani"],
        "invite_ru": "Combat ранг Competent+",
        "unlock": {"kind": "items",
                   "items": [_item("Fujin Tea", 50)], "credits_cr": None,
                   "note_ru": None},
        "specializations": "Beam, Burst, Pulse Laser G5",
        "disputed": [],
    },
    {
        "name": "Marco Qwent",
        "system": "Sirius", "body": "Lucifer",
        "station": "Qwent Research Base",
        "region": "Bubble", "requires_permit": True, "known_from_start": False,
        "referral_from": ["Elvira Martuuk"],
        "invite_ru": "Sirius Corporation Ally",
        "unlock": {"kind": "items",
                   "items": [_item("Modular Terminals", 25)],
                   "credits_cr": None, "note_ru": "PERMIT-система Sirius"},
        "specializations": "Power Plant G4; Power Distributor G3",
        "disputed": [],
    },
    {
        "name": "Zacariah Nemo",
        "system": "Yoru", "body": "4",
        "station": "Nemo Cyber Party Base",
        "region": "Bubble", "requires_permit": False, "known_from_start": False,
        "referral_from": ["Elvira Martuuk"],
        "invite_ru": "Party of Yoru Friendly+",
        "unlock": {"kind": "items",
                   "items": [_item("Xihe Biomorphic Companions", 25)],
                   "credits_cr": None, "note_ru": None},
        "specializations": "Fragment Cannon G5; Multi-cannon G3; "
                           "Plasma Accelerator G2",
        "disputed": [],
    },
    {
        "name": "Didi Vatermann",
        "system": "Leesti", "body": "1 a", "station": "Vatermann LLC",
        "region": "Bubble", "requires_permit": False, "known_from_start": False,
        "referral_from": ["Selene Jean"],
        "invite_ru": "Trade ранг Merchant+",
        "unlock": {"kind": "items",
                   "items": [_item("Lavian Brandy", 50)], "credits_cr": None,
                   "note_ru": None},
        "specializations": "Shield Booster G5; Shield Generator G3",
        "disputed": [],
    },
    {
        "name": "Colonel Bris Dekker",
        "system": "Sol", "body": "Iapetus", "station": "Dekker's Yard",
        "region": "Bubble", "requires_permit": True, "known_from_start": False,
        "referral_from": ["Juri Ishmaak"],
        "invite_ru": "Federation Friendly",
        "unlock": {"kind": "vouchers", "items": [], "credits_cr": 1000000,
                   "note_ru": "combat bonds на 1 000 000 CR (S5: или "
                              "10 000 000) — расхождение источников"},
        "specializations": "FSD Interdictor G4; FSD G3",
        "disputed": ["unlock: S1 — combat bonds на 1 млн CR, S5 — или "
                     "10 млн CR"],
    },
    {
        "name": "Juri Ishmaak",
        "system": "Giryak", "body": "2 a", "station": "Pater's Memorial",
        "region": "Bubble", "requires_permit": False, "known_from_start": False,
        "referral_from": ["Felicity Farseer"],
        "invite_ru": "≥50 combat bonds",
        "unlock": {"kind": "vouchers", "items": [], "credits_cr": 100000,
                   "note_ru": "combat bonds на 100 000 CR (S5: или "
                              "1 000 000) — расхождение источников"},
        "specializations": "DSS, Mine Launcher, Sensors G5; Wake/KWS/"
                           "Manifest scanners, Missile Rack, Seeker Rack, "
                           "Torpedo Pylon G3",
        "disputed": ["unlock: S1 — combat bonds на 100 тыс. CR, S5 — или "
                     "1 млн CR"],
    },
    {
        "name": "Professor Palin",
        "system": "Arque", "body": "4 e", "station": "Abel Laboratory",
        "region": "Bubble", "requires_permit": False, "known_from_start": False,
        "referral_from": ["Marco Qwent"],
        "invite_ru": "≥5 000 ly от старта",
        "unlock": {"kind": "items",
                   "items": [_item("Sensor Fragments", 25)],
                   "credits_cr": None,
                   "note_ru": "тип «Sensor Fragments» в источниках не "
                              "уточнён (S1): не резолвится каталогом "
                              "материалов"},
        "specializations": "Thrusters G5; FSD G3",
        "disputed": [],
    },
    {
        "name": "Chloe Sedesi",
        "system": "Shenve", "body": "A 6", "station": "Cinder Dock",
        "region": "Witch Head Nebula (S1) / Bubble (S5)",
        "requires_permit": False, "known_from_start": False,
        "referral_from": ["Marco Qwent"],
        "invite_ru": "≥5 000 ly от старта",
        "unlock": {"kind": "items",
                   "items": [_item("Sensor Fragments", 25)],
                   "credits_cr": None,
                   "note_ru": "тип «Sensor Fragments» в источниках не "
                              "уточнён (S1)"},
        "specializations": "Thrusters G5; FSD G3",
        "disputed": ["регион: S1 — Witch Head Nebula, S5 — Bubble "
                     "(упрощённая классификация)"],
    },
]

SHIP_ENGINEERS += [
    {
        "name": "Bill Turner",
        "system": "Alioth", "body": "4 a", "station": "Turner Metallics Inc",
        "region": "Bubble", "requires_permit": True, "known_from_start": False,
        "referral_from": ["Selene Jean"],
        "invite_ru": "Alliance Friendly (+ S5: Allied с Alioth "
                     "Independents)",
        "unlock": {"kind": "items",
                   "items": [_item("Bromellite", 50)], "credits_cr": None,
                   "note_ru": "PERMIT-система Alioth"},
        "specializations": "DSS, Sensors, Plasma Accelerator G5; AFMU, "
                           "Wake/KWS/Manifest scanners, Fuel Scoop, Life "
                           "Support, Refinery G3",
        "disputed": [],
    },
    {
        "name": "Lori Jameson",
        "system": "Shinrarta Dezhra", "body": "A 1",
        "station": "Jameson Base",
        "region": "Bubble", "requires_permit": True, "known_from_start": False,
        "referral_from": ["Marco Qwent"],
        "invite_ru": "Combat ранг Dangerous+",
        "unlock": {"kind": "items",
                   "items": [_item("Kongga Ale", 25)], "credits_cr": None,
                   "note_ru": "PERMIT-система Shinrarta Dezhra"},
        "specializations": "DSS, Sensors G5; AFMU, Fuel Scoop, Life Support, "
                           "Refinery G4; Shield Cell Bank, Manifest/KWS/Wake "
                           "scanners G3",
        "disputed": [],
    },
    {
        "name": "Ram Tah",
        "system": "Meene", "body": "AB 5 d", "station": "Phoenix Base",
        "region": "Bubble", "requires_permit": False, "known_from_start": False,
        "referral_from": ["Lei Cheung"],
        "invite_ru": "Explorer ранг Surveyor+",
        "unlock": {"kind": "items",
                   "items": [_item("Classified Scan Databanks", 50)],
                   "credits_cr": None,
                   "note_ru": "Guardian-технологии"},
        "specializations": "Chaff, ECM, Heat Sink, Point Defence G5; "
                           "Collector/FT/Prospector LC G4; Hatch Breaker "
                           "LC G3",
        "disputed": [],
    },
    {
        "name": "Tiana Fortune",
        "system": "Achenar", "body": "4 a", "station": "Fortune's Loss",
        "region": "Bubble", "requires_permit": True, "known_from_start": False,
        "referral_from": ["Hera Tani"],
        "invite_ru": "Empire Friendly",
        "unlock": {"kind": "items",
                   "items": [_item("Decoded Emission Data", 50)],
                   "credits_cr": None, "note_ru": "PERMIT-система Achenar"},
        "specializations": "Sensors, Manifest, Wake, KWS scanners + все "
                           "Limpet Controllers G5; DSS, FSD Interdictor G3",
        "disputed": [],
    },
    {
        "name": "The Sarge",
        "system": "Beta-3 Tucani", "body": "2 b a", "station": "The Beach",
        "region": "Bubble", "requires_permit": False, "known_from_start": False,
        "referral_from": ["Juri Ishmaak"],
        "invite_ru": "Federal Navy Midshipman+",
        "unlock": {"kind": "items",
                   "items": [_item("Aberrant Shield Pattern Analysis", 50)],
                   "credits_cr": None, "note_ru": None},
        "specializations": "Cannon + все Limpet Controllers G5; "
                           "Rail Gun G3",
        "disputed": [],
    },
    {
        "name": "Etienne Dorn",
        "system": "Los", "body": "A 2 b", "station": "Kraken's Retreat",
        "region": "Colonia", "requires_permit": False,
        "known_from_start": False,
        "referral_from": ["Liz Ryder"],
        "invite_ru": "Trade ранг Dealer+",
        "unlock": {"kind": "items",
                   "items": [_item("Occupied Escape Pods", 25)],
                   "credits_cr": None,
                   "note_ru": "55 blueprint-ов — максимум среди всех "
                              "(S5)"},
        "specializations": "DSS, Wake/KWS scanners, Life Support, Manifest, "
                           "Plasma Acc, Power Distributor, Power Plant, "
                           "Sensors, Rail Gun G5",
        "disputed": [],
    },
    {
        "name": "Marsha Hicks",
        "system": "Tir", "body": "A 2", "station": "The Watchtower",
        "region": "Colonia", "requires_permit": False,
        "known_from_start": False,
        "referral_from": ["The Dweller"],
        "invite_ru": "Explorer ранг Surveyor+",
        "unlock": {"kind": "items",
                   "items": [_item("Osmium", 10)], "credits_cr": None,
                   "note_ru": "S1 — «provide 10 units», S5 — «mine 10 "
                              "units» (добыть и сдать); совместимо"},
        "specializations": "Multi-cannon, Cannon, Fragment Cannon, Fuel "
                           "Scoop, Refinery, Collector/FT/HB/Prospector "
                           "LC G5",
        "disputed": [],
    },
    {
        "name": "Mel Brandon",
        "system": "Luchtaine", "body": "A 1 c", "station": "The Brig",
        "region": "Colonia", "requires_permit": False,
        "known_from_start": False,
        "referral_from": ["Elvira Martuuk"],
        "invite_ru": "Colonia Council Friendly",
        "unlock": {"kind": "vouchers", "items": [], "credits_cr": 100000,
                   "note_ru": "ваучеры на 100 000 CR"},
        "specializations": "Thrusters, Beam/Burst/Pulse Laser, Shield "
                           "Generator, Shield Booster, FSD, FSD Interdictor "
                           "G5; Shield Cell Bank G4",
        "disputed": ["Shield Cell Bank: детальная таблица S1 — G4, сводная "
                     "таблица S1 — G5"],
    },
    {
        "name": "Petra Olmanova",
        "system": "Asura", "body": "1 a", "station": "Sanctuary",
        "region": "Colonia", "requires_permit": False,
        "known_from_start": False,
        "referral_from": ['Tod "The Blaster" McQuinn'],
        "invite_ru": "Combat ранг Expert+",
        "unlock": {"kind": "items",
                   "items": [_item("Progenitor Cells", 200)],
                   "credits_cr": None, "note_ru": None},
        "specializations": "Armour, HRP, AFMU, Chaff, ECM, Heat Sink, Mine "
                           "Launcher, Missile Rack, Seeker Rack, Torpedo "
                           "Pylon, Point Defence G5",
        "disputed": [],
    },
]

# 13 on-foot инженеров (Odyssey) — дословно из 04a §3.1. Моды единого
# качества (не Grades 1–5); репутационных анлоков нет — все моды
# предлагаются сразу после условий встречи (S1+S5, 04a §3.2).
ONFOOT_ENGINEERS = [
    {
        "name": "Domino Green",
        "system": "Orishis", "body": "4", "station": "The Jackrabbit",
        "region": "Bubble", "requires_permit": False,
        "known_from_start": True, "referral_from": [],
        "invite_ru": "100 ly на шаттлах Apex Interstellar Transport",
        "unlock": {"kind": "items",
                   "items": [_item("Push", 5)], "credits_cr": None,
                   "note_ru": None},
        "specializations": "Suit: Enhanced Tracking, Extra Backpack "
                           "Capacity, Reduced Tool Battery Consumption; "
                           "Weapon: Greater Range, Stability",
        "disputed": [],
    },
    {
        "name": "Hero Ferrari",
        "system": "Siris", "body": "5 c", "station": "Nevermore Terrace",
        "region": "Bubble", "requires_permit": False,
        "known_from_start": True, "referral_from": [],
        "invite_ru": "10 Conflict Zones (on foot)",
        "unlock": {"kind": "items",
                   "items": [_item("Settlement Defence Plans", 5)],
                   "credits_cr": None, "note_ru": None},
        "specializations": "Suit: Improved Jump Assist, Increased Air "
                           "Reserves, Faster Handling; Weapon: Noise "
                           "Suppressor",
        "disputed": [],
    },
    {
        "name": "Jude Navarro",
        "system": "Aurai", "body": "1 a", "station": "Marshall's Drift",
        "region": "Bubble", "requires_permit": False,
        "known_from_start": True, "referral_from": [],
        "invite_ru": "10 Restore/Reactivation миссий",
        "unlock": {"kind": "items",
                   "items": [_item("Genetic Repair Meds", 5)],
                   "credits_cr": None, "note_ru": None},
        "specializations": "Suit: Added Melee Damage, Damage Resistance, "
                           "Extra Ammo Capacity, Magazine Size, Reload Speed",
        "disputed": [],
    },
    {
        "name": "Kit Fowler",
        "system": "Capoya", "body": "2", "station": "The Last Call",
        "region": "Bubble", "requires_permit": False,
        "known_from_start": False, "referral_from": ["Domino Green"],
        "invite_ru": "продать 5 Opinion Polls барменам",
        "unlock": {"kind": "items",
                   "items": [_item("Surveillance Equipment", 5)],
                   "credits_cr": None, "note_ru": None},
        "specializations": "Suit: Added Melee Damage, Extra Ammo Capacity, "
                           "Faster Shield Regen, Magazine Size, Stowed "
                           "Reloading",
        "disputed": [],
    },
    {
        "name": "Oden Geiger",
        "system": "Candiaei", "body": "9 c", "station": "Ankh's Promise",
        "region": "Bubble", "requires_permit": False,
        "known_from_start": False, "referral_from": ["Terra Velasquez"],
        "invite_ru": "продать 20 (Bio Sample / Employee Genetic Data / "
                     "Genetic Research) барменам",
        "unlock": {"kind": None, "items": [], "credits_cr": None,
                   "note_ru": "unlock-предмета в S1 нет — только условия "
                              "встречи"},
        "specializations": "Suit: Enhanced Tracking, Improved Battery "
                           "Capacity, Night Vision, Scope, Stability",
        "disputed": [],
    },
    {
        "name": "Terra Velasquez",
        "system": "Shou Xing", "body": "1", "station": "Rascal's Choice",
        "region": "Bubble", "requires_permit": False,
        "known_from_start": False, "referral_from": ["Jude Navarro"],
        "invite_ru": "6 Covert Heist/Covert Theft миссий",
        "unlock": {"kind": "items",
                   "items": [_item("Financial Projections", 15)],
                   "credits_cr": None, "note_ru": None},
        "specializations": "Suit: Combat Movement Speed, Increased Air "
                           "Reserves, Increased Sprint Duration, Improved "
                           "Hip Fire Accuracy, Noise Suppressor",
        "disputed": [],
    },
    {
        "name": "Uma Laszlo",
        "system": "Xuane", "body": "A 3", "station": "Laszlo's Resolve",
        "region": "Bubble", "requires_permit": False,
        "known_from_start": False, "referral_from": ["Wellington Beck"],
        "invite_ru": "Unfriendly репутация с Sirius Corporation",
        "unlock": {"kind": None, "items": [], "credits_cr": None,
                   "note_ru": "unlock-предмета в S1 нет — только условия "
                              "встречи"},
        "specializations": "Suit: Damage Resistance, Faster Shield Regen, "
                           "Headshot Damage, Reload Speed, Stowed Reloading",
        "disputed": [],
    },
    {
        "name": "Wellington Beck",
        "system": "Jolapa", "body": "6 a", "station": "Beck Facility",
        "region": "Bubble", "requires_permit": False,
        "known_from_start": False, "referral_from": ["Hero Ferrari"],
        "invite_ru": "продать 15 (Classic/Multimedia Entertainment / Cat "
                     "Media) барменам",
        "unlock": {"kind": "items",
                   "items": [_item("InSight Entertainment Suites", 5)],
                   "credits_cr": None, "note_ru": None},
        "specializations": "Suit: Extra Backpack Capacity, Improved Battery "
                           "Capacity, Reduced Tool Battery Consumption, "
                           "Greater Range; Weapon: Scope",
        "disputed": [],
    },
    {
        "name": "Yarden Bond",
        "system": "Bayan", "body": "7 b", "station": "Salamander Bank",
        "region": "Bubble", "requires_permit": False,
        "known_from_start": False, "referral_from": ["Kit Fowler"],
        "invite_ru": "продать 5 Smear Campaign Plans барменам",
        "unlock": {"kind": None, "items": [], "credits_cr": None,
                   "note_ru": "unlock-предмета в S1 нет — только условия "
                              "встречи"},
        "specializations": "Suit: Combat Movement Speed, Improved Jump "
                           "Assist, Quieter Footsteps; Weapon: Audio "
                           "Masking, Faster Handling, Improved Hip Fire "
                           "Accuracy",
        "disputed": [],
    },
    {
        "name": "Baltanos",
        "system": "Deriso", "body": "3 a",
        "station": "The Divine Apparatus",
        "region": "Colonia", "requires_permit": False,
        "known_from_start": True, "referral_from": [],
        "invite_ru": "Friendly с Colonia Council (invite-миссия)",
        "unlock": {"kind": "items",
                   "items": [_item("Faction Associates", 10)],
                   "credits_cr": None, "note_ru": None},
        "specializations": "Suit: Combat Movement Speed, Improved Jump "
                           "Assist, Increased Air Reserves, Increased "
                           "Sprint Duration, Faster Handling; Weapon: "
                           "Improved Hip Fire Accuracy, Noise Suppressor",
        "disputed": [],
    },
    {
        "name": "Eleanor Bresa",
        "system": "Desy", "body": "7 a",
        "station": "Bresa Modifications",
        "region": "Colonia", "requires_permit": False,
        "known_from_start": True, "referral_from": [],
        "invite_ru": "посетить 5 поселения в Colonia",
        "unlock": {"kind": "items",
                   "items": [_item("Digital Designs", 10)],
                   "credits_cr": None, "note_ru": None},
        "specializations": "Suit: Added Melee Damage, Damage Resistance, "
                           "Extra Ammo Capacity; Weapon: Faster Shield "
                           "Regen*, Magazine Size, Reload Speed, Stowed "
                           "Reloading",
        "disputed": ["распределение Suit/Weapon по строкам S1 не всегда "
                     "явно (*Faster Shield Regen — по детальной таблице "
                     "S1)"],
    },
    {
        "name": "Rosa Dayette",
        "system": "Kojeara", "body": "4 b", "station": "Rosa's Shop",
        "region": "Colonia", "requires_permit": False,
        "known_from_start": True, "referral_from": [],
        "invite_ru": "продать 10 (Culinary/Cocktail Recipes) барменам в "
                     "Colonia",
        "unlock": {"kind": "items",
                   "items": [_item("Manufacturing Instructions", 10)],
                   "credits_cr": None, "note_ru": None},
        "specializations": "Suit: Enhanced Tracking, Extra Backpack "
                           "Capacity, Improved Battery Capacity, Reduced "
                           "Tool Battery Consumption; Weapon: Greater "
                           "Range, Scope, Stability",
        "disputed": [],
    },
    {
        "name": "Yi Shen",
        "system": "Einheriar", "body": "1 a", "station": "Eidolon Hold",
        "region": "Colonia", "requires_permit": False,
        "known_from_start": False,
        "referral_from": ["Baltanos", "Eleanor Bresa", "Rosa Dayette"],
        "invite_ru": "выполнить referral-задачи всех трёх Colonia-"
                     "инженеров",
        "unlock": {"kind": None, "items": [], "credits_cr": None,
                   "note_ru": "unlock-предмета в S1 нет — только условия "
                              "встречи"},
        "specializations": "Suit: Night Vision, Quieter Footsteps, Audio "
                           "Masking, Headshot Damage",
        "disputed": [],
    },
]

# Реферальные цепочки (S5 in-game verified; совпадают с «Learned from» S1,
# 04a §1.1/§3.1): «родитель → [следующие]».
REFERRAL_CHAINS = {
    "Tod \"The Blaster\" McQuinn": ["Selene Jean", "Petra Olmanova"],
    "Selene Jean": ["Bill Turner", "Didi Vatermann"],
    "Felicity Farseer": ["Juri Ishmaak"],
    "Juri Ishmaak": ["Colonel Bris Dekker", "The Sarge"],
    "Liz Ryder": ["Hera Tani", "Etienne Dorn"],
    "Hera Tani": ["Broo Tarquin", "Tiana Fortune"],
    "Elvira Martuuk": ["Marco Qwent", "Mel Brandon", "Zacariah Nemo"],
    "Marco Qwent": ["Professor Palin", "Chloe Sedesi", "Lori Jameson"],
    "The Dweller": ["Lei Cheung", "Marsha Hicks"],
    "Lei Cheung": ["Ram Tah"],
    "Domino Green": ["Kit Fowler"],
    "Kit Fowler": ["Yarden Bond"],
    "Hero Ferrari": ["Wellington Beck"],
    "Wellington Beck": ["Uma Laszlo"],
    "Jude Navarro": ["Terra Velasquez"],
    "Terra Velasquez": ["Oden Geiger"],
    "Baltanos": ["Yi Shen"],
    "Eleanor Bresa": ["Yi Shen"],
    "Rosa Dayette": ["Yi Shen"],
}

# Глобальные правила грейдов (ship-инженеров).
GRADE_RULES = {
    "required_profit_cr": {"2": 500000, "3": 2000000, "4": 8000000,
                           "5": 16000000},
    "required_profit_estimate": True,
    "required_profit_source": "S1 (Fandom Engineers), ОДИН источник, маркер "
                              "[не проверено] в knowledge/engineers.md §3.1; "
                              "продажа exploration data/commodities у "
                              "инженера (порог «Required Profit»)",
    "rolls_percent_by_grade": {
        "1": {"1": 20, "2": 25, "3": 34, "4": 50, "5": 100},
        "2": {"2": 20, "3": 25, "4": 34, "5": 50},
        "3": {"3": 20, "4": 25, "5": 34},
        "4": {"4": 20, "5": 25},
        "5": {"5": 20},
    },
    "rolls_source": "S1 + ребаланс-таблица; факт ребаланса — S6 (патч "
                    "4.0.18.08 от 06.08.2024). Ключ grade, внутри — access "
                    "level (тир репутации 1–5) → % прогресса за мод; "
                    "отсутствующий access = grade недоступен",
    "material_storage_limits": {"1": 300, "2": 250, "3": 200, "4": 150,
                                "5": 100},
    "material_storage_source": "S2 (Fandom Materials): лимит хранения по "
                               "грейду инженера, ед.",
    "referral_rule_ru": "Реферальные инженеры открываются после ~Grade 3 + "
                        "половины прогресса к Grade 4 у «родителя» (S1, "
                        "приблизительно); иногда нужен перезапуск игры",
    "grade_autofill_ru": "Grade'ы проходятся последовательно, но при "
                         "открытии следующего grade предыдущий "
                         "автозаполняется [не проверено] (S1 + reddit)",
    "ship_mod_cr_costs": None,
    "ship_mod_cr_costs_note": "CR-цены ship-модификаций по grade'ам НЕ "
                              "НАЙДЕНЫ (ни S1, ни S5; credits-полей у ship "
                              "blueprints нет) — GAPS ED-17, путь CLIENT "
                              "(in-game)/dat-файлы/Almanac-Core",
}

ONFOOT_RULES = {
    "mods_single_quality": True,
    "grades_note_ru": "Моды on-foot — единственного качества (не Grades "
                      "1–5); Grade'ы G2–G5 существуют для апгрейдов "
                      "снаряжения по семьям (Suit: Remlok/Supratech/"
                      "Manticore; Weapon: Kinematic Armaments/Manticore/"
                      "Takada; S5 odyssey_upgrades, in-game 2026-12-21); "
                      "кто выполняет апгрейды — не указано в источниках "
                      "[не проверено, CLIENT]",
    "no_reputation_unlocks": True,
    "no_reputation_note_ru": "On-foot инженеры НЕ используют систему "
                             "репутации-анлоков: все моды предлагаются "
                             "сразу после условий встречи (S1)",
    "mod_costs_cr": {"500000": "Stability, Faster Handling, Reload Speed, "
                               "Scope, Headshot Damage, Added Melee "
                               "Damage, Greater Range, Improved Hip Fire "
                               "Accuracy и др.",
                     "750000": "Improved Battery Capacity, Faster Shield "
                               "Regen, Damage Resistance, Increased Air "
                               "Reserves, Enhanced Tracking, Extra "
                               "Backpack Capacity, Extra Ammo Capacity, "
                               "Improved Jump Assist, Increased Sprint "
                               "Duration, Combat Movement Speed, Magazine "
                               "Size",
                     "1000000": "Night Vision, Quieter Footsteps, Noise "
                                "Suppressor, Audio Masking, Stowed "
                                "Reloading"},
    "mod_costs_source": "S5 odyssey_mods.credits_cost (in-game verified "
                        "2026-12-21) + состав по 04a §3.2",
    "materials_note_ru": "Материалы on-foot — 3 категории: Assets, Data, "
                         "Goods; покрыты ли они журнальным событием "
                         "Materials (Raw/Manufactured/Encoded) — НЕ "
                         "подтверждено: трекер даёт 'unknown' (честно)",
    "source": "04a §3.2 (S1+S5)",
}

GAPS = [
    "CR-цены ship-модификаций по grade'ам не найдены (ED-17, путь CLIENT)",
    "пороги прибыли G2–G5 (500 тыс.–16 млн CR) — один источник S1 "
    "[не проверено]",
    "состав материалов grade'ов blueprint-ов вне датасета: см. "
    "data/engineering/engineering_modifications.json (F2-B/F4)",
    "on-foot unlock-предметы не покрыты снимком Materials (Assets/Data/"
    "Goods) — статус 'unknown', не 'дефицит'",
    "data/fdevids/material.csv не содержит Raw grade 4–5 (Painite/Gold/"
    "Osmium/Bromellite) и Meta-Alloys: Such позиции ловятся по "
    "unmatched-токенам снимка (нормализованное сравнение), иначе 'unknown'",
    "Marsha Hicks unlock: формулировка S1 'provide' vs S5 'mine' (04a §4 "
    "п.4 — совместимо)",
]

_SPEC_RE = re.compile(r"^(?P<mods>.+?)\s+G(?P<grade>[1-5])$")

# Ключи FDevIDs используют 'Tod \'The Blaster\' McQuinn' (одинарные кавычки),
# канон таблиц 04a/wiki — двойные: сопоставление по нормализованным кавычкам.
_IDS_BY_NORM = {k.replace("'", '"'): v for k, v in FDEVIDS_IDS.items()}


def parse_specializations(raw):
    """'A, B G5; C G3' → [{"modules": [...], "max_grade": n}]; сегменты без
    'G<n>' сохраняются как max_grade=None (честно, без додумывания)."""
    out = []
    for seg in (s.strip() for s in raw.split(";")):
        if not seg:
            continue
        m = _SPEC_RE.match(seg)
        if m:
            mods = [x.strip() for x in m.group("mods").split(",") if x.strip()]
            out.append({"modules": mods, "max_grade": int(m.group("grade"))})
        else:
            out.append({"modules": [seg], "max_grade": None})
    return out


def _categorize_items(entries):
    """Категория материала из data/fdevids/material.csv (app.material_catalog);
    нерезолвящееся — category='Unknown', in_catalog=False (не выдумывать)."""
    try:
        from app import material_catalog
        catalog_ok = material_catalog.is_available()
    except Exception:  # noqa: BLE001 — каталог может быть недоступен
        catalog_ok = False
    for e in entries:
        info = None
        if catalog_ok:
            try:
                info = material_catalog.resolve_material_name(e["name"])
            except Exception:  # noqa: BLE001
                info = None
        if info:
            rec = material_catalog.info_by_name(info) or {}
            e["category"] = rec.get("type") or "Unknown"
            e["catalog_name"] = info
            e["in_catalog"] = True
            e["category_source"] = "data/fdevids/material.csv "
            "(app.material_catalog)"
        else:
            e["category"] = "Unknown"
            e["catalog_name"] = None
            e["in_catalog"] = False
            e["category_source"] = ("не резолвится каталогом материалов — "
                                    "тип по источнику не подтверждён")


def build_dataset():
    entries = []
    for kind, table, src_table in (("ship", SHIP_ENGINEERS, SOURCE_TABLE_SHIP),
                                   ("onfoot", ONFOOT_ENGINEERS,
                                    SOURCE_TABLE_ONFOOT)):
        for rec in table:
            e = {
                "id": _IDS_BY_NORM[rec["name"].replace("'", '"')],
                "name": rec["name"],
                "kind": kind,
                "location": {
                    "system": rec["system"], "body": rec["body"],
                    "station": rec["station"], "region": rec["region"],
                    "requires_permit": rec["requires_permit"],
                },
                "known_from_start": rec["known_from_start"],
                "referral_from": list(rec["referral_from"]),
                "invite_requirement_ru": rec["invite_ru"],
                "unlock": {
                    "kind": rec["unlock"]["kind"],
                    "items": list(rec["unlock"]["items"]),
                    "credits_cr": rec["unlock"]["credits_cr"],
                    "note_ru": rec["unlock"]["note_ru"],
                },
                "specializations_raw": rec["specializations"],
                "specializations": parse_specializations(rec["specializations"]),
                "disputed": list(rec["disputed"]),
                "provenance": {
                    "source": "%s; %s; EngineerID — %s"
                              % (src_table, SOURCE_IDS,
                                 "github.com/EDCD/FDevIDs/engineers.csv "
                                 "(push 2026-12-12)"),
                    "verified_at": VERIFIED_AT,
                },
            }
            _categorize_items(e["unlock"]["items"])
            entries.append(e)
    dataset = {
        "meta": {
            "schema_version": SCHEMA_VERSION,
            "generated_by": "tools/knowledge/build_engineer_requirements.py",
            "verified_at": VERIFIED_AT,
            "sources": SOURCES_META,
            "game_context": "Elite Dangerous Deluxe Edition, live 4.5.x "
                            "(источники сверены 2026-12-27 — 2027-01-02)",
            "grade_rules": GRADE_RULES,
            "onfoot_rules": ONFOOT_RULES,
            "referral_chains": REFERRAL_CHAINS,
            "gaps": GAPS,
        },
        "engineers": entries,
    }
    return dataset


def validate(dataset):
    errs = []
    engineers = dataset["engineers"]
    if len(engineers) != 38:
        errs.append("ожидалось 38 инженеров, найдено %d" % len(engineers))
    n_ship = sum(1 for e in engineers if e["kind"] == "ship")
    n_foot = sum(1 for e in engineers if e["kind"] == "onfoot")
    if (n_ship, n_foot) != (25, 13):
        errs.append("ожидалось 25 ship + 13 on-foot, найдено %d + %d"
                    % (n_ship, n_foot))
    ids = [e["id"] for e in engineers]
    if len(set(ids)) != len(ids):
        errs.append("id инженеров не уникальны")
    for e in engineers:
        lo, hi = (300000, 300300) if e["kind"] == "ship" else (400001, 400013)
        if not (lo <= e["id"] <= hi):
            errs.append("%s: id %s вне диапазона %d–%d"
                        % (e["name"], e["id"], lo, hi))
        prov = e.get("provenance") or {}
        if not prov.get("source") or not prov.get("verified_at"):
            errs.append("%s: пустой provenance" % e["name"])
        if not e["location"]["system"] or not e["location"]["station"]:
            errs.append("%s: пустая локация" % e["name"])
        for it in e["unlock"]["items"]:
            if not it.get("name") or not isinstance(it.get("count"), int) \
                    or it["count"] <= 0:
                errs.append("%s: битый unlock-предмет %r" % (e["name"], it))
    # имена — точное совпадение с FDevIDs engineers.csv
    missing = [n for n in FDEVIDS_IDS
               if n.replace("'", '"') not in
               {e["name"].replace("'", '"') for e in engineers}]
    if missing:
        errs.append("нет записей для имён FDevIDs: %s" % ", ".join(missing))
    return errs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--output",
                    default=str(ROOT / "data" / "engineer_requirements.json"))
    args = ap.parse_args(argv)

    dataset = build_dataset()
    errs = validate(dataset)
    if errs:
        for err in errs:
            print("ACCEPTANCE FAIL:", err)
        return 1

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(dataset, ensure_ascii=False, indent=2,
                      sort_keys=True) + "\n"
    out.write_text(text, encoding="utf-8", newline="\n")
    print("OK: %s — %d инженеров (25 ship + 13 on-foot), %d байт"
          % (out, len(dataset["engineers"]), len(text.encode("utf-8"))))
    return 0


if __name__ == "__main__":
    sys.exit(main())