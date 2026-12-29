#!/usr/bin/env python3
"""Расчёт доходов для гайда (ночная сессия 2026-12-29, этап 10).

Stdlib-only, ed.db строго mode=ro, сеть не используется. Считает для
предпочтительных способов этапов заработка (Этап 0..4) реальный трюм через
слоты/модули (app.fit_engine), цены — из свежих ценовых снимков econ_commodities
в ed.db, время цикла — по модели app.trade_engine.estimate_time_min (дефолтные
константы [ОЦЕНКА]: t_intra_min=3, t_dock_min=3 на станцию).

Вывод: markdown-отчёт instructions/2026-12-29/reports/10-guide-income-calc.md
(расчётная выжимка + допущения + время запуска/хеш ed.db) + печать ключевых
чисел в stdout.

Запуск: python tools/knowledge/calc_guide_economy.py  (из корня проекта)
"""
from __future__ import annotations

import datetime
import hashlib
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Временные каталоги ДО импорта app.* (DataLayer читает пути из окружения).
_TMP = tempfile.TemporaryDirectory(prefix="ed_calc_guide_")
os.environ.setdefault("ED_TRADER_USER_DATA", str(Path(_TMP.name) / "ud"))
os.environ.setdefault("ED_JOURNAL_DIR", str(Path(_TMP.name) / "j"))
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(ROOT))

from app.data_layer import DataLayer          # noqa: E402
from app.fit_engine import build_fit          # noqa: E402
from app.trade_engine import TradeConfig, estimate_time_min  # noqa: E402

DB_URI = "file:" + str(ROOT / "knowledge" / "ed.db") + "?mode=ro"
REPORT_PATH = ROOT / "instructions" / "2026-12-29" / "reports" / "10-guide-income-calc.md"

# Время цикла петли A→B→A внутри одной системы по модели приложения [ОЦЕНКА]:
# 2 плеча × t_intra_min(3) + 2 станции × t_dock_min(3) = 12 мин => 5 циклов/ч.
_CFG = TradeConfig(ship_name="calc", cargo_max_t=0, pad_size="S", capital_cr=0)
CYCLE_MIN = estimate_time_min([None, None], 2, _CFG)
CYCLES_PER_H = 60.0 / CYCLE_MIN

# Спред больше этого % помечаем как «аномалия снимка — проверить в игре».
SPREAD_ANOMALY_PCT = 300.0


def open_db() -> sqlite3.Connection:
    return sqlite3.connect(DB_URI, uri=True)


def system_id(db: sqlite3.Connection, name: str) -> int:
    row = db.execute("SELECT id64 FROM econ_systems WHERE name=?", (name,)).fetchone()
    if row is None:
        raise SystemExit("система %r не найдена в econ_systems" % name)
    return int(row[0])


def ship_row(cat: dict, ship_id: str) -> dict:
    for s in cat["ships"]:
        if s["id"] == ship_id:
            return s
    raise SystemExit("корабль %r не найден в каталоге ships" % ship_id)


def trade_fit_cargo(cat: dict, ship_id: str) -> tuple[int, int, int]:
    """Реальный трюм торгового фита, цена корпуса и цена модулей (ed.db)."""
    s = ship_row(cat, ship_id)
    fit = build_fit("trade", s, cat["modules"], installed_items=None,
                    player_ship_id=None, include_keys=None, fill_cargo=True,
                    pp_rating="A")
    cargo = sum(int(p.get("cargo_t") or 0)
                for p in fit.get("positions") or [] if p.get("fitted"))
    return cargo, int(s.get("retail_cost_cr") or 0), int(fit.get("cost_total_cr") or 0)


