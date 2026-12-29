"""Волна 1 (06B, ночь 2026-12-28) — P1-фиксы доверия в app/window.py.

Покрытие (консенсус 06-functional-consensus.md §1, волна 1 — интегратор E3):
  F-TR-1       колонка «Покупка: система/станция» в таблице «От текущей
               точки»; ширины под 1366/1100, «Возраст данных» не обрезается;
  F-TR-2       offline-дебаунс-пересчёт: возраст ДОПИСЫВАЕТСЯ, не заменяется;
  F-TR-3       _update_region_cache_label после синка региона и regional-поисков;
  F-JT-2/F-TR-4 разведены тексты пустого состояния («данные есть» vs «данных нет»);
  F-JT-9(г)    внутренней константы «max_price_age=86400» в тексте игрока нет;
  F-JT-8       битый кэш региона — отдельный статус + запись в logs/app.log;
  F-JT-6       янтарный маркер аномальной маржи лега (≥100 %) + строка сводки;
  F-JT-1       кнопка-мост «Регион синхронизирован — искать в офлайн-режиме»
               (автосмена режима ЗАПРЕЩЕНА — вердикт 01 §1.5);
  F-TR-5       детали: строка «Планета/тело — нет в данных кэша» убрана.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_window_trust_fixes.py
или: python -m pytest app/tests/test_window_trust_fixes.py -x -q

Изоляция: sync_service.ROOT/STATE_FILE — временный каталог (УРОК НОЧИ:
отслеживаемый data/sync_state.json НЕ пишется); сеть — subprocess-заглушка
(любой сетевой вызов = падение теста); ED_TRADER_USER_DATA/ED_JOURNAL_DIR —
временный каталог, выставляется ДО импорта модулей app. Живых HTTP-запросов нет.
"""
import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Изоляция пользовательских данных ДО импорта app.* (пути читают env при
# импорте). run_all.py выставляет эти переменные сам — setdefault их бережёт.
_UD_TMP = tempfile.mkdtemp(prefix="ed_trust_fixes_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD_TMP)
_JDIR = os.path.join(_UD_TMP, "empty_journal")
os.makedirs(_JDIR, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JDIR)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _denorm(text: str) -> str:
    """Снятие нормализации тултипа перед сравнением/поиском подстроки
    (единый образец §3.3 вердикта 08, этап 08 — тот же приём, что
    _same_after_denorm в test_window_stage05_ui.py): нормализатор
    вставляет ZWSP и переносы \\n по границам слов; снятие обратимо —
    исходный текст со всеми числами восстанавливается. Семантика
    проверок (дословность/подстроки) НЕ меняется."""
    return text.replace("\u200b", "").replace("\n", "")


def wait_until(cond, timeout=10.0):
    """Прокачиваем событийный цикл до cond или таймаута (воркеры в пуле)."""
    from PySide6.QtWidgets import QApplication
    t0 = time.time()
    while not cond() and time.time() - t0 < timeout:
        QApplication.processEvents()
        time.sleep(0.01)
    return cond()


from app import sync_service  # noqa: E402

# Зонд покрытия радиуса — глобально БЕЗ сети (как в test_ui_region_chains)
sync_service.sphere_systems = lambda anchor, radius_ly, **kw: []

_ISO_FMT = "%Y-%m-%dT%H:%M:%SZ"


def _now_iso(age_h: float = 0.0) -> str:
    return (datetime.now(timezone.utc)
            - timedelta(hours=age_h)).strftime(_ISO_FMT)


class _NetLockSubprocess:
    """Заглушка sync_service.subprocess: ЛЮБОЙ сетевой вызов = падение теста.
    TimeoutExpired — реальный класс (иначе except-клаузы падают с
    AttributeError — урок прогона harness FA-4)."""
    rc = 1
    TimeoutExpired = subprocess.TimeoutExpired
    PIPE = -1
    STDOUT = -1

    @staticmethod
    def run(cmd, **kw):
        raise AssertionError("СЕТЕВОЙ вызов в тесте: %s" % (cmd,))

    @staticmethod
    def Popen(*a, **kw):
        raise OSError("СЕТЕВОЙ вызов в тесте: %s" % (a,))


class _IsolatedSync:
    """ROOT/STATE_FILE/subprocess -> временный каталог; restore при выходе."""

    def __enter__(self):
        self.td = tempfile.mkdtemp(prefix="ed_trust_fixes_sync_")
        self._orig = (sync_service.ROOT, sync_service.STATE_FILE,
                      sync_service.subprocess)
        sync_service.ROOT = Path(self.td)
        sync_service.STATE_FILE = Path(self.td) / "sync_state.json"
        sync_service.subprocess = _NetLockSubprocess
        return Path(self.td)

    def __exit__(self, *exc):
        (sync_service.ROOT, sync_service.STATE_FILE,
         sync_service.subprocess) = self._orig
        return False


def _qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


try:  # pytest-запуск: QApplication создаётся до каждого теста
    import pytest

    @pytest.fixture(autouse=True)
    def _qt_app():
        _qapp()
except ImportError:  # скриптовый запуск (run_all) — QApplication в main()
    pass


def _make_window(**over):
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    s = default_settings()
    for k, v in over.items():
        setattr(s, k, v)
    win = MainWindow(FakeDataLayer(), s, None)
    win.show()
    wait_until(lambda: not win._search_running)
    return win


def _pads():
    return {"large": True, "medium": True, "small": True}


def _com(symbol, name, buy=0, sell=0):
    return {"symbol": symbol, "name": name, "category": "Metals",
            "buy_price": buy, "sell_price": sell,
            "supply": (500 if buy > 0 else 0),
            "demand": (500 if sell > 0 else 0)}


def synth_cache(age_h: float = 1.0) -> dict:
    """Синтетический кэш «Sol r=30» (схема fetch_region): ДВЕ станции покупки
    в Sol (Abraham Station, Bush Naval Base — F-TR-1: строки различимы
    станцией покупки) + точка продажи Alpha Centauri/Daedalus
    (золото/платина/серебро)."""
    date = _now_iso(age_h)
    return {
        "meta": {"anchor": "Sol", "radius_ly": 30.0, "generated_at": date,
                 "source": "edsm",
                 "stats": {"systems_total": 2, "systems_ok": 2}},
        "anchor": {"name": "Sol",
                   "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                   "distance_ly": 0.0},
        "systems": [
            {"name": "Sol", "id64": None,
             "coords": {"x": 0.0, "y": 0.0, "z": 0.0}, "distance_ly": 0.0,
             "stations": [
                 {"id": 1, "name": "Abraham Station", "type": "Orbis",
                  "landing_pads": _pads(), "market_update_time": date,
                  "data_date": date,
                  "commodities": [_com("gold", "Gold", buy=5000),
                                  _com("platinum", "Platinum", buy=30000),
                                  _com("silver", "Silver", buy=10000)]},
                 {"id": 3, "name": "Bush Naval Base", "type": "Coriolis",
                  "landing_pads": _pads(), "market_update_time": date,
                  "data_date": date,
                  "commodities": [_com("gold", "Gold", buy=5200)]}]},
            {"name": "Alpha Centauri", "id64": None,
             "coords": {"x": 4.4, "y": 0.0, "z": 0.0},
             "distance_ly": 4.4,
             "stations": [
                 {"id": 2, "name": "Daedalus", "type": "Coriolis",
                  "landing_pads": _pads(), "market_update_time": date,
                  "data_date": date,
                  "commodities": [_com("gold", "Gold", sell=6500),
                                  _com("platinum", "Platinum", sell=40000),
                                  _com("silver", "Silver", sell=12500)]}]},
        ],
    }


def _write_cache(td: Path, cache: dict, anchor: str = "Sol",
                 radius: float = 30.0):
    p = sync_service.region_cache_path(anchor, radius)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cache), encoding="utf-8")
    return p


# ------------------------------------------------- F-TR-1: колонка покупки


def test_tr1_purchase_column():
    """F-TR-1: колонка «Покупка: система/станция» — строки различимы
    станцией покупки; индексы 0–12 не сдвинуты; ширины под 1366/1100."""
    from PySide6.QtCore import Qt
    from app.window import REGION_COLUMNS
    # EXEC-P2 (major batch 2026-12-29): «Риск» добавлена В КОНЕЦ (индекс 14)
    # — индексы 0–13 не сдвинуты.
    check(len(REGION_COLUMNS) == 15
          and REGION_COLUMNS[14] == "Риск"
          and REGION_COLUMNS[13] == "Покупка: система/станция"
          and REGION_COLUMNS[12] == "Возраст данных"
          and REGION_COLUMNS[5] == "Маржа, %",
          "состав REGION_COLUMNS: %s" % (REGION_COLUMNS,))
    with _IsolatedSync() as td:
        _write_cache(td, synth_cache(1.0))
        win = _make_window(economy_mode="offline")
        try:
            win.run_region_search()
            check(wait_until(
                lambda: not win._region_running
                and win.states.currentWidget() is win._region_results_page,
                timeout=15), "offline-поиск отрендерил результаты")
            tbl = win.region_table
            # EXEC-P2 (major batch 2026-12-29): 15 колонок («Риск» в конце)
            check(tbl.columnCount() == 15,
                  "15 колонок: %d" % tbl.columnCount())
            hdr13 = tbl.horizontalHeaderItem(13)
            check(hdr13 is not None
                  and "Покупка: система/станция" in hdr13.text(),
                  "заголовок 13: %s" % (hdr13.text() if hdr13 else None))
            check("Маржа, %" in tbl.horizontalHeaderItem(5).text()
                  and "Возраст данных" in tbl.horizontalHeaderItem(12).text(),
                  "старые колонки 0–12 не сдвинуты")
            # Строки различимы станцией покупки (золото: Abraham vs Bush)
            gold_rows = [r for r in range(tbl.rowCount())
                         if "Gold" in (tbl.item(r, 2).text() or "")]
            buy_cells = {tbl.item(r, 13).text() for r in gold_rows}
            check(len(gold_rows) >= 2 and len(buy_cells) >= 2,
                  "строки золота различаются покупкой: %s" % buy_cells)
            check(any("Abraham Station" in t for t in buy_cells)
                  and any("Bush Naval Base" in t for t in buy_cells),
                  "имена станций покупки в ячейках: %s" % buy_cells)
            check(tbl.item(0, 13).toolTip() == tbl.item(0, 13).text(),
                  "тултип колонки покупки = текст ячейки")
            # Ширины: колонки 0–12 (включая «Возраст данных») помещаются в
            # окно 1100 px целиком; вся таблица — в окно 1366 px.
            # Этап 08 (T10, арбитраж 11): колонка 9 «Дистанция, ly» 64→84 px
            # (заголовок после переименования не элидируется) — суммарная
            # пороговая планка 0–12 поднята 1080→1100 синхронно с кодом;
            # горизонтальный скролл таблицы на 1100 и так существовал
            # (UX-1 r1: region max=2).
            s012 = sum(tbl.columnWidth(c) for c in range(13))
            s_all = sum(tbl.columnWidth(c) for c in range(14))
            check(s012 <= 1100,
                  "колонки 0–12 = %d px <= 1100 (окно 1100)" % s012)
            check(s_all <= 1340,
                  "вся таблица = %d px <= 1340 (окно 1366)" % s_all)
            check(tbl.columnWidth(12) >= 100,
                  "ширина «Возраста данных» %d px — без обрезки"
                  % tbl.columnWidth(12))
            # Сортировка: колонка 13 — текстовая (первый клик — по возрастанию)
            win._on_region_header_clicked(13)
            check(win._region_sort_col == 13
                  and win._region_sort_order == Qt.AscendingOrder,
                  "сортировка колонки 13 — текст/возрастание")
            win.resize(1366, 860)
            win.resize(1100, 760)
            _qapp().processEvents()
        finally:
            win.close()


# --------------------------------- F-TR-2: возраст дописывается, не заменяется


def test_tr2_age_note_appended():
    """F-TR-2 (N4-6): offline-дебаунс-пересчёт — честная метка возраста
    ДОПИСЫВАЕТСЯ, а не заменяется на «пересчёт невозможен»."""
    with _IsolatedSync() as td:
        # Кэш 33 ч — устарел (TTL региона 6 ч), но данные на диске есть
        _write_cache(td, synth_cache(33.0))
        win = _make_window(economy_mode="offline")
        try:
            win.run_region_search()
            check(wait_until(
                lambda: not win._region_running
                and win.states.currentWidget() is win._region_results_page,
                timeout=15), "offline-поиск по устаревшему кэшу")
            note0 = win.region_note_label.text()
            check("сохранённые данные" in note0,
                  "честный возраст после поиска: %s" % note0)
            rows0 = win.region_table.rowCount()
            check(rows0 > 0, "строки выдачи есть: %d" % rows0)
            # Дебаунс-пересчёт (смена фильтров) — вызов хендлера напрямую
            win._auto_rerun_filtered()
            note1 = win.region_note_label.text()
            check("сохранённые данные" in note1,
                  "F-TR-2: метка возраста НЕ заменена: %s" % note1)
            check("пересчитаны по устаревшему кэшу" in note1
                  and "колонке «Возраст данных»" in note1,
                  "F-TR-2: честная дописка: %s" % note1)
            check("пересчёт по нему невозможен" not in note1,
                  "старая метка «пересчёт невозможен» не осталась")
            check(win.region_table.rowCount() == rows0,
                  "строки после пересчёта: %d" % win.region_table.rowCount())
            # Кэш недоступен вовсе — тоже ДОПИСЫВАНИЕ, возраст сохраняется
            win._last_region = None
            win._auto_rerun_filtered()
            note2 = win.region_note_label.text()
            check("кэш региона недоступнён" in note2
                  and "сохранённые данные" in note2,
                  "кэш недоступен — возраст дописан: %s" % note2)
        finally:
            win.close()


# --------------------- F-TR-3: метка кэша после синка и региональных поисков


def test_tr3_cache_label_refresh():
    """F-TR-3 (N4-7): _update_region_cache_label вызывается после завершения
    синка региона и regional-поисков — метка не отстаёт от выдачи."""
    with _IsolatedSync() as td:
        win = _make_window()
        try:
            # До синка кэша нет — «нет данных»
            win._update_region_cache_label()
            check("нет данных" in win.region_cache_label.text(),
                  "до синка: %s" % win.region_cache_label.text())
            # Свежий кэш на диске + завершение синка -> метка «свежий»
            _write_cache(td, synth_cache(0.5))
            calls = []
            orig = win._update_region_cache_label

            def _rec():
                calls.append(1)
                orig()

            win._update_region_cache_label = _rec
            win._on_region_sync_finished(
                {"status": "ok", "anchor": "Sol", "radius_ly": 30.0,
                 "cache": synth_cache(0.5), "duration_s": 0.1,
                 "only_anchor": False})
            check(calls, "F-TR-3: метка вызвана после _on_region_sync_finished")
            check("свежий" in win.region_cache_label.text(),
                  "метка после синка: %s" % win.region_cache_label.text())
            check("устарел" not in win.region_cache_label.text(),
                  "F-TR-3: противоречия «устарел — будет догрузка» нет")
            # Завершение regional-поиска -> метка вызывается
            calls2 = []
            win._update_region_cache_label = lambda: calls2.append(1)
            win._on_region_search_finished(
                {"anchor": "Sol", "radius_ly": 30.0, "cache": None,
                 "error": "", "status": "cache_hit", "offers": [],
                 "warnings": [], "stale_hint": 0, "only_anchor": False,
                 "area_mode": "anchor", "area_jumps": 3})
            check(calls2, "F-TR-3: метка вызвана после regional-поиска")
            # Завершение offline/фазы-0 поиска -> метка вызывается
            win._on_fast_local_finished(
                {"seq": win._quick_seq, "error": "", "anchor": "Sol",
                 "radius_ly": 30.0, "offers": [], "only_anchor": False,
                 "area_mode": "anchor", "area_jumps": 3})
            check(len(calls2) >= 2,
                  "F-TR-3: метка вызвана после offline/phase-0 поиска")
        finally:
            win.close()


# ------------------- F-JT-8: битый кэш — отдельный статус + лог


def test_jt8_corrupt_cache():
    """F-JT-8 (N4-9): файл кэша есть, но не читается — статус о повреждении,
    НЕ «ещё не синхронизирован»; факт записан в лог приложения (один раз)."""
    with _IsolatedSync() as td:
        p = sync_service.region_cache_path("Sol", 30.0)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{oops not json", encoding="utf-8")
        records = []

        class _Cap(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        lg = logging.getLogger("app")
        cap = _Cap()
        lg.addHandler(cap)
        win = _make_window(economy_mode="offline")
        try:
            # Хелпер: битый файл != отсутствующий
            check(win._region_cache_corrupt("Sol", 30.0) is True,
                  "файл есть, meta не читается -> повреждён")
            check(any("повреждён" in m.lower() for m in records),
                  "запись в лог приложения: %s" % records)
            n_logs = len(records)
            check(win._region_cache_corrupt("Sol", 30.0) is True,
                  "повторная проверка — всё ещё повреждён")
            check(len(records) == n_logs,
                  "дублирующая запись в лог не плодится")
            check(win._region_cache_corrupt("Sirius", 30.0) is False,
                  "файла нет -> НЕ повреждён («не синхронизирован»)")
            # Метка блока «От текущей точки» — статус о повреждении
            win._update_region_cache_label()
            txt = win.region_cache_label.text()
            check("ПОВРЕЖДЁН" in txt, "метка кэша: %s" % txt)
            check("нет данных" not in txt,
                  "F-JT-8: не «нет данных — поиск выполнит загрузку»")
            # Пустое состояние offline-поиска — о повреждении
            win._offline_read_ctx = {"anchor": "Sol", "radius": 30.0,
                                     "only_anchor": False, "cfg": None}
            win._quick_seq += 1
            win._on_offline_cache_read({"seq": win._quick_seq,
                                        "cache": None})
            check(win.states.currentWidget() is win._empty_page,
                  "пустая страница")
            etxt = win._empty_label.text()
            check("повреждён" in etxt.lower()
                  and "не синхронизирован" not in etxt,
                  "F-JT-8 пустое состояние: %s" % etxt)
            # Починили кэш — статус обычный
            _write_cache(td, synth_cache(1.0))
            check(win._region_cache_corrupt("Sol", 30.0) is False,
                  "валидный кэш -> не повреждён")
            win._update_region_cache_label()
            check("ПОВРЕЖДЁН" not in win.region_cache_label.text(),
                  "метка после починки: %s"
                  % win.region_cache_label.text())
        finally:
            lg.removeHandler(cap)
            win.close()


# --------------------- F-JT-6: янтарный маркер аномальной маржи лега


def _lum(c) -> float:
    def ch(v):
        v = v / 255.0
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c.red()) + 0.7152 * ch(c.green()) + 0.0722 * ch(c.blue())


def test_jt6_chain_anomalous_margin():
    """F-JT-6 (ФАКТ ГЧ): лега цепочки с маржой ≥100 % — янтарный маркер
    «[!]» в таблице лег + строка сводки; контраст warn-пары >= 4.5 (WCAG).
    Этап 08 (U5-7): текстовый маркер «[!]» вместо глифа «⚠» (тофу на части
    систем); (T1/U3-1): в сводке «лега лега» больше не дублируется."""
    from app.window import (_cell_contrast_colors, _is_dark_ui,
                            is_anomalous_margin, MainWindow)
    check(is_anomalous_margin(310.0) and not is_anomalous_margin(25.0),
          "порог is_anomalous_margin (>=100 %)")
    leg1 = SimpleNamespace(step=1, system_name="Alpha Centauri",
                           station_name="Daedalus", commodity_name="Gold",
                           buy_price=5000, sell_price=20500, volume_t=100,
                           profit_cr=1_550_000, distance_ly=4.4, hops=1,
                           time_min=5.0, note=None, contraband="ok")
    leg2 = SimpleNamespace(step=2, system_name="Sol",
                           station_name="Bush Naval Base",
                           commodity_name="Silver", buy_price=10000,
                           sell_price=10500, volume_t=100, profit_cr=50_000,
                           distance_ly=4.4, hops=1, time_min=5.0,
                           note=None, contraband="ok")
    leg3 = SimpleNamespace(step=3, system_name="Sol",
                           station_name="Abraham Station",
                           commodity_name="Gold", buy_price=20500,
                           sell_price=5000, volume_t=100,
                           profit_cr=-1_550_000, distance_ly=4.4, hops=1,
                           time_min=5.0, note=None, contraband="ok")
    best = SimpleNamespace(total_profit_cr=50_000, total_time_min=15.0,
                           cr_per_h=200_000.0, jumps_total=3,
                           systems_count=2, finished_at_anchor=True,
                           truncated=False, truncation_note=None,
                           legs=[leg1, leg2, leg3], chain_age_h=1.0)
    with _IsolatedSync():
        win = _make_window()
        try:
            win._chains = [best]
            win._chain_anchor = ("Sol", "Abraham Station")
            win._last_chain_params = {"closed": True}
            win._offers = []
            win._region_offers = []
            win._populate_chains()
            summary = win.chain_summary.text()
            check("аномальная маржа" in summary.lower() and "лега 1" in summary
                  and "310 %" in summary,
                  "F-JT-6 строка сводки: %s" % summary)
            check("лега лега" not in summary,
                  "T1/U3-1: дубль «лега лега» устранён: %s" % summary)
            tbl = win.chain_table
            step1 = tbl.item(1, 0).text()
            check(step1.startswith("[!]"),
                  "F-JT-6 маркер лега 1: %s" % step1)
            tip1 = tbl.item(1, 0).toolTip() or ""
            check("Аномальная маржа лега: 310 %" in tip1,
                  "тултип лега 1: %s" % tip1)
            check(not tbl.item(2, 0).text().startswith("[!]"),
                  "обычная лега 2 без маркера: %s" % tbl.item(2, 0).text())
            check(not tbl.item(3, 0).text().startswith("[!]"),
                  "убыточная лега возврата без маркера маржи")
            # Цвет ячейки — warn-пара текущей темы
            exp_bg, exp_fg = _cell_contrast_colors("warn",
                                                  dark=_is_dark_ui())
            check(tbl.item(1, 0).background() == exp_bg
                  and tbl.item(1, 0).foreground() == exp_fg,
                  "ячейка лега 1 — warn-пара")
            # Контраст янтарного: WCAG >= 4.5 в ОБЕИХ темах
            for dark in (True, False):
                bg, fg = _cell_contrast_colors("warn", dark=dark)
                l1, l2 = _lum(bg), _lum(fg)
                ratio = (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)
                check(ratio >= 4.5,
                      "контраст янтарного (dark=%s): %.2f >= 4.5"
                      % (dark, ratio))
        finally:
            win.close()


# ------------------- F-JT-1: мост к region-кэшу в пустом hybrid-состоянии


def test_jt1_region_bridge():
    """F-JT-1 (вердикт 01 §1.5): кнопка-мост «Регион синхронизирован — искать
    в офлайн-режиме» — только при наличии region-кэша на диске; ЧЕСТНЫЙ возраст
    в тултипе; АВТОСМЕНА режима ЗАПРЕЩЕНА (переключение — только по клику)."""
    with _IsolatedSync() as td:
        win = _make_window(economy_mode="hybrid")
        try:
            mode0 = win._settings.economy_mode
            # Кэша нет — моста нет, режим не меняется
            check(win._maybe_show_region_bridge("Sol", 30.0) is False
                  and win._empty_bridge_btn.isHidden(),
                  "кэша нет — мост скрыт")
            check(win._settings.economy_mode == mode0,
                  "F-JT-1: автосмены режима нет")
            # Кэш ЕСТЬ (устаревший — возраст всё равно честный) -> мост
            _write_cache(td, synth_cache(33.0))
            check(win._maybe_show_region_bridge("Sol", 30.0) is True
                  and not win._empty_bridge_btn.isHidden(),
                  "кэш есть — мост показан")
            tip = win._empty_bridge_btn.toolTip()
            check("собран" in tip and "33.0 ч назад" in tip,
                  "F-JT-1: ЧЕСТНЫЙ возраст кэша в тултипе: %s" % tip)
            check("офлайн" in tip.lower() or "офлайн" in
                  win._empty_bridge_btn.text().lower(),
                  "тултип/текст кнопки объясняют действие")
            check(win._settings.economy_mode == mode0,
                  "показ кнопки режим НЕ сменил")
            # Явный клик — переключение в offline + повторный поиск
            import app.window as wmod
            orig_save = wmod.save_settings
            wmod.save_settings = lambda s, path=None: None
            try:
                searched = []
                win.run_region_search = (
                    lambda *a, **k: searched.append(1))
                win._empty_region_bridge_clicked()
            finally:
                wmod.save_settings = orig_save
            check(win._settings.economy_mode == "offline",
                  "клик игрока — ЯВНОЕ переключение в offline")
            check(searched, "клик — поиск перезапущен по region-кэшу")
            check(win._empty_bridge_btn.isHidden(),
                  "кнопка скрыта после клика")
        finally:
            win.close()


# --------- F-JT-2/F-TR-4/F-JT-9(г): честные тексты пустого состояния


def test_jt2_tr4_empty_state_texts():
    """F-TR-4: ошибка онлайн-проверки БЕЗ данных не утверждает «показаны
    сохранённые данные»; F-JT-2: thin-ветка без строк — честная причина;
    F-JT-9(г): внутренней константы «max_price_age=86400» в текстах нет."""
    src = (ROOT / "app" / "window.py").read_text(encoding="utf-8")
    check("max_price_age=86400" not in src,
          "F-JT-9(г): внутренней константы в window.py нет")
    with _IsolatedSync():
        # Ветка 1: hybrid, ошибка онлайна, сохранённых данных нет
        win = _make_window(economy_mode="hybrid")
        try:
            win._quick_mode_snapshot = win._economy_mode()
            win._region_offers = []
            win._on_quick_check_finished(
                {"seq": win._quick_seq, "status": "error",
                 "detail": "URLError: нет сети (мок)"}
            )
            check(win.states.currentWidget() is win._empty_page,
                  "пустая страница")
            txt = win._empty_label.text()
            check("Онлайн-проверка не удалась" in txt
                  and "сохранённых данных нет" in txt,
                  "F-TR-4 текст: %s" % txt)
            check("Показаны сохранённые данные" not in txt,
                  "F-TR-4: нет лжи о показанных данных")
            check("86400" not in txt, "внутренних констант в тексте нет")
        finally:
            win.close()
        # Ветка 2: thin (онлайн без петель), строк нет — честная причина
        win = _make_window(economy_mode="hybrid")
        try:
            win._quick_mode_snapshot = win._economy_mode()
            win._region_offers = []
            win._on_quick_check_finished(
                {"seq": win._quick_seq, "status": "ok", "loops_items": [],
                 "stations_ok": 0, "stations_attempted": 0,
                 "verify_requested": 0, "verify_note": ""})
            txt = win._empty_label.text()
            check("онлайн-петель не найдено" in txt
                  and "сохранённых данных нет" in txt,
                  "F-JT-2 thin-пусто: %s" % txt)
            check("Показаны результаты сохранённых данных" not in txt
                  and "86400" not in txt,
                  "F-JT-2/F-JT-9(г): %s" % txt)
        finally:
            win.close()
        # Ветка 3: thin, но строки НА экране — плашка честно говорит
        # «показаны результаты сохранённых данных» (данные действительно есть)
        win = _make_window(economy_mode="hybrid")
        try:
            win._quick_mode_snapshot = win._economy_mode()
            win._region_offers = [SimpleNamespace()]
            win.states.setCurrentWidget(win._region_results_page)
            win._on_quick_check_finished(
                {"seq": win._quick_seq, "status": "ok", "loops_items": [],
                 "stations_ok": 0, "stations_attempted": 0,
                 "verify_requested": 0, "verify_note": ""})
            plate = win.quick_plate_label.text()
            check("Показаны результаты сохранённых данных" in plate,
                  "плашка при строках на экране: %s" % plate)
            check("86400" not in plate,
                  "F-JT-9(г): константы в плашке нет")
        finally:
            win.close()


# ------------------- F-TR-5: детали без обещания планет/тел


def test_tr5_no_body_promise():
    """F-TR-5 (арбитраж 9): строка «Планета/тело — нет в данных кэша»
    убрана из диалогов; при реально существующих данных строка печатается."""
    from app.window import MainWindow
    off = SimpleNamespace(
        buy_system_name="HIP 97950", buy_station_name="A",
        sell_system_name="HIP 97950", sell_station_name="B",
        distance_ly=0.0, hops=0, time_min=15.0, margin_pct=5.0,
        unit_margin_cr=10, volume_t=5, profit_cr=50, cr_per_h=200.0,
        symbol="Gold", commodity_name="Gold", category="Metals",
        source="s", data_date="2026-12-27", data_age_h=1.0,
        age_flag="fresh", legs=2)
    # v2 «Детали контракта» (региональная выдача)
    r = SimpleNamespace(offer=off, buy_price=10, sell_price=20)
    t_empty = MainWindow._region_offer_details_text(r, {})
    check("Планета/тело" not in t_empty
          and "нет в данных кэша" not in t_empty,
          "v2-детали: строки о планете нет без данных")
    t_body = MainWindow._region_offer_details_text(
        r, {"buy_body": "HIP 97950 1", "sell_body": "HIP 97950 2"})
    check("Планета/тело покупки: HIP 97950 1" in t_body
          and "Планета/тело продажи: HIP 97950 2" in t_body,
          "v2-детали: строка есть при данных")
    # v1 «Детали расчёта» (обычная ветка)
    t1 = MainWindow._offer_details_text(off, {})
    check("Планета/тело" not in t1 and "нет в данных кэша" not in t1,
          "v1-детали: строки о планете нет без данных")
    t1b = MainWindow._offer_details_text(
        off, {"buy_body": "X", "sell_body": "Y"})
    check("Планета/тело покупки: X" in t1b
          and "Планета/тело продажи: Y" in t1b,
          "v1-детали: строка есть при данных")
    # v1 cargo_sell-ветка
    off_c = SimpleNamespace(
        source="cargo_sell", sell_station_name="B", sell_system_name="Sol",
        sell_system_id64=None, unit_margin_cr=10, volume_t=5, profit_cr=50,
        commodity_name="Gold", symbol="Gold", time_min=15.0, hops=0,
        distance_ly=1.0, cr_per_h=200.0, margin_pct=100.0,
        data_date="2026-12-27", age_flag="fresh")
    tc = MainWindow._offer_details_text(off_c, {})
    check("планета/тело" not in tc and "нет в данных кэша" not in tc,
          "cargo-детали: строки о планете нет без данных")
    tcb = MainWindow._offer_details_text(off_c, {"sell_body": "Sol A"})
    check("планета/тело продажи: Sol A" in tcb,
          "cargo-детали: строка есть при данных")


def main():
    _qapp()
    test_tr1_purchase_column()
    test_tr2_age_note_appended()
    test_tr3_cache_label_refresh()
    test_jt8_corrupt_cache()
    test_jt6_chain_anomalous_margin()
    test_jt1_region_bridge()
    test_jt2_tr4_empty_state_texts()
    test_tr5_no_body_promise()
    print("OK test_window_trust_fixes: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())