"""Material Trader: калькулятор обмена материалов и поиск станций с услугой.

Правила обмена — статья Fandom «Material Trader»
(https://www.elitedangerous.fandom.com/wiki/Material_Trader): три типа торговцев
(Raw / Manufactured / Encoded), каждый меняет материалы ТОЛЬКО своего типа;
точные матрицы 5×5 хранятся в data/synthesis/material_trader_tables.json
(provenance в файле; резервная копия — instructions/2027-01-02-fit-tiers/ref/).

Модуль ЧИСТЫЙ: калькулятор обмена и офлайн-поиск кандидатов по локальному
кэшу станций НИКОГДА не делают сетевых вызовов. Сеть — только в явно
названной функции fetch_material_trader_stations_online (явное действие
пользователя; Spansh, пауза >= 2 с, stop_event, graceful-ошибки).

Путь к data/ — paths.project_root(): в исходном режиме это корень репозитория,
в собранном PyInstaller — папка рядом с exe (данные кладутся рядом, spec
.datas пуст — см. build/EDTraderAssistant.spec и доктест app/paths.py).
"""
from __future__ import annotations

import json
import math
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from app import material_catalog
from app import paths

# ---------------------------------------------------------------- константы
# Допустимые категории по типам (сверено с data/fdevids/material.csv, 2027-01-02:
# все уникальные category CSV кроме None/'None' покрыты этими списками — тест).
RAW_CATEGORIES = frozenset({'1', '2', '3', '4', '5', '6', '7'})
MANUFACTURED_CATEGORIES = frozenset({
    'Chemical', 'Thermic', 'Heat', 'Conductive', 'Mechanical Components',
    'Capacitors', 'Shielding', 'Composite', 'Crystals', 'Alloys'})
ENCODED_CATEGORIES = frozenset({
    'Emission Data', 'Wake Scans', 'Shield Data', 'Encryption Files',
    'Data Archives', 'Encoded Firmware'})
TRADER_TYPES = ('Raw', 'Manufactured', 'Encoded')

# Тип торговца -> экономики станций (normalized lower().strip(); 'hightech' —
# возможное написание без пробела). Источник правил: wikitext Material Trader.
TRADER_ECONOMIES = {
    'Raw': frozenset({'refinery', 'extraction'}),
    'Manufactured': frozenset({'extraction', 'industrial'}),
    'Encoded': frozenset({'high tech', 'military', 'hightech'}),
}

# Название услуги Material Trader в списках services станций (Spansh поле
# services в ответах на 2027-01-02 ОТСУТСТВУЕТ — см. доктест
# fetch_material_trader_stations_online; нормализуем defensively).
MATERIAL_TRADER_SERVICE = 'material trader'

# Справочные ссылки для РУЧНОГО открытия пользователем (модуль сам не открывает):
INARA_NEAREST_URL = 'https://inara.cz/galaxy-nearest/25/9163/'
EDSM_STATIONS_URL = ('https://www.edsm.net/en/search/stations/index/'
                     'cmdrPosition/Sol/service/71/sortBy/distanceCMDR')

# Онлайн-поиск (единственная сетевая функция модуля):
SPANSH_BASE_URL = 'https://spansh.co.uk'
ONLINE_MAX_REQUESTS = 6        # бюджет HTTP-запросов на один вызов поиска
ONLINE_PAUSE_S = 2.0           # пауза между запросами, не меньше
ONLINE_TIMEOUT_S = 30          # таймаут одного запроса
_ONLINE_UA = 'EDTraderAssistant/1.0 (material trader station search)'

DEFAULT_TABLES_RELPATH = Path('data') / 'synthesis' / 'material_trader_tables.json'


class MaterialTraderDataError(Exception):
    """Данные обмена недоступны/биты — UI показывает строку ошибки данных."""


# ------------------------------------------------- загрузка таблиц обмена

def _tables_path(path=None) -> Path:
    if path is not None:
        return Path(path)
    return paths.project_root() / DEFAULT_TABLES_RELPATH


def load_trade_tables(path=None) -> dict:
    """Загрузка матриц обмена. НИКОГДА не бросает на отсутствующем/битом файле:
    {'ok': False, 'error': <понятный текст>, 'same_category': None,
     'cross_category': None}. При ok=True — same_category/cross_category как
    списки 5x5 (ячейка: None либо [input_qty, output_qty, star_bool])."""
    p = _tables_path(path)
    try:
        data = json.loads(Path(p).read_text(encoding='utf-8'))
    except OSError:
        return {'ok': False, 'same_category': None, 'cross_category': None,
                'error': ('таблицы обмена Material Trader не найдены: проверьте файл '
                          '%s (переустановка/синхронизация данных)' % p)}
    except ValueError:
        return {'ok': False, 'same_category': None, 'cross_category': None,
                'error': 'файл таблиц обмена Material Trader повреждён (не JSON): %s' % p}
    if not isinstance(data, dict):
        return {'ok': False, 'same_category': None, 'cross_category': None,
                'error': 'файл таблиц обмена Material Trader имеет неверный формат'}
    for key in ('same_category', 'cross_category'):
        m = data.get(key)
        if not isinstance(m, list) or len(m) != 5 \
                or any(not isinstance(row, list) or len(row) != 5 for row in m):
            return {'ok': False, 'same_category': None, 'cross_category': None,
                    'error': 'матрица %s в таблицах обмена имеет размер != 5x5' % key}
    return {'ok': True, 'error': None,
            'same_category': data['same_category'],
            'cross_category': data['cross_category']}


