# -*- coding: utf-8 -*-
"""UI-тесты виджета «Синтез и ресурсы» `app/ui_synthesis_resources.py` (W3-J5).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_ui_synthesis_resources.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и изолированные
ED_TRADER_USER_DATA/ED_JOURNAL_DIR до импортов PySide6/app — образец шапки
test_ui_equipment.py).

Покрытие (DOD W3-J5 п.5): select_recipe True/False; сигнал
synthesis_plan_requested с точными параметрами после выбора рецепта/варианта/
повторов; set_synthesis_plan repeats=2 (итого = на 1 × 2) и shortage
'unknown' → «неизвестно» (не 0) + статус STATUS_UNKNOWN_RU; notes видны
целиком; set_trade_options при 'ok'/'unknown'/'not_tradable' (rowCount()==0
при не-'ok'); копирование ссылки Inara в clipboard (URL из публичной
константы material_trader, без браузера и сигнала); ловушки сигналов
trader_stations_requested online=False / trader_online_refresh_requested
online=True; set_busy по isEnabled(); stop_requested; set_trader_stations
словарём и голым списком + пустой список (статус про кэш); непустые
тултипы; переключение внутренних вкладок. Модальных окон и сети 0.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_TMP = tempfile.TemporaryDirectory(prefix="ed_ui_synth_res_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "userdata")
JDIR = Path(_TMP.name) / "journal"
JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(JDIR)

from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app import material_trader  # noqa: E402
from app.ui_synthesis_resources import (  # noqa: E402
    STATIONS_EMPTY_STATUS_RU,
    STATUS_UNKNOWN_RU,
    SynthesisResourcesWidget,
)

FAILURES = []
CHECKS = 0

RECIPES_INFO = [
    {'key': 'small_calibre_munitions', 'title': 'Small Calibre Munitions',
     'group_label': 'Боеприпасы оружия'},
    {'key': 'fsd_injection', 'title': 'FSD Injection',
     'group_label': 'Общие борта/SRV'},
    {'key': 'limpets', 'title': 'Limpets',
     'group_label': 'Расходники модулей'},
]

PLAN2 = {
    'recipe_key': 'small_calibre_munitions',
    'title': 'Small Calibre Munitions',
    'variant': 'Standard',
    'repeats': 2,
    'ingredients_per_single': [
        {'name': 'Iron', 'count': 1},
        {'name': 'Nickel', 'count': 1},
        {'name': 'Zinc', 'count': 1},
    ],
    'ingredients_total': {'Iron': 2, 'Nickel': 2, 'Zinc': 2},
    'bonus_text': '+20% к урону (Damage Boost)',
    'shortage': {
        'status': 'shortage',
        'have': {'Iron': 5, 'Nickel': 0, 'Zinc': 7},
        'missing': {'Nickel': 2},
        'timestamp': '2027-01-02T00:00:00Z',
        'label_ru': 'не хватает: Nickel — не хватает 2 шт.',
    },
    'notes': [
        'Пополняет боеприпасы одного ствола (for a single weapon): при '
        'нескольких одинаковых стволах синтез выполняется отдельно на каждый.',
        'Бонус урона синтезированных боеприпасов — временный расходный '
        'эффект; в базовый DPS фита этот бонус НЕ включён.',
    ],
}

PLAN_UNKNOWN = dict(PLAN2, shortage={'status': 'unknown', 'have': None,
                                     'missing': None})

TRADE_OK = {
    'status': 'ok', 'target': 'Arsenic',
    'variants': [
        {'input_name': 'Iron', 'input_qty': 10, 'output_qty': 1,
         'repeats': 5, 'input_needed': 50, 'output_received': 5,
         'surplus': 0, 'owned_before': 100, 'owned_after': 50,
         'summary_ru': 'отдать 50 Iron'},
        {'input_name': 'Nickel', 'input_qty': 10, 'output_qty': 1,
         'repeats': 5, 'input_needed': 50, 'output_received': 5,
         'surplus': 0, 'owned_before': None, 'owned_after': None,
         'summary_ru': 'курс без сверки остатков'},
    ],
    'note_ru': None, 'conditions_note': 'справка',
}

STATION = {
    'market_id': 123, 'name': 'Test Depot', 'system_name': 'Test System',
    'economy': 'Refinery', 'distance_ly': 12.3,
    'is_confirmed_service': True, 'is_economy_candidate': True,
    'note_ru': 'услуга Material Trader есть в данных станции (по списку '
               'services)',
}


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def cell(table, row, col):
    item = table.item(row, col)
    return item.text() if item is not None else ''


def capture(sig):
    box = []
    sig.connect(box.append)
    return box


def capture0(sig):
    box = []
    sig.connect(lambda: box.append(True))
    return box


def main():
    app = QApplication.instance() or QApplication([])
    w = SynthesisResourcesWidget()

    ok(w.inner_tabs.count() == 2, 'две внутренние вкладки QTabWidget')
    ok(w.inner_tabs.tabText(0) == 'Синтез расходников'
       and w.inner_tabs.tabText(1) == 'Обмен и Material Trader',
       'заголовки внутренних вкладок')

    # --- рецепты: select_recipe True/False
    w.set_recipe_options(RECIPES_INFO)
    ok(w.recipe_combo.count() == 3, 'set_recipe_options заполнил комбобокс')
    ok(w.select_recipe('small_calibre_munitions') is True,
       'select_recipe существующий ключ → True')
    ok(str(w.recipe_combo.currentData()) == 'small_calibre_munitions',
       'комбобокс выбрал рецепт по ключу (itemData)')
    ok(w.select_recipe('no_such_recipe') is False,
       'select_recipe несуществующий ключ → False')
    ok(str(w.recipe_combo.currentData()) == 'small_calibre_munitions',
       'после False выбор не сломан')

    # --- сигнал расчёта с точными параметрами
    w.variant_combo.setCurrentText('Standard')
    w.repeats_spin.setValue(2)
    calc_box = capture(w.synthesis_plan_requested)
    w.calc_button.click()
    ok(len(calc_box) == 1 and calc_box[0] == {
        'recipe_key': 'small_calibre_munitions',
        'variant': 'Standard', 'repeats': 2},
       '«Рассчитать синтез» → synthesis_plan_requested с точными параметрами')

    # --- план на repeats=2: итоговые числа и дефицит
    w.set_synthesis_plan(PLAN2, shortage_label='')
    ok(w.ingredients_table.rowCount() == 3,
       'таблица ингредиентов: 3 строки по числу ингредиентов')
    ok(cell(w.ingredients_table, 0, 2) == '2',
       'колонка «Итого» = на 1 × repeats (Iron: 2)')
    nick = next(i for i in range(3) if cell(w.ingredients_table, i, 0) == 'Nickel')
    ok(cell(w.ingredients_table, nick, 2) == '2'
       and 'не хватает 2' in cell(w.ingredients_table, nick, 3),
       'ячейка дефицита Nickel: «не хватает 2»')
    ok('Материалов хватает' not in w.synthesis_status_label.text()
       and 'Не хватает' in w.synthesis_status_label.text(),
       'статус shortage: «Не хватает: ...»')
    ok('Пополняет боеприпасы одного ствола'
       in w.synthesis_notes_label.text()
       and 'базовый DPS' in w.synthesis_notes_label.text(),
       'примечания notes видны целиком (не сокращены)')

    # --- shortage unknown: «неизвестно», не 0; статус STATUS_UNKNOWN_RU
    w.set_synthesis_plan(PLAN_UNKNOWN)
    ok(all(cell(w.ingredients_table, i, 3) == 'неизвестно' for i in range(3)),
       'shortage unknown → в ячейках остатков «неизвестно» (не 0)')
    ok('неизвестно' in w.synthesis_status_label.text()
       and STATUS_UNKNOWN_RU in w.synthesis_status_label.text(),
       'статусная метка содержит STATUS_UNKNOWN_RU со словом «неизвестно»')

    # --- вкладки: переключение и доступность таблиц обмена
    w.inner_tabs.setCurrentIndex(1)
    app.processEvents()
    ok(w.inner_tabs.currentIndex() == 1
       and w.exchanges_table.isEnabled(),
       'переключение на вкладку «Обмен и Material Trader», таблицы '
       'обмена доступны')

    # --- выбор материала/quantities и сигнал обмена
    w.set_material_choices([('Arsenic', 'Arsenic (мышьяк)'),
                            ('Mercury', 'Mercury (ртуть)')])
    ok(w.only_owned_check.isChecked() is True,
       'переключатель only_from_owned по умолчанию включён')
    ok(w.want_n_spin.value() == 20, 'спинбокс want_n по умолчанию 20')
    trade_box = capture(w.trade_options_requested)
    w.target_material_combo.setCurrentIndex(0)
    w.trade_button.click()
    ok(trade_box and trade_box[0] == {
        'target_name': 'Arsenic', 'want_n': 20, 'only_from_owned': True},
       '«Подобрать варианты обмена» → точные параметры (itemData)')
    w.only_owned_check.setChecked(False)
    w.want_n_spin.setValue(5)
    w.trade_button.click()
    ok(trade_box[-1] == {
        'target_name': 'Arsenic', 'want_n': 5, 'only_from_owned': False},
       'снятая галочка → only_from_owned=False, want_n=5')

    # --- set_trade_options: ok / unknown / not_tradable
    w.set_trade_options(TRADE_OK)
    ok(w.exchanges_table.rowCount() == 2,
       "статус 'ok': строки вариантов в таблице")
    ok('Найдены варианты обмена' in w.exchange_status_label.text(),
       "статус 'ok': метка «Найдены варианты обмена (топ-2)»")
    ok(cell(w.exchanges_table, 1, 3) == '—' and cell(w.exchanges_table, 1, 4) == '—',
       "owned_before/after=None → «—» в колонках остатков")
    w.set_trade_options({'status': 'unknown', 'variants': [TRADE_OK['variants'][0]],
                         'note_ru': 'нет снимка'})
    ok(w.exchanges_table.rowCount() == 0
       and 'остатки неизвестны' in w.exchange_status_label.text(),
       "статус 'unknown': rowCount()==0 и текст про неизвестные остатки")
    w.set_trade_options({'status': 'not_tradable', 'variants': [],
                         'note_ru': 'этот материал нельзя получить обменом'})
    ok(w.exchanges_table.rowCount() == 0
       and 'нельзя получить обменом' in w.exchange_status_label.text(),
       "статус 'not_tradable': rowCount()==0 и причина из result")
    w.set_trade_options({'status': 'no_feasible_exchange', 'variants': [],
                         'note_ru': 'подсказка'})
    ok(w.exchanges_table.rowCount() == 0,
       "статус 'no_feasible_exchange': таблица очищена")

    # --- копирование ссылки Inara (без сигнала и браузера)
    clip = QGuiApplication.clipboard()
    clip.setText('')
    w.copy_inara_button.click()
    ok(material_trader.INARA_NEAREST_URL in clip.text(),
       'clipboard содержит URL из material_trader.INARA_NEAREST_URL')

    # --- станции: параметры сигнала online False/True
    w.set_anchor_options(['TestAnchor', 'Other System'],
                         current_anchor='TestAnchor',
                         anchor_xyz={'x': 1, 'y': 2, 'z': 3})
    w.set_radius(25.0)
    st_box = capture(w.trader_stations_requested)
    on_box = capture(w.trader_online_refresh_requested)
    w.stations_button.click()
    w.online_button.click()
    ok(len(st_box) == 1 and st_box[0]['online'] is False
       and st_box[0]['trader_type'] in ('Raw', 'Manufactured', 'Encoded')
       and st_box[0]['radius_ly'] == 25.0
       and st_box[0]['anchor_name'] == 'TestAnchor'
       and st_box[0]['anchor_xyz'] == {'x': 1, 'y': 2, 'z': 3},
       '«Показать станции из кэша» → trader_stations_requested online=False '
       'с anchor/radius/trader_type')
    ok(len(on_box) == 1 and on_box[0]['online'] is True
       and on_box[0]['anchor_xyz'] == {'x': 1, 'y': 2, 'z': 3},
       'онлайн-кнопка → trader_online_refresh_requested online=True')

    # --- set_busy по isEnabled() и stop_requested
    stop_box = capture0(w.stop_requested)
    ok(w.online_button.isEnabled() and not w.stop_button.isEnabled(),
       'обычное состояние: онлайн-кнопка активна, «Остановить» выключена')
    w.set_busy(True)
    ok(not w.online_button.isEnabled() and w.stop_button.isEnabled(),
       'set_busy(True): онлайн-кнопка заблокирована, «Остановить» активна')
    w.stop_button.click()
    ok(len(stop_box) == 1, 'клик «Остановить» → stop_requested')
    w.set_busy(False)
    ok(w.online_button.isEnabled() and not w.stop_button.isEnabled(),
       'set_busy(False): обычное состояние возвращено')

    # --- set_trader_stations: словарь, голый список, пустой список
    w.set_trader_stations({'stations': [STATION], 'note': 'кэш regions'})
    ok(w.stations_table.rowCount() == 1
       and cell(w.stations_table, 0, 0) == 'Test Depot (Test System)'
       and cell(w.stations_table, 0, 1) == '12,3'  # fmt_sig: запятая (minor-2 ревью сессии)
       and 'услуга Material Trader есть' in cell(w.stations_table, 0, 4)
       and 'кэш regions' in w.stations_status_label.text(),
       'словари payload: строка станции, distance_ly, note_ru в примечании')
    w.set_trader_stations([STATION])
    ok(w.stations_table.rowCount() == 1,
       'голый список станций Оборачивается и заполняет таблицу')
    w.set_trader_stations([])
    ok(w.stations_table.rowCount() == 0
       and 'кэш' in w.stations_status_label.text()
       and 'синхронизируйте' in w.stations_status_label.text()
       and STATIONS_EMPTY_STATUS_RU in w.stations_status_label.text(),
       'пустой список: таблица пуста, статус про кэш/синхронизацию')

    # --- тултипы ключевых кнопок непустые
    tt_targets = [w.calc_button, w.trade_button, w.stations_button,
                  w.online_button, w.stop_button, w.copy_inara_button,
                  w.recipe_combo, w.variant_combo, w.repeats_spin,
                  w.target_material_combo, w.want_n_spin,
                  w.only_owned_check, w.anchor_combo, w.radius_spin,
                  w.trader_type_combo]
    ok(all(t.toolTip().strip() for t in tt_targets),
       'тултипы всех ключевых кнопок/контролов непустые')

    w.inner_tabs.setCurrentIndex(0)
    app.processEvents()
    w.close()
    w.deleteLater()
    QGuiApplication.clipboard().clear()
    app.processEvents()


if __name__ == "__main__":
    try:
        main()
    finally:
        try:
            _TMP.cleanup()
        except OSError:
            pass
    print("RESULT: %s (%d проверок, %d провалов)"
          % ("OK — все тесты зелёные" if not FAILURES else "FAIL",
             CHECKS, len(FAILURES)))
    sys.exit(1 if FAILURES else 0)
