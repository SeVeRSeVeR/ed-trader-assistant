"""Тесты app/data_layer.py (пакет A, 06a §3): реальные данные ed.db Sol.

Запуск: из корня проекта `python app/tests/test_data_layer.py`
или через агрегатор `python app/tests/run_all.py`. Без pytest (проект
его не содержит), без сети, без Qt.
"""
from __future__ import annotations

import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.data_layer import DataLayer, DataLayerError  # noqa: E402

GALILEO_ID = 128016640
BURNELL_ID = 3228719104
RESCUE_NAME = "Rescue Ship - Li Qing Jao"


def main() -> int:
    checks = 0

    def ok(cond: bool, msg: str) -> None:
        nonlocal checks
        assert cond, f"FAIL: {msg}"
        checks += 1

    dl = DataLayer()

    # --- справочники кораблей ---
    ships = dl.get_ships()
    ok(len(ships) == 49, f"ships = 49 (получено {len(ships)})")
    adder = dl.get_ship("Adder")
    ok(adder is not None, "Adder существует")
    ok(adder.pad_size == "S", f"Adder pad 'S' (получено {adder.pad_size!r})")
    ok(adder.cargo_max_t == 30, f"Adder cargo 30 (получено {adder.cargo_max_t})")
    ok(adder.retail_cost_cr == 87808,
       f"Adder retail 87808 (получено {adder.retail_cost_cr})")
    ok(bool(adder.source) and bool(adder.verified_at),
       "Adder provenance (source/verified_at) непустые")
    ok(dl.get_ship("Нет такого корабля") is None, "get_ship(missing) -> None")
    cats = dl.get_commodity_categories()
    ok("Metals" in cats and "Chemicals" in cats,
        f"категории fdev_commodity содержат Metals/Chemicals ({cats[:5]}...)")

    # --- станции Sol (в ed.db объединены и системы региона — фильтруем явно) ---
    sol_id = next(s.id64 for s in dl.get_systems() if s.name == "Sol")
    stations = dl.get_stations(sol_id)
    ok(len(stations) == 10, f"станций Sol = 10 (получено {len(stations)})")
    ok(len(dl.get_stations()) >= len(stations),
       "get_stations() без фильтра >= станций Sol (объединённая БД)")
    galileo = next(s for s in stations if s.station_id == GALILEO_ID)
    ok(galileo.station_name == "Galileo", "Galileo найден по id")
    ok(galileo.update_time_valid is True,
       "Galileo market_update_time валидна (2026-12-26)")
    ok(galileo.pads_large is True and galileo.data_date.startswith("2026-12-"),
       "Galileo provenance/data_date")

    burnell = next(s for s in stations if s.station_id == BURNELL_ID)
    ok(burnell.update_time_valid is True,
       "Burnell (2025-12-25) — валидная, но старая станция (06a риск-3)")
    ok(burnell.pads_large is False,
       "Burnell pads_large = 0 -> False (L-корабль не примет)")

    rescue = next(s for s in stations if s.station_name == RESCUE_NAME)
    ok(rescue.pads_large is None and rescue.pads_medium is None
       and rescue.pads_small is None,
       "Rescue Ship: pads_* = None (NULL в БД)")
    ok(rescue.update_time_valid is False,
       "Rescue Ship (update 2021-03-25) -> update_time_valid=False")
    bad = dl.get_stations_with_bad_update_time()
    ok(any(s.station_name == RESCUE_NAME for s in bad),
       "get_stations_with_bad_update_time находит Rescue Ship")
    ok(all(s.update_time_valid for s in stations
           if s.station_name != RESCUE_NAME),
       "все прочие станции Sol — update_time_valid=True")

    # --- рыночные строки ---
    rows = dl.get_market_rows()
    sql_count = dl.connection.execute(
        "SELECT COUNT(*) FROM econ_commodities").fetchone()[0]
    ok(len(rows) == sql_count and sql_count > 0,
       f"market rows == COUNT(econ_commodities) ({len(rows)} vs {sql_count})")
    ok(all(r.source and r.verified_at and r.data_date for r in rows),
       "provenance непустой у всех market rows")
    ok(all(r.station_name for r in rows),
       "station_name подтянут из JOIN econ_markets у всех строк")
    sol_rows = dl.get_market_rows(system_id64=sol_id)
    sol_sql = dl.connection.execute(
        "SELECT COUNT(*) FROM econ_commodities WHERE system_id64 = ?",
        (sol_id,)).fetchone()[0]
    ok(len(sol_rows) == sol_sql and sol_rows and len(sol_rows) < len(rows),
       "фильтр get_market_rows(system_id64) работает в объединённой БД")
    # CR-5: StationInfo.system_id64 прокинут из БД и согласован с system_id64
    # рыночных строк Sol (иначе find_trades не отфильтрует межсистемные пары)
    ok(all(st.system_id64 == sol_rows[0].system_id64 for st in stations),
       "CR-5: у всех станций Sol system_id64 == system_id64 строк Sol")
    silver_galileo = next(r for r in sol_rows
                          if r.symbol == "Silver" and r.station_id == GALILEO_ID)
    ok(silver_galileo.buy_price == 34476 and silver_galileo.supply == 104611,
       "Silver@Galileo: buy 34476, supply 104611 (сверено 06a §0)")

    # --- read-only режим ---
    try:
        dl.connection.execute("CREATE TABLE x(i)")
        ok(False, "запись в ro-соединение должна падать")
    except sqlite3.OperationalError:
        ok(True, "запись в БД через mode=ro запрещена (OperationalError)")

    # --- meta / sync-состояние ---
    state = dl.get_sync_state()
    ok("ed_db" in state, "get_sync_state содержит ключ 'ed_db'")
    _dd = state.get("spansh_economy", {}).get("data_date", "")
    try:
        datetime.fromisoformat(_dd.replace("Z", "+00:00"))
        _dd_ok = True
    except ValueError:
        _dd_ok = False
    ok(_dd_ok and _dd, f"spansh_economy.data_date — валидный ISO ({_dd!r})")
    ok(dl.get_economy_data_date() is not None
       and dl.get_economy_data_date().startswith("2026-12-"),
       f"economy data_date начинается с '2026-12-' "
       f"({dl.get_economy_data_date()!r})")
    ok(dl.get_system_names() == ["Sol"], "systems.json == ['Sol']")

    # --- системы ---
    systems = dl.get_systems()
    sol_sys = next((s for s in systems if s.name == "Sol"), None)
    ok(len(systems) >= 1 and sol_sys is not None,
       "econ_systems содержит Sol (объединённая БД может иметь >1 системы)")
    ok(sol_sys.x is None and sol_sys.y is None and sol_sys.z is None,
       "координаты Sol 0.0/0.0/0.0 -> None (фикция-заглушка, 06a §0)")

    # --- ошибки ---
    with tempfile.TemporaryDirectory() as tmp:
        try:
            DataLayer(db_path=Path(tmp) / "no_such.db")
            ok(False, "отсутствующая БД должна давать DataLayerError")
        except DataLayerError:
            ok(True, "отсутствующая БД -> DataLayerError")
        empty_db = Path(tmp) / "empty.db"
        sqlite3.connect(empty_db).close()
        try:
            DataLayer(db_path=empty_db)
            ok(False, "БД без таблиц должна давать DataLayerError")
        except DataLayerError:
            ok(True, "БД без таблиц -> DataLayerError")
        # CR-15: путь с пробелом и '#' — URI должен экранироваться (as_uri)
        special_db = Path(tmp) / "spaced name#1.db"
        con = sqlite3.connect(special_db)
        con.execute("CREATE TABLE ships (name TEXT, pad_size TEXT, "
                    "cargo_max_t INTEGER, retail_cost_cr INTEGER, "
                    "source TEXT, verified_at TEXT)")
        for t in ("econ_systems", "econ_markets", "econ_commodities",
                  "fdev_commodity"):
            con.execute("CREATE TABLE %s (i INTEGER)" % t)
        con.close()
        dl_special = DataLayer(db_path=special_db)
        ok(dl_special.get_ships() == [],
           "CR-15: БД с '#'/пробелом в пути открывается (URI экранирован)")
        dl_special.close()

    # --- CR-1: протокол release/reopen (пересборка ed.db при живом приложении) ---
    ships_before = dl.get_ships()          # прогрев кэша
    dl.release()
    try:
        dl.get_ships()
        ok(False, "запрос после release() должен падать")
    except DataLayerError:
        ok(True, "CR-1: запрос после release() -> DataLayerError (соединение закрыто)")
    try:
        dl.connection
        ok(False, "connection после release() должен бросать")
    except DataLayerError:
        ok(True, "CR-1: connection после release() -> DataLayerError")
    dl.reopen()
    ok(dl._cache == {}, "CR-1: кэш ПУСТ после reopen (видны новые данные)")
    ships_after = dl.get_ships()
    ok(ships_after == ships_before and len(ships_after) == 49,
       "CR-1: после reopen() данные снова доступны, кэш перенаполняется")
    ok(len(dl._cache) >= 1, "CR-1: кэш после запросов непустой")
    dl.release()
    dl.release()  # идемпотентность
    ok(True, "CR-1: повторный release() не падает (идемпотентен)")
    dl.reopen()

    # --- CR-1 регресс: release/reopen из ДРУГОГО потока (воркер sync-потока
    # вызывает их, хотя соединение создал UI-поток; раньше — ProgrammingError) ---
    import threading as _th
    errs = []

    def _cross():
        try:
            dl.release()
            dl.reopen()
        except Exception as exc:  # noqa: BLE001
            errs.append(exc)

    _t = _th.Thread(target=_cross)
    _t.start()
    _t.join()
    ok(not errs,
       "CR-1: release/reopen из другого потока без ProgrammingError: %s" % errs)
    dl.reopen()  # соединение снова на этом потоке для дальнейших проверок

    dl.close()
    dl.close()  # идемпотентность close
    ok(True, "CR-1: повторный close() не падает (идемпотентен)")
    print(f"OK test_data_layer: {checks} checks")
    return 0


if __name__ == "__main__":
    sys.exit(main())