def best_pairs(db: sqlite3.Connection, sid: int, cargo_t: int, capital_cr: int,
               limit: int = 3) -> list[dict]:
    """Лучшие внутрисистемные пары купля→продажа под трюм и капитал.

    qty = min(trюм фита, supply станции покупки, demand станции продажи);
    капитал ограничивает цену закупки партии.data_date берётся у каждой строки.
    """
    rows = db.execute("""
        SELECT c1.symbol, c1.name, m1.station_name, c1.buy_price, c1.supply,
               m2.station_name, c2.sell_price, c2.demand,
               c1.data_date AS d_buy, c2.data_date AS d_sell
        FROM econ_commodities c1
        JOIN econ_markets m1 ON m1.station_id = c1.station_id
                            AND m1.system_id64 = c1.system_id64
        JOIN econ_commodities c2 ON c2.symbol = c1.symbol
                            AND c2.system_id64 = c1.system_id64
                            AND c2.station_id != c1.station_id
        JOIN econ_markets m2 ON m2.station_id = c2.station_id
                            AND m2.system_id64 = c2.system_id64
        WHERE c1.system_id64 = ? AND c1.buy_price > 0
          AND c2.sell_price > c1.buy_price
          AND c1.supply > 0
        ORDER BY (c2.sell_price - c1.buy_price) DESC
    """, (sid,)).fetchall()
    out = []
    seen = set()
    for (sym, name, buy_st, buy_p, supply, sell_st, sell_p, demand,
         d_buy, d_sell) in rows:
        key = (sym, buy_st, sell_st)
        if key in seen:
            continue
        qty = min(cargo_t, int(supply or 0), int(demand or 0))
        if qty <= 0:
            continue
        buy_p = int(buy_p)
        sell_p = int(sell_p)
        cost = buy_p * qty
        if cost > capital_cr:
            continue
        margin = sell_p - buy_p
        gross = margin * qty
        spread_pct = (sell_p / buy_p - 1.0) * 100.0 if buy_p > 0 else 0.0
        out.append({
            "symbol": sym, "name": name, "buy_station": buy_st, "sell_station": sell_st,
            "buy_price": buy_p, "sell_price": sell_p, "supply": int(supply or 0),
            "demand": int(demand or 0), "qty": qty, "margin_t": margin,
            "gross_cr": gross, "cost_cr": cost, "spread_pct": spread_pct,
            "data_date": (d_buy or "")[:10], "d_sell": (d_sell or "")[:10],
            "anomaly": spread_pct > SPREAD_ANOMALY_PCT,
        })
        seen.add(key)
        if len(out) >= limit * 4:
            break
    # among the top by spread: pick the one with maximum gross profit
    out.sort(key=lambda r: r["gross_cr"], reverse=True)
    return out[:limit]


def fmt_cr(v: float) -> str:
    return "{:,.0f}".format(v).replace(",", " ")