# ------------------------------------------------- параметры материала

def _norm_category(category) -> str | None:
    """Нормализация category: пустая строка/None/'None'/'null' -> None."""
    if category is None:
        return None
    s = str(category).strip()
    if not s or s.lower() in ('none', 'null'):
        return None
    return s


def material_params(name_or_symbol: str) -> dict | None:
    """Параметры материала по каноническому английскому имени (или токену
    журнала/символу — сначала material_catalog.resolve_material_name):
    {'name', 'type', 'grade' (int из rarity), 'category' (нормализованная
    строка или None)} или None, если материал не найден в реестре."""
    if not name_or_symbol:
        return None
    canonical = material_catalog.resolve_material_name(name_or_symbol)
    if canonical is None:
        # Thargoid-материалы из extra_material_info (Caustic Shard, Corrosive
        # Mechanisms) в индексных картах каталога НЕ участвуют (токены журнала
        # не подтверждены) — ищем запись напрямую по точному имени.
        info = material_catalog.info_by_name(name_or_symbol)
    else:
        info = material_catalog.info_by_name(canonical)
    if info is None:
        return None
    grade = info.get('grade')
    if not isinstance(grade, int):
        try:
            grade = int(info.get('rarity'))
        except (TypeError, ValueError):
            grade = None
    return {'name': info.get('name') or canonical,
            'type': (info.get('type') or '').strip() or None,
            'grade': grade,
            'category': _norm_category(info.get('category'))}


def _categories_for_type(mtype: str) -> frozenset | None:
    return {'Raw': RAW_CATEGORIES, 'Manufactured': MANUFACTURED_CATEGORIES,
            'Encoded': ENCODED_CATEGORIES}.get(mtype)


def is_tradable_material(name_or_params) -> bool:
    """Торгуется ли материал у Material Trader: category нормализована и не
    пустая, type в {'Raw','Manufactured','Encoded'}, category входит в
    допустимый список категорий своего типа. Принимаает имя/символ или уже
    готовый params-словарь. Для Guardian/Thargoid (category None, в т.ч.
    Caustic Shard / Corrosive Mechanisms из extra_material_info) — False."""
    p = name_or_params if isinstance(name_or_params, dict) else material_params(name_or_params)
    if not p:
        return False
    if p.get('type') not in TRADER_TYPES:
        return False
    cat = _norm_category(p.get('category'))
    if cat is None:
        return False
    allowed = _categories_for_type(p['type'])
    return allowed is not None and cat in allowed


def _all_catalog_entries() -> list[dict]:
    """Все записи реестра материалов (public material_catalog.lookup_indexes,
    карта by_name) как плоский список params-словарей. Пусто при недоступном
    каталоге. Свой парсер CSV не дублируем — один источник истины."""
    try:
        _by_symbol, _by_norm, by_name = material_catalog.lookup_indexes()
    except Exception:  # noqa: BLE001 — каталог может быть в непредвиденном состоянии
        return []
    out = []
    for entry in by_name.values():
        out.append({'name': entry.get('name'),
                    'type': (entry.get('type') or '').strip() or None,
                    'grade': entry.get('grade') if isinstance(entry.get('grade'), int)
                    else entry.get('rarity'),
                    'category': _norm_category(entry.get('category'))})
    return out


# ------------------------------------------------------- расчёт одной пары

def _fail(reason_ru: str, **extra) -> dict:
    out = {'can_trade': False, 'reason_ru': reason_ru,
           'input_qty': None, 'output_qty': None, 'repeats': None,
           'input_needed': None, 'output_received': None, 'surplus': None,
           'forbidden_star': False, 'theoretical_pack': None,
           'storage_warning': None, 'summary_ru': None}
    out.update(extra)
    return out


