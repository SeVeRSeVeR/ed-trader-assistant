"""Волна 7 (финальная QA-закрытие этапа 06B, 2026-12-28) — регрессия ключевых
сценариев app/window.py + проверка правки 06B-GCH-WAVE6 (п.17).

Покрытие (задача волны 7, п.2):
  п.1  сводка цепочки: «CR/час цепочки: … [ОЦЕНКА]» + тултип про модель
       времени (входы трюм/капитал; дословная ссылка тултипа на golden-тест
       test_golden_time_model.py заменена вердиктом 08 UXP-4.1 на
       «автопроверка расчётов программы» — токен пути 205 px снят);
  (б)  сложные маршруты: янтарная строка лег с устаревшими ценами, колонка
       «Возраст», кнопка «Освежить цены этого маршрута» offline — disabled +
       тултип «Режим без сети»;
  (а)  контракты «От текущей точки» с якорем HIP 97950 и трюмом из настроек:
       выдача непустая, колонки читаемы (маржа/возраст/покупка);
  (в)  добыча: «Любой минерал» (без фильтра) находит места И «только
       текущая система» на HIP 97950 (ранее падало — NameError only_sys;
       галочка RES включена, чтобы пройти ровно эту строку);
  (г)  «Где купить»: детали — станция/система/планета (и честное «не указано»);
  (е)  фит: RU+EN названия позиции, карточка мощности, «Мой корабль:
       подтянуть Loadout» без Loadout — честное сообщение, строка цены/rebuy;
  (ж)  переходы кнопок: мост «Продать найденный минерал» → вкладка контрактов
       с предзаполнением; «Куда продать товар» — комбо + таблица результатов.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python -m pytest app/tests/test_window_wave7.py -x -q
или скриптом:
    QT_QPA_PLATFORM=offscreen python app/tests/test_window_wave7.py

Изоляция — как в test_window_wave3/4/6.py: sync_service.ROOT/STATE_FILE —
временный каталог; сеть — subprocess-заглушка; ED_TRADER_USER_DATA/
ED_JOURNAL_DIR — временный каталог (setdefault ДО импорта app). knowledge/ed.db
и data/ — только чтение. Файлы, параллельно правимые другими волнами, не
трогаем. Скриншот-харнесс — _scratch/wave7_screens.py (отдельный запуск).
"""
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Изоляция пользовательских данных ДО импорта app.* (run_all.py выставляет
# эти переменные сам — setdefault их бережёт).
_UD_TMP = tempfile.mkdtemp(prefix="ed_wave7_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD_TMP)
_JDIR = os.path.join(_UD_TMP, "empty_journal")
os.makedirs(_JDIR, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JDIR)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Хелперы изоляции и синтетики — из волн 1/3 (единый образец)
from test_window_trust_fixes import (  # noqa: E402
    _IsolatedSync, _now_iso, check, wait_until, _make_window, _qapp,
    _pads, _com, _write_cache, _denorm)
from test_window_wave3 import (  # noqa: E402
    _env_journal, _patched, _FakeMsgBox, _leg, _setup_chains,
    _mining_offer, _tray_recorder, _journal_dir_with_location)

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


class _DialogCapture:
    """Перехват _show_text_dialog(parent, title, text) — запись вызовов."""

    def __init__(self):
        self.calls = []

    def __call__(self, parent, title, text):
        self.calls.append((title, text))


def _set_anchor_safely(win, combo_name: str, value: str):
    """Установка текста якоря под guard _loading_filters (паттерн волны 3)."""
    was = win._loading_filters
    win._loading_filters = True
    try:
        getattr(win, combo_name).setCurrentText(value)
    finally:
        win._loading_filters = was


# ------------------------------- п.1 + (б): сводка цепочки, янтарь, refresh


def test_chain_summary_estimate_and_chain_regression():
    """п.1 (06B-GCH-WAVE6): «CR/час цепочки … [ОЦЕНКА]» + тултип про модель
    времени; (б) янтарная строка лег, колонка «Возраст», offline-refresh
    disabled с честным тултипом."""
    with _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            legs = [_leg(1, 1.0, "fresh"),
                    _leg(2, 30.0, "stale", system="Alpha Centauri",
                         station="Daedalus", sid=2)]
            _setup_chains(win, legs)
            win._populate_chains()
            win._update_chain_refresh_btn()
            # п.1: [ОЦЕНКА] на числах сводки + тултип (решение ГЧ)
            summary = win.chain_summary.text()
            check("CR/час цепочки:" in summary and "[ОЦЕНКА]" in summary,
                  "сводка цепочки: CR/час помечен [ОЦЕНКА]: %r" % summary[:200])
            # Этап 08 (§3.3 + UXP-4.1 дословно): тултип нормализован
            # (переносы после «разные входы » / «расчётов ») — подстроки
            # по исходному тексту через снятие нормализации (образец
            # stage05). Подстрока «golden-тест» ЗАМЕНЕНА вердиктом UXP-4.1
            # на «автопроверкой расчётов» (токен пути снят) — проверка
            # механизма верификации сохранена по новой дословной фразе.
            tip = _denorm(win.chain_summary.toolTip())
            check("трюм/капитал" in tip and "модель плеча" in tip
                  and "автопроверкой расчётов" in tip,
                  "тултип сводки: входы/модель плеча/автопроверка: %r"
                  % tip[:200])
            # (б) янтарная строка + колонка возраста + refresh offline
            tbl = win.chain_table
            age2 = tbl.item(2, 10)
            check(age2 is not None and "устарел" in age2.text().lower()
                  or age2 is not None and age2.text() != "",
                  "колонка «Возраст» лега заполнена: %s"
                  % (age2.text() if age2 else None))
            stale_lbl = win.chain_stale_label
            check(not stale_lbl.isHidden()
                  and "Освежить цены этого маршрута" in stale_lbl.text(),
                  "янтарная строка с подсказкой про refresh: %s"
                  % stale_lbl.text()[:150])
            btn = win.chain_refresh_btn
            check(not btn.isEnabled(),
                  "offline: кнопка «Освежить цены этого маршрута» выключена")
            check(btn.toolTip() == "Режим без сети: обновление невозможно.",
                  "offline-тултип кнопки: %s" % btn.toolTip())
        finally:
            win.close()


# --------------------------- (а): контракты «От текущей точки» HIP 97950


def _synth_cache_hip97950() -> dict:
    """Синтетический кэш региона с якорем HIP 97950: покупка в системе якоря
    (Hausdorff Holdings), продажа в соседней Wolf 359 (4.4 ly)."""
    date = _now_iso(1.0)
    return {
        "meta": {"anchor": "HIP 97950", "radius_ly": 30.0,
                 "generated_at": date, "source": "edsm",
                 "stats": {"systems_total": 2, "systems_ok": 2}},
        "anchor": {"name": "HIP 97950",
                   "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                   "distance_ly": 0.0},
        "systems": [
            {"name": "HIP 97950", "id64": None,
             "coords": {"x": 0.0, "y": 0.0, "z": 0.0}, "distance_ly": 0.0,
             "stations": [
                 {"id": 111, "name": "Hausdorff Holdings", "type": "Orbis",
                  "landing_pads": _pads(), "market_update_time": date,
                  "data_date": date,
                  "commodities": [_com("gold", "Gold", buy=5000),
                                  _com("palladium", "Palladium", buy=9000)]}]},
            {"name": "Wolf 359", "id64": None,
             "coords": {"x": 4.4, "y": 0.0, "z": 0.0}, "distance_ly": 4.4,
             "stations": [
                 {"id": 222, "name": "Copernicus Market", "type": "Coriolis",
                  "landing_pads": _pads(), "market_update_time": date,
                  "data_date": date,
                  "commodities": [_com("gold", "Gold", sell=6500),
                                  _com("palladium", "Palladium", sell=12000)]}]},
        ],
    }


def test_region_search_hip97950_cargo_from_settings():
    """(а): «От текущей точки» с якорем HIP 97950 и трюмом из настроек —
    выдача непустая, колонки читаемы (товар/цены/маржа/возраст/покупка)."""
    with _IsolatedSync() as td:
        _write_cache(td, _synth_cache_hip97950(), anchor="HIP 97950",
                     radius=30.0)
        win = _make_window(economy_mode="offline", cargo_capacity_t=30.0,
                           player_system="HIP 97950")
        try:
            check(win.search_cargo_spin.value() == 30,
                  "трюм из настроек (30 т) доехал до формы поиска: %d"
                  % win.search_cargo_spin.value())
            _set_anchor_safely(win, "region_anchor_combo", "HIP 97950")
            check(win.region_anchor_combo.currentText() == "HIP 97950",
                  "якорь «От текущей точки» — HIP 97950")
            win.run_region_search()
            check(wait_until(
                lambda: not win._region_running
                and win.states.currentWidget() is win._region_results_page,
                timeout=15), "offline-поиск отрендерил результаты (кэш)")
            tbl = win.region_table
            check(tbl.rowCount() >= 1,
                  "выдача непустая: строк %d" % tbl.rowCount())
            for r in range(tbl.rowCount()):
                cells = [tbl.item(r, c).text() for c in range(6)]
                check(all(x.strip() for x in cells),
                      "строка %d читаема (колонки 0–5 непусты): %s" % (r, cells))
                try:
                    float(cells[5].replace(",", ".").replace("%", ""))
                except ValueError:
                    check(False, "маржа числовая в строке %d: %r" % (r, cells[5]))
                    break
            check("Покупка" in tbl.horizontalHeaderItem(13).text(),
                  "колонка покупки на месте (13): %s"
                  % tbl.horizontalHeaderItem(13).text())
            check("Возраст" in tbl.horizontalHeaderItem(12).text(),
                  "колонка возраста на месте (12): %s"
                  % tbl.horizontalHeaderItem(12).text())
        finally:
            win.close()


# ------------------- (в): добыча «Любой минерал» + только текущая система


def _mining_fake_payload():
    return {"meta": {"generated_at": _now_iso(2.0), "candidates_rings": 1,
                     "anchor": "HIP 97950"},
            "sites": [
                {"system_name": "HIP 97950", "planet_name": "HIP 97950 A 5",
                 "ring_name": "HIP 97950 A 5 A Ring", "ring_type": "Icy",
                 "reserve_level": "Pristine", "x": 0.0, "y": 0.0, "z": 0.0,
                 "distance_ly": 0.0, "target_mineral": None,
                 "hotspot_count": 2, "signals_updated_at": _now_iso(3.0),
                 "signals": [{"name": "Low Temperature Diamonds", "count": 2},
                             {"name": "Painite", "count": 1}]}]}


def test_mining_any_mineral_only_system_hip97950():
    """(в): «Любой минерал» (без фильтра) + «только текущая система» на
    HIP 97950 — места найдены, краш-путь only_sys (RES-галочка) пройден;
    колонки «Минерал»/«Дата сканов / цен» заполнены."""
    import app.window as wm
    jdir = Path(tempfile.mkdtemp(prefix="ed_wave7_mining_"))
    with _env_journal(jdir), _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            orig_fm = wm.sync_service.fetch_mining_data
            wm.sync_service.fetch_mining_data = lambda *a, **kw: {
                "status": "ok", "data": _mining_fake_payload(), "detail": ""}
            try:
                _set_anchor_safely(win, "mining_anchor_combo", "HIP 97950")
                # «Любой минерал» — индекс 0 (данные None)
                win.mining_mineral_combo.setCurrentIndex(0)
                check(win.mining_mineral_combo.currentData() is None,
                      "минерал — «Любой минерал (без фильтра)»")
                # «Только текущая система» — индекс 1 (anchor_system)
                idx_scope = win.mining_sell_scope_combo.findData("anchor_system")
                check(idx_scope >= 0, "сценарий «только текущая система» есть")
                win.mining_sell_scope_combo.setCurrentIndex(idx_scope)
                win.mining_only_system_chk.setChecked(True)
                # RES-галочка ВКЛ — ровно она ранее падала (only_sys NameError)
                win.mining_include_res_chk.setChecked(True)
                win._mining_symbol_lookup = lambda n: {
                    "low temperature diamonds": "LowTemperatureDiamond",
                    "painite": "Painite"}.get(str(n).strip().lower())
                win._mining_market_lookup = lambda s: [
                    {"system_name": "HIP 97950",
                     "station_name": "Hausdorff Holdings",
                     "x": 0.0, "y": 0.0, "z": 0.0,
                     "sell_price": 2_000_000, "demand": 100,
                     "data_date": _now_iso(1.0)}]
                win.run_mining_search()
                check(wait_until(lambda: not win._mining_running, timeout=15),
                      "поиск добычи завершился без падения")
                check(win.mining_table.rowCount() >= 1,
                      "«Любой минерал» + только текущая система: места найдены, "
                      "строк %d; статус: %s"
                      % (win.mining_table.rowCount(),
                         win.mining_status_label.text()[:200]))
                if win.mining_table.rowCount() >= 1:
                    o = win._mining_offers[0]
                    check(o.sell_system_name == "HIP 97950",
                          "сбыт только в системе якоря: %s" % o.sell_system_name)
                    check(win.mining_table.item(0, 10).text().strip() != "",
                          "колонка «Минерал» заполнена: %s"
                          % win.mining_table.item(0, 10).text())
                    check(win.mining_table.item(0, 9).text().strip() != "",
                          "колонка «Дата сканов / цен» заполнена: %s"
                          % win.mining_table.item(0, 9).text())
                check("любой минерал" in win.mining_status_label.text().lower(),
                      "статус честно помечает «любой минерал»: %s"
                      % win.mining_status_label.text()[:250])
            finally:
                wm.sync_service.fetch_mining_data = orig_fm
        finally:
            win.close()


# ------------------------- (г): «Где купить» — станция/система/планета


def test_eq_details_station_system_planet():
    """(г): детали «Где купить» содержат станцию, систему и тело/планету;
    без данных о планете — честное «не указано в данных»."""
    cap = _DialogCapture()
    import app.window as wmod
    with _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            base = {
                "item_label": "Mining Laser 1F", "price": 123456,
                "price_kind": "station", "station_price": 123456,
                "catalog_price": 120000, "station_type": "Orbis",
                "large_pads": True, "medium_pads": True, "small_pads": True,
                "max_pad": "L", "distance_ly": 12.5, "jumps": 1,
                "distance_ls": 450.0, "age_text": "2 ч", "age_h": 2.0,
                "age_basis": "рынок станции", "source_ts": _now_iso(2.0),
                "synced_at": _now_iso(2.0), "data_source": "spansh",
                "stale": False, "rarity_marks": None,
            }
            win._eq_results = [
                dict(base, station_name="Hausdorff Holdings",
                     system_name="HIP 97950", body_name="HIP 97950 A 5"),
                dict(base, station_name="Sol Port", system_name="Sol",
                     body_name=None),
            ]
            win._populate_eq_table()
            with _patched(wmod, "_show_text_dialog", cap):
                win._open_eq_details(0)
                win._open_eq_details(1)
            check(len(cap.calls) == 2, "два диалога деталей открыты")
            t0 = cap.calls[0][1]
            check("Станция: Hausdorff Holdings" in t0
                  and "Система: HIP 97950" in t0
                  and "Тело / планета: HIP 97950 A 5" in t0,
                  "детали: станция/система/планета: %r" % t0[:300])
            t1 = cap.calls[1][1]
            check("Тело / планета: не указано в данных" in t1,
                  "без данных о планете — честная строка: %r" % t1[:300])
        finally:
            win.close()


# ------------------- (е): фит RU+EN, карточка мощности, Loadout, цена


def test_fit_ru_en_power_loadout_cost():
    """(е): на реальном каталоге ed.db — RU+EN названия позиции фита,
    карточка мощности, «Мой корабль: подтянуть Loadout» без Loadout —
    честное сообщение; строка цены/rebuy видна."""
    import app.window as wm
    from app.data_layer import DataLayer
    from app.settings import AppSettings
    jdir = Path(tempfile.mkdtemp(prefix="ed_wave7_empty_"))
    cap = _DialogCapture()
    _FakeMsgBox.calls.clear()
    orig_save = wm.save_settings
    wm.save_settings = lambda s, path=None: None
    try:
        with _env_journal(jdir), _patched(wm, "_show_text_dialog", cap), \
                _patched(wm, "QMessageBox", _FakeMsgBox), _IsolatedSync():
            settings = AppSettings(player_system="TestAnchor",
                                   ship_name="Hauler")
            win = wm.MainWindow(DataLayer(), settings, None)
            win.show()
            wait_until(lambda: not win._search_running, timeout=30)
            try:
                # корабль/пресет фита — hauler + laser_mining (реальный каталог)
                for i in range(win.ft_ship_combo.count()):
                    if win.ft_ship_combo.itemData(i) == "hauler":
                        win.ft_ship_combo.setCurrentIndex(i)
                        break
                for i in range(win.ft_preset_combo.count()):
                    if win.ft_preset_combo.itemData(i) == "laser_mining":
                        win.ft_preset_combo.setCurrentIndex(i)
                        break
                res = win.ft_rebuild_fit()
                check(res is not None and res["positions"],
                      "фит построен по реальному каталогу ed.db")
                # RU+EN: таблица — EN-названия модулей; детали позиции — RU+EN
                cell1 = win.ft_table.item(0, 1)
                check(cell1 is not None and cell1.text().strip() != "",
                      "колонка модулей (EN) заполнена: %s"
                      % (cell1.text() if cell1 else None))
                with _patched(wm, "_show_text_dialog", cap):
                    win._open_ft_position_details(0)
                t = cap.calls[-1][1] if cap.calls else ""
                check("Модуль (RU):" in t and "Модуль (EN):" in t,
                      "детали позиции: RU+EN названия: %r" % t[:250])
                # карточка мощности
                check(win.ft_power_label.text().strip() != "",
                      "карточка мощности заполнена: %r"
                      % win.ft_power_label.text()[:150])
                # строка цены/rebuy (п.6 волны 4) на реальном фите
                check(not win.ft_cost_label.isHidden()
                      and win.ft_cost_label.text().strip() != "",
                      "строка цены фита/rebuy видна: %r"
                      % win.ft_cost_label.text()[:200])
                # Loadout без журнала — честное сообщение, UI не тронут
                win.ft_loadout_btn.click()
                from app import loadout_fit
                check(_FakeMsgBox.calls
                      and _FakeMsgBox.calls[-1][2] == loadout_fit.NO_LOADOUT_MESSAGE,
                      "Loadout без журнала — честное сообщение: %s"
                      % (_FakeMsgBox.calls,))
            finally:
                win.close()
    finally:
        wm.save_settings = orig_save


# ------------------- (ж): мост «Продать минерал» + «Куда продать товар»


def test_bridge_mine_sell_transition_regression():
    """(ж1): мост «Продать найденный минерал» → вкладка «Поиск контрактов»
    с предзаполненным якорем (система сбыта) и режимом «От текущей точки»."""
    jdir = _journal_dir_with_location("Alioth", "Daedalus")
    with _env_journal(jdir), _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            tray = _tray_recorder(win)
            _set_anchor_safely(win, "region_anchor_combo", "Sol")
            from PySide6.QtWidgets import QDialog
            d = QDialog(win)
            win._mine_sell_bridge(_mining_offer(), d)
            check(win.region_anchor_combo.currentText() == "Alioth",
                  "якорь = система сбыта из журнала: %s"
                  % win.region_anchor_combo.currentText())
            note = win.region_note_label.text()
            check("Painite" in note and "Alioth" in note,
                  "заметка предзаполнения несёт товар/сбыт: %s" % note[:150])
            check(win.tabs.currentWidget() is win.search_tab,
                  "переход на вкладку «Поиск контрактов»")
            check(win.search_mode_region_rb.isChecked(),
                  "режим вкладки — «От текущей точки»")
            check(any("Мост" in t for t, _ in tray),
                  "системное сообщение трея: %s" % tray)
        finally:
            win.close()


def test_sell_commodity_combo_and_table():
    """(ж2): «Куда продать товар» — комбо из Cargo.json и ТАБЛИЦА результатов
    (рынок сбыта смоделирован локально, без сети): строки непустые,
    дисклеймер про выручку (цены закупки в журнале нет)."""
    jdir = _journal_dir_with_location("Sol", "Abraham Station")
    (jdir / "Cargo.json").write_text(json.dumps(
        {"timestamp": _now_iso(0.1), "Count": 30,
         "Inventory": [{"Name": "gold", "Count": 30}]}), encoding="utf-8")
    import app.window as wmod
    with _env_journal(jdir), _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win._refresh_sell_commodities()
            check(win.sell_commodity_combo.count() >= 1,
                  "комбо «Продать товар» заполнено из Cargo.json")
            # символ товара и рынок сбыта — локальный мок (без сети)
            win._data.commodity_symbol_for_token = \
                lambda tok, ru=None: str(tok or "").strip().lower() or None
            win._mining_market_lookup = lambda s: [
                {"system_name": "Sol", "station_name": "Abraham Market",
                 "station_id": 1, "system_id64": 100,
                 "x": 0.0, "y": 0.0, "z": 0.0,
                 "sell_price": 6000, "demand": 50,
                 "data_date": _now_iso(1.0)}]
            win.sell_go_btn.click()
            check(wait_until(
                lambda: win.states.currentWidget() is win._results_page),
                "страница результатов открыта после «Куда продать товар»")
            tbl = win.results_table
            check(tbl.rowCount() >= 1,
                  "таблица результатов непустая: строк %d; дисклеймер: %s"
                  % (tbl.rowCount(), win.disclaimer.text()[:150]))
            check("КУДА ПРОДАТЬ ТОВАР" in win.disclaimer.text(),
                  "дисклеймер «КУДА ПРОДАТЬ ТОВАР»: %s"
                  % win.disclaimer.text()[:200])
            check("ВЫРУЧКА" in win.disclaimer.text(),
                  "без цены закупки — честная пометка ВЫРУЧКИ")
            if tbl.rowCount() >= 1:
                cells = [tbl.item(0, c).text() for c in range(min(4, tbl.columnCount()))]
                check(all(x.strip() for x in cells),
                      "строка таблицы читаема: %s" % cells)
        finally:
            win.close()


if __name__ == "__main__":
    import inspect
    import test_window_trust_fixes as _twf
    _qapp()
    _only = set(sys.argv[1:])  # точечный запуск: python test_...py test_name
    fails = 0
    skipped = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            if _only and name not in _only:
                continue
            if inspect.signature(fn).parameters:
                skipped += 1
                print("SKIP %s (требует pytest-фикстуры)" % name)
                continue
            try:
                fn()
                print("OK  %s" % name)
            except Exception as exc:  # noqa: BLE001
                fails += 1
                import traceback
                traceback.print_exc()
                print("FAIL %s: %s" % (name, exc))
    print("Итого проверок: %d, провалено: %d, пропущено (pytest-only): %d"
          % (_twf.CHECKS, fails, skipped))
    sys.exit(1 if fails else 0)