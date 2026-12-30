"""app/tests/test_region_empty_cause.py — DEF-006 (вердикт 04 §3):
пустое состояние/плашки причин.

Покрывает (план D5 + D2 §2.5, каноническое имя D5):
  (1) M1-FL-004/Ж-10в: пустое состояние НЕ винит капитал без доказательства
      (запрещённые фрагменты «ограничен вашим капиталом»/«не хватает на
      1 т товара» убраны); диагностика по ФОРМЕ называет реальную причину
      (мин. прибыль/маржа, строгие фильтры);
  (2) M1-FL-012: age ВКЛ + пустая выдача — фрагмент «фильтр возраста» +
      U8-кнопка «Снять фильтр возраста» ВИДНА;
  (3) M1-FL-013/U8-маршрутизация: клик снимает галочку и зовёт
      run_region_search для region/region_thin (НЕ run_search); v1 —
      run_search; в фазе 1 (token-guard) поиск НЕ запускается;
  (4) M3-PL-006 case B: thin-ветка age ВКЛ + данные есть — текст НЕ
      «сохранённых данных нет», а «отсеяны фильтром возраста (≤ N ч)» +
      U8-кнопка на пустой странице;
  (5) DEF-006 п.2: `_last_age_filter` ставится в _proceed_offline_search и
      _proceed_hybrid_search (образец :4473) — читатель :5971 видит
      снимок поиска;
  (6) M2-V1CAP-004: v1-generic пустое состояние при age ВЫКЛ — строка
      диагностики причин (те же предикаты формы), без обвинения капитала;
  (7) M1-FL-012/v2-плашки: второй проход age_hidden в FastLocalWorker
      считается ВСЕГДА при age ON (гейт `and offers:` снят) — подсказка
      «без фильтра нашлось бы N» работает и для пустой выдачи.

Изоляция: офлайн, без сети; ED_TRADER_USER_DATA/ED_JOURNAL_DIR — временный
каталог (setdefault ДО импорта app). Хелперы окна — из
test_quick_activity_pairing (_make_win/_FakeWorker/check). knowledge/ed.db
и data/ — только чтение.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_region_empty_cause.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_empty_cause_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app" / "tests"))

from test_quick_activity_pairing import (  # noqa: E402
    _FakeWorker, _make_win, check)


def _qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _old_data_cache() -> dict:
    """Кэш «HIP 97950»: две станции с рынком 51 ч назад — пара Gold-класса
    существует без фильтра возраста и отсекается при пороге 24 ч."""
    old = _iso(datetime.now(timezone.utc) - timedelta(hours=51))
    return {
        "meta": {"anchor": "HIP 97950", "radius_ly": 10.0,
                 "generated_at": _iso(datetime.now(timezone.utc)),
                 "source": "test", "stats": {}},
        "anchor": {"name": "HIP 97950", "coords": {"x": 0, "y": 0, "z": 0}},
        "systems": [{
            "name": "HIP 97950", "id64": 2557619442410,
            "coords": {"x": 0, "y": 0, "z": 0},
            "stations": [
                {"id": 1, "name": "Chamberlain's Rest", "type": "Coriolis",
                 "landing_pads": {"large": True, "medium": True,
                                  "small": True},
                 "market_update_time": old, "data_date": old,
                 "prohibited_commodities": [],
                 "commodities": [{"symbol": "Silver", "name": "Silver",
                                  "category": "Metals", "buy_price": 1000,
                                  "sell_price": 0, "supply": 50,
                                  "demand": 0}]},
                {"id": 2, "name": "Sellings Holdings", "type": "Coriolis",
                 "landing_pads": {"large": True, "medium": True,
                                  "small": True},
                 "market_update_time": old, "data_date": old,
                 "prohibited_commodities": [],
                 "commodities": [{"symbol": "Silver", "name": "Silver",
                                  "category": "Metals", "buy_price": 0,
                                  "sell_price": 3000, "supply": 0,
                                  "demand": 50}]},
            ]}],
    }


# ------------------------------------------------- (1) капитал не винят


def test_empty_no_capital_blame_names_min_profit():
    """M1-FL-004/Ж-10в: radius-пусто, min_profit 5000, капитал достаточен —
    текст НЕ винит капитал и называет реальную причину (фильтр мин.
    прибыли)."""
    win, app = _make_win()
    try:
        win.min_profit_edit.setValue(5000)
        win._show_region_empty({"anchor": "HIP 97950", "radius_ly": 10.0,
                                "only_anchor": False, "area_mode": "radius",
                                "area_jumps": 3})
        app.processEvents()
        label = win._empty_label.text()
        check("ограничен вашим капиталом" not in label,
              "пустое состояние НЕ винит капитал: %r" % label[:240])
        check("не хватает на 1 т товара" not in label,
              "фрагмент «не хватает на 1 т товара» НЕ печатается без "
              "доказательства: %r" % label[:240])
        check("Мин. прибыль" in label,
              "реальная причина названа (фильтр мин. прибыли): %r"
              % label[:240])
    finally:
        win.close()


def test_empty_cause_margin_and_strict():
    """Диагностика по форме: мин. маржа > 0 и строгие фильтры упоминаются."""
    win, app = _make_win()
    try:
        win.min_margin_edit.setValue(2.5)
        win.strict_stock_chk.setChecked(False)
        win.strict_demand_chk.setChecked(True)
        win._show_region_empty({"anchor": "HIP 97950", "radius_ly": 10.0,
                                "only_anchor": False, "area_mode": "radius",
                                "area_jumps": 3})
        app.processEvents()
        label = win._empty_label.text()
        check("Мин. маржа" in label,
              "фильтр мин. маржи упомянут: %r" % label[:240])
        check("Строгий спрос" in label,
              "строгий фильтр упомянут: %r" % label[:240])
    finally:
        win.close()


# ------------------------------------------------- (2) age ON — U8 видна


def test_age_on_empty_u8_visible():
    """M1-FL-012: system/offline, age ON 24 ч, выдача пуста — фрагмент
    «фильтр возраста» + U8-кнопка видна."""
    win, app = _make_win()
    try:
        win._last_age_filter = (True, 24.0)
        win._show_region_empty({"anchor": "HIP 97950", "radius_ly": 10.0,
                                "only_anchor": False, "area_mode": "system",
                                "area_jumps": 3})
        app.processEvents()
        label = win._empty_label.text()
        check("фильтр возраста" in label.lower(),
              "фрагмент «фильтр возраста»: %r" % label[:240])
        check(win._empty_age_btn.isVisible(),
              "U8-кнопка «Снять фильтр возраста» видна при age ON")
    finally:
        win.close()


# ------------------------------------------------- (3) U8-маршрутизация


def test_u8_click_routes_by_empty_mode():
    """M1-FL-013 + U8-маршрутизация (вердикт 04 §4 W2): клик снимает
    галочку и зовёт run_region_search для region/region_thin (НЕ
    run_search); v1 — run_search; в фазе 1 поиск НЕ запускается."""
    win, app = _make_win()
    try:
        calls = []
        win.run_region_search = lambda *a, **k: calls.append("region")
        win.run_search = lambda *a, **k: calls.append("v1")
        # region -> run_region_search
        win._empty_mode = "region"
        win.age_check.setChecked(True)
        win._clear_age_filter_and_search()
        check(calls == ["region"],
              "region-пусто -> run_region_search (не тот поиск недопустим): "
              "%r" % calls)
        check(not win.age_check.isChecked(), "галочка возраста снята")
        # region_thin -> run_region_search
        calls.clear()
        win._empty_mode = "region_thin"
        win.age_check.setChecked(True)
        win._clear_age_filter_and_search()
        check(calls == ["region"],
              "region_thin-пусто -> run_region_search: %r" % calls)
        # v1 -> run_search
        calls.clear()
        win._empty_mode = "v1"
        win.age_check.setChecked(True)
        win._clear_age_filter_and_search()
        check(calls == ["v1"], "v1-пусто -> run_search: %r" % calls)
        # token-guard: фаза 1 (онлайн-проверка) идёт — поиск НЕ запускается
        calls.clear()
        win._empty_mode = "region"
        win.age_check.setChecked(True)
        win._quick_running = True
        win._clear_age_filter_and_search()
        check(not calls,
              "в фазе 1 поиск НЕ запускается (token-guard): %r" % calls)
        check(not win.age_check.isChecked(),
              "галочка при token-guard снята (действие выполнено)")
    finally:
        win.close()


# ------------------------------------------------- (4) thin age ON + данные


def test_thin_empty_age_filter_text():
    """M3-PL-006 case B: thin-ветка, age ON + кэш якоря непуст — текст НЕ
    «сохранённых данных нет», а «отсеяны фильтром возраста (≤ N ч)» +
    U8-кнопка на пустой странице."""
    win, app = _make_win()
    try:
        win._quick_mode_snapshot = win._economy_mode()
        win._quick_seq = 1
        win._quick_token = win._search_token
        win._search_t0 = None
        win._region_area_mode = "system"
        win._v2_search_ctx = {"area_mode": "system", "only_anchor": False}
        win._region_offers = []
        win._last_region = {"anchor": "HIP 97950", "radius": 10.0,
                            "cache": {"systems":
                                      [{"name": "HIP 97950",
                                        "stations": []}]}}
        win._last_age_filter = (True, 24.0)
        win.states.setCurrentWidget(win._empty_page)
        win._on_quick_check_finished(
            {"seq": 1, "status": "ok", "loops_items": [], "detail": "",
             "stations_ok": 0, "stations_attempted": 0,
             "verify_requested": 0, "verify_note": ""})
        app.processEvents()
        label = win._empty_label.text()
        check("сохранённых данных нет" not in label,
              "текст НЕ утверждает «сохранённых данных нет»: %r"
              % label[:240])
        check("фильтром возраста" in label,
              "текст называет фильтр возраста: %r" % label[:240])
        check("24" in label, "порог ≤ 24 ч назван: %r" % label[:240])
        check(win._empty_age_btn.isVisible(),
              "U8-кнопка на пустой странице видна")
    finally:
        win.close()


# ------------------------------------------------- (5) _last_age_filter


def test_last_age_filter_set_offline_path():
    """DEF-006 п.2: _proceed_offline_search ставит _last_age_filter
    (образец _proceed_region_search :4473) — читатель пустого состояния
    видит снимок поиска."""
    import app.window as wm
    win, app = _make_win()
    fake = _FakeWorker.make()
    try:
        win.age_check.setChecked(True)
        win.age_edit.setValue(24)
        win._last_age_filter = (False, 0.0)
        with mock.patch.object(wm, "RegionCacheReadWorker", fake):
            win._proceed_offline_search()
        app.processEvents()
        check(win._last_age_filter == (True, 24.0),
              "_last_age_filter установлен в offline-пути: %r"
              % (win._last_age_filter,))
    finally:
        win.close()


def test_last_age_filter_set_hybrid_path():
    """DEF-006 п.2: _proceed_hybrid_search ставит _last_age_filter."""
    import app.window as wm
    win, app = _make_win()
    fake = _FakeWorker.make()
    try:
        win.age_check.setChecked(True)
        win.age_edit.setValue(6)
        win._last_age_filter = (False, 0.0)
        with mock.patch.object(wm, "RegionCacheReadWorker", fake):
            win._proceed_hybrid_search()
        app.processEvents()
        check(win._last_age_filter == (True, 6.0),
              "_last_age_filter установлен в hybrid-пути: %r"
              % (win._last_age_filter,))
    finally:
        win.close()


# ------------------------------------------------- (6) v1 generic


def test_v1_empty_cause_lines():
    """M2-V1CAP-004: v1-пустое состояние при age ВЫКЛ — строка диагностики
    причин (те же предикаты формы); капитал НЕ винится."""
    win, app = _make_win()
    try:
        win._last_age_filter = (False, 0.0)
        win.min_profit_edit.setValue(1000000)
        win._show_empty_state()
        app.processEvents()
        label = win._empty_label.text()
        check("Мин. прибыль" in label,
              "v1-пустое диагностирует причину по форме: %r"
              % label[:240])
        check("ограничен вашим капиталом" not in label
              and "не хватает на 1 т" not in label,
              "v1 НЕ винит капитал: %r" % label[:240])
    finally:
        win.close()


# ------------------------------------------------- (7) age_hidden второй проход


def test_fastlocal_age_hidden_empty_offers():
    """M1-FL-012 + DEF-006 п.(e): второй проход age_hidden в
    FastLocalWorker считается ВСЕГДА при age ON — при ПУСТОЙ выдаче
    age_hidden = «без фильтра нашлось бы N» (гейт `and offers:` снят)."""
    from app.window import FastLocalWorker
    win, app = _make_win()
    try:
        cfg = win._v2_cfg_from_form(10.0)
        check(cfg is not None, "преусловие: cfg из формы собран")
        cfg = replace(cfg, max_price_age_h=24.0, min_profit_cr=0,
                      min_margin_pct=0.0, strict_stock=False,
                      strict_demand=False, cargo_max_t=30,
                      capital_cr=10_000_000, home_station_id=None)
        got = []
        worker = FastLocalWorker(_old_data_cache(), "HIP 97950", 10.0, cfg,
                                 only_anchor=False, area_mode="system",
                                 seq=1)
        worker.finished.connect(got.append)
        worker.run()
        check(len(got) == 1 and not got[0].get("error"),
              "воркер отработал без ошибки: %r"
              % (got[0].get("error") if got else None))
        check(got and got[0].get("offers") == [],
              "преусловие: выдача пуста (пары старше 24 ч): %d"
              % (len(got[0].get("offers") or []) if got else -1))
        check(got and got[0].get("age_hidden") is not None
              and got[0]["age_hidden"] > 0,
              "age_hidden посчитан для ПУСТОЙ выдачи (без фильтра нашлось "
              "бы N): %r" % (got[0].get("age_hidden") if got else None))
    finally:
        win.close()


def main() -> int:
    _qapp()
    test_empty_no_capital_blame_names_min_profit()
    test_empty_cause_margin_and_strict()
    test_age_on_empty_u8_visible()
    test_u8_click_routes_by_empty_mode()
    test_thin_empty_age_filter_text()
    test_last_age_filter_set_offline_path()
    test_last_age_filter_set_hybrid_path()
    test_v1_empty_cause_lines()
    test_fastlocal_age_hidden_empty_offers()
    import test_quick_activity_pairing as _nbr
    print("OK test_region_empty_cause: %d checks" % _nbr.CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())