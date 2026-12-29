"""EXEC-P2 (major batch 2026-12-29): тесты модуля риска app/risk.py и
UI-интеграции колонки «Риск» / фильтра «Уровень закона» в app/window.py.

Синтетика (без сети и без записи ed.db): security-токены/состояния станций —
по наблюдённым значениям ed.db и консенсусу knowledge/game_mechanics.md:181
(см. docstring app/risk.py). UI-smoke — offscreen, FakeDataLayer из
test_ui_smoke (образец: test_area_position_help.py). Без Qt-части: юнит-проверки
normalize_security / meets_threshold / risk_label / station_state_notes /
детерминизм + валидация settings.min_security_level.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))


def main() -> int:
    checks = 0

    def ok(cond, msg):
        nonlocal checks
        assert cond, "FAIL: %s" % msg
        checks += 1

    # ------------------------------------------------- 1. normalize_security
    from app import risk

    cases = [
        # (вход, ожидаемая категория) — наблюдённые значения ed.db +
        # консенсус game_mechanics.md:181 + официальные заметки 4.5.0.0
        ("High", "high"),
        ("high", "high"),
        (" High ", "high"),
        ("High Security", "high"),          # формат тест-данных проекта
        ("Medium", "medium"),
        ("Low", "low"),
        ("Anarchy", "criminal"),            # L&D: anarchy -> criminal
        ("Criminal", "criminal"),
        ("Low Criminal", "criminal"),
        ("Medium Criminal", "criminal"),
        ("High Criminal", "criminal"),
        ("low criminal", "criminal"),       # регистронезависимо
        ("Un-Policed", "unpoliced"),
        ("unpoliced", "unpoliced"),
        (None, None),                       # unknown -> None («н/д»)
        ("", None),
        ("   ", None),
        ("мусор", None),                    # неизвестный токен -> НЕ выдуманный класс
        ("Lawless", None),                  # токен не подтверждён источником
    ]
    for raw, expected in cases:
        got = risk.normalize_security(raw)
        ok(got == expected,
           "normalize_security(%r) == %r (получено %r)" % (raw, expected, got))

    # ------------------------------------------------- 2. SECURITY_ORDER/пороги
    ok(set(risk.SECURITY_ORDER) == {"criminal", "unpoliced", "low",
                                    "medium", "high"},
       "SECURITY_ORDER: категории §4.1 анализа: %s" % (risk.SECURITY_ORDER,))
    ok(risk.SECURITY_ORDER["criminal"] == risk.SECURITY_ORDER["unpoliced"] == 0
       and risk.SECURITY_ORDER["low"] == 1
       and risk.SECURITY_ORDER["medium"] == 2
       and risk.SECURITY_ORDER["high"] == 3,
       "SECURITY_ORDER: ординальные ранги 0/0/1/2/3")
    ok(len(risk.SECURITY_FILTER_OPTIONS) == 5
       and risk.SECURITY_FILTER_OPTIONS[0] == ("Не важно", ""),
       "SECURITY_FILTER_OPTIONS: 5 пунктов, дефолт «Не важно» (data='')")
    ok([d for _l, d in risk.SECURITY_FILTER_OPTIONS]
       == ["", "criminal", "low", "medium", "high"],
       "SECURITY_FILTER_OPTIONS: data-значения порогов")

    # ------------------------------------------------- 3. meets_threshold
    # Все пары (категория × порог). unknown (None) допускается ВСЕГДА
    # (решение ГЧ 2026-12-29 п.1 — исключение unknown обнулило бы выдачу).
    thresholds = ["", "criminal", "low", "medium", "high"]
    expected_table = {
        # категория: {порог: допускается}
        None: {t: True for t in thresholds},
        "criminal": {"": True, "criminal": False, "low": False,
                     "medium": False, "high": False},
        "unpoliced": {"": True, "criminal": False, "low": False,
                      "medium": False, "high": False},
        "low": {"": True, "criminal": True, "low": False,
                "medium": False, "high": False},
        "medium": {"": True, "criminal": True, "low": True,
                   "medium": True, "high": False},
        "high": {"": True, "criminal": True, "low": True,
                 "medium": True, "high": True},
    }
    for cat, per_thr in expected_table.items():
        for thr, expected in per_thr.items():
            got = risk.meets_threshold(cat, thr)
            ok(got is expected,
               "meets_threshold(%r, %r) is %r (получено %r)"
               % (cat, thr, expected, got))
    # unknown-порог (битые настройки) — фильтр выключен (tolerant)
    ok(risk.meets_threshold("low", "banana") is True
       and risk.meets_threshold("low", None) is True,
       "meets_threshold: неизвестный/None порог — фильтр выключен")

    # ------------------------------------------------- 4. токены и пары
    ok(risk.security_token(None) == "н/д"
       and risk.security_token("high") == "High"
       and risk.security_token("criminal") == "Criminal"
       and risk.security_token("unpoliced") == "Un-Policed",
       "security_token: EN-токены/«н/д»: %s" % (risk.SECURITY_TOKENS,))
    ok(risk.security_pair_label("high", "high") == "High",
       "security_pair_label: равные уровни — один токен")
    ok(risk.security_pair_label("low", "high") == "Low/High",
       "security_pair_label: разные уровни — «покупка/продажа»")
    ok(risk.security_pair_label(None, "high") == "н/д"
       and risk.security_pair_label("high", None) == "н/д"
       and risk.security_pair_label(None, None) == "н/д",
       "security_pair_label: «н/д» НЕ смешивается с риском")

    # ------------------------------------------------- 5. risk_label
    lbl_unknown = risk.risk_label(None)
    ok("н/д" in lbl_unknown and "не синхронизирован" in lbl_unknown,
       "risk_label(None): «н/д» + причина: %s" % lbl_unknown[:80])
    for cat in ("high", "medium", "low"):
        lbl = risk.risk_label(cat)
        ok(risk.SECURITY_TOKENS[cat] in lbl and "4.5.0.0" in lbl,
           "risk_label(%s): токен + источник 4.5.0.0" % cat)
    lbl_cr = risk.risk_label("criminal")
    ok("Criminal" in lbl_cr and "Anarchy" in lbl_cr and "4.5.0.0" in lbl_cr,
       "risk_label(criminal): реклассификация anarchy->criminal "
       "(офиц. 4.5.0.0): %s" % lbl_cr[:100])
    ok("Un-Policed" in risk.risk_label("unpoliced"),
       "risk_label(unpoliced): токен Un-Policed")
    # Запрещённые выдумки-кандидаты (major-p2-analysis §5б) НЕ встречаются:
    for phrase in ("силы закона не патрулируют", "закон не действует",
                   "контрабанда безопасна"):
        for cat in ("high", "medium", "low", "criminal", "unpoliced", None):
            ok(phrase not in risk.risk_label(cat),
               "risk_label(%r) без выдуманной фразы «%s»" % (cat, phrase))

    # ------------------------------------------------- 6. station_state_notes
    ok(risk.station_state_notes(None, None) == []
       and risk.station_state_notes("None", [("F", "None")]) == []
       and risk.station_state_notes("", []) == [],
       "station_state_notes: 'None'/NULL/пусто -> [] (заметок нет)")
    ok(risk.station_state_notes("UnderRepairs", [])
       == ["Состояние станции: UnderRepairs"],
       "station_state_notes: 'UnderRepairs' -> заметка с токеном (как есть)")
    ok(risk.station_state_notes(None, [("Federal Congress", "War")])
       == ["Активное состояние фракции Federal Congress: War"],
       "station_state_notes: активное состояние фракции")
    ok(risk.station_state_notes("Boom", [("A", "Boom"), ("B", "None")])
       == ["Состояние станции: Boom", "Активное состояние фракции A: Boom"],
       "station_state_notes: порядок = порядок входа (неподтверждённый токен "
       "показывается как есть, 'None'-фракция отброшена)")

    # ------------------------------------------------- 7. детерминизм
    for raw, _expected in cases:
        ok(risk.normalize_security(raw) == risk.normalize_security(raw),
           "детерминизм: normalize_security(%r) повтор" % (raw,))
    n1 = risk.station_state_notes("UnderRepairs", [("A", "War")])
    n2 = risk.station_state_notes("UnderRepairs", [("A", "War")])
    ok(n1 == n2, "детерминизм: station_state_notes повтор")
    ok(all(risk.meets_threshold(c, t) == risk.meets_threshold(c, t)
           for c in expected_table for t in thresholds),
       "детерминизм: meets_threshold повтор")

    # ------------------------------------------------- 8. settings-поле
    from app.settings import (AppSettings, _coerce, default_settings,
                              load_settings, save_settings)

    ok(default_settings().min_security_level == "",
       "settings: дефолт min_security_level == '' («Не важно» — выключен)")
    warns: list = []
    s_bad = _coerce({"min_security_level": "banana"}, AppSettings(), warns)
    ok(s_bad.min_security_level == ""
       and any("min_security_level" in w for w in warns),
       "settings: битое значение -> '' + warning (не raise): %s" % warns)
    warns2: list = []
    s_int = _coerce({"min_security_level": 5}, AppSettings(), warns2)
    ok(s_int.min_security_level == ""
       and any("min_security_level" in w for w in warns2),
       "settings: не-str значение -> дефолт + warning")
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        s_rt = default_settings()
        s_rt.min_security_level = "high"
        save_settings(s_rt, p)
        s_loaded, w_rt = load_settings(p)
        ok(s_loaded.min_security_level == "high" and not w_rt,
           "settings: round-trip save/load min_security_level='high' "
           "(warnings: %s)" % w_rt)

    # ------------------- 8b. DataLayer-аксессоры состояний (временная ed.db)
    # EXEC-P2 follow-up: get_station_state / get_faction_states — read-only,
    # значения КАК ЕСТЬ (интерпретация 'None'/NULL — в risk-потребителе).
    # Синтетика по наблюдённым значениям ed.db (замер ГЧ 2026-12-29):
    # station_state — 'UnderRepairs'/NULL/'None'; econ_factions — state 'None'
    # у всех фракций Sol (+ синтетический активный токен для проверки).
    import sqlite3 as _sqlite3

    from app.data_layer import DataLayer, DataLayerError

    def _make_synth_db(path: Path, with_factions: bool = True) -> None:
        con = _sqlite3.connect(str(path))
        con.executescript(
            "CREATE TABLE ships (name TEXT, pad_size TEXT, cargo_max_t INT,"
            " retail_cost_cr INT, source TEXT, verified_at TEXT);"
            "CREATE TABLE econ_systems (id64 INT, name TEXT, x REAL, y REAL,"
            " z REAL, security TEXT, data_date TEXT, source TEXT,"
            " verified_at TEXT);"
            "CREATE TABLE econ_markets (system_id64 INT, station_id INT,"
            " station_name TEXT, station_type TEXT, pads_large INT,"
            " pads_medium INT, pads_small INT, station_state TEXT,"
            " market_update_time TEXT, data_date TEXT, source TEXT,"
            " verified_at TEXT, PRIMARY KEY (system_id64, station_id));"
            "CREATE TABLE econ_commodities (system_id64 INT, station_id INT,"
            " symbol TEXT, name TEXT, category TEXT, buy_price INT,"
            " sell_price INT, demand INT, supply INT, data_date TEXT,"
            " source TEXT, verified_at TEXT);"
            "CREATE TABLE fdev_commodity (id INT);"
            + ("CREATE TABLE econ_factions (system_id64 INT, name TEXT,"
               " allegiance TEXT, government TEXT, influence REAL,"
               " state TEXT, source TEXT, verified_at TEXT,"
               " PRIMARY KEY (system_id64, name));" if with_factions else ""))
        con.executemany(
            "INSERT INTO econ_markets (system_id64, station_id, station_name,"
            " station_type, pads_large, pads_medium, pads_small,"
            " station_state, market_update_time, data_date, source,"
            " verified_at) VALUES (100, ?, ?, 'Coriolis', 1, 1, 1, ?, '', "
            "'2026-12-27T00:00:00Z', 'test', '2026-12-27T00:00:00Z')",
            [(1, "Daedalus", "UnderRepairs"),
             (2, "Galileo", None),
             (3, "Mars High", "None"),
             (4, "O'Brien's Port", "Boom")])
        if with_factions:
            con.executemany(
                "INSERT INTO econ_factions (system_id64, name, allegiance,"
                " government, influence, state, source, verified_at)"
                " VALUES (100, ?, 'Federation', 'Democracy', 0.1, ?, 'test',"
                " '2026-12-27T00:00:00Z')",
                [("Federal Congress", "None"),
                 ("Mother Gaia", "Boom"),
                 ("Sol Workers' Party", "None")])
        con.commit()
        con.close()

    with tempfile.TemporaryDirectory() as td:
        db_path = Path(td) / "ed.db"
        _make_synth_db(db_path)
        dl = DataLayer(db_path=db_path,
                       state_path=Path(td) / "no_state.json")
        try:
            ok(dl.get_station_state(100, "Daedalus") == "UnderRepairs",
               "аксессор: станция с состоянием -> токен как есть")
            ok(dl.get_station_state(100, "daedalus") == "UnderRepairs",
               "аксессор: сверка имени без учёта регистра")
            ok(dl.get_station_state(100, "Galileo") is None,
               "аксессор: NULL -> None (интерпретирует потребитель)")
            ok(dl.get_station_state(100, "Mars High") == "None",
               "аксессор: 'None' -> 'None' (как есть, не фильтруется)")
            ok(dl.get_station_state(100, "O'Brien's Port") == "Boom",
               "аксессор: апостроф в имени станции (экранирование SQL)")
            ok(dl.get_station_state(100, "Нет такой") is None
               and dl.get_station_state(100, "") is None,
               "аксессор: станция не найдена / пустое имя -> None")
            ok(dl.get_station_state(999, "Daedalus") is None,
               "аксессор: другая система -> None")
            ok(dl.get_faction_states(100)
               == [("Federal Congress", "None"), ("Mother Gaia", "Boom"),
                   ("Sol Workers' Party", "None")],
               "аксессор: фракции (name, state) по имени, значения как есть")
            ok(dl.get_faction_states(999) == [],
               "аксессор: система без фракций -> []")
            ok(dl.get_station_state(100, "Daedalus")
               == dl.get_station_state(100, "Daedalus"),
               "аксессор: детерминизм повторного вызова")
        finally:
            dl.close()
        # Таблица econ_factions НЕ входит в _REQUIRED_TABLES: при её
        # отсутствии _query бросает DataLayerError (контракт модуля —
        # вызывающая сторона трактует как «данных нет»).
        db_path2 = Path(td) / "ed_old.db"
        _make_synth_db(db_path2, with_factions=False)
        dl2 = DataLayer(db_path=db_path2,
                        state_path=Path(td) / "no_state.json")
        try:
            raised = False
            try:
                dl2.get_faction_states(100)
            except DataLayerError:
                raised = True
            ok(raised, "аксессор: нет таблицы econ_factions -> DataLayerError")
        finally:
            dl2.close()

    # ------------------------------------------------- 9. UI-smoke (offscreen)
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])

    import app.window as window_module
    from app.main import SyncBridge
    from app.window import (CHAIN_COLUMNS, REGION_COLUMNS, RESULT_COLUMNS,
                            MainWindow)
    from test_ui_smoke import FakeDataLayer

    settings = default_settings()
    bridge = SyncBridge(app)
    orig_save = window_module.save_settings
    saved: list = []
    window_module.save_settings = lambda s, *a, **k: saved.append(s)
    win = MainWindow(FakeDataLayer(), settings, bridge)
    try:
        # 9a. Колонка «Риск» — В КОНЕЦ всех трёх таблиц; старые индексы целы
        ok(len(RESULT_COLUMNS) == 11 and RESULT_COLUMNS[10] == "Риск"
           and RESULT_COLUMNS[9] == "Возраст данных",
           "RESULT_COLUMNS: «Риск» индекс 10 (конец), «Возраст данных» цел: "
           "%s" % (RESULT_COLUMNS,))
        ok(len(REGION_COLUMNS) == 15 and REGION_COLUMNS[14] == "Риск"
           and REGION_COLUMNS[13] == "Покупка: система/станция"
           and REGION_COLUMNS[12] == "Возраст данных",
           "REGION_COLUMNS: «Риск» индекс 14 (конец), 12/13 целы: %s"
           % (REGION_COLUMNS,))
        ok(len(CHAIN_COLUMNS) == 13 and CHAIN_COLUMNS[12] == "Риск"
           and CHAIN_COLUMNS[11] == "Топливо, т"
           and CHAIN_COLUMNS[10] == "Возраст",
           "CHAIN_COLUMNS: «Риск» индекс 12 (конец), 10/11 целы: %s"
           % (CHAIN_COLUMNS,))
        ok(win.results_table.columnCount() == len(RESULT_COLUMNS)
           and win.region_table.columnCount() == len(REGION_COLUMNS)
           and win.chain_table.columnCount() == len(CHAIN_COLUMNS),
           "таблицы: columnCount == длины кортежей (%d/%d/%d)"
           % (win.results_table.columnCount(),
              win.region_table.columnCount(),
              win.chain_table.columnCount()))
        ok(window_module.COL_WIDTHS.get(10) and window_module.REGION_COL_WIDTHS.get(14)
           and window_module.CHAIN_COL_WIDTHS.get(12),
           "ширины новых колонок заданы (10/14/12)")

        # 9b. Фильтр: комбо существует, дефолт «Не важно» (выключен)
        combo = getattr(win, "security_combo", None)
        ok(combo is not None, "фильтр «Уровень закона»: комбо на вкладке поиска")
        ok(combo.currentText() == "Не важно" and combo.currentData() == "",
           "фильтр: дефолт «Не важно» (data='') — выдача не меняется")
        ok(combo.count() == len(risk.SECURITY_FILTER_OPTIONS),
           "фильтр: %d пунктов из risk.SECURITY_FILTER_OPTIONS" % combo.count())

        # 9c. Персист: действие пользователя -> settings + save_settings
        combo.setCurrentIndex(4)  # «Только High» (user-действие, не _load_filters)
        ok(settings.min_security_level == "high"
           and saved and saved[-1].min_security_level == "high",
           "фильтр: выбор сохраняется в настройки (min_security_level='high')")
        ok("уровень закона" in win.active_filters_label.text()
           and not win.active_filters_label.isHidden(),
           "фильтр: строка активных фильтров — «уровень закона» + пометка "
           "про н/д: %s" % win.active_filters_label.text())
        ok("н/д" in win.active_filters_label.text(),
           "фильтр: честная пометка «системы без данных о законе оставлены "
           "(н/д)» (решение ГЧ п.1)")
        # Восстановление из настроек (программная установка — без персиста)
        saved.clear()
        settings2 = default_settings()
        settings2.min_security_level = "medium"
        win2 = MainWindow(FakeDataLayer(), settings2, SyncBridge(app))
        try:
            ok(win2.security_combo.currentData() == "medium"
               and win2.security_combo.currentText() == "Только Medium и выше",
               "фильтр: восстановление из settings при открытии окна")
            ok(not saved,
               "фильтр: программная установка НЕ перезаписывает настройки")
        finally:
            win2.close()
        # Сброс: «Сбросить фильтры» возвращает «Не важно» (без перезапуска
        # поиска — проверяется только состояние комбо/настроек)
        saved.clear()
        win.search_mode_region_rb.setChecked(True)
        orig_run_region = win.run_region_search
        win.run_region_search = lambda *a, **k: None
        try:
            win._reset_strict_filters()
        finally:
            win.run_region_search = orig_run_region
        ok(win.security_combo.currentData() == ""
           and settings.min_security_level == "",
           "фильтр: «Сбросить фильтры» -> «Не важно» + персист ''")

        # 9d. Ячейки/детали: «н/д» — полноценное состояние
        txt, tip = win._v1_risk_cell()
        ok(txt == "High",
           "v1-ячейка «Риск»: FakeDataLayer Sol security='High Security' "
           "-> «High» (получено %r)" % txt)
        ok("High" in tip and "источник уровня закона" in tip.lower(),
           "v1-тултип «Риск»: токен + источник уровня закона: %s" % tip[:80])
        lines_known = win._risk_law_lines("Sol")
        ok(any("High" in ln for ln in lines_known)
           and any("Риск и закон" in ln for ln in lines_known),
           "детали «Риск и закон»: система с данными — токен High: %s"
           % lines_known)
        lines_unknown = win._risk_law_lines("Система-нет-такой")
        ok(any("н/д" in ln for ln in lines_unknown),
           "детали «Риск и закон»: система без данных -> «н/д» "
           "(не пустая строка, не «0»): %s" % lines_unknown)

        # 9e. Детали контракта v2 (текст) содержат блок «Риск и закон»
        offer = SimpleNamespace(
            buy_system_name="Sol", buy_station_name="Daedalus",
            sell_system_name="Система-нет-такой", sell_station_name="Port",
            commodity_name="Gold", category="Metals", symbol="gold",
            margin_pct=10.0, unit_margin_cr=100, volume_t=10, profit_cr=1000,
            time_min=20.0, hops=1, distance_ly=10.0, cr_per_h=3000,
            source="region", data_date="2026-12-27T00:00:00Z",
            data_age_h=24.0, age_flag="aged")
        row = SimpleNamespace(offer=offer, buy_price=1000, sell_price=1100)
        body = win._region_offer_details_text(
            row, {"risk_block": win._risk_law_lines(offer.buy_system_name,
                                                    offer.sell_system_name)})
        ok("Риск и закон:" in body and "н/д" in body and "High" in body,
           "детали v2: блок «Риск и закон» с токеном и «н/д»")

        # 9f. Тема «Помощи» №40 — на месте (хвост _help_topics)
        ok(any(t[0].startswith("40.") for t in win._help_topics),
           "помощь: тема №40 «Риск и закон» добавлена в конец списка")

        # 9g. EXEC-P2 follow-up: состояния станции/фракции в блоке
        # «Риск и закон» через аксессоры DataLayer (синтетика по
        # наблюдённым значениям ed.db: 'UnderRepairs'/'None'/NULL).
        class StateFakeDataLayer(FakeDataLayer):
            """FakeDataLayer + аксессоры EXEC-P2 follow-up."""

            def get_station_state(self, system_id64, station_name):
                table = {"daedalus": "UnderRepairs", "galileo": None,
                         "mars high": "None", "o'brien's port": "Boom"}
                return table.get(str(station_name or "").strip().lower())

            def get_faction_states(self, system_id64):
                return [("Federal Congress", "None"),
                        ("Mother Gaia", "Boom"),
                        ("Sol Workers' Party", "None")]

        win3 = MainWindow(StateFakeDataLayer(), default_settings(),
                          SyncBridge(app))
        try:
            lines = win3._risk_law_lines(
                "Sol", stations_by_system={
                    "sol": ["Daedalus", "Galileo", "Mars High",
                            "O'Brien's Port"]})
            text = "\n".join(lines)
            ok("Состояние станции: UnderRepairs" in text
               and "Состояние станции: Boom" in text,
               "детали: активные состояния станций показаны токеном: %s"
               % text)
            ok("Активное состояние фракции Mother Gaia: Boom" in text,
               "детали: активное состояние фракции показано")
            ok("Galileo" not in text and "Mars High" not in text,
               "детали: NULL/'None' у станций — НЕ показываются")
            ok("Federal Congress" not in text
               and "Sol Workers' Party" not in text,
               "детали: фракции с state='None' — НЕ показываются")
            ok(any("High" in ln for ln in lines)
               and any("н/д" not in ln for ln in lines[1:2]),
               "детали: уровень закона и состояния в одном блоке")
        finally:
            win3.close()
        # Фейк БЕЗ аксессоров (FakeDataLayer) — блок не ломается, состояния
        # не показываются (честное молчание, не «н/д»)
        lines_old = win._risk_law_lines("Sol")
        ok("Состояние станции" not in "\n".join(lines_old)
           and "Активное состояние" not in "\n".join(lines_old)
           and any("High" in ln for ln in lines_old),
           "детали: данные без аксессоров — блок цел, состояния не выдуманы")
        # Система вне карты (н/д) — блок не ломается, состояния не ищутся
        lines_unk = win3._risk_law_lines("Система-нет-такой",
                                         stations_by_system={
                                             "система-нет-такой":
                                                 ["Daedalus"]})
        ok(any("н/д" in ln for ln in lines_unk)
           and lines_unk[0] == "Риск и закон:"
           and not any("Состояние станции" in ln for ln in lines_unk),
           "детали: система без данных — «н/д», блок цел: %s" % lines_unk)
    finally:
        window_module.save_settings = orig_save
        win.close()

    print("OK test_risk: %d checks" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())