def compute_trade(input_name, target_name, want_n=1, storage_limit=None,
                  enforce_storage_limit=False) -> dict:
    """Расчёт обмена одной пары (исходный материал -> целевой) по матрицам
    Material Trader. Чистая функция: 0 сетевых вызовов.

    Семантика ячейки (input_qty, output_qty, star): отдать input_qty единиц
    входа -> получить output_qty единиц выхода одной минимальной сделкой пачки.
    Кратность: repeats = ceil(want_n / output_qty), input_needed = repeats *
    input_qty, output_received = repeats * output_qty (остаток сверх запроса).

    want_n: целое >= 1; при любом другом значении (включая 0, отрицательные,
    не-цлые, строки) возвращается can_trade=False с пояснением (исключение НЕ
    бросается — UI показывает причину строкой).

    storage_limit: модельный порог (None — не проверять). При
    input_needed > storage_limit добавляется storage_warning, но can_trade
    остаётся по факту таблицы; enforce_storage_limit=True дополнительно
    блокирует сделку (can_trade=False). По умолчанию False: реальный доступный
    фильтр — owned_count игрока из снимка журнала в find_best_exchanges.

    Ячейка '-' (None): если канонические имена входа и цели совпадают —
    «у вас уже выбран этот материал»; иначе «обмен между этими позициями в
    таблице отсутствует». Ячейка со звёздочкой (star=True): can_trade=False,
    forbidden_star=True (в игре недоступна из-за ограничения вместимости)."""
    try:
        want_ok = (isinstance(want_n, int) and not isinstance(want_n, bool)
                   and want_n >= 1)
    except Exception:  # noqa: BLE001
        want_ok = False
    if not want_ok:
        return _fail('want_n должен быть целым числом >= 1 (получено: %r)' % (want_n,))

    in_p = material_params(input_name)
    out_p = material_params(target_name)
    if in_p is None:
        return _fail('материал не найден в реестре материалов: «%s»' % input_name)
    if out_p is None:
        return _fail('материал не найден в реестре материалов: «%s»' % target_name)

    tables = load_trade_tables()
    if not tables.get('ok'):
        return _fail(tables.get('error') or 'таблицы обмена недоступны')

    # Особая категория (category None) проверяется РАНЬШЕ несовпадения типов:
    # для Guardian/Thargoid-материала честная причина — «не обменивается»,
    # а не «другой тип торговца».
    for p in (in_p, out_p):
        if not _norm_category(p.get('category')):
            return _fail(
                'материал «%s» особой/нестандартной категории (Guardian/'
                'Thargoid/специальные) — у Material Trader не обменивается, '
                'его нужно собрать или добыть' % p['name'],
                input_name=in_p['name'], target_name=out_p['name'])
    if in_p['type'] != out_p['type']:
        return _fail(
            'обмен невозможен: «%s» — %s, «%s» — %s. Material Trader меняет '
            'материалы только внутри своего типа (у Raw Materials Trader сырьё '
            'можно обменять только на сырое, у Manufactured Materials Trader — '
            'только manufactured, у Encoded Materials Trader — только '
            'encoded)' % (in_p['name'], in_p['type'], out_p['name'], out_p['type']),
            input_name=in_p['name'], target_name=out_p['name'])

    in_tradable = is_tradable_material(in_p)
    out_tradable = is_tradable_material(out_p)
    if not (in_tradable and out_tradable):
        bad = [p['name'] for p, t in ((in_p, in_tradable), (out_p, out_tradable)) if not t]
        return _fail(
            'материал(ы) %s не входят в обменную таблицу Material Trader '
            '(тип или категория не соответствуют ни одному типу торговца)'
            % ', '.join('«%s»' % n for n in bad),
            input_name=in_p['name'], target_name=out_p['name'])

    in_grade, out_grade = in_p['grade'], out_p['grade']
    if not (isinstance(in_grade, int) and 1 <= in_grade <= 5
            and isinstance(out_grade, int) and 1 <= out_grade <= 5):
        return _fail('грейд материала вне диапазона таблицы 1..5 (вход: %r, цель: %r)'
                     % (in_grade, out_grade),
                     input_name=in_p['name'], target_name=out_p['name'])

    same = in_p['category'] == out_p['category']
    matrix = tables['same_category'] if same else tables['cross_category']
    cell = matrix[out_grade - 1][in_grade - 1]

    if cell is None:
        if str(in_p['name']).strip().lower() == str(out_p['name']).strip().lower():
            reason = 'у вас уже выбран этот материал («%s»)' % in_p['name']
        else:
            reason = ('обмен между этими позициями в таблице отсутствует '
                      '(ячейка «-»: одинаковая категория и грейд)')
        return _fail(reason, input_name=in_p['name'], target_name=out_p['name'])

    input_qty, output_qty, star = int(cell[0]), int(cell[1]), bool(cell[2])
    if star:
        return _fail(
            'этот вариант обмена помечен в таблице Material Trader звёздочкой (*) '
            '— недоступен в игре из-за ограничения вместимости хранилища/сделки; '
            'выберите другой исходный материал',
            input_name=in_p['name'], target_name=out_p['name'],
            forbidden_star=True, theoretical_pack=[input_qty, output_qty])

    repeats = math.ceil(want_n / output_qty)
    input_needed = repeats * input_qty
    output_received = repeats * output_qty
    surplus = output_received - want_n
    result = {
        'can_trade': True, 'reason_ru': None,
        'input_name': in_p['name'], 'target_name': out_p['name'],
        'input_type': in_p['type'], 'category_in': in_p['category'],
        'category_out': out_p['category'], 'grade_in': in_grade,
        'grade_out': out_grade,
        'matrix': 'same_category' if same else 'cross_category',
        'input_qty': input_qty, 'output_qty': output_qty,
        'repeats': repeats, 'input_needed': input_needed,
        'output_received': output_received, 'surplus': surplus,
        'forbidden_star': False, 'theoretical_pack': None,
        'storage_warning': None, 'summary_ru': None,
    }
    if want_n % output_qty == 0:
        result['summary_ru'] = (
            'Для получения %d шт. «%s» нужно %d сделок пачками: отдать %d шт. '
            '«%s» и получить %d шт.'
            % (want_n, out_p['name'], repeats, input_needed, in_p['name'],
               output_received))
    else:
        result['summary_ru'] = (
            'Для получения ≥ %d шт. «%s» нужно %d сделок пачками: отдать %d шт. '
            '«%s» и получить %d шт. (фактически получите %d шт., остаток сверх '
            'запроса: %d шт.)'
            % (want_n, out_p['name'], repeats, input_needed, in_p['name'],
               output_qty, output_received, surplus))
    if storage_limit is not None and input_needed > int(storage_limit):
        result['storage_warning'] = (
            'потребуется %d единиц входного материала «%s» — проверьте, что в '
            'хранилище поместится это количество (модельный порог лимита '
            'storage_limit=%d)' % (input_needed, in_p['name'], int(storage_limit)))
        if enforce_storage_limit:
            result['can_trade'] = False
            result['reason_ru'] = result['storage_warning']
            result['summary_ru'] = None
    return result


