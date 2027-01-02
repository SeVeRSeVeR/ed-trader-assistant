"""Генератор справочника «откуда взять материал»: data/material_sources.json
(заказ F2-B, instructions/2027-01-02-followup/PLAN.md §F2-B, 2027-01-02).

НАЗНАЧЕНИЕ. Для каждого материала каталога (data/fdevids/material.csv, FDevIDs
через tools/sync) — Where to get: тип объекта-источника (поверхность/RES/кольца/
сигнальные источники/NPC-дроп/сканы/станционный Material Trader и т.п.) с
provenance (source + verified_at, docs/db-rules.md правило 3). Потребитель —
app/material_sources.py (API sources_for_material / summary_for_deficit).

ИСТОЧНИКИ ФАКТОВ (все прочитаны 2027-01-02, URLs в SOURCES):
- ed-dsn.net «Materials and data» — таблицы «кто что дропает/где сканируется»
  по грейдам (rarity-полосы DSN: Very Common=1 … Very Rare=5 совпадают с
  rarity CSV FDevIDs; исключение — обелиски Guardian, см. NOTES);
- wiki.antixenoinitiative.com «Engineering Materials Guide» — конкретные
  проверенные системы (кристаллические шарды, Selenium/brain trees, Jameson
  Memorial, Guardian-сайты);
- knowledge/mining_data_sources.md (проверено в проекте 2026-12-27) — кольцевые
  хотспоты/Spansh (для ring-источника — помечен estimate: привязка «кольца дают
  именно сырьё этого материала» по имени материала не подтверждена поштучно);
- данные обмена Material Trader — НЕ дублируются: признак «обмениваем» вычисляется
  импортом app/material_trader.py (только чтение: material_params,
  is_tradable_material, TRADER_ECONOMIES); таблицы — data/synthesis/
  material_trader_tables.json.

ЧЕСТНОСТЬ: имена систем/координат берутся ТОЛЬКО из источников выше (AXI);
всё остальное — формулировки уровня категории. Материалы, источники которых в
изученных источниках НЕ подтверждены (см. UNKNOWN_MATERIALS), получают
coverage='unknown' и честную заметку — пустой список источников ≠ «негде взять».

ИДЕМПОТЕНТНОСТЬ: детерминированный вывод (sort_keys, ensure_ascii=False,
indent=2, trailing newline, фиксированный порядок materials по имени); повторный
запуск при неизменных исходниках и --now даёт побитово идентичный файл.
Acceptance внутри сборки (fail-fast, docs/db-rules.md правило 6): все выдуманные
имена из таблиц источников резолвятся в каталог (после ALIASES); каждый материал
каталога (CSV + extra Thargoid) присутствует в датасете; у каждой записи
источника — provenance(source, verified_at, confidence).

Запуск:
    PYTHONIOENCODING=utf-8 python tools/knowledge/build_material_sources.py
    [--output data/material_sources.json] [--now YYYY-MM-DD]

Stdlib only. Сети нет (факты источников вшиты таблицами ниже с URL/retrieved).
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

from app import material_catalog  # noqa: E402  (только чтение)
from app import material_trader   # noqa: E402  (только чтение API обмена)

DATASET_RELPATH = Path('data') / 'material_sources.json'
SCHEMA_VERSION = 1

# ------------------------------------------------------------------ источники
SOURCES = {
    'ed-dsn': {
        'title': 'DSN — Materials and data (Elite Dangerous)',
        'url': 'https://ed-dsn.net/en/materials-and-data/',
        'retrieved': '2027-01-02',
    },
    'axi-wiki': {
        'title': 'Anti-Xeno Initiative Wiki — Engineering Materials Guide',
        'url': 'https://wiki.antixenoinitiative.com/engineering-materials',
        'retrieved': '2027-01-02',
    },
    'fdevids-csv': {
        'title': 'FDevIDs material.csv (каталог имён/грейдов/категорий)',
        'url': None,
        'retrieved': '2027-01-02',
    },
    'material-trader': {
        'title': 'wiki Material Trader (через app/material_trader.py и '
                 'data/synthesis/material_trader_tables.json)',
        'url': 'https://www.elitedangerous.fandom.com/wiki/Material_Trader',
        'retrieved': '2027-01-02',
    },
    'mining-md': {
        'title': 'knowledge/mining_data_sources.md (проверено в проекте)',
        'url': None,
        'retrieved': '2026-12-27',
    },
    'synthesis-recipes': {
        'title': 'data/synthesis/synthesis_recipes.json '
                 '(provenance.extra_material_info)',
        'url': None,
        'retrieved': '2027-01-02',
    },
}

# Написания из источников DSN/AXI -> каноническое имя CSV (опечатки/варианты).
ALIASES = {
    'galvanizing alloys': 'Galvanising Alloys',
    'specialized legacy firmware': 'Specialised Legacy Firmware',
    'uunusual encrypted files': 'Unusual Encrypted Files',
    'inconsistant shield soak analysis': 'Inconsistent Shield Soak Analysis',
    'configurable components': 'Configurable Components',
    'guardian wreckage components': 'Guardian Sentinel Wreckage Components',
    'guardian technology components': 'Guardian Technology Component',
}

# ------------------------------------------- таблицы Manufactured (ed-dsn)
# Ключ — класс источника; значения — грейд (rarity CSV) -> имена как в DSN.
MANUFACTURED_NPC_DROPS = {
    'transport': {
        1: ['Basic Conductors', 'Chemical Storage Units',
            'Heat Conduction Wiring', 'Mechanical Scrap'],
        2: ['Chemical Processors', 'Conductive Components',
            'Heat Dispersion Plate', 'Mechanical Equipment'],
        3: ['Chemical Distillery', 'Conductive Ceramics', 'Heat Exchangers',
            'Mechanical Components'],
        4: ['Chemical Manipulators', 'Conductive Polymers',
            'Configurable components', 'Heat Vanes'],
    },
    'combat': {
        1: ['Salvaged Alloys', 'Worn Shield Emitters', 'Crystal Shards',
            'Tempered Alloys'],
        2: ['Flawed Focus Crystals', 'Galvanizing Alloys', 'Shield Emitters'],
        3: ['Shielding Sensors', 'Focus Crystals', 'Phase Alloys'],
        4: ['Thermic Alloys', 'Compound Shielding'],
        5: ['Exquisite Focus Crystals', 'Core Dynamics Composites'],
    },
    'military': {
        1: ['Grid Resistors'],
        2: ['Hybrid Capacitors', 'Filament Composites',
            'Heat Resistant Ceramics'],
        3: ['Electrochemical Arrays', 'High Density Composites',
            'Precipitated Alloys'],
        4: ['Polymer Capacitors'],
    },
}

MANUFACTURED_USS = {
    'any': {
        1: ['Compact Composites', 'Grid Resistors', 'Heat Conduction Wiring',
            'Mechanical Scrap', 'Worn Shield Emitters'],
        2: ['Chemical Processors', 'Filament Composites',
            'Galvanizing Alloys', 'Heat Dispersion Plate',
            'Hybrid Capacitors', 'Mechanical Equipment', 'Shield Emitters'],
        3: ['Chemical Distillery', 'Focus Crystals',
            'High Density Composites', 'Phase Alloys', 'Shielding Sensors'],
        4: ['Heat Vanes'],
    },
    'convoy_dispersal': {4: ['Chemical Manipulators', 'Polymer Capacitors']},
    'combat_aftermath': {1: ['Salvaged Alloys'],
                         2: ['Flawed Focus Crystals'],
                         3: ['Mechanical Components'],
                         4: ['Configurable Components']},
    'encoded_emissions': {4: ['Compound Shielding', 'Configurable Components',
                              'Proprietary Composites']},
    'degraded_emissions': {2: ['Conductive Components'],
                           3: ['Conductive Ceramics', 'Electrochemical Arrays',
                               'Heat Exchangers']},
    'weapon_fire': {4: ['Refined Focus Crystals']},
    'high_grade_emissions': {
        4: ['Proprietary Composites (системы Федерации)',
            'Proto Light Alloys (системы в состоянии Boom)'],
        5: ['Core Dynamics Composites (Федерация)',
            'Imperial Shielding (Империя)',
            'Military Grade Alloys (война/гражданская война)',
            'Military Supercapacitors (война)',
            'Proto Heat Radiators (Boom)', 'Proto Radiolic Alloys (Boom)'],
    },
}

USS_WHERE_RU = {
    'any': 'Неопознанные сигнальные источники (USS) любого типа',
    'convoy_dispersal': 'USS «Convoy Dispersal Pattern» (разгон конвоя)',
    'combat_aftermath': 'USS «Combat Aftermath» (последствия боя)',
    'encoded_emissions': 'USS «Encoded Emissions»',
    'degraded_emissions': 'USS «Degraded Emissions» (анархические системы)',
    'weapon_fire': 'USS «Weapon Fire» (отражённый огонь станции/орбиты)',
    'high_grade_emissions': ('High Grade Emissions (HGE) — состав зависит от '
                             'примыкания фракции и состояния системы '
                             '(Boom/война/гражданская война)'),
}

NPC_CLASS_RU = {
    'transport': 'транспортные NPC-корабли (hauler, Adder, T6/T7/T9)',
    'combat': 'боевые NPC-корабли (wanted-судна)',
    'military': 'военные/правительственные NPC (интерцепты, зоны войны)',
}

# ------------------------------------------- таблицы Encoded (ed-dsn)
ENCODED_SHIP_SCANS = {
    'transport': {
        1: ['Anomalous Bulk Scan Data', 'Distorted Shield Cycle Recordings'],
        2: ['Inconsistant Shield Soak Analysis', 'Unidentified Scan Archives'],
        3: ['Classified Scan Databanks'],
    },
    'combat': {
        3: ['Unexpected Emission Data', 'Untypical Shield Scans'],
        4: ['Aberrant Shield Pattern Analysis', 'Decoded Emission Data'],
        5: ['Abnormal Compact Emissions Data'],
    },
    'military': {5: ['Classified Scan Fragment']},
}

ENCODED_USS = {
    'any': {
        1: ['Exceptional Scrambled Emission Data',
            'Specialized Legacy Firmware', 'Uunusual Encrypted Files'],
        2: ['Irregular Emission Data', 'Modified Consumer Firmware',
            'Tagged Encryption Codes'],
        3: ['Open Symmetric Keys', 'Unexpected Emission Data'],
        5: ['Adaptive Encryptors Capture'],
    },
    'encoded_emissions': {5: ['Datamined Wake Exceptions',
                              'Abnormal Compact Emissions Data']},
}

ENCODED_WAKE_SCAN = {
    1: ['Atypical Disrupted Wake Echoes'],
    2: ['Anomalous FSD Telemetry'],
    3: ['Strange Wake Solutions'],
    4: ['Eccentric Hyperspace Trajectories'],
    5: ['Datamined Wake Exceptions'],
}

ENCODED_BASE_DATAPOINTS = {
    1: ['Specialized Legacy Firmware', 'Uunusual Encrypted Files'],
    2: ['Modified Consumer Firmware', 'Tagged Encryption Codes'],
    3: ['Cracked Industrial Firmware', 'Open Symmetric Keys'],
    4: ['Divergent Scan Data', 'Security Firmware Patch'],
    5: ['Classified Scan Fragment', 'Modified Embedded Firmware'],
}

# ------------------------------------------- Guardian / Thargoid (ed-dsn/axi)
GUARDIAN_SITE_MATERIALS = [
    'Guardian Power Cell', 'Guardian Power Conduit',
    'Guardian Technology Component', 'Guardian Sentinel Weapon Parts',
    'Guardian Sentinel Wreckage Components',
]
GUARDIAN_PATTERN_DATA = [
    'Pattern Alpha Obelisk Data', 'Pattern Beta Obelisk Data',
    'Pattern Gamma Obelisk Data', 'Pattern Delta Obelisk Data',
    'Pattern Epsilon Obelisk Data',
]
GUARDIAN_BLUEPRINT_SEGMENTS = [
    'Guardian Weapon Blueprint Segment', 'Guardian Module Blueprint Segment',
    'Guardian Vessel Blueprint Segment',
]
GUARDIAN_SITE_EXAMPLES_RU = (
    'примеры (гайд AXI): модули — Synuefe LQ-T B50-1 planet B 2; оружие — '
    'Synuefe GV-T B50-4 planet B 1; данные обелисков — Synuefe XR-H D11-102 '
    'planet 1 B; Guardian Technology Components — Synuefe HT-F D12-29 '
    'planet C 3 (8 спавнов за забег)')
THARGOID_SITE_MATERIALS = [
    'Thargoid Carapace', 'Thargoid Energy Cell',
    'Thargoid Technological Components', 'Thargoid Organic Circuitry',
    'Thargoid Structural Data', 'Thargoid Material Composition Data',
    'Thargoid Ship Signature', 'Thargoid Residue Data', 'Thargoid Wake Data',
]

# ------------------------------------------- спец-кейсы Raw (axi-wiki)
CRYSTAL_SHARD_SITES = {
    'Yttrium': 'Outotz LS-K D8-3, planet B 5 A',
    'Antimony': 'Outotz LS-K D8-3, planet B 5 C',
    'Ruthenium': 'HIP 36601, planet C 1 D; Outotz LS-K D8-3, planet B 7 B',
    'Polonium': 'HIP 36601, planet C 1 A',
    'Tellurium': 'HIP 36601, planet C 3 B',
    'Technetium': 'HIP 36601, planet C 5 A',
}
SELENIUM_BRAIN_TREES = 'Kappa-1 Volantis, B 3 F A; HR 3230, 3 A A'

# Материалы, источники которых в изученных источниках НЕ подтверждены:
# честный coverage='unknown' (пустой список источников — «неизвестно», НЕ «0»).
UNKNOWN_MATERIALS = {
    'Improvised Components', 'Pharmaceutical Isolators', 'Sensor Fragment',
    'Atypical Encryption Archives', 'Peculiar Shield Frequency Data',
    'Ship Flight Data', 'Ship Systems Data',
    'Bio-Mechanical Conduits', 'Propulsion Elements', 'Weapon Parts',
    'Wreckage Components', 'Caustic Shard', 'Corrosive Mechanisms',
}

NOTES_EXTRA = [
    'Расхождения источников зафиксированы в provenance.notes сборки: '
    'грейды обелисков Guardian в DSN (полосы VC..VR) противоречат rarity CSV '
    'FDevIDs (все Pattern *- Obelisk Data — грейд 4); приоритет — CSV.',
]


class DatasetBuildError(Exception):
    """Нарушение целостности датасета — fail-fast (docs/db-rules.md правило 6)."""


# ------------------------------------------------------------------ резолв
_NORM_RE = re.compile(r'[\s_\-]+')


def _norm(name: str) -> str:
    return _NORM_RE.sub('', str(name)).lower()


def build_name_resolver() -> dict:
    """lower/нормализованный ключ -> каноническое имя CSV (+ extra Thargoid)."""
    material_catalog.reload_catalog()
    _by_symbol, _by_norm, by_name = material_catalog.lookup_indexes()
    resolver = {}
    for canonical in by_name:
        resolver[_norm(canonical)] = by_name[canonical]['name']
    extra = material_catalog._read_extra_material_info(
        material_catalog.DEFAULT_SYNTH_PATH)
    for name in extra:
        resolver[_norm(name)] = name
    return resolver


def resolve_curated(name: str, resolver: dict) -> str:
    raw = str(name).strip()
    key = _norm(ALIASES.get(raw.lower(), raw))
    canonical = resolver.get(key)
    if canonical is None:
        raise DatasetBuildError(
            'имя из таблицы источника не резолвится в каталог материалов: %r'
            % (name,))
    return canonical


def _prov(key: str, confidence: str = 'verified') -> dict:
    src = SOURCES[key]
    return {'source': key, 'title': src['title'], 'url': src['url'],
            'verified_at': src['retrieved'], 'confidence': confidence}


def _src(kind: str, where_ru: str, prov_key: str,
         confidence: str = 'verified', examples_ru: str | None = None) -> dict:
    out = {'kind': kind, 'where_ru': where_ru,
           'provenance': _prov(prov_key, confidence)}
    if examples_ru:
        out['examples_ru'] = examples_ru
    return out


# ------------------------------------------------------------- генерация
def _raw_sources(canonical: str, grade: int) -> tuple[list[dict], list[str]]:
    sources: list[dict] = []
    notes: list[str] = []
    sources.append(_src(
        'surface_mining',
        'Поверхность пригодных для посадки планет/лун: SRV сканирует радаром и '
        'добывает залежи; состав тела виден при FSS-скане. Правило составов '
        'тел (DSN): все грейд-1 + 3 грейд-2 + 2 грейд-3 + 1 грейд-4/5 '
        '(металлоносные тела — только Nickel и Iron)', 'ed-dsn'))
    if grade <= 3:
        sources.append(_src(
            'asteroid_res',
            'Астероидные пояса (RES): 0–5 фрагментов на астероид; материалы '
            'грейдов 4–5 в астероидах НЕ встречаются (DSN)', 'ed-dsn'))
    sources.append(_src(
        'ring_mining',
        'Кольца планет: добыча горным бурильщиком/SRV; состав кольца проверьте '
        'FSS-сканом; база кольцевых хотспотов — knowledge/'
        'mining_data_sources.md (сканы Spansh). Поштучная привязка «кольца '
        'дают сырьё этого материала» источниками не подтверждена — помечено '
        'estimate', 'mining-md', confidence='estimate'))
    sources.append(_src(
        'geological_poi',
        'Геологические/биологические POI поверхности (гейзеры, кристаллы, '
        'Brain Trees): фрагменты материалов этого тела с высокой долей '
        'редких грейдов (DSN)', 'ed-dsn'))
    sources.append(_src(
        'mission_reward',
        'Награды за миссии (обычно 1–5 единиц, DSN)', 'ed-dsn'))
    if canonical in CRYSTAL_SHARD_SITES:
        sources.append(_src(
            'biological_crystal_shard_site',
            'Биологический сайт кристаллических шардов (грейд-4 сырьё): '
            'раскрыть тело DSS, найти тёмно-синие Areas, сбить шарды '
            'flak-орудием и собрать коллектор-лимпами (гайд AXI)', 'axi-wiki',
            examples_ru=CRYSTAL_SHARD_SITES[canonical]))
    if canonical == 'Selenium':
        sources.append(_src(
            'biological_brain_tree_site',
            'Selenium — самый сложный сырой материал: дропается только из '
            'залежей грейда 2; известных сайтов кристаллических шардов нет — '
            'фармится Brain Trees (гайд AXI)', 'axi-wiki',
            examples_ru=SELENIUM_BRAIN_TREES))
        notes.append('Сайты Brain Trees для Selenium — гайд AXI '
                     '(wiki.antixenoinitiative.com, 2027-01-02)')
    if canonical in ('Iron', 'Nickel'):
        notes.append('Metal-rich тела содержат только Nickel и Iron (DSN)')
    return sources, notes


def _manufactured_sources(canonical: str,
                          man_idx: dict) -> tuple[list[dict], list[str]]:
    sources: list[dict] = []
    notes: list[str] = []
    for cls, g in sorted(man_idx['npc'].get(canonical, ())):
        sources.append(_src(
            'npc_drop',
            'Дроп при уничтожении: %s (грейд %d, DSN)'
            % (NPC_CLASS_RU[cls], g), 'ed-dsn'))
    for key, g in sorted(man_idx['uss'].get(canonical, ())):
        sources.append(_src(
            'signal_source',
            'Сигнальный источник: %s — грейд %d (DSN)'
            % (USS_WHERE_RU[key], g), 'ed-dsn'))
    sources.append(_src(
        'poi_salvage',
        'POI поверхности-human origin (брошенные базы, обломки кораблей: '
        'Dav\'s Hope и др. — каталог Canonn surface-sites): материалы '
        'собираются в SRV; инстанс обновляется релогом/прыжком (DSN)',
        'ed-dsn'))
    sources.append(_src(
        'mission_reward',
        'Награды за миссии и Powerplay (обычно 1–5 единиц, DSN)', 'ed-dsn'))
    if canonical in ('Biotech Conductors', 'Exquisite Focus Crystals'):
        notes.append('Из HGE НЕ добываются — по гайду AXI берутся из миссий '
                     'или кросс-обменом у Material Trader')
    if canonical == 'Biotech Conductors':
        notes.append('Biotech Conductors: по AXI — миссии/кросс-обмен; '
                     'дроп-таблицы DSN материал не упоминают')
    return sources, notes


def _encoded_sources(canonical: str,
                     enc_idx: dict) -> tuple[list[dict], list[str]]:
    sources: list[dict] = []
    notes: list[str] = []
    for cls, g in sorted(enc_idx['ship'].get(canonical, ())):
        sources.append(_src(
            'scan_ships',
            'Сканирование NPC-кораблей (%s) в суперкруизе/обычном '
            'пространстве — грейд %d (DSN)'
            % (NPC_CLASS_RU[cls], g), 'ed-dsn'))
    for key, g in sorted(enc_idx['uss'].get(canonical, ())):
        sources.append(_src(
            'signal_source',
            'Сигнальный источник: %s — грейд %d (DSN); данные также дают '
            'спутники в космических POI' % (USS_WHERE_RU[key], g),
            'ed-dsn'))
    if enc_idx['wake'].get(canonical):
        sources.append(_src(
            'fsd_wake_scan',
            'Сканирование FSD-следа прыгающего корабля (нужен сканер FSD '
            'wakes, DSN)', 'ed-dsn'))
    if enc_idx['base'].get(canonical):
        sources.append(_src(
            'base_data_scan',
            'Сканирование дата-точек на планетных базах/брошенных базах в '
            'SRV (релог обновляет инстанс, DSN)', 'ed-dsn'))
    sources.append(_src(
        'mission_reward',
        'Награды за миссии (обычно 1–5 единиц, DSN)', 'ed-dsn'))
    notes.append('Высокогрейдные encoded-материалы также фармятся у обломков '
                 'Cobra Jameson (HIP 12099, сканировать красные дата-маяки '
                 'Data Link Scanner — гайд AXI)')
    return sources, notes


def _guardian_sources(canonical: str) -> tuple[list[dict], list[str]]:
    if canonical in GUARDIAN_PATTERN_DATA:
        return ([_src('guardian_site',
                      'Сканирование обелисков на активных сайтах Guardian '
                      '(дроп случайный, требуется много релогов, DSN/AXI)',
                      'ed-dsn',
                      examples_ru=GUARDIAN_SITE_EXAMPLES_RU)],
                ['Грейды обелисков в CSV FDevIDs — все 4; полосы грейдов DSN '
                 'противоречат CSV (приоритет CSV)'])
    if canonical in GUARDIAN_BLUEPRINT_SEGMENTS:
        return ([_src('guardian_site',
                      'Сайты Guardian: каждый активный сайт даёт один тип '
                      'сегмента чертёжа (Weapon/Module/Vessel — гайд AXI)',
                      'axi-wiki',
                      examples_ru=GUARDIAN_SITE_EXAMPLES_RU)], [])
    return ([_src('guardian_site',
                  'Активные сайты Guardian: дроп с разрушаемых панелей и '
                  'уничтоженных sentinels (DSN/AXI); часть материалов '
                  'требует уничтожения sentinel-сторожей', 'ed-dsn',
                  examples_ru=GUARDIAN_SITE_EXAMPLES_RU)], [])


def _thargoid_sources(canonical: str) -> list[dict]:
    return [_src('thargoid_site',
                 'Точка единственного источника: базы/structures Thargoid — '
                 'дроп с панелей и уничтоженных Thargoid sentinels (DSN)',
                 'ed-dsn')]


def build_dataset(now: str = '2027-01-02') -> dict:
    """Сборка датасета из каталога + вшитых таблиц источников. Чисто: без
    сети; каталог и API обмена читаются только на чтение."""
    material_catalog.reload_catalog()
    if not material_catalog.is_available():
        raise DatasetBuildError(
            'каталог материалов недоступен: %s' % material_catalog.DEFAULT_CSV_PATH)
    resolver = build_name_resolver()
    _by_symbol, _by_norm, by_name = material_catalog.lookup_indexes()
    extra = material_catalog._read_extra_material_info(
        material_catalog.DEFAULT_SYNTH_PATH)

    # Индекс «каноническое имя -> откуда/в каком грейде упоминается» для вшитых
    # таблиц Manufactured/Encoded; резолв каждого имени — fail-fast (ALIASES +
    # нормализация; опечатка в таблице = DatasetBuildError при сборке).
    man_idx: dict = {'npc': {}, 'uss': {}}
    for cls, table in MANUFACTURED_NPC_DROPS.items():
        for grade, names in table.items():
            for n in names:
                man_idx['npc'].setdefault(resolve_curated(n, resolver), set())\
                    .add((cls, grade))
    for key, table in MANUFACTURED_USS.items():
        for grade, names in table.items():
            for n in names:
                base = resolve_curated(n.split(' (')[0], resolver)
                man_idx['uss'].setdefault(base, set()).add((key, grade))
    enc_idx: dict = {'ship': {}, 'uss': {}, 'wake': {}, 'base': {}}
    for cls, table in ENCODED_SHIP_SCANS.items():
        for grade, names in table.items():
            for n in names:
                enc_idx['ship'].setdefault(resolve_curated(n, resolver), set())\
                    .add((cls, grade))
    for key, table in ENCODED_USS.items():
        for grade, names in table.items():
            for n in names:
                enc_idx['uss'].setdefault(resolve_curated(n, resolver), set())\
                    .add((key, grade))
    for grade, names in ENCODED_WAKE_SCAN.items():
        for n in names:
            enc_idx['wake'].setdefault(resolve_curated(n, resolver), set())\
                .add(grade)
    for grade, names in ENCODED_BASE_DATAPOINTS.items():
        for n in names:
            enc_idx['base'].setdefault(resolve_curated(n, resolver), set())\
                .add(grade)
    for n in (GUARDIAN_SITE_MATERIALS + GUARDIAN_PATTERN_DATA
              + GUARDIAN_BLUEPRINT_SEGMENTS + THARGOID_SITE_MATERIALS):
        resolve_curated(n, resolver)

    materials: dict = {}
    entries = ([dict(e) for e in by_name.values()]
               + [dict(extra[n]) for n in sorted(extra)])
    all_names = sorted(e['name'] for e in entries)
    for info in entries:
        canonical = info['name']
        p = material_trader.material_params(canonical)
        if p is None:  # защита: каталог только что прочитан — не должно быть
            raise DatasetBuildError('материал не резолвится в params: %r'
                                    % canonical)
        grade = p['grade'] if isinstance(p['grade'], int) else None
        category = p['category']
        tradable = material_trader.is_tradable_material(p)
        trader_type = None
        if tradable:
            for tt in material_trader.TRADER_TYPES:
                allowed = material_trader._categories_for_type(tt)
                if allowed is not None and category in allowed:
                    trader_type = tt
                    break
        notes: list[str] = []
        sources: list[dict] = []
        coverage = 'unknown'
        if canonical in UNKNOWN_MATERIALS:
            notes.append('Источники добычи/покупки в изученных источниках '
                         '(ed-dsn.net, AXI wiki, каталог FDevIDs) НЕ '
                         'подтверждены — «неизвестно», а не «негде взять»; '
                         'уточнить по игре/свежим источникам')
            if canonical in ('Caustic Shard', 'Corrosive Mechanisms'):
                notes.append('Материалы Thargoid из provenance.'
                             'extra_material_info справочника синтеза '
                             '(data/synthesis/synthesis_recipes.json): '
                             'источник добычи не подтверждён')
            if canonical in ('Ship Flight Data', 'Ship Systems Data',
                             'Bio-Mechanical Conduits', 'Propulsion Elements',
                             'Weapon Parts', 'Wreckage Components'):
                notes.append('Категория None — у Material Trader не '
                             'обменивается')
        elif (info.get('type') or '') == 'Raw':
            sources, notes2 = _raw_sources(canonical, grade or 0)
            notes.extend(notes2)
            coverage = ('ok' if (canonical in CRYSTAL_SHARD_SITES
                                 or canonical == 'Selenium')
                        else 'partial')
        elif (info.get('type') or '') == 'Manufactured':
            if canonical in GUARDIAN_SITE_MATERIALS:
                sources, notes2 = _guardian_sources(canonical)
                notes.extend(notes2)
                coverage = 'ok'
            elif canonical in THARGOID_SITE_MATERIALS:
                sources = _thargoid_sources(canonical)
                coverage = 'ok'
            else:
                sources, notes2 = _manufactured_sources(canonical, man_idx)
                notes.extend(notes2)
                coverage = 'ok' if (man_idx['npc'].get(canonical)
                                    or man_idx['uss'].get(canonical)) \
                    else 'partial'
        elif (info.get('type') or '') == 'Encoded':
            if canonical in GUARDIAN_PATTERN_DATA:
                sources, notes2 = _guardian_sources(canonical)
                notes.extend(notes2)
                coverage = 'ok'
            elif canonical in GUARDIAN_BLUEPRINT_SEGMENTS:
                sources, notes2 = _guardian_sources(canonical)
                notes.extend(notes2)
                coverage = 'ok'
            elif canonical in THARGOID_SITE_MATERIALS:
                sources = _thargoid_sources(canonical)
                coverage = 'ok'
            else:
                sources, notes2 = _encoded_sources(canonical, enc_idx)
                notes.extend(notes2)
                coverage = 'ok' if (enc_idx['ship'].get(canonical)
                                    or enc_idx['uss'].get(canonical)
                                    or enc_idx['wake'].get(canonical)
                                    or enc_idx['base'].get(canonical)) \
                    else 'partial'
        else:
            notes.append('Тип материала вне разобранной классификации — '
                         'источники не подтверждены')
        # Признак обмена у Material Trader (API material_trader — только чтение)
        if tradable and trader_type:
            econs = sorted(material_trader.TRADER_ECONOMIES[trader_type])
            sources.append(_src(
                'material_trader_exchange',
                'Обмен у Material Trader (%s Materials Trader): станции '
                'экономик %s; условия появления — см. exchange note модуля'
                % (trader_type, ', '.join(econs)), 'material-trader'))
        elif category is None:
            notes.append('Особая категория (Guardian/Thargoid/специальные) — '
                         'у Material Trader не обменивается: только добыча/'
                         'сканирование/миссии')
        entry = {
            'type': info.get('type'),
            'grade': grade,
            'category': category,
            'tradable_at_material_trader': bool(tradable),
            'trader_type': trader_type,
            'coverage': coverage,
            'sources': sources,
            'notes': notes,
        }
        materials[canonical] = entry

    # ---- acceptance (fail-fast)
    errors: list[str] = []
    if set(materials) != set(all_names):
        errors.append('покрытие каталога неполное: %r'
                      % sorted(set(all_names) - set(materials)))
    for name, e in materials.items():
        for s in e['sources']:
            prov = s.get('provenance') or {}
            if not prov.get('source') or not prov.get('verified_at'):
                errors.append('%s: источник %r без provenance' % (name, s))
            if prov.get('confidence') not in ('verified', 'estimate'):
                errors.append('%s: недопустимая confidence %r'
                              % (name, prov.get('confidence')))
    if errors:
        raise DatasetBuildError('; '.join(errors))

    stats = {
        'materials_total': len(materials),
        'by_coverage': {},
        'by_type': {},
        'tradable_count': sum(1 for e in materials.values()
                              if e['tradable_at_material_trader']),
    }
    for e in materials.values():
        stats['by_coverage'][e['coverage']] = \
            stats['by_coverage'].get(e['coverage'], 0) + 1
        stats['by_type'][str(e['type'])] = \
            stats['by_type'].get(str(e['type']), 0) + 1

    return {
        'schema_version': SCHEMA_VERSION,
        'built_at': now,
        'generator': 'tools/knowledge/build_material_sources.py',
        'provenance': {
            'sources': [{'key': k, **v} for k, v in SOURCES.items()],
            'catalog': 'data/fdevids/material.csv (FDevIDs, tools/sync)',
            'exchange_rules': 'data/synthesis/material_trader_tables.json '
                              '(wiki Material Trader) через app/material_trader.py',
            'notes': NOTES_EXTRA,
        },
        'materials': materials,
        'stats': stats,
    }


def dumps(dataset: dict) -> str:
    """Детерминированный JSON-текст датасета (идемпотентный побайтово)."""
    return json.dumps(dataset, ensure_ascii=False, indent=2,
                      sort_keys=True) + '\n'


def validate_dataset(dataset: dict) -> list:
    """Валидация готового датасета (для тестов/приёмки): список ошибок, [] — ок."""
    errors = []
    if not isinstance(dataset, dict):
        return ['датасет не dict']
    if dataset.get('schema_version') != SCHEMA_VERSION:
        errors.append('schema_version != %d' % SCHEMA_VERSION)
    materials = dataset.get('materials')
    if not isinstance(materials, dict) or not materials:
        return errors + ['materials пуст или не dict']
    for name, e in materials.items():
        for field in ('type', 'grade', 'category',
                      'tradable_at_material_trader', 'trader_type',
                      'coverage', 'sources', 'notes'):
            if field not in e:
                errors.append('%s: нет поля %r' % (name, field))
        if e.get('coverage') not in ('ok', 'partial', 'unknown'):
            errors.append('%s: coverage=%r' % (name, e.get('coverage')))
        if not isinstance(e.get('sources'), list):
            errors.append('%s: sources не list' % name)
            continue
        for s in e['sources']:
            prov = (s or {}).get('provenance') or {}
            if not prov.get('source') or not prov.get('verified_at'):
                errors.append('%s: источник %r без provenance' % (name, s))
            if prov.get('confidence') not in ('verified', 'estimate'):
                errors.append('%s: confidence=%r'
                              % (name, prov.get('confidence')))
        if e.get('tradable_at_material_trader') and not e.get('trader_type'):
            errors.append('%s: tradable без trader_type' % name)
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--output', default=str(ROOT / DATASET_RELPATH))
    parser.add_argument('--now', default=None,
                        help='дата built_at (YYYY-MM-DD; по умолчанию — '
                             'сегодняшняя)')
    args = parser.parse_args()
    now = args.now
    if not now:
        from datetime import date
        now = date.today().isoformat()
    try:
        dataset = build_dataset(now=now)
    except DatasetBuildError as exc:
        print('BUILD FAILED: %s' % exc, file=sys.stderr)
        return 1
    errors = validate_dataset(dataset)
    if errors:
        print('VALIDATION FAILED:\n  ' + '\n  '.join(errors), file=sys.stderr)
        return 1
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(dumps(dataset), encoding='utf-8', newline='\n')
    st = dataset['stats']
    print('OK: %s — материалов %d (tradable %d), coverage %s'
          % (out, st['materials_total'], st['tradable_count'],
             st['by_coverage']))
    return 0


if __name__ == '__main__':
    sys.exit(main())