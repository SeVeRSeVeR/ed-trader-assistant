"""WM4-C (контракт 04 §3, R1-3): человеческое имя источника цены в деталях
предложения вместо сырого тега; относительный возраст рынка станции покупки
с порогом свежести 6 ч (FRESH_LIMIT_H); подсказка с реальной кнопкой
«Рынок из игры»; новых колонок таблицы нет (индексы стабильны).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_source_human_name.py
или python -m pytest app/tests/test_source_human_name.py -q

Сеть не используется; реальные профили/журналы не трогаются (изоляция
ED_TRADER_USER_DATA/ED_JOURNAL_DIR -> _scratch/night30-lab/profiles/wm4c)."""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

LAB_PROFILE = ROOT / "_scratch" / "night30-lab" / "profiles" / "wm4c"
(LAB_PROFILE / "userdata").mkdir(parents=True, exist_ok=True)
(LAB_PROFILE / "journal").mkdir(parents=True, exist_ok=True)
os.environ["ED_TRADER_USER_DATA"] = str(LAB_PROFILE / "userdata")
os.environ["ED_JOURNAL_DIR"] = str(LAB_PROFILE / "journal")
_f = LAB_PROFILE / "userdata" / "settings.json"
if _f.exists():
    try:
        _f.unlink()
    except OSError:
        pass

