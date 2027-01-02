# -*- coding: utf-8 -*-
"""Виджет «Синтез и ресурсы» (заказ W3-J5, волна 3, пачка 3C).

`SynthesisResourcesWidget(QWidget)` — виджет отображения с двумя ВНУТРЕННИМИ
вкладками QTabWidget («Синтез расходников» и «Обмен и Material Trader»).
Пассивный виджет (как `ui_fit_tiers`): в конструкторе НЕ строит рецепты, НЕ
открывает `ed.db`, НЕ делает сетевых запросов и НЕ показывает модальных
`exec()`-окон — готовые расчётные данные приходят в методы `set_*` главного
окна, а действия пользователя уходят наружу `Signal`-сигналами (в DOD
именованы «pyqtSignal» — в проекте везде используется PySide6 `Signal`):
(`synthesis_plan_requested`, `trade_options_requested`,
`trader_stations_requested`, `trader_online_refresh_requested`,
`stop_requested`). Кнопка копирования ссылки Inara кладёт URL публичной
константы `material_trader.INARA_NEAREST_URL` в буфер обмена — БЕЗ сигнала
и без открытия браузера. Статусные подсказки — немодалые `QLabel`
со wordWrap.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QDoubleSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app import tooltip_utils
from app.ui_format import fmt_sig
from app.material_trader import (
    INARA_NEAREST_URL,
    TRADER_TYPES,
    exchange_conditions_note,
)
from app.synthesis_calc import VARIANT_KEYS

# Текстовые константы статусов (фиксируются для тестов и ГЧ).
STATUS_UNKNOWN_RU = (
    'Статус материалов: неизвестно — снимок Materials недоступен или есть '
    'несопоставленные позиции; сверьте вручную')
STATIONS_EMPTY_STATUS_RU = (
    'В кэше станций подходящих не найдено — синхронизируйте регион/станции '
    'или измените радиус')
TRADE_UNKNOWN_STATUS_RU = (
    'Снимок материалов недоступен — остатки неизвестны. Снимите галочку '
    '«только мои остатки», чтобы посмотреть справочный курс')
TRADE_NO_FEASIBLE_STATUS_RU = (
    'В вашем снимке не хватает подходящего исходного материала для такого '
    'обмена (или сделка недоступна)')

INGREDIENT_COLUMNS = ('Материал', 'На 1 синтез', 'Итого', 'Есть по снимку / не хватает')
EXCHANGE_COLUMNS = ('Отдать материал (кол-во)', 'Получить целевой',
                    'Сделок пачек', 'У вас было', 'Останется после')
STATION_COLUMNS = ('Станция / система', 'Расстояние, ly', 'Экономика',
                   'Статус подтверждения', 'Примечание')


class SynthesisResourcesWidget(QWidget):
    """Пассивный виджет «Синтез расходников» + «Обмен и Material Trader»."""

    synthesis_plan_requested = Signal(object)
    trade_options_requested = Signal(object)
    trader_stations_requested = Signal(object)
    trader_online_refresh_requested = Signal(object)
    stop_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._recipes: list[dict] = []
        self._anchor_xyz = None

        root = QVBoxLayout(self)
        self.inner_tabs = QTabWidget()
        self.inner_tabs.addTab(self._build_synthesis_tab(), 'Синтез расходников')
        self.inner_tabs.addTab(self._build_trade_tab(), 'Обмен и Material Trader')
        root.addWidget(self.inner_tabs)

        self.status_label = QLabel('')
        self.status_label.setWordWrap(True)
        tooltip_utils.set_widget_tooltip(
            self.status_label,
            'Здесь показываются статусы и подсказки виджета «Синтез и ресурсы»')
        root.addWidget(self.status_label)

    # ------------------------------- построение вкладок

    def _build_synthesis_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)

        top = QHBoxLayout()
        top.addWidget(QLabel('Рецепт:'))
        self.recipe_combo = QComboBox()
        self.recipe_combo.setMinimumWidth(280)
        top.addWidget(self.recipe_combo, 1)
        top.addWidget(QLabel('Вариант:'))
        self.variant_combo = QComboBox()
        for key in VARIANT_KEYS:
            self.variant_combo.addItem(key)
        top.addWidget(self.variant_combo)
        top.addWidget(QLabel('Повторов (стволов/модулей):'))
        self.repeats_spin = QSpinBox()
        self.repeats_spin.setRange(1, 1000)
        self.repeats_spin.setValue(1)
        top.addWidget(self.repeats_spin)
        lay.addLayout(top)

        tooltip_utils.set_widget_tooltip(
            self.recipe_combo,
            'Рецепт синтеза из справочника synthesis_calc (28 рецептов): '
            'выберите строку — параметры уйдут в сигнал расчёта')
        tooltip_utils.set_widget_tooltip(
            self.variant_combo,
            'Вариант синтеза Basic/Standard/Premium (synthesis_calc.'
            'VARIANT_KEYS); недоступный вариант справочник пометит сам')
        tooltip_utils.set_widget_tooltip(
            self.repeats_spin,
            'Число ОДИНАКОВЫХ стволов/модулей для пополнения: синтез '
            'выполняется отдельно на каждый, материалы тратятся за каждый')

        self.calc_button = QPushButton('Рассчитать синтез')
        self.calc_button.clicked.connect(self._on_calc_clicked)
        tooltip_utils.set_widget_tooltip(
            self.calc_button,
            'Отправит главному окну сигнал synthesis_plan_requested с '
            '{recipe_key, variant, repeats} — план считает synthesis_calc.'
            'synthesis_plan_for (0 сети внутри виджета)')
        lay.addWidget(self.calc_button)

        self.synthesis_header_label = QLabel(
            'План синтеза ещё не рассчитан — выберите рецепт и нажмите '
            '«Рассчитать синтез».')
        self.synthesis_header_label.setWordWrap(True)
        lay.addWidget(self.synthesis_header_label)

        self.ingredients_table = QTableWidget(0, len(INGREDIENT_COLUMNS))
        self.ingredients_table.setHorizontalHeaderLabels(INGREDIENT_COLUMNS)
        self.ingredients_table.verticalHeader().setVisible(False)
        self.ingredients_table.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(self.ingredients_table, 1)

        self.synthesis_status_label = QLabel('')
        self.synthesis_status_label.setWordWrap(True)
        lay.addWidget(self.synthesis_status_label)

        self.synthesis_notes_label = QLabel('')
        self.synthesis_notes_label.setWordWrap(True)
        tooltip_utils.set_widget_tooltip(
            self.synthesis_notes_label,
            'Обязательные примечания/оговорки плана синтеза (правило '
            '«один синтез на один ствол/модуль», Damage Boost, FSD, '
            'лимпеты) — не сокращаются')
        lay.addWidget(self.synthesis_notes_label)
        return page
    def _build_trade_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)

        anchor_row = QHBoxLayout()
        anchor_row.addWidget(QLabel('Система-якорь:'))
        self.anchor_combo = QComboBox()
        self.anchor_combo.setEditable(True)
        anchor_row.addWidget(self.anchor_combo, 1)
        anchor_row.addWidget(QLabel('Радиус, ly:'))
        self.radius_spin = QDoubleSpinBox()
        self.radius_spin.setRange(0.0, 1000.0)
        self.radius_spin.setDecimals(1)
        self.radius_spin.setValue(20.0)
        anchor_row.addWidget(self.radius_spin)
        self.only_system_check = QCheckBox('Только текущая система')
        anchor_row.addWidget(self.only_system_check)
        lay.addLayout(anchor_row)

        tooltip_utils.set_widget_tooltip(
            self.anchor_combo,
            'Система-якорь для поиска станций Material Trader (заполняет ГЧ '
            'методом set_anchor_options); координаты якоря передаются в '
            'словарь сигнала как anchor_xyz/anchor_name')
        tooltip_utils.set_widget_tooltip(
            self.radius_spin,
            'Радиус поиска станций в световых годах (ly) от системы-якоря')
        tooltip_utils.set_widget_tooltip(
            self.only_system_check,
            'Искать станции только в системе-якоре (only_system=True в '
            'словаре сигнала)')

        self.trader_type_combo = QComboBox()
        for ttype in TRADER_TYPES:
            self.trader_type_combo.addItem(ttype)
        type_row = QHBoxLayout()
        type_row.addWidget(QLabel('Тип торговца:'))
        type_row.addWidget(self.trader_type_combo)
        type_row.addStretch(1)
        lay.addLayout(type_row)
        tooltip_utils.set_widget_tooltip(
            self.trader_type_combo,
            'Тип Material Trader: Raw/Manufactured/Encoded — по экономике '
            'станций определяется в material_trader.TRADER_ECONOMIES')

        self.stations_button = QPushButton('Показать станции из кэша')
        self.stations_button.clicked.connect(self._on_stations_clicked)
        tooltip_utils.set_widget_tooltip(
            self.stations_button,
            'Сигнал trader_stations_requested (online=False) главному окну: '
            'офлайн-поиск станций в локальном кэше (material_trader.'
            'find_material_trader_stations / search_cached_...), 0 сети')
        lay.addWidget(self.stations_button)

        self.online_button = QPushButton('Обновить услуги станций онлайн (Spansh)')
        self.online_button.clicked.connect(self._on_online_clicked)
        tooltip_utils.set_widget_tooltip(
            self.online_button,
            'Сигнал trader_online_refresh_requested (online=True) главному '
            'окну; офлайн-гейт приложения проверяет ГЧ — виджет сам сети не '
            'запускает')
        lay.addWidget(self.online_button)

        stop_row = QHBoxLayout()
        self.stop_button = QPushButton('Остановить поиск/обмен онлайн')
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self._on_stop_clicked)
        tooltip_utils.set_widget_tooltip(
            self.stop_button,
            'Сигнал stop_requested: ГЧ выставит свой Event '
            'остановки фонового онлайн-поиска; кнопка активна, пока идёт '
            'операция (set_busy(True))')
        stop_row.addWidget(self.stop_button)
        self.copy_inara_button = QPushButton(
            'Скопировать ссылку Inara на список Material Trader')
        self.copy_inara_button.clicked.connect(self._on_copy_inara_clicked)
        tooltip_utils.set_widget_tooltip(
            self.copy_inara_button,
            'Копирует ссылку Inara (material_trader.INARA_NEAREST_URL) в '
            'буфер обмена; браузер не открывается, сигнал наружу не '
            'эмитится — действие локальное')
        stop_row.addWidget(self.copy_inara_button, 1)
        lay.addLayout(stop_row)

        self.conditions_label = QLabel(exchange_conditions_note())
        self.conditions_label.setWordWrap(True)
        tooltip_utils.set_widget_tooltip(
            self.conditions_label,
            'Условия появления контакта Material Trader (material_trader.'
            'exchange_conditions_note): экономика станции, безопасность и '
            'население системы; не работает при Anarchy/локдауне')
        lay.addWidget(self.conditions_label)

        target_row = QHBoxLayout()
        target_row.addWidget(QLabel('Целевой материал:'))
        self.target_material_combo = QComboBox()
        self.target_material_combo.setEditable(True)
        target_row.addWidget(self.target_material_combo, 1)
        target_row.addWidget(QLabel('Количество:'))
        self.want_n_spin = QSpinBox()
        self.want_n_spin.setRange(1, 100000)
        self.want_n_spin.setValue(20)
        target_row.addWidget(self.want_n_spin)
        lay.addLayout(target_row)
        if self.target_material_combo.lineEdit() is not None:
            self.target_material_combo.lineEdit().setPlaceholderText(
                'Каноническое имя материала или текст — модуль '
                'material_trader нормализует его сам')
        tooltip_utils.set_widget_tooltip(
            self.target_material_combo,
            'Целевой материал обмена: из выпадающего списка — каноническое '
            'имя из itemData; ручной ввод тоже передаётся как есть '
            '(нормализацию делает material_trader)')
        tooltip_utils.set_widget_tooltip(
            self.want_n_spin,
            'Желаемое количество целевого материала, шт. (1..100000)')

        self.only_owned_check = QCheckBox(
            'Учитывать только мои остатки из снимка журнала')
        self.only_owned_check.setChecked(True)
        lay.addWidget(self.only_owned_check)
        tooltip_utils.set_widget_tooltip(
            self.only_owned_check,
            'По умолчанию включено: искать обмены в пределах вашего запаса '
            'из снимка журнала (journal_materials). Снять — показать '
            'справочный курс без сверки остатков (only_from_owned=False)')

        self.trade_button = QPushButton('Подобрать варианты обмена')
        self.trade_button.clicked.connect(self._on_trade_clicked)
        tooltip_utils.set_widget_tooltip(
            self.trade_button,
            'Сигнал trade_options_requested {target_name, want_n, '
            'only_from_owned} главному окну: расчёт делает material_trader.'
            'find_best_exchanges (чистая функция, 0 сети)')
        lay.addWidget(self.trade_button)

        self.exchanges_table = QTableWidget(0, len(EXCHANGE_COLUMNS))
        self.exchanges_table.setHorizontalHeaderLabels(EXCHANGE_COLUMNS)
        self.exchanges_table.verticalHeader().setVisible(False)
        self.exchanges_table.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(self.exchanges_table, 1)

        self.exchange_status_label = QLabel('')
        self.exchange_status_label.setWordWrap(True)
        lay.addWidget(self.exchange_status_label)

        self.stations_table = QTableWidget(0, len(STATION_COLUMNS))
        self.stations_table.setHorizontalHeaderLabels(STATION_COLUMNS)
        self.stations_table.verticalHeader().setVisible(False)
        self.stations_table.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(self.stations_table, 1)

        self.stations_status_label = QLabel('')
        self.stations_status_label.setWordWrap(True)
        tooltip_utils.set_widget_tooltip(
            self.stations_status_label,
            'Статус поиска станций в кэше: при пустом списке — подсказка '
            'синхронизировать регион, а не «в игре таких станций нет»')
        lay.addWidget(self.stations_status_label)
        return page
    # ------------------------------- внешнее управление (методы ГЧ)

    def set_status(self, text: str, warning: bool = False) -> None:
        """Общая строка статуса виджета (немодалая; вызовы типа
        «Онлайн-обновление недоступно…» делает ГЧ)."""
        self.status_label.setText(str(text or ''))

    def set_anchor_options(self, system_names: list[str],
                           current_anchor: str = "", anchor_xyz=None) -> None:
        self.anchor_combo.clear()
        for name in system_names or []:
            self.anchor_combo.addItem(str(name))
        if current_anchor:
            self.anchor_combo.setCurrentText(str(current_anchor))
        self._anchor_xyz = anchor_xyz

    def set_radius(self, ly: float) -> None:
        self.radius_spin.setValue(float(ly))

    def set_recipe_options(self, recipes_info: list[dict]) -> None:
        """recipes_info — словари с key, title и опционально group_label."""
        self._recipes = [r for r in (recipes_info or []) if isinstance(r, dict)]
        self.recipe_combo.clear()
        for rec in self._recipes:
            key = str(rec.get('key') or '').strip()
            if not key:
                continue
            title = str(rec.get('title') or key)
            group = str(rec.get('group_label') or '').strip()
            self.recipe_combo.addItem(
                '%s [%s]' % (title, group) if group else title, key)

    def select_recipe(self, recipe_key: str) -> bool:
        """Выбрать рецепт с данным key (через itemData); False — не найден,
        текущее состояние не ломается."""
        key = str(recipe_key)
        for i in range(self.recipe_combo.count()):
            if self.recipe_combo.itemData(i) == key:
                self.recipe_combo.setCurrentIndex(i)
                return True
        return False

    def current_synthesis_params(self) -> dict:
        return {
            'recipe_key': str(self.recipe_combo.currentData() or ''),
            'variant': str(self.variant_combo.currentText()),
            'repeats': int(self.repeats_spin.value()),
        }

    def set_material_choices(self, items: list) -> None:
        """items — пары (canonical_name, отображаемое название) или просто
        строки канонических имён."""
        self.target_material_combo.clear()
        for item in items or []:
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                canonical, display = str(item[0]), str(item[1] or item[0])
            else:
                canonical = display = str(item)
            self.target_material_combo.addItem(display, canonical)
        if self.target_material_combo.lineEdit() is not None:
            self.target_material_combo.lineEdit().setPlaceholderText(
                'Каноническое имя материала или текст — модуль '
                'material_trader нормализует его сам')

    def current_target_material(self) -> str:
        idx = self.target_material_combo.currentIndex()
        if idx >= 0 and self.target_material_combo.itemData(idx):
            data = str(self.target_material_combo.itemData(idx))
            if (self.target_material_combo.currentText()
                    == self.target_material_combo.itemText(idx)):
                return data
        return self.target_material_combo.currentText().strip()

    # ------------------------------- слоты кнопок (только эмит сигналов)

    def _on_calc_clicked(self) -> None:
        self.synthesis_plan_requested.emit(self.current_synthesis_params())

    def _on_trade_clicked(self) -> None:
        self.trade_options_requested.emit({
            'target_name': self.current_target_material(),
            'want_n': int(self.want_n_spin.value()),
            'only_from_owned': bool(self.only_owned_check.isChecked()),
        })

    def _stations_payload(self) -> dict:
        return {
            'trader_type': str(self.trader_type_combo.currentText()),
            'radius_ly': float(self.radius_spin.value()),
            'only_system': bool(self.only_system_check.isChecked()),
            'anchor_name': str(self.anchor_combo.currentText()),
            'anchor_xyz': self._anchor_xyz,
        }

    def _on_stations_clicked(self) -> None:
        payload = self._stations_payload()
        payload['online'] = False
        self.trader_stations_requested.emit(payload)

    def _on_online_clicked(self) -> None:
        payload = self._stations_payload()
        payload['online'] = True
        self.trader_online_refresh_requested.emit(payload)

    def _on_stop_clicked(self) -> None:
        self.stop_requested.emit()

    def _on_copy_inara_clicked(self) -> None:
        QApplication.clipboard().setText(INARA_NEAREST_URL)
        self.set_status('Ссылка Inara на список Material Trader скопирована '
                        'в буфер обмена: %s' % INARA_NEAREST_URL)

    def set_busy(self, busy: bool) -> None:
        """busy=True — онлайн-кнопка заблокирована, активна «Остановить»;
        busy=False — обычное состояние."""
        busy = bool(busy)
        self.online_button.setEnabled(not busy)
        self.stop_button.setEnabled(busy)
    # ------------------------------- отображение готовых данных

    def _shortage_known(self, shortage) -> tuple[bool, dict | None, dict | None]:
        have = missing = None
        if isinstance(shortage, dict) and shortage.get('status') in (
                'ok', 'shortage'):
            if isinstance(shortage.get('have'), dict):
                have = shortage['have']
            if isinstance(shortage.get('missing'), dict):
                missing = shortage['missing']
            if shortage.get('status') == 'ok':
                missing = missing or {}
        return have is not None, have, missing

    def set_synthesis_plan(self, plan: dict, shortage_label: str = "") -> None:
        """Отображение результата synthesis_calc.synthesis_plan_for.

        shortage=None или статус 'unknown' — в ячейках остатков «неизвестно»
        (НИКОГДА ложный 0); строки notes показываются полностью.
        """
        plan = plan if isinstance(plan, dict) else {}
        repeats = int(plan.get('repeats', 1) or 1)
        title = str(plan.get('title') or plan.get('recipe_key') or 'Рецепт')
        variant = str(plan.get('variant') or '?')
        bonus = str(plan.get('bonus_text') or '')
        self.synthesis_header_label.setText(
            '%s — вариант %s, повторов: %d. Бонус: %s' % (title, variant,
                                                          repeats, bonus))
        self.ingredients_table.setHorizontalHeaderLabels(
            (INGREDIENT_COLUMNS[0], INGREDIENT_COLUMNS[1],
             'Итого на %d синтезов' % repeats, INGREDIENT_COLUMNS[3]))

        per_single = [i for i in (plan.get('ingredients_per_single') or [])
                      if isinstance(i, dict)]
        totals = (plan.get('ingredients_total')
                  if isinstance(plan.get('ingredients_total'), dict) else {})
        known, have, missing = self._shortage_known(plan.get('shortage'))

        self.ingredients_table.setRowCount(len(per_single))
        for row, item in enumerate(per_single):
            name = str(item.get('name') or '')
            per = int(item.get('count') or 0)
            total = int(totals.get(name, per * repeats))
            if known:
                h = int(have.get(name, 0))
                m = int((missing or {}).get(name, 0))
                rest = '%d / %s' % (h, 'не хватает %d' % m if m else 'хватает')
            else:
                rest = 'неизвестно'
            for col, text in ((0, name), (1, str(per)), (2, str(total)),
                              (3, rest)):
                self.ingredients_table.setItem(
                    row, col, QTableWidgetItem(text))

        shortage = plan.get('shortage')
        if not known:
            status = STATUS_UNKNOWN_RU
        elif isinstance(shortage, dict) and shortage.get('status') == 'ok':
            ts = str(shortage.get('timestamp') or '').strip()
            status = ('Материалов хватает по снимку%s'
                      % (' от %s' % ts if ts else ''))
        else:
            missing_map = (missing or {}) if isinstance(missing, dict) else {}
            details = ', '.join('%s — не хватает %d шт.' % (n, c)
                                for n, c in missing_map.items())
            status = 'Не хватает: %s' % details if details else ''
        if shortage_label:
            status = (status + '\n' + str(shortage_label)).strip()
        self.synthesis_status_label.setText(status)

        notes = [str(n) for n in (plan.get('notes') or []) if str(n).strip()]
        self.synthesis_notes_label.setText('\n'.join(notes))

    def set_trade_options(self, result: dict) -> None:
        """Отображение результата material_trader.find_best_exchanges.

        При любом статусе != 'ok' таблица вариантов очищается (старые
        варианты не висят как подходящие).
        """
        result = result if isinstance(result, dict) else {}
        status = str(result.get('status') or '')
        target = str(result.get('target') or '')
        note_ru = str(result.get('note_ru') or '').strip()
        self.exchanges_table.setRowCount(0)

        if status == 'ok':
            variants = [v for v in (result.get('variants') or [])
                        if isinstance(v, dict)]
            self.exchanges_table.setRowCount(len(variants))
            for row, v in enumerate(variants):
                owned_before = v.get('owned_before')
                owned_after = v.get('owned_after')
                cells = (
                    '%s — отдать %s шт. (по %s за сделку)' % (
                        v.get('input_name', '?'),
                        v.get('input_needed', '?'), v.get('input_qty', '?')),
                    '%s — получить %s шт.' % (
                        target or '?', v.get('output_received', '?')),
                    str(v.get('repeats', '?')),
                    '—' if owned_before is None else str(owned_before),
                    '—' if owned_after is None else str(owned_after),
                )
                for col, text in enumerate(cells):
                    self.exchanges_table.setItem(
                        row, col, QTableWidgetItem(text))
            label = 'Найдены варианты обмена (топ-%d)' % len(variants)
            if note_ru:
                label += '\n' + note_ru
        elif status == 'unknown':
            label = TRADE_UNKNOWN_STATUS_RU
        elif status == 'no_feasible_exchange':
            label = TRADE_NO_FEASIBLE_STATUS_RU
        else:
            label = note_ru or 'Результат расчёта обмена отсутствует'
        if status == 'not_tradable' and not note_ru:
            label = ('Целевой материал у Material Trader не обменивается — '
                     'его нужно добыть')
        self.exchange_status_label.setText(label)

    def set_trader_stations(self, stations_payload) -> None:
        """Принимает словарь {"stations": [...], "note": "..."} или голый
        список записей станций (оборачивает сам). Реальные ключи записей —
        из material_trader.find_material_trader_stations: name, system_name,
        economy, distance_ly, is_confirmed_service, is_economy_candidate,
        note_ru."""
        if isinstance(stations_payload, dict):
            raw = stations_payload.get('stations')
            note = str(stations_payload.get('note')
                       or stations_payload.get('note_ru') or '').strip()
        else:
            raw = stations_payload
            note = ''
        stations = [s for s in (raw or []) if isinstance(s, dict)]

        self.stations_table.setRowCount(len(stations))
        confirmed = 0
        for row, st in enumerate(stations):
            if st.get('is_confirmed_service'):
                confirmed += 1
            dist = st.get('distance_ly')
            if st.get('is_confirmed_service'):
                service_status = 'услуга подтверждена в данных станции'
            elif st.get('is_economy_candidate'):
                service_status = 'кандидат по экономике — наличие проверьте'
            else:
                service_status = '—'
            cells = (
                '%s (%s)' % (st.get('name', '?'), st.get('system_name', '?')),
                fmt_sig(dist),
                str(st.get('economy') or '—'),
                service_status,
                str(st.get('note_ru') or ''),
            )
            for col, text in enumerate(cells):
                self.stations_table.setItem(row, col, QTableWidgetItem(text))

        if not stations:
            status = STATIONS_EMPTY_STATUS_RU
        else:
            status = ('Станций в кэше: %d (подтверждены услугой: %d)'
                      % (len(stations), confirmed))
        if note:
            status += '\n' + note
        self.stations_status_label.setText(status)