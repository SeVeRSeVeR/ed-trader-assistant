"""Тесты app/route_tracker.py — трекер активного маршрута (вердикт 03 §4,
критерии 1-9 юнит-тестов §4.10/S3-r1 §7 + инварианты инструкции этапа 04 §1 п.3).

Без Qt. Фикстуры — synthetic Journal.*.log во временном каталоге (образец
test_trip_history.py:22-56, хелпер _ev); поля событий MarketBuy/MarketSell
сверены с реальными журналами игрока read-only 2026-12-29 (TotalCost/TotalSale/
BuyPrice/SellPrice/Count/AvgPricePaid/MarketID — имени станции в сделках нет).
Изоляция: ED_TRADER_USER_DATA/ED_JOURNAL_DIR -> temp; реальные settings.json/
local_cache.db/knowledge/ed.db и журналы игрока НЕ трогаются; сети нет —
отдельная проверка блокирует сокет.
"""
from __future__ import annotations

import json
import logging
import os
import socket
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import route_tracker as rt  # noqa: E402

# Момент старта плана по умолчанию (UTC ISO — формат started_ts).
STARTED = datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc)
STARTED_TS = "2026-12-29T12:00:00Z"


def _ev(ts, event, **kw):
    d = {"timestamp": ts, "event": event}
    d.update(kw)
    return json.dumps(d, ensure_ascii=False)


class _Offer:
    """Дакт-тип оффера таблицы результатов (TradeOffer v1 / InterstellarOffer v2)."""

    def __init__(self, **kw):
        self.__dict__.update(kw)


def _offer_v2(**over):
    base = dict(symbol="lepidolite", commodity_name="Лепидолит",
                buy_station_name="Hausdorff Holdings", buy_system_name="HIP 97950",
                sell_station_name="Chamberlain's Rest", sell_system_name="Alpha Centauri",
                buy_station_id=111, sell_station_id=222, volume_t=12)
    base.update(over)
    return _Offer(**base)


def _state(**over):
    """Валидное состояние маршрута (вердикт §4.8): покупка lepidolite 12 т
    на Hausdorff Holdings (HIP 97950) -> продажа на Chamberlain's Rest
    (Alpha Centauri); старт 2026-12-29T12:00:00Z."""
    s = {
        "version": 1, "started_ts": STARTED_TS, "symbol": "lepidolite",
        "commodity_name": "Лепидолит",
        "buy_station": "Hausdorff Holdings", "buy_system": "HIP 97950",
        "buy_market_id": 111,
        "sell_station": "Chamberlain's Rest", "sell_system": "Alpha Centauri",
        "sell_market_id": 222,
        "planned_t": 12, "step": 1, "status": "active",
        "bought_t": 0, "spent_cr": 0, "sold_t": 0, "revenue_cr": 0,
    }
    s.update(over)
    return s


def _dock(tr, station="Hausdorff Holdings", system="HIP 97950", mid=111):
    """Засев позиции стыковки (аналог seed из журнала)."""
    tr.position = {"system": system, "station": station, "docked": True,
                   "market_id": mid}


class _LogCapture:
    """Перехват записей логгера модуля (проверки log.info/log.warning/log.debug)."""

    def __init__(self, name="app.route_tracker"):
        self.records = []
        self._handler = logging.Handler()
        self._handler.emit = self.records.append
        self._logger = logging.getLogger(name)
        self._old_level = self._logger.level
        self._logger.addHandler(self._handler)
        self._logger.setLevel(logging.DEBUG)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._logger.removeHandler(self._handler)
        self._logger.setLevel(self._old_level)
        return False

    def texts(self, level):
        return [r.getMessage() for r in self.records if r.levelno == level]


def _run_without_network(fn):
    """Инвариант «сетевая активность 0»: сокет блокируется, запуск и работа
    трекера должны пройти (инструкция этапа 04 §1 п.3)."""

    class _Blocked(Exception):
        pass

    def _boom(*args, **kwargs):
        raise _Blocked("сетевой вызов в трекере запрещена")

    orig_socket = socket.socket
    orig_cc = socket.create_connection
    socket.socket = _boom
    socket.create_connection = _boom
    try:
        return fn()
    finally:
        socket.socket = orig_socket
        socket.create_connection = orig_cc


