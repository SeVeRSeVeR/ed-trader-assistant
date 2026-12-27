"""Тесты истории рейсов из журнала (пункт 10 этапа 06B, app/game_session.py).

Фикстуры — несколько synthetic файлов Journal.*.log во временном каталоге
(полная сессия, обрезанный/битый файл, файл только с майнинг-событиями),
пустой журнал, резервные имена товара из tmp ed.db. Сам-изоляция: journal_dir
передаётся явно, ED_JOURNAL_DIR и настройки пользователя НЕ трогаются, сети нет.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ev(ts, event, **kw):
    d = {"timestamp": ts, "event": event}
    d.update(kw)
    return json.dumps(d, ensure_ascii=False)


def main() -> int:
    checks = 0

    def ok(cond, msg):
        nonlocal checks
        assert cond, "FAIL: %s" % msg
        checks += 1

    from app import game_session as gs

    with tempfile.TemporaryDirectory() as td:
        jd = Path(td)

        # Файл 1 — полная сессия: прыжок, стыковка, закупка, продажа с AvgPricePaid,
        # майнинг-событие (должно игнорироваться — граница R10-safe)
        lines1 = [
            _ev("2026-12-26T10:00:00Z", "FSDJump", StarSystem="Alpha Centauri"),
            _ev("2026-12-26T10:05:00Z", "Docked", StarSystem="Alpha Centauri",
                StationName="Hub", StationServices=["dock"]),
            _ev("2026-12-26T10:06:00Z", "MarketBuy", Type="gold", Type_Localised="Золото",
                Count=10, BuyPrice=500, TotalCost=5000),
            _ev("2026-12-26T10:20:00Z", "MarketSell", Type="gold", Type_Localised="Золото",
                Count=10, SellPrice=600, TotalSale=6000, AvgPricePaid=500),
            _ev("2026-12-26T10:30:00Z", "MiningRefined", Type="painite",
                Count=4, SellPrice=10000, TotalSale=40000),
            _ev("2026-12-26T11:00:00Z", "Undocked", StarSystem="Alpha Centauri"),
        ]
        (jd / "Journal.2026-12-26T100000.01.log").write_text(
            "\n".join(lines1) + "\n", encoding="utf-8")

        # Файл 2 — обрезанный/битый: первая строка — обрывок JSON, мусорная строка,
        # продажа БЕЗ AvgPricePaid; положение разбирается по Docked в конце
        lines2 = [
            # обрезок посередине события (живой журнал): содержит "event" ->
            # доходит до json.loads и пропускается как битая строка
            '{"timestamp": "2026-12-25T09:00:00Z", "event": "MarketSell", "Type": "sil',
            _ev("2026-12-25T09:10:00Z", "MarketSell", Type="silver",
                Type_Localised="Серебро", Count=4, SellPrice=100, TotalSale=400),
            "совсем не json",
            _ev("2026-12-25T09:20:00Z", "Docked", StarSystem="Beta Hydri",
                StationName="Outpost", StationServices=["dock"]),
        ]
        (jd / "Journal.2026-12-25T090000.01.log").write_text(
            "\n".join(lines2) + "\n", encoding="utf-8")

        # Файл 3 — только майнинг-события: строк истории быть НЕ должно
        (jd / "Journal.2026-12-24T080000.01.log").write_text(
            _ev("2026-12-24T08:00:00Z", "MiningRefined", Type="painite", Count=8) + "\n",
            encoding="utf-8")

        # --- 1) обычный прогон: два файла с продажами, один без ---
        rows = gs.list_trip_history(journal_dir=jd)
        ok(len(rows) == 2, "строк ровно 2 (файл только с майнингом не даёт строк): %r" % rows)

        r26 = next(r for r in rows if r.date_iso == "2026-12-26")
        ok(r26.file == "Journal.2026-12-26T100000.01.log"
           and r26.system == "Alpha Centauri" and r26.station == "Hub"
           and r26.commodity == "Золото" and abs(r26.volume_t - 10.0) < 1e-6
           and r26.revenue_cr == 6000 and r26.profit_cr == 1000,
           "полная сессия: дата, система/станция, товар, объём, выручка и прибыль "
           "по AvgPricePaid точные: %r" % r26)
        # длительность 10:00 -> 10:20 = 1/3 ч; 1000 CR / (1/3 ч) = 3000 CR/ч [модель]
        ok(r26.cr_per_h == 3000 and "[ОЦЕНКА]" in r26.model_note,
           "CR/ч по существующей модели времени compute_session_profit, помечен [ОЦЕНКА]: %r" % r26)
        ok(len(rows) == 1 or all(r.file != "Journal.2026-12-24T080000.01.log" for r in rows)
           and r26.revenue_cr == 6000,
           "майнинг-событие (MiningRefined, TotalSale=40000) проигнорировано: выручка не изменена")

        r25 = next(r for r in rows if r.date_iso == "2026-12-25")
        ok(r25.system == "Beta Hydri" and r25.station == "Outpost"
           and r25.commodity == "Серебро" and r25.revenue_cr == 400
           and r25.profit_cr is None,
           "битый файл не уронил разбор; без AvgPricePaid прибыль честно None "
           "(выручка учтена): %r" % r25)
        ok(any("AvgPricePaid" in w for w in r25.warnings)
           and any("повреждённых" in w for w in r25.warnings),
           "честные пометки: пропущенная строка и продажа без AvgPricePaid: %r" % r25.warnings)
        ok(r25.cr_per_h is None, "без прибыли CR/ч не выдумывается")

        # сортировка: новые сессии выше
        ok(rows[0].date_iso == "2026-12-26", "строки отсортированы по дате (новые выше)")

        # --- 2) обрезанный по байтам файл: хвостовой бюджет + пометка ---
        big_lines = [_ev("2026-12-20T07:00:00Z", "FSDJump", StarSystem="Old Sys")]
        big_lines += [_ev("2026-12-20T07:%02d:00Z" % i, "Loadout", Ship="hauler")
                      for i in range(40)]
        big_lines.append(_ev("2026-12-20T09:00:00Z", "MarketSell", Type="platinum",
                             Count=2, SellPrice=9000, TotalSale=18000, AvgPricePaid=8000))
        big_path = jd / "Journal.2026-12-20T070000.01.log"
        big_path.write_text("\n".join(big_lines) + "\n", encoding="utf-8")
        orig_budget = gs.TRIP_FILE_MAX_BYTES
        gs.TRIP_FILE_MAX_BYTES = big_path.stat().st_size // 2  # имитация «большого» файла
        try:
            rows_big = gs.list_trip_history(journal_dir=jd)
        finally:
            gs.TRIP_FILE_MAX_BYTES = orig_budget
        rb = next((r for r in rows_big if r.file == big_path.name), None)
        ok(rb is not None and rb.commodity == "platinum" and rb.profit_cr == 2000
           and any("хвост" in w for w in rb.warnings),
           "обрезанный по байтам файл: хвост прочитан, пометка честная, без падения: %r" % rb)

        # --- 3) резервные имена товара из ed.db (db_path) ---
        dbp = jd / "ed_test.db"
        con = sqlite3.connect(dbp)
        con.executescript(
            "CREATE TABLE fdev_commodity (id INTEGER PRIMARY KEY, symbol TEXT, "
            "category TEXT, name TEXT, source TEXT, verified_at TEXT);"
            "INSERT INTO fdev_commodity VALUES (1, 'palladium', 'Metals', 'Палладий', 't', '2026-12-28');")
        con.commit()
        con.close()
        (jd / "Journal.2026-12-19T060000.01.log").write_text(
            _ev("2026-12-19T06:00:00Z", "MarketSell", Type="palladium",
                Count=3, SellPrice=11000, TotalSale=33000, AvgPricePaid=10000) + "\n",
            encoding="utf-8")
        rows_db = gs.list_trip_history(journal_dir=jd, db_path=dbp)
        rp = next(r for r in rows_db if r.file == "Journal.2026-12-19T060000.01.log")
        ok(rp.commodity == "Палладий", "имя товара из fdev_commodity ed.db при отсутствии "
                                      "Type_Localised: %r" % rp)
        rows_nodb = gs.list_trip_history(journal_dir=jd)
        rn = next(r for r in rows_nodb if r.file == "Journal.2026-12-19T060000.01.log")
        ok(rn.commodity == "palladium", "без db_path — токен журнала как есть (честно)")

        # --- 4) текст для диалога интегратора ---
        txt = gs.format_trip_history_text(rows)
        ok("История рейсов" in txt and "Золото" in txt and "3000 CR/ч [ОЦЕНКА]" in txt
           and "неизвестна (нет AvgPricePaid)" in txt,
           "format_trip_history_text содержит строки с датами, прибылью и [ОЦЕНКА]: %s" % txt)

        # --- 5) пустой журнал — честное сообщение ---
        empty = jd / "empty"
        empty.mkdir()
        rows_e = gs.list_trip_history(journal_dir=empty)
        ok(rows_e == [], "пустой каталог журнала — пустой список")
        txt_e = gs.format_trip_history_text(rows_e)
        ok("Рейсы не найдены" in txt_e, "пустой журнал — честное сообщение: %s" % txt_e)

        # несуществующий каталог — без падения
        rows_x = gs.list_trip_history(journal_dir=jd / "no_such_dir")
        ok(rows_x == [], "несуществующий каталог — пустой список без падения")

    print("OK test_trip_history: %d checks" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())