def owned_by_name_from_snapshot(snapshot: dict | None) -> tuple[dict | None, str | None]:
    """({каноническое имя: количество}, note_ru) из снимка материалов журнала
    (app/journal_materials.read_journal_snapshot) для find_best_exchanges.

    Правило консервативного дефицита (как в journal_materials):
    - снимок None / unavailable / counts=None — остатки НЕизвестны:
      (None, пояснение) — find_best_exchanges(only_from_owned=True) вернёт
      status='unknown', а НЕ ложный дефицит «у игрока ничего нет»;
    - снимок с непустым unmatched — часть позиций может лежать под
      нераспознанными токенами: счётчики недостоверны → (None, честная строка
      примечания с числом unmatched);
    - всё чисто — (копия counts_by_canonical_name, None)."""
    unknown_note = ('нет снимка материалов из журнала — остатки неизвестны; '
                    'загрузите журнал или покажите курсы без сверки остатков')
    if not isinstance(snapshot, dict) or not snapshot.get('available'):
        return None, unknown_note
    counts = snapshot.get('counts_by_canonical_name')
    if not isinstance(counts, dict):
        return None, unknown_note
    unmatched = snapshot.get('unmatched') or []
    if unmatched:
        return None, ('в снимке журнала %d позиций не сопоставлено с реестром '
                      'материалов — часть нужного материала может лежать под '
                      'этими токенами; остатки не сверялись (проверьте вручную)'
                      % len(unmatched))
    return dict(counts), None


# ------------------------------------------------- поиск лучших обменов

def exchange_conditions_note() -> str:
    """Справочная строка условий появления Material Trader (по источнику —
    wikitext Material Trader; условия НЕ проверены в локальной БД) + ссылки
    для ручного открытия в браузере пользователем."""
    return (
        'Условия появления контакта Material Trader (справочно, по статье '
        'Material Trader): Raw Materials Trader — станции с экономикой '
        'Refinery или Extraction; Manufactured Materials Trader — Extraction '
        'или Industrial; Encoded Materials Trader — High Tech или Military. '
        'Как правило: системы со средней или высокой безопасностью, население '
        'от 1 000 000 до 22 000 000; контакт не работает в системах под '
        'контролем фракции Anarchy и на станциях, которые повреждены, в '
        'ремонте, под блокадой (lockdown) или контролируются Anarchy. '
        'Контакт доступен владельцам дополнения Horizons. Проверить станции '
        'можно вручную: %s и %s' % (INARA_NEAREST_URL, EDSM_STATIONS_URL))


