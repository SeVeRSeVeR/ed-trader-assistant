"""Тесты app/session_stats.py — разбивка итогов сессии торговля/добыча/миссии
(06B волна 4A, пункт 9).

Изоляция: ed.db — временная SQLite-копия минимальной схемы fdev_commodity
(синтетические категории — тест классификации, НЕ игровые данные); события
журнала — синтетическая фикстура в формате game_session. Настоящий
knowledge/ed.db читается mode=ro только в сверке с живым каталогом и
пропускается при его отсутствии. game_session НЕ меняется (только импорт).
Запуск: из корня `python -m pytest app/tests/test_session_stats.py -q` или
`python app/tests/test_session_stats.py` (run_all.py)."""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import session_stats  # noqa: E402
from app.session_stats import classify_commodity, compute_session_stats  # noqa: E402


def _tmp_db(rows) -> Path:
    fd, name = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    path = Path(name)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE fdev_commodity (id INTEGER, symbol TEXT, "
                "category TEXT, name TEXT)")
    con.executemany("INSERT INTO fdev_commodity VALUES (?,?,?,?)", rows)
    con.commit()
    con.close()
    return path


_CATALOG_ROWS = [
    (128049161, "Lepidolite", "Minerals", "Lepidolite"),   # минерал -> добыча
    (128000003, "Gold", "Metals", "Gold"),                 # металл -> торговля
    (128049152, "Painite", "Minerals", "Painite"),
]


def _events():
    return [
        {"timestamp": "2026-12-28T10:00:00Z", "event": "MarketSell",
         "Type": "lepidolite", "Count": 10, "SellPrice": 1000,
         "TotalSale": 10000, "AvgPricePaid": 500},
        {"timestamp": "2026-12-28T11:00:00Z", "event": "MarketSell",
         "Type": "gold", "Count": 5, "SellPrice": 2000,
         "TotalSale": 10000, "AvgPricePaid": 1500},
        {"timestamp": "2026-12-28T11:30:00Z", "event": "MarketSell",
         "Type": "mystery_thing", "Count": 2, "SellPrice": 100,
         "TotalSale": 200, "AvgPricePaid": 40},
        {"timestamp": "2026-12-28T12:00:00Z", "event": "MarketBuy",
         "Type": "gold", "Count": 5, "BuyPrice": 1500, "TotalCost": 7500},
        {"timestamp": "2026-12-28T12:30:00Z", "event": "MissionCompleted",
         "Reward": 5000},
        {"timestamp": "2026-12-28T13:00:00Z", "event": "Scan",
         "BodyName": "HIP 97950 1"},
        {"timestamp": "2026-12-28T13:30:00Z", "event": "MarketSell",
         "Type": "painite", "Count": 1, "SellPrice": 50000,
         "TotalSale": 50000},  # без AvgPricePaid — прибыль неизвестна
    ]


def test_mineral_classified_as_mining():
    db = _tmp_db(_CATALOG_ROWS)
    try:
        st = compute_session_stats(_events(), db_path=db)
        m = st["mining"]
        # минерал из ed.db-каталога (Minerals) -> «добыча»
        assert m["n"] == 2          # lepidolite + painite
        assert m["sold_t"] == 11.0  # 10 + 1 т (Count продажи — факт)
        # painite без AvgPricePaid -> в прибыль не попала
        assert m["profit_cr"] == 5000.0  # только lepidolite: 10000-500*10
        assert st["profit_unknown_n"] == 1
        t = st["trading"]
        assert t["n"] == 1 and t["profit_cr"] == 2500.0  # gold: 10000-1500*5
        assert t["buys_n"] == 1 and t["buys_cr"] == 7500.0
        assert st["missions"] == {"n": 1, "cr": 5000}
        u = st["unclassified"]
        assert u["n"] == 1 and u["revenue_cr"] == 200.0  # mystery_thing
        assert u["profit_cr"] == 120.0                   # 200 - 40*2
    finally:
        db.unlink(missing_ok=True)


def test_unknown_events_counted_honestly():
    db = _tmp_db(_CATALOG_ROWS)
    try:
        st = compute_session_stats(_events(), db_path=db)
        # Scan — событие вне расчёта заработка: честный счётчик + имя
        assert st["ignored_events_n"] >= 1
        assert "Scan" in st["ignored_event_names"]
        # неизвестный символ в заработок НЕ гонится (отдельная корзина)
        assert st["unclassified"]["n"] == 1
    finally:
        db.unlink(missing_ok=True)


def test_classify_commodity_unit():
    cat = {"lepidolite": "Minerals", "gold": "Metals"}
    assert classify_commodity("lepidolite", cat) == "mining"
    assert classify_commodity("Lepidolite", cat) == "mining"
    assert classify_commodity("gold", cat) == "trade"
    assert classify_commodity("$gold_name", cat) == "trade"  # токен с $-префиксом
    assert classify_commodity("unknown", cat) is None
    assert classify_commodity("", cat) is None
    assert classify_commodity(None, cat) is None
    # пустой каталог (БД нет) — всё честно unknown, выдумывания нет
    assert classify_commodity("lepidolite", {}) is None


def test_forecast_comparison():
    db = _tmp_db(_CATALOG_ROWS)
    try:
        st = compute_session_stats(_events(), db_path=db, forecast_cr=10000)
        cmp_ = st["comparison_with_forecast"]
        assert cmp_ is not None
        # факт = торговля 2500 + добыча 5000 + unclassified 120 + миссии 5000
        assert cmp_["actual_cr"] == 12620
        assert cmp_["delta_cr"] == 2620
        st2 = compute_session_stats(_events(), db_path=db)
        assert st2["comparison_with_forecast"] is None  # без прогноза — нет сравнения
        text = session_stats.stats_text(st2)
        assert "прогноз не передан" in text
    finally:
        db.unlink(missing_ok=True)


def test_stats_text_contains_breakdown():
    db = _tmp_db(_CATALOG_ROWS)
    try:
        st = compute_session_stats(_events(), db_path=db, forecast_cr=10000)
        text = session_stats.stats_text(st)
        assert "Торговля" in text
        assert "Добыча" in text and "Minerals" in text
        assert "Миссии" in text
        assert "Не классифицировано" in text
        assert "проигнорировано" in text
        assert "MiningRefined" in text  # оговорка про непарсенный тоннаж добычи
        assert "расхождение 2 620 CR" in text
    finally:
        db.unlink(missing_ok=True)


def test_real_edb_catalog_readonly_if_present():
    db = ROOT / "knowledge" / "ed.db"
    if not db.is_file():
        return  # БД нет — тест пропускается (само-изоляция)
    cat = session_stats.load_commodity_catalog(db)
    assert cat, "каталог fdev_commodity пуст"
    # живой факт каталога: Lepidolite — Minerals (добыча), Gold — Metals (торговля)
    assert classify_commodity("lepidolite", cat) == "mining"
    assert classify_commodity("gold", cat) == "trade"


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("ok:", t.__name__)
    print("SESSION STATS: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())