import app.window as wm  # noqa: E402
from app.trade_engine import FRESH_LIMIT_H, STALE_LIMIT_H  # noqa: E402

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _ts(hours_ago):
    return (datetime.now(timezone.utc)
            - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _offer(source, legs=1):
    return SimpleNamespace(
        buy_system_name="HIP 97950", buy_station_name="Station A",
        sell_system_name="Sol", sell_station_name="Station B",
        distance_ly=12.0, margin_pct=10.0, commodity_name="Gold",
        category="Metals", symbol="gold", unit_margin_cr=100,
        volume_t=10, profit_cr=1000, time_min=20.0, hops=1,
        cr_per_h=3000, data_date=_ts(2), data_age_h=2.0,
        age_flag="fresh", legs=legs, source=source,
        buy_system_id64=100, sell_system_id64=200,
        buy_station_id=1, sell_station_id=2)


def _area_text(source, extra=None):
    o = _offer(source)
    r = SimpleNamespace(offer=o, buy_price=1000, sell_price=1100)
    return wm.MainWindow._region_offer_details_text(r, extra or {})


def _v1_text(source, extra=None):
    return wm.MainWindow._offer_details_text(_offer(source), extra or {})


def _source_line(txt):
    for ln in txt.split("\n"):
        if ln.strip().startswith("источник:"):
            return ln
    return ""


def test_region_tags_human_names():
    """Реальные теги r-кэша и игрового импорта — русские формулировки,
    голого тега в строке источника нет."""
    pairs = (
        ("region:spansh", "региональный кэш (цены Spansh)"),
        ("region:edsm", "региональный кэш (цены EDSM)"),
        ("region:game", "рынок из игры (Market.json)"),
        ("region:cache", "сохранённый региональный кэш"),
        ("region:что-то-новое", "сохранённый региональный кэш"),
    )
    for tag, human in pairs:
        txt = _area_text(tag)
        ln = _source_line(txt)
        check(ln, "строка «источник:» есть в деталях v2 (%s)" % tag)
        check(human in ln,
              "тег %s -> «%s» в строке источника: %r" % (tag, human, ln))
        check("region:" not in ln,
              "голый тег %s не попал в строку источника: %r" % (tag, ln))
    # тег игрового импорта на уровне станции
    ln = _source_line(_v1_text("game_Market.json"))
    check("рынок из игры (Market.json)" in ln,
          "game_Market.json -> «рынок из игры (Market.json)»: %r" % ln)


def test_v1_dump_paths_and_unknown_tags():
    """Пути дампов канон-экономики не показываются пользователю; неизвестный
    короткий тег сохраняется в скобках как техническая деталь (строка
    остаётся читабельной и человеческим именем начинается)."""
    human_db = "локальная база данных программы (канонические цены станций)"
    for path in ("data/economy/snapshots/2026-12-27/sol_10477373803.json",
                 "C:\\Users\\test\\AppData\\Local\\EDTraderAssistant"
                 "\\data\\economy\\region_sol_30.json"):
        txt = _v1_text(path)
        ln = _source_line(txt)
        check(human_db in ln,
              "дамп-путь -> «%s»: %r" % (human_db, ln))
        check("sol_10477373803" not in txt and "region_sol_30" not in txt,
              "путь дампа не показан пользователю: %s" % path)
    txt = _v1_text("test")
    ln = _source_line(txt)
    check(human_db in ln, "неизвестный тег — человеческое имя первое: %r" % ln)
    check("(технический тег: test)" in ln,
          "короткий неизвестный тег — в скобках как техдеталь: %r" % ln)
    check(len(ln.split("(технический тег")[0].strip()) < 85,
          "пользовательская часть строки читабельна (<85 зн.): %r" % ln)
    ln = _source_line(_v1_text(""))
    check("источник данных не указан" in ln,
          "пустой источник — честная формулировка: %r" % ln)


def test_market_age_threshold_6h():
    """Возраст рынка станции покупки считается с порогом свежести 6 ч
    (FRESH_LIMIT_H) и 24 ч (STALE_LIMIT_H); битая/отсутствующая метка —
    честно «неизвестен»."""
    txt = _area_text("region:spansh", {"buy_updated": _ts(1.0)})
    check("возраст рынка станции покупки" in txt,
          "строка возраста рынка есть (v2): %s" % txt[:200])
    check("свежие" in txt and "порог свежести" in txt,
          "1 ч -> «свежие» + порог 6 ч: %s" % txt[:400])
    txt = _area_text("region:spansh", {"buy_updated": _ts(FRESH_LIMIT_H - 0.2)})
    check("свежие" in txt, "<6 ч -> «свежие»")
    txt = _area_text("region:spansh", {"buy_updated": _ts(FRESH_LIMIT_H + 0.2)})
    check("возможно устарело" in txt, "6–24 ч -> «возможно устарело»")
    txt = _area_text("region:spansh", {"buy_updated": _ts(STALE_LIMIT_H + 1.0)})
    check("устарело" in txt, ">24 ч -> «устарело»")
    txt = _area_text("region:spansh", {})
    check("неизвестен" in txt, "метки рынка нет -> «неизвестен»")
    txt = _area_text("region:spansh", {"buy_updated": "битая-метка"})
    check("неизвестен" in txt, "битая метка -> «неизвестен»")
    txt = _v1_text("region:spansh", {"buy_market_updated": _ts(2.0)})
    check("возраст рынка станции покупки" in txt and "свежие" in txt,
          "v1: возраст рынка из buy_market_updated")
    txt = _v1_text("region:spansh", {})
    check("неизвестен" in txt, "v1: без метки — «неизвестен»")


def test_hint_references_real_button():
    """Подсказка в деталях ссылается на РЕАЛЬНУЮ кнопку «Рынок из игры»
    (живая подпись окна)."""
    for txt in (_area_text("region:spansh"), _v1_text("test")):
        check("Рынок из игры" in txt,
              "подсказка с кнопкой «Рынок из игры» есть в деталях")
        check("вкладка «Поиск контрактов»" in txt,
              "подсказка указывает вкладку кнопки")
    from PySide6.QtWidgets import QApplication, QPushButton
    from app.settings import default_settings
    from test_ui_smoke import FakeDataLayer
    qapp = QApplication.instance() or QApplication([])
    win = wm.MainWindow(FakeDataLayer(), default_settings(), None)
    try:
        labels = {b.text().strip() for b in win.findChildren(QPushButton)}
        check("Рынок из игры" in labels,
              "кнопка «Рынок из игры» реально существует в окне")
    finally:
        win.close()
        qapp.processEvents()


def test_no_new_columns():
    """Контракт :134 — новых колонок таблицы нет: индексы стабильны."""
    check(len(wm.REGION_COLUMNS) == 15,
          "REGION_COLUMNS: 15 колонок (индексы 0..14), получено %d"
          % len(wm.REGION_COLUMNS))
    check(len(wm.RESULT_COLUMNS) == 11,
          "RESULT_COLUMNS: 11 колонок, получено %d" % len(wm.RESULT_COLUMNS))


def test_cargo_branch_and_no_internal_codes():
    """cargo_sell-ветка не сломана; внутренних кодов в пользовательский
    текст деталей не внесено."""
    o = _offer("cargo_sell", legs=1)
    o.sell_system_name = "Sol"
    txt = wm.MainWindow._offer_details_text(
        o, {"cargo_detail": {"sell_p": 50000, "buy_paid": 40000,
                             "cargo_t": 10}})
    check("УЖЕ лежит в вашем трюме" in txt,
          "cargo_sell-ветка деталей работает: %s" % txt[:160])
    for t in (_area_text("region:spansh"), _v1_text("test")):
        check("DEF-" not in t, "внутренних кодов DEF-* в деталях нет")


def main() -> int:
    tests = [(k, v) for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("PASS %s" % name)
        except AssertionError as exc:
            failed += 1
            print("FAIL %s: %s" % (name, exc))
    print("%s test_source_human_name: %d/%d (%d checks)" %
          ("OK" if not failed else "FAILED",
           len(tests) - failed, len(tests), CHECKS))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())