_NOT_TRADABLE_HINT = (
    'этот материал нельзя получить обменом у Material Trader: у него особая '
    '(внекатегорийная) категория — Guardian/Thargoid/специальные материалы '
    'собираются добычей, сканированием или миссиями, а не обменом. Условия '
    'и остальные материалы — в справке Material Trader.')


def find_best_exchanges(target_name, want_n=1, owned_by_name=None,
                        only_from_owned=True, max_results=5) -> dict:
    """Поиск лучших вариантов обмена целевого материала у Material Trader.

    Чистая функция: 0 сетевых вызовов. owned_by_name — остатки игрока
    {каноническое имя: количество} из снимка журнала (journal_materials).

    Статусы ответа:
    - 'ok' — найдены варианты (список variants);
    - 'unknown' — only_from_owned=True и снимок остатков не передан
      (owned_by_name=None): остатки неизвестны, НЕ считаем, что у игрока 0;
    - 'no_feasible_exchange' — снимок есть, но в наличии нет подходящего
      входного материала в нужном количестве;
    - 'not_tradable' — целевой материал у Material Trader не обменивается;
    - 'data_error' — таблицы обмена недоступны.

    Сортировка вариантов (детерминированная): по возрастанию input_needed
    (самый дешёвый по количеству отдаваемых единиц — первым), при равенстве —
    по алфавиту имени входного материала.
    """
    target_p = material_params(target_name)
    if target_p is None:
        return {'status': 'not_tradable', 'target': target_name, 'variants': [],
                'note_ru': 'материал не найден в реестре материалов: «%s»'
                           % target_name,
                'conditions_note': exchange_conditions_note()}
    if not is_tradable_material(target_p):
        return {'status': 'not_tradable', 'target': target_p['name'],
                'variants': [], 'note_ru': _NOT_TRADABLE_HINT,
                'conditions_note': exchange_conditions_note()}

    tables = load_trade_tables()
    if not tables.get('ok'):
        return {'status': 'data_error', 'target': target_p['name'],
                'variants': [],
                'note_ru': tables.get('error') or 'таблицы обмена недоступны',
                'conditions_note': exchange_conditions_note()}

    if only_from_owned and owned_by_name is None:
        return {'status': 'unknown', 'target': target_p['name'], 'variants': [],
                'note_ru': ('нет снимка материалов из журнала — остатки '
                            'неизвестны; переключите на показ курсов без '
                            'сверки остатков или загрузите журнал'),
                'conditions_note': exchange_conditions_note()}

    max_results = max(1, int(max_results or 5))
    candidates = []
    for p in _all_catalog_entries():
        if p['name'] == target_p['name']:
            continue
        if p['type'] != target_p['type']:
            continue
        if not is_tradable_material(p):
            continue
        candidates.append(p)

    variants = []
    for p in candidates:
        r = compute_trade(p['name'], target_p['name'], want_n=want_n)
        if not r.get('can_trade'):
            continue  # star/'-'/прочие недоступные — не предлагаем
        owned = (int(owned_by_name.get(p['name'], 0))
                 if owned_by_name else None)
        if only_from_owned:
            if owned is None or owned < r['input_needed']:
                continue
        variants.append({
            'input_name': p['name'], 'input_type': p['type'],
            'category': p['category'], 'grade': p['grade'],
            'matrix': r['matrix'], 'input_qty': r['input_qty'],
            'output_qty': r['output_qty'], 'repeats': r['repeats'],
            'input_needed': r['input_needed'],
            'output_received': r['output_received'], 'surplus': r['surplus'],
            'owned_before': owned,
            'owned_after': (owned - r['input_needed']) if owned is not None else None,
            'summary_ru': r['summary_ru'],
        })

    if not only_from_owned:
        variants.sort(key=lambda v: (v['input_needed'], v['input_name']))
        note = ('расчёт теоретического курса — наличие у вас этих входных '
                'материалов не проверялось')
        return {'status': 'ok' if variants else 'no_feasible_exchange',
                'target': target_p['name'], 'variants': variants[:max_results],
                'note_ru': note if variants else
                'доступных обменом вариантов для «%s» не найдено' % target_p['name'],
                'conditions_note': exchange_conditions_note()}

    if not variants:
        return {'status': 'no_feasible_exchange', 'target': target_p['name'],
                'variants': [],
                'note_ru': ('у вас в наличии нет входного материала того же '
                            'типа в нужном количестве для обмена на «%s»: '
                            'добудьте сырьё/данные соответствующего типа или '
                            'докупите на границе грейда (обмен на грейд ниже '
                            'той же категории даёт 3:1)' % target_p['name']),
                'conditions_note': exchange_conditions_note()}

    variants.sort(key=lambda v: (v['input_needed'], v['input_name']))
    return {'status': 'ok', 'target': target_p['name'],
            'variants': variants[:max_results], 'note_ru': None,
            'conditions_note': exchange_conditions_note()}# ------------------------------------- офлайн-поиск станций (локальный кэш)

