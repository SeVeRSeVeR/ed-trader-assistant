"""app/trade_engine.py — чистая логика поиска контрактов на перепродажу.

БЕЗ IO/сети/Qt (контракт night-06a §1.2): вход — структуры из data_layer,
выход — список TradeOffer. Ранжирование — отдельная rank_offers.

Семантика цен Spansh (зафиксирована в 06a риск-4, app-spec §4/§5.2):
  - buy_price = 0  → товар НЕ продаётся станцией (строка отбрасывается как
    источник покупки);
  - sell_price = 0 → станция не покупает товар (не цель продажи);
  - supply = 0 при buy_price > 0 → «неизвестно/∞», НЕ «нет товара»
    (иначе платиновая петля Sol +48,7 % — золотой кейс ТЗ — отвалится);
  - demand = 0 → «∞» (ограничения по спросу нет).
  volume = min(cargo_max, capital // buy_price, supply_A если >0 иначе ∞,
               demand_B если >0 иначе ∞).

Временная модель — ВСЕ параметры [ОЦЕНКА] (app-spec §5.3: прямых фактовых
таймингов в источниках проекта нет; в UI — пометка [оценка] и переопределение
из настроек через поля TradeConfig):
  - t_intra_min = 3.0 — перелёт между станциями ОДНОЙ системы. Основание:
    координат станций в проекте нет (06a риск-2), intra-модель v1 —
    единственная, поддержанная данными; 3 мин — середина интервала 2–4 мин,
    типичного для коротких внутри-системных плеч [ОЦЕНКА];
  - t_jump_min = 4.0 — прыжок+суперкруз+заправка; app-spec §5.3: ~3–5 мин
    на прыжок на средние дистанции;
  - t_dock_min = 3.0 — посадка/вылет/торговля; app-spec §5.3: ~2–4 мин;
  - sco_multiplier = 0.5 для плеч ≤ sco_threshold_ly = 15.0 ly — SCO
    сжимает короткие плечи (факт из game_mechanics/SCO, множитель — [ОЦЕНКА]);
  - scouting: +1.0 мин на станцию [ОЦЕНКА] (app-spec §5.3: «+1 т/станция»
    в источниках — опечатка, смысл — временная надбавка за разведку палов/цен).

Возраст данных (M2/M5, economy_update_cadence §4, FEATURE_SPEC M2):
  < 6 ч — 'fresh'; 6–24 ч — 'aged' («возможно устарело»);
  > 24 ч — 'stale' («устарело»); станция с битым market_update_time →
  'unknown'. max_price_age_h — жёсткий фильтр по возрасту (None = выкл).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.data_layer import MarketRow, StationInfo, _parse_ts

# --- пороги возраста данных (M2; economy_update_cadence §4) ---
FRESH_LIMIT_H = 6.0    # > 6 ч — «возможно устарело» (aged)
STALE_LIMIT_H = 24.0   # > 24 ч — «устарело» (stale)
# [ОЦЕНКА] CR-7: рынок станции не обновлялся дольше этого — пара не может
# считаться «свежей» независимо от свежести data_date (годовой рынок станции
# валиден по правилу 730 дней data_layer, но «свежие» для него — ложь).
MARKET_UPDATE_FRESH_LIMIT = timedelta(days=7)

# [ОЦЕНКА] надбавка за скаутинг, мин на станцию (app-spec §5.3).
SCOUTING_PENALTY_MIN = 1.0


@dataclass(frozen=True)
class TradeConfig:
    ship_name: str
    cargo_max_t: int                  # из ShipInfo
    pad_size: str                     # 'S'|'M'|'L' из ShipInfo
    capital_cr: int
    # --- временная модель [ОЦЕНКА], переопределяется из настроек (app-spec §5.3) ---
    t_intra_min: float = 3.0          # [ОЦЕНКА] перелёт между станциями одной системы
    t_jump_min: float = 4.0           # [ОЦЕНКА] прыжок+суперкруз+заправка
    t_dock_min: float = 3.0           # [ОЦЕНКА] посадка/вылет/торговля на станцию
    jump_range_ly: float = 15.0       # [ОЦЕНКА] дальность прыжка (межсистемные режимы)
    sco_multiplier: float = 0.5       # [ОЦЕНКА] SCO-множитель для плеч <= sco_threshold_ly
    sco_threshold_ly: float = 15.0
    scouting: bool = False            # +1 мин/станция [ОЦЕНКА]
    # --- фильтры (M3) ---
    max_hops: int | None = None       # v1 intra-system: hops всегда 0 (no-op)
    forbidden_symbols: frozenset[str] = frozenset()
    min_profit_cr: int = 0
    min_margin_pct: float = 0.0
    max_price_age_h: float | None = 6.0  # M2: старше -> offer отфильтровывается;
    #                                     None = не фильтровать (только маркер возраста)
    categories: frozenset[str] | None = None  # фильтр по category (fdev_commodity)
    # --- режим/горизонты (S1/S2) ---
    mode: str = "loops"               # 'from_station' | 'loops' (v1; 'enroute' отложен)
    home_station_id: int | None = None
    horizon_radius_ly: float | None = None  # v1: distance_ly=None, фильтр no-op


@dataclass(frozen=True)
class TradeOffer:
    buy_station_id: int
    buy_station_name: str
    buy_system_id64: int
    sell_station_id: int
    sell_station_name: str
    sell_system_id64: int
    symbol: str
    commodity_name: str
    category: str
    unit_margin_cr: int
    margin_pct: float
    volume_t: int
    profit_cr: int
    hops: int                # v1 intra-system: 0
    distance_ly: float | None  # v1 intra-system: None (координат нет)
    time_min: float
    cr_per_h: float
    legs: int                # 1 — «от станции», 2 — петля A→B→A
    data_age_h: float
    data_date: str
    source: str
    age_flag: str            # 'fresh' | 'aged' | 'stale' | 'unknown'


def estimate_time_min(legs: list[float | None], n_stops: int,
                      cfg: TradeConfig) -> float:
    """Оценка времени маршрута, мин (app-spec §5.3; все константы — [ОЦЕНКА]).

    legs: distance_ly каждой ноги (None = intra-system, координат нет).
    v1 (все ноги None): time = len(legs)*t_intra_min + n_stops*t_dock_min
    (+ n_stops*SCOUTING_PENALTY_MIN если cfg.scouting).
    Межсистемная нога (future): hops = ceil(dist/jump_range_ly);
    t_leg = hops*t_jump_min*(sco_multiplier если dist <= sco_threshold_ly
    иначе 1.0).
    """
    total = 0.0
    for dist in legs:
        if dist is None:
            total += cfg.t_intra_min
            continue
        hops = math.ceil(dist / cfg.jump_range_ly) if dist > 0 else 0
        leg_time = hops * cfg.t_jump_min
        if dist <= cfg.sco_threshold_ly:
            leg_time *= cfg.sco_multiplier
        total += leg_time
    total += n_stops * cfg.t_dock_min
    if cfg.scouting:
        total += n_stops * SCOUTING_PENALTY_MIN
    return total


def can_land(ship_pad: str, station: StationInfo) -> bool:
    """S → любой (палы известны); M → pads_medium or pads_large;
    L → только pads_large. Станция с pads_*=None → False (нельзя проверить
    → не садимся; предупреждение навешивает find_trades через on_warning)."""
    if station.pads_large is None or station.pads_medium is None \
            or station.pads_small is None:
        return False
    if ship_pad == "S":
        return True
    if ship_pad == "M":
        return bool(station.pads_medium) or bool(station.pads_large)
    if ship_pad == "L":
        return bool(station.pads_large)
    raise ValueError(f"Неизвестный класс палы корабля: {ship_pad!r} "
                     "(ожидается 'S', 'M' или 'L')")


def _market_age_h(st: StationInfo, now: datetime) -> float | None:
    """Возраст market_update_time станции, ч; None если метка не парсится."""
    mu = _parse_ts(st.market_update_time)
    if mu is None:
        return None
    return max(0.0, (now - mu).total_seconds() / 3600.0)


def _age_flag(age_h: float, buy_st: StationInfo, sell_st: StationInfo,
              now: datetime) -> str:
    """Флаг возраста пары по порогам 6/24 ч (CR-7): битый market_update_time
    станции -> 'unknown'; «свежей» пара не бывает, если рынок хоть одной из
    станций не обновлялся дольше MARKET_UPDATE_FRESH_LIMIT."""
    if not (buy_st.update_time_valid and sell_st.update_time_valid):
        return "unknown"
    if age_h < FRESH_LIMIT_H:
        flag = "fresh"
    elif age_h <= STALE_LIMIT_H:
        flag = "aged"
    else:
        flag = "stale"
    if flag == "fresh":
        for st in (buy_st, sell_st):
            mkt_age = _market_age_h(st, now)
            if mkt_age is not None and mkt_age >= MARKET_UPDATE_FRESH_LIMIT.total_seconds() / 3600.0:
                return "aged"
    return flag


def find_trades(rows: list[MarketRow], cfg: TradeConfig,
                stations: list[StationInfo],
                now: datetime | None = None,
                on_warning=None) -> list[TradeOffer]:
    """Ядро поиска, v1 — только intra-system (единственный, поддержанный
    данными: координат систем/станций нет, 06a риск-2). now=None →
    datetime.now(timezone.utc); в тестах передаётся фиксированное.

    Алгоритм (06a §1.2.1):
      1) станции: can_land(cfg.pad_size); pads_*=None → исключить + warning;
      2) buy-строки: buy_price>0, символ не запрещён, категория ок;
         sell-цели: sell_price>0 на ДРУГОЙ станции (A≠B) В ТОЙ ЖЕ системе
         (CR-5): межсистемные пары в v1 не поддерживаются — intra-модель
         времени посчитала бы межсистемный перелёт как intra-ногу и
         завысила CR/час; пара пропускается с warning «межсистемный
         маршрут не поддерживается в v1»;
      3) volume = min(cargo_max, capital//buy_price, supply_A|∞, demand_B|∞);
      4) unit_margin = sell_B - buy_A > 0; фильтры min_margin_pct/min_profit_cr;
      5) режимы: 'from_station' — buy-станция == home (legs=1, n_stops=2);
         'loops' — петля A→B→A (legs=2, n_stops=3; обратная нога пустая,
         profit одной прибыльной ноги; пары (A,B) и (B,A) — два offer'а);
         петли 3–5 станций отложены (06a §5);
      6) время: estimate_time_min([None]*legs, n_stops, cfg);
         cr_per_h = profit/time*60;
      7) data_age_h = now - min(data_date строк обеих станций) — консервативно,
         по САМОЙ СТАРОЙ дате пары (CR-7); age_flag по порогам 6/24 ч +
         возраст market_update_time станции (CR-7); битый market_update_time
         станции → 'unknown'; max_price_age_h — жёсткий фильтр (None = выкл);
      8) возврат — НЕотсортированный список; ранжирование — rank_offers.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    if cfg.mode not in ("from_station", "loops"):
        raise ValueError(f"Неизвестный режим поиска: {cfg.mode!r} "
                         "(ожидается 'from_station' или 'loops')")
    if cfg.mode == "from_station" and cfg.home_station_id is None:
        raise ValueError("mode='from_station' требует cfg.home_station_id")

    # 1) станции, на которые можно сесть
    landable: dict[int, StationInfo] = {}
    for st in stations:
        if st.pads_large is None and st.pads_medium is None \
                and st.pads_small is None:
            if on_warning is not None:
                on_warning(
                    f"Станция '{st.station_name}' (id {st.station_id}): "
                    "нет данных о палах (NULL) — исключена из поиска")
            continue
        if can_land(cfg.pad_size, st):
            landable[st.station_id] = st

    # 2) buy/sell индексы по станциям
    def _row_ok(r: MarketRow) -> bool:
        if r.symbol in cfg.forbidden_symbols:
            return False
        if cfg.categories is not None and r.category not in cfg.categories:
            return False
        return True

    buy_rows: dict[int, dict[str, MarketRow]] = {}
    sell_rows: dict[int, dict[str, MarketRow]] = {}
    for r in rows:
        if r.station_id not in landable or not _row_ok(r):
            continue
        if r.buy_price > 0:  # 0 = товар НЕ продаётся станцией
            buy_rows.setdefault(r.station_id, {})[r.symbol] = r
        if r.sell_price > 0:
            sell_rows.setdefault(r.station_id, {})[r.symbol] = r

    legs = 2 if cfg.mode == "loops" else 1
    n_stops = 3 if cfg.mode == "loops" else 2
    time_min = estimate_time_min([None] * legs, n_stops, cfg)

    offers: list[TradeOffer] = []
    cross_system_warned: set[tuple[int, int]] = set()
    for a_id, buys in buy_rows.items():
        if cfg.mode == "from_station" and a_id != cfg.home_station_id:
            continue
        a_st = landable[a_id]
        for b_id, sells in sell_rows.items():
            if b_id == a_id:  # same-station петли не считаются (app-spec §5.4)
                continue
            b_st = landable[b_id]
            if b_st.system_id64 != a_st.system_id64:
                # CR-5: межсистемные пары в v1 не поддерживаются (координат
                # нет; intra-модель времени исказила бы CR/час на порядки)
                pair = (min(a_id, b_id), max(a_id, b_id))
                if pair not in cross_system_warned:
                    cross_system_warned.add(pair)
                    if on_warning is not None:
                        on_warning(
                            f"Межсистемный маршрут '{a_st.station_name}' → "
                            f"'{b_st.station_name}' не поддерживается в v1 — "
                            "пара пропущена")
                continue
            for symbol, br in buys.items():
                sr = sells.get(symbol)
                if sr is None:
                    continue
                buy_price = br.buy_price
                # 3) объём
                volume = cfg.cargo_max_t
                volume = min(volume, cfg.capital_cr // buy_price)
                if br.supply > 0:
                    volume = min(volume, br.supply)
                if sr.demand > 0:
                    volume = min(volume, sr.demand)
                if volume <= 0:
                    continue
                # 4) маржа и фильтры
                unit_margin = sr.sell_price - buy_price
                if unit_margin <= 0:
                    continue
                margin_pct = unit_margin / buy_price * 100.0
                if margin_pct < cfg.min_margin_pct:
                    continue
                profit_cr = volume * unit_margin
                if profit_cr < cfg.min_profit_cr:
                    continue
                # 7) возраст данных: по САМОЙ СТАРОЙ дате пары (CR-7 —
                # консервативно; max показывал бы лучший случай из двух)
                dates = [_parse_ts(br.data_date), _parse_ts(sr.data_date)]
                oldest = min(d for d in dates if d is not None) if any(
                    d is not None for d in dates) else now
                data_age_h = max(0.0, (now - oldest).total_seconds() / 3600.0)
                if cfg.max_price_age_h is not None \
                        and data_age_h > cfg.max_price_age_h:
                    continue
                # max_hops: v1 intra-system hops=0 — фильтр no-op (M3)
                if cfg.max_hops is not None and 0 > cfg.max_hops:
                    continue
                offers.append(TradeOffer(
                    buy_station_id=a_id, buy_station_name=a_st.station_name,
                    buy_system_id64=br.system_id64,
                    sell_station_id=b_id, sell_station_name=b_st.station_name,
                    sell_system_id64=sr.system_id64,
                    symbol=symbol, commodity_name=br.commodity_name,
                    category=br.category,
                    unit_margin_cr=unit_margin, margin_pct=margin_pct,
                    volume_t=volume, profit_cr=profit_cr,
                    hops=0, distance_ly=None,
                    time_min=time_min,
                    cr_per_h=profit_cr / time_min * 60.0 if time_min > 0 else 0.0,
                    legs=legs,
                    data_age_h=data_age_h, data_date=br.data_date,
                    source=br.source,
                    age_flag=_age_flag(data_age_h, a_st, b_st, now),
                ))
    return offers


def rank_offers(offers: list[TradeOffer]) -> list[TradeOffer]:
    """Сортировка (S1 + M1): distance_ly ASC (None — в конце),
    cr_per_h DESC, profit_cr DESC. Ранжируем по CR/час, НЕ по absolute profit."""
    return sorted(offers, key=lambda o: (
        o.distance_ly is None,
        o.distance_ly if o.distance_ly is not None else 0.0,
        -o.cr_per_h,
        -o.profit_cr,
    ))