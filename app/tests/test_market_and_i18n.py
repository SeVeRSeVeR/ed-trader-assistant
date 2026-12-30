"""Тесты пакета правок по Benitoite/наличию, русского перевода товаров, деталей
контракта и импорта игрового Market.json. Без сети; пользовательский каталог
подменяется переменной окружения ED_TRADER_USER_DATA во временную папку."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "sync"))


def main() -> int:
    checks = 0

    def ok(cond, msg):
        nonlocal checks
        assert cond, "FAIL: %s" % msg
        checks += 1

    with tempfile.TemporaryDirectory() as td:
        prev_env = os.environ.get("ED_TRADER_USER_DATA")
        os.environ["ED_TRADER_USER_DATA"] = td
        try:
            from app import i18n, market_import
            i18n._CACHE = None
            import fetch_region as fr
            from app.trade_engine import TradeConfig, find_interstellar_offers
            from app.window import MainWindow

            # 1) фильтр мёртвых позиций EDSM и подстановка категории из CSV
            real_like = [
                {"id": "benitoite", "name": "Benitoite", "buyPrice": 34153,
                 "sellPrice": 34151, "stock": 0, "demand": 0},
                {"id": "gold", "name": "Gold", "buyPrice": 48000,
                 "sellPrice": 47900, "stock": 150, "demand": 10},
                {"id": "silver", "name": "Silver", "buyPrice": 0,
                 "sellPrice": 51000, "stock": 0, "demand": 80},
            ]
            mapped = fr._edsm_market_commodities(real_like)
            syms = [c["symbol"] for c in mapped]
            ok("Benitoite" not in syms and sorted(syms) == ["Gold", "Silver"],
               "мёртвая позиция EDSM (id, stock=0, demand=0) отсечена: %s" % syms)
            gold_c = next(c for c in mapped if c["symbol"] == "Gold")
            ok(gold_c["category"] == "Metals",
               "пустая category EDSM добита из FDEV CSV (Metals): %s" % gold_c["category"])
            # фикстурные строки без ключа 'id' проходят как прежде
            old_mock = fr._edsm_market_commodities([
                {"name": "Iron", "buyPrice": 100, "sellPrice": 120, "stock": 0, "demand": 0}])
            ok(len(old_mock) == 1, "строка без ключа id не отсеивается (совместимость)")

            # 2) русские названия
            ok(i18n.name_ru("Benitoite") == "Бенитоит"
               and i18n.lookup(name="Benitoite")["category"] == "Minerals",
               "словарь переводит Benitoite -> Бенитоит и даёт категорию")
            ok(i18n.category_ru("Minerals") == "Минералы",
               "русская категория Minerals -> Минералы")
            ok(i18n.name_ru("ТоварКоторогоТочноНет123") is None,
               "неизвестный товар не выдумывается -> None")

            # 3) strict_stock в движке v2
            reg = {
                "meta": {"anchor": "A", "generated_at": "2026-12-27T08:00:00Z"},
                "anchor": {"name": "A", "coords": {"x": 0.0, "y": 0.0, "z": 0.0}},
                "systems": [
                    {"name": "A", "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                     "stations": [{"id": 1, "name": "A1", "commodities": [
                         {"symbol": "Benitoite", "name": "Benitoite",
                          "buy_price": 34153, "sell_price": 34151,
                          "supply": 0, "demand": 0},
                         {"symbol": "Gold", "name": "Gold",
                          "buy_price": 100, "sell_price": 10,
                          "supply": 50, "demand": 0},
                         # DEF-024 (контракт 04 §2, санкция п.6): строка для
                         # сохранения покрытия «strict_stock отсекает явный
                         # нулевой остаток» — supply=0, demand>0
                         {"symbol": "Tritium", "name": "Tritium",
                          "buy_price": 50000, "sell_price": 0,
                          "supply": 0, "demand": 5000}]}]},
                    {"name": "B", "coords": {"x": 5.0, "y": 0.0, "z": 0.0},
                     "distance_ly": 5.0,
                     "stations": [{"id": 2, "name": "B1", "commodities": [
                         {"symbol": "Benitoite", "name": "Benitoite",
                          "buy_price": 0, "sell_price": 765485,
                          "supply": 0, "demand": 80},
                         {"symbol": "Gold", "name": "Gold",
                          "buy_price": 0, "sell_price": 200,
                          "supply": 0, "demand": 40},
                         {"symbol": "Tritium", "name": "Tritium",
                          "buy_price": 0, "sell_price": 60000,
                          "supply": 0, "demand": 100}]}]},
                ]}
            cfg_loose = TradeConfig(ship_name="X", cargo_max_t=30, pad_size="S",
                                    capital_cr=10**9, max_price_age_h=None,
                                    strict_stock=False)
            cfg_strict = TradeConfig(ship_name="X", cargo_max_t=30, pad_size="S",
                                     capital_cr=10**9, max_price_age_h=None,
                                     strict_stock=True)
            loose_syms = {o.symbol for o in find_interstellar_offers(reg, cfg_loose)}
            strict_syms = {o.symbol for o in find_interstellar_offers(reg, cfg_strict)}
            ok("Benitoite" not in loose_syms and "Benitoite" not in strict_syms
               and "Tritium" in loose_syms and "Tritium" not in strict_syms
               and "Gold" in loose_syms and "Gold" in strict_syms,
               "DEF-024: Benitoite 0/0 отсутствует и в loose, и в strict; "
               "strict_stock убирает Tritium с supply=0 и оставляет Gold 50")

            # 4) Market.json: импорт станции, защита от чужого/старого файла, дедуп
            market = {
                "timestamp": "2026-12-27T09:08:27Z", "MarketID": 128981216,
                "StationName": "Chamberlain's Rest", "StationType": "CraterPort",
                "StarSystem": "HIP 97950",
                "Items": [
                    {"id": 128049154, "Name": "$gold_name;", "Name_Localised": "Золото",
                     "Category": "$MARKET_category_metals;", "Category_Localised": "Металлы",
                     "BuyPrice": 48000, "SellPrice": 47900, "Stock": 120, "Demand": 0},
                    {"id": 128049152, "Name": "$platinum_name;", "Name_Localised": "Платина",
                     "Category": "$MARKET_category_metals;", "Category_Localised": "Металлы",
                     "BuyPrice": 0, "SellPrice": 46000, "Stock": 0, "Demand": 95},
                    {"id": 128924329, "Name": "$benitoite_name;", "Name_Localised": "Бенитоит",
                     "BuyPrice": 34153, "SellPrice": 34151, "Stock": 0, "Demand": 0},
                ]}
            loc_ok = {"system": "HIP 97950", "station": "Chamberlain's Rest",
                      "timestamp": "2026-12-27T09:08:00Z"}
            ok(market_import.freshness_issue(market, loc_ok) is None,
               "свежий Market.json текущей станции проходит проверку")
            loc_other = {"system": "HIP 97950", "station": "Hausdorff Holdings",
                         "timestamp": "2026-12-27T09:09:00Z"}
            ok(market_import.freshness_issue(market, loc_other) is not None,
               "Market.json другой станции отклоняется с пояснением")
            loc_later = {"system": "HIP 97950", "station": "Chamberlain's Rest",
                         "timestamp": "2026-12-27T09:20:00Z"}
            ok(market_import.freshness_issue(market, loc_later) is not None,
               "Market.json старше последнего события положения — отклоняется")

            res1 = market_import.import_into_user_cache(market)
            res2 = market_import.import_into_user_cache(market)
            ok(res1["n_commodities"] == 2 and res1["station"] == "Chamberlain's Rest",
               "в импорт попали только 2 активные позиции (не Benitoite с stock=0): %s" % res1)
            cache_files = list(Path(td).glob("data/economy/region_hip_97950_anchor.json"))
            ok(len(cache_files) == 1, "записан пользовательский only-anchor кэш файла системы")
            saved = json.loads(cache_files[0].read_text(encoding="utf-8"))
            sys_stations = saved["systems"][0]["stations"]
            named = [s for s in sys_stations if s["name"] == "Chamberlain's Rest"]
            ok(len(named) == 1
               and res1["n_total_stations_in_system"] == res2["n_total_stations_in_system"],
               "повторный импорт не дублирует станцию по имени и не трогает число прочих станций")
            st_saved = named[0]
            ok(st_saved["source"] == "game_Market.json"
               and all(c["symbol"] != "Benitoite" for c in st_saved["commodities"]),
               "в кэше источник game_Market.json и нет фантомного Benitoite")

            # 5) обогащённый диалог деталей
            offer = SimpleNamespace(
                buy_system_name="HIP 97950", buy_station_name="Chamberlain's Rest",
                sell_system_name="HIP 97950", sell_station_name="Sellings Holdings",
                distance_ly=0.0, hops=0, time_min=15.0, margin_pct=215.0,
                unit_margin_cr=100000, volume_t=30, profit_cr=3000000, cr_per_h=12000000.0,
                symbol="Benitoite", commodity_name="Benitoite", category="Minerals",
                source="region:test", data_date="2026-12-27T08:00:00Z", data_age_h=1.0,
                age_flag="fresh")
            r_mock = SimpleNamespace(offer=offer, buy_price=34153, sell_price=134153)
            txt = MainWindow._region_offer_details_text(r_mock, {
                "buy_stock": 0, "sell_demand": 89,
                "buy_updated": "2026-12-27T07:45:42Z",
                "sell_updated": "2026-12-27T07:51:38Z",
                "t_intra": 3.0, "t_dock": 3.0})
            # Этап 08 (U5-7): «⚠» заменён на «Внимание:», текст с маленькой
            # буквы — проверка регистронезависима
            ok("Бенитоит (Benitoite" in txt and "Минералы" in txt
               and "остаток на складе продавца 0" in txt
               and "аномально высокая" in txt.lower()
               and "рынок продажи обновлён:" in txt and "2×перелёт внутри системы" in txt,
               "детали содержат RU+EN товар, категорию RU, предупреждения stock=0 и "
               "аномалии, даты рынков и расписание времени:\n%s" % txt)
        finally:
            if prev_env is None:
                os.environ.pop("ED_TRADER_USER_DATA", None)
            else:
                os.environ["ED_TRADER_USER_DATA"] = prev_env

    print("OK test_market_and_i18n: %d checks" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