def _station_services(st: dict) -> list[str]:
    """Нормализация списка услуг станции: строки -> строки; словари -> значение
    ключа name/service если строка; иное/отсутствие -> []. Не падает."""
    raw = st.get('services') if isinstance(st, dict) else None
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        elif isinstance(item, dict):
            v = item.get('name') or item.get('service')
            if isinstance(v, str) and v.strip():
                out.append(v.strip())
    return out


def _norm_economy(economy) -> str:
    return str(economy or '').strip().lower()


def find_material_trader_stations(stations, trader_type: str, anchor_xyz=None,
                                  radius_ly=None, only_system_name=None) -> dict:
    """Офлайн-поиск станций Material Trader в заданной области из ГОТОВОГО
    списка записей станций (чистый список словарей — тестируется без БД и без
    сети; 0 сетевых вызовов). Обёртка чтения из кэша приложения —
    search_cached_material_trader_stations(db_path, ...).

    trader_type: 'Raw' | 'Manufactured' | 'Encoded' — тип торговца; его
    экономики станций — TRADER_ECONOMIES[trader_type] (lower().strip()).

    Классификация каждой станции:
    - is_confirmed_service=True — в services явно присутствует услуга Material
      Trader (строка 'Material Trader'); тогда тип обмениваемых материалов
      зависит от экономики станции — в note это помечено честно;
    - services НЕПУСТОЙ и Material Trader в нём нет — станция НЕ выдаётся
      (счётчик known_no_service_excluded);
    - services пустой (услуги ещё не синхронизированы) — is_economy_candidate
      по типу экономики станции, с предупреждением уточнить в note_ru;
    - расстояние от якоря в ly по x/y/z станций (округление до 1 знака) по тому
      же принципу, что equipment_engine (3D-евклид); radius_ly отсекает sphere;
      only_system_name — станции только этой системы (без учёта регистра).

    Сортировка: сначала подтверждённые сервисом, затем кандидаты по экономике;
    внутри групп — по возрастанию расстояния (None в конце), tie-break — имя
    станции по алфавиту."""
    if trader_type not in TRADER_ECONOMIES:
        raise ValueError('trader_type должен быть одним из %s (получено: %r)'
                         % (TRADER_ECONOMIES, trader_type))
    ax = ay = az = None
    if isinstance(anchor_xyz, dict):
        ax, ay, az = anchor_xyz.get('x'), anchor_xyz.get('y'), anchor_xyz.get('z')
    elif isinstance(anchor_xyz, (tuple, list)) and len(anchor_xyz) == 3:
        ax, ay, az = anchor_xyz
    if None in (ax, ay, az):
        ax = ay = az = None
    want_sys = (str(only_system_name or '').strip().lower() or None)

    confirmed, candidates = [], []
    excluded = 0
    for st in stations or []:
        if not isinstance(st, dict):
            continue
        sname = str(st.get('name') or '').strip()
        sysname = str(st.get('system_name') or '').strip()
        if not sname or not sysname:
            continue
        if want_sys and sysname.lower() != want_sys:
            continue
        sx, sy, sz = st.get('x'), st.get('y'), st.get('z')
        dist = None
        if None not in (ax, ay, az, sx, sy, sz):
            dist = round(math.sqrt((float(sx) - float(ax)) ** 2
                                   + (float(sy) - float(ay)) ** 2
                                   + (float(sz) - float(az)) ** 2), 1)
            if radius_ly is not None and dist > float(radius_ly) + 1e-6:
                continue
        services = _station_services(st)
        has_mt = any(s.lower() == MATERIAL_TRADER_SERVICE for s in services)
        econ = _norm_economy(st.get('economy'))
        economy_ok = econ in TRADER_ECONOMIES[trader_type]
        rec = {'market_id': st.get('market_id'), 'name': sname,
               'system_name': sysname, 'economy': st.get('economy'),
               'distance_ly': dist}
        if services and not has_mt:
            excluded += 1  # по данным услуг станции Material Trader нет
            continue
        if has_mt:
            rec['is_confirmed_service'] = True
            rec['is_economy_candidate'] = economy_ok
            note = ('услуга Material Trader есть в данных станции (по списку '
                    'services); тип обмениваемых материалов зависит от экономики '
                    'станции — %s%s'
                    % (econ or 'экономика станции неизвестна',
                       (' — для этого торговца подходит'
                        if economy_ok else
                        ' — экономика НЕ соответствует типу %s торговца, '
                        'уточните тип обмениваемых материалов' % trader_type)))
            upd = st.get('outfitting_updated_at') or st.get('source_synced_at')
            if upd:
                note += '; данные станции обновлены %s' % upd
            rec['note_ru'] = note
            confirmed.append(rec)
        else:
            if not economy_ok:
                continue
            rec['is_confirmed_service'] = False
            rec['is_economy_candidate'] = True
            rec['note_ru'] = ('кандидат по типу экономики станции (%s) — наличие '
                              'контакта Material Trader и его тип уточните (в '
                              'системах Anarchy, при низкой безопасности, '
                              'населении вне 1–22 млн или локдауне контакт может '
                              'отсутствовать); услуги станции ещё не '
                              'синхронизированы' % (st.get('economy') or '?'))
            candidates.append(rec)

    def _sort_key(rec):
        return (rec['distance_ly'] is None,
                rec['distance_ly'] if rec['distance_ly'] is not None else 0.0,
                rec['name'].lower())

    confirmed.sort(key=_sort_key)
    candidates.sort(key=_sort_key)
    return {'trader_type': trader_type,
            'stations': confirmed + candidates,
            'confirmed_count': len(confirmed),
            'economy_candidates_count': len(candidates),
            'known_no_service_excluded': excluded,
            'note_ru': exchange_conditions_note()}


