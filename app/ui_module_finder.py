# -*- coding: utf-8 -*-
"""Пассивный виджет «Найти модуль для слота…» (заказ W3-J4, волна 3).

`ModuleFinderWidget(QWidget)` — пассивный диалог фильтров для поиска наличия
модулей по станциям. Виджет НЕ открывает `ed.db`/`local_cache.db` и НЕ делает
сетевых запросов (Spansh/EDDN) — он собирает словарь критериев фильтра
(`collect_criteria`) и эмитит сигналы наружу; главное окно (ГЧ) само выполняет
поиск через `equipment_engine.filter_availability_rows` и передаёт результаты
обратно методом `set_results(items, meta)`.

Контракт `collect_criteria()` (сильная машинная проверка в тестах через
`inspect.signature`): ключи словаря минус служебный ключ `"online"` являются
валидными именованными аргументами сигнатуры `filter_availability_rows`
(расширение W3-J1), поэтому ГЧ может звать
`filter_availability_rows(rows, **{k: v for k, v in criteria.items() if k != "online"})`
без ошибки `unexpected keyword argument`.

Поведение поиска по названию: текст `QLineEdit` передаётся в `criteria["name"]`
(пустая строка → `name=None`); галочка «Любой класс/рейтинг этого названия»
ставит `any_variant=True` (фильтрация по вариантам — на стороне движка).
Пустое множество `required_damage_types=set()` означает «без фильтра по типу
урона», непустое — «только оружие с долей каждого выбранного типа урона > 0».

`create_module_finder_dialog(parent=None, slot_context=None, ship_label="")`
— фабрика обёртки `QDialog` с заголовком «Найти модуль для слота…» и адаптивными
размерами; `.exec()` НЕ вызывается (запрет exec() прямо в DOD заказа).

В тестах запрещено вызывать `dlg.exec()`; все проверки — offscreen.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app import tooltip_utils

# Русские подписи причин отсева по ФАКТИЧНЫМ ключам meta["stats"] из
# app/equipment_engine.py (W1/W3-J1). Неизвестные технические ключи
# на игрока не вываливаются (осознанный выбор: только понятные подписи).
STATS_LABELS: tuple[tuple[str, str], ...] = (
    # m1-UX (2027-01-02): счётчики охвата/данных движка тоже подписываются —
    # пустой результат из-за радиуса/системы/координат объясняется честно,
    # а не молчит (см. NO_CACHE_HINT в _refresh_meta).
    ("scope_excluded", "вне охвата поиска (радиус/система)"),
    ("bulkhead_skipped", "ограничение по кораблю (ship_restriction)"),
    ("mount_excluded", "не подходит монтаж"),
    ("damage_type_excluded", "нет нужного типа урона"),
    ("slot_excluded", "не помещается в слот корабля"),
    ("pad_excluded", "не подходит площадка станции"),
    ("jumps_excluded", "больше лимита прыжков"),
    ("no_coords", "нет координат станции в кэше"),
    ("ls_excluded", "дальше лимита от звезды (LS)"),
    ("unknown_ls_excluded", "неизвестная дистанция от звезды"),
    ("installed_excluded", "скрыты как уже установленные у вас"),
    ("merc_or_special_excluded", "не за кредиты / особый доступ"),
    ("price_cap_excluded", "выше лимита цены"),
    ("age_excluded", "старше порога свежести"),
    ("age_unknown_excluded", "возраст данных неизвестен"),
)

DAMAGE_LETTERS = ("T", "K", "E", "A")
CLS_VALUES = tuple(range(1, 9))
RATING_VALUES = ("E", "D", "C", "B", "A")
MOUNT_VALUES = (("любой", None), ("Фиксированный (F)", "F"),
                ("Гиробласт (G)", "G"), ("Турель (T)", "T"))
AGE_OPTIONS = (("Любой возраст", None), ("До 6 ч", 6), ("До 12 ч", 12), ("До 24 ч", 24))

# Заголовки колонок таблицы результатов (порядок фиксирован — set_results).
FINDER_HEADERS = ("Модуль", "Монтаж", "Станция / система", "Цена",
                  "Площадка станции / слот", "Возраст данных",
                  "Метки / ограничения")
# m1-UX (2027-01-02): ширины колонок подбираются ПОД ТЕКУЩИЙ ШРИФТ в
# рантайме (fontMetrics заголовка + запас), режим Interactive + явные
# ширины — образец проекта (window.py COL_WIDTHS). При узком окне Qt сам
# обрезает заголовок многоточием, а полный текст даёт тултип заголовка
# (FINDER_HEADER_HINTS) — деградация честная, с намёком.
FINDER_COL_MIN_WIDTH = 64
FINDER_COL_EXTRA = 16
FINDER_HEADER_HINTS = (
    "Модуль: название, класс и рейтинг найденной позиции.",
    "Монтаж оружия: фиксированный (F), гиробласт (G) или турель (T).",
    "Станция и система, где найдено наличие модуля.",
    "Цена позиции: в кредитах (CR) или в Merc Coins (Merc Coins в CR не "
    "переводятся).",
    "Площадка станции (Large/Medium/Small) и пригодность слота вашего "
    "корабля.",
    "Возраст подтверждения состава станции (данные репорта); «устарело» — "
    "данные старше порога свежести.",
    "Метки редкости (Powerplay/preEng и др.) и ограничения: «дистанция от "
    "звезды неизвестна» и другие.",
)
# Пояснение пустого результата БЕЗ отсева по фильтрам: все счётчики движка
# нулевые — вероятно, источник (кэш наличия) пуст. Формулировка по образцу
# главной вкладки («Кэш региона …: нет данных — поиск выполнит загрузку»,
# app/window.py) с указанием кнопки синхронизации этого виджета.
NO_CACHE_HINT = (
    "Нет данных кэша: локальный кэш наличия пуст или ещё не синхронизирован "
    "— нажмите «Обновить наличие онлайн» (синхронизация наличия по репортам), "
    "затем повторите «Найти по сохранённым данным»."
)


def _fmt_int_cr(v) -> str:
    """Целое CR с пробелами тысяч; None/мусор → «—» (никогда «0 CR»)."""
    if v is None:
        return "—"
    try:
        n = int(round(float(v)))
    except (TypeError, ValueError):
        return "—"
    return f"{n:,}".replace(",", " ") + " CR"


def _fit_columns_to_headers(table, headers, *, minimum, extra) -> None:
    """Ширины колонок под полный текст заголовков ПО ТЕКУЩЕМУ шрифту
    (m1-UX, 2027-01-02). Замер — fontMetrics горизонтального заголовка;
    при узком окне Qt обрезает заголовок многоточием, полный текст даёт
    тултип заголовка (деградация честная, с намёком)."""
    fm = table.horizontalHeader().fontMetrics()
    for col, text in enumerate(headers):
        table.setColumnWidth(
            col, max(minimum, fm.horizontalAdvance(text) + extra))


class ModuleFinderWidget(QWidget):
    """Пассивный диалог «Найти модуль для слота…»: фильтры + сигналы наружу.

    Сигналы (в DOD именованы «pyqtSignal» — в проекте везде PySide6 `Signal`):
    - `search_requested(object)` — «Найти по сохранённым данным»,
      `criteria["online"] = False`;
    - `online_search_requested(object)` — «Обновить наличие онлайн»,
      `criteria["online"] = True` (сам виджет в сеть НЕ идёт — ГЧ проверит
      офлайн-режим и либо выполнит разрешённую синхронизацию, либо вызовет
      `set_status(text, warning=True)` с отказом);
    - `module_pick_for_slot(object)` — «Поставить в этот слот фита»:
      `{"module_item": <словарь выбранной строки>, "slot_context": <контекст>}`;
    - `add_to_shopping_requested(object)` — «В план закупки»: список из одной
      выбранной позиции `[<словарь>]` (режим выбора строк одиночный).
    """

    search_requested = Signal(object)
    online_search_requested = Signal(object)
    module_pick_for_slot = Signal(object)
    add_to_shopping_requested = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: list[dict] = []
        self._slot_context: dict | None = None
        self._ship_label: str = ""
        self._ship_pad: str | None = None
        self._installed_symbols: list[str] = []
        self._anchor_xyz = None
        self._anchor_xyz_name: str | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        self.ctx_label = QLabel("Свободный поиск модулей без привязки к слоту.")
        self.ctx_label.setWordWrap(True)
        tooltip_utils.set_widget_tooltip(
            self.ctx_label,
            "Текущий контекст: слот корабля (категория, макс. размер) или свободный режим.",
        )
        root.addWidget(self.ctx_label)

        root.addLayout(self._build_filter_grid())
        root.addLayout(self._build_buttons())

        self.table = QTableWidget(0, 7)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setHorizontalHeaderLabels(list(FINDER_HEADERS))
        # m1-UX (2027-01-02): явные ширины под полные заголовки + тултипы на
        # заголовках (образец проекта: window.py _set_left_headers/COL_WIDTHS).
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hdr.setStretchLastSection(False)
        for col in range(len(FINDER_HEADERS)):
            tooltip_utils.set_item_tooltip(
                self.table.horizontalHeaderItem(col), FINDER_HEADER_HINTS[col])
        _fit_columns_to_headers(self.table, FINDER_HEADERS,
                                minimum=FINDER_COL_MIN_WIDTH,
                                extra=FINDER_COL_EXTRA)
        tooltip_utils.set_widget_tooltip(
            self.table,
            "Результаты поиска наличия модуля. Словарь позиции хранится в "
            "UserRole строки; кнопка «В план закупки» берёт выбранную строку.",
        )
        self.table.itemSelectionChanged.connect(self._update_button_states)
        root.addWidget(self.table, stretch=1)

        self.stats_label = QLabel("Показано позиций: 0.")
        self.stats_label.setWordWrap(True)
        tooltip_utils.set_widget_tooltip(
            self.stats_label,
            "Блок «Отбор и отсев»: ошибки якоря и числовые причины отсева "
            "по фильтрам (движок filter_availability_rows возвращает meta).",
        )
        root.addWidget(self.stats_label)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        tooltip_utils.set_widget_tooltip(
            self.status_label,
            "Строка статуса: сюда главное окно пишет отказ онлайн-проверки в "
            "офлайн-режиме и другие сообщения без модальных окон.",
        )
        root.addWidget(self.status_label)

    # ---------------------------------------------------------------- вёрстка
    def _lbl(self, text: str, tip: str) -> QLabel:
        lbl = QLabel(text)
        tooltip_utils.set_widget_tooltip(lbl, tip)
        return lbl

    def _cell(self, *widgets: QWidget) -> QWidget:
        box = QHBoxLayout()
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        for w in widgets:
            box.addWidget(w)
        cell = QWidget()
        cell.setLayout(box)
        return cell

    def _tip_combo(self, combo: QComboBox, tip: str) -> None:
        # Компактный минимум: ширина комбобокса не должна тянуть за собой
        # самую длинную подпись пункта (лимит ширины виджета DOD <= 1150).
        combo.setMinimumContentsLength(6)
        tooltip_utils.set_widget_tooltip(combo, tip)

    def _build_filter_grid(self) -> QGridLayout:
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)

        # --- строка 0: поиск по названию + класс/рейтинг/монтаж ---
        self.name_edit = QLineEdit()
        tooltip_utils.set_widget_tooltip(
            self.name_edit,
            "Поиск по названию модуля (точное название или часть строки). "
            "Пусто — без фильтра по названию. Точные символы модулей "
            "подставляются главным окном снаружи.",
        )
        self.chk_any_variant = QCheckBox("Любой вариант")
        tooltip_utils.set_widget_tooltip(
            self.chk_any_variant,
            "Любой класс/рейтинг этого названия: не ограничиваться выбранными "
            "классом и рейтингом — показывать все классы/рейтинги введённого "
            "названия.",
        )
        self.cls_combo = QComboBox()
        self._fill_cls_combo(None)
        self._tip_combo(self.cls_combo, "Класс/размер модуля (1–8); при слоте список ограничен максимумом слота.")
        self.rating_combo = QComboBox()
        self.rating_combo.addItem("любой", None)
        for r in RATING_VALUES:
            self.rating_combo.addItem(r, r)
        self._tip_combo(self.rating_combo, "Рейтинг модуля (E–A); «любой» — без фильтра по рейтингу.")
        self.mount_combo = QComboBox()
        for text, val in MOUNT_VALUES:
            self.mount_combo.addItem(text, val)
        self._tip_combo(
            self.mount_combo,
            "Монтаж оружия: фиксированный (F), гиробласт (G) или турель (T). "
            "«любой» — без фильтра; при активном фильтре модули без монтажа "
            "исключаются движком со счётчиком mount_excluded.",
        )
        grid.addWidget(self._cell(self._lbl("Название:", "Фильтр по названию модуля."), self.name_edit), 0, 0)
        grid.addWidget(self._cell(self.chk_any_variant), 0, 1)
        grid.addWidget(self._cell(self._lbl("Класс:", "Класс/размер модуля."), self.cls_combo), 0, 2)
        grid.addWidget(self._cell(self._lbl("Рейтинг:", "Рейтинг модуля."), self.rating_combo), 0, 3)
        grid.addWidget(self._cell(self._lbl("Монтаж:", "Монтаж оружия."), self.mount_combo), 0, 4)

        # --- строка 1: тип урона + якорь/радиус/система ---
        dmg_box = QHBoxLayout()
        dmg_box.setContentsMargins(0, 0, 0, 0)
        dmg_box.setSpacing(4)
        self.damage_checks: dict[str, QCheckBox] = {}
        for letter in DAMAGE_LETTERS:
            chk = QCheckBox(letter)
            tooltip_utils.set_widget_tooltip(
                chk,
                "Тип урона (T/K/E/A — термический/кинетический/электрический/ "
                "взрывной): оставлять только оружие, у которого доля каждого "
                "отмеченного типа в damage_dist > 0. Ни одна галочка — без фильтра.",
            )
            self.damage_checks[letter] = chk
            dmg_box.addWidget(chk)
        dmg_box.addStretch(1)
        dmg_cell = QWidget()
        dmg_cell.setLayout(dmg_box)
        self.anchor_combo = QComboBox()
        self.anchor_combo.setEditable(True)
        self.anchor_combo.setPlaceholderText("Система-якорь…")
        tooltip_utils.set_widget_tooltip(
            self.anchor_combo,
            "Система-якорь расчёта расстояний: выберите из списка или введите "
            "название вручную. Координаты якоря и ошибки неизвестного якоря "
            "обрабатывает движок (meta['error']).",
        )
        self.anchor_combo.currentTextChanged.connect(self._on_anchor_text)
        self.radius_spin = QSpinBox()
        self.radius_spin.setRange(0, 500)
        self.radius_spin.setValue(20)
        tooltip_utils.set_widget_tooltip(
            self.radius_spin,
            "Радиус поиска вокруг якоря в световых годах (св. лет).",
        )
        self.chk_only_system = QCheckBox("Только система якоря")
        tooltip_utils.set_widget_tooltip(
            self.chk_only_system,
            "Искать только в системе якоря (координаты не нужны — фильтр "
            "строго по совпадению system_name; снимает ошибку «неизвестные "
            "координаты якоря»).",
        )
        grid.addWidget(self._cell(dmg_cell), 1, 0)
        grid.addWidget(self._cell(self.anchor_combo), 1, 1)
        grid.addWidget(self._cell(self._lbl("Радиус:", "Радиус поиска вокруг якоря."), self.radius_spin), 1, 2)
        grid.addWidget(self._cell(self.chk_only_system), 1, 3, 1, 2)

        # --- строка 2: LS / прыжки / площадка ---
        self.chk_no_ls = QCheckBox("LS: без лимита")
        self.chk_no_ls.setChecked(True)
        tooltip_utils.set_widget_tooltip(
            self.chk_no_ls,
            "Без ограничения дистанции от звезды (LS): станции с неизвестной "
            "или большой дистанцией не отсеиваются по LS.",
        )
        self.ls_spin = QSpinBox()
        self.ls_spin.setRange(1, 100000)
        self.ls_spin.setValue(500)
        self.ls_spin.setEnabled(False)
        tooltip_utils.set_widget_tooltip(
            self.ls_spin,
            "Максимальная дистанция от звезды (LS). Снимите галочку «LS:», "
            "чтобы включить лимит.",
        )
        self.chk_no_ls.toggled.connect(lambda checked: self.ls_spin.setEnabled(not checked))
        self.chk_no_jumps = QCheckBox("Без лимита прыжков")
        self.chk_no_jumps.setChecked(True)
        tooltip_utils.set_widget_tooltip(
            self.chk_no_jumps,
            "Без ограничения числа прыжков от якоря: станции дальше лимита "
            "не отсеиваются.",
        )
        self.jumps_spin = QSpinBox()
        self.jumps_spin.setRange(1, 100)
        self.jumps_spin.setValue(5)
        self.jumps_spin.setEnabled(False)
        tooltip_utils.set_widget_tooltip(
            self.jumps_spin,
            "Максимальное число прыжков от якоря; снимите галочку «Без лимита "
            "прыжков», чтобы включить лимит.",
        )
        self.chk_no_jumps.toggled.connect(lambda checked: self.jumps_spin.setEnabled(not checked))
        self.chk_pad = QCheckBox("Площадка подходит")
        self.chk_pad.setEnabled(False)
        self.chk_pad.setChecked(True)
        tooltip_utils.set_widget_tooltip(
            self.chk_pad,
            "Площадка станции подходит моему кораблю: оставлять только "
            "станции с площадкой под ваш корабль. Активна, когда главное "
            "окно передало тип площадки корабля (метод set_ship_pad); "
            "значение ship_pad подставляется в критерии.",
        )
        grid.addWidget(self._cell(self.chk_no_ls), 2, 0)
        grid.addWidget(self._cell(self.chk_no_jumps), 2, 1)
        grid.addWidget(self._cell(self.chk_pad, self.ls_spin, self.jumps_spin), 2, 2, 1, 2)

        # --- строка 3: валюта/цена ---
        self.chk_only_cr = QCheckBox("Только за CR")
        self.chk_only_cr.setChecked(True)
        tooltip_utils.set_widget_tooltip(
            self.chk_only_cr,
            "Только позиции, купленные за обычные кредиты (CR). Снятие "
            "галочки добавит модули за Merc Coins — у них будет отдельная "
            "цена в Merc Coins (Merc Coins в CR не переводятся!).",
        )
        self.chk_no_price = QCheckBox("Без потолка цены")
        self.chk_no_price.setChecked(True)
        tooltip_utils.set_widget_tooltip(
            self.chk_no_price,
            "Без ограничения цены в CR. Снимите галочку, чтобы задать потолок: "
            "позиции дороже отсеиваются (Merc Coins потолком CR НЕ проверяются).",
        )
        self.price_spin = QSpinBox()
        self.price_spin.setRange(1000, 2_000_000_000)
        self.price_spin.setSingleStep(10000)
        self.price_spin.setValue(1_000_000)
        self.price_spin.setEnabled(False)
        tooltip_utils.set_widget_tooltip(
            self.price_spin,
            "Максимальная цена модуля в кредитах (CR); потолок не применяется "
            "к позициям за Merc Coins.",
        )
        self.chk_no_price.toggled.connect(lambda checked: self.price_spin.setEnabled(not checked))
        self.chk_merc_cap = QCheckBox("Лимит Merc Coins")
        self.chk_merc_cap.setChecked(False)
        tooltip_utils.set_widget_tooltip(
            self.chk_merc_cap,
            "Отдельный потолок цены для позиций за Merc Coins (включён только "
            "с галочкой; по умолчанию выключен).",
        )
        self.merc_spin = QSpinBox()
        self.merc_spin.setRange(1, 100_000_000)
        self.merc_spin.setValue(100)
        self.merc_spin.setEnabled(False)
        tooltip_utils.set_widget_tooltip(
            self.merc_spin,
            "Максимальная цена в Merc Coins для merc-позиций.",
        )
        self.chk_merc_cap.toggled.connect(lambda checked: self.merc_spin.setEnabled(checked))
        grid.addWidget(self._cell(self.chk_only_cr), 3, 0)
        grid.addWidget(self._cell(self.chk_no_price, self.price_spin), 3, 1, 1, 2)
        grid.addWidget(self._cell(self.chk_merc_cap, self.merc_spin), 3, 3, 1, 2)

        # --- строка 4: свежесть + уже установленные ---
        self.age_combo = QComboBox()
        for text, val in AGE_OPTIONS:
            self.age_combo.addItem(text, val)
        self._tip_combo(
            self.age_combo,
            "Потолок свежести подтверждения состава станции; позиции старше "
            "порога отсеиваются движком (age_excluded), неизвестный возраст — "
            "age_unknown_excluded.",
        )
        self.chk_hide_installed = QCheckBox("Скрыть установленные")
        self.chk_hide_installed.setChecked(False)
        tooltip_utils.set_widget_tooltip(
            self.chk_hide_installed,
            "Скрывать модули, которые уже стоят на вашем корабле (список "
            "символов передаёт главное окно: set_installed_symbols). По "
            "умолчанию галочка выключена.",
        )
        self.chk_keep_ls_unknown = QCheckBox("Неизвестный LS")
        self.chk_keep_ls_unknown.setChecked(False)
        tooltip_utils.set_widget_tooltip(
            self.chk_keep_ls_unknown,
            "Оставлять станции с неизвестной дистанцией до звезды: такие "
            "станции могут быть дальше от звезды, чем лимит LS, поэтому они "
            "помечаются отдельно (метка «дистанция от звезды неизвестна»). "
            "По умолчанию галочка выключена — станции с неизвестным LS "
            "отсеиваются (exclude_ls_unknown=True).",
        )
        grid.addWidget(self._cell(self._lbl("Свежесть:", "Свежесть данных."), self.age_combo), 4, 0)
        grid.addWidget(self._cell(self.chk_hide_installed), 4, 1)
        grid.addWidget(self._cell(self.chk_keep_ls_unknown), 4, 2)
        grid.setColumnStretch(5, 1)
        return grid

    def _build_buttons(self) -> QGridLayout:
        # Кнопки в сетке 2×2: одна строка из четырёх кнопок давала бы
        # минимум ~1150 px ширины и не вписывалась в лимит DOD (<= 1150).
        box = QGridLayout()
        box.setHorizontalSpacing(6)
        box.setVerticalSpacing(4)
        self.btn_search = QPushButton("Найти по сохранённым данным")
        tooltip_utils.set_widget_tooltip(
            self.btn_search,
            "Локальный поиск по уже сохранённым данным (criteria['online']="
            "False). Поиск выполняет главное окно через "
            "equipment_engine.filter_availability_rows.",
        )
        self.btn_search.clicked.connect(lambda: self._emit_search(False))
        self.btn_online = QPushButton("Обновить наличие онлайн")
        tooltip_utils.set_widget_tooltip(
            self.btn_online,
            "Онлайн-обновление наличия (criteria['online']=True). Виджет в "
            "сеть НЕ идёт: главное окно проверит режим «Только сохранённые "
            "данные (без сети)» и либо выполнит разрешённую синхронизацию, "
            "либо напишет отказ в строку статуса виджета.",
        )
        self.btn_online.clicked.connect(lambda: self._emit_search(True))
        self.btn_pick = QPushButton("Поставить в этот слот фита")
        self.btn_pick.setEnabled(False)
        tooltip_utils.set_widget_tooltip(
            self.btn_pick,
            "Поставить выбранный модуль в слот текущего фита. Активна только "
            "при заданном контексте слота и подходящей выбранной строке "
            "(при slot_fit.fits == False кнопка выключена — модуль заведомо "
            "не подходит).",
        )
        self.btn_pick.clicked.connect(self._emit_pick)
        self.btn_shopping = QPushButton("В план закупки")
        self.btn_shopping.setEnabled(False)
        tooltip_utils.set_widget_tooltip(
            self.btn_shopping,
            "Добавить выбранный модуль в план закупки (список из одной "
            "выбранной позиции). Работает и в свободном режиме без слота.",
        )
        self.btn_shopping.clicked.connect(self._emit_shopping)
        box.addWidget(self.btn_search, 0, 0)
        box.addWidget(self.btn_online, 0, 1)
        box.addWidget(self.btn_pick, 1, 0)
        box.addWidget(self.btn_shopping, 1, 1)
        box.setColumnStretch(0, 1)
        box.setColumnStretch(1, 1)
        return box
    # ------------------------------------------------- внешнее управление
    def apply_slot_context(self, context: dict | None, *, ship_label: str = "") -> None:
        """Ставит контекст слота (или None для свободного поиска).

        Читает ключи контекста через `.get(...)` и безопасно игнорирует
        отсутствующие: `slot_name`/`category`, `max_class`. При заданном
        `max_class` список классов в комбобоксе ограничивается максимумом
        слота (ограничение размера НЕ дублируется в критериях — помещаемость
        проверяет движок через `slot_context` + `module_slot_fit`).
        """
        self._slot_context = context if isinstance(context, dict) else None
        self._ship_label = str(ship_label or "")
        if self._slot_context is None:
            self.ctx_label.setText("Свободный поиск модулей без привязки к слоту.")
            self._fill_cls_combo(None)
        else:
            slot = (self._slot_context.get("slot_name")
                    or self._slot_context.get("category") or "?")
            max_cls = self._slot_context.get("max_class")
            if isinstance(max_cls, int) and 1 <= max_cls <= 8:
                self._fill_cls_combo(max_cls)
                mc_text = f", макс. размер: {max_cls}"
            else:
                self._fill_cls_combo(None)
                mc_text = ""
            ship = f", корабль: {self._ship_label}" if self._ship_label else ""
            self.ctx_label.setText(f"Контекст: слот {slot}{ship}{mc_text}.")
        self._update_button_states()

    def set_installed_symbols(self, symbols) -> None:
        """Сохраняет символы установленных модулей игрока (для галочки
        «Скрыть уже установленные»; галочка по умолчанию выключена)."""
        self._installed_symbols = [str(s) for s in (symbols or []) if s]

    def set_anchor_options(self, system_names, current_anchor: str = "",
                           anchor_xyz=None) -> None:
        """Заполняет редактируемый комбобокс якоря; `anchor_xyz` — последние
        координаты якоря (в `criteria["anchor_xyz"]`, иначе None — координаты
        и ошибки неизвестного якоря считает движок)."""
        names = [str(n) for n in (system_names or []) if str(n).strip()]
        cur = str(current_anchor or "").strip()
        if cur and cur not in names:
            names.append(cur)
        self.anchor_combo.blockSignals(True)
        self.anchor_combo.clear()
        if names:
            self.anchor_combo.addItems(names)
        if cur:
            self.anchor_combo.setCurrentText(cur)
        elif names:
            self.anchor_combo.setCurrentIndex(0)
        self.anchor_combo.blockSignals(False)
        if anchor_xyz is not None:
            self._anchor_xyz = anchor_xyz
            self._anchor_xyz_name = cur or (names[0] if names else "")
        else:
            self._anchor_xyz = None
            self._anchor_xyz_name = None

    def get_anchor(self):
        """Текущий якорь: (имя строкой, координаты anchor_xyz | None)."""
        return self.anchor_combo.currentText().strip(), self._anchor_xyz

    def _on_anchor_text(self, text) -> None:
        t = str(text or "").strip()
        if self._anchor_xyz is None:
            return
        known = str(self._anchor_xyz_name or "").strip().lower()
        if known and t.lower() != known:
            self._anchor_xyz = None
            self._anchor_xyz_name = t or None

    def set_ship_pad(self, ship_pad_value) -> None:
        """Главное окно передаёт тип площадки корабля (например 'Large');
        галочка «Площадка подходит кораблю» включается и по умолчанию
        остаётся активной, значение уходит в criteria['ship_pad']."""
        self._ship_pad = str(ship_pad_value) if ship_pad_value else None
        self.chk_pad.setEnabled(self._ship_pad is not None)
        if self._ship_pad is not None:
            self.chk_pad.setChecked(True)
        else:
            self.chk_pad.setChecked(False)

    def _fill_cls_combo(self, max_cls) -> None:
        cur = self.cls_combo.currentData()
        self.cls_combo.blockSignals(True)
        self.cls_combo.clear()
        self.cls_combo.addItem("любой", None)
        limit = max_cls if isinstance(max_cls, int) and 1 <= max_cls <= 8 else 8
        for c in CLS_VALUES:
            if c <= limit:
                self.cls_combo.addItem(str(c), c)
        idx = self.cls_combo.findData(cur)
        self.cls_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.cls_combo.blockSignals(False)

    # --------------------------------------------------------- критерии
    def _selected_damage_types(self) -> set:
        return {letter for letter, chk in self.damage_checks.items() if chk.isChecked()}

    def collect_criteria(self) -> dict:
        """Словарь критериев: ключи минус служебный 'online' — валидные
        именованные аргументы `equipment_engine.filter_availability_rows`."""
        name = self.name_edit.text().strip()
        ctx = self._slot_context
        return {
            "kind": "module",
            "name": name or None,
            "any_variant": self.chk_any_variant.isChecked(),
            "cls": self.cls_combo.currentData(),
            "rating": self.rating_combo.currentData(),
            "weapon_mount": self.mount_combo.currentData(),
            "required_damage_types": self._selected_damage_types(),
            "anchor_name": self.anchor_combo.currentText().strip(),
            "anchor_xyz": self._anchor_xyz,
            "radius_ly": float(self.radius_spin.value()),
            "only_system": self.chk_only_system.isChecked(),
            "max_ls": None if self.chk_no_ls.isChecked() else self.ls_spin.value(),
            "max_jumps": None if self.chk_no_jumps.isChecked() else self.jumps_spin.value(),
            "ship_pad": self._ship_pad if (self._ship_pad is not None
                                           and self.chk_pad.isChecked()) else None,
            "slot_context": ctx,
            "ship_id_for_slot": ctx.get("ship_id") if isinstance(ctx, dict) else None,
            "max_price_cr": None if self.chk_no_price.isChecked() else self.price_spin.value(),
            "max_merc_coins": (self.merc_spin.value() if self.chk_merc_cap.isChecked()
                               else None),
            "only_cr": self.chk_only_cr.isChecked(),
            "max_age_hours": self.age_combo.currentData(),
            "exclude_ls_unknown": not self.chk_keep_ls_unknown.isChecked(),
            "installed_symbols": (list(self._installed_symbols)
                                  if (self.chk_hide_installed.isChecked()
                                      and self._installed_symbols) else None),
            "online": False,
        }

    def set_status(self, text: str, warning: bool = False) -> None:
        """Строка статуса виджета (ГЧ пишет сюда отказы онлайн-проверки
        и ошибки без модальных окон)."""
        self.status_label.setText(str(text or ""))
        self.status_label.setStyleSheet("color: #b3261e;" if warning else "")

    # ------------------------------------------------------- результаты
    def set_results(self, items, meta) -> None:
        """Отображает позиции и meta, переданные главным окном (0 сети, 0 БД)."""
        self._rows = list(items or [])
        self.table.blockSignals(True)
        self.table.setRowCount(len(self._rows))
        for r, item in enumerate(self._rows):
            item = item if isinstance(item, dict) else {}
            first = QTableWidgetItem(self._module_text(item))
            first.setData(Qt.UserRole, item)
            self.table.setItem(r, 0, first)
            self.table.setItem(r, 1, QTableWidgetItem(self._mount_text(item)))
            self.table.setItem(r, 2, QTableWidgetItem(self._station_text(item)))
            self.table.setItem(r, 3, QTableWidgetItem(self._price_text(item)))
            self.table.setItem(r, 4, QTableWidgetItem(self._pad_slot_text(item)))
            self.table.setItem(r, 5, QTableWidgetItem(self._age_text(item)))
            self.table.setItem(r, 6, QTableWidgetItem(self._marks_text(item)))
        self.table.clearSelection()
        self.table.blockSignals(False)
        self._refresh_meta(meta)
        self._update_button_states()

    @staticmethod
    def _module_text(item: dict) -> str:
        base = (item.get("label") or item.get("item_label")
                or item.get("name") or item.get("symbol") or "—")
        cls, rating = item.get("cls"), item.get("rating")
        if cls is not None or rating:
            return f"{base} [{cls or '?'}{rating or ''}]"
        return str(base)

    @staticmethod
    def _mount_text(item: dict) -> str:
        return str(item.get("mount_label_ru") or "—")

    @staticmethod
    def _station_text(item: dict) -> str:
        st = str(item.get("station_name") or "").strip() or "—"
        sy = str(item.get("system_name") or "").strip() or "—"
        return f"{st} / {sy}"

    @staticmethod
    def _price_text(item: dict) -> str:
        if item.get("price_kind") == "merc_coins":
            mc = item.get("merc_coins_price")
            if mc is None:
                return "Merc Coins (цена не указана)"
            try:
                n = int(round(float(mc)))
            except (TypeError, ValueError):
                return "Merc Coins (цена не указана)"
            return f"{n:,}".replace(",", " ") + " Merc Coins"
        price = item.get("price")
        if price is None:
            price = item.get("station_price")
        return _fmt_int_cr(price)

    @staticmethod
    def _pad_slot_text(item: dict) -> str:
        parts = []
        pad = item.get("max_pad")
        parts.append(f"Площадка: {pad}" if pad else "Площадка: —")
        sf = item.get("slot_fit")
        if isinstance(sf, dict):
            if sf.get("fits"):
                parts.append("В слот: подходит")
            elif sf.get("fits") is False:
                reason = str(sf.get("reason_ru") or "").strip()
                parts.append(f"В слот: не подходит ({reason})" if reason
                             else "В слот: не подходит")
        return "; ".join(parts)

    @staticmethod
    def _age_text(item: dict) -> str:
        age = str(item.get("age_text") or "").strip() or "—"
        if item.get("stale"):
            age += " (устарело)"
        return age

    @staticmethod
    def _marks_text(item: dict) -> str:
        parts = []
        marks = item.get("rarity_marks") or []
        if marks:
            parts.append(", ".join(str(m) for m in marks))
        if item.get("ls_unknown"):
            parts.append("дистанция от звезды неизвестна")
        return "; ".join(parts) or "—"

    def _refresh_meta(self, meta) -> None:
        meta = meta if isinstance(meta, dict) else {}
        err = str(meta.get("error") or "").strip()
        if err:
            self.stats_label.setText(
                f"Отбор и отсев: {err}. Совет: укажите «только система "
                "якоря» или синхронизируйте регион.")
            return
        parts = [f"Показано позиций: {len(self._rows)}."]
        stats = meta.get("stats") or {}
        labels = []
        for key, label in STATS_LABELS:
            try:
                n = int(stats.get(key, 0))
            except (TypeError, ValueError):
                continue
            if n > 0:
                labels.append(f"{label} — {n}")
        if labels:
            parts.append("Отфильтровано по условиям: " + "; ".join(labels) + ".")
        if not self._rows:
            # m2-UX (2027-01-02): пустой результат — причины различаются
            # честно. Любой засчитанный отсев (включая scope/no_coords/
            # bulkhead) => причина в фильтрах/охвате, пояснение про кэш НЕ
            # добавляется. Все счётчики нулевые => вероятно, источник (кэш
            # наличия) пуст — формулировка по образцу главной вкладки.
            excluded_any = False
            for v in (stats.values() if isinstance(stats, dict) else []):
                try:
                    if int(v) > 0:
                        excluded_any = True
                        break
                except (TypeError, ValueError):
                    continue
            if not excluded_any:
                if str(self.name_edit.text() or "").strip():
                    # фильтр по названию движком не считается в счётчики —
                    # обе причины называем честно, без выдумки «кэш пуст».
                    parts.append(
                        "Ни один счётчик отсева не сработал: возможно, фильтр "
                        "по названию слишком узок, либо в кэше наличия нет "
                        "данных — синхронизируйте наличие («Обновить наличие "
                        "онлайн») и повторите поиск.")
                else:
                    parts.append(NO_CACHE_HINT)
        for w in (meta.get("warnings") or []):
            parts.append(f"Предупреждение: {w}")
        self.stats_label.setText(" ".join(parts))

    # --------------------------------------------------------- действия
    def selected_item(self):
        """Словарь выбранной строки результата (из UserRole) или None."""
        row = self.table.currentRow()
        if row < 0 or row >= len(self._rows):
            return None
        return self._rows[row]

    def _emit_search(self, online: bool) -> None:
        criteria = self.collect_criteria()
        criteria["online"] = bool(online)
        if online:
            self.online_search_requested.emit(criteria)
        else:
            self.search_requested.emit(criteria)

    def _emit_pick(self) -> None:
        item = self.selected_item()
        if item is None or self._slot_context is None:
            return
        self.module_pick_for_slot.emit(
            {"module_item": item, "slot_context": self._slot_context})

    def _emit_shopping(self) -> None:
        item = self.selected_item()
        if item is None:
            return
        self.add_to_shopping_requested.emit([item])

    def _update_button_states(self) -> None:
        sel = self.selected_item()
        self.btn_shopping.setEnabled(sel is not None)
        if sel is None or self._slot_context is None:
            self.btn_pick.setEnabled(False)
            return
        sf = sel.get("slot_fit")
        if isinstance(sf, dict) and sf.get("fits") is False:
            self.btn_pick.setEnabled(False)
            return
        self.btn_pick.setEnabled(True)


def create_module_finder_dialog(parent=None, slot_context=None, ship_label: str = ""):
    """Фабрика QDialog «Найти модуль для слота…» — БЕЗ вызова `.exec()`.

    Возвращает настроенный объект QDialog (layout, заголовок, адаптивные
    размеры); тесты могут вызывать `dlg = create_module_finder_dialog()`,
    `dlg.resize(1100, 700)`, `dlg.show()` (offscreen) и `dlg.close()`.
    Вызов `dlg.exec()` в тестах ЗАПРЕЩЁН (DOD заказа W3-J4).
    """
    dlg = QDialog(parent)
    dlg.setWindowTitle("Найти модуль для слота…")
    widget = ModuleFinderWidget(dlg)
    layout = QVBoxLayout(dlg)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(widget)
    dlg.resize(1100, 700)
    widget.apply_slot_context(slot_context, ship_label=ship_label)
    return dlg