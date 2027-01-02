"""Откуда взять материал: справочник источников + связка с Material Trader.

Заказ F2-B (instructions/2027-01-02-followup/PLAN.md §F2-B, 2027-01-02).
Замыкает петлю «материал понизился/в дефиците → что делать»: для каждого
материала каталога — где добыть/где купить (тип объекта: поверхность, RES,
кольца, сигнальные источники, NPC-дроп, сканы, Guardian/Thargoid-сайты) и
можно ли обменять у Material Trader.

Данные — производный датасет `data/material_sources.json` (сборка
tools/knowledge/build_material_sources.py, идемпотентная, офлайн; provenance
у каждой записи источника — docs/db-rules.md). Модуль ЧИСТЫЙ: без Qt, без
сети; путь к data/ — app/paths.project_root() (frozen-safe). Признак
«обмениваем у Material Trader» НЕ дублируется: вычисляется импортом
app/material_trader.py (только чтение его API: material_params,
is_tradable_material, TRADER_ECONOMIES).

ЧЕСТНОСТЬ («неизвестно» ≠ 0):
- материал не найден в реестре -> status='unknown_material', источники
  пусты с явной пометкой «источники неизвестны» (это НЕ «негде взять»);
- датасет отсутствует/бит -> status='dataset_unavailable', при этом блок
  обмена (material_trader) считается независимо и остаётся доступным;
- coverage датасета: 'ok' (есть подтверждённые поштучные источники),
  'partial' (только источники уровня категории), 'unknown' (источники не
  подтверждены изученными источниками — см. notes записи).

UI-хук (таблицы дефицита) — волна F4; дефицит НЕ пересчитывается здесь:
считает journal_materials.compute_material_shortage / fit_tier_engineering /
synthesis_calc. Для них — заготовка summary_for_deficit(deficit_mapping).
"""
from __future__ import annotations

import json
from pathlib import Path

from app import material_trader
from app import paths

DEFAULT_SOURCES_RELPATH = Path('data') / 'material_sources.json'

_sources_cache: dict | None = None  # None — ещё не загружен


def _sources_path(path=None) -> Path:
    if path is not None:
        return Path(path)
    return paths.project_root() / DEFAULT_SOURCES_RELPATH


def _load_sources(path=None) -> dict:
    """Чтение датасета. НИКОГДА не бросает на отсутствующем/битом файле:
    {'available': False, 'error_ru': ..., 'data': None}."""
    p = _sources_path(path)
    try:
        data = json.loads(Path(p).read_text(encoding='utf-8'))
    except OSError:
        return {'available': False, 'data': None,
                'error_ru': ('справочник источников материалов не найден: '
                             '%s (выполните сборку tools/knowledge/'
                             'build_material_sources.py или переустановите '
                             'данные)' % p)}
    except ValueError:
        return {'available': False, 'data': None,
                'error_ru': 'справочник источников повреждён (не JSON): %s' % p}
    if not isinstance(data, dict) or not isinstance(data.get('materials'), dict):
        return {'available': False, 'data': None,
                'error_ru': 'справочник источников имеет неверный формат: %s' % p}
    return {'available': True, 'data': data, 'error_ru': None}


def load_sources(path=None) -> dict:
    """Загрузка справочника (с кэшем по пути по умолчанию; явный path — без
    кэша, для тестов). Возвращает {'available', 'data', 'error_ru'}."""
    global _sources_cache
    if path is None:
        if _sources_cache is None:
            _sources_cache = _load_sources()
        loaded = _sources_cache
    else:
        loaded = _load_sources(path)
    return {'available': loaded['available'],
            'data': loaded['data'],
            'error_ru': loaded['error_ru']}


def reload_sources(path=None) -> bool:
    """Перечитывает кэш (путь по умолчанию — реальный data/; явный path —
    подставляет его в кэш, чтобы сценарий «датасет отсутствует» действовал
    на весь модуль). Возвращает available."""
    global _sources_cache
    _sources_cache = _load_sources(path)
    return bool(_sources_cache['available'])


def is_available() -> bool:
    """True — справочник источников загружен и доступен."""
    return bool(load_sources()['available'])


# ------------------------------------------------------------- обмен (MT API)

def _exchange_info(params: dict | None) -> dict:
    """Блок «обмен у Material Trader» через API material_trader (чтение).
    params=None (материал не в реестре) — tradable=None: НЕ «нет», а
    «неизвестно, материал не найден в реестре»."""
    if params is None:
        return {'tradable': None, 'trader_type': None,
                'note_ru': ('материал не найден в реестре — признак обмена '
                            'у Material Trader неизвестен')}
    tradable = material_trader.is_tradable_material(params)
    if not tradable:
        category = params.get('category')
        if not category:
            note = ('у Material Trader не обменивается (особая категория '
                    'Guardian/Thargoid/специальные): только добыча/'
                    'сканирование/миссии')
        else:
            note = ('не входит в обменные таблицы Material Trader: тип или '
                    'категория не соответствуют ни одному типу торговца')
        return {'tradable': False, 'trader_type': None, 'note_ru': note}
    trader_type = None
    category = params.get('category')
    for tt in material_trader.TRADER_TYPES:
        allowed = material_trader._categories_for_type(tt)
        if allowed is not None and category in allowed:
            trader_type = tt
            break
    econs = sorted(material_trader.TRADER_ECONOMIES[trader_type]) \
        if trader_type else []
    return {'tradable': True, 'trader_type': trader_type,
            'economies': econs,
            'note_ru': ('обменивается у %s Materials Trader (станции '
                        'экономик %s)' % (trader_type, ', '.join(econs))
                        if trader_type else 'обмен доступен')}