def search_cached_material_trader_stations(db_path, trader_type: str,
                                           anchor_xyz=None, radius_ly=None,
                                           only_system_name=None) -> dict:
    """Тонкая обёртка: читает станции из локального кэша (cache_db) и вызывает
    чистый find_material_trader_stations. 0 сетевых вызовов."""
    from app import cache_db
    stations = cache_db.equip_stations_list(db_path)
    return find_material_trader_stations(stations, trader_type,
                                         anchor_xyz=anchor_xyz,
                                         radius_ly=radius_ly,
                                         only_system_name=only_system_name)


# --------------------------------------- онлайн-поиск (единственная сеть)

def _default_http(url, payload=None):
    headers = {'User-Agent': _ONLINE_UA}
    method = 'GET'
    data = None
    if payload is not None:
        method = 'POST'
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=ONLINE_TIMEOUT_S) as r:
        return json.loads(r.read().decode('utf-8', errors='replace'))


def _normalize_online_row(r: dict) -> dict | None:
    """Сырая запись станции Spansh -> запись для кэша (только поля поиска
    Material Trader; модули/корабли НЕ заменяем — replace_* = False)."""
    try:
        mid = int(r.get('market_id'))
    except (TypeError, ValueError):
        return None
    sname = str(r.get('name') or '').strip()
    sysname = str(r.get('system_name') or '').strip()
    if not sname or not sysname:
        return None
    pe = r.get('primary_economy')
    econ = pe.strip() if isinstance(pe, str) and pe.strip() else None
    if econ is None:
        ec = r.get('economies')
        if isinstance(ec, list) and ec and isinstance(ec[0], str):
            econ = ec[0].strip() or None
    out = {'market_id': mid, 'name': sname, 'system_name': sysname,
           'economy': econ,
           'services': _station_services(r)}
    for src, dst in (('system_x', 'x'), ('system_y', 'y'), ('system_z', 'z')):
        v = r.get(src)
        out[dst] = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    out['replace_modules'] = False
    out['replace_ships'] = False
    return out