def main() -> int:
    checks = 0

    def ok(cond, msg):
        nonlocal checks
        assert cond, "FAIL: %s" % msg
        checks += 1

    # Изоляция пользовательских данных (вердикт §4.10): реальные настройки/кэш/
    # ed.db и журналы игрока не трогаются.
    tmp_root = tempfile.mkdtemp(prefix="rt_test_")
    old_env = {v: os.environ.get(v) for v in ("ED_TRADER_USER_DATA", "ED_JOURNAL_DIR")}
    os.environ["ED_TRADER_USER_DATA"] = tmp_root
    os.environ["ED_JOURNAL_DIR"] = os.path.join(tmp_root, "no_such_journal")

    try:
        from app import route_tracker  # noqa: F401  (проверка импорта чистого модуля)

        # --- 1) Взятие маршрута: валидация входа и started_ts (критерий 1) ---
        st = rt.take_from_offer(_offer_v2(), 12, now=STARTED)
        ok(st is not None, "валидный v2-оффер — состояние построено")
        ok(st["started_ts"] == STARTED_TS, "started_ts = момент взятия (UTC ISO): %s" % st["started_ts"])
        ok(rt._parse_ts(st["started_ts"]) is not None, "started_ts разбирается как ISO")
        ok(st["version"] == 1 and st["step"] == 1 and st["status"] == "active",
           "начальное состояние: version=1, step=1, status=active")
        ok(st["bought_t"] == 0 and st["spent_cr"] == 0 and st["sold_t"] == 0
           and st["revenue_cr"] == 0, "прогресс при взятии — нули")
        ok(st["symbol"] == "lepidolite" and st["buy_station"] == "Hausdorff Holdings"
           and st["buy_system"] == "HIP 97950" and st["sell_station"] == "Chamberlain's Rest"
           and st["sell_system"] == "Alpha Centauri", "поля плана из оффера")
        ok(st["buy_market_id"] == 111 and st["sell_market_id"] == 222,
           "MarketID станций оффера — для доп. сверки")
        # v1-оффер (TradeOffer — имён систем НЕТ): системы передаёт форма
        offer_v1 = _Offer(symbol="gold", commodity_name="Золото",
                          buy_station_name="Hub", sell_station_name="Port",
                          buy_station_id=1, sell_station_id=2)
        ok(rt.take_from_offer(offer_v1, 5, now=STARTED) is None,
           "v1 без имён систем — не взят (честный отказ, не выдумка)")
        st_v1 = rt.take_from_offer(offer_v1, 5, buy_system="Sol", sell_system="Sirius",
                                   now=STARTED)
        ok(st_v1 is not None and st_v1["buy_system"] == "Sol"
           and st_v1["sell_system"] == "Sirius", "v1 с системами из формы — взят")
        # Неверный план т
        for bad_plan in (0, -1, "12", None, True):
            ok(rt.take_from_offer(_offer_v2(), bad_plan, now=STARTED) is None,
               "план %r — маршрут не взят" % (bad_plan,))
        # Пустые обязательные поля
        ok(rt.take_from_offer(_offer_v2(symbol=""), 12, now=STARTED) is None,
           "пустой символ — не взят")
        ok(rt.take_from_offer(_offer_v2(buy_station_name=""), 12, now=STARTED) is None,
           "пустая станция покупки — не взят")
        ok(rt.take_from_offer(_offer_v2(sell_system_name="  "), 12, now=STARTED) is None,
           "пустая система продажи — не взят")
        # Повторное взятие: замена только с подтверждением (вердикт §4.4)
        cur = _state()
        ok(rt.begin_route(_offer_v2(), 12, current=cur, confirmed=False, now=STARTED)
           is None, "замена активного маршрута без подтверждения — отклонена")
        st_rep = rt.begin_route(_offer_v2(), 12, current=cur, confirmed=True, now=STARTED)
        ok(st_rep is not None and st_rep["started_ts"] == STARTED_TS,
           "замена с подтверждением — новое состояние")
        ok(rt.begin_route(_offer_v2(), 12, current=None, confirmed=False, now=STARTED)
           is not None, "текущего маршрута нет — взятие без подтверждения")
        ok(rt.begin_route(_offer_v2(), 0, current=None, confirmed=False, now=STARTED)
           is None, "битый план — отказ при любом current")

        # --- 2) Шаг 1: покупка на станции A (критерий 2) ---
        with tempfile.TemporaryDirectory() as td:
            jd = Path(td)
            tr = rt.RouteTracker(_state(), journal_dir=jd)
            _dock(tr)
            n = tr.feed_journal([
                _ev("2026-12-29T12:05:00Z", "MarketBuy", Type="lepidolite",
                    Type_Localised="Лепидолит", Count=12, BuyPrice=320, TotalCost=3840),
            ])
            ok(n == 1, "событие MarketBuy обработано: %d" % n)
            ok(tr.state["bought_t"] == 12 and tr.state["spent_cr"] == 3840,
               "bought_t/spent_cr из Count/TotalCost")
            ok(tr.state["step"] == 2, "полная покупка — шаг 2")
            ok(tr.dirty, "прогресс помечен dirty (частота записи §4.8)")
            # Частичная покупка + отъезд
            tr2 = rt.RouteTracker(_state(), journal_dir=jd)
            _dock(tr2)
            tr2.feed_journal([
                _ev("2026-12-29T12:10:00Z", "MarketBuy", Type="lepidolite",
                    Count=8, BuyPrice=320, TotalCost=2560),
            ])
            ok(tr2.state["step"] == 1 and tr2.state["bought_t"] == 8,
               "частичная покупка — шаг 1, 8 из 12 т")
            txt = tr2.status_text(now=STARTED)
            ok("Куплено 8 из 12 т за 2 560 CR (TotalCost)" in txt,
               "частичная покупка показана честно (TotalCost): %s" % txt)
            ok("Отъезд от «Hausdorff Holdings» зафиксирует шаг 1 как частичный" in txt,
               "предупреждение об отъезде при частичной покупке")
            tr2.feed_journal([_ev("2026-12-29T12:40:00Z", "Undocked",
                                  StarSystem="HIP 97950")])
            ok(tr2.state["step"] == 2, "отъезд — шаг 1 зафиксирован частичным")
            ok("Шаг 2/2 — продать до 8 т на «Chamberlain's Rest» (Alpha Centauri)"
               in tr2.status_text(now=STARTED),
               "план шага 2 = min(план, bought_t) = 8 т")
            ok(any("Отъезд от «Hausdorff Holdings»: шаг 1 зафиксирован частичным" in x
                   for x in tr2.notes), "примечание о частичном шаге 1")
            # Покупка на ДРУГОЙ станции — «не сопоставлено»
            tr3 = rt.RouteTracker(_state(), journal_dir=jd)
            _dock(tr3, station="Other Port", system="HIP 97950", mid=999)
            tr3.feed_journal([
                _ev("2026-12-29T12:10:00Z", "MarketBuy", Type="lepidolite",
                    Count=12, BuyPrice=320, TotalCost=3840),
            ])
            ok(tr3.state["bought_t"] == 0 and tr3.state["step"] == 1,
               "покупка на другой станции — план не тронут")
            ok(any("не сопоставлено с покупкой маршрута" in x for x in tr3.notes),
               "покупка на другой станции — «не сопоставлено»")
            # Fallback BuyPrice*Count при отсутствии TotalCost — с пометкой
            tr4 = rt.RouteTracker(_state(), journal_dir=jd)
            _dock(tr4)
            tr4.feed_journal([
                _ev("2026-12-29T12:10:00Z", "MarketBuy", Type="lepidolite",
                    Count=2, BuyPrice=320),
            ])
            ok(tr4.state["spent_cr"] == 640, "fallback BuyPrice×Count: %s" % tr4.state["spent_cr"])
            ok(any("BuyPrice×Count" in x for x in tr4.notes),
               "fallback цены закупки помечен в примечании")
            # Отъезд без покупок — маршрут невыполним (статус unmatched)
            tr5 = rt.RouteTracker(_state(), journal_dir=jd)
            _dock(tr5)
            tr5.feed_journal([_ev("2026-12-29T12:40:00Z", "Undocked",
                                  StarSystem="HIP 97950")])
            ok(tr5.state["status"] == "unmatched", "отъезд без покупок — unmatched")
            ok(any("без покупок (0 т)" in x for x in tr5.notes),
               "отъезд без покупок — честное примечание")
            ok("не засчитан" in tr5.status_text(now=STARTED),
               "unmatched — статус в тексте панели")        # --- 3) Шаг 2: продажа на станции B (критерий 3) ---
        with tempfile.TemporaryDirectory() as td:
            jd = Path(td)
            tr = rt.RouteTracker(_state(step=2, bought_t=12, spent_cr=3840),
                                 journal_dir=jd)
            _dock(tr, station="Chamberlain's Rest", system="Alpha Centauri", mid=222)
            tr.feed_journal([
                _ev("2026-12-29T13:10:00Z", "MarketSell", Type="lepidolite",
                    Type_Localised="Лепидолит", Count=12, SellPrice=500,
                    TotalSale=6000, AvgPricePaid=320),
            ])
            ok(tr.state["status"] == "done" and tr.state["sold_t"] == 12
               and tr.state["revenue_cr"] == 6000,
               "продажа на B — статус done, sold_t/revenue_cr из фактических полей")
            txt = tr.status_text(now=STARTED)
            ok("Маршрут выполнен: выручка 6 000 CR − закупка 3 840 CR = прибыль 2 160 CR."
               in txt, "дословная строка завершения (OI-12а): %s" % txt)
            ok("Комиссии рынка в полях события журнала нет — из расчёта не "
               "вычитались; фактическое зачисление в игре может отличаться." in txt,
               "оговорка про комиссии — дословно")
            for forbidden in ("чистая прибыль", "прибыль после комиссии",
                              "итоговая прибыль"):
                ok(forbidden not in txt, "ЗАПРЕТ формулировки %r (вердикт §4.5)" % forbidden)
            ok("средняя цена закупки в событии: AvgPricePaid=320 CR/т" in txt,
               "контрольная строка AvgPricePaid (совпадает с ценой маршрута)")
            # Расхождение AvgPricePaid с TotalCost/Count — честно, не молча
            tr_d = rt.RouteTracker(_state(step=2, bought_t=12, spent_cr=3840),
                                   journal_dir=jd)
            _dock(tr_d, station="Chamberlain's Rest", system="Alpha Centauri", mid=222)
            tr_d.feed_journal([
                _ev("2026-12-29T13:10:00Z", "MarketSell", Type="lepidolite",
                    Count=12, SellPrice=500, TotalSale=6000, AvgPricePaid=300),
            ])
            ok(any("расходится с ценой закупки маршрута 320 CR/т" in x
                   for x in tr_d.notes),
               "расхождение AvgPricePaid показано честно: %s" % tr_d.notes)
            # Продажа НЕ на целевой станции — факт есть, план НЕ завершён
            tr_w = rt.RouteTracker(_state(step=2, bought_t=12, spent_cr=3840),
                                   journal_dir=jd)
            _dock(tr_w, station="Wrong Port", system="Alpha Centauri", mid=999)
            tr_w.feed_journal([
                _ev("2026-12-29T13:10:00Z", "MarketSell", Type="lepidolite",
                    Count=2, SellPrice=319, TotalSale=638),
            ])
            ok(tr_w.state["status"] == "active" and tr_w.state["sold_t"] == 0
               and tr_w.state["revenue_cr"] == 0,
               "продажа не туда — план не завершён, сопоставленный прогресс не тронут")
            ok(any("НЕ целевая станция маршрута «Chamberlain's Rest»" in x
                   and "638 CR учтена как факт" in x for x in tr_w.notes),
               "продажа не туда — дословный смысл примечания: %s" % tr_w.notes)
            ok(tr_w.wrong_station_revenue_cr == 638 and tr_w.wrong_station_sold_t == 2,
               "факт продажи не туда посчитан отдельно")
            # Продажа ДРУГОГО товара на B — минимально, без шума (вердикт §4.7)
            tr_o = rt.RouteTracker(_state(step=2, bought_t=12, spent_cr=3840),
                                   journal_dir=jd)
            _dock(tr_o, station="Chamberlain's Rest", system="Alpha Centauri", mid=222)
            tr_o.feed_journal([
                _ev("2026-12-29T13:10:00Z", "MarketSell", Type="clothing",
                    Count=10, SellPrice=1064, TotalSale=10640, AvgPricePaid=267),
            ])
            ok(len(tr_o.notes) == 0 and tr_o.state["status"] == "active",
               "другой товар на B — в план не входит, без шума")
            # Продажа на B в шаге 1 — шаг 1 не завершён
            tr_s1 = rt.RouteTracker(_state(), journal_dir=jd)
            _dock(tr_s1, station="Chamberlain's Rest", system="Alpha Centauri", mid=222)
            tr_s1.feed_journal([
                _ev("2026-12-29T13:10:00Z", "MarketSell", Type="lepidolite",
                    Count=5, SellPrice=500, TotalSale=2500),
            ])
            ok(tr_s1.state["sold_t"] == 0 and tr_s1.state["status"] == "active"
               and any("не завершён" in x for x in tr_s1.notes),
               "продажа на B в шаге 1 — не засчитана, примечание есть")
            # Частичная продажа на B — «Продано X из Y т»
            tr_p = rt.RouteTracker(_state(step=2, bought_t=12, spent_cr=3840),
                                   journal_dir=jd)
            _dock(tr_p, station="Chamberlain's Rest", system="Alpha Centauri", mid=222)
            tr_p.feed_journal([
                _ev("2026-12-29T13:10:00Z", "MarketSell", Type="lepidolite",
                    Count=4, SellPrice=500, TotalSale=2000),
            ])
            ok(tr_p.state["status"] == "active" and tr_p.state["sold_t"] == 4,
               "частичная продажа — статус active")
            ok("Продано 4 из 12 т за 2 000 CR (TotalSale)" in tr_p.status_text(now=STARTED),
               "частичная продажа показана честно")

        # --- 4) Timestamp-правило: вчерашний хвост не засчитывается (критерий 4,
        # инструкция §1 п.3: тест с событиями за час до старта) ---
        with tempfile.TemporaryDirectory() as td:
            jd = Path(td)
            tr = rt.RouteTracker(_state(), journal_dir=jd)
            _dock(tr)
            n = tr.feed_journal([
                _ev("2026-12-29T11:59:59Z", "Docked", StarSystem="HIP 97950",
                    StationName="Hausdorff Holdings", MarketID=111),
                _ev("2026-12-29T11:00:00Z", "MarketBuy", Type="lepidolite",
                    Count=100, BuyPrice=320, TotalCost=32000),   # за час до старта
                _ev("2026-12-29T11:59:59Z", "MarketBuy", Type="lepidolite",
                    Count=100, BuyPrice=320, TotalCost=32000),
                _ev("2026-12-29T12:00:00Z", "Docked", StarSystem="HIP 97950",
                    StationName="Hausdorff Holdings", MarketID=111),
                _ev("2026-12-29T12:00:00Z", "MarketBuy", Type="lepidolite",
                    Count=1, BuyPrice=320, TotalCost=320),       # ровно на границе
            ])
            ok(n == 2, "обработаны только события >= started_ts: %d" % n)
            ok(tr.state["bought_t"] == 1 and tr.state["spent_cr"] == 320,
               "сделка за час до старта НЕ засчитана; граница (>=) засчитана")

        # --- 5) Ротация журнала и усечение файла (критерий 5) ---
        with tempfile.TemporaryDirectory() as td:
            jd = Path(td)
            f1 = jd / "Journal.2026-12-29T100000.01.log"
            f1.write_text("\n".join([
                _ev("2026-12-29T12:05:00Z", "Docked", StarSystem="HIP 97950",
                    StationName="Hausdorff Holdings", MarketID=111),
                _ev("2026-12-29T12:10:00Z", "MarketBuy", Type="lepidolite",
                    Count=8, BuyPrice=320, TotalCost=2560),
            ]) + "\n", encoding="utf-8")
            # mtime файлов — в порядке записи (в прошлом): newest_journal_path
            # выбирает максимум mtime, а перезапись f3 ниже даст f3 реальный
            # (текущий) mtime — он должен остаться самым новым.
            os.utime(f1, (time.time() - 30, time.time() - 30))
            tr = rt.RouteTracker(_state(), journal_dir=jd)
            with _LogCapture():
                tr.poll()
            ok(tr.state["bought_t"] == 8, "первый файл прочитан инкрементально")
            ok(tr.reader.byte_offset == f1.stat().st_size, "offset = размер файла")
            # Ротация: новый файл (новая игровая сессия), mtime новее
            f2 = jd / "Journal.2026-12-29T123000.01.log"
            f2.write_text("\n".join([
                _ev("2026-12-29T11:00:00Z", "MarketBuy", Type="lepidolite",
                    Count=100, BuyPrice=320, TotalCost=32000),   # до старта — игнор
                _ev("2026-12-29T12:19:00Z", "Docked", StarSystem="HIP 97950",
                    StationName="Hausdorff Holdings", MarketID=111),
                _ev("2026-12-29T12:20:00Z", "MarketBuy", Type="lepidolite",
                    Count=4, BuyPrice=320, TotalCost=1280),
            ]) + "\n", encoding="utf-8")
            os.utime(f2, (time.time() - 20, time.time() - 20))
            with _LogCapture() as cap:
                tr.poll()
            all_texts = [r.getMessage() for r in cap.records]
            ok(any("новый файл журнала" in t and "счётчик сброшен, план продолжается" in t
                   for t in cap.texts(logging.INFO)),
               "ротация — log.info по-русски (замечание 1 подписи S3): %s" % all_texts)
            ok(not any("continued" in t for t in all_texts),
               "«continued» (артефакт r1) в логе нет")
            ok(tr.state["bought_t"] == 12 and tr.state["step"] == 2,
               "план продолжается через ротацию; события до старта игнорируются")
            ok(tr.reader.journal_path == str(f2), "reader переключён на новый файл")
            # Усечение того же файла (size < offset) — offset сброс без падения
            tr_t = rt.RouteTracker(_state(), journal_dir=jd)
            f3 = jd / "Journal.2026-12-29T124000.01.log"
            # Старое содержимое заведомо длиннее нового (Scan — не из WATCHED_EVENTS,
            # на план не влияет): после усечения size < offset гарантированно.
            f3.write_text("\n".join([
                _ev("2026-12-29T12:41:00Z", "Docked", StarSystem="HIP 97950",
                    StationName="Hausdorff Holdings", MarketID=111),
                _ev("2026-12-29T12:42:00Z", "MarketBuy", Type="lepidolite",
                    Count=2, BuyPrice=320, TotalCost=640),
                _ev("2026-12-29T12:42:30Z", "Scan", StarSystem="HIP 97950",
                    BodyName="HIP 97950 1 a", PlanetClass="G (White-Yellow Star)"),
                _ev("2026-12-29T12:42:31Z", "Scan", StarSystem="HIP 97950",
                    BodyName="HIP 97950 1 b", PlanetClass="Gas giant with water based life"),
            ]) + "\n", encoding="utf-8")
            os.utime(f3, (time.time() - 10, time.time() - 10))
            tr_t.poll()
            ok(tr_t.state["bought_t"] == 2, "третий файл прочитан")
            old_offset = tr_t.reader.byte_offset
            with open(f3, "r+b") as fh:
                fh.truncate(0)
                fh.write(("\n".join([
                    _ev("2026-12-29T12:43:00Z", "Docked", StarSystem="HIP 97950",
                        StationName="Hausdorff Holdings", MarketID=111),
                    _ev("2026-12-29T12:44:00Z", "MarketBuy", Type="lepidolite",
                        Count=3, BuyPrice=320, TotalCost=960),
                ]) + "\n").encode("utf-8"))
            ok(f3.stat().st_size < old_offset, "файл стал меньше offset (усечение)")
            with _LogCapture() as cap_t:
                tr_t.poll()  # не должно упасть
            ok(tr_t.reader.byte_offset < old_offset or tr_t.reader.byte_offset
               == f3.stat().st_size, "offset сброшен после усечения")
            ok(tr_t.state["bought_t"] == 5,
               "усечение — чтение с начала, новые события засчитаны один раз: %s"
               % tr_t.state["bought_t"])
            ok(any("усёк" in t for t in cap_t.texts(logging.INFO)),
               "усечение — строка лога")

        # --- 6) Инкрементальность: два тика подряд не учитывают событие дважды
        # (критерий 6) + недострокая строка журнала ---
        with tempfile.TemporaryDirectory() as td:
            jd = Path(td)
            f = jd / "Journal.2026-12-29T120000.01.log"
            f.write_text("\n".join([
                _ev("2026-12-29T12:05:00Z", "Docked", StarSystem="HIP 97950",
                    StationName="Hausdorff Holdings", MarketID=111),
                _ev("2026-12-29T12:10:00Z", "MarketBuy", Type="lepidolite",
                    Count=6, BuyPrice=320, TotalCost=1920),
            ]) + "\n", encoding="utf-8")
            tr = rt.RouteTracker(_state(), journal_dir=jd)
            tr.poll()
            ok(tr.state["bought_t"] == 6, "первый тик — покупка учтена")
            n0 = tr.poll()
            ok(n0 == 0 and tr.state["bought_t"] == 6,
               "второй тик без новых байт — двойного учёта нет")
            with open(f, "a", encoding="utf-8") as fh:
                fh.write(_ev("2026-12-29T12:15:00Z", "MarketBuy", Type="lepidolite",
                             Count=6, BuyPrice=320, TotalCost=1920) + "\n")
            tr.poll()
            ok(tr.state["bought_t"] == 12 and tr.state["step"] == 2,
               "дельта учтена один раз — план закрыт покупкой")
            # Недостроная строка (живой журнал дописывает посимвольно):
            # offset НЕ сдвигается, событие дочитывается целиком следующим тиком
            partial = ('{"timestamp": "2026-12-29T12:20:00Z", "event": "Docked", '
                       '"StarSystem": "HIP 97950", "StationName": "Chamberlain')
            with open(f, "a", encoding="utf-8") as fh:
                fh.write(partial)  # без завершающего \n
            n1 = tr.poll()
            ok(n1 == 0, "неполная строка не consumed — событий нет")
            ok(tr.reader.byte_offset == f.stat().st_size - len(partial.encode("utf-8")),
               "offset остановлен на границе строки")
            with open(f, "a", encoding="utf-8") as fh:
                fh.write("'s Rest\", \"MarketID\": 222}\n")
            n2 = tr.poll()
            ok(n2 == 1 and tr.position and tr.position["station"] == "Chamberlain's Rest",
               "достроенная строка учтена ЦЕЛИКОМ в следующем тике (потерь нет)")        # --- 7) Смена корабля с меньшим трюмом (критерий 7) ---
        with tempfile.TemporaryDirectory() as td:
            jd = Path(td)
            tr = rt.RouteTracker(_state(), journal_dir=jd)
            tr.feed_journal([
                _ev("2026-12-29T12:05:00Z", "Loadout", Ship="sidewinder",
                    ShipName="", CargoCapacity=8, MaxJumpRange=7.7),
            ])
            ok(tr.cargo_capacity_t == 8.0, "трюм из Loadout.CargoCapacity")
            ok(tr.cargo_warning == "план 12 т больше трюма 8 т — покупка будет частичной.",
               "предупреждение о трюме дословно: %s" % tr.cargo_warning)
            ok(tr.state["planned_t"] == 12, "план НЕ подгонялся автоматически")
            ok("план 12 т больше трюма 8 т" in tr.status_text(now=STARTED),
               "предупреждение о трюме в тексте панели")
            tr2 = rt.RouteTracker(_state(), journal_dir=jd)
            tr2.feed_journal([
                _ev("2026-12-29T12:05:00Z", "Loadout", Ship="orca",
                    CargoCapacity=400, MaxJumpRange=25),
            ])
            ok(tr2.cargo_warning is None, "трюм >= плана — предупреждения нет")

        # --- 8) Персист: to_dict/from_dict, битые dict, restore (критерий 8) ---
        with tempfile.TemporaryDirectory() as td:
            jd = Path(td)
            st = _state(step=2, bought_t=8, spent_cr=2560)
            d = rt.from_dict(st)
            ok(d is not None and d["bought_t"] == 8 and d["spent_cr"] == 2560
               and d["step"] == 2, "from_dictround-trip полей прогресса")
            minimal = {k: v for k, v in st.items()
                       if k not in ("bought_t", "spent_cr", "sold_t", "revenue_cr",
                                    "commodity_name", "buy_market_id", "sell_market_id")}
            d3 = rt.from_dict(minimal)
            ok(d3 is not None and d3["bought_t"] == 0 and d3["spent_cr"] == 0
               and d3["sold_t"] == 0 and d3["revenue_cr"] == 0,
               "прогресс по умолчанию — 0")
            broken_cases = [
                {**st, "version": 0}, {**st, "version": "1"},
                {**st, "started_ts": "вчера"}, {**st, "started_ts": ""},
                {**st, "symbol": ""}, {**st, "buy_system": "  "},
                {**st, "step": 3}, {**st, "step": True}, {**st, "step": "1"},
                {**st, "status": "bogus"}, {**st, "status": None},
                {**st, "planned_t": 0}, {**st, "planned_t": "12"},
                {**st, "bought_t": "восемь"}, {**st, "bought_t": -1},
                "строка", 42, None, [],
            ]
            for bad in broken_cases:
                ok(rt.from_dict(bad) is None,
                   "битый dict (%r) -> None без исключения" % (bad,))
            # round-trip через трекер
            tr = rt.RouteTracker(_state(), journal_dir=jd)
            _dock(tr)
            tr.feed_journal([
                _ev("2026-12-29T12:10:00Z", "MarketBuy", Type="lepidolite",
                    Count=12, BuyPrice=320, TotalCost=3840),
            ])
            out = tr.to_dict()
            ok(out["bought_t"] == 12 and out["step"] == 2, "to_dict — фактический прогресс")
            rt2 = rt.RouteTracker(rt.from_dict(out), journal_dir=jd)
            ok(rt2.state == out, "to_dict -> from_dict round-trip равен")
            # Явный API с путём, переданным вызывающей стороной
            p = Path(td) / "route_state.json"
            ok(rt.save_route_state(p, out) is True, "save_route_state — True")
            loaded = rt.load_route_state(p)
            ok(loaded == out, "load_route_state round-trip")
            ok(rt.load_route_state(Path(td) / "no_such_file.json") is None,
               "файла нет — None без предупреждения")
            p.write_text("{битый json", encoding="utf-8")
            with _LogCapture() as cap:
                ok(rt.load_route_state(p) is None, "битый JSON — None")
            ok(bool(cap.texts(logging.WARNING)),
               "битая структура — предупреждение (молча не сбрасывается)")
            ok(rt.save_route_state(Path(td) / "no" / "dir.json", out) is False,
               "незаписываемый путь — False без исключения")
            # restore_state (вердикт §4.8)
            tr_r, note = rt.restore_state(None)
            ok(tr_r is None and note is None, "маршрута нет — тихо (None, None)")
            tr_r, note = rt.restore_state("строка")
            ok(tr_r is None and note and "начать заново" in note,
               "не-dict — честный отказ с объяснением")
            tr_r, note = rt.restore_state({**st, "version": 0})
            ok(tr_r is None and note and "начать заново" in note,
               "битая структура — «начать заново» (авто-очистки молча нет)")
            # Журнал СТАРШЕ started_ts — «маршрут не подтверждён журналом»
            jd_old = Path(td) / "old_journal"
            jd_old.mkdir()
            (jd_old / "Journal.2026-12-28T230000.01.log").write_text(
                _ev("2026-12-28T23:00:00Z", "Docked", StarSystem="HIP 97950",
                    StationName="Hausdorff Holdings") + "\n", encoding="utf-8")
            tr_r, note = rt.restore_state(st, journal_dir=jd_old)
            ok(tr_r is None and note and "2026-12-28" in note
               and "начать заново" in note,
               "журнал старше старта — «не подтверждён журналом (журнал от <дата>)»: %s" % note)
            # Журнал НЕ старше — восстановление с засевом позиции
            jd_fresh = Path(td) / "fresh_journal"
            jd_fresh.mkdir()
            (jd_fresh / "Journal.2026-12-29T130000.01.log").write_text("\n".join([
                _ev("2026-12-29T12:30:00Z", "Docked", StarSystem="HIP 97950",
                    StationName="Hausdorff Holdings", MarketID=111),
            ]) + "\n", encoding="utf-8")
            tr_r, note = rt.restore_state(_state(), journal_dir=jd_fresh)
            ok(tr_r is not None, "журнал не старше — план восстановлен")
            ok(note == "Маршрут восстановлен; событий после перезапуска ещё не было.",
               "статус восстановления дословно: %s" % note)
            ok(tr_r.position and tr_r.position["station"] == "Hausdorff Holdings"
               and tr_r.position["docked"],
               "позиция при восстановлении засевана полным вызовом (§4.6)")
            ok(note in tr_r.status_text(now=STARTED),
               "статус восстановления виден в тексте панели")
            # Журнала нет вовсе — честный отказ
            jd_empty = Path(td) / "empty_journal_dir"
            jd_empty.mkdir()
            tr_r, note = rt.restore_state(_state(), journal_dir=jd_empty)
            ok(tr_r is None and note and "начать заново" in note,
               "журнала нет — «начать заново»")

        # --- 9) Возраст последнего события (критерий 9) ---
        with tempfile.TemporaryDirectory() as td:
            jd = Path(td)
            tr = rt.RouteTracker(_state(), journal_dir=jd)
            _dock(tr)
            tr.feed_journal([
                _ev("2026-12-29T12:05:00Z", "Docked", StarSystem="HIP 97950",
                    StationName="Hausdorff Holdings", MarketID=111),
            ])
            now2 = datetime(2026, 12, 29, 12, 7, 0, tzinfo=timezone.utc)
            txt = tr.status_text(now=now2)
            ok("Последнее событие журнала: Docked «Hausdorff Holdings» "
               "(2026-12-29T12:05:00Z, 2 мин назад)." in txt,
               "возраст последнего события: %s" % txt)
            ok("сейчас" not in txt.lower(),
               "панель НИКОГДА не пишет «сейчас на станции» (вердикт §4.5)")
            now3 = datetime(2026, 12, 29, 12, 30, 0, tzinfo=timezone.utc)
            txt2 = tr.status_text(now=now3)
            ok("25 мин назад" in txt2 and "данные могут быть устарели" in txt2,
               "возраст >= 15 мин помечен устареванием")
            ok("сейчас" not in txt2.lower(), "«сейчас» нет и при устаревании")
            tr0 = rt.RouteTracker(_state())
            ok("нет событий после старта маршрута" in tr0.status_text(now=STARTED),
               "нет событий после старта — честный текст")

        # --- 10) Сетевая активность 0: сокет заблокирован, трекер работает ---
        def _offline_run():
            with tempfile.TemporaryDirectory() as td:
                jd = Path(td)
                (jd / "Journal.2026-12-29T120000.01.log").write_text("\n".join([
                    _ev("2026-12-29T12:05:00Z", "Docked", StarSystem="HIP 97950",
                        StationName="Hausdorff Holdings", MarketID=111),
                    _ev("2026-12-29T12:10:00Z", "MarketBuy", Type="lepidolite",
                        Count=8, BuyPrice=320, TotalCost=2560),
                ]) + "\n", encoding="utf-8")
                st = rt.take_from_offer(_offer_v2(), 12, now=STARTED)
                tr = rt.RouteTracker(st, journal_dir=jd)
                tr.poll()
                tr.feed_journal([_ev("2026-12-29T12:40:00Z", "Undocked",
                                     StarSystem="HIP 97950")])
                tr.status_text(now=STARTED)
                rt.restore_state(st, journal_dir=jd)
                rt.resolve_buy_station(
                    {"system": "HIP 97950", "station": "Hausdorff Holdings",
                     "docked": True}, [{"name": "Hausdorff Holdings", "id": 1}],
                    "HIP 97950")
                return tr.state["bought_t"]

        ok(_run_without_network(_offline_run) == 8,
           "запуск и работа трекера при заблокированном сокете прошли (сеть 0)")
        src_text = Path(rt.__file__).read_text(encoding="utf-8")
        for forbidden in ("import socket", "import urllib", "import requests",
                          "import http", "subprocess"):
            ok(forbidden not in src_text,
               "в исходнике модуля нет %r (чистый модуль, вердикт §4.3)" % forbidden)

        # --- 11) Битые строки журнала не роняют трекер ---
        with tempfile.TemporaryDirectory() as td:
            jd = Path(td)
            tr = rt.RouteTracker(_state(), journal_dir=jd)
            _dock(tr)
            n = tr.feed_journal([
                "", None, "совсем не json",
                '{"timestamp": "2026-12-29T12:05:00Z", "event": "MarketB',  # обрыв
                "[1, 2, 3]",                                                 # не dict
                json.dumps({"event": "MarketBuy", "Type": "lepidolite", "Count": 2}),  # без timestamp
                _ev("2026-12-29T12:06:00Z", "MarketBuy", Type="lepidolite",
                    Count=2, BuyPrice=320, TotalCost=640),
                _ev("2026-12-29T12:07:00Z", "Scan", StarSystem="HIP 97950"),  # не из WATCHED
            ])
            ok(n == 1 and tr.state["bought_t"] == 2,
               "битые строки пропущены, валидное событие засчитано: n=%d" % n)
            ok(tr.reader.bad_lines >= 2,
               "счётчик битых строк ведётся (log.debug): %d" % tr.reader.bad_lines)
            with _LogCapture() as cap:
                tr.feed_journal(["битая строка с \"event\" внутри без json"])
            ok(bool(cap.texts(logging.DEBUG)),
               "пропуск битых строк — log.debug со счётчиком (§4.6)")
            # Чтение отсутствующего журнала — без падения
            tr_x = rt.RouteTracker(_state(), journal_dir=Path(td) / "no_dir")
            ok(tr_x.poll() == 0, "журнала нет — poll() == 0 без падения")

        # --- 12) Отклонение от систем маршрута (вердикт §4.5: log.info, НЕ warning) ---
        with tempfile.TemporaryDirectory() as td:
            jd = Path(td)
            tr = rt.RouteTracker(_state(), journal_dir=jd)
            tr.position = {"system": "HIP 97950", "station": None,
                           "docked": False, "market_id": None}  # в космосе у A
            with _LogCapture() as cap:
                tr.feed_journal([
                    _ev("2026-12-29T12:30:00Z", "FSDJump", StarSystem="Sirius"),
                ])
            ok(any("Вы в системе «Sirius» — маршрут предполагает покупку в "
                   "«HIP 97950» / продажу в «Alpha Centauri»." in x
                   for x in tr.notes),
               "отклонение — строка панели дословно (системы покупки/продажи): %s"
               % tr.notes)
            ok(any("отклонение" in t for t in cap.texts(logging.INFO)),
               "отклонение — log.info (не warning)")
            ok(not cap.texts(logging.WARNING), "отклонение НЕ warning")
            # Прибытие в систему продажи на шаге 2
            tr2 = rt.RouteTracker(_state(step=2, bought_t=12), journal_dir=jd)
            tr2.feed_journal([
                _ev("2026-12-29T12:30:00Z", "FSDJump", StarSystem="Alpha Centauri"),
            ])
            ok(any("Прибытие в систему «Alpha Centauri» — шаг 2 готов" in x
                   for x in tr2.notes), "прибытие в систему продажи — шаг 2 готов")

        # --- 13) MarketID события — доп. сверка с MarketID плана (§4.7/§8.2 В) ---
        with tempfile.TemporaryDirectory() as td:
            jd = Path(td)
            tr = rt.RouteTracker(_state(), journal_dir=jd)  # план buy_market_id=111
            with _LogCapture() as cap:
                tr.feed_journal([
                    _ev("2026-12-29T12:05:00Z", "Docked", StarSystem="HIP 97950",
                        StationName="Hausdorff Holdings", MarketID=222),
                ])
            ok(any("MarketID стыковки 222 отличается от MarketID плана 111" in x
                   for x in tr.notes), "MarketID не совпал — честная пометка")
            ok(bool(cap.texts(logging.WARNING)), "MarketID не совпал — log.warning")
            tr2 = rt.RouteTracker(_state(), journal_dir=jd)
            with _LogCapture() as cap2:
                tr2.feed_journal([
                    _ev("2026-12-29T12:05:00Z", "Docked", StarSystem="HIP 97950",
                        StationName="Hausdorff Holdings", MarketID=111),
                ])
            ok(not any("MarketID стыковки" in x for x in tr2.notes)
               and not cap2.texts(logging.WARNING),
               "MarketID совпал — без шума")
            tr3 = rt.RouteTracker(_state(buy_market_id=None), journal_dir=jd)
            tr3.feed_journal([
                _ev("2026-12-29T12:05:00Z", "Docked", StarSystem="HIP 97950",
                    StationName="Hausdorff Holdings", MarketID=999),
            ])
            ok(not any("MarketID стыковки" in x for x in tr3.notes),
               "MarketID плана нет — сравнение не выдумывается")

        # --- 14) dirty-флаг и явный сброс (вердикт §4.8 частота записи, §4.5) ---
        with tempfile.TemporaryDirectory() as td:
            jd = Path(td)
            tr = rt.RouteTracker(_state(), journal_dir=jd)
            ok(tr.dirty is False, "свежий трекер — dirty False")
            _dock(tr)
            tr.feed_journal([
                _ev("2026-12-29T12:10:00Z", "MarketBuy", Type="lepidolite",
                    Count=8, BuyPrice=320, TotalCost=2560),
            ])
            ok(tr.dirty is True, "прогресс изменился — dirty True (flush на тике)")
            tr.clear_dirty()
            ok(tr.dirty is False, "clear_dirty — flush выполнен")
            tr.feed_journal([])
            ok(tr.dirty is False, "пустая дельта — dirty не ставится")
            with _LogCapture() as cap:
                tr2 = rt.RouteTracker(_state())
                tr2.reset()
            ok(tr2.state is None and tr2.to_dict() is None, "reset — состояние очищено")
            ok(any("сброшен" in t for t in cap.texts(logging.INFO)),
               "reset — log.info (автосбросов по таймеру нет)")
            ok(tr2.status_text(now=STARTED) == "", "reset — пустой текст панели")

        # --- 15) Изоляция ED_JOURNAL_DIR (существующий механизм journal_tracker) ---
        jd_env = Path(tmp_root) / "journal_env"
        jd_env.mkdir(parents=True, exist_ok=True)
        (jd_env / "Journal.2026-12-29T120000.01.log").write_text("\n".join([
            _ev("2026-12-29T12:05:00Z", "Docked", StarSystem="HIP 97950",
                StationName="Hausdorff Holdings", MarketID=111),
            _ev("2026-12-29T12:10:00Z", "MarketBuy", Type="lepidolite",
                Count=8, BuyPrice=320, TotalCost=2560),
        ]) + "\n", encoding="utf-8")
        prev_jdir = os.environ.get("ED_JOURNAL_DIR")
        os.environ["ED_JOURNAL_DIR"] = str(jd_env)
        try:
            tr = rt.RouteTracker(_state(), journal_dir=None)
            n = tr.poll()
            ok(n == 2 and tr.state["bought_t"] == 8,
               "journal_dir=None — журнал найден через ED_JOURNAL_DIR")
            ok(rt.newest_journal_date() == "2026-12-29",
               "newest_journal_date по имени файла")
        finally:
            if prev_jdir is None:
                os.environ.pop("ED_JOURNAL_DIR", None)
            else:
                os.environ["ED_JOURNAL_DIR"] = prev_jdir

        # --- 16) resolve_buy_station (вердикт §8.2 В) ---
        loc = {"system": "HIP 97950", "station": "Chamberlain's Rest",
               "docked": True, "market_id": 128981216,
               "event": "Docked", "timestamp": "2026-12-29T12:00:00Z"}
        stations = [{"name": "Chamberlain's Rest", "id": 84792},
                    {"name": "Hausdorff Holdings", "id": 3221821696}]
        sid, status, info = rt.resolve_buy_station(loc, stations, "HIP 97950")
        ok(status == "ok" and sid == 84792,
           "id — id ЭТОГО источника (84792), НЕ MarketID журнала (128981216)")
        ok(info.get("market_id_journal") == 128981216,
           "MarketID журнала — только в info (доп. сверка)")
        sid2, status2, _ = rt.resolve_buy_station(
            {"system": "hip 97950", "station": "  chamberlain's REST ", "docked": True},
            stations, "HIP 97950")
        ok(status2 == "ok" and sid2 == 84792,
           "нормализация регистра/пробелов в ключе (имя, система)")
        sid3, status3, _ = rt.resolve_buy_station(
            {"system": "HIP 97950", "station": "Carvalho Deposits", "docked": True},
            stations, "HIP 97950")
        ok(status3 == "not_found" and sid3 is None,
           "станции нет в источнике (кейс Carvalho Deposits) — not_found")
        amb = [{"name": "Twin Port", "id": 1}, {"name": "Twin Port", "id": 2}]
        sid4, status4, info4 = rt.resolve_buy_station(
            {"system": "Sol", "station": "Twin Port", "docked": True}, amb, "Sol")
        ok(status4 == "ambiguous" and sid4 is None and len(info4["matches"]) == 2,
           "две станции с одним именем в ОДНОЙ системе — ambiguous, НЕ угадано")
        cross = [{"name": "Bunsen Platform", "system": "Sol", "id": 10},
                 {"name": "Bunsen Platform", "system": "Alpha Centauri", "id": 20}]
        sid5, status5, _ = rt.resolve_buy_station(
            {"system": "Sol", "station": "bunsen platform", "docked": True},
            cross, "Sol")
        ok(status5 == "ok" and sid5 == 10,
           "одноимённые станции в РАЗНЫХ системах — коллизии нет")
        sid6, status6, _ = rt.resolve_buy_station(None, stations, "HIP 97950")
        ok(status6 == "no_docked" and sid6 is None, "journal_loc отсутствует — no_docked")
        sid7, status7, _ = rt.resolve_buy_station(
            {"system": "HIP 97950", "station": "Chamberlain's Rest", "docked": False},
            stations, "HIP 97950")
        ok(status7 == "no_docked" and sid7 is None, "docked=False — no_docked")
        sid8, status8, _ = rt.resolve_buy_station(
            {"system": "Sirius", "station": "Chamberlain's Rest", "docked": True},
            stations, "HIP 97950")
        ok(status8 == "not_found" and sid8 is None,
           "станция журнала вне загруженного охвата — not_found")

    finally:
        for var, val in old_env.items():
            if val is None:
                os.environ.pop(var, None)
            else:
                os.environ[var] = val
        import shutil
        shutil.rmtree(tmp_root, ignore_errors=True)

    print("OK test_route_tracker: %d checks" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())