# ------------------------------------------------------------------ API

def sources_for_material(name_or_symbol: str) -> dict:
    """Источники одного материала по каноническому имени, токену журнала или
    символу (резолв через material_catalog/material_trader).

    Статусы:
    - 'ok' — запись датасета найдена (sources могут быть уровня категории,
      см. coverage);
    - 'unknown_material' — материал не найден в реестре/датасете: sources=[],
      честная пометка «источники неизвестны» (НЕ «негде взять», НЕ 0);
    - 'dataset_unavailable' — датасет не загружен/бит; блок обмена при этом
      считается независимо через material_trader.

    Поля: name, found_in_catalog, type, grade, category, sources (list),
    notes (list), coverage, exchange (dict), note_ru."""
    raw = str(name_or_symbol or '').strip()
    params = material_trader.material_params(raw) if raw else None
    exchange = _exchange_info(params)
    base = {'name': params['name'] if params else raw,
            'found_in_catalog': params is not None,
            'type': params.get('type') if params else None,
            'grade': params.get('grade') if params else None,
            'category': params.get('category') if params else None}
    if params is None:
        return {**base, 'status': 'unknown_material', 'sources': [],
                'notes': [], 'coverage': None, 'exchange': exchange,
                'note_ru': ('материал «%s» не найден в реестре материалов: '
                            'источники НЕИЗВЕСТНЫ (это не «негде взять») — '
                            'проверьте написание или обновите данные '
                            '(data/fdevids/material.csv)' % raw)}
    loaded = load_sources()
    if not loaded['available']:
        return {**base, 'status': 'dataset_unavailable', 'sources': [],
                'notes': [], 'coverage': None, 'exchange': exchange,
                'note_ru': loaded['error_ru'] or
                'справочник источников недоступен'}
    entry = (loaded['data'].get('materials') or {}).get(params['name'])
    if entry is None:
        return {**base, 'status': 'unknown_material', 'sources': [],
                'notes': [], 'coverage': None, 'exchange': exchange,
                'note_ru': ('материал «%s» есть в реестре, но не покрыт '
                            'справочником источников — источники неизвестны'
                            % params['name'])}
    return {**base, 'status': 'ok',
            'sources': [dict(s) for s in entry.get('sources') or []],
            'notes': [str(n) for n in entry.get('notes') or []],
            'coverage': entry.get('coverage'),
            'exchange': exchange,
            'note_ru': None}


def summary_for_deficit(deficit_mapping) -> dict:
    """Заготовка UI-хука F4: на каждый дефицитный материал — источники +
    обмен у Material Trader. Дефицит НЕ пересчитывается: deficit_mapping —
    ГОТОВЫЙ {имя_или_символ: сколько_нужно} (например shortage['missing'] из
    journal_materials.compute_material_shortage или {name: need} из
    fit_tier_engineering/synthesis_calc).

    'неизвестно' ≠ 0: материал, не найденный в реестре/датасете, получает
    status='unknown_material' и пометку неизвестности — подстановки «0
    источников = негде взять» нет. needed не-целое/<0 — честная пометка в
    item['needed_note'], расчёт не выдумывается.

    Возвращает {'status': 'ok'|'empty'|'invalid_input'|'partial',
                'items': [...], 'conditions_note': str|None, 'note_ru': str}.
    conditions_note (условия появления Material Trader) включается, когда
    хотя бы один материал обмениваем."""
    if not isinstance(deficit_mapping, dict):
        return {'status': 'invalid_input', 'items': [],
                'conditions_note': None,
                'note_ru': 'deficit_mapping должен быть dict '
                           '{имя: сколько_нужно} (получено %s)'
                           % type(deficit_mapping).__name__}
    items: list = []
    any_tradable = False
    unknown_count = 0
    for key, needed in deficit_mapping.items():
        needed_ok = (isinstance(needed, int) and not isinstance(needed, bool)
                     and needed >= 0)
        res = sources_for_material(str(key))
        item = {'input': str(key), 'needed': needed if needed_ok else needed,
                'needed_ok': needed_ok}
        if not needed_ok:
            item['needed_note'] = ('количество %r не разобрано: ожидалось '
                                   'целое >= 0' % (needed,))
        item.update({k: res[k] for k in ('name', 'found_in_catalog', 'type',
                                         'grade', 'category', 'status',
                                         'sources', 'notes', 'coverage',
                                         'exchange', 'note_ru')})
        if res['status'] != 'ok':
            unknown_count += 1
        if (res.get('exchange') or {}).get('tradable'):
            any_tradable = True
        items.append(item)
    if not items:
        return {'status': 'empty', 'items': [], 'conditions_note': None,
                'note_ru': 'список дефицита пуст'}
    note = None
    if unknown_count:
        note = ('%d из %d позиций без подтверждённых источников — '
                '«источники неизвестны», а не «негде взять»'
                % (unknown_count, len(items)))
    return {'status': 'partial' if unknown_count else 'ok',
            'items': items,
            'conditions_note': (material_trader.exchange_conditions_note()
                                if any_tradable else None),
            'note_ru': note}


def dataset_stats() -> dict:
    """Статистика справочника (для отчётов/самопроверки): total, по
    coverage/type, tradable. При недоступном датасете — {'available': False}."""
    loaded = load_sources()
    if not loaded['available']:
        return {'available': False, 'error_ru': loaded['error_ru']}
    data = loaded['data']
    stats = data.get('stats') or {}
    return {'available': True,
            'built_at': data.get('built_at'),
            'materials_total': stats.get('materials_total'),
            'by_coverage': stats.get('by_coverage'),
            'by_type': stats.get('by_type'),
            'tradable_count': stats.get('tradable_count')}