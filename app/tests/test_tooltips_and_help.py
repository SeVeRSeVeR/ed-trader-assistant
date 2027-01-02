"""app/tests/test_tooltips_and_help.py — этап 08, волна 2 (EXEC-08-W).

Binding-спецификация: instructions/2026-12-29/reports/08-ux-current-consensus.md
(CONSENSUS_REACHED). Покрытие — §6 вердикта (части, отнесённые к волне 2)
и тесты UXP-1/UXP-2/UXP-3/N-пунктов §4/§7:

  (a) обход виджетов с тултипом + ячеек таблиц ПОСЛЕ тестового наполнения
      (фикстурные офферы с длинными станциями/путями): нет тултипов с
      неразрывным токеном > 41 симв. и строкой > 85 симв. (§2, §6a);
  (c) сохранность чисел: тултипы 452/453 после UXP-8 (числа/условия),
      дословные сокращения 371/398/359, потолок тела ≤ 450 у виджетов;
      (b) нормализация/идемпотентность — unit-часть в test_tooltip_utils.py
      (волна 1, 13 тестов); здесь — только живые следствия;
  (d) жаргон по согласованному паттерну: дампы тултипов (виджеты+ячейки) и
      тем «Помощи»; исключение — trip_history_btn (§1 п.13);
  (e) сверка цитат трёхчастная: тема №4 «Ly»/без «Distance»; живые
      подписи окна; regex-скан цитат «…» в контексте UI-слов;
  (f) целостность _HELP_SECTIONS: 36 тем, каждая ровно в одной секции;
  (g) тултипы 8 вкладок + 4 fit-подвкладок: непустые, ≤ 80 симв.;
  (h) три muted-метки «Настроек» содержат «СРАЗУ»/«сразу» (UXP-3);
  (i) ключевые названия кнопок/колонок «Помощи» совпадают с text()/заголовками.

Правки регрессов §3.3 (test_economy_age_consistency.py:277,
test_age_hidden_and_unknown.py:230,238,247) — в самих файлах (сравнение
после снятия нормализации); здесь они НЕ дублируются.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_tooltips_and_help.py
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_tips_help_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0

# Стандарт §2 вердикта 08 (binding-числа).
MAX_LINE = 85          # максимальная длина строки до переноса
MAX_TOKEN = 41         # 40 + 1: «нет тултипов с неразрывным токеном > 41» (§6a)
MAX_BODY = 450         # жёсткий потолок тела подсказки виджета
MAX_TAB_TIP = 80       # тултипы вкладок (N-10/§6g)
HELP_TAIL = "Подробнее — вкладка «Помощь»."   # хвост N-13 (без номеров тем)


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _make_win():
    from PySide6.QtWidgets import QApplication
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    app = QApplication.instance() or QApplication([])
    s = default_settings()
    s.player_system = "HIP 97950"
    s.close_to_tray = False
    win = MainWindow(FakeDataLayer(), s, None)
    win.show()
    app.processEvents()
    # Дренаж стартового поиска: showEvent запускает run_search (воркер в
    # QThreadPool); его _on_search_finished перезаполняет results_table во
    # время processEvents — ждём завершения ДО тестового наполнения.
    deadline = time.time() + 5.0
    while getattr(win, "_search_running", False) and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    return win, app


def _iso(hours_ago: float) -> str:
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc)
            - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------- geometry helpers (§2/§6a)

def _flat(text: str) -> str:
    """Текст после снятия нормализации (обратимость §3.1): без ZWSP/переносов."""
    return text.replace("\u200b", "").replace("\n", "")


def _tokens(text: str):
    """Неразрывные токены: фрагменты между пробелами и ZWSP."""
    return [p for p in re.split(r"[\s\u200b]+", text) if p]


def _lines(text: str):
    """Строки тултипа: по \\n и по явным <br>-разделителям (§2: HTML-структура)."""
    out = []
    for line in text.split("\n"):
        out.extend(line.split("<br>"))
    return out


def _geometry_problems(name: str, text: str):
    """Список нарушений §2 для одного тултипа (пусто — ок)."""
    problems = []
    for tok in _tokens(text):
        if len(tok) > MAX_TOKEN:
            problems.append("%s: токен %d симв. > %d: %r"
                            % (name, len(tok), MAX_TOKEN, tok[:60]))
    for line in _lines(text):
        if len(line) > MAX_LINE:
            problems.append("%s: строка %d симв. > %d: %r"
                            % (name, len(line), MAX_LINE, line[:60]))
    return problems


def _check_tooltip_geometry(name: str, text: str, problems: list):
    problems.extend(_geometry_problems(name, text))


def _iter_table_cells(win, problems):
    """Ячейки + заголовки ВСЕХ таблиц окна (fill при инициализации/тесте)."""
    from app.window import MainWindow  # noqa: F401 — только для ясности
    names = ("results_table", "region_table", "chain_table", "sync_table",
             "mining_table", "eq_table", "ft_table", "ft_plan_table",
             "ft_guide_table", "ft_eng_table")
    for tname in names:
        tbl = getattr(win, tname, None)
        if tbl is None or tbl.rowCount() == 0:
            continue
        hdr = tbl.horizontalHeader()
        for c in range(hdr.count()):
            item = tbl.horizontalHeaderItem(c)
            if item is not None and item.toolTip():
                _check_tooltip_geometry("%s.hdr[%d]" % (tname, c),
                                        item.toolTip(), problems)
        for r in range(tbl.rowCount()):
            for c in range(tbl.columnCount()):
                item = tbl.item(r, c)
                if item is not None and item.toolTip():
                    _check_tooltip_geometry("%s[%d,%d]" % (tname, r, c),
                                            item.toolTip(), problems)


def _iter_widget_tooltips(win, problems):
    from PySide6.QtWidgets import QWidget
    for w in win.findChildren(QWidget):
        tip = w.toolTip()
        if tip:
            _check_tooltip_geometry(w.__class__.__name__, tip, problems)


# --------------------------------------------- фикстуры длинных станций/путей

_LONG_TOKEN = "HyperspaceMegashipTradingPlatformNetworks"   # 41 симв., без разделителей
_HYPHEN_NAME = "Abraham-Lincoln-International-Hub-Station-2026"  # 47, дефисы


class _LongV1Offer:
    """Duck-typed оффер v1 с ДЛИНННЫМИ станциями и товаром (§6a)."""

    def __init__(self):
        self.buy_station_name = _HYPHEN_NAME
        self.sell_station_name = "%s Depot" % _LONG_TOKEN
        self.commodity_name = "Deep-Space-Mining-Laser-Rig-Platform-Assembly"
        self.symbol = "gold"
        self.category = "Metals"
        self.contraband = ""
        self.unit_margin_cr = 1000
        self.margin_pct = 10.0
        self.volume_t = 2
        self.profit_cr = 2000
        self.hops = 0
        self.distance_ly = 1.0
        self.time_min = 5.0
        self.cr_per_h = 12000.0
        self.data_age_h = 1.0
        self.age_flag = "fresh"


class _LongRegionOffer:
    """Duck-typed оффер региона с ДЛИННЫМИ системами/станциями (§6a)."""

    commodity_name = "Deep-Space-Mining-Laser-Rig-Platform-Assembly"
    symbol = "gold"
    category = "Metals"
    contraband = ""
    buy_system_name = "Col 285 Sector %s b19-4" % _LONG_TOKEN
    buy_station_name = _HYPHEN_NAME
    sell_system_name = "HIP %s 97950" % _LONG_TOKEN
    sell_station_name = "%s Trading Terminal №12" % _LONG_TOKEN
    margin_pct = 300.0
    unit_margin_cr = 3000.0
    volume_t = 2
    profit_cr = 6000
    hops = 1
    distance_ly = 12.0
    time_min = 25.0
    cr_per_h = 72000.0
    data_age_h = 1.0
    age_flag = "fresh"


def _populate_fixtures(win):
    """Тестовое наполнение офферами с длинными станциями/путями (§6a)."""
    from app.window import _RegionRow
    win._offers = [_LongV1Offer()]
    win._populate_results(win._offers)
    row = _RegionRow(_LongRegionOffer(), 1000, 4000)
    win._region_offers = [row]
    win._populate_region_results([row])


# ---------------------------------------------------------------- §6 (a)


def test_widget_and_cell_sweep():
    """§6 (a): обход ВСЕХ виджетов с тултипом + ячеек всех таблиц после
    тестового наполнения фикстурными офферами с длинными станциями/путями —
    нет неразрывных токенов > 41 симв. и строк > 85 симв."""
    from PySide6.QtWidgets import QWidget  # noqa: F401
    win, app = _make_win()
    try:
        # Самопроверка контроллера: заведомо плохой тултип ловится.
        bad = _geometry_problems(
            "selftest", "Словобезпробелов" * 5 + " " + "a" * 50
            + "\n" + "x" * 90)
        check(bad, "самопроверка: плохой тултип детектируется")
        _populate_fixtures(win)
        app.processEvents()
        problems = []
        _iter_widget_tooltips(win, problems)
        _iter_table_cells(win, problems)
        check(not problems, "тултипы §2 (токен ≤41/строка ≤85): %s"
              % "; ".join(problems[:6]))
        # Наполнение действительно состоялось (иначе свип пустой).
        check(win.results_table.rowCount() >= 1, "v1-таблица наполнена")
        check(win.region_table.rowCount() >= 1, "регион-таблица наполнена")
        # Длиннаяfixtures-маршрутная строка дошла до ячеек.
        route_tip = _flat(win.results_table.item(0, 0).toolTip())
        check(_HYPHEN_NAME in route_tip, "длинная станция в тултипе маршрута")
    finally:
        win.close()


# ------------------------------------------------- §6 (c) + UXP-8: длины/числа

_VERDICT_FT_GUIDE = (
    "Как читать пометки корабля: «Вики» — корабль рекомендован в списках "
    "профиля вики (Miner/Trader/Explorer/Combat, проверено 27.12.2026). "
    "«Гайд» — назван в гайде проекта. «Вики + гайд» — назван в обоих; это "
    "НЕ независимое подтверждение: гайд проекта составлен с опорой на ту же "
    "вики. Цены и вместимость — из локального каталога; слоты проверяет "
    "наш расчёт, а не список вики.")
_VERDICT_MINING_RES = (
    "«Место добычи ресурсов [низк./сред./…]» — это RES: скопления "
    "астероидов в космосе, которые находит сканер FSS, а НЕ планетарные "
    "кольца. В базе Spansh таких колец нет, но они есть в вашем игровом "
    "журнале. Включите — и такие точки из систем в радиусе будут добавлены "
    "в таблицу с расчётом сбыта по локальным ценам. Точный состав "
    "астероидов точка в журнале не хранит — в деталях об этом "
    "предупреждение.")
_VERDICT_ECON_FROM_POS = (
    "Синхронизировать цены и станции вокруг ВАШЕГО текущего положения "
    "(система — из журнала игры, иначе из поля системы-якоря). Радиус и "
    "режим «Только система якоря» — из полей этого блока выше. Свежие "
    "системы переиспользуются из общего склада. После синка локальная база "
    "пересобирается автоматически — данные доступны в обоих режимах поиска. "
    "Дамп Sol не качается.")


def test_tooltip_lengths_and_numbers():
    """§6 (c) + UXP-8: потолок тела ≤450 у виджетов; дословные сокращения
    371/398/359; сохранность чисел/условий тултипов 452/453."""
    from PySide6.QtWidgets import QWidget
    win, app = _make_win()
    try:
        _populate_fixtures(win)
        app.processEvents()
        over = []
        for w in win.findChildren(QWidget):
            tip = w.toolTip()
            if tip and len(_flat(tip)) > MAX_BODY:
                over.append((w.__class__.__name__, len(_flat(tip))))
        check(not over, "тело тултипов виджетов ≤ %d: %s" % (MAX_BODY, over[:6]))
        # UXP-8: дословные сокращения трёх крупнейших.
        check(_flat(win.ft_guide_label.toolTip()) == _VERDICT_FT_GUIDE,
              "ft_guide_label дословно 371")
        check(_flat(win.mining_include_res_chk.toolTip()) == _VERDICT_MINING_RES,
              "mining_include_res_chk дословно 398")
        check(_flat(win.econ_from_pos_btn.toolTip())
              == _VERDICT_ECON_FROM_POS, "econ_from_pos_btn дословно 359")
        # 452/453: снят 1 оценочный оборот, числа/условия сохранены.
        am = _flat(win.area_mode_combo.toolTip())
        check(len(am) <= MAX_BODY and "классический" not in am,
              "area_mode_combo: оценочный оборот снят, длина ≤450")
        for frag in ("Покупка в системе-якоре", "Макс. прыжков до цели",
                     "купил в A → продал в B", "hops"):
            check(frag in am, "area_mode_combo: условие сохранено %r" % frag)
        ms = _flat(win.mining_only_system_chk.toolTip())
        check(len(ms) <= MAX_BODY and "Честное предупреждение" not in ms,
              "mining_only_system_chk: оценочный оборот снят, длина ≤450")
        for frag in ("СТРОГО внутри системы", "Радиус колец",
                     "Система рынка сбыта", "Spansh"):
            check(frag in ms, "mining_only_system_chk: условие сохранено %r"
                  % frag)
        # Числа: в двух пограничных тултипах цифр не было до и нет после —
        # фиксация «числа сохранены» (пустое множество равно пустому).
        check(re.findall(r"\d+", am) == [], "area_mode_combo: цифр нет (как до)")
        check(re.findall(r"\d+", ms) == [], "mining_only_system_chk: цифр нет")
    finally:
        win.close()


# ------------------------------------------------------------ §6 (d): жаргон

_JARGON_PATS = (
    ("py-path", re.compile(r"[\w/\\]+\.py\b")),
    ("snake3", re.compile(r"\b[a-z]+_[a-z]+_[a-z]+\b")),
    ("вердикт", re.compile("вердикт", re.I)),
    ("GAP", re.compile(r"\bGAP-\d")),
    ("арбитраж", re.compile("арбитраж", re.I)),
    ("v1:", re.compile(r"\bv1:")),
)


def _trip_history_excluded(widget) -> bool:
    """§1 п.13: trip_history_btn — ОСОЗНАННОЕ ИСКЛЮЧЕНИЕ (имена полей
    журнала — ориентир для пользователя, который настраивает путь к журналу)."""
    text = widget.text() if hasattr(widget, "text") else ""
    return "История рейсов из журнала" in text


def test_jargon_scan():
    """§6 (d): скан дампа тултипов (виджеты+ячейки) и тем «Помощи»
    расширенными паттернами = 0, кроме trip_history_btn (§1 п.13).
    КОММЕНТАРИИ кода не сканируются (тест читает только живые строки UI).
    Граница тем: .py-пути/snake_case-имена данных в ТЕЛАХ тем — легитимные
    ссылки на источники данных (объём правок тем ограничен §5 п.6 вердикта:
    UXP-5 п.4/6/7 + добавления §5 п.3) — по темам сканируются только
    внутренние коды вердиктов («вердикт»/«GAP»/«арбитраж»)."""
    from PySide6.QtWidgets import QWidget, QPushButton
    win, app = _make_win()
    try:
        _populate_fixtures(win)
        app.processEvents()
        hits = []
        widgets = [w for w in win.findChildren(QWidget) if w.toolTip()]
        for w in widgets:
            if isinstance(w, QPushButton) and _trip_history_excluded(w):
                continue
            flat = _flat(w.toolTip())
            for name, pat in _JARGON_PATS:
                if pat.search(flat):
                    hits.append("%s/%s: %r" % (w.__class__.__name__, name,
                                               flat[:80]))
        names = ("results_table", "region_table", "chain_table", "sync_table",
                 "mining_table", "eq_table", "ft_table", "ft_plan_table",
                 "ft_guide_table", "ft_eng_table")
        for tname in names:
            tbl = getattr(win, tname, None)
            if tbl is None:
                continue
            for r in range(tbl.rowCount()):
                for c in range(tbl.columnCount()):
                    item = tbl.item(r, c)
                    if item is None or not item.toolTip():
                        continue
                    flat = _flat(item.toolTip())
                    for name, pat in _JARGON_PATS:
                        if pat.search(flat):
                            hits.append("%s[%d,%d]/%s: %r"
                                        % (tname, r, c, name, flat[:80]))
        check(not hits, "жаргон тултипов = 0: %s" % "; ".join(hits[:6]))
        # Темы «Помощи»: внутренние коды вердиктов.
        topic_hits = []
        for title, body in win._help_topics:
            for pat_name in ("вердикт", "GAP", "арбитраж"):
                pat = dict(_JARGON_PATS)[pat_name]
                if pat.search(title) or pat.search(body):
                    topic_hits.append(title[:40])
        check(not topic_hits, "жаргон тем «Помощи» = 0: %s" % topic_hits[:6])
    finally:
        win.close()


# ------------------------------------------------- §6 (e): сверка цитат

_QO, _QC = "\u00ab", "\u00bb"
_QD, _QE = "\u201c", "\u201d"
_CTX_PAT = re.compile(
    "(кнопк[аиу]\\s*|вкладк[аиу]\\s*|пункт[аы]?\\s*(?:меню\\s*трея\\s*|трея\\s*)?"
    "|галочк[аиу]\\s*|чекбокс\\s*|переключател[аьyu]\\s*|групп[ауы]\\s*"
    "|блок[ау]\\s*|подвкладк[аиу]\\s*|комбо\\s*|колонк[аиу]\\s*|поле\\s*)"
    "[" + _QO + _QD + "][^" + _QO + _QC + _QD + _QE + "\\n]{2,80}["
    + _QC + _QE + "]")

# Явный белый список (≤10 записей, каждая — с обоснованием «почему не имя
# UI»): цитаты тем «Помощи», которые НЕ являются дословными подписями
# виджетов. Пополнять только с обоснованием (§6e п.3).
_QUOTE_WHITELIST = {
    # Обоснование: чекбокс диалога ChainDialog («Продолжать с лучшим
    # доступным при обрыве», форма в ChainDialog.__init__) — диалог
    # создаётся ПО ТРЕБОВАНИЮ и на момент инициализации окна не является
    # дочерним виджетом MainWindow; сбор findChildren его не видит.
    "Продолжать с лучшим доступным при обрыве",
    # Обоснование: кнопка диалога деталей места добычи («Продать найденный
    # минерал», window.py:_open_mining_details) — диалог создаётся ПО
    # ТРЕБОВАНИЮ, на момент инициализации окна не существует.
    "Продать найденный минерал",
    # Обоснование: динамический ярлык группы строк кораблей
    # («Вне списков (по слотам)», app/ship_guide.py source_label) —
    # значение рантайма сводки кораблей, НЕ подпись виджета окна.
    "Вне списков (по слотам)",
    # Обоснование: чекбокс «Цены из EDDN (commodity-архив)» в диалоге
    # модулей синхронизации (window.py:SyncDialog, задача N7) — диалог
    # создаётся ПО ТРЕБОВАНИЮ (app/tray.py:_open_sync_dialog) и на момент
    # инициализации окна не является дочерним виджетом MainWindow.
    "Цены из EDDN (commodity-архив)",
    # Обоснование: чекбокс «Учитывать издержки топлива» в «Плане сессии»
    # (window.py:SessionPlanDialog, E3-B 2027-01-02) — диалог создаётся ПО
    # ТРЕБОВАНИЮ и на момент инициализации окна не является дочерним
    # виджетом MainWindow; цитата приходит из темы «Что нового»
    # (RELEASE_NOTES 1.7.2), подпись сверена дословно с fuel_cost_chk.
    "Учитывать издержки топлива",
}


def _collect_live_labels(win) -> set:
    """Живые подписи окна (§6e п.2): вкладки, кнопки, чекбоксы/радио,
    метки-подписи полей, RESULT_COLUMNS, заголовки sync/region-таблиц,
    пункты ключевых комбо, пункты меню трея, заголовки трекера."""
    from PySide6.QtWidgets import (QPushButton, QCheckBox, QRadioButton,
                                   QLabel, QGroupBox)
    from app.window import RESULT_COLUMNS
    labels = set()
    for i in range(win.tabs.count()):
        labels.add(win.tabs.tabText(i))
    for gb in win.findChildren(QGroupBox):
        labels.add(gb.title().strip())
    ft_sub = getattr(win, "ft_subtabs", None)
    if ft_sub is not None:
        for i in range(ft_sub.count()):
            labels.add(ft_sub.tabText(i).strip())
    for b in win.findChildren(QPushButton):
        labels.add(b.text().strip())
    for c in win.findChildren(QCheckBox):
        labels.add(c.text().strip())
    for r in win.findChildren(QRadioButton):
        labels.add(r.text().strip())
    for lb in win.findChildren(QLabel):
        labels.add(lb.text().strip())
    labels.update(RESULT_COLUMNS)
    for tname in ("sync_table", "region_table", "chain_table",
                  "mining_table", "eq_table", "ft_table", "ft_plan_table",
                  "ft_guide_table", "ft_eng_table"):
        tbl = getattr(win, tname, None)
        if tbl is None:
            continue
        hdr = tbl.horizontalHeader()
        for i in range(hdr.count()):
            item = tbl.horizontalHeaderItem(i)
            if item is not None:
                labels.add(item.text().strip())
    for cname in ("area_mode_combo", "mode_combo", "set_economy_combo",
                  "set_region_auto_sync_combo", "eq_kind_combo",
                  "set_quick_ttl_combo", "ft_preset_combo",
                  "buy_point_combo", "mining_sell_scope_combo",
                  "station_combo"):
        combo = getattr(win, cname, None)
        if combo is None:
            continue
        for i in range(combo.count()):
            labels.add(combo.itemText(i).strip())
    # Пункты меню трея (TrayController.menu.actions()).
    try:
        from app.tray import TrayController
        from app.settings import default_settings
        tc = TrayController.__new__(TrayController)
        tc._window = win
        tc._settings = default_settings()
        tc._sync_running = False
        tc._bridge = None
        from PySide6.QtWidgets import QMenu
        tc.menu = QMenu()
        tc._rebuild_menu()
        for a in tc.menu.actions():
            labels.add(a.text().strip())
        # Пункт оверлея checkable: подпись зависит от состояния (меню
        # перестраивается по aboutToShow) — собираем ОБЕ живые подписи.
        if "Показать оверлей" in labels:
            labels.add("Скрыть оверлей")
        if "Скрыть оверлей" in labels:
            labels.add("Показать оверлей")
        tc.menu.deleteLater()
    except Exception:  # noqa: BLE001 — трей может быть недоступен в offscreen
        pass
    # Динамический заголовок пункта трекера («Взять маршрут в работу»).
    try:
        labels.add(win._tracker_menu_title().strip())
    except Exception:  # noqa: BLE001
        pass
    return {l for l in labels if l}


def _label_found(q: str, labels: set) -> bool:
    qn = q.strip().rstrip(".…,;:")
    if not qn:
        return True
    for l in labels:
        if qn == l or qn in l:
            return True
        if len(l) >= 4 and l in qn:
            return True
    if len(qn) >= 8:
        head = qn[:12]
        return any(head in l for l in labels)
    return False


def test_help_quote_crosscheck():
    """§6 (e) трёхчастная сверка цитат: (1) тема №4 «Дистанция, ly» и НЕ
    «Distance»/«Ly»;
    (2) живые подписи окна; (3) regex-скан цитат «…» в темах в контексте
    UI-слов — каждая цитата присутствует в множестве подписей ИЛИ в явном
    белом списке ≤ 10 записей с обоснованием."""
    win, app = _make_win()
    try:
        # (1) Тема №4.
        title4, body4 = win._help_topics[3]
        check(title4.startswith("4."), "тема №4: %r" % title4[:40])
        check("«Дистанция, ly»" in body4,
              "тема №4 цитирует колонку «Дистанция, ly» (REGION_COLUMNS)")
        check("«Ly»" not in body4,
              "тема №4 НЕ цитирует «Ly» (колонка v1, не таблица охватов)")
        check("Distance" not in body4, "тема №4 НЕ содержит «Distance»")
        # (2)+(3) цитаты против живых подписей.
        labels = _collect_live_labels(win)
        check(len(labels) >= 100, "живых подписей собрано: %d" % len(labels))
        full = "\n".join(t + "\n" + b for t, b in win._help_topics)
        broken = []
        quoted = 0
        for m in _CTX_PAT.finditer(full):
            seg = m.group(0)
            opens = [p for p in (seg.find(_QO), seg.find(_QD)) if p >= 0]
            if not opens:
                continue
            q = seg[min(opens) + 1:].rstrip(_QC + _QE).strip()
            if not q or q.startswith("http"):
                continue
            quoted += 1
            if _label_found(q, labels):
                continue
            # Белый список: точное вхождение ИЛИ подстрочное (темы цитируют
            # beginnings подписей со строчной буквы — регистр не равен).
            qn_low = q.strip().rstrip(".…,;:").lower()
            if any(qn_low in w.lower() or w.lower() in qn_low
                   for w in _QUOTE_WHITELIST):
                continue
            broken.append(q)
        check(quoted >= 40, "цитат в контексте UI-слов собрано: %d" % quoted)
        check(not broken, "битых цитат = 0: %s" % broken[:10])
        check(len(_QUOTE_WHITELIST) <= 10, "белый список ≤ 10 записей")
    finally:
        win.close()


def test_topic8_checkbox_quote_verbatim():
    """FIX-09-2 (ревью night29-09): цитата темы №8 ДОСЛОВНО равна реальной
    подписи чекбокса continue_best_check (ChainDialog). Диалог создаётся ПО
    ТРЕБОВАНИЮ — findChildren(MainWindow) его не видит (обоснование белой
    записи в _QUOTE_WHITELIST), поэтому подпись берётся из офлайн-ИНСТАНСА
    диалога. Сравнение дословное (регистрозависимое): после FIX-09-2 цитата
    повторяет подпись точно; регистронезависимая ветка белого списка в
    test_help_quote_crosscheck сохранена без изменений (не ослабляется)."""
    win, app = _make_win()
    try:
        from app.window import ChainDialog
        dlg = ChainDialog(None, "HIP 97950", "Dreher Dock", 15.0, 30.0,
                          "Type-8 (Large)", "1 000 000 000 cr")
        try:
            real = dlg.continue_best_check.text().strip()
        finally:
            dlg.deleteLater()
        check(bool(real), "подпись чекбокса continue_best_check непустая")
        title8, body8 = win._help_topics[7]
        check(title8.startswith("8."), "тема №8: %r" % title8[:40])
        m = re.search("галочка «([^»\\n]{2,80})»", body8)
        check(m is not None,
              "тема №8: цитата чекбокса после слова «галочка» присутствует")
        quoted = m.group(1).strip() if m else ""
        check(quoted == real,
              "цитата темы №8 дословно равна подписи чекбокса: %r vs %r"
              % (quoted, real))
    finally:
        win.close()


# ------------------------------------------- §6 (f): целостность _HELP_SECTIONS

_EXPECTED_SECTIONS = (
    "Старт", "Поиск контрактов", "Синхронизация и данные",
    "Маршруты и цепочки", "Добыча", "Оснащение и закупка",
    "Сессии и разное",
)


def test_help_sections_integrity():
    """§6 (f): 40 тем (36 вердиктов + №37-39 пакета фич 2026-12-29 +
    №40 «Риск и закон» EXEC-P2 major batch 2026-12-29 — дописана в конец);
    каждая ровно в одной секции; ни одна не потеряна; карта секций не
    сдвинута (§1 п.14, POD-08 §5)."""
    win, app = _make_win()
    try:
        topics = win._help_topics
        check(len(topics) == 40, "тем ровно 40: %d" % len(topics))
        sections = win._HELP_SECTIONS
        check(tuple(t for t, _ in sections) == _EXPECTED_SECTIONS,
              "порядок секций не сдвинут: %s"
              % (tuple(t for t, _ in sections),))
        mapped = [n for _t, nums in sections for n in nums]
        check(len(mapped) == len(set(mapped)),
              "каждая тема ровно в ОДНОЙ секции (дубли: %s)"
              % [n for n in set(mapped) if mapped.count(n) > 1])
        # EXEC-P2: тема №40 «Риск и закон» — в карте секций («Поиск
        # контрактов»), нумерация 1–40.
        check(set(mapped) == set(range(1, 41)),
              "ни одна тема не потеряна: вне карты %s"
              % sorted(set(range(1, 41)) - set(mapped)))
        # Нумерация заголовков непрерывна (тема №N — индекс N-1).
        for idx, (title, _body) in enumerate(topics):
            check(title.startswith("%d." % (idx + 1)),
                  "нумерация темы #%d: %r" % (idx + 1, title[:30]))
    finally:
        win.close()


# ------------------------------------------- §6 (g) + N-10: тултипы вкладок

_TAB_TIPS_VERDICT = {
    "Поиск контрактов": "Поиск контрактов и маршрутов: фильтры, регион, "
                        "текущая позиция.",
    "Синхронизация": "Скачивание и обновление данных программы: корабли, "
                     "модули, реестры, экономика.",
    "Настройки": "Настройки программы: поиск, уведомления, трей, оверлей, "
                 "перенос профиля.",
    "Сложные маршруты": "Многоступенчатые цепочки: построение маршрутов и "
                        "обновление цен.",
    "Добыча": "Места майнинга колец и астероидов с расчётом сбыта.",
    "Где купить": "Где найти корабль или модуль: станции и верфи.",
    "Оснащение (фит)": "Сборка корабля: модули, броня, план закупки, "
                       "инженерия (справка).",
    "Помощь": "Справочник по программе: темы по всем вкладкам и функциям.",
}


def test_tab_tooltips():
    """§6 (g) + N-10: у каждой из 8 вкладок и 4 fit-подвкладок тултип
    непустой и ≤ 80 симв.; формулировки 8 вкладок — дословно из вердикта."""
    win, app = _make_win()
    try:
        check(win.tabs.count() == 8, "вкладок 8: %d" % win.tabs.count())
        for i in range(win.tabs.count()):
            name = win.tabs.tabText(i)
            tip = win.tabs.tabToolTip(i)
            check(bool(tip.strip()), "тултип вкладки «%s» непустой" % name)
            check(len(tip) <= MAX_TAB_TIP,
                  "тултип вкладки «%s» ≤ %d: %d" % (name, MAX_TAB_TIP,
                                                    len(tip)))
            if name in _TAB_TIPS_VERDICT:
                check(tip == _TAB_TIPS_VERDICT[name],
                      "тултип вкладки «%s» дословно: %r" % (name, tip))
        # N6 (вечерний batch 2026-12-29): 5-я подвкладка «Инженерия-расчёт».
        # night-fit W2 (2027-01-02): добавлена 6-я подвкладка «6. Тиры по цели»
        # в конец (WAVE-2.md §4.1) — индексы 0–4 прежних подвкладок не сдвинуты.
        # night-fit W3 (2027-01-02): 7-я подвкладка «7. Синтез и ресурсы»
        # в конец (WAVE-3.md §4.3) — прежние индексы по-прежнему не сдвинуты.
        check(win.ft_subtabs.count() == 7, "fit-подвкладок 7")
        for i in range(win.ft_subtabs.count()):
            name = win.ft_subtabs.tabText(i)
            tip = win.ft_subtabs.tabToolTip(i)
            check(bool(tip.strip()), "тултип подвкладки «%s» непустой" % name)
            check(len(tip) <= MAX_TAB_TIP,
                  "тултип подвкладки «%s» ≤ %d: %d" % (name, MAX_TAB_TIP,
                                                       len(tip)))
    finally:
        win.close()


# ----------------------------------------- §6 (h) + UXP-3: метки «Настроек»

_NOTE_PROGRAM = ("Переключатели этой группы сохраняются СРАЗУ при щелчке — "
                 "кнопка «Сохранить» не нужна.")
_NOTE_OVERLAY = ("Переключатели этого блока сохраняются СРАЗУ при щелчке — "
                 "кнопка «Сохранить» не нужна.")
_NOTE_AUTOSYNC = ("Интервал сохраняется сразу при выборе; поля группы выше — "
                  "кнопкой «Сохранить».")
# Санкция ГЧ 2026-12-30 (волна W3, DEF-021): вердикт 04 §6.4 требует
# обновить тултип save_btn (инвариант M5-SET-016 tooltip_updated_fix_04);
# константа приведена к новому дословному тексту window.py (:11482-11490).
_SAVE_BTN_TIP = (
    "Сохранить все поля формы вкладки «Настройки» в файл настроек, "
    "подтянуть новый трюм/капитал/корабль в панели поиска и добычи "
    "и пересчитать видимую выдачу: регион «От текущей точки» — по "
    "локальному кэшу без сети; контрактный поиск — полным поиском. "
    "Поля формы сохраняются этой кнопкой; переключатели групп и "
    "интервал авто-синхронизации сохраняются сразу при изменении. "
    "Где лежит файл настроек — тема «Перенос настроек и кэша» на "
    "вкладке «Помощь».")


def test_settings_saves_notes():
    """§6 (h) + UXP-3: три muted-метки непусты и содержат «СРАЗУ»/«сразу»
    (дословно 85/85/78); слитый тултип save_btn (394, без 303-px пути);
    save_btn + settings_status — ИЗ QScrollArea (всегда видны)."""
    from PySide6.QtWidgets import QScrollArea
    win, app = _make_win()
    try:
        for attr, expected in (
                ("_program_saves_note", _NOTE_PROGRAM),
                ("_overlay_saves_note", _NOTE_OVERLAY),
                ("_autosync_saves_note", _NOTE_AUTOSYNC)):
            lbl = getattr(win, attr, None)
            check(lbl is not None, "метка %s существует" % attr)
            text = lbl.text()
            check(bool(text.strip()), "метка %s непустая" % attr)
            check("СРАЗУ" in text or "сразу" in text,
                  "метка %s содержит «СРАЗУ»/«сразу»: %r" % (attr, text[:60]))
            check(text == expected, "метка %s дословно: %r" % (attr, text))
            check(lbl.wordWrap(), "метка %s с wordWrap" % attr)
        tip = _flat(win.save_btn.toolTip())
        check(tip == _SAVE_BTN_TIP, "тултип save_btn дословно 394: %r"
              % tip[:80])
        check("%LOCALAPPDATA%" not in tip, "тултип save_btn без пути %LOCALAPPDATA%")
        scroll = win.settings_tab.findChild(QScrollArea)
        check(scroll is not None, "вкладка «Настройки» со скролл-областью")
        check(not scroll.isAncestorOf(win.save_btn),
              "save_btn — ИЗ QScrollArea (нижний ряд вкладки)")
        check(not scroll.isAncestorOf(win.settings_status),
              "settings_status — ИЗ QScrollArea (нижний ряд вкладки)")
    finally:
        win.close()


# --------------------------------------------- §6 (i): цитаты кнопок/колонок

_KEY_UI_NAMES = (
    "Быстро обновить цены (у якоря)",
    "Собрать диагностику…",
    "Экспорт настроек и кэша…",
    "Импорт настроек и кэша…",
    "Синхронизировать корабли",
    "Синхронизировать модули",
    "Синхронизировать всё",
    "Обновить статусы",
    "Определить позицию из игры сейчас",
    "Найти контракты",
    "Лучшие контракты отсюда",
    "Экономика от текущей точки (по позиции из игры)",
    "Синхронизировать экономику",
    "Поиск контрактов",
    "Детали выбранной строки",
)


def test_key_button_and_column_quotes():
    """§6 (i): ключевые названия кнопок/колонок существуют как реальные
    text()/заголовки живого окна и встречаются в темах «Помощи»."""
    win, app = _make_win()
    try:
        labels = _collect_live_labels(win)
        for name in _KEY_UI_NAMES:
            check(name in labels, "ключевое имя есть среди живых подписей: "
                                  "%r" % name)
        full = "\n".join(t + "\n" + b for t, b in win._help_topics)
        for name in ("Быстро обновить цены (у якоря)", "Собрать диагностику…",
                     "Экспорт настроек и кэша…", "Поиск контрактов",
                     "Синхронизировать всё"):
            check(name in full, "имя «%s» встречается в темах «Помощи»" % name)
        # Колонки: реальные заголовки и цитаты темы №4.
        from app.window import RESULT_COLUMNS, REGION_COLUMNS
        check("Хопов" in RESULT_COLUMNS and "Ly" in RESULT_COLUMNS
              and "Возраст данных" in RESULT_COLUMNS,
              "RESULT_COLUMNS: «Хопов»/«Ly»/«Возраст данных»")
        check("Хопов" in REGION_COLUMNS and "Дистанция, ly" in REGION_COLUMNS,
              "REGION_COLUMNS: «Хопов»/«Дистанция, ly»")
        _t4, b4 = win._help_topics[3]
        check("«Хопов»" in b4 and "«Дистанция, ly»" in b4,
              "тема №4 цитирует колонки «Хопов» и «Дистанция, ly»")
        # Тема 17 (правило 04 §8): имена динамических кнопок плашек
        # (создаются по требованию, в живом окне при старте отсутствуют)
        # цитируются БЕЗ «ёлочек»; само имя — дословно как реальная подпись.
        _t17, b17 = win._help_topics[16]
        check("Полная синхронизация региона" in b17
              and "Синхронизировать регион полностью" not in b17,
              "тема №17 цитирует кнопку «Полная синхронизация региона» "
              "дословно")
        _dyn_btn_quoted = re.compile(
            "кнопк\\w+\\s*«(?:Повторить онлайн-проверку|Расширить радиус|"
            "Полная синхронизация региона|Перейти в режим)")
        check(not _dyn_btn_quoted.search(b17),
              "тема №17: динамические кнопки плашек БЕЗ «ёлочек» "
              "(правило 04 §8): %s" % _dyn_btn_quoted.findall(b17))
    finally:
        win.close()


# ------------------------------------- UXP-1 + N-7: трей (пункт и порядок)

class _StubTabs:
    def __init__(self, index=2):
        self._i = index

    def setCurrentIndex(self, i):
        self._i = i

    def currentIndex(self):
        return self._i


class _StubWin:
    def __init__(self):
        self.tabs = _StubTabs(2)
        self.show_count = 0

    def show(self):
        self.show_count += 1

    def raise_(self):
        pass

    def activateWindow(self):
        pass


class _StubSettings:
    player_system = "Sol"


def _make_tray_stub(win):
    from PySide6.QtWidgets import QMenu
    from app.tray import TrayController
    tc = TrayController.__new__(TrayController)
    tc._window = win
    tc._settings = _StubSettings()
    tc._sync_running = False
    tc._bridge = None
    tc.menu = QMenu()
    tc._rebuild_menu()
    return tc


_TRAY_SEARCH_TIP = ("Показывает окно помощника и переключает на вкладку "
                    "«Поиск контрактов»; сам поиск запускается кнопкой на "
                    "вкладке.")


def test_tray_search_item():
    """UXP-1: имя пункта СОХРАНИТЬ; тултип дословно; меню-пункт переключает
    на вкладку 0; двойной клик-путь (_show_window без аргумента) вкладку
    НЕ меняет."""
    win = _StubWin()
    tc = _make_tray_stub(win)
    action = next(a for a in tc.menu.actions()
                  if a.text() == "Поиск контрактов")
    check(action is not None, "пункт «Поиск контрактов» существует (имя не "
                              "переименовано)")
    check(action.toolTip() == _TRAY_SEARCH_TIP,
          "тултип пункта дословно: %r" % action.toolTip())
    win.tabs.setCurrentIndex(2)
    action.trigger()
    check(win.tabs.currentIndex() == 0,
          "меню-пункт переключает на вкладку «Поиск контрактов» (индекс 0)")
    # Обратный путь: двойной клик — возврат НА ТЕКУЩЕЙ вкладке.
    win.tabs.setCurrentIndex(3)
    tc._show_window()
    check(win.tabs.currentIndex() == 3,
          "двойной клик-путь вкладку НЕ меняет")
    check(win.show_count >= 2, "окно показано оба раза")
    tc.menu.deleteLater()


def test_tray_menu_order():
    """N-7: порядок действий = статусы, sep, синки, sep, окна, sep, Выход."""
    win = _StubWin()
    tc = _make_tray_stub(win)
    acts = tc.menu.actions()
    seps = [i for i, a in enumerate(acts) if a.isSeparator()]
    check(len(acts) == 16, "всего действий 16: %d" % len(acts))
    check(seps == [7, 10, 14], "разделители на позициях [7, 10, 14]: %s"
          % seps)
    check(acts[0].text() == "Синхронизация данных", "заголовок статусов")
    check(acts[8].text() == "Синхронизировать…", "после 1-го sep — синки")
    check(acts[9].text().startswith("Синхронизировать регион «"),
          "регион-синк — в блоке синков")
    check(acts[11].text() == "Поиск контрактов",
          "после 2-го sep (N-7) — блок окон")
    check(acts[12].text().startswith("Открыть гайд"), "гайд — в блоке окон")
    check("оверлей" in acts[13].text().lower(), "оверлей — в блоке окон")
    check(acts[15].text() == "Выход", "Выход — в конце")
    tc.menu.deleteLater()


# --------------------------------------- UXP-2: подтверждение «Синхронизировать всё»

_CONFIRM_TITLE = "Синхронизировать всё?"
_CONFIRM_TEXT = ("Синхронизировать все данные сразу: корабли, модули "
                 "(каталог), реестры ID, экономику и координаты — и "
                 "пересобрать локальную базу? Это длительная сетевая "
                 "операция. Кнопки слева запускают один вид данных по "
                 "отдельности.")


def test_sync_all_confirmation():
    """UXP-2: диалог ТОЛЬКО в обёртке клика для «всё» (дословный текст 216,
    default — отказная кнопка); Yes → _start_sync("all"); No — не зовётся;
    точечный синк диалог НЕ получает; VLine-разделитель есть."""
    from PySide6.QtWidgets import QMessageBox, QFrame, QPushButton
    import app.window as wm
    win, app = _make_win()
    try:
        calls = []
        win._start_sync = lambda m: calls.append(m)
        btns = {b.text(): b for b in win.findChildren(QPushButton)}
        all_btn = btns["Синхронизировать всё"]
        ships_btn = btns["Синхронизировать корабли"]
        captured = {}

        def _fake_question(parent, title, text, buttons, default=None, *a,
                           **k):
            captured["title"] = title
            captured["text"] = text
            captured["buttons"] = buttons
            captured["default"] = default
            return QMessageBox.StandardButton.Yes

        orig_q = QMessageBox.question
        try:
            QMessageBox.question = staticmethod(_fake_question)
            all_btn.click()
            check(calls == ["all"], "Yes → _start_sync('all'): %s" % calls)
            check(captured.get("title") == _CONFIRM_TITLE,
                  "заголовок дословно: %r" % captured.get("title"))
            check(captured.get("text") == _CONFIRM_TEXT,
                  "текст диалога дословно 216: %r" % captured.get("text"))
            check(len(_CONFIRM_TEXT) == 216, "длина текста 216: %d"
                  % len(_CONFIRM_TEXT))
            check(captured.get("default") == QMessageBox.StandardButton.No,
                  "кнопка по умолчанию — отказная (No), защита от Enter")
            calls.clear()
            QMessageBox.question = staticmethod(
                lambda *a, **k: QMessageBox.StandardButton.No)
            all_btn.click()
            check(calls == [], "No → _start_sync НЕ зовётся: %s" % calls)

            def _boom(*a, **k):
                raise AssertionError(" QDialog не должен вызываться "
                                     "для точечного синка")
            QMessageBox.question = staticmethod(_boom)
            ships_btn.click()
            check(calls == ["ships"],
                  "точечный синк — без диалога, _start_sync('ships'): %s"
                  % calls)
        finally:
            QMessageBox.question = orig_q
        # VLine-разделитель перед кнопкой «всё» (UXP-2а).
        sync_page = win.tabs.widget(1)
        vlines = [f for f in sync_page.findChildren(QFrame)
                  if f.frameShape() == QFrame.Shape.VLine]
        check(vlines, "VLine-разделитель на вкладке «Синхронизация»")
        # Прямой вызов _start_sync (паттерн test_window_stage05_ui.py) —
        # без модалки: обёртка НЕ внутри _start_sync.
        calls.clear()
        win._start_sync("all")
        check(calls == ["all"], "прямой _start_sync('all') — без диалога")
    finally:
        win.close()


# ---------------------------------------------------------------- N-1..N-6

def test_commodity_filter_clear_button():
    """N-1: нативный «×» у поля фильтра + хвост тултипа про счётчик."""
    from PySide6.QtWidgets import QLineEdit
    win, app = _make_win()
    try:
        check(win._commodity_filters, "ряды фильтра товара есть")
        edit = win._commodity_filters[0][0]
        check(isinstance(edit, QLineEdit), "фильтр — QLineEdit")
        check(edit.isClearButtonEnabled(),
              "setClearButtonEnabled(True) — нативный «×» при непустом тексте")
        tip = _flat(edit.toolTip())
        check("Счётчик «Показано X из Y» появляется справа от поля при "
              "вводе текста." in tip,
              "хвост тултипа про счётчик: %r" % tip[-90:])
    finally:
        win.close()


def test_region_auto_sync_label_visibility():
    """N-2: интервал 0 и не-offline → метка скрыта; offline → видна
    (пояснение полезное, не дубль)."""
    win, app = _make_win()
    try:
        lbl = win.region_auto_sync_next_label
        win._settings.region_auto_sync_interval_h = 0
        win._settings.economy_mode = "hybrid"
        win._update_region_auto_sync_label()
        check(lbl.isHidden(), "интервал 0 + не-offline → метка скрыта")
        win._settings.economy_mode = "offline"
        win._update_region_auto_sync_label()
        check(not lbl.isHidden(), "offline → метка видна")
        check("Только сохранённые данные" in lbl.text(),
              "offline-текст-пояснение: %r" % lbl.text()[:80])
    finally:
        win.close()


def test_temporal_note_in_time_group():
    """N-3: метка «Временные параметры — оценки…» — в layout группы
    «Временные модели [ОЦЕНКА]» (после её кнопок), а не осиротевшая внизу."""
    from PySide6.QtWidgets import QGroupBox, QLabel
    win, app = _make_win()
    try:
        note = next((l for l in win.findChildren(QLabel)
                     if l.text().startswith("Временные параметры")), None)
        check(note is not None, "метка «Временные параметры…» существует")
        grp = note.parentWidget()
        while grp is not None and not isinstance(grp, QGroupBox):
            grp = grp.parentWidget()
        check(grp is not None and grp.title() == "Временные модели [ОЦЕНКА]",
              "метка в группе «Временные модели [ОЦЕНКА]»: %r"
              % (grp.title() if grp else None))
    finally:
        win.close()


def test_economy_warn_text():
    """N-4: текст баннера возраста — дословно; привязка «в строке состояния
    внизу» обязательна; кнопка «Синхронизировать экономику» остаётся."""
    from app import sync_service as ss
    win, app = _make_win()
    orig_h, orig_g = ss.economy_age_hours, ss.get_status
    try:
        ss.economy_age_hours = lambda state=None: 30.0
        ss.get_status = lambda: {"spansh_economy": {"data_date": _iso(30.0)}}
        win._update_age_banner()
        expected = ("Экономика устарела (>24 ч): расчёт прибыли по старым "
                    "ценам. Возраст снимка — в строке состояния внизу.")
        check(win._econ_warn_label.text() == expected,
              "текст N-4 дословно: %r" % win._econ_warn_label.text())
        check(not win._econ_warn_bar.isHidden(),
              "warn-бар виден при >24 ч")
        check(win._econ_warn_btn.text() == "Синхронизировать экономику",
              "кнопка «Синхронизировать экономику» осталась")
    finally:
        ss.economy_age_hours, ss.get_status = orig_h, orig_g
        win.close()


def test_eq_details_btn_rename():
    """N-5: «Детали выбранного» → «Детали выбранной строки»; добычное
    «Детали выбранного места» НЕ тронуто."""
    from PySide6.QtWidgets import QPushButton
    win, app = _make_win()
    try:
        check(win.eq_details_btn.text() == "Детали выбранной строки",
              "eq_details_btn переименован: %r" % win.eq_details_btn.text())
        texts = [b.text() for b in win.findChildren(QPushButton)]
        check("Детали выбранного места" in texts,
              "добычная кнопка «Детали выбранного места» не тронута")
        check("Детали выбранного" not in texts,
              "старого имени «Детали выбранного» больше нет")
    finally:
        win.close()


def test_ft_table_hint_label():
    """N-6: muted-метка под ft_table непустая и содержит «Двойной клик»."""
    win, app = _make_win()
    try:
        lbl = getattr(win, "_ft_table_hint_label", None)
        check(lbl is not None, "hint-метка под ft_table существует")
        check("Двойной клик" in lbl.text(),
              "метка содержит «Двойной клик»: %r" % lbl.text()[:60])
        check(lbl.wordWrap(), "метка с wordWrap")
    finally:
        win.close()


# ------------------------------------------- N-8/N-9/N-12: «Помощь» + «+N»


def test_activity_label_and_topic_plus_n():
    """N-8 (UXP-B5): тултип _activity_label содержит «+N» (дословно §5 п.3);
    тема «Помощи» покрывает строку прогресса («статус»/«прогресс»/«+N»)."""
    win, app = _make_win()
    try:
        tip = _flat(win._activity_label.toolTip())
        check("+N" in tip, "тултип _activity_label содержит «+N»: %r" % tip)
        check(tip == "При нескольких одновременных операциях «+N» — сколько "
                     "других операций идёт параллельно.",
              "тултип _activity_label дословно §5 п.3: %r" % tip)
        # Тема №10 «Синхронизация, кэши и локальные базы» — индекс 9.
        title, body = win._help_topics[9]
        check(title.startswith("10."), "тема №10: %r" % title[:40])
        for word in ("статус", "прогресс", "+N"):
            check(word in body, "тема №10 содержит «%s»" % word)
        check("Что показывает строка прогресса внизу окна" in body,
              "абзац про строку прогресса дословно §5 п.3")
    finally:
        win.close()


def test_heat_capacity_topic():
    """N-9 (UXP-B6): строка про теплоёмкость — в темах секции
    «Оснащение и закупка» (дословно §5 п.3)."""
    win, app = _make_win()
    try:
        sec_nums = dict(win._HELP_SECTIONS)
        equip_nums = sec_nums["Оснащение и закупка"]
        found = any(
            "Теплоёмкость" in win._help_topics[n - 1][1] for n in equip_nums)
        check(found, "«Теплоёмкость» встречается в темах «Оснащение и "
                     "закупка»")
        line = ("Теплоёмкость (параметр корпуса): N — условная единица из "
                "данных Coriolis; не физическая величина, модель нагрева не "
                "симулируется.")
        check(any(line in win._help_topics[n - 1][1] for n in equip_nums),
              "строка про теплоёмкость дословно §5 п.3")
    finally:
        win.close()


def test_autostart_topic():
    """N-12 (UXP-B9): строка про автозапуск — в темах секции «Старт»
    (дословно §5 п.3)."""
    win, app = _make_win()
    try:
        sec_nums = dict(win._HELP_SECTIONS)
        start_nums = sec_nums["Старт"]
        line = ("Запускать приложение вместе с Windows — «Настройки» → "
                "«Программа» (по умолчанию выключено).")
        check(any(line in win._help_topics[n - 1][1] for n in start_nums),
              "строка про автозапуск дословно §5 п.3 в темах «Старт»")
        check(any("вместе с Windows" in win._help_topics[n - 1][1]
                  for n in start_nums),
              "«вместе с Windows» в темах «Старт»")
    finally:
        win.close()


# ---------------------------------------------------------------- N-11: sync

def test_sync_tab_tooltips():
    """N-11: (а) тултип «Детали» с фикстурной ошибкой >300 симв. содержит
    ПОЛНЫЙ текст + хвост про диагностику; (б) тултип col-1 «Статус» пуст;
    col-2 «Последняя синхронизация» НЕ тронут."""
    from app import sync_service as ss
    from app.window import MODULE_LABELS
    win, app = _make_win()
    err = ("setka: таймаут соединения со Spanh при запросе рынка станции; "
           "повторите позже. ") * 8  # гарантированно > 300 симв.
    check(len(err) > 300, "фикстура ошибки > 300 симв.")
    orig = ss.get_status
    try:
        ss.get_status = lambda: {
            "ed_commons_ships": {"status": "error", "error": err,
                                 "last_sync": None}}
        win._refresh_sync_tab()
        row = None
        label = MODULE_LABELS["ed_commons_ships"]
        for r in range(win.sync_table.rowCount()):
            if win.sync_table.item(r, 0).text() == label:
                row = r
                break
        check(row is not None, "строка ошибки «%s» найдена" % label)
        cell = win.sync_table.item(row, 3).text()
        check(len(err) > 300 and cell.startswith(err[:300]),
              "ячейка «Детали» обрезана [:300] как раньше")
        tip3 = _flat(win.sync_table.item(row, 3).toolTip())
        check(err in tip3, "тултип «Детали» содержит ПОЛНЫЙ текст ошибки")
        check(tip3.endswith("Полный текст — в «Собрать диагностику…»."),
              "хвост про диагностику: %r" % tip3[-60:])
        check(win.sync_table.item(row, 1).toolTip() == "",
              "тултип col-1 «Статус» пуст (мёртвый дубль removal)")
        check(bool(win.sync_table.item(row, 2).toolTip()),
              "col-2 «Последняя синхронизация» НЕ тронут")
    finally:
        ss.get_status = orig
        win.close()


# ---------------------------------------------------------------- N-13: хвосты

def test_help_tails():
    """N-13 (UXP-B10): хвост «Подробнее — вкладка «Помощь».» БЕЗ номеров
    тем у 6 сложных контролов; автохвост _ensure_button_tooltips (§1 п.16)
    не тронут; самоочевидным кнопкам хвост не добавлен."""
    from app.window import TRACKER_MENU_TIP
    win, app = _make_win()
    try:
        controls = (
            ("режим экономики", win.set_economy_combo),
            ("планировщик региона", win.set_region_auto_sync_combo),
            ("оверлей-настройки", win.set_overlay_enabled_chk),
            ("фильтр товара", win._commodity_filters[0][0]),
            ("инженерная подвкладка", win.ft_eng_table),
        )
        for name, widget in controls:
            tip = _flat(widget.toolTip())
            check(tip.endswith(HELP_TAIL),
                  "хвост у контрола «%s»: %r" % (name, tip[-60:]))
            check(not re.search(r"тема №\d+", tip),
                  "хвост БЕЗ номеров тем («%s»)" % name)
        check(TRACKER_MENU_TIP.endswith(HELP_TAIL),
              "хвост у трекера (TRACKER_MENU_TIP)")
        # Автохвост кнопок (§1 п.16) — формат прежний.
        from PySide6.QtWidgets import QPushButton
        ships_btn = next(b for b in win.findChildren(QPushButton)
                         if b.text() == "Синхронизировать корабли")
        check(ships_btn.toolTip() ==
              "Выполнить действие «Синхронизировать корабли». Подробнее — "
              "на вкладке «Помощь».",
              "автохвост _ensure_button_tooltips не тронут: %r"
              % ships_btn.toolTip())
    finally:
        win.close()


def test_fast_economy_tooltip_ux_a8():
    """UX-A8 (вердикт 05 §2а): тултип fast_economy_label без имён таблиц
    собственной БД (fast_markets/fast_prices/price_ts); текст запинен
    ДОСЛОВНО (дословный текст шага C `UX-5`); хвост N-13 сохранён."""
    win, app = _make_win()
    try:
        tip = win.fast_economy_label.toolTip()
        flat = _flat(tip)
        for name in ("fast_markets", "fast_prices", "price_ts"):
            check(name not in flat,
                  "UX-A8: внутреннего имени «%s» в тултипе нет: %r"
                  % (name, flat[:120]))
        check(tip == (
            "Станции, которые быстрый режим экономики («Быстрый: поиск +\n"
            "онлайн-обновление лучших предложений») недавно проверял онлайн.\n"
            "Их цены питают гибридный поиск; возраст цен — по времени рынка\n"
            "станции в источнике, а не по времени скачивания.\n"
            "Подробнее — вкладка «Помощь»."),
            "UX-A8: тултип fast_economy_label дословно: %r" % tip)
        check(tip.endswith(HELP_TAIL),
              "UX-A8: хвост «Подробнее — вкладка «Помощь».» на месте")
    finally:
        win.close()


# --------------------------------- неизменность коротких подсказок (§1 п.1)

def test_short_tooltips_unchanged():
    """§1 п.1/§3.1: короткие подсказки (≤85 симв., без длинных токенов)
    возвращаются нормализацией ТЕКСТУАЛЬНО ИДЕНТИЧНО."""
    win, app = _make_win()
    try:
        check(win.eq_kind_combo.toolTip() ==
              "Что ищем: конкретный модуль на рынке оснащения станции или "
              "корабль в верфи.",
              "короткий тултип eq_kind_combo идентичен (без ZWSP/\\n)")
        # F7 (пакет фич 2026-12-29): «ed.db» заменён на пользовательский
        # язык; тултип остаётся коротким (84 симв., одна строка).
        check(win.set_ship_combo.toolTip() ==
              "Выберите корабль из списка (локальный каталог кораблей) или "
              "введите название вручную",
              "короткий тултип set_ship_combo идентичен")
        for w in (win.eq_kind_combo, win.set_ship_combo):
            check("\u200b" not in w.toolTip() and "\n" not in w.toolTip(),
                  "короткий тултип без невидимых разделителей")
    finally:
        win.close()


# ------------------- QA-круг 1 (план 08): N-1-new падовая фикстура + K-2-new

def _fixture_ship_with_pad():
    """Синтетический корабль с падом для `_ft_selected_ship` (N-1-new)."""
    return {"id": "test_fix_pad_ship", "name": "Fix Hauler",
            "pad_size": "L", "base_armour": 60}


def test_pad_and_plate_dynamic_tooltips():
    """N-1-new (план 08 §1.3): ДИНАМИЧЕСКИЕ тултипы (ft_pad_chk + кнопки
    плашек) ставятся через обёртку нормализатора — после нормализации:
    строки ≤85 симв., неразрывные токены ≤40+ZWSP (§2 стандарта).
    Свип-фикстура: состояние «выбран корабль с падом» (текущий свип на
    FakeDataLayer без корабля падовую ветку не видит)."""
    win, app = _make_win()
    try:
        # Состояние «выбран корабль с падом»: каталог + комбо + тултип пада.
        ship = _fixture_ship_with_pad()
        win._equip_catalog = lambda: {"ships": [ship], "modules": [],
                                      "edid_map": {}, "systems_xyz": {}}
        win.ft_ship_combo.addItem(ship["name"], ship["id"])
        win.ft_ship_combo.setCurrentIndex(win.ft_ship_combo.count() - 1)
        win._ft_populate_pad_tooltip()
        tip = win.ft_pad_chk.toolTip()
        check("ФИТА (L)" in _flat(tip),
              "тултип ft_pad_chk содержит пад корабля: %r" % _flat(tip)[:80])
        check(not _geometry_problems("ft_pad_chk", tip),
              "тултип ft_pad_chk §2 (после нормализации): %s"
              % _geometry_problems("ft_pad_chk", tip))
        # Кнопки плашек: тултипы 92-107 симв. одной строкой ДО нормализатора.
        win._show_quick_plate("warn", "Фикстура свипа N-1-new", buttons=[
            ("Повторить онлайн-проверку", lambda: None),
            ("Полная синхронизация региона", lambda: None),
            ("Перейти в режим «Только сохранённые данные»", lambda: None),
        ])
        app.processEvents()
        btns = [win.quick_plate_btns.itemAt(i).widget()
                for i in range(win.quick_plate_btns.count())]
        btns = [b for b in btns if b is not None]
        check(len(btns) == 3, "кнопки плашек созданы: %d" % len(btns))
        for b in btns:
            check(b.toolTip().strip() != "",
                  "тултип кнопки плашки «%s» непустой" % b.text()[:30])
            check(not _geometry_problems(b.text(), b.toolTip()),
                  "тултип кнопки плашки «%s» §2: %s"
                  % (b.text()[:30],
                     _geometry_problems(b.text(), b.toolTip())[:2]))
    finally:
        win.close()


def test_survivability_card_no_internal_codes():
    """K-2-new (план 08 §1.2 «Проверка») + хвост раунда 1.2: точечные
    ассерты — карточка живучести в ОБЕИХ ветках (выбранная броня + усиление
    корпуса; «голый корпус») не содержит «GAP-2»/«вердикт §»/«knowledge/»/
    «ship_bulkheads»/«suggestedships»/«ships.base_armour»/«add hull points»;
    отредактированные строки отрисованы дословно (формат-спецификаторы
    сохранены: %g/%s/%g → числа на месте)."""
    win, app = _make_win()
    try:
        res = {
            "ship_id": "test_fix_pad_ship",
            "ship_name": "Fix Hauler",
            "preset_title": "Сборка фикстуры",
            "positions": [
                {"fitted": True, "label": "Усиление корпуса",
                 "cls": "Utility", "rating": "1", "grp": "util",
                 "kind": "internal",
                 "module": {"extra": {"hullreinforcement": 12}}},
            ],
        }
        win._ft_bulkhead_for_ship = lambda _sid: {
            "name": "Тестовая броня", "hullboost": 30}
        lines = win._survivability_text(res, {"base_armour": 60})
        text = "\n".join(lines)
        for pat in ("GAP-2", "вердикт §", "knowledge/", "ship_bulkheads",
                    "suggestedships", "ships.base_armour"):
            check(pat not in text, "в карточке нет «%s»" % pat)
        check("База корпуса: 60 (базовое значение брони из каталога кораблей)"
              in text, "согласовательная строка «База корпуса» дословно")
        check("Броня корпуса: Тестовая броня (hullboost +30 — сырое значение "
              "из каталога брони)" in text,
              "K-2-new п.4 строка дословно (hullboost сохранён)")
        check("по вики-модели проекта; в формулу брони не входит — слой HRP, "
              "справочно" in text, "K-2-new п.5 строка дословно")
        # Хвостовая когерентная правка (решение ГЧ, раунд 1.2): else-ветка
        # карточки — «голый корпус» (броня НЕ выбрана): паттерны решения
        # «ships.base_armour»/«ship_bulkheads»/«knowledge/ed.db» + EN-лейбл
        # «add hull points» = 0; отредактированные строки отрисованы дословно.
        win._ft_bulkhead_for_ship = lambda _sid: None
        lines2 = win._survivability_text(res, {"base_armour": 60})
        text2 = "\n".join(lines2)
        for pat in ("ships.base_armour", "ship_bulkheads",
                    "knowledge/ed.db", "add hull points"):
            check(pat not in text2, "в карточке «голый корпус» нет «%s»" % pat)
        check("База корпуса: 60 (базовое значение брони из каталога кораблей)"
              in text2,
              "twin «База корпуса» в else-ветке дословно (когерентно :13258)")
        check("вики-подтверждено, усиление корпуса добавляет очки брони"
              in text2, "заголовок без EN-лейбла поля — дословно")
        check("данные брони есть в локальном каталоге — выберите тип брони, "
              "чтобы учесть её в карточке" in text2,
              "строка «ИТОГО» без ed.db/имени таблицы — дословно")
        check("Множитель бронепластин НЕ включён" in text2,
              "«Множитель бронепластин» без (bulkheads)")
        # Раунд 1.4 (решение ГЧ): плашка фита (ft_bulkhead_info_label) в ОБЕИХ
        # состояниях — внутренние имена (ships.base_armour/ed.db/ship_bulkheads/
        # heat_capacity) = 0 в UI-тексте плашки.
        win._equip_catalog = lambda: {"ships": [_fixture_ship_with_pad()],
                                      "modules": [], "edid_map": {},
                                      "systems_xyz": {}}
        win.ft_ship_combo.addItem("Fix Hauler", "test_fix_pad_ship")
        win.ft_ship_combo.setCurrentIndex(win.ft_ship_combo.count() - 1)
        plates = {}
        for bh_state in (None, {"name": "Тестовая броня", "mass": 53}):
            win._ft_selected_bulkhead = lambda _s=bh_state: bh_state
            win._ft_update_bulkhead_info_label()
            plates[bool(bh_state)] = win.ft_bulkhead_info_label.text()
        for state_name, plate in (("НЕ выбрана", plates[False]),
                                  ("выбрана", plates[True])):
            for pat in ("ships.base_armour", "ed.db", "ship_bulkheads",
                        "heat_capacity"):
                check(pat not in plate,
                      "плашка фита (броня %s): нет «%s»" % (state_name, pat))
        check("Голый корпус (стоковое поведение): броня — базовое значение "
              "из каталога кораблей" in plates[False],
              "плашка «голый корпус» — ясный текст раунда 1.4 дословно")
        check("итоговая броня" in plates[True],
              "плашка «броня выбрана» — итоговая броня на месте")
    finally:
        win.close()


def test_k2new_source_literals():
    """K-2-new (план 08 §1.2): строчные ассерты исходника — старые литералы
    (:13046 «вердикт»→«оценка», :13084 источник, :12796-98 вики-тултип)
    заменены дословно; новые литералы присутствуют."""
    import app.window as wmod
    with open(wmod.__file__, encoding="utf-8") as fh:
        src = fh.read()
    pairs = [
        ("с полным трюмом вердикт может измениться",
         "с полным трюмом оценка может измениться"),
        ("локальная БД knowledge/ed.db (каталог modules и ships)",
         "локальная база программы (каталог модулей и кораблей)"),
        ("suggestedships, обращение 27.12.2026",
         "корабль в списках рекомендованных кораблей профиля вики "
         "(проверено 27.12.2026)"),
        ("Гайд — лестница/описание проверенного гайда проекта (§9–10)",
         "Гайд — назван в гайде проекта."),
    ]
    for old, new in pairs:
        check(old not in src, "старый литерал НЕ в исходнике: %r" % old[:50])
        check(new in src, "новый литерал в исходнике: %r" % new[:50])


def test_round14_source_literals():
    """Раунд 1.4 (решение ГЧ): остаточные UI-видимые внутренние токены
    плашки фита и карточки «Энергия и масса» заменены ясными формулировками;
    «ships.base_armour» в window.py не осталось ВООБЩЕ (код-ключи
    ship.get("base_armour") — другой литерал)."""
    import app.window as wmod
    with open(wmod.__file__, encoding="utf-8") as fh:
        src = fh.read()
    check("ships.base_armour" not in src,
          "«ships.base_armour» в исходнике нет (плашка и twin очищены)")
    pairs = [
        # Плашка «голый корпус» (:11270-округ).
        ("броня = ships.base_armour", "броня — базовое значение"),
        ("масса брони +0 т. Выберите тип брони, чтобы учесть её",
         "из каталога кораблей, масса брони +0 т"),
        # Строка массы брони карточки «Энергия и масса» (:13150-округ).
        ("ship_bulkheads.mass в ed.db", "из каталога брони)"),
        # Заголовок секции теплоёмкости (:13177-округ).
        ("ed.db ships.heat_capacity", "ТЕПЛОЁМКОСТЬ КОРАБЛЯ (данные каталога)"),
        # Оговорка «голый корпус» (:13201-округ).
        ("брони есть в ed.db (таблица ship_bulkheads); для тяжёлых кораблей",
         "брони есть в локальном каталоге; для тяжёлых кораблей"),
    ]
    for old, new in pairs:
        check(old not in src, "старый литерал НЕ в исходнике: %r" % old[:50])
        check(new in src, "новый литерал в исходнике: %r" % new[:50])


def test_round15_tooltip_and_topic():
    """Раунд 1.5 (решение ГЧ): тултип комбо «Тип брони корпуса» и предложение
    темы «Помощи» про массу брони — 0 паттернов `ed.db`/`ship_bulkheads`;
    ясные формулировки отрисованы дословно (после снятия нормализации)."""
    win, app = _make_win()
    try:
        tip = _flat(win.ft_bulkhead_combo.toolTip())
        for pat in ("ed.db", "ship_bulkheads"):
            check(pat not in tip, "тултип комбо брони: нет «%s»" % pat)
        check("EN-названия из локального каталога "
              "(данные справочника EDCD/coriolis)" in tip,
              "тултип комбо брони — ясная формулировка дословно")
        topic_flat = _flat("\n".join(b for _t, b in win._help_topics))
        check("Данные брони есть в локальном каталоге; при выборе брони "
              "её масса добавляется к массе фита РОВНО один раз" in topic_flat,
              "тема «Помощи»: ясная формулировка дословно")
        check("ship_bulkheads" not in topic_flat,
              "темы «Помощи»: нет «ship_bulkheads»")
    finally:
        win.close()


def test_topic32_oi8_disclaimer():
    """Раунд 1.6 (хвост этапа 02, OI-8 — night29-01-h3-r2 п.3): тема №32
    «О программе — версия и список изменений» содержит оговорку ДОСЛОВНО —
    паттерн-ассерты (без хрупкой привязки к полным абзацам); оговорка —
    отдельный абзац в КОНЦЕ текста темы."""
    win, app = _make_win()
    try:
        title, body = win._help_topics[31]
        check(title.startswith("32."), "тема №32: %r" % title[:40])
        check("не аффилирована и не одобрена Frontier Developments" in body,
              "тема №32: «не аффилирована и не одобрена Frontier "
              "Developments» дословно")
        check("товарный знак Frontier Developments plc" in body,
              "тема №32: «товарный знак Frontier Developments plc» дословно")
        check("игровая статистика, собранная сообществом из файлов игры "
              "и открытых community-датасетов (EDCD/coriolis-data, "
              "EDCommons)" in body,
              "тема №32: источник данных дословно")
        check(body.rstrip().endswith("Frontier Developments plc."),
              "оговорка OI-8 — последний абзац темы №32")
    finally:
        win.close()


def main():
    test_widget_and_cell_sweep()
    test_tooltip_lengths_and_numbers()
    test_jargon_scan()
    test_help_quote_crosscheck()
    test_topic8_checkbox_quote_verbatim()
    test_help_sections_integrity()
    test_tab_tooltips()
    test_settings_saves_notes()
    test_key_button_and_column_quotes()
    test_tray_search_item()
    test_tray_menu_order()
    test_sync_all_confirmation()
    test_commodity_filter_clear_button()
    test_region_auto_sync_label_visibility()
    test_temporal_note_in_time_group()
    test_economy_warn_text()
    test_eq_details_btn_rename()
    test_ft_table_hint_label()
    test_activity_label_and_topic_plus_n()
    test_heat_capacity_topic()
    test_autostart_topic()
    test_sync_tab_tooltips()
    test_help_tails()
    test_fast_economy_tooltip_ux_a8()
    test_short_tooltips_unchanged()
    test_pad_and_plate_dynamic_tooltips()
    test_survivability_card_no_internal_codes()
    test_k2new_source_literals()
    test_round14_source_literals()
    test_round15_tooltip_and_topic()
    test_topic32_oi8_disclaimer()
    print("OK test_tooltips_and_help: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())