"""Этап 05, волна W: возрастная согласованность UI (вердикт 05 §3, §7.4,
§11.3) — window.py + age_scale.py + game_session.py единым фронтом.

Покрытие (кейсы E5-r1 §3.2 + дополнения E2-r2, дословно из вердикта):
  1. test_age_thresholds_single_source — пороги баннера/ячеек из
     trade_engine (6/24 ч), age_scale говорит тем же языком;
  2. test_banner_after_fresh_sync — свежий снимок (<6 ч) баннер гасит;
     30 ч — «устарело» + текст по формуле P2;
  3. test_banner_text_dump_date — дословная формула P2 «Экономика: %s —
     снимок цен от %s (%s)»;
  4. test_fetched_at_not_market_updated — P5: возраст fast-строки — время
     fast-TTL кэша (тултип), НЕ «время рынка станции»;
  5. test_edsm_unknown_ui_consistency — unknown-строка НЕ отбрасывается,
     ячейка «возраст неизвестен» без числа + AGE_UNKNOWN_TIP (UI-слой,
     движковую ветку не дублируем);
  6. test_age_tooltip_v1_text — тултипы v1-колонки/ячейки/мининг-цены —
     «время снимка данных Spansh» (дословно §3.2 пп.3-5);
  7. test_chain_flag_from_leg_flags — флаг ярлыка ИЗ флагов лег; ties по
     age — порядок тяжести stale > unknown > aged > fresh;
  8. test_cargo_unknown_when_no_data_date — game_session: data_date=None
     -> «возраст неизвестен», НЕ «свежие»;
  9. test_settings_warnings_ui — §7.4: warns про .bak -> строка в
     statusBar-виджете; QMessageBox НЕ создаётся.

Численные якоря (~36.2/41.7/3.8 ч) — только в комментариях, НЕ в
assertions (зависят от NOW). Сеть не используется.
Запуск из корня проекта:
    python app/tests/test_economy_age_consistency.py
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_stage05_age_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0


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
    return win, app


def _iso(hours_ago: float) -> str:
    return (datetime.now(timezone.utc)
            - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- 1. пороги


def test_age_thresholds_single_source():
    """Пороги 6/24 ч — ЕДИНЫЙ источник trade_engine; age_scale и
    economy_age_level баннера говорят тем же языком."""
    from app import age_scale, trade_engine
    from app.window import economy_age_level, FRESH_LIMIT_H, STALE_LIMIT_H
    check(FRESH_LIMIT_H == trade_engine.FRESH_LIMIT_H == 6.0,
          "порог свежести 6 ч из trade_engine")
    check(STALE_LIMIT_H == trade_engine.STALE_LIMIT_H == 24.0,
          "порог устаревания 24 ч из trade_engine")
    # Ячейки/лег (единый язык age_scale): 5.9/6/24/24.1 ч (якоря шага B
    # ~3.8/36.2/41.7 ч — только для комментария, не assertions).
    check(age_scale.age_flag(5.9) == "fresh", "5.9 ч -> fresh")
    check(age_scale.age_flag(6.0) == "aged", "6.0 ч -> aged")
    check(age_scale.age_flag(24.0) == "aged", "24.0 ч -> aged")
    check(age_scale.age_flag(24.1) == "stale", "24.1 ч -> stale")
    check(age_scale.age_flag(None) == "unknown", "None -> unknown")
    # Баннер (economy_age_level): уровни НЕ меняются (§3.1 П2).
    check(economy_age_level(None) is None, "без даты — баннер скрыт")
    check(economy_age_level(5.9) == "fresh", "<6 ч — баннер не показывается")
    check(economy_age_level(6.0) == "marker", "6-24 ч — маркер")
    check(economy_age_level(24.0) == "marker", "24 ч — маркер")
    check(economy_age_level(24.1) == "warning", ">24 ч — предупреждение")


# ---------------------------------------------------------------- 2-3. баннер


def test_banner_after_fresh_sync():
    """Свежий успешный снимок (<6 ч) гасит баннер; 30 ч — «устарело»."""
    from app import sync_service as ss
    win, app = _make_win()
    orig_h = ss.economy_age_hours
    orig_s = ss.get_status
    try:
        # (а) свежий: data_date now-1ч -> баннер пуст, warn-бар скрыт
        ss.economy_age_hours = lambda state=None: 1.0
        ss.get_status = lambda: {"spansh_economy": {"data_date": _iso(1.0)}}
        win._update_age_banner()
        check(win._age_banner.text() == "", "свежий снимок — баннер пуст")
        check(not win._econ_warn_bar.isVisible(), "warn-бар скрыт")
        # (б) устарело: now-30ч -> «устарело» + формула P2
        ss.economy_age_hours = lambda state=None: 30.0
        ss.get_status = lambda: {"spansh_economy": {"data_date": _iso(30.0)}}
        win._update_age_banner()
        txt = win._age_banner.text()
        check(txt.startswith("Экономика: устарело — снимок цен от "),
              "формула P2 при 30 ч: %r" % txt)
        check(win._econ_warn_bar.isVisible(), "warn-бар виден при >24 ч")
        # (в) маркер: 10 ч -> «возможно устарело»
        ss.economy_age_hours = lambda state=None: 10.0
        ss.get_status = lambda: {"spansh_economy": {"data_date": _iso(10.0)}}
        win._update_age_banner()
        check(win._age_banner.text().startswith(
                  "Экономика: возможно устарело — снимок цен от "),
              "уровень 6-24 ч: %r" % win._age_banner.text())
    finally:
        ss.economy_age_hours = orig_h
        ss.get_status = orig_s
        win.close()


def test_banner_age_not_duplicated():
    """WM-UX-C1 P2-2 (находка UX-2 P2-UX2-F1): баннер НЕ печатает один и
    тот же возраст дважды — хвост fmt_hours(age_h) сохранён (запинен в
    test_banner_text_dump_date, канон DEF-011 разделитель), а дата снимка
    оставляет только ДАТУ (fmt_data_date печатает возраст внутри себя).
    Красный до: «(30.0 ч назад) (30,0 ч назад)» — два возраста с разными
    десятичными разделителями."""
    from app import sync_service as ss
    from app.window import fmt_hours
    win, app = _make_win()
    orig_h = ss.economy_age_hours
    orig_s = ss.get_status
    try:
        ss.economy_age_hours = lambda state=None: 30.0
        ss.get_status = lambda: {"spansh_economy": {"data_date": _iso(30.0)}}
        win._update_age_banner()
        txt = win._age_banner.text()
        n_age = txt.count("ч назад") + txt.count("дн назад")
        check(n_age == 1,
              "баннер: ОДИН возраст (P2-2): %r" % txt)
        check(txt.endswith("(%s)" % fmt_hours(30.0)),
              "хвост fmt_hours(age_h) сохранён: %r" % txt)
    finally:
        ss.economy_age_hours = orig_h
        ss.get_status = orig_s
        win.close()


def test_banner_text_dump_date():
    """Дословная формула P2: «Экономика: %s — снимок цен от %s (%s)»,
    где второй %s — fmt_data_date(data_date), третий — fmt_hours(age_h)."""
    from app import sync_service as ss
    from app.window import fmt_hours
    win, app = _make_win()
    orig_h = ss.economy_age_hours
    orig_s = ss.get_status
    try:
        ss.economy_age_hours = lambda state=None: 30.0
        ss.get_status = lambda: {"spansh_economy": {"data_date": _iso(30.0)}}
        win._update_age_banner()
        txt = win._age_banner.text()
        m = re.match(r"^Экономика: (возможно устарело|устарело) — "
                     r"снимок цен от (.+) \(.+\)$", txt)
        check(m is not None, "формула P2 дословно: %r" % txt)
        check(txt.endswith("(%s)" % fmt_hours(30.0)),
              "третий аргумент = fmt_hours(age_h): %r" % txt)
        # Старый текст «обновлялась» НЕ используется (правило P1: слова
        # «обновлён/обновлялся» — за ВРЕМЕНЕМ ДАННЫХ другой лексики).
        check("обновлялась" not in txt, "лексика P1: без «обновлялась»")
    finally:
        ss.economy_age_hours = orig_h
        ss.get_status = orig_s
        win.close()


# ---------------------------------------------------------------- 4. P5 fast


def test_fetched_at_not_market_updated():
    """P5 (инвариант 4): возраст fast-строки — время fast-TTL кэша
    (тултип AGE_TIP_FAST), НЕ «время рынка станции»; «последняя
    проверка» — лексика ВРЕМЕНИ ЗАГРУЗКИ."""
    from app import sync_service as ss
    from app.window import AGE_TIP_FAST
    win, app = _make_win()
    orig_s = ss.get_status
    try:
        ss.get_status = lambda: {"fast_economy": {
            "status": "ok", "last_sync": _iso(20.0 / 60.0),
            "anchor": "HIP 97950", "within_ly": 10.0, "stations_ok": 5}}
        win._refresh_sync_tab()
        row = None
        for r in range(win.sync_table.rowCount()):
            if win.sync_table.item(r, 0).text() == "Быстрое обновление цен":
                row = r
                break
        check(row is not None, "строка fast_economy есть")
        tip = win.sync_table.item(row, 2).toolTip()
        check(AGE_TIP_FAST in tip, "тултип возраста — fast-TTL кэш: %r" % tip)
        check("время рынка станции" not in tip,
              "P5: НЕ время рынка станции")
        check("последняя проверка" in win.fast_economy_label.text(),
              "лексика загрузки: %r" % win.fast_economy_label.text())
    finally:
        ss.get_status = orig_s
        win.close()


# ---------------------------------------------------------------- 5-6. v1-ячейки


class _FakeOffer:
    """Duck-typed строка v1-таблицы для _populate_results."""

    def __init__(self, age_flag="fresh", data_age_h=1.0):
        self.buy_station_name = "Stanley Depot"
        self.sell_station_name = "Abraham Lincoln"
        self.commodity_name = "Золото"
        self.symbol = "gold"
        self.category = "Metals"
        self.contraband = ""
        self.unit_margin_cr = 1000
        self.margin_pct = 10.0
        self.volume_t = 2
        self.profit_cr = 2000
        self.cr_per_h = 12000.0
        self.hops = 0
        self.distance_ly = 1.0
        self.data_age_h = data_age_h
        self.age_flag = age_flag


def test_age_tooltip_v1_text():
    """§3.2 пп.3-5 дословно: тултип v1-колонки «Возраст данных», ячейки
    и мининг-цены — «время снимка данных Spansh (когда Spansh выгрузил
    цены)»; «Скан кольца» остаётся временем скачивания."""
    from app import age_scale
    from app.window import (AGE_TIP_DUMP, AGE_TIP_DOWNLOAD,
                            HEADER_HINTS, MINING_HEADER_HINTS,
                            AGE_THRESHOLD_NOTE)
    dump_desc = "время снимка данных Spansh (когда Spansh выгрузил цены)"
    check(AGE_TIP_DUMP == age_scale.age_tooltip(age_scale.SOURCE_DUMP_DATE),
          "AGE_TIP_DUMP из age_scale.SOURCE_DUMP_DATE")
    check(dump_desc in age_scale.SOURCE_TIME_DESC[age_scale.SOURCE_DUMP_DATE],
          "формулировка источника дословно")
    hint9 = HEADER_HINTS[9]
    check(dump_desc in hint9, "тултип v1-колонки: %r" % hint9)
    check(AGE_THRESHOLD_NOTE in hint9, "пороги во тултипе колонки")
    check("время рынка станции" not in hint9,
          "v1-колонка НЕ про время рынка станции")
    mh9 = MINING_HEADER_HINTS[9]
    check("Скан кольца:" in mh9 and AGE_TIP_DOWNLOAD in mh9,
          "«Скан кольца» — время скачивания (НЕ менять)")
    check("Цена рынка сбыта:" in mh9 and dump_desc in mh9,
          "мининг-цена — время снимка Spansh: %r" % mh9)
    # Ячейка v1 (не-unknown): текст + AGE_TIP_DUMP (симметрично региону)
    win, app = _make_win()
    try:
        win._populate_results([_FakeOffer(age_flag="fresh",
                                          data_age_h=1.0)])
        item = win.results_table.item(0, 9)
        check(item.toolTip() == "%s\n%s" % (item.text(), AGE_TIP_DUMP),
              "тултип ячейки v1: %r" % item.toolTip())
        check("свежие" in item.text(), "подпись возраста в ячейке")
    finally:
        win.close()


def test_edsm_unknown_ui_consistency():
    """Кейс EDSM (UI-слой): unknown-строка НЕ отбрасывается таблицей,
    ячейка — «возраст неизвестен» без числа + AGE_UNKNOWN_TIP дословно
    (движковую ветку не дублируем)."""
    from app.window import AGE_UNKNOWN_TIP
    win, app = _make_win()
    try:
        win._populate_results([_FakeOffer(age_flag="unknown",
                                          data_age_h=0.0)])
        check(win.results_table.rowCount() == 1,
              "unknown-строка НЕ отброшена UI")
        item = win.results_table.item(0, 9)
        check(item.text() == "возраст неизвестен",
              "подпись без числа: %r" % item.text())
        # Этап 08 (вердикт 08 §3.3, плановая правка): AGE_UNKNOWN_TIP —
        # 248 симв. одной строкой, нормализатор тултипов (§2) расставляет
        # переносы; сравнение после снятия нормализации (ZWSP/\n) — смысл
        # проверки «тултип содержит tip без потерь» сохранён.
        check(item.toolTip().replace("\u200b", "").replace("\n", "")
              == ("%s\n%s" % (item.text(), AGE_UNKNOWN_TIP)).replace("\n", ""),
              "тултип unknown дословно (§8.3 Б, после снятия нормализации)")
        check("Возраст неизвестен" in AGE_UNKNOWN_TIP, "суть пояснения")
    finally:
        win.close()


# ---------------------------------------------------------------- 7. цепочка


def test_chain_flag_from_leg_flags():
    """§3.2 п.8: флаг ярлыка «Возраст цепочки» берётся ИЗ ФЛАГОВ ЛЕГ;
    при ties по age — худший по порядку тяжести stale > unknown > aged >
    fresh; unknown тяжелее aged."""
    from app.window import (_chain_flag_from_legs, _fmt_age_hours,
                            age_flag_label)

    class _Leg:
        def __init__(self, age_h, flag):
            self.data_age_h = age_h
            self.age_flag = flag

    # Лег с flag='aged' при age<6ч -> ярлык «возможно устарело» (флаг ИЗ
    # lega, а не пересчёт по поролам).
    check(_chain_flag_from_legs([_Leg(1.0, "aged")]) == "aged",
          "aged-лег при свежем age — флаг lega")
    # Тies по age: порядок тяжести stale > unknown > aged > fresh.
    check(_chain_flag_from_legs([_Leg(30.0, "aged"), _Leg(30.0, "stale")])
          == "stale", "ties: stale тяжелее aged")
    check(_chain_flag_from_legs([_Leg(30.0, "aged"), _Leg(30.0, "unknown")])
          == "unknown", "ties: unknown тяжелее aged (свежесть не подтверждена)")
    check(_chain_flag_from_legs([_Leg(30.0, "unknown"),
                                 _Leg(30.0, "stale")]) == "stale",
          "ties: stale тяжелее unknown")
    check(_chain_flag_from_legs([_Leg(30.0, "stale"), _Leg(30.0, "aged")])
          == "stale", "ties: порядок не зависит от очередости")
    # Не-max возраст игнорируется: свежий лег с unknown не тянет ярлык.
    check(_chain_flag_from_legs([_Leg(30.0, "stale"), _Leg(1.0, "unknown")])
          == "stale", "флаг лега с макс. возрастом")
    # Битый/пустой флаг legs -> unknown (честно).
    check(_chain_flag_from_legs([_Leg(30.0, "")]) == "unknown",
          "пустой флаг -> unknown")
    check(_chain_flag_from_legs([]) is None, "пустой список лег -> None")
    # unknown — без числа (единое поведение с ячейками).
    check(age_flag_label(30.0, "unknown") == "возраст неизвестен",
          "unknown без числа")
    check(age_flag_label(30.0, "aged") == "возможно устарело, 30,0 ч",
          "aged с числом (десятичный разделитель — ЗАПЯТАЯ, канон ui_format)")
    # Предложение 12 отчёта 06: в видимых числах возраста нет ASCII-точки
    # (инвариант DEC_SEP='comma' из app/ui_format.py).
    _probe = age_flag_label(113.4, "stale")
    check("113,4 ч" in _probe and "." not in _probe.split(",", 1)[-1],
          "подпись возраста без ASCII-точки: %r" % _probe)
    check(_fmt_age_hours(113.4) == "4,7 дн" and _fmt_age_hours(3.5) == "3,5 ч",
          "плашки возраста: запятая вместо точки")


# ---------------------------------------------------------------- 8. трюм


def test_cargo_unknown_when_no_data_date():
    """§3.2 п.9 (game_session): data_date рынка отсутствует — честный
    'unknown' вместо ложного 'fresh'; с датой — флаг по поролам."""
    from app.game_session import evaluate_cargo_offers
    from app.trade_engine import TradeConfig
    cfg = TradeConfig(ship_name="Adder", cargo_max_t=20, pad_size="S",
                      capital_cr=100000)
    items = [{"token": "gold", "name": "Золото", "count_t": 2}]
    market_nodate = {
        "sell_price": 50000, "system_name": "HIP 97950",
        "station_id": 1, "station_name": "Station A", "system_id64": 7,
        "demand": 100, "data_date": None}
    market_fresh = dict(market_nodate, station_id=2,
                        station_name="Station B",
                        data_date=_iso(1.0))
    res = evaluate_cargo_offers(
        items, {}, lambda token, name: "gold",
        lambda sym: [market_nodate, market_fresh],
        (0.0, 0.0, 0.0), "HIP 97950", 7, cfg)
    out = res[0] if isinstance(res, tuple) else res
    check(len(out) == 2, "обе предложение прошли (выборку не меняем)")
    by_station = {o.sell_station_name: o for o in out}
    check(by_station["Station A"].age_flag == "unknown",
          "data_date=None -> unknown: %r" % by_station["Station A"].age_flag)
    check(by_station["Station B"].age_flag == "fresh",
          "свежая дата -> fresh")
    # Ярлык «возраст неизвестен» без числа — единое поведение.
    from app.window import age_flag_label
    o = by_station["Station A"]
    check(age_flag_label(o.data_age_h, o.age_flag) == "возраст неизвестен",
          "подпись ярлыка трюма при unknown")


# ---------------------------------------------------------------- 9. §7.4


def test_settings_warnings_ui():
    """§7.4: warns про восстановление из .bak — одна не-модальная строка в
    statusBar-виджете (дословно); QMessageBox на старте НЕ создаётся;
    прочие warns — только лог, без сводной строки."""
    win, app = _make_win()
    try:
        import app.window as w

        class _BoomMessageBox:
            created = []

            def __init__(self, *a, **k):
                _BoomMessageBox.created.append(a)
                raise AssertionError("QMessageBox на старте ЗАПРЕЩЁН (§7.4)")

        orig_mb = w.QMessageBox
        w.QMessageBox = _BoomMessageBox
        warns_log = []
        orig_warn = w.log.warning
        w.log.warning = lambda msg, *a: warns_log.append(msg % a if a
                                                      else msg)
        try:
            bak_warn = ("settings.json повреждён (тест) — применена "
                        "резервная копия settings.json.bak "
                        "(последние сохранённые настройки)")
            win.show_settings_warnings([bak_warn])
            lbl = getattr(win, "_settings_warnings_label", None)
            check(lbl is not None, "statusBar-виджет создан")
            check(lbl.text() == "Настройки восстановлены из резервной "
                                "копии — всё работает как обычно",
                  "дословная сводная строка: %r" % lbl.text())
            check(lbl.isVisible(), "строка видна")
            check(not _BoomMessageBox.created, "QMessageBox НЕ создан")
            check(any("резервная копия" in m for m in warns_log),
                  "warns продублирован в лог")
            # Прочие warns (не про .bak) — только лог, без сводной строки.
            lbl.setText("")
            lbl.setVisible(False)
            warns_log.clear()
            win.show_settings_warnings(
                ["settings.json не найден — применены настройки по "
                 "умолчанию"])
            check(not lbl.isVisible(),
                  "не-.bak warns сводную строку НЕ показывают")
            check(warns_log, "прочие warns — в лог")
            # Пустой список — no-op.
            win.show_settings_warnings([])
            app.processEvents()
        finally:
            w.QMessageBox = orig_mb
            w.log.warning = orig_warn
    finally:
        win.close()


def main():
    test_age_thresholds_single_source()
    test_banner_after_fresh_sync()
    test_banner_text_dump_date()
    test_banner_age_not_duplicated()
    test_fetched_at_not_market_updated()
    test_age_tooltip_v1_text()
    test_edsm_unknown_ui_consistency()
    test_chain_flag_from_leg_flags()
    test_cargo_unknown_when_no_data_date()
    test_settings_warnings_ui()
    print("OK test_economy_age_consistency: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())