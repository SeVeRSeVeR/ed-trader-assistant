"""Волна 6 (этап 06B, 2026-12-28) — интеграция волн 5B в app/window.py.

Покрытие (карточки 10/16/19 консенсуса, интегратор E3):
  п.10 «История рейсов из журнала»: пустой журнал — честное сообщение
       format_trip_history_text; два файла журнала — строки по товару,
       «прибыль неизвестна (нет AvgPricePaid)», CR/ч [ОЦЕНКА], пометка
       повреждённых строк;
  п.16 «Сравнить сборки»: диалог с двумя селекторами — дельта-таблица
       (6 метрик + winner-строка); ValueError (неизвестный пресет) — честный
       статус; пустой каталог кораблей — честное предупреждение;
  п.19 «Сырой DPS: агрегация»: агрегат по оружию фита (T/K/E) с формулой
       damage×clip/(clip×fireint+reload); майнинг-лазеры (grp 'ml')
       исключены; пустой агрегат — честный текст; без фита — честное
       предупреждение;
  тултипы трёх новых кнопок; абзацы «Помощи» 29–31 с реальными именами.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python -m pytest app/tests/test_window_wave6.py -x -q
или скриптом:
    QT_QPA_PLATFORM=offscreen python app/tests/test_window_wave6.py

Изоляция — как в test_window_wave3/4.py: sync_service.ROOT/STATE_FILE —
временный каталог; сеть — subprocess-заглушка; ED_TRADER_USER_DATA/
ED_JOURNAL_DIR — временный каталог (setdefault ДО импорта app). Живых
HTTP-запросов нет. knowledge/ed.db и data/ — только чтение. Файлы 6B
(test_mining, cache_db, sync_service, golden) НЕ запускаются.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Изоляция пользовательских данных ДО импорта app.* (run_all.py выставляет
# эти переменные сам — setdefault их бережёт).
_UD_TMP = tempfile.mkdtemp(prefix="ed_wave6_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD_TMP)
_JDIR = os.path.join(_UD_TMP, "empty_journal")
os.makedirs(_JDIR, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JDIR)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Хелперы изоляции и синтетики — из волны 1 (единый образец)
from test_window_trust_fixes import (  # noqa: E402
    _IsolatedSync, _now_iso, check, wait_until, _make_window, _qapp,
    _denorm)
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


class _DialogCapture:
    """Перехват _show_text_dialog(parent, title, text) — запись вызовов."""

    def __init__(self):
        self.calls = []

    def __call__(self, parent, title, text):
        self.calls.append((title, text))


# ------------------------------------------- п.10: история рейсов


def _trip_journal_dir() -> Path:
    """ДВА файла журнала: (1) рейс с прибылью и стыковкой (CR/ч считается);
    (2) продажа без AvgPricePaid + повреждённая строка (честные пометки)."""
    d = Path(tempfile.mkdtemp(prefix="ed_wave6_trips_"))
    f1 = [
        {"timestamp": _now_iso(1.0), "event": "Location",
         "StarSystem": "Sol", "Docked": True,
         "StationName": "Abraham Station", "MarketID": 123},
        {"timestamp": _now_iso(0.0), "event": "MarketSell", "Type": "gold",
         "Count": 10, "SellPrice": 5000, "AvgPricePaid": 3000,
         "TotalSale": 50000},
    ]
    (d / "Journal.2026-12-28T200000.01.log").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in f1) + "\n",
        encoding="utf-8")
    f2 = [
        {"timestamp": _now_iso(26.0), "event": "MarketSell",
         "Type": "platinum", "Count": 4, "SellPrice": 40000,
         "TotalSale": 160000},
    ]
    lines2 = [json.dumps(x, ensure_ascii=False) for x in f2]
    lines2.append('{"event": "FSDJump"')  # недописанная строка — битый JSON
    (d / "Journal.2026-12-27T100000.01.log").write_text(
        "\n".join(lines2) + "\n", encoding="utf-8")
    return d


def test_trip_history_empty_journal():
    """п.10: пустой каталог журнала — честное сообщение из format_trip_history_text."""
    jdir = Path(tempfile.mkdtemp(prefix="ed_wave6_empty_"))
    cap = _DialogCapture()
    import app.window as wmod
    with _env_journal(jdir), _patched(wmod, "_show_text_dialog", cap), \
            _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win.trip_history_btn.click()
            check(cap.calls, "диалог истории рейсов открыт")
            check("Рейсы не найдены" in cap.calls[-1][1],
                  "честное сообщение пустого журнала: %r" % cap.calls[-1][1][:200])
        finally:
            win.close()


def test_trip_history_two_files():
    """п.10: два файла — строки по товару, прибыль/«неизвестна», CR/ч
    [ОЦЕНКА], пометка повреждённых строк."""
    jdir = _trip_journal_dir()
    cap = _DialogCapture()
    import app.window as wmod
    with _env_journal(jdir), _patched(wmod, "_show_text_dialog", cap), \
            _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win.trip_history_btn.click()
            check(cap.calls, "диалог истории рейсов открыт")
            joined = cap.calls[-1][1]
            check("История рейсов из игрового журнала" in joined,
                  "заголовок истории рейсов")
            check("gold" in joined.lower(),
                  "строка товара gold (журнал/ed.db имя): %r" % joined[:400])
            check("[ОЦЕНКА]" in joined,
                  "CR/ч помечен [ОЦЕНКА] (модель времени): %r" % joined[:400])
            check("прибыль неизвестна (нет AvgPricePaid)" in joined,
                  "честная прибыль без AvgPricePaid (файл 2)")
            check("повреждённых/недописанных строк пропущено" in joined,
                  "пометка повреждённой строки журнала (файл 2)")
            check("160000" in joined or "160 000" in joined,
                  "выручка файла 2 в отчёте")
        finally:
            win.close()


# ------------------------------------------- п.16: сравнить сборки

_COMPARE_CATALOG = {
    "ships": [
        {"id": "hauler", "name": "Hauler", "hull_mass_t": 14.0,
         "retail_cost_cr": 72000, "base_armour": 0, "fuel_tank_t": 4.0,
         "pad_size": "medium"},
        {"id": "adder", "name": "Adder", "hull_mass_t": 30.0,
         "retail_cost_cr": 72000, "base_armour": 0, "fuel_tank_t": 4.0,
         "pad_size": "small"},
    ],
    "modules": [], "core_modules": None, "core_by_symbol": {},
    "systems_xyz": {},
}


def test_compare_dialog_delta_table():
    """п.16: диалог двух селекторов — дельта-таблица 6 метрик + winner-строка;
    смена пресета B пересчитывает; неизвестный пресет — честный статус."""
    import app.window as wmod
    _FakeMsgBox.calls.clear()
    with _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win._equip_catalog = lambda: _COMPARE_CATALOG
            win.ft_compare_btn.click()
            dlg = getattr(win, "_ft_compare_dlg", None)
            check(dlg is not None, "диалог «Сравнить сборки» открыт")
            check("Сравнить сборки" in dlg.windowTitle(),
                  "заголовок диалога: %r" % dlg.windowTitle())
            # Пресеты диалога — реальные ключи fit_engine
            pk_b = dlg._cmp_combo_b_preset
            check(pk_b.count() >= 2,
                  "комбо пресетов B непустое (%d)" % pk_b.count())
            # Прогон по умолчанию (A==B: hauler/laser_mining) — «Явного перевеса»
            dlg._cmp_run_btn.click()
            res_txt = dlg._cmp_result.toPlainText()
            check("Готово" in dlg._cmp_status.text(),
                  "статус успешного сравнения: %r" % dlg._cmp_status.text())
            check("Сравнение сборок (дельта B - A)" in res_txt,
                  "заголовок дельта-таблицы")
            for metric in ("Мощность / баланс", "Сухая масса", "Трюм",
                           "Прыжок", "Каталожная цена", "Живучесть"):
                check(metric in res_txt, "метрика %r в дельта-таблице" % metric)
            check("Явного перевеса" in res_txt or "выигрывает" in res_txt,
                  "winner-строка сравнения")
            # Смена пресета B на trade — пересчёт без падения
            idx = pk_b.findData("trade")
            check(idx >= 0, "пресет «trade» есть в комбо")
            pk_b.setCurrentIndex(idx)
            dlg._cmp_run_btn.click()
            check("Готово" in dlg._cmp_status.text()
                  and "Сравнение сборок" in dlg._cmp_result.toPlainText(),
                  "пересчёт со сменённым пресетом B: %r" % dlg._cmp_status.text())
            # ValueError-ветка: неизвестный пресет — честный статус, без падения
            pk_b.addItem("нет такого пресета", "no_such_preset_xyz")
            pk_b.setCurrentIndex(pk_b.count() - 1)
            dlg._cmp_run_btn.click()
            check("Сравнение не выполнено" in dlg._cmp_status.text(),
                  "ValueError (неизвестный пресет) — честный статус: %r"
                  % dlg._cmp_status.text())
        finally:
            win.close()


def test_compare_no_catalog_honest():
    """п.16: каталог кораблей недоступен (FakeDataLayer) — честное предупреждение."""
    import app.window as wmod
    _FakeMsgBox.calls.clear()
    with _patched(wmod, "QMessageBox", _FakeMsgBox), _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win.ft_compare_btn.click()
            check(_FakeMsgBox.calls and _FakeMsgBox.calls[-1][0] == "warning"
                  and "Каталог кораблей ed.db недоступен" in _FakeMsgBox.calls[-1][2],
                  "честное предупреждение пустого каталога: %s"
                  % (_FakeMsgBox.calls,))
        finally:
            win.close()


# ------------------------------------------- п.19: сырой DPS

_DPS_WEAPON_POS = {
    "fitted": True, "grp": "wp", "cls": 2, "rating": "F", "label": "wp1",
    "kind": "hardpoint", "symbol": "test_pulse_laser",
    "module": {"name": "TestPulseLaser", "damage": 10.0,
               "extra": {"damagedist": {"K": 1.0}, "fireint": 0.06,
                         "clip": 30, "reload": 2.0}}}
# damage 10, clip 30, fireint 0.06, reload 2.0 -> цикл 3.8 с ->
# DPS 10×30/3.8 = 78.947… -> round(2) = 78.95 -> формат «79.0 DPS»
_DPS_ML_POS = {
    "fitted": True, "grp": "ml", "cls": 1, "rating": "F", "label": "ml1",
    "kind": "hardpoint", "symbol": "test_mining_laser",
    "module": {"name": "MiningLaserFixture", "damage": 8.0,
               "extra": {"damagedist": {"K": 1.0}}}}


def test_dps_no_fit_honest():
    """п.19: фит не построен (FakeDataLayer) — честное предупреждение."""
    import app.window as wmod
    _FakeMsgBox.calls.clear()
    with _patched(wmod, "QMessageBox", _FakeMsgBox), _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win.ft_dps_btn.click()
            check(_FakeMsgBox.calls and _FakeMsgBox.calls[-1][0] == "warning"
                  and "Фит не построен" in _FakeMsgBox.calls[-1][2],
                  "честное предупреждение без фита: %s" % (_FakeMsgBox.calls,))
        finally:
            win.close()


def test_dps_aggregation_and_ml_filter():
    """п.19: агрегат DPS по оружию фита (формула damage×clip/(clip×fireint+
    reload)); майнинг-лазер (grp 'ml') ИСКЛЮЧЁН; оговорка «без учёта
    брони/резистов» присутствует."""
    jdir = Path(tempfile.mkdtemp(prefix="ed_wave6_empty_"))
    cap = _DialogCapture()
    import app.window as wmod
    with _env_journal(jdir), _patched(wmod, "_show_text_dialog", cap), \
            _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win._fit_result = {"positions": [_DPS_WEAPON_POS, _DPS_ML_POS]}
            win.ft_dps_btn.click()
            check(cap.calls, "диалог DPS открыт")
            joined = cap.calls[-1][1]
            check("TestPulseLaser" in joined, "оружие фита в агрегате")
            # Формула combat_math: damage×clip/(clip×fireint+reload) =
            # 10×30/(30×0.06+2.0) = 78.947… -> round(…,2)=78.95 -> «79.0 DPS»
            check("79.0 DPS" in joined,
                  "DPS по формуле damage×clip/(clip×fireint+reload) = 79.0: %r"
                  % joined[:400])
            check("MiningLaserFixture" not in joined,
                  "майннинг-лазер (grp 'ml') исключён из агрегата")
            check("БЕЗ учёта брони/резистов противника" in joined,
                  "обязательная оговорка карточки 19")
            check("Термический (T)" in joined and "Кинетический (K)" in joined
                  and "Фракционный (E)" in joined,
                  "ключи T/K/E присутствуют (0.0 при отсутствии)")
        finally:
            win.close()


def test_dps_empty_positions_honest():
    """п.19: пустой состав фита — честный текст «DPS не агрегирован»."""
    jdir = Path(tempfile.mkdtemp(prefix="ed_wave6_empty_"))
    cap = _DialogCapture()
    import app.window as wmod
    with _env_journal(jdir), _patched(wmod, "_show_text_dialog", cap), \
            _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win._fit_result = {"positions": []}
            win.ft_dps_btn.click()
            check(cap.calls, "диалог DPS открыт и в пустом пути")
            joined = cap.calls[-1][1]
            check("DPS не агрегирован" in joined,
                  "честный пустой агрегат: %r" % joined[:300])
            check("выдуманные DPS не показываются" in joined,
                  "оговорка о выдуманных DPS")
        finally:
            win.close()


# ------------------------------- тултипы и абзацы «Помощи»


def test_tooltips_and_help_topics_wave6():
    """Тултипы трёх новых кнопок непустые; абзацы «Помощи» 29–31 с реальными
    именами кнопок и блоков."""
    jdir = Path(tempfile.mkdtemp(prefix="ed_wave6_empty_"))
    with _env_journal(jdir), _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            for name in ("trip_history_btn", "ft_compare_btn", "ft_dps_btn"):
                wdg = getattr(win, name, None)
                check(wdg is not None and (wdg.toolTip() or "").strip() != "",
                      "тултип %s непустой" % name)
            # Этап 08 (§3.3): тултипы нормализованы (возможны ZWSP/переносы) —
            # подстрочные проверки по исходному тексту через снятие
            # нормализации (образец test_window_stage05_ui.py).
            tips = {name: _denorm(getattr(win, name).toolTip() or "")
                    for name in ("trip_history_btn", "ft_compare_btn", "ft_dps_btn")}
            check("Journal.*.log" in tips["trip_history_btn"],
                  "тултип истории рейсов указывает источник (файлы журнала)")
            check("базового FSD пресета" in tips["ft_compare_btn"],
                  "тултип сравнения честно про базовый FSD пресета")
            check("ml" in tips["ft_dps_btn"] and "ИСКЛЮЧЕНЫ" in tips["ft_dps_btn"],
                  "тултип DPS честно про исключение майнинг-лазеров")
            titles = [ti for ti, _tx in win._help_topics]
            by_num = {ti.split(".", 1)[0]: ti for ti in titles if "." in ti}
            check("История рейсов из журнала" in by_num.get("29", ""),
                  "абзац 29 «Помощи» — история рейсов")
            check("Сравнить сборки" in by_num.get("30", ""),
                  "абзац 30 «Помощи» — сравнение сборок")
            check("Сырой DPS" in by_num.get("31", ""),
                  "абзац 31 «Помощи» — сырой DPS")
            h29 = dict(win._help_topics)[
                next(ti for ti, _ in win._help_topics if ti.startswith("29."))]
            check("Временные модели" in h29,
                  "абзац 29 указывает блок «Временные модели» настроек")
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