def calc_stage(db, cat, title, ship_id, sys_name, capital_cr, *,
               borrowed: str | None = None, note: str = "") -> dict:
    cargo, hull, mods = trade_fit_cargo(cat, ship_id)
    sid = system_id(db, sys_name)
    pairs = best_pairs(db, sid, cargo, capital_cr, limit=6)
    if not pairs:
        return {"title": title, "ship_id": ship_id, "error": "пар нет"}
    best = pairs[0]
    per_cycle = best["gross_cr"]
    cr_h = per_cycle * CYCLES_PER_H
    half_margin = (best["margin_t"] // 2) * best["qty"] * CYCLES_PER_H
    slow = per_cycle * 60.0 / (CYCLE_MIN + 10.0)
    bundle = hull + mods
    return {
        "title": title, "ship_id": ship_id, "ship_name": ship_row(cat, ship_id)["name"],
        "borrowed": borrowed, "note": note, "sys": sys_name,
        "cargo_fit": cargo, "hull_cr": hull, "mods_cr": mods, "bundle_cr": bundle,
        "capital_cr": capital_cr, "first_purchase_cr": best["cost_cr"],
        "pair": best, "per_cycle_cr": per_cycle, "cycle_min": CYCLE_MIN,
        "cr_per_h": cr_h, "cr_per_h_half_margin": half_margin,
        "cr_per_h_slow": slow, "alt_pairs": pairs[1:],
    }


def render_stage(res: dict) -> str:
    if res.get("error"):
        return "### %s\n\nОШИБКА: %s\n" % (res["title"], res["error"])
    p = res["pair"]
    lines = []
    lines.append("### %s" % res["title"])
    lines.append("")
    ship = res["ship_name"]
    if res.get("borrowed"):
        lines.append("- Корабль: **%s** (%s); цена корпуса по каталогу ed.db: %s CR "
                     "(фактически не тратится)." % (ship, res["borrowed"],
                                                    fmt_cr(res["hull_cr"])))
    else:
        lines.append("- Корабль: **%s** — корпус %s CR + модули торгового фита %s CR "
                     "= рабочий комплект **%s CR** (ed.db, ships.retail_cost_cr / "
                     "fit_engine, датасеты верифицированы, см. provenance ed.db)."
                     % (ship, fmt_cr(res["hull_cr"]), fmt_cr(res["mods_cr"]),
                        fmt_cr(res["bundle_cr"])))
    lines.append("- Реальный трюм фита (Cargo Racks в слоты): **%d т** "
                 "(сумма cargo по слотам fit_engine; не максимальный cargo_max_t корпуса)."
                 % res["cargo_fit"])
    lines.append("- Система: **%s**; первая закупка груза: **%s CR** "
                 "(портфель этапа: до %s CR)."
                 % (res["sys"], fmt_cr(res["first_purchase_cr"]),
                    fmt_cr(res["capital_cr"])))
    lines.append("- Маршрут (внутрисистемная петля A→B→A): покупка **%s** на станции "
                 "**%s** (%s CR/т, supply %s т) → продажа на **%s** (%s CR/т, demand %s т)."
                 % (p["name"], p["buy_station"], fmt_cr(p["buy_price"]),
                    fmt_cr(p["supply"]), p["sell_station"], fmt_cr(p["sell_price"]),
                    fmt_cr(p["demand"])))
    flag = ""
    if p["anomaly"]:
        flag = (" **ВНИМАНИЕ: спред +%.0f%% — аномалия для одного снимка (данные "
                "агрегатора), проверить цены в игре перед первой закупкой.**"
                % p["spread_pct"])
    lines.append("- Маржа: %s − %s = **%s CR/т** (+%.1f%%). Тоннаж цикла: min(трюм %d, "
                 "supply, demand) = **%d т**.%s"
                 % (fmt_cr(p["sell_price"]), fmt_cr(p["buy_price"]),
                    fmt_cr(p["margin_t"]), p["spread_pct"], res["cargo_fit"],
                    p["qty"], flag))
    lines.append("- Валовая прибыль цикла: %s CR. Время цикла по модели приложения: "
                 "%d мин [ОЦЕНКА: 2×t_intra(3 мин) + 2×t_dock(3 мин)] → "
                 "**%.0f циклов/ч**." % (fmt_cr(res["per_cycle_cr"]),
                                          int(res["cycle_min"]), CYCLES_PER_H))
    lines.append("- **Итог: ≈ %s CR/ч** (потолок при полном трюме и этих ценах; "
                 "реально ниже — см. допущения)." % fmt_cr(res["cr_per_h"]))
    lines.append("- Чувствительность: маржа вдвое ниже → ≈ %s CR/ч; погрузка/сбыт "
                 "медленнее на 10 мин/цикл → ≈ %s CR/ч."
                 % (fmt_cr(res["cr_per_h_half_margin"]), fmt_cr(res["cr_per_h_slow"])))
    if p["anomaly"]:
        cons = next((r for r in res["alt_pairs"] if not r["anomaly"]), None)
        if cons is not None:
            lines.append("- Консервативная альтернатива (спред ≤ %.0f%%): %s — покупка "
                         "**%s** на %s (%s CR/т) → продажа на %s (%s CR/т), %d т, "
                         "≈ %s CR/ч."
                         % (SPREAD_ANOMALY_PCT, cons["name"], cons["buy_station"],
                            fmt_cr(cons["buy_price"]), cons["sell_station"],
                            fmt_cr(cons["sell_price"]), cons["qty"],
                            fmt_cr(cons["gross_cr"] * CYCLES_PER_H)))
    lines.append("- Дата ценового снимка: %s (покупка) / %s (продажа)."
                 % (p["data_date"], p["d_sell"]))
    if res.get("note"):
        lines.append("- %s" % res["note"])
    lines.append("")
    return "\n".join(lines)


def contrast_pair(fg: str, bg: str) -> float:
    def lum(hexcolor: str) -> float:
        hexcolor = hexcolor.lstrip("#")
        rgb = [int(hexcolor[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    l1, l2 = sorted((lum(fg), lum(bg)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


PALETTE = {
    "bg": "#14161c", "bg2": "#1c1f28", "fg": "#e8e6e1", "muted": "#a5a8b3",
    "accent": "#e8a33d", "link": "#8ab4e8", "ok": "#7fc97f",
    "warn": "#e8c33d", "bad": "#e87f7f", "card": "#232733",
}
CONTRAST_CHECKS = [
    ("основной текст fg на bg", "fg", "bg"),
    ("основной текст fg на bg2 (плашки)", "fg", "bg2"),
    ("приглушённый muted на bg", "muted", "bg"),
    ("приглушённый muted на bg2 (figcaption)", "muted", "bg2"),
    ("акцент accent (h2) на bg", "accent", "bg"),
    ("акцент accent (th таблиц) на bg2", "accent", "bg2"),
    ("ссылка link на bg", "link", "bg"),
    ("badge ok на bg", "ok", "bg"),
    ("badge warn на bg", "warn", "bg"),
    ("badge bad на bg", "bad", "bg"),
    ("текст fg на карточке предпочтительного способа", "fg", "card"),
    ("акцент на карточке (заголовок)", "accent", "card"),
    ("muted на карточке", "muted", "card"),
]


def main() -> int:
    db = open_db()
    cat = DataLayer().get_equipment_catalog()

    results = []
    # Этап 0: District (HIP 97950 — система начальной зоны, где есть снимок цен),
    # арендный Sidewinder; капитал этапа ~0,05–1 млн CR.
    results.append(calc_stage(
        db, cat, "Этап 0 — внутризональная торговля на арендном Sidewinder (HIP 97950)",
        "sidewinder", "HIP 97950", 1_000_000,
        borrowed="арендованный стартовый корабль",
        note="Петля внутри одной системы District; permit не затрагивается. "
             "Дистанции станций в ed.db нет (внутрисистемный полёт) — время по "
             "модели приложения."))
    # Этап 1: Cobra Mk III в Sol (серебро), капитал 1–8 млн.
    results.append(calc_stage(
        db, cat, "Этап 1 — торговая петля Cobra Mk III в Sol (серебро)",
        "cobra_mk_iii", "Sol", 8_000_000,
        note="Апгрейд внутри этапа: Type-6 Transporter (см. альтернативы ниже и "
             "паспорт этапа). Путь из District в Sol ~58 св. лет — этап "
             "предполагает выход из зоны и перелёт."))
    cobra6 = calc_stage(db, cat, "Этап 1 (альтернатива) — Type-6 Transporter в Sol",
                        "type_6_transporter", "Sol", 8_000_000)
    results.append(cobra6)
    # Этап 2: вход этапа Keelback (M-пад), затем Type-7 (L-пад), капитал до 40 млн.
    results.append(calc_stage(
        db, cat, "Этап 2 (вход этапа) — Keelback в Sol",
        "keelback", "Sol", 8_000_000,
        note="Вход этапа ~8 млн: M-пад и FIT-трюм меньше, чем у Type-7 — "
             "станций сбыта доступно больше."))
    results.append(calc_stage(
        db, cat, "Этап 2 — торговая петля Type-7 Transporter в Sol",
        "type_7_transport", "Sol", 40_000_000,
        note="Запасной вариант этапа — лазерная добыча Asp Explorer (CR/ч не "
             "посчитан: нет цен добытых commodities в снимках проекта, GAPS ED-11/ED-14)."))
    # Этап 3: Type-8 в Sol; альтернатива Python. Капитал до 120 млн.
    results.append(calc_stage(
        db, cat, "Этап 3 — торговая петля Type-8 Transporter в Sol (SCO, M-пад)",
        "type_8_transport", "Sol", 120_000_000))
    results.append(calc_stage(
        db, cat, "Этап 3 (альтернатива) — Python в Sol",
        "python", "Sol", 120_000_000))
    # Этап 4: Type-9 в Sol; альтернативы Panther Mk II / Anaconda Mk II.
    results.append(calc_stage(
        db, cat, "Этап 4 — торговая петля Type-9 Heavy в Sol",
        "type_9_heavy", "Sol", 250_000_000,
        note="Panther/Anaconda Mk II — эндшпиль комфорт/имидж; на снимке 27.12.2026 "
             "их FIT-трюм (658/650 т) меньше, чем у Type-9 (786 т), поэтому потолок "
             "CR/ч ниже — см. альтернативы."))
    results.append(calc_stage(db, cat, "Этап 4 (альтернатива) — Panther Clipper Mk II",
                              "panthermkii", "Sol", 400_000_000))
    results.append(calc_stage(db, cat, "Этап 4 (альтернатива) — Anaconda Mk II",
                              "anaconda2", "Sol", 500_000_000))

    # Сборка отчёта.
    db_path = ROOT / "knowledge" / "ed.db"
    db_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()
    now = datetime.datetime.now()
    out = []
    out.append("# Расчёт доходов для гайда (этап 10, r=1)\n")
    out.append("Скрипт: `tools/knowledge/calc_guide_economy.py` (stdlib-only, "
               "ed.db mode=ro, без сети).\n")
    out.append("- Дата/время запуска расчёта: %s (локальное время).\n"
               % now.strftime("%Y-%m-%d %H:%M:%S"))
    out.append("- Хеш `knowledge/ed.db` (sha256): `%s`.\n" % db_sha)
    out.append("- Ценовые снимки в ed.db: `econ_commodities.data_date` — см. "
               "даты по каждому этапу ниже (снимок Spansh, рынок плавает).\n")
    out.append("## Общие допущения\n")
    dmin, dmax = db.execute(
        "SELECT MIN(data_date), MAX(data_date) FROM econ_commodities").fetchone()
    out.append("- Цены: `econ_commodities` ed.db (системы Sol и HIP 97950); "
               "диапазон `data_date` всего снимка: %s … %s; рынок плавает на "
               "BGS-тике ~24 ч и микро-тиках спроса — числа гайда «на дату "
               "снимка».\n" % ((dmin or "?")[:19], (dmax or "?")[:19]))
    out.append("- Трюм: реальный трюм торгового фита через слоты/модули "
               "`app.fit_engine.build_fit('trade')` (Cargo Racks), а не "
               "`cargo_max_t` корпуса.\n")
    out.append("- Время цикла: внутрисистемная петля A→B→A по модели "
               "`app.trade_engine.estimate_time_min` с дефолтами [ОЦЕНКА]: "
               "t_intra_min=3 мин/плечо, t_dock_min=3 мин/станция → %.0f мин/цикл "
               "= %.0f циклов/ч.\n" % (CYCLE_MIN, CYCLES_PER_H))
    out.append("- Тоннаж цикла = min(трюм фита, supply станции покупки, demand "
               "станции продажи); спрос/предложение в расчёте — на дату снимка, "
               "в игре исчерпаемы.\n")
    out.append("- CR/ч — потолок (полный трюм, нулевые простои); реальный доход "
               "ниже: очереди на падах, поиск целей, волатильность цен, "
               "узкий demand. величина дисконта в данных проекта не измерена.\n")
    out.append("- Спред > %.0f%% помечен как аномалия снимка (проверять в игре).\n"
               % SPREAD_ANOMALY_PCT)
    out.append("")
    for res in results:
        out.append(render_stage(res))
    out.append("## WCAG-контраст палитры гайда (порог: обычный текст ≥ 4.5, крупный ≥ 3.0)\n")
    out.append("| Пара | Контраст | Вердикт |")
    out.append("|---|---|---|")
    fails = 0
    for label, fg, bg in CONTRAST_CHECKS:
        ratio = contrast_pair(PALETTE[fg], PALETTE[bg])
        verdict = "OK" if ratio >= 4.5 else ("крупный текст OK" if ratio >= 3.0 else "ПРОВАЛ")
        if ratio < 4.5:
            fails += 1
        out.append("| %s (%s на %s) | %.2f:1 | %s |" % (label, fg, bg, ratio, verdict))
    out.append("")
    out.append("Итого провалов ниже 4.5 (кроме крупного текста): %d.\n" % fails)
    out.append("\n## Числа для вставки в HTML (кратко)\n")
    for res in results:
        if res.get("error"):
            continue
        out.append("- %s: ≈ **%s CR/ч** (трюм %d т, маржа %s CR/т, цикл %.0f мин; "
                   "комплект %s CR + груз %s CR)."
                   % (res["title"], fmt_cr(res["cr_per_h"]), res["cargo_fit"],
                      fmt_cr(res["pair"]["margin_t"]), res["cycle_min"],
                      fmt_cr(res["bundle_cr"]), fmt_cr(res["pair"]["cost_cr"])))
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(out), encoding="utf-8")
    print("report written:", REPORT_PATH)
    print("run_at=%s ed.db sha256=%s" % (now.strftime("%Y-%m-%d %H:%M:%S"), db_sha))
    print("cycle_min=%.0f cycles/h=%.1f contrast_fails=%d" % (CYCLE_MIN, CYCLES_PER_H, fails))
    for res in results:
        if not res.get("error"):
            print("%-70s %12s CR/h  cargo=%d" % (res["title"][:70],
                  fmt_cr(res["cr_per_h"]), res["cargo_fit"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())