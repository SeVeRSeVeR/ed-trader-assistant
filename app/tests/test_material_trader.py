"""Тесты Material Trader (W3-J3): матрицы обмена, material_params,
compute_trade, find_best_exchanges, офлайн-поиск станций. Полностью офлайн:
моки/фикстуры, 0 реальных сетевых вызовов. Запуск:
python app/tests/test_material_trader.py"""
from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_TMP = tempfile.TemporaryDirectory(prefix="ed_mt_test_")
os.environ.setdefault("ED_TRADER_USER_DATA", _TMP.name)
_jdir = Path(_TMP.name) / "journal_empty"
_jdir.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_jdir))

from app import material_trader as mt  # noqa: E402

FAILURES = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def run():
    # 1. Целостность таблиц обмена
    t = mt.load_trade_tables()
    ok(t['ok'] is True, "таблицы обмена загружены (ok=True)")
    same, cross = t['same_category'], t['cross_category']
    ok(len(same) == 5 and all(len(r) == 5 for r in same)
       and len(cross) == 5 and all(len(r) == 5 for r in cross),
       "размеры матриц 5x5")
    ok(same[4][2] == [36, 1, False], "same_category Out5 In3 = [36,1,false]")
    ok(same[0][1] == [1, 3, False], "same_category Out1 In2 = [1,3,false]")
    ok(same[4][0] == [1296, 1, True], "same_category Out5 In1 = [1296,1,true]")
    ok(cross[0][2] == [2, 3, False], "cross_category Out1 In3 = [2,3,false]")
    ok(cross[4][2] == [216, 1, True], "cross_category Out5 In3 = [216,1,true]")
    ok(cross[4][3] == [36, 1, False], "cross_category Out5 In4 = [36,1,false]")
    ok(same[2][2] is None and same[0][0] is None, "ячейки '-' (сам в себя) = None")
    bad = mt.load_trade_tables(path=Path(_TMP.name) / "no_such_tables.json")
    ok(bad['ok'] is False and bad['same_category'] is None and bad['error'],
       "отсутствующий файл таблиц — понятная ошибка состояния, без падения")

    # 2. Покрытие категорий CSV допустимыми списками модуля
    csv_path = ROOT / "data" / "fdevids" / "material.csv"
    with open(csv_path, encoding="utf-8-sig", newline="") as fh:
        rows = [{k: (v or "").strip() for k, v in r.items()}
                for r in csv.DictReader(fh)]
    allowed = {'Raw': mt.RAW_CATEGORIES, 'Manufactured': mt.MANUFACTURED_CATEGORIES,
               'Encoded': mt.ENCODED_CATEGORIES}
    unexpected = []
    for r in rows:
        cat = r['category']
        if cat in ('', 'None', 'null'):
            continue
        if cat not in allowed.get(r['type'], frozenset()):
            unexpected.append((r['name'], r['type'], cat))
    ok(not unexpected, "все category CSV (кроме None) покрыты списками модуля: %s"
       % (unexpected or "расхождений 0"))

    # 3. material_params / is_tradable_material по реальному CSV
    p1 = mt.material_params('Open Symmetric Keys')
    ok(p1 and p1['type'] == 'Encoded' and p1['grade'] == 3
       and p1['category'] == 'Encryption Files',
       "material_params('Open Symmetric Keys'): Encoded/3/Encryption Files")
    p2 = mt.material_params('Adaptive Encryptors Capture')
    ok(p2 and p2['type'] == 'Encoded' and p2['grade'] == 5
       and p2['category'] == 'Encryption Files',
       "material_params('Adaptive Encryptors Capture'): Encoded/5/Encryption Files")
    ok(mt.is_tradable_material('Open Symmetric Keys')
       and mt.is_tradable_material('Adaptive Encryptors Capture'),
       "is_tradable_material для Encoded Encryption Files — True")
    ok(mt.material_params('iron') and mt.material_params('iron')['name'] == 'Iron',
       "resolve_material_name: токен/регистр -> каноническое имя Iron")
    ok(mt.is_tradable_material('Caustic Shard') is False
       and mt.is_tradable_material('Corrosive Mechanisms') is False,
       "Caustic Shard / Corrosive Mechanisms (category=None) — не торгуются")
    ok(mt.is_tradable_material('Guardian Power Cell') is False,
       "Guardian Power Cell (category='None' в CSV) — не торгуется")
    ok(mt.material_params('NoSuchMaterialXYZ') is None,
       "неизвестный материал -> material_params None")

    # 4. compute_trade: та же категория, разный грейд
    r = mt.compute_trade('Open Symmetric Keys', 'Adaptive Encryptors Capture', want_n=1)
    ok(r['can_trade'] is True and r['input_qty'] == 36 and r['output_qty'] == 1
       and r['input_needed'] == 36 and r['output_received'] == 1
       and r['matrix'] == 'same_category',
       "compute_trade Encoded G3->G5 той же категории: 36->1, same_category")
    r = mt.compute_trade('Open Symmetric Keys', 'Adaptive Encryptors Capture', want_n=5)
    ok(r['repeats'] == 5 and r['input_needed'] == 180 and r['output_received'] == 5,
       "want_n=5: repeats=5, input_needed=180, output_received=5")
    r = mt.compute_trade('Zinc', 'Iron', want_n=5)
    ok(r['can_trade'] is True and r['input_qty'] == 1 and r['output_qty'] == 3
       and r['repeats'] == 2 and r['input_needed'] == 2
       and r['output_received'] == 6,
       "compute_trade Zinc->Iron (грейд ниже, 3:1): repeats=2, need=2, got=6")
    ok('2' in r['summary_ru'] and '6' in r['summary_ru'],
       "summary_ru отражает 2 отдаваемых / 6 получаемых")

    # 5. Разные типы — обмен запрещён
    r = mt.compute_trade('Iron', 'Worn Shield Emitters', want_n=1)
    ok(r['can_trade'] is False and 'Raw' in r['reason_ru']
       and 'Manufactured' in r['reason_ru'] and 'только внутри своего типа' in r['reason_ru'],
       "Raw против Manufactured: can_trade=False с объяснением про тип торговца")

    # 6. category=None: compute_trade и find_best_exchanges
    r = mt.compute_trade('Caustic Shard', 'Iron', want_n=1)
    ok(r['can_trade'] is False and 'особой' in r['reason_ru'],
       "compute_trade с Caustic Shard: can_trade=False, причина про особую категорию")
    fb = mt.find_best_exchanges('Guardian Power Cell', 1)
    ok(fb['status'] == 'not_tradable' and fb['variants'] == []
       and 'нельзя получить обменом' in fb['note_ru'],
       "find_best_exchanges(Guardian Power Cell): status='not_tradable' + подсказка")

    # 7. Звёздочка (*) — сделка недоступна
    r = mt.compute_trade('Open Symmetric Keys', 'Classified Scan Fragment', want_n=1)
    ok(r['can_trade'] is False and r['forbidden_star'] is True
       and r['theoretical_pack'] == [216, 1] and 'звёздочкой' in r['reason_ru'],
       "cross Out5 In3 [216,1,true]: forbidden_star=True, теория 216->1 в поле")
    fb = mt.find_best_exchanges('Classified Scan Fragment', 1, only_from_owned=False)
    ok(fb['status'] == 'ok' and fb['variants'],
       "find_best_exchanges(Data Archives G5, справочно): варианты найдены")
    star_found = False
    for v in fb['variants']:
        rr = mt.compute_trade(v['input_name'], 'Classified Scan Fragment', want_n=1)
        if not rr['can_trade']:
            star_found = True
    ok(not star_found,
       "в вариантах find_best_exchanges нет ни одного can_trade=False/звёздочки")

    # 8. find_best_exchanges из остатков игрока
    fb = mt.find_best_exchanges('Adaptive Encryptors Capture', 1,
                                owned_by_name={'Open Symmetric Keys': 100, 'Iron': 10})
    ok(fb['status'] == 'ok' and fb['variants'],
       "из остатков: варианты найдены (только доступные)")
    owned_ok = all(v['owned_before'] is not None
                   and v['owned_after'] == v['owned_before'] - v['input_needed']
                   and v['owned_before'] >= v['input_needed']
                   for v in fb['variants'])
    ok(owned_ok, "owned_before/owned_after корректны у всех вариантов")
    ok(all(v['input_type'] == 'Encoded' for v in fb['variants']),
       "кандидаты только того же типа, что цель (Iron из остатков не предложен)")
    fb = mt.find_best_exchanges('Adaptive Encryptors Capture', 1, owned_by_name=None)
    ok(fb['status'] == 'unknown' and fb['variants'] == []
       and 'остатки неизвестны' in fb['note_ru'],
       "owned_by_name=None: status='unknown' (НЕ 'no_feasible_exchange'), список пуст")
    fb = mt.find_best_exchanges('Adaptive Encryptors Capture', 1,
                                owned_by_name={'Iron': 5})
    ok(fb['status'] == 'no_feasible_exchange' and fb['variants'] == [],
       "снимок есть, подходящих остатков нет: status='no_feasible_exchange'")
    fb = mt.find_best_exchanges('Adaptive Encryptors Capture', 1,
                                owned_by_name={'Open Symmetric Keys': 100},
                                max_results=1)
    ok(len(fb['variants']) <= 1, "max_results ограничивает список")

    # 9. Валидация want_n и storage_limit
    r = mt.compute_trade('Zinc', 'Iron', want_n=0)
    ok(r['can_trade'] is False and 'want_n' in r['reason_ru'],
       "want_n=0: can_trade=False с пояснением (без исключения)")
    r = mt.compute_trade('Zinc', 'Iron', want_n=2.5)
    ok(r['can_trade'] is False, "want_n=2.5 (не целое): can_trade=False")
    r = mt.compute_trade('Iron', 'Iron', want_n=1)
    ok(r['can_trade'] is False and 'уже выбран' in r['reason_ru'],
       "тот же материал: «у вас уже выбран этот материал»")
    r = mt.compute_trade('Open Symmetric Keys', 'Adaptive Encryptors Capture',
                         want_n=1, storage_limit=10)
    ok(r['can_trade'] is True and r['storage_warning'],
       "storage_limit=10 < input_needed=36: предупреждение, сделка не заблокирована")
    r = mt.compute_trade('Open Symmetric Keys', 'Adaptive Encryptors Capture',
                         want_n=1, storage_limit=10, enforce_storage_limit=True)
    ok(r['can_trade'] is False and r['storage_warning'],
       "enforce_storage_limit=True: сделка заблокирована с предупреждением")

    # 9b. Остатки из снимка журнала: 'unknown' при None/unmatched, без ложного дефицита
    owned, note = mt.owned_by_name_from_snapshot(None)
    ok(owned is None and note and 'остатки неизвестны' in note,
       "снимок None: остатки None + честная строка (НЕ ложный дефицит)")
    owned, note = mt.owned_by_name_from_snapshot(
        {'available': True, 'counts_by_canonical_name': {'Iron': 5}, 'unmatched': []})
    ok(owned == {'Iron': 5} and note is None,
       "чистый снимок: counts возвращены, примечания нет")
    owned, note = mt.owned_by_name_from_snapshot(
        {'available': True, 'counts_by_canonical_name': {'Iron': 5},
         'unmatched': [{'name': 'UnknownToken'}]})
    ok(owned is None and note and 'не сопоставлено' in note,
       "непустый unmatched: честная строка примечания, остатки не сверяются")
    fb = mt.find_best_exchanges('Iron', 1, owned_by_name=owned)
    ok(fb['status'] == 'unknown',
       "find_best_exchanges с остатками из «грязного» снимка -> status='unknown'")

    # 10. Офлайн-поиск станций (чистые списки, без сети)
    st_refinery = {'market_id': 1, 'name': 'Refinery Port', 'system_name': 'Sys A',
                   'economy': 'Refinery', 'x': 0, 'y': 0, 'z': 0, 'services': []}
    st_hightech = {'market_id': 2, 'name': 'High Tech Hub', 'system_name': 'Sys B',
                   'economy': 'High Tech', 'x': 10, 'y': 0, 'z': 0, 'services': []}
    st_confirmed = {'market_id': 3, 'name': 'Extraction Outpost', 'system_name': 'Sys A',
                    'economy': 'Extraction', 'x': 1, 'y': 0, 'z': 0,
                    'services': ['Material Trader']}
    st_known_no = {'market_id': 4, 'name': 'Market Only', 'system_name': 'Sys A',
                   'economy': 'Refinery', 'x': 2, 'y': 0, 'z': 0,
                   'services': ['Commodities Market']}
    stations = [st_refinery, st_hightech, st_confirmed, st_known_no]
    res = mt.find_material_trader_stations(stations, 'Raw', anchor_xyz=(0, 0, 0))
    names = [s['name'] for s in res['stations']]
    ok('Extraction Outpost' in names and names[0] == 'Extraction Outpost',
       "подтверждённая сервисом станция первая в выдаче (сортировка)")
    ok(res['confirmed_count'] == 1 and 'Refinery Port' in names
       and 'High Tech Hub' not in names,
       "Refinery — кандидат для Raw; High Tech для Raw не кандидат")
    ok(res['known_no_service_excluded'] == 1 and 'Market Only' not in names,
       "непустой services без Material Trader: станция исключена, счётчик=1")
    cand = next(s for s in res['stations'] if s['name'] == 'Refinery Port')
    ok(cand['is_economy_candidate'] is True and cand['is_confirmed_service'] is False
       and 'уточните' in cand['note_ru'] and cand['distance_ly'] == 0.0,
       "кандидат по экономике: флаги верны, note_ru с предупреждением «уточните»")
    res_e = mt.find_material_trader_stations(stations, 'Encoded', anchor_xyz=(0, 0, 0))
    enames = [s['name'] for s in res_e['stations']]
    ok('High Tech Hub' in enames and 'Refinery Port' not in enames,
       "Encoded: High Tech — кандидат, Refinery — нет")
    res_r = mt.find_material_trader_stations(stations, 'Raw', anchor_xyz=(0, 0, 0),
                                             radius_ly=5)
    ok(all(s['name'] != 'High Tech Hub' for s in res_r['stations'])
       and any(s['name'] == 'Extraction Outpost' for s in res_r['stations']),
       "radius_ly=5: станция в 10 ly отсеяна, в 1 ly — осталась")
    res_d = mt.find_material_trader_stations(
        [dict(st_hightech, name='Far', x=100)], 'Encoded', anchor_xyz=(0, 0, 0))
    ok(res_d['stations'] and res_d['stations'][0]['distance_ly'] == 100.0,
       "distance_ly считается по x/y/z и округляется до 1 знака")
    res_s = mt.find_material_trader_stations(stations, 'Raw', only_system_name='sys a')
    ok(all(s['system_name'] == 'Sys A' for s in res_s['stations'])
       and len(res_s['stations']) >= 2,
       "only_system_name фильтрует по системе (без учёта регистра)")
    conf = next(s for s in res['stations'] if s['name'] == 'Extraction Outpost')
    ok('Material Trader есть в данных станции' in conf['note_ru'],
       "note_ru подтверждённой станции: «услуга Material Trader есть в данных станции»")

    # 11. exchange_conditions_note и ссылки
    note = mt.exchange_conditions_note()
    ok('Refinery' in note and 'Anarchy' in note and mt.INARA_NEAREST_URL in note
       and mt.EDSM_STATIONS_URL in note,
       "exchange_conditions_note: экономики/Anarchy/ссылки INARA и EDSM")

    # 12. Офлайн-функции: 0 сетевых вызовов (счётчик на urllib)
    calls = []
    real_urlopen = urllib.request.urlopen

    def counting_urlopen(*a, **kw):
        calls.append(a)
        raise AssertionError("сеть не должна вызываться в офлайн-функциях")

    urllib.request.urlopen = counting_urlopen
    try:
        mt.compute_trade('Zinc', 'Iron', want_n=5)
        mt.find_best_exchanges('Iron', 1, owned_by_name={'Zinc': 10},
                               only_from_owned=False)
        mt.find_material_trader_stations(stations, 'Raw', anchor_xyz=(0, 0, 0))
        mt.exchange_conditions_note()
        online = mt.fetch_material_trader_stations_online(
            'Test Sys', radius_ly=10, trader_type='Raw',
            http=lambda url, payload=None: {
                'results': [{'name': 'Test Sys', 'x': 0, 'y': 0, 'z': 0}]
                if payload is None else {'count': 0, 'results': []}},
            sleep=lambda s: None, stop_event=None)
    finally:
        urllib.request.urlopen = real_urlopen
    ok(not calls, "офлайн-функции + онлайн с мок-http: 0 настоящих сетевых вызовов")
    ok(online['status'] == 'ok' and online['requests_used'] == 2,
       "онлайн-функция с моком: status='ok', 2 запроса (координаты + 1 страница)")


if __name__ == "__main__":
    try:
        run()
    finally:
        _TMP.cleanup()
    print("RESULT: %s (%d проверок провалено)"
          % ("OK — все тесты зелёные" if not FAILURES else "FAIL", len(FAILURES)))
    sys.exit(1 if FAILURES else 0)