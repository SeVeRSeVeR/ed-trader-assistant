"""Волна 4 (06B, 2026-12-28) — интеграция модулей волны 4A в app/window.py.

Покрытие (карточки 2/6/7/8/9/14/15 этапа 06B, интегратор E3):
  п.2  «Мой корабль: подтянуть Loadout»: журнал без Loadout — честное
       сообщение (UI не тронут); журнал с Loadout — сводка под кнопкой;
  п.15 «Карточка корабля»: полный диалог (масса без/с грузом [ОЦЕНКА],
       дальность прыжка, модули RU+EN) и честный путь без журнала/каталога;
  п.14 «Куда продать товар»: комбо из Cargo.json (реальные тонны -> спинбокс),
       клик — страница результатов с дисклеймером (или честное сообщение);
  п.9  разбивка сессии торговля/добыча/миссии + счётчик событий вне расчёта
       в диалоге «Фактический заработок сессии из журнала»;
  п.7  «Маршрут поездок» без плана — честный статус-лейбл; колонка «Порядок»
       таблицы плана на месте (9 колонок);
  п.8  «Экспорт фита…»/«Экспорт плана…» без фита/плана — честные сообщения;
       юнит-вызов fit_export.export_text (файл создаётся, пустой — нет);
  п.6  строка «Цена фита / Rebuy»: скрыта без фита, видна с synthetic-результатом;
  тултипы всех новых кнопок; абзацы «Помощи» 23–28 с реальными именами.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python -m pytest app/tests/test_window_wave4.py -x -q
или скриптом:
    QT_QPA_PLATFORM=offscreen python app/tests/test_window_wave4.py

Изоляция — как в test_window_wave3.py: sync_service.ROOT/STATE_FILE —
временный каталог; сеть — subprocess-заглушка; ED_TRADER_USER_DATA/
ED_JOURNAL_DIR — временный каталог (setdefault ДО импорта app). Живых
HTTP-запросов нет. knowledge/ed.db и data/ — только чтение.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Изоляция пользовательских данных ДО импорта app.* (run_all.py выставляет
# эти переменные сам — setdefault их бережёт).
_UD_TMP = tempfile.mkdtemp(prefix="ed_wave4_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD_TMP)
_JDIR = os.path.join(_UD_TMP, "empty_journal")
os.makedirs(_JDIR, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JDIR)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Хелперы изоляции и синтетики — из волны 1 (единый образец)
from test_window_trust_fixes import (  # noqa: E402
    _IsolatedSync, _now_iso, check, wait_until, _make_window, _qapp)
# Ручные контекст-менеджеры и заглушка QMessageBox — из волны 3 (паттерн)
from test_window_wave3 import _env_journal, _patched, _FakeMsgBox  # noqa: E402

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

# Реальные символы ed.db (те же, что в test_loadout_fit.py — проверены запросом)
PROSPECTOR = "Int_DroneControl_Prospector_Size1_Class5"
SHIELD = "Int_ShieldGenerator_Size2_Class1"
LASER = "Hpt_MiningLaser_Fixed_Small"
UNKNOWN = "int_test_unknown_module"


def _journal_dir(lines: list, prefix: str = "ed_wave4_journal_") -> Path:
    """Временный катал журнала с указанными событиями (одна строка JSON на событие)."""
    d = Path(tempfile.mkdtemp(prefix=prefix))
    (d / "Journal.2026-12-28T200000.01.log").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n",
        encoding="utf-8")
    return d


def _cargo_json(timestamp: str, items: list, count_t) -> dict:
    return {"timestamp": timestamp, "Count": count_t,
            "Inventory": [{"Name": n, "Count": c} for n, c in items]}


class _DialogCapture:
    """Перехват _show_text_dialog(parent, title, text) — запись вызовов."""

    def __init__(self):
        self.calls = []

    def __call__(self, parent, title, text):
        self.calls.append((title, text))


def _fixture_loadout_events():
    """Loadout hauler: 3 реальных модуля (1 ВЫКЛЮЧЕН, 1 повреждён) + неизвестный."""
    return {
        "timestamp": "2026-12-28T20:00:00Z", "event": "Loadout",
        "Ship": "hauler", "ShipName": "Test Hauler",
        "Modules": [
            {"Item": PROSPECTOR, "On": False, "Health": 1.0},
            {"Item": SHIELD, "On": True, "Health": 0.6},
            {"Item": LASER, "On": True, "Health": 1.0},
            {"Item": UNKNOWN, "On": True, "Health": 1.0},
        ]}


# ------------------------------------------------------- п.2: Loadout-basis


def test_loadout_button_no_journal_honest():
    """п.2: журнал без события Loadout — честное сообщение, UI не тронут."""
    from app import loadout_fit
    jdir = Path(tempfile.mkdtemp(prefix="ed_wave4_empty_"))
    import app.window as wmod
    _FakeMsgBox.calls.clear()
    with _env_journal(jdir), _patched(wmod, "QMessageBox", _FakeMsgBox), \
            _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win.ft_loadout_btn.click()
            wait_until(lambda: bool(_FakeMsgBox.calls))
            check(_FakeMsgBox.calls and _FakeMsgBox.calls[-1][0] == "information"
                  and _FakeMsgBox.calls[-1][2] == loadout_fit.NO_LOADOUT_MESSAGE,
                  "честное сообщение NO_LOADOUT_MESSAGE: %s" % (_FakeMsgBox.calls,))
            check(win.ft_loadout_label.isHidden(),
                  "лейбл сводки под кнопкой скрыт при !ok")
        finally:
            win.close()


def test_loadout_button_with_journal_summary():
    """п.2: журнал с Loadout — сводка под кнопкой видна (корабль журнала
    упоминается; при пустом каталоге FakeDataLayer — честная строка «не найден
    в комбо», без падения)."""
    jdir = _journal_dir([_fixture_loadout_events()])
    import app.window as wmod
    _FakeMsgBox.calls.clear()
    with _env_journal(jdir), _patched(wmod, "QMessageBox", _FakeMsgBox), \
            _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win.ft_loadout_btn.click()
            txt = win.ft_loadout_label.text()
            check(not win.ft_loadout_label.isHidden() and txt.strip() != "",
                  "сводка Loadout-basis показана под кнопкой: %r" % txt[:200])
            check("hauler" in txt.lower(),
                  "корабль журнала «hauler» упомянут в сводке: %r" % txt[:300])
            check(not _FakeMsgBox.calls,
                  "ok-путь не показывает QMessageBox: %s" % (_FakeMsgBox.calls,))
        finally:
            win.close()


# ---------------------------------------------------- п.15: Карточка корабля

_FAKE_CARD_CATALOG = {
    "ships": [{"id": "hauler", "name": "Hauler", "hull_mass_t": 14.0,
               "fuel_tank_t": 4.0, "base_armour": 0, "pad_size": "medium"}],
    "modules": [], "core_modules": None, "core_by_symbol": {},
    "systems_xyz": {},
}


def test_ship_card_full_dialog():
    """п.15: журнал Loadout + Cargo.json + каталог — диалог с массами
    без/с грузом [ОЦЕНКА], дальностью прыжка, живучестью и модулями RU+EN."""
    jdir = _journal_dir([_fixture_loadout_events()])
    (jdir / "Cargo.json").write_text(json.dumps(
        _cargo_json(_now_iso(0.1), [("gold", 30)], 30)), encoding="utf-8")
    cap = _DialogCapture()
    import app.window as wmod
    with _env_journal(jdir), _patched(wmod, "_show_text_dialog", cap), \
            _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win._equip_catalog = lambda: _FAKE_CARD_CATALOG
            win._show_ship_card()
            check(cap.calls, "диалог «Карточка корабля» открыт")
            title, joined = cap.calls[-1]
            check("Карточка корабля" in title and "Hauler" in title,
                  "заголовок карточки: %r" % title)
            check("Масса без груза [ОЦЕНКА]" in joined,
                  "масса без груза [ОЦЕНКА] (терминология EDSY ru): %r" % joined[:400])
            check("Масса с грузом" in joined and "Cargo.json" in joined,
                  "масса с грузом по Cargo.json")
            check("Дальность прыжка" in joined,
                  "дальность прыжка (или честный fallback) в карточке")
            check("Трюм" in joined or "Ёмкость трюма" in joined,
                  "трюм в карточке")
            check("Живучесть" in joined, "живучесть [ОЦЕНКА] (или честная строка)")
            check("Установленные модули" in joined,
                  "список установленных модулей RU+EN")
            check("[RU:" in joined or "RU-имя не найдено" in joined,
                  "RU-имена модулей (или честный fallback): %r" % joined[-400:])
            check("(ВЫКЛЮЧЕН)" in joined or "повреждён" in joined,
                  "статусы модулей (ВЫКЛЮЧЕН/повреждён)")
        finally:
            win.close()


def test_ship_card_honest_no_ship():
    """п.15: нет журнала и корабля в каталоге — честное сообщение, без падения."""
    jdir = Path(tempfile.mkdtemp(prefix="ed_wave4_empty_"))
    cap = _DialogCapture()
    import app.window as wmod
    with _env_journal(jdir), _patched(wmod, "_show_text_dialog", cap), \
            _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win._show_ship_card()
            check(cap.calls, "диалог карточки открыт и в честном пути")
            check("Корабль не определён" in cap.calls[-1][1],
                  "честная строка «Корабль не определён»: %r" % cap.calls[-1][1][:200])
        finally:
            win.close()


# ------------------------------------------- п.14: «Куда продать товар»


def test_sell_combo_from_cargo_and_click():
    """п.14: комбо «Продать товар» заполняется из Cargo.json (реальные тонны
    -> спинбокс объёма); клик «Куда продать товар» — страница результатов с
    дисклеймером «КУДА ПРОДАТЬ ТОВАР» (офлайн; 0 вариантов — тоже честно)
    ИЛИ честное QMessageBox."""
    jdir = _journal_dir([
        _fixture_loadout_events(),
        {"timestamp": _now_iso(0.05), "event": "Location",
         "StarSystem": "Sol", "Docked": True,
         "StationName": "Abraham Station", "MarketID": 123},
    ])
    (jdir / "Cargo.json").write_text(json.dumps(
        _cargo_json(_now_iso(0.1), [("gold", 30)], 30)), encoding="utf-8")
    import app.window as wmod
    _FakeMsgBox.calls.clear()
    with _env_journal(jdir), _patched(wmod, "QMessageBox", _FakeMsgBox), \
            _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win._refresh_sell_commodities()
            check(win.sell_commodity_combo.count() >= 1,
                  "комбо «Продать товар» непустое (Cargo.json)")
            srcs = [win.sell_commodity_combo.itemData(i).get("source", "")
                    for i in range(win.sell_commodity_combo.count())]
            check(any("Cargo.json" in s for s in srcs),
                  "источник «трюм (Cargo.json, ...)»: %s" % srcs)
            check(win.sell_volume_spin.value() == 30,
                  "объём по умолчанию = тоннаж Cargo.json (30 т): %d"
                  % win.sell_volume_spin.value())
            win.sell_go_btn.click()
            wait_until(lambda: win.states.currentWidget() is win._results_page
                       or bool(_FakeMsgBox.calls))
            if win.states.currentWidget() is win._results_page:
                check("КУДА ПРОДАТЬ ТОВАР" in win.disclaimer.text(),
                      "дисклеймер «КУДА ПРОДАТЬ ТОВАР»: %r" % win.disclaimer.text()[:300])
            else:
                check(bool(_FakeMsgBox.calls),
                      "офлайн без вариантов — честное сообщение: %s"
                      % (_FakeMsgBox.calls,))
        finally:
            win.close()


def test_sell_combo_empty_honest():
    """п.14: пустые источники — клик показывает честное сообщение."""
    jdir = Path(tempfile.mkdtemp(prefix="ed_wave4_empty_"))
    import app.window as wmod
    _FakeMsgBox.calls.clear()
    with _env_journal(jdir), _patched(wmod, "QMessageBox", _FakeMsgBox), \
            _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win._refresh_sell_commodities()
            check(win.sell_commodity_combo.count() == 0,
                  "комбо пусто без источников")
            win.sell_go_btn.click()
            check(_FakeMsgBox.calls and _FakeMsgBox.calls[-1][0] == "information"
                  and "нет товара" in _FakeMsgBox.calls[-1][2].lower(),
                  "честное сообщение «нет товара»: %s" % (_FakeMsgBox.calls,))
        finally:
            win.close()


# ------------------------------------------- п.9: разбивка сессии


def test_session_profit_breakdown():
    """п.9: диалог «Фактический заработок сессии» содержит разбивку
    торговля/добыча/миссии и честный счётчик событий вне расчёта."""
    jdir = _journal_dir([
        {"timestamp": _now_iso(2.0), "event": "MarketSell", "Type": "gold",
         "Count": 10, "SellPrice": 5000, "AvgPricePaid": 3000,
         "TotalSale": 50000},
        {"timestamp": _now_iso(1.5), "event": "MissionCompleted",
         "Reward": 150000},
        {"timestamp": _now_iso(1.0), "event": "Docked",
         "StationName": "Abraham Station"},
        {"timestamp": _now_iso(0.5), "event": "FSDJump",
         "StarSystem": "Sol"},
    ])
    cap = _DialogCapture()
    import app.window as wmod
    with _env_journal(jdir), _patched(wmod, "_show_text_dialog", cap), \
            _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win._show_session_profit()
            check(cap.calls, "диалог «Фактический заработок сессии» открыт")
            joined = cap.calls[-1][1]
            check("4. Разбивка сессии" in joined,
                  "секция разбивки сессии: %r" % joined[:500])
            check("• Торговля:" in joined and "• Миссии:" in joined,
                  "корзины торговля/миссии в разбивке")
            check("Событий вне расчёта заработка" in joined,
                  "честный счётчик неизвестных событий (Docked/FSDJump)")
            check("прогноз не передан" in joined,
                  "сравнение с прогнозом — честная строка без выдуманного прогноза")
        finally:
            win.close()


# --------------------------- п.7/п.8: маршрут и экспорт — честные пути


def test_route_and_export_honest_paths():
    """п.7/п.8: без плана закупки «Маршрут поездок» и «Экспорт плана…» —
    честный статус-лейбл; «Экспорт фита…» без фита — честное предупреждение."""
    jdir = Path(tempfile.mkdtemp(prefix="ed_wave4_empty_"))
    import app.window as wmod
    _FakeMsgBox.calls.clear()
    with _env_journal(jdir), _patched(wmod, "QMessageBox", _FakeMsgBox), \
            _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win.ft_route_btn.click()
            check("план закупки ещё не построен" in win.ft_plan_status_label.text(),
                  "маршрут без плана — честный статус: %r"
                  % win.ft_plan_status_label.text()[:200])
            win.ft_export_plan_btn.click()
            check("план закупки ещё не построен" in win.ft_plan_status_label.text(),
                  "экспорт плана без плана — честный статус: %r"
                  % win.ft_plan_status_label.text()[:200])
            win.ft_export_fit_btn.click()
            check(_FakeMsgBox.calls and _FakeMsgBox.calls[-1][0] == "warning"
                  and "экспортировать нечего" in _FakeMsgBox.calls[-1][2].lower(),
                  "экспорт фита без фита — честное предупреждение: %s"
                  % (_FakeMsgBox.calls,))
        finally:
            win.close()


def test_export_text_unit():
    """п.8 (юнит machinery 4A): export_text пишет файл; пустой контент —
    файл НЕ создаётся, честное сообщение."""
    from app import fit_export
    with tempfile.TemporaryDirectory(prefix="ed_wave4_export_") as td:
        path, msg = fit_export.export_text("тест\nстрока\n", "unit_test",
                                           out_dir=td)
        check(path is not None and Path(path).is_file(),
              "export_text создаёт файл: %s (%s)" % (path, msg))
        check(Path(path).read_text(encoding="utf-8") == "тест\nстрока\n",
              "содержимое файла сохранено")
        path2, msg2 = fit_export.export_text("", "unit_empty", out_dir=td)
        check(path2 is None and msg2.strip() != "",
              "пустой контент — файл не создаётся, честное сообщение: %s" % msg2)


# ------------------------------------------- п.6: строка цены фита


def test_fit_cost_line_states():
    """п.6: без фита строка цены скрыта; с synthetic-результатом видна и
    содержит цену/страховку (или честную ошибку — не падать)."""
    jdir = Path(tempfile.mkdtemp(prefix="ed_wave4_empty_"))
    with _env_journal(jdir), _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win._update_fit_cost_line(None)
            check(win.ft_cost_label.isHidden(),
                  "без фита строка цены фита скрыта")
            win._update_fit_cost_line({"ship_id": "hauler", "positions": []})
            txt = win.ft_cost_label.text()
            check(not win.ft_cost_label.isHidden() and txt.strip() != "",
                  "строка цены фита видна: %r" % txt[:300])
            check(any(k in txt for k in ("страховка", "Rebuy", "[ОЦЕНКА]",
                                         "каталожн", "ошибка")),
                  "содержит цену/страховку/честную ошибку: %r" % txt[:300])
        finally:
            win.close()


# ------------------------------- п.7 колонка «Порядок», тултипы, «Помощь»


def test_order_column_tooltips_and_help():
    """п.7: колонка «Порядок» в таблице плана (9 колонок); тултипы всех новых
    кнопок; абзацы «Помощи» 23–28 с реальными именами."""
    jdir = Path(tempfile.mkdtemp(prefix="ed_wave4_empty_"))
    with _env_journal(jdir), _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            t = win.ft_plan_table
            check(t.columnCount() == 9,
                  "таблица плана закупки: 9 колонок (8 прежних + «Порядок»): %d"
                  % t.columnCount())
            hdr = t.horizontalHeaderItem(8)
            check(hdr is not None and hdr.text() == "Порядок",
                  "заголовок колонки 8 — «Порядок»: %s"
                  % (hdr.text() if hdr else "None"))
            for name in ("ft_loadout_btn", "ft_ship_card_btn", "set_ship_card_btn",
                         "ft_export_fit_btn", "ft_export_plan_btn", "ft_route_btn",
                         "sell_go_btn", "ft_cost_label", "sell_commodity_combo",
                         "sell_volume_spin"):
                wdg = getattr(win, name, None)
                check(wdg is not None and (wdg.toolTip() or "").strip() != "",
                      "тултип %s непустой" % name)
            titles = [ti for ti, _tx in win._help_topics]
            by_num = {ti.split(".", 1)[0]: ti for ti in titles if "." in ti}
            for num, key in (("23", "Loadout"), ("24", "Карточка корабля"),
                             ("25", "Маршрут поездок"), ("26", "Rebuy"),
                             ("27", "Куда продать товар"), ("28", "азбивка")):
                ti = by_num.get(num, "")
                check(key.lower() in ti.lower(),
                      "абзац «Помощи» %s содержит %r: %r" % (num, key, ti))
            joined25 = dict(win._help_topics).get(
                next(ti for ti, _ in win._help_topics if ti.startswith("25.")), "")
            check("Экспорт фита…" in joined25 and "Экспорт плана…" in joined25,
                  "абзац 25 с реальными именами кнопок экспорта")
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