def fetch_material_trader_stations_online(anchor: str, radius_ly: float = 20.0,
                                          trader_type: str = 'Raw',
                                          max_requests: int = ONLINE_MAX_REQUESTS,
                                          db_path=None, http=None, sleep=None,
                                          stop_event: threading.Event | None = None,
                                          log=None) -> dict:
    """ОНЛАЙН-поиск станций Material Trader в области (вызывается только из
    явного действия пользователя через главный обработчик UI; в тестах сети
    нет — http подменяется моком). Сеть ТОЛЬКО к https://spansh.co.uk.

    Ограничения: не более max_requests (по умолчанию 6) HTTP-запросов за вызов;
    пауза >= 2 с между запросами через stop_event.wait(2.0) (кнопка
    «Остановить» прерывает ожидание сразу) либо time.sleep без stop_event;
    проверка stop_event.is_set() перед каждым запросом; таймаут запроса 30 с;
    graceful-ошибки: при недоступности сети возвращается {'status': 'error',
    'error_ru': ...}, исключение НЕ бросается.

    СЕРВЕРНЫЙ ФИЛЬТР ПО УСЛУГАМ НЕ ИСПОЛЬЗУЕТСЯ: разведка 2027-01-02 (5
    запросов, ≤6 по брифу) показала, что записи станций ответа
    POST /api/stations/search НЕ содержат поля services, а неизвестные ключи
    фильтров Spansh молча игнорируются (HTTP 200, count без изменений —
    контрольный запрос с заведомо ложным ключом). Поэтому запрашиваем все
    станции области по радиусу, нормализуем services defensively (обычно []),
    а фильтрация по услуге выполняется ЛОКАЛЬНО в
    find_material_trader_stations (подтверждение — по services; иначе — по
    экономике станции).

    Сохранение в кэш: cache_db.upsert_equipment_stations с replace_modules=
    False и replace_ships=False на каждой станции — обновляется только состав
    станции/services, закэшированные списки модулей и кораблей станций НЕ
    стираются."""
    if trader_type not in TRADER_ECONOMIES:
        raise ValueError('trader_type должен быть одним из %s' % (TRADER_ECONOMIES,))
    http = http or _default_http
    log = log or (lambda m, level='INFO': None)
    stopped = lambda: bool(stop_event is not None and stop_event.is_set())

    def _pause():
        """Пауза >= 2 с с прерыванием по stop_event. False — прервано."""
        if stop_event is not None:
            if stop_event.wait(ONLINE_PAUSE_S):
                return False
            return not stopped()
        if sleep is not None:
            sleep(ONLINE_PAUSE_S)
        else:
            time.sleep(ONLINE_PAUSE_S)
        return not stopped()

    budget = max(1, min(int(max_requests or ONLINE_MAX_REQUESTS), ONLINE_MAX_REQUESTS))
    used = 0
    try:
        radius_ly = float(radius_ly)
    except (TypeError, ValueError):
        return {'status': 'error', 'stations': 0,
                'error_ru': 'radius_ly должен быть числом > 0'}
    if radius_ly <= 0:
        return {'status': 'error', 'stations': 0, 'error_ru': 'radius_ly должен быть > 0'}
    anchor = str(anchor or '').strip()
    if not anchor:
        return {'status': 'error', 'stations': 0, 'error_ru': 'не задана система-якорь'}

    # 1. Координаты системы-якоря
    if stopped():
        return {'status': 'stopped', 'stations': 0, 'error_ru': None}
    try:
        q = urllib.parse.quote(anchor)
        coords_data = http('%s/api/search/systems?q=%s' % (SPANSH_BASE_URL, q), None)
        used += 1
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
            ValueError, OSError) as e:
        log('material_trader online: система не получена (%s)' % e, 'WARN')
        return {'status': 'error', 'stations': 0,
                'error_ru': 'не удалось получить координаты системы «%s»: %s'
                            % (anchor, e)}
    coords = None
    want = anchor.lower()
    for r in ((coords_data or {}).get('results') or []):
        if isinstance(r, dict) and str(r.get('name') or '').strip().lower() == want \
                and all(isinstance(r.get(k), (int, float)) for k in ('x', 'y', 'z')):
            coords = r
            break
    if coords is None:
        return {'status': 'error', 'stations': 0,
                'error_ru': 'система «%s» не найдена на Spansh (нет точного '
                            'совпадения имени с координатами)' % anchor}

    # 2. Страницы станций области (серверный фильтр по услугам не используем)
    raw_by_mid = {}
    page = 0
    size = 200
    while used < budget:
        if stopped():
            return {'status': 'stopped', 'stations': len(raw_by_mid), 'error_ru': None}
        if used > 0 and not _pause():
            return {'status': 'stopped', 'stations': len(raw_by_mid), 'error_ru': None}
        payload = {'filters': {'distance': {'min': 0, 'max': radius_ly}},
                   'sort': [{'distance': {'direction': 'asc'}}],
                   'size': size, 'page': page,
                   'reference_coords': {'x': coords['x'], 'y': coords['y'],
                                        'z': coords['z']}}
        try:
            page_data = http('%s/api/stations/search' % SPANSH_BASE_URL, payload)
            used += 1
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
                ValueError, OSError) as e:
            log('material_trader online: страница %d не получена (%s)' % (page, e), 'WARN')
            if not raw_by_mid:
                return {'status': 'error', 'stations': 0,
                        'error_ru': 'не удалось скачать станции области: %s' % e}
            break  # частичный результат честнее падения
        rows = (page_data or {}).get('results') or []
        for r in rows:
            if isinstance(r, dict) and r.get('market_id') is not None:
                raw_by_mid[r['market_id']] = r
        if len(rows) < size:
            break
        page += 1

    station_records = [s for s in (_normalize_online_row(r)
                                   for r in raw_by_mid.values()) if s]
    saved = 0
    if db_path is not None and station_records:
        from app import cache_db
        res = cache_db.upsert_equipment_stations(db_path, station_records,
                                                 source='spansh_online_mt')
        saved = int(res.get('stations') or 0)
    result_stations = find_material_trader_stations(
        station_records, trader_type,
        anchor_xyz={'x': coords['x'], 'y': coords['y'], 'z': coords['z']},
        radius_ly=radius_ly)
    return {'status': 'ok', 'stations': len(station_records), 'saved': saved,
            'requests_used': used, 'trader_type': trader_type,
            'result': result_stations, 'error_ru': None}