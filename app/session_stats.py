"""app/session_stats.py — разбивка итогов игровой сессии: торговля / добыча
(минералы) / миссии + сравнение с прогнозом модели (06B волна 4A, пункт 9;
консенсус-карточка № 9 в instructions/2026-12-28/reports/06-functional-consensus.md).

Агрегация ПОВЕРХ готовых ридеров game_session (game_session.py НЕ менялся —
только импорт): события журнала сессии (MarketBuy/MarketSell/MissionCompleted и
проч.) приходят УЖЕ разобранными (game_session.read_session_events /
compute_session_profit, game_session.py:151). Этот модуль:
- классифицирует сделки «добыча vs торговля» по символам commodity через
  каталог ed.db (fdev_commodity: symbol/name -> category; категория 'Minerals'
  — добыча (минералы), остальные известные категории — торговля);
- неизвестные СИМВОЛЫ commodity не гонятся ни в одну корзину: честный счётчик
  'unclassified' (каталог ed.db — источник истины, выдумывать классификацию
  нельзя);
- неизвестные СОБЫТИЯ (не MarketBuy/MarketSell/MissionCompleted) честно
  игнорируются со счётчиком 'ignored_events_n' + имена (митигация R10);
- тоннаж добычи из событий MiningRefined и пр. НЕ парсится — имена событий с
  живым журналом не сверены (R9; арбитраж 6): это БУДУЩЕЕ. Тонны в корзинах —
  это Count событий MarketSell (факт продажи), а не добытый тоннаж.

Сравнение с прогнозом модели: forecast_cr передаётся вызывающей стороной
(прогноз модели уже считается в приложении); без forecast_cr сравнение не
стрится (честно, без выдуманного прогноза).

Контракт модуля: без Qt и без сети; IO — только чтение ed.db (mode=ro).
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from app import game_session
from app.paths import project_root

DEFAULT_DB_PATH = project_root() / "knowledge" / "ed.db"

# Категории ed.db fdev_commodity, относящиеся к добыче (минералы).
MINING_CATEGORIES: frozenset = frozenset({"Minerals"})


def format_cr(value) -> str:
    if value is None:
        return "—"
    return "{:,}".format(int(value)).replace(",", " ")


def load_commodity_catalog(db_path=None) -> dict:
    """{lower(symbol или name): category} из ed.db fdev_commodity (mode=ro).

    Пустой словарь, если БД/таблица недоступны — тогда вся классификация
    честно уходит в 'unclassified' (выдуманных категорий нет)."""
    p = Path(db_path) if db_path else DEFAULT_DB_PATH
    if not p.is_file():
        return {}
    try:
        con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
    except sqlite3.Error:
        return {}
    cat: dict = {}
    try:
        rows = con.execute(
            "SELECT symbol, name, category FROM fdev_commodity").fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        con.close()
    for sym, name, category in rows:
        c = str(category or "")
        for key in (sym, name):
            if isinstance(key, str) and key.strip():
                cat.setdefault(key.strip().lower(), c)
    return cat


def classify_commodity(token, catalog: dict) -> str | None:
    """'mining' | 'trade' | None (символ не найден в каталоге ed.db).

    token — символ/имя commodity из события журнала (Type MarketBuy/MarketSell,
    напр. 'lepidolite'); сопоставление регистронезависимое."""
    if not isinstance(token, str) or not token.strip():
        return None
    key = token.strip().lower()
    if key.startswith("$"):
        key = key.split("_name", 1)[0].lstrip("$")
    category = catalog.get(key)
    if category is None:
        return None
    if category in MINING_CATEGORIES:
        return "mining"
    return "trade"


def _num(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    return None


def _bucket_for(token, catalog: dict) -> str:
    """Корзина события: 'mining' | 'trading' | 'unclassified' (честно, без
    выдумывания: символ не найден в каталоге ed.db -> 'unclassified')."""
    kind = classify_commodity(token, catalog)
    if kind == "mining":
        return "mining"
    if kind == "trade":
        return "trading"
    return "unclassified"


def compute_session_stats(events, db_path=None, forecast_cr=None) -> dict:
    """Разбивка earnings сессии по корзинам: trading / mining / missions /
    unclassified + счётчик проигнорированных неизвестных событий.

    events — список разобранных событий журнала (формат game_session).
    forecast_cr — прогноз модели (CR) для сравнения или None (тогда сравнение
    отсутствует, honest). Прибыль сделки: TotalSale − AvgPricePaid×Count (та же
    формула, что в game_session.compute_session_profit); без AvgPricePaid
    прибыль неизвестна — сумма идёт в выручку корзины, сделка считается в
    profit_unknown_n."""
    events = [e for e in (events or []) if isinstance(e, dict)]
    base = game_session.compute_session_profit(events)
    catalog = load_commodity_catalog(db_path)

    buckets = {
        "trading": {"n": 0, "profit_cr": 0.0, "revenue_cr": 0.0, "sold_t": 0.0,
                    "buys_n": 0, "buys_cr": 0.0},
        "mining": {"n": 0, "profit_cr": 0.0, "revenue_cr": 0.0, "sold_t": 0.0,
                   "buys_n": 0, "buys_cr": 0.0},
        "unclassified": {"n": 0, "profit_cr": 0.0, "revenue_cr": 0.0,
                         "sold_t": 0.0, "buys_n": 0, "buys_cr": 0.0},
    }
    missions = {"n": 0, "cr": 0.0}
    ignored_names: dict = {}
    profit_unknown_n = 0

    for ev in events:
        kind = ev.get("event")
        if kind == "MarketSell":
            sell_p = _num(ev.get("SellPrice"))
            cnt = _num(ev.get("Count"))
            if sell_p is None or cnt is None:
                continue
            total_sale = _num(ev.get("TotalSale"))
            rev = total_sale if total_sale is not None else sell_p * cnt
            avg_paid = _num(ev.get("AvgPricePaid"))
            profit = (rev - avg_paid * cnt) if avg_paid is not None else None
            if profit is None:
                profit_unknown_n += 1
            bucket_key = _bucket_for(ev.get("Type"), catalog)
            b = buckets[bucket_key]
            b["n"] += 1
            b["revenue_cr"] += rev
            b["sold_t"] += cnt
            if profit is not None:
                b["profit_cr"] += profit
        elif kind == "MarketBuy":
            cnt = _num(ev.get("Count"))
            buy_p = _num(ev.get("BuyPrice"))
            total_cost = _num(ev.get("TotalCost"))
            spend = total_cost if total_cost is not None \
                else (buy_p * cnt if (buy_p is not None and cnt is not None) else 0.0)
            bucket_key = _bucket_for(ev.get("Type"), catalog)
            buckets[bucket_key]["buys_n"] += 1
            buckets[bucket_key]["buys_cr"] += spend
        elif kind == "MissionCompleted":
            rw = _num(ev.get("Reward"))
            if rw is not None:
                missions["n"] += 1
                missions["cr"] += rw
        else:
            name = str(kind or "?")
            ignored_names[name] = ignored_names.get(name, 0) + 1

    total_known_cr = (buckets["trading"]["profit_cr"]
                      + buckets["mining"]["profit_cr"]
                      + buckets["unclassified"]["profit_cr"]
                      + missions["cr"])
    comparison = None
    if isinstance(forecast_cr, (int, float)) and not isinstance(forecast_cr, bool):
        delta = total_known_cr - float(forecast_cr)
        comparison = {
            "forecast_cr": int(round(float(forecast_cr))),
            "actual_cr": int(round(total_known_cr)),
            "delta_cr": int(round(delta)),
            "note": ("Сравнение: факт (торговля+добыча+миссии, без неизвестных "
                     "прибылей) против прогноза модели; расхождение %s CR."
                     % format_cr(int(round(delta)))),
        }

    return {
        "file": base.get("file"), "truncated": base.get("truncated"),
        "first_ts": base.get("first_ts"), "last_ts": base.get("last_ts"),
        "span_h": base.get("span_h"),
        "trading": buckets["trading"], "mining": buckets["mining"],
        "missions": {"n": missions["n"], "cr": int(round(missions["cr"]))},
        "unclassified": buckets["unclassified"],
        "ignored_events_n": sum(ignored_names.values()),
        "ignored_event_names": sorted(ignored_names),
        "profit_unknown_n": profit_unknown_n,
        "total_known_cr": int(round(total_known_cr)),
        "comparison_with_forecast": comparison,
        "note_mining_tonnage": ("Тоннаж добычи (события MiningRefined и пр.) не "
                                "парсится — имена событий с живым журналом не "
                                "сверены (будущее). Тонны в корзинах — Count "
                                "событий продажи MarketSell."),
    }


def stats_text(stats: dict) -> str:
    """Текст разбивки для диалога «Фактический заработок этой сессии»."""
    lines: list[str] = ["Разбивка заработка сессии (журнал: %s):"
                        % (stats.get("file") or "—")]
    t = stats.get("trading") or {}
    m = stats.get("mining") or {}
    u = stats.get("unclassified") or {}
    mi = stats.get("missions") or {}
    lines.append("• Торговля: %s CR прибыли (%d продаж, %g т продано; закупки: "
                 "%d шт. на %s CR)"
                 % (format_cr(t.get("profit_cr")), t.get("n", 0),
                    t.get("sold_t", 0.0), t.get("buys_n", 0),
                    format_cr(t.get("buys_cr", 0))))
    lines.append("• Добыча (минералы, категория ed.db 'Minerals'): %s CR прибыли "
                 "(%d продаж, %g т продано; закупки: %d шт. на %s CR)"
                 % (format_cr(m.get("profit_cr")), m.get("n", 0),
                    m.get("sold_t", 0.0), m.get("buys_n", 0),
                    format_cr(m.get("buys_cr", 0))))
    lines.append("• Миссии: %s CR (%d завершённых)"
                 % (format_cr(mi.get("cr")), mi.get("n", 0)))
    if u.get("n") or u.get("buys_n"):
        lines.append("• Не классифицировано (символ не найден в каталоге ed.db): "
                     "%d продаж на %s CR прибыли, %d закупок на %s CR — класс "
                     "не выдумывается."
                     % (u.get("n", 0), format_cr(u.get("profit_cr")),
                        u.get("buys_n", 0), format_cr(u.get("buys_cr", 0))))
    if stats.get("ignored_events_n"):
        names = ", ".join(stats.get("ignored_event_names") or [])
        lines.append("• Событий вне расчёта заработка (честно проигнорировано, "
                     "счётчик): %d — %s."
                     % (stats["ignored_events_n"], names or "без имён"))
    if stats.get("profit_unknown_n"):
        lines.append("• Сделок без AvgPricePaid (прибыль неизвестна): %d — в "
                     "прибыль не попали, в выручку да."
                     % stats["profit_unknown_n"])
    cmp_ = stats.get("comparison_with_forecast")
    if cmp_:
        lines.append("Сравнение с прогнозом модели: прогноз %s CR, факт %s CR — "
                     "расхождение %s CR."
                     % (format_cr(cmp_["forecast_cr"]), format_cr(cmp_["actual_cr"]),
                        format_cr(cmp_["delta_cr"])))
    else:
        lines.append("Сравнение с прогнозом модели: прогноз не передан — сравнение "
                     "не строится.")
    lines.append(stats.get("note_mining_tonnage") or "")
    return "\n".join(x for x in lines if x)