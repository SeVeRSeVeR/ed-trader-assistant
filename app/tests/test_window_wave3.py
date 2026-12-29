"""Волна 3 (06B, 2026-12-28) — интеграция модулей волны 2 в app/window.py.

Покрытие (карточки A1–A4/B/C/D этапа 06B, интегратор E3):
  A1  мост «Продать найденный минерал» (mining_trade_bridge): переход с
      предзаполнением; !ok — честное сообщение БЕЗ перехода;
      anchor_available=False — переход без якоря с ПРЕДУПРЕЖДЕНИЕМ;
  A2  единый язык возраста (age_scale): тултипы колонок/меток содержат
      «Показано время» (выборочно: HEADER_HINTS, REGION/MINING/CHAIN hints,
      region_cache_label, _age_banner, chain_age_label);
  A3  laden-карточка: «С полным трюмом» + возраст Cargo.json + пометка
      «[оценка по старому Cargo.json]» для файла > 24 ч;
  A4  «Освежить цены этого маршрута» (refresh_service): offline — disabled +
      тултип «Режим без сети: обновление невозможно»; ok — плашка +
      пересчёт из возвращённых chains; discarded — «результат отброшен»;
  B   N4-2 (колонка «Возраст» лега + янтарная строка), N1-4 (колонка
      «Минерал»), N4-3 (покрытие выдачи), F-JT-7 (авто-позиция не затирает
      настройки молча), F-TR-6 (метка стартового режима);
  C   баг волны 1: AGE_COLORS красил колонку 11 (CR/час) вместо 12 (возраст);
  D   абзацы «Помощи» 19–22 с реальными именами кнопок.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python -m pytest app/tests/test_window_wave3.py -x -q

Изоляция — как в test_window_trust_fixes.py: sync_service.ROOT/STATE_FILE —
временный каталог; сеть — subprocess-заглушка (любой сетевой вызов = падение);
ED_TRADER_USER_DATA/ED_JOURNAL_DIR — временный каталог (setdefault ДО импорта
app). Живых HTTP-запросов нет; perform_route_refresh в тестах A4 — мок.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Изоляция пользовательских данных ДО импорта app.* (run_all.py выставляет
# эти переменные сам — setdefault их бережёт).
_UD_TMP = tempfile.mkdtemp(prefix="ed_wave3_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD_TMP)
_JDIR = os.path.join(_UD_TMP, "empty_journal")
os.makedirs(_JDIR, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JDIR)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Хелперы изоляции и синтетического региона — из волны 1 (единый образец)
from test_window_trust_fixes import (  # noqa: E402
    _IsolatedSync, _NetLockSubprocess, _now_iso, _pads, _com,
    check, synth_cache, wait_until, _write_cache, _make_window, _qapp)

from app import sync_service  # noqa: E402

# Зонд покрытия радиуса — глобально БЕЗ сети (как в test_window_trust_fixes)
sync_service.sphere_systems = lambda anchor, radius_ly, **kw: []

try:  # pytest-запуск: QApplication создаётся до каждого теста
    import pytest

    @pytest.fixture(autouse=True)
    def _qt_app():
        _qapp()
except ImportError:  # скриптовый запуск (run_all) — QApplication в main()
    pass


# --------------------------------------------------------------- синтетика

def _journal_dir_with_location(system: str, station: str | None = None,
                               market_id: int | None = None,
                               prefix: str = "ed_wave3_journal_") -> Path:
    """Временный каталог с журналом, содержащим событие Location."""
    d = Path(tempfile.mkdtemp(prefix=prefix))
    lines = [json.dumps({
        "timestamp": _now_iso(0.05),
        "event": "Location",
        "StarSystem": system,
        "Docked": bool(station),
        "StationName": station or "",
        "MarketID": market_id if market_id is not None else (123456789 if station else 0),
    }, ensure_ascii=False)]
    (d / "Journal.2026-12-28.log").write_text("\n".join(lines) + "\n",
                                              encoding="utf-8")
    return d


def _mining_offer(**over):
    """Синтетический MiningOffer (добыча -> сбыт есть)."""
    from app.mining_engine import MiningOffer
    base = dict(
        system_name="Alpha Centauri", planet_name="Alpha Centauri A 1",
        ring_name="Ring A", ring_type="Metallic", reserve_level="Rich",
        distance_ly=12.0, target_mineral="Painite", symbol="painite",
        hotspot_count=3, x=4.4, y=0.0, z=0.0,
        sell_station_name="Daedalus", sell_system_name="Alioth",
        sell_price=52000, sell_distance_ly=30.0, demand=1000,
        volume_t=20.0, revenue_cr=1040000.0, time_min=45.0,
        cr_per_h=1380000.0, signals=[],
        signals_updated_at=_now_iso(2.0), price_data_date=_now_iso(5.0),
        sell_jumps=3, is_res=False, player_scanned_at=None)
    base.update(over)
    return MiningOffer(**base)


def _leg(step: int, age_h: float, flag: str, system: str = "Sol",
         station: str = "Abraham Station", sid: int = 1,
         buy: int = 100, sell: int = 150, profit: int = 500):
    from app.chain_engine import ChainLeg
    return ChainLeg(step=step, system_name=system, station_id=sid,
                    station_name=station, symbol="gold",
                    commodity_name="Gold", buy_price=buy, sell_price=sell,
                    volume_t=10.0, unit_margin_cr=sell - buy,
                    profit_cr=profit, hops=2, distance_ly=10.0,
                    time_min=8.0, data_age_h=age_h, age_flag=flag,
                    data_date=_now_iso(age_h), source="test", note=None)


def _chain_offer(legs):
    from app.chain_engine import ChainOffer
    return ChainOffer(
        legs=tuple(legs),
        total_profit_cr=sum(l.profit_cr for l in legs),
        total_time_min=sum(l.time_min for l in legs),
        cr_per_h=900000.0,
        jumps_total=sum(l.hops for l in legs),
        systems_count=len({l.system_name for l in legs}),
        chain_age_h=max(l.data_age_h for l in legs),
        finished_at_anchor=True, truncated=False, truncation_note=None)


def _setup_chains(win, legs):
    """Состояние «цепочка построена» для тестов N4-2/A4 без ChainDialog."""
    win._chains = [_chain_offer(legs)]
    win._chain_anchor = ("Sol", "Abraham Station")
    win._last_chain_params = {"closed": True, "n_legs": len(legs)}
    win._last_region_params = ("Sol", 30.0)
    win._last_region = {"anchor": "Sol", "radius": 30.0,
                        "cache": synth_cache(1.0)}


def _tray_recorder(win):
    msgs = []
    win.region_tray_message.connect(lambda t, x: msgs.append((t, x)))
    return msgs


import contextlib  # noqa: E402


@contextlib.contextmanager
def _env_journal(d):
    """ED_JOURNAL_DIR -> временный каталог на время теста (restore после).
    Работает и в pytest, и в скриптовом запуске run_all (без fixtures)."""
    old = os.environ.get("ED_JOURNAL_DIR")
    os.environ["ED_JOURNAL_DIR"] = str(d)
    try:
        yield Path(d)
    finally:
        if old is None:
            os.environ.pop("ED_JOURNAL_DIR", None)
        else:
            os.environ["ED_JOURNAL_DIR"] = old


@contextlib.contextmanager
def _patched(obj, name, value):
    """Ручная замена атрибута модуля/класса с restore (без monkeypatch —
    тесты запускаются и скриптом через run_all)."""
    old = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield value
    finally:
        setattr(obj, name, old)


class _FakeMsgBox:
    """Заглушка QMessageBox (запись вызовов; переходов не выполняет)."""
    calls = []

    @staticmethod
    def warning(parent, title, text, *a, **kw):
        _FakeMsgBox.calls.append(("warning", title, text))
        return 0

    @staticmethod
    def information(parent, title, text, *a, **kw):
        _FakeMsgBox.calls.append(("information", title, text))
        return 0

    @staticmethod
    def question(parent, title, text, *a, **kw):
        _FakeMsgBox.calls.append(("question", title, text))
        return 0


# ------------------------------------------------------------------- A1

def test_bridge_mine_sell_transition():
    """A1: мост переносит на «Поиск контрактов»: якорь = система сбыта из
    журнала, точные цифры сбыта в заметке; режим вкладки — «От текущей
    точки»; автосмены режима экономики нет."""
    jdir = _journal_dir_with_location("Alioth", "Daedalus")
    with _env_journal(jdir), _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            tray = _tray_recorder(win)
            # Сентинель: якорь до моста — другая система (иначе старт-чтение
            # журнала само поставило бы «Alioth» и проверка ничего не ловила)
            was = win._loading_filters
            win._loading_filters = True
            try:
                win.region_anchor_combo.setCurrentText("Sol")
            finally:
                win._loading_filters = was
            anchor_before = win.region_anchor_combo.currentText()
            check(anchor_before == "Sol",
                  "сентинель якоря установлен: %s" % anchor_before)
            from PySide6.QtWidgets import QDialog
            d = QDialog(win)
            win._mine_sell_bridge(_mining_offer(), d)
            check(win.region_anchor_combo.currentText() == "Alioth",
                  "якорь = система сбыта из журнала: %s"
                  % win.region_anchor_combo.currentText())
            note = win.region_note_label.text()
            check("Painite" in note and "Alioth" in note
                  and "CR/т" in note,
                  "заметка несёт товар/сбыт/цифры: %s" % note)
            check("ПРЕДУПРЕЖДЕНИЕ" not in note,
                  "при прочитанном якоре предупреждения нет")
            check(win.tabs.currentWidget() is win.search_tab,
                  "переход на вкладку «Поиск контрактов»")
            check(win.search_mode_region_rb.isChecked(),
                  "режим вкладки — «От текущей точки»")
            check(win._settings.economy_mode == "offline",
                  "режим экономики НЕ переключён автоматически")
            check(any("Мост" in t for t, _ in tray),
                  "системное сообщение трея: %s" % tray)
        finally:
            win.close()


def test_bridge_no_sell_no_transition():
    """A1: пустой сбыт (!ok) — честное сообщение, переход НЕ выполняется."""
    jdir = _journal_dir_with_location("Alioth", "Daedalus")
    import app.window as wmod
    _FakeMsgBox.calls.clear()
    with _env_journal(jdir), _patched(wmod, "QMessageBox", _FakeMsgBox), \
            _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            tab_before = win.tabs.currentWidget()
            anchor_before = win.region_anchor_combo.currentText()
            from PySide6.QtWidgets import QDialog
            d = QDialog(win)
            win._mine_sell_bridge(_mining_offer(sell_system_name=""), d)
            check(_FakeMsgBox.calls and _FakeMsgBox.calls[-1][0] == "warning",
                  "честное предупреждение показано: %s" % _FakeMsgBox.calls)
            check("невозможна" in _FakeMsgBox.calls[-1][2].lower()
                  or "не выполняется" in _FakeMsgBox.calls[-1][2],
                  "текст объясняет причину: %s" % _FakeMsgBox.calls[-1][2])
            check(win.tabs.currentWidget() is tab_before,
                  "перехода нет (вкладка не сменилась)")
            check(win.region_anchor_combo.currentText() == anchor_before,
                  "якорь не тронут")
        finally:
            win.close()


def test_bridge_no_anchor_warns():
    """A1: журнал без позиции — переход БЕЗ смены якоря + ПРЕДУПРЕЖДЕНИЕ."""
    empty = Path(tempfile.mkdtemp(prefix="ed_wave3_empty_j_"))
    with _env_journal(empty), _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            was = win._loading_filters
            win._loading_filters = True
            try:
                win.region_anchor_combo.setCurrentText("Sol")
            finally:
                win._loading_filters = was
            from PySide6.QtWidgets import QDialog
            d = QDialog(win)
            win._mine_sell_bridge(_mining_offer(), d)
            note = win.region_note_label.text()
            check("ПРЕДУПРЕЖДЕНИЕ" in note,
                  "переход без якоря помечен предупреждением: %s" % note)
            check(win.region_anchor_combo.currentText() == "Sol",
                  "якорь НЕ изменён: %s" % win.region_anchor_combo.currentText())
            check(win.tabs.currentWidget() is win.search_tab,
                  "переход на вкладку поиска всё равно выполнен")
        finally:
            win.close()


# ------------------------------------------------------------------- A2

def test_age_tooltips_unified_language():
    """A2 (выборочно): тултипы возраста — единый язык age_scale
    («Показано время: ...»), пороги 6/24 ч."""
    import app.window as wmod
    check("Показано время" in wmod.HEADER_HINTS[9],
          "v1 колонка «Возраст данных»: %s" % wmod.HEADER_HINTS[9])
    check("Показано время" in wmod.REGION_HEADER_HINTS[12],
          "регион колонка 12: %s" % wmod.REGION_HEADER_HINTS[12])
    check("Показано время" in wmod.MINING_HEADER_HINTS[9],
          "добыча колонка 9: %s" % wmod.MINING_HEADER_HINTS[9])
    check(wmod.CHAIN_COLUMNS[10] == "Возраст",
          "цепочки: колонка 10 «Возраст»: %s" % (wmod.CHAIN_COLUMNS,))
    check("Пороги" in wmod.AGE_THRESHOLD_NOTE
          and "<6" in wmod.AGE_THRESHOLD_NOTE.replace("≤", "<")
          and "24" in wmod.AGE_THRESHOLD_NOTE,
          "пороги 6/24 ч в примечании: %s" % wmod.AGE_THRESHOLD_NOTE)


def test_age_tooltips_window_labels():
    """A2: тултипы меток возраста в окне (регион-кэш, баннер, возраст
    цепочки) — «Показано время»."""
    with _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            check("Показано время" in win.region_cache_label.toolTip(),
                  "region_cache_label: %s" % win.region_cache_label.toolTip())
            check("время синхронизации региона"
                  in win.region_cache_label.toolTip(),
                  "источник region_cache_label = синк региона")
            check("Показано время" in win._age_banner.toolTip(),
                  "_age_banner: %s" % win._age_banner.toolTip())
            check("Показано время" in win.chain_age_label.toolTip(),
                  "chain_age_label: %s" % win.chain_age_label.toolTip())
        finally:
            win.close()


# ------------------------------------------------------------------- C + N4-3

def test_region_age_column_and_coverage():
    """C: AGE_COLORS красит колонку 12 «Возраст данных», НЕ колонку 11
    (CR/час); N4-3: индикатор покрытия выдачи."""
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
            check(tbl.rowCount() >= 1, "есть строки выдачи")
            row = 0
            age_item = tbl.item(row, 12)
            cr_item = tbl.item(row, 11)
            check(age_item is not None and cr_item is not None,
                  "ячейки 11/12 существуют")
            from PySide6.QtCore import Qt
            from app.window import AGE_COLORS
            fg = age_item.foreground()
            check(fg.style() == Qt.BrushStyle.SolidPattern
                  and fg.color().name() == AGE_COLORS["fresh"],
                  "колонка 12 окрашена в цвет возраста (fresh): %s"
                  % fg.color().name())
            check("Показано время" in age_item.toolTip(),
                  "тултип возраста колонки 12: %s" % age_item.toolTip())
            fg11 = cr_item.foreground()
            check(fg11.style() != Qt.BrushStyle.SolidPattern,
                  "колонка 11 (CR/час) НЕ окрашена в цвет возраста: style %s"
                  % fg11.style())
            cov = win.region_coverage_label
            check(not cov.isHidden()
                  and "Покрытие текущей выдачи" in cov.text(),
                  "покрытие выдачи: %s" % cov.text())
            check("систем" in cov.text(),
                  "покрытие оперирует системами: %s" % cov.text())
        finally:
            win.close()


# ------------------------------------------------------------------- N1-4/N4-10

def test_mining_columns_mineral_and_dates():
    """N1-4: колонка «Минерал» (индекс 10, В КОНЕЦ); N4-10: колонка дат
    «Скан кольца / Цена рынка сбыта» с тултипом источников."""
    with _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            import app.window as wmod
            check(wmod.MINING_COLUMNS[10] == "Минерал",
                  "MINING_COLUMNS[10]: %s" % (wmod.MINING_COLUMNS,))
            check(len(wmod.MINING_COLUMNS) == 11,
                  "добыта ровно 11 колонок: %d" % len(wmod.MINING_COLUMNS))
            win._mining_offers = [_mining_offer()]
            win._populate_mining_results()
            tbl = win.mining_table
            check(tbl.columnCount() == 11,
                  "таблица: 11 колонок: %d" % tbl.columnCount())
            check(tbl.item(0, 10).text() == "Painite",
                  "ячейка минерала: %s" % tbl.item(0, 10).text())
            tip10 = tbl.item(0, 10).toolTip()
            check("автоматически" in tip10 or "Минерал" in tip10,
                  "тултип минерала: %s" % tip10)
            cell9 = tbl.item(0, 9).text()
            check("Скан кольца:" in cell9 and "Цена рынка сбыта:" in cell9,
                  "две подстроки дат: %s" % cell9)
            check("Показано время" in tbl.item(0, 9).toolTip(),
                  "тултип колонки дат — единый язык возраста")
        finally:
            win.close()


# ------------------------------------------------------------------- N4-2

def test_chain_age_column_and_stale_row():
    """N4-2: колонка «Возраст» лега (цвет + тултип) и янтарная строка для
    лег с устаревшими ценами — с подсказкой про кнопку обновления."""
    with _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            legs = [_leg(1, 1.0, "fresh"), _leg(2, 30.0, "stale",
                                                system="Alpha Centauri",
                                                station="Daedalus", sid=2)]
            _setup_chains(win, legs)
            win._populate_chains()
            tbl = win.chain_table
            # N5 (волна C 2026-12-29): колонка «Топливо, т» добавлена В КОНЕЦ
            # EXEC-P2 (major batch 2026-12-29): после неё — «Риск» (12),
            # индексы 0–11 не сдвинуты.
            check(tbl.columnCount() == 13,
                  "таблица лег: 13 колонок (12 + «Риск» EXEC-P2): %d"
                  % tbl.columnCount())
            hdr10 = tbl.horizontalHeaderItem(10)
            check(hdr10 is not None and "Возраст" in hdr10.text(),
                  "заголовок 10: %s" % (hdr10.text() if hdr10 else None))
            # строка 0 — Старт, строка 1 — лег 1 (fresh), строка 2 — лег 2 (stale)
            age1 = tbl.item(1, 10)
            age2 = tbl.item(2, 10)
            check(age1 is not None and "свежие" in age1.text(),
                  "возраст лега 1 (fresh): %s" % (age1.text() if age1 else None))
            check("Показано время" in age2.toolTip(),
                  "тултип возраста лега: %s" % age2.toolTip())
            from PySide6.QtCore import Qt
            from app.window import AGE_COLORS
            fg = age2.foreground()
            check(fg.style() == Qt.BrushStyle.SolidPattern
                  and fg.color().name() == AGE_COLORS["stale"],
                  "цвет stale лега: %s" % fg.color().name())
            stale_lbl = win.chain_stale_label
            check(not stale_lbl.isHidden()
                  and "посчитан" in stale_lbl.text(),
                  "янтарная строка показана: %s" % stale_lbl.text())
            check("Освежить цены этого маршрута" in stale_lbl.text(),
                  "подсказка про кнопку обновления в янтарной строке")
            check(stale_lbl.styleSheet().find("d9b36c") >= 0
                  or "#d9b36c" in stale_lbl.styleSheet(),
                  "янтарный цвет строки: %s" % stale_lbl.styleSheet())
        finally:
            win.close()


# ------------------------------------------------------------------- A4

def test_refresh_button_offline_disabled():
    """A4: offline — кнопка disabled с честным тултипом; без цепочки —
    disabled; с цепочкой в hybrid — активна."""
    with _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            _setup_chains(win, [_leg(1, 1.0, "fresh")])
            win._update_chain_refresh_btn()
            btn = win.chain_refresh_btn
            check(not btn.isEnabled(),
                  "offline: кнопка выключена")
            check(btn.toolTip() == "Режим без сети: обновление невозможно.",
                  "offline-тултип: %s" % btn.toolTip())
            win._settings.economy_mode = "hybrid"
            win._update_chain_refresh_btn()
            check(btn.isEnabled(),
                  "hybrid с цепочкой: кнопка активна")
            check("Spansh" in btn.toolTip(),
                  "рабочий тултип упоминает Spansh: %s" % btn.toolTip())
            win._chains = []
            win._update_chain_refresh_btn()
            check(not btn.isEnabled(),
                  "без цепочки: кнопка выключена")
            check("после построения" in btn.toolTip(),
                  "тултип без цепочки: %s" % btn.toolTip())
        finally:
            win.close()


def test_refresh_ok_recalculates():
    """A4: ok — плашка из plate, chains из ответа заменяют старые, кнопка
    снова активна; кэш региона обновлён."""
    from app import refresh_service

    def fake_refresh(anchor, radius_ly, legs, *, economy_mode=None, cfg=None,
                     get_mode=None, spawn=None, now=None, timeout_s=None):
        return {
            "status": "ok",
            "plate": "Цены лег обновлены: 2 из 2 рынков (Spansh, "
                     "2026-12-28T12:00:00Z); остальные — из базы "
                     "(возраст до 3 ч)",
            "markets_ok": 2, "markets_total": 2,
            "chains": [_chain_offer([_leg(1, 0.2, "fresh")])],
            "cache": synth_cache(0.2), "detail": "", "duration_s": 0.01,
        }

    with _patched(refresh_service, "perform_route_refresh", fake_refresh), \
            _IsolatedSync():
        win = _make_window(economy_mode="hybrid")
        try:
            _setup_chains(win, [_leg(1, 1.0, "fresh")])
            win._last_chain_cfg = None
            win._update_chain_refresh_btn()
            check(win.chain_refresh_btn.isEnabled(),
                  "кнопка активна до запуска")
            win._route_refresh_clicked()
            check(wait_until(lambda: not win._route_refresh_running,
                             timeout=15), "воркер обновления завершился")
            lbl = win.chain_refresh_label
            check(not lbl.isHidden()
                  and "Цены лег обновлены" in lbl.text(),
                  "плашка результата: %s" % lbl.text())
            check(len(win._chains) == 1
                  and win._chains[0].chain_age_h == 0.2,
                  "цепочки заменены на пересчитанные: %s"
                  % [c.chain_age_h for c in win._chains])
            check(win.chain_refresh_btn.isEnabled(),
                  "кнопка разблокирована в finally")
            check(win._last_region is not None
                  and win._last_region["anchor"] == "Sol",
                  "кэш региона сохранён в _last_region")
        finally:
            win.close()


def test_refresh_discarded_on_mode_change():
    """A4: check-and-discard — статус discarded: «результат отброшен»,
    цепочки НЕ заменены."""
    from app import refresh_service

    def fake_refresh(*a, **kw):
        return {
            "status": "discarded", "plate": None, "markets_ok": 1,
            "markets_total": 2, "chains": None, "cache": None,
            "detail": "режим экономики сменился (hybrid -> offline) во "
                      "время обновления — результат отброшен, кэш не "
                      "записан",
            "duration_s": 0.01,
        }

    with _patched(refresh_service, "perform_route_refresh", fake_refresh), \
            _IsolatedSync():
        win = _make_window(economy_mode="hybrid")
        try:
            legs = [_leg(1, 1.0, "fresh")]
            _setup_chains(win, legs)
            old_chain = win._chains[0]
            win._route_refresh_clicked()
            check(wait_until(lambda: not win._route_refresh_running,
                             timeout=15), "воркер завершился")
            check("отброшен" in win.chain_refresh_label.text(),
                  "плашка discarded: %s" % win.chain_refresh_label.text())
            check(len(win._chains) == 1 and win._chains[0] is old_chain,
                  "цепочки не тронуты (тот же объект)")
            check(win.chain_refresh_btn.isEnabled(),
                  "кнопка разблокирована")
        finally:
            win.close()


# ------------------------------------------------------------------- A3

def test_laden_jump_card_cargo_age():
    """A3: строка «С полным трюмом» — возраст Cargo.json; старый файл
    (>24 ч) — пометка «[оценка по старому Cargo.json]»; нет Cargo.json —
    строка не строится."""
    jdir = Path(tempfile.mkdtemp(prefix="ed_wave3_cargo_"))
    cargo = {"timestamp": _now_iso(30.0), "Count": 30,
             "Inventory": [{"Name": "gold", "Count": 30}]}
    (jdir / "Cargo.json").write_text(json.dumps(cargo), encoding="utf-8")
    os.environ["ED_JOURNAL_DIR"] = str(jdir)
    try:
        from app.window import MainWindow  # noqa: F401 — проверка импорта
        with _IsolatedSync():
            win = _make_window(economy_mode="offline")
            try:
                txt = win._fit_laden_jump_text("Adder", None, 60.0)
                check(txt is not None and "С полным трюмом" in txt,
                      "laden-строка построена: %s" % txt)
                check("30 т" in txt or "30,0" in txt,
                      "объём груза в строке: %s" % txt)
                check("возраст Cargo.json" in txt.lower()
                      or "Cargo.json" in txt,
                      "возраст файла упомянут: %s" % txt)
                check("[оценка по старому Cargo.json]" in txt,
                      "старый файл (>24 ч) помечен: %s" % txt)
            finally:
                win.close()
    finally:
        os.environ["ED_JOURNAL_DIR"] = _JDIR

    # Свежий файл — без пометки «старый»
    cargo2 = dict(cargo, timestamp=_now_iso(1.0))
    (jdir / "Cargo.json").write_text(json.dumps(cargo2), encoding="utf-8")
    os.environ["ED_JOURNAL_DIR"] = str(jdir)
    try:
        with _IsolatedSync():
            win = _make_window(economy_mode="offline")
            try:
                txt = win._fit_laden_jump_text("Adder", None, 60.0)
                check(txt is not None and "С полным трюмом" in txt,
                      "laden-строка (свежий Cargo.json): %s" % txt)
                check("[оценка по старому" not in txt,
                      "свежий файл не помечен как старый: %s" % txt)
            finally:
                win.close()
    finally:
        os.environ["ED_JOURNAL_DIR"] = _JDIR


# ------------------------------------------------------------------- F-JT-7

def test_auto_position_no_silent_disk_overwrite():
    """F-JT-7: авто-слежение НЕ переписывает молча файл настроек (авто-путь
    не вызывает save_settings — шаблон на диске сохраняется); положение
    сессии следует за игрой (заявленная функция галочки) и видно (метки +
    трей-сообщение); ручное чтение пишет и сохраняет как раньше."""
    import app.window as wmod
    import app.journal_tracker as jt
    with _IsolatedSync():
        win = _make_window(economy_mode="offline", player_system="Sol")
        saves: list = []
        orig_save = wmod.save_settings
        orig_read = jt.read_current_location
        wmod.save_settings = lambda s_, path=None: saves.append(s_)
        try:
            loc = {"system": "Alpha Centauri", "station": None,
                   "docked": False, "market_id": None, "event": "FSDJump",
                   "timestamp": _now_iso(0.1)}
            jt.read_current_location = lambda journal_dir=None: dict(loc)
            tray = _tray_recorder(win)
            win._poll_journal_location()  # авто-путь
            check(win._settings.player_system == "Alpha Centauri",
                  "положение сессии следует за игрой: %s"
                  % win._settings.player_system)
            check(not saves,
                  "авто-путь НЕ пишет файл настроек: %s" % saves)
            check("Alpha Centauri" in win.journal_status_label.text(),
                  "позиция показана в статусе: %s"
                  % win.journal_status_label.text())
            check("Alpha Centauri" in win.game_pos_label.text(),
                  "позиция показана в метке: %s" % win.game_pos_label.text())
            check(len(tray) == 1 and "Alpha Centauri" in tray[0][1]
                  and "не переписан" in tray[0][1],
                  "смена системы видна (трей): %s" % tray)
            # Повторный тик с той же системой — положение не меняется,
            # сообщений нет
            win._poll_journal_location()
            check(len(tray) == 1,
                  "повторный тик не дублирует сообщение: %s" % tray)
            # Ручное чтение («Из игры») — пишет и сохраняет как раньше
            win._read_and_apply_journal(manual=True, save=True)
            check(saves,
                  "ручное чтение сохраняет настройки: %s" % len(saves))
            check(win._settings.player_system == "Alpha Centauri",
                  "ручное чтение: положение в настройках: %s"
                  % win._settings.player_system)
        finally:
            wmod.save_settings = orig_save
            jt.read_current_location = orig_read
            win.close()


# ------------------------------------------------------------------- F-JT-3

def test_ft_default_anchor_from_journal():
    """F-JT-3: точка отсчёта плана закупки по умолчанию — позиция журнала;
    нет журнала — честная подсказка про настройку."""
    jdir = _journal_dir_with_location("Alioth", "Daedalus", market_id=42)
    with _env_journal(jdir), _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            check(win.ft_anchor_combo.currentText() == "Alioth",
                  "якорь плана = позиция журнала: %s"
                  % win.ft_anchor_combo.currentText())
            check("позиция из журнала" in win.ft_plan_status_label.text(),
                  "подсказка о журнале: %s"
                  % win.ft_plan_status_label.text())
        finally:
            win.close()

    empty = Path(tempfile.mkdtemp(prefix="ed_wave3_empty_j2_"))
    with _env_journal(empty), _IsolatedSync():
        win = _make_window(economy_mode="offline", player_system="Sol")
        try:
            check("Журнал не найден" in win.ft_plan_status_label.text(),
                  "нет журнала — честная подсказка: %s"
                  % win.ft_plan_status_label.text())
            check("Sol" in win.ft_plan_status_label.text(),
                  "подсказка называет сохранённую систему: %s"
                  % win.ft_plan_status_label.text())
        finally:
            win.close()


# ------------------------------------------------------------------- F-TR-6

def test_mode_note_startup():
    """F-TR-6: при региональном режиме UI — честная метка, что автопоиск
    при старте выполнил ОБЫЧНЫЙ поиск; при v1-режиме метка пуста."""
    with _IsolatedSync():
        win = _make_window(economy_mode="offline", search_ui_mode="region")
        try:
            check("ОБЫЧНЫЙ поиск" in win.mode_note_label.text(),
                  "метка стартового режима: %s" % win.mode_note_label.text())
            check("Лучшие контракты отсюда" in win.mode_note_label.text(),
                  "метка указывает кнопку регионального поиска")
            win.search_mode_v1_rb.setChecked(True)
            check(win.mode_note_label.text() == "",
                  "v1-режим: метка пуста: %r" % win.mode_note_label.text())
        finally:
            win.close()


# ------------------------------------------------------------------- D

def test_help_topics_wave3():
    """D: абзацы «Помощи» 19–22 — с РЕАЛЬНЫМИ именами новых кнопок."""
    with _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            titles = [t for t, _ in win._help_topics]
            joined = "\n".join("%s\n%s" % (t, x)
                               for t, x in win._help_topics)
            check(any("Продать найденный минерал" in t for t in titles),
                  "тема про кнопку добычи: %s" % titles[-4:])
            check("Продать найденный минерал" in joined,
                  "абзац 19 указывает реальную кнопку")
            check("Освежить цены этого маршрута" in joined,
                  "абзац 20 указывает реальную кнопку")
            check("Режим без сети: обновление невозможно" in joined,
                  "абзац 20 описывает offline-поведение")
            check("check-and-discard" in joined or "отбрасывается" in joined,
                  "абзац 20 описывает отбрасывание при смене режима")
            check("Показано время" in joined or "какое время" in joined,
                  "абзац 21 о едином языке возраста")
            check("Cargo.json" in joined,
                  "абзац 22 о дальностях упоминает Cargo.json")
            check("[оценка по старому Cargo.json]" in joined,
                  "абзац 22 о пометке старого файла")
            check("FSD SCO-оптимизирован" in joined,
                  "абзац 22 о SCO-маркере")
        finally:
            win.close()


if __name__ == "__main__":
    import inspect
    import test_window_trust_fixes as _twf
    _qapp()
    fails = 0
    skipped = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            if inspect.signature(fn).parameters:
                # тесты с pytest-фикстурами (monkeypatch) — только pytest
                skipped += 1
                print("SKIP %s (требует pytest-фикстуры)" % name)
                continue
            try:
                fn()
                print("OK  %s" % name)
            except Exception as exc:  # noqa: BLE001
                fails += 1
                print("FAIL %s: %s" % (name, exc))
    print("Итого проверок: %d, провалено: %d, пропущено (pytest-only): %d"
          % (_twf.CHECKS, fails, skipped))
    sys.exit(1 if fails else 0)