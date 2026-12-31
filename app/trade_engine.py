"""app/trade_engine.py — чистая логика поиска контрактов на перепродажу.

БЕЗ IO/сети/Qt (контракт night-06a §1.2): вход — структуры из data_layer,
выход — список TradeOffer. Ранжирование — отдельная rank_offers.

Семантика цен Spansh (зафиксирована в 06a риск-4, app-spec §4/§5.2;
DEF-024 — контракт 04-fix-consensus-addendum §2):
  - buy_price = 0  → товар НЕ продаётся станцией (строка отбрасывается как
    источник покупки);
  - sell_price = 0 → станция не покупает товар (не цель продажи);
  - supply = 0 И demand = 0 (явный) → рынок НЕ торгует товаром: buy-строка
    исключается безусловно, при любом значении галочки «Только в наличии»
    (DEF-024); число отсеянных buy-позиций возвращается через выходной
    аргумент stats (ключ def024_skipped_n — волна WM2-E);
  - supply = 0 сам по себе (demand неизвестен/None или > 0) → «неизвестно/∞»,
    НЕ «нет товара» (иначе платиновая петля Sol +48,7 % — золотой кейс ТЗ —
    отвалится); ограничивается только галочкой «Только в наличии»;
  - demand = 0 → «∞» (ограничения по спросу нет); demand = None —
    «неизвестно», НЕ ноль (правило DEF-024 на None не срабатывает).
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

from app.data_layer import (MarketRow, StationInfo, _is_update_time_valid,
                            _parse_ts)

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
    # вердикт §1.6: контрабанда. False (дефолт, ВЫКЛ жёстко) — пары с товаром
    # из запрещённых станции ПРОДАЖИ отсеиваются; товар со статусом «неизвестно»
    # (список станции None) НЕ отсеивается, а помечается (offer.contraband).
    # True — запрещённая пара остаётся в выдаче с явной пометкой.
    allow_prohibited: bool = False
    min_profit_cr: int = 0
    min_margin_pct: float = 0.0
    max_price_age_h: float | None = 6.0  # M2: старше -> offer отфильтровывается;
    #                                     None = не фильтровать (только маркер возраста)
    categories: frozenset[str] | None = None  # фильтр по category (fdev_commodity)
    # --- режим/горизонты (S1/S2) ---
    mode: str = "loops"               # 'from_station' | 'loops' (v1; 'enroute' отложен)
    home_station_id: int | None = None
    horizon_radius_ly: float | None = None  # v1: distance_ly=None, фильтр no-op
    strict_stock: bool = False        # True: покупка только при supply/stock > 0
                                      # (0 — нет на складе, не «бесконечно»)
    strict_demand: bool = False       # True: явный demand=0 не считается ∞
                                      # (None — неизвестный спрос — остаётся ∞);
                                      # False — прежний контракт (0 = ∞)


ANOMALY_MARGIN_PCT = 100.0


# --- контрабанда (вердикт этапа 01 §1.6; FIX-3 QA-plan-02-r1) --------------
CONTRABAND_OK = "ok"                # список запрещёнок станции продажи есть,
                                    # товара в нём нет
CONTRABAND_PROHIBITED = "prohibited"  # товар ∈ запрещённых станции продажи
CONTRABAND_UNKNOWN = "unknown"      # списка у станции нет (None — например,
                                    # EDSM-путь): «неизвестно» ≠ «чисто»


def _prohibited_set(st: dict) -> frozenset[str] | None:
    """Запрещённые товары станции из схемы кэша региона
    (`prohibited_commodities`: список строк — fetch_region.py:597–608 /
    quick_check normalize) -> frozenset в нижнем регистре. None/отсутствие/
    не-список -> None («неизвестно» — вердикт §1.6.2)."""
    prov = st.get("prohibited_commodities") if isinstance(st, dict) else None
    if not isinstance(prov, (list, tuple)):
        return None
    return frozenset(str(x).strip().lower() for x in prov if str(x).strip())


def contraband_status(prov: frozenset[str] | None, symbol: str,
                      commodity_name: str) -> str:
    """Статус пары по запрещёнкам СТАНЦИИ ПРОДАЖИ (вердикт §1.6.2):
    prov=None -> CONTRABAND_UNKNOWN (отсутствие списка ≠ разрешение);
    symbol или имя товара ∈ списка -> CONTRABAND_PROHIBITED; иначе OK.
    Сравнение по и symbol, и имени, без учёта регистра: в `prohibitedCommodities`
    дампа Spansh могут прийти имена, а symbol товара — его же FDEV-символ."""
    if prov is None:
        return CONTRABAND_UNKNOWN
    for key in (symbol, commodity_name):
        k = str(key or "").strip().lower()
        if k and k in prov:
            return CONTRABAND_PROHIBITED
    return CONTRABAND_OK


def is_anomalous_margin(margin_pct: float) -> bool:
    """Аномально высокая маржа (>= ANOMALY_MARGIN_PCT % — товар удвоил цену).
    Пометка в UI «проверить в игре»: такие спреды часто сопровождаются нулевым
    фактическим сбытом или выбросами сторонних баз."""
    return float(margin_pct) >= ANOMALY_MARGIN_PCT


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
                on_warning=None,
                stats: dict | None = None) -> list[TradeOffer]:
    """Ядро поиска, v1 — только intra-system (единственный, поддержанный
    данными: координат систем/станций нет, 06a риск-2). now=None →
    datetime.now(timezone.utc); в тестах передаётся фиксированное.
    stats — выходной dict (WM2-E): число buy-позиций, отсеянных DEF-024,
    под ключом def024_skipped_n (без отсева ключа нет — потребитель читает
    через .get(..., 0)).

    Алгоритм (06a §1.2.1):
      1) станции: can_land(cfg.pad_size); pads_* все NULL → допустить без
         проверки палы + warning через on_warning (как v2: цены у таких
         станций есть, а палы просто неизвестны источнику — решение
         пользователя 2026-12-28; раньше станция выбрасывалась целиком);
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

    # 1) станции, на которые можно сесть (или у которых палы неизвестны)
    landable: dict[int, StationInfo] = {}
    for st in stations:
        if st.pads_large is None and st.pads_medium is None \
                and st.pads_small is None:
            # Палы неизвестны источнику — допускаем (семантика v2), но честно
            # предупреждаем: посадочную проверку игрок делает в игре. Сам
            # предикат can_land для pads_*=None по-прежнему False.
            landable[st.station_id] = st
            if on_warning is not None:
                # WM-UX-C1 P2-1 (находки UX-1 F1 / UX-2 P2-UX2-F2): глосс
                # термина + следствие, как в v2-строках; подстрока «допущена
                # без проверки палы» сохранена — запинена в
                # test_search_pads_scope_fix.py:97 и test_trade_engine.py:330.
                on_warning(
                    f"Станция '{st.station_name}' (id {st.station_id}): "
                    "нет данных о палах (посадочных площадках) — допущена "
                    "без проверки палы; корабль может не сесть")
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
                # DEF-024 (контракт 04 §2): рынок не торгует товаром —
                # остаток 0 И явный нулевой спрос; независимо от значения
                # галочки. demand=None — «неизвестно», правило молчит
                _bd = br.demand
                if br.supply == 0 and _bd is not None and _bd == 0:
                    if stats is not None:
                        stats["def024_skipped_n"] = \
                            stats.get("def024_skipped_n", 0) + 1
                    continue
                if cfg.strict_stock and br.supply == 0:
                    continue  # strict_stock: товара на складе продавца 0 — не купить
                if br.supply > 0:
                    volume = min(volume, br.supply)
                if sr.demand > 0:
                    volume = min(volume, sr.demand)
                if cfg.strict_demand and sr.demand == 0:
                    continue  # явный нулевой спрос — товар на этой станции не сбыт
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
    cr_per_h DESC, profit_cr DESC. Ранжируем по CR/час, НЕ по absolute profit.

    ВНИМАНИЕ: ранжир ТОЛЬКО для v1 (intra-system). Для межзвёздной выдачи v2
    («Лучшие контракты от текущей точки») есть отдельный ранжир
    rank_interstellar_offers — risk R16 night-11: 'distance first' похоронил
    бы выгодные дальние маршруты под дешёвыми соседними."""
    return sorted(offers, key=lambda o: (
        o.distance_ly is None,
        o.distance_ly if o.distance_ly is not None else 0.0,
        -o.cr_per_h,
        -o.profit_cr,
    ))


# ============================================================================
# v2 — межзвёздный ранжиг (спека v2 «Лучшие контракты от текущей точки»,
# docs/interstellar-spec.md §2 слой 2/§3.2; дизайн night-11 D3).
#
# Контракт модуля НЕ меняется: без IO/сети/Qt, чистая логика над структурами.
# Вход — РАСПАРСЕННЫЙ региональный кэш tools/sync/fetch_region.py (схема — в
# его docstring): {"meta": {...}, "anchor": {"name","coords"},
# "systems": [{"name","coords","distance_ly","stations":[{...commodities}]}]}.
# Файл на диск не читается — загрузка/парсинг зона ответственности вызывающей
# стороны (интеграция — задача B).
#
# Отличия от v1 (осознанные, D3.1–D3.3):
#   - пары ТОЛЬКО межзвёздные: покупка в системе якоря, продажа в другой
#     системе радиуса; intra-пары остаются зоной v1 (find_trades);
#   - время — петля A→B→A через estimate_time_min([dist, dist], 3, cfg)
#     (функция v1 уже поддерживает межзвёздные ноги: hops=ceil(dist/jump),
#     SCO-множитель на плечах ≤ sco_threshold_ly, t_dock/scouting);
#     обратняя нога пустая — прибыль одной прибыльной ноги (семантика loops);
#   - ранжир — отдельный rank_interstellar_offers (cr_per_h DESC; R16);
#   - возраст данных — из региональных снимков (data_date/market_update_time
#     станций кэша), НЕ из latest.txt (R6);
#   - палы: если данных о палах станции НЕТ (landing_pads=None — EDSM-кэш
#     их не отдаёт) — станция НЕ исключается (постановка A3: «pad, если
#     данные есть»), а-warning'ится; если данные есть — can_land v1;
#   - система якоря/координаты: distance берётся из кэша (distance_ly) или
#     считается 3D-евклидом по coords якоря и системы; координат нет —
#     система пропускается с warning (не делить на ноль);
#   - входные структуры НЕ мутируются (D3.4 п.10).
# distanceToArrival станций в v2.0 НЕ используется (риск R5 night-11:
# расширение схемы ed.db — отдельная задача; в кэше EDSM его нет).
# ============================================================================

@dataclass(frozen=True)
class InterstellarOffer:
    """Offer межзвёздного контракта v2. Поля системы НЕсут в TradeOffer v1 —
    здесь обязательны (постановка A3): buy/sell_system_name; id64 может быть
    None (вариант (б) EDSM-кэша id64 не содержит)."""
    buy_station_id: int | None
    buy_station_name: str
    buy_system_name: str
    buy_system_id64: int | None
    sell_station_id: int | None
    sell_station_name: str
    sell_system_name: str
    sell_system_id64: int | None
    symbol: str
    commodity_name: str
    category: str
    unit_margin_cr: int
    margin_pct: float
    volume_t: int
    profit_cr: int
    hops: int
    distance_ly: float
    time_min: float
    cr_per_h: float
    legs: int                # 2 — петля якорь→система→якорь
    data_age_h: float
    data_date: str
    source: str
    age_flag: str            # 'fresh' | 'aged' | 'stale' | 'unknown'
    # контрабанда (вердикт §1.6): 'ok' | 'prohibited' (явная метка при
    # allow_prohibited=True; при False такие пары отсеиваются) | 'unknown'
    # (список запрещёнок станции продажи отсутствует — «неизвестно» ≠ «чисто»)
    contraband: str = CONTRABAND_OK


def _v2_station_info(st: dict, system_id64: int | None, source_tag: str,
                     now: datetime) -> StationInfo:
    """Станция регионального кэша -> StationInfo (переиспользование can_land
    и _age_flag v1). Палы: landing_pads dict {large/medium/small: bool|None}
    или None (нет данных)."""
    pads = st.get("landing_pads")
    if isinstance(pads, dict):
        p_large, p_medium, p_small = (pads.get("large"), pads.get("medium"),
                                      pads.get("small"))
    else:
        p_large = p_medium = p_small = None
    mkt_upd = st.get("market_update_time")
    data_date = st.get("data_date") or ""
    sid = st.get("id")
    return StationInfo(
        station_id=sid if isinstance(sid, int) else 0,
        system_id64=system_id64 if isinstance(system_id64, int) else 0,
        station_name=str(st.get("name") or "?"),
        station_type=st.get("type") if isinstance(st.get("type"), str) else None,
        pads_large=p_large, pads_medium=p_medium, pads_small=p_small,
        market_update_time=mkt_upd if isinstance(mkt_upd, str) else None,
        update_time_valid=_is_update_time_valid(
            mkt_upd if isinstance(mkt_upd, str) else None,
            data_date or None, now),
        data_date=data_date, source=source_tag,
        verified_at="",
    )


def _v2_distance(anchor_coords, sysrec) -> float | None:
    """Дистанция якорь→система, ly: distance_ly кэша или 3D-евклид coords.
    None — не вычислима (нет координат)."""
    d = sysrec.get("distance_ly")
    if isinstance(d, (int, float)):
        return float(d)
    coords = sysrec.get("coords")
    if anchor_coords and isinstance(coords, dict) \
            and all(isinstance(coords.get(k), (int, float))
                    for k in ("x", "y", "z")):
        return math.sqrt(sum((anchor_coords[k] - coords[k]) ** 2
                             for k in ("x", "y", "z")))
    return None


def find_interstellar_offers(region_cache: dict, cfg: TradeConfig,
                             now: datetime | None = None,
                             on_warning=None,
                             include_intra: bool = False,
                             stats: dict | None = None) -> list[InterstellarOffer]:
    """Межзвёздный ранжиг v2: лучшие продажи из системы якоря в системы
    радиуса. now=None -> datetime.now(timezone.utc); в тестах — фиксированное.
    stats — выходной dict (WM2-E): число buy-позиций, отсеянных DEF-024,
    под ключом def024_skipped_n (без отсева ключа нет — .get(..., 0)).

    Вход — региональный кэш (см. заголовок секции). Алгоритм:
      1) guard: cfg.jump_range_ly <= 0 -> ValueError; пустой кэш/systems -> [];
      2) якорь: cache["anchor"] (name/coords); система якоря из systems —
         источники покупки. cfg.home_station_id: если задан и совпадает со
         station id кэша — только эта станция; если не совпадает — warning и
         покупка из ВСЕХ станций якоря (id-пространства кэша и ed.db могут
         не совпадать — вариант (б) EDSM);
      3) палы buy/sell-станций: данные есть -> can_land(cfg.pad_size);
         данных нет -> пропуск + warning (один на станцию);
      4) целевые системы: name != имя якоря; distance (distance_ly или 3D
         coords); нет координат -> warning (один на систему) + пропуск;
         радиус: cfg.horizon_radius_ly (если задан) — dist <= радиус;
      5) hops = ceil(dist / jump_range_ly); cfg.max_hops — фильтр по hops;
      6) время петли: estimate_time_min([dist, dist], 3, cfg) — v1-функция
         (SCO-множитель на коротких плечах включён, как в v1);
      7) пары commodity: buy_price>0 на buy-станции, sell_price>0 на
         sell-станции; volume = min(cargo_max, capital//buy, supply_A|инф,
         demand_B|инф) — семантика v1 (0 = «инф/неизвестно», НЕ «нет»);
         unit_margin = sell - buy > 0; фильтры min_margin_pct/min_profit_cr/
         forbidden_symbols (по symbol)/categories (по category; пустая
         category при активном фильтре не проходит); контрабанда (вердикт
         §1.6): товар из prohibited_commodities станции ПРОДАЖИ отсеивается
         при cfg.allow_prohibited=False; список станции None -> пометка
         offer.contraband='unknown' (отсева нет);
      8) возраст: data_age_h = now - min(data_date buy/sell станций)
         (консервативно, как CR-7); cfg.max_price_age_h — жёсткий фильтр;
         age_flag — пороги 6/24 ч + market_update_time станций (_age_flag v1);
      9) возврат — НЕотсортированный список; ранжир — rank_interstellar_offers.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    if cfg.jump_range_ly <= 0:
        raise ValueError("jump_range_ly должен быть > 0 (получено %s)"
                         % cfg.jump_range_ly)
    if not isinstance(region_cache, dict):
        raise ValueError("region_cache должен быть словарём (схема кэша "
                         "fetch_region)")
    systems = region_cache.get("systems")
    if not isinstance(systems, list) or not systems:
        return []
    anchor = region_cache.get("anchor") or {}
    anchor_name = anchor.get("name")
    anchor_coords = anchor.get("coords")
    if not isinstance(anchor_coords, dict):
        anchor_coords = None
    meta = region_cache.get("meta") or {}
    source_tag = "region:%s" % (meta.get("source") or "cache")

    if not anchor_name:
        if on_warning is not None:
            on_warning("региональный кэш без имени якоря — поиск невозможен")
        return []

    def warn(msg: str) -> None:
        if on_warning is not None:
            on_warning(msg)

    # 2) система якоря + станции покупки
    anchor_sys = next((s for s in systems
                       if isinstance(s, dict) and s.get("name") == anchor_name),
                      None)
    if anchor_sys is None:
        warn("система якоря '%s' отсутствует в кэше региона — станций "
             "покупки нет" % anchor_name)
        return []
    anchor_id64 = anchor_sys.get("id64")
    buys_by_station: dict[str, tuple[StationInfo, dict[str, dict]]] = {}
    pads_warned: set[str] = set()
    for st in anchor_sys.get("stations") or []:
        if not isinstance(st, dict) or not st.get("name"):
            continue
        info = _v2_station_info(st, anchor_id64, source_tag, now)
        pads = st.get("landing_pads")
        if not isinstance(pads, dict):
            if st["name"] not in pads_warned:
                pads_warned.add(st["name"])
                # UX-A1 (вердикт 05 §2а): глосс термина + торговое следствие
                # («корабль может не сесть») в экранной строке; подстрока
                # «нет данных о палах» сохранена — запинена в тестах.
                warn("Станция '%s' (якорь): нет данных о палах (посадочных "
                     "площадках) — допущена в расчёт без проверки; корабль "
                     "может не сесть" % st["name"])
        elif not can_land(cfg.pad_size, info):
            continue
        coms = {}
        for c in st.get("commodities") or []:
            if isinstance(c, dict):
                coms[str(c.get("symbol") or c.get("name") or "")] = c
        buys_by_station[str(st["name"])] = (info, coms)
    if cfg.home_station_id is not None:
        picked = {k: v for k, v in buys_by_station.items()
                  if v[0].station_id == cfg.home_station_id}
        if not picked:
            warn("домашняя станция id=%s не найдена в кэше региона — "
                 "покупка из всех станций якоря '%s'"
                 % (cfg.home_station_id, anchor_name))
        else:
            buys_by_station = picked
    if not buys_by_station:
        return []

    offers: list[InterstellarOffer] = []
    coord_warned: set[str] = set()
    for sysrec in systems:
        if not isinstance(sysrec, dict):
            continue
        s_name = sysrec.get("name")
        if not s_name or (s_name == anchor_name and not include_intra):
            continue  # intra-пары якоря — по умолчанию зона v1 (find_trades);
                      # include_intra=True (режим «Только система якоря») включает
                      # сделки между разными станциями самой системы якоря
        dist = 0.0 if s_name == anchor_name else _v2_distance(anchor_coords, sysrec)
        if dist is None:
            if s_name not in coord_warned:
                coord_warned.add(s_name)
                warn("Система '%s': координаты отсутствуют — нога не "
                     "считается, пара пропущена" % s_name)
            continue
        if cfg.horizon_radius_ly is not None and dist > cfg.horizon_radius_ly:
            continue
        if dist <= 1e-9:
            legs: list[float | None] = [None, None]
            hops = 0
        else:
            hops = math.ceil(dist / cfg.jump_range_ly)
            legs = [dist, dist]
        if cfg.max_hops is not None and hops > cfg.max_hops:
            continue
        time_min = estimate_time_min(legs, 3, cfg)
        s_id64 = sysrec.get("id64")
        for st in sysrec.get("stations") or []:
            if not isinstance(st, dict) or not st.get("name"):
                continue
            sell_info = _v2_station_info(st, s_id64, source_tag, now)
            sell_prov = _prohibited_set(st)   # вердикт §1.6: запрещёнки сбыта
            pads = st.get("landing_pads")
            if isinstance(pads, dict) and not can_land(cfg.pad_size, sell_info):
                continue
            sells = {}
            for c in st.get("commodities") or []:
                if isinstance(c, dict):
                    sells[str(c.get("symbol") or c.get("name") or "")] = c
            for b_name, (buy_info, buy_coms) in buys_by_station.items():
                if s_name == anchor_name and b_name == st["name"]:
                    continue  # та же станция: покупка и продажа на месте не маршрут
                for symbol, bc in buy_coms.items():
                    sc_row = sells.get(symbol)
                    if sc_row is None:
                        continue
                    buy_price = int(bc.get("buy_price") or 0)
                    sell_price = int(sc_row.get("sell_price") or 0)
                    if buy_price <= 0 or sell_price <= 0:
                        continue  # семантика v1: 0 = не продаётся/не покупается
                    if symbol in cfg.forbidden_symbols:
                        continue
                    # контрабанда (вердикт §1.6.2): товар из запрещённых
                    # станции ПРОДАЖИ — отсев при allow_prohibited=False;
                    # «неизвестно» (None) — пометка, не отсев
                    contr = contraband_status(sell_prov, symbol,
                                              str(sc_row.get("name") or symbol))
                    if contr == CONTRABAND_PROHIBITED \
                            and not cfg.allow_prohibited:
                        continue
                    category = str(bc.get("category") or "")
                    if cfg.categories is not None and category not in cfg.categories:
                        continue
                    supply = int(bc.get("supply") or 0)
                    # DEF-024 (контракт 04 §2): строка покупки — bc; sc_row —
                    # строка ПРОДАЖИ, в правило не входит. demand читаем
                    # сырым: None — «неизвестно» (правило молчит)
                    _bd = bc.get("demand")
                    if (supply == 0 and _bd is not None
                            and int(_bd or 0) == 0):
                        if stats is not None:
                            stats["def024_skipped_n"] = \
                                stats.get("def024_skipped_n", 0) + 1
                        continue  # рынок не торгует товаром
                    raw_dem = sc_row.get("demand")
                    demand = int(raw_dem or 0)
                    if cfg.strict_demand and raw_dem is not None and demand == 0:
                        continue  # явный demand=0: спроса нет (None — неизвестен, ∞)
                    if cfg.strict_stock and supply == 0:
                        continue  # strict_stock: остаток на складе продавца = 0
                    volume = cfg.cargo_max_t
                    volume = min(volume, cfg.capital_cr // buy_price)
                    if supply > 0:
                        volume = min(volume, supply)
                    if demand > 0:
                        volume = min(volume, demand)
                    if volume <= 0:
                        continue
                    unit_margin = sell_price - buy_price
                    if unit_margin <= 0:
                        continue
                    margin_pct = unit_margin / buy_price * 100.0
                    if margin_pct < cfg.min_margin_pct:
                        continue
                    profit_cr = volume * unit_margin
                    if profit_cr < cfg.min_profit_cr:
                        continue
                    dates = [_parse_ts(buy_info.data_date or None),
                             _parse_ts(sell_info.data_date or None)]
                    oldest = min(d for d in dates if d is not None) if any(
                        d is not None for d in dates) else now
                    data_age_h = max(0.0, (now - oldest).total_seconds() / 3600.0)
                    if cfg.max_price_age_h is not None \
                            and data_age_h > cfg.max_price_age_h:
                        continue
                    offers.append(InterstellarOffer(
                        buy_station_id=buy_info.station_id or None,
                        buy_station_name=buy_info.station_name,
                        buy_system_name=anchor_name,
                        buy_system_id64=anchor_id64
                        if isinstance(anchor_id64, int) else None,
                        sell_station_id=sell_info.station_id or None,
                        sell_station_name=sell_info.station_name,
                        sell_system_name=s_name,
                        sell_system_id64=s_id64 if isinstance(s_id64, int)
                        else None,
                        symbol=symbol,
                        commodity_name=str(bc.get("name") or symbol),
                        category=category,
                        unit_margin_cr=unit_margin, margin_pct=margin_pct,
                        volume_t=volume, profit_cr=profit_cr,
                        hops=hops, distance_ly=dist,
                        time_min=time_min,
                        cr_per_h=profit_cr / time_min * 60.0
                        if time_min > 0 else 0.0,
                        legs=2,
                        data_age_h=data_age_h,
                        data_date=buy_info.data_date or "",
                        source=source_tag,
                        contraband=contr,
                        age_flag=_age_flag(data_age_h, buy_info, sell_info,
                                           now),
                    ))
    return offers


def rank_interstellar_offers(offers: list[InterstellarOffer]
                             ) -> list[InterstellarOffer]:
    """Ранжир v2 (R16 night-11): cr_per_h DESC, profit_cr DESC, hops ASC,
    distance_ly ASC. Ранжир v1 rank_offers ('distance first') здесь НЕ
    применяется — похоронил бы выгодные дальние маршруты."""
    return sorted(offers, key=lambda o: (
        -o.cr_per_h,
        -o.profit_cr,
        o.hops,
        o.distance_ly,
    ))


def find_area_offers(region_cache: dict, cfg: TradeConfig,
                     area_mode: str = "system", area_jumps: int = 3,
                     now: datetime | None = None,
                     on_warning=None,
                     stats: dict | None = None) -> list[InterstellarOffer]:
    """Поиск выгодных сделок НЕ от покупок в якоре, а ЛЮБЫХ пар станций A→B
    внутри выбранного охвата вокруг системы-якоря:
      - 'system' — в системе якоря (сделки между разными станциями, hops=0);
      - 'radius' — в радиусе cfg.horizon_radius_ly от якоря (любые станции);
      - 'jumps' — в пределах area_jumps прыжков от якоря (ceil(d_якорь / jump_range)).
    stats — выходной dict (WM2-E): число buy-позиций, отсеянных DEF-024,
    под ключом def024_skipped_n (без отсева ключа нет — .get(..., 0)).

    cfg.home_station_id (DEF-001): сужает ТОЛЬКО сторону покупки — точка
    ЗАКУПКИ (контракт §8.2 «Закупка только на …»); sells_by_sym строится по
    полному охвату — сторона продажи НЕ сужается. Промаш id — warning +
    покупка из всех станций охвата (как find_interstellar_offers).

    Рейс ОДНОСТОРОННИЙ «купил в A → продал в B» (legs=1), без выдуманного
    обратного плеча: time_min = estimate_time_min([dist_AB или None], 2, cfg)
    (перелёт плеча + 2×t_dock_min на закупку и посадку/продажу; [ОЦЕНКА]).
    o.hops / o.distance_ly — прыжки и дистанция плеча покупка→продажа.
    cfg.max_hops («Макс. прыжков до цели») ограничивает плечо A→B.
    Объём/прибыль/фильтры — контракт v2 (трюм, капитал, остаток/спрос,
    strict_stock/strict_demand, возраст data_date по CR-7). Контрабанда
    (вердикт §1.6): запрещёнки станции ПРОДАЖИ отсеиваются при
    cfg.allow_prohibited=False; список станции None -> offer.contraband=
    'unknown' (отсева нет).
    """
    if now is None:
        now = datetime.now(timezone.utc)
    if cfg.jump_range_ly <= 0:
        raise ValueError("jump_range_ly должен быть > 0")
    if area_mode not in ("system", "radius", "jumps"):
        raise ValueError("area_mode должен быть system|radius|jumps")
    if not isinstance(region_cache, dict):
        return []
    systems = region_cache.get("systems") or []
    if not systems:
        return []
    anchor = region_cache.get("anchor") or {}
    anchor_name = anchor.get("name")
    anchor_coords = anchor.get("coords") if isinstance(anchor.get("coords"), dict) else None
    meta = region_cache.get("meta") or {}
    source_tag = "region:%s" % (meta.get("source") or "cache")

    def warn(msg: str) -> None:
        if on_warning is not None:
            on_warning(msg)

    scope_sys = []
    for sysrec in systems:
        if not isinstance(sysrec, dict) or not sysrec.get("name"):
            continue
        if sysrec["name"] == anchor_name:
            scope_sys.append(sysrec)
            continue
        if area_mode == "system":
            continue
        d_anchor = _v2_distance(anchor_coords, sysrec)
        if d_anchor is None:
            continue
        if area_mode == "radius":
            rad = cfg.horizon_radius_ly
            if rad is None or d_anchor <= float(rad) + 1e-6:
                scope_sys.append(sysrec)
        else:
            j_anchor = max(1, math.ceil(d_anchor / cfg.jump_range_ly)) \
                if d_anchor > 1e-9 else 0
            if j_anchor <= max(0, int(area_jumps)):
                scope_sys.append(sysrec)
    if not scope_sys:
        return []

    # Явный warning о системах БЕЗ coords (вердикт 05 §2(б) кол.1 п.4,
    # UX2-07/UX3-01): такая система входит в охват по distance_ly, но
    # межзвёздные пары с ней молча отсеивались (контракт плеча требует
    # dict coords). Warning — про КООРДИНАТЫ СИСТЕМЫ (не про станции):
    # станционное предупреждение о палах другой темы и не дублирует его.
    # В охвате «system» межзвёздных пар нет вовсе — warning не нужен.
    if area_mode in ("radius", "jumps"):
        no_coords = [s["name"] for s in scope_sys
                     if not isinstance(s.get("coords"), dict)]
        if no_coords:
            more = (" (и ещё %d)" % (len(no_coords) - 1)
                    if len(no_coords) > 1 else "")
            warn("Система «%s»%s: нет координат в кэше региона — "
                 "межзвёздные пары с %s не считались; синхронизируйте "
                 "регион, чтобы кэш получил координаты."
                 % (no_coords[0], more,
                    "ней" if len(no_coords) == 1 else "ними"))

    stations_area = []
    pads_warned: set[str] = set()
    for sysrec in scope_sys:
        s_id64 = sysrec.get("id64")
        for st in sysrec.get("stations") or []:
            if not isinstance(st, dict) or not st.get("name"):
                continue
            info = _v2_station_info(st, s_id64, source_tag, now)
            pads = st.get("landing_pads")
            if not isinstance(pads, dict):
                if st["name"] not in pads_warned:
                    pads_warned.add(st["name"])
                    # UX-A1 (вердикт 05 §2а): глосс термина + торговое
                    # следствие («корабль может не сесть») в экранной строке;
                    # подстрока «нет данных о палах» сохранена — запинена
                    # в тестах.
                    warn("Станция '%s': нет данных о палах (посадочных "
                         "площадках) — допущена в расчёт без проверки; "
                         "корабль может не сесть" % st["name"])
            elif not can_land(cfg.pad_size, info):
                continue
            coms = {}
            for c in st.get("commodities") or []:
                if isinstance(c, dict):
                    coms[str(c.get("symbol") or c.get("name") or "")] = c
            stations_area.append((sysrec, info, coms, _prohibited_set(st)))
    if len(stations_area) < 2:
        return []
    # DEF-001: сужение ТОЛЬКО стороны покупки по cfg.home_station_id
    # (контракт §8.2 «Закупка только на …» — точка ЗАКУПКИ); sells_by_sym
    # строится по ПОЛНОМУ stations_area — сторона продажи НЕ сужается.
    # Промаш id (станция в кэше-резолве, но вне текущего охвата — edge
    # §8.4.4) — warning + покупка из всех станций охвата (консистентно с
    # промах-контрактом find_interstellar_offers).
    buy_stations_area = stations_area
    if cfg.home_station_id is not None:
        picked = [t for t in stations_area
                  if t[1].station_id == cfg.home_station_id]
        if picked:
            buy_stations_area = picked
        else:
            warn("домашняя станция id=%s не найдена в охватах — покупка из "
                 "всех станций охвата" % cfg.home_station_id)
    sells_by_sym: dict[str, list[tuple]] = {}
    max_sell_by_sym: dict[str, int] = {}
    for sysrec, info, coms, prov in stations_area:
        for symbol, row in coms.items():
            sell_p = int(row.get("sell_price") or 0)
            if sell_p <= 0 or symbol in cfg.forbidden_symbols:
                continue
            # контрабанда (вердикт §1.6.2): отсев по запрещёнкам станции
            # ПРОДАЖИ при allow_prohibited=False; «неизвестно» — пометка
            contr = contraband_status(prov, symbol,
                                      str(row.get("name") or symbol))
            if contr == CONTRABAND_PROHIBITED and not cfg.allow_prohibited:
                continue
            raw_dem = row.get("demand")
            demand = int(raw_dem or 0)
            if cfg.strict_demand and raw_dem is not None and demand == 0:
                continue
            sells_by_sym.setdefault(symbol, []).append(
                (info.station_id, info.station_name, sysrec.get("name"),
                 sysrec.get("id64"), sysrec.get("coords"), sell_p, demand,
                 info, contr))
    for symbol, lst in sells_by_sym.items():
        lst.sort(key=lambda x: x[5], reverse=True)
        max_sell_by_sym[symbol] = lst[0][5]

    offers: list[InterstellarOffer] = []
    dist_cache: dict = {}
    for b_sys, b_info, b_coms, _b_prov in buy_stations_area:
        good_buys = []
        for symbol, bc in b_coms.items():
            buy_p = int(bc.get("buy_price") or 0)
            if buy_p <= 0 or symbol not in sells_by_sym or symbol in cfg.forbidden_symbols:
                continue
            cat = str(bc.get("category") or "")
            if cfg.categories is not None and cat not in cfg.categories:
                continue
            supply = int(bc.get("supply") or 0)
            # DEF-024 (контракт 04 §2): строка покупки — bc; demand читаем
            # сырым (None — «неизвестно», правило молчит)
            _bd = bc.get("demand")
            if (supply == 0 and _bd is not None
                    and int(_bd or 0) == 0):
                if stats is not None:
                    stats["def024_skipped_n"] = \
                        stats.get("def024_skipped_n", 0) + 1
                continue  # рынок не торгует товаром — в покупку не берём
            if cfg.strict_stock and supply == 0:
                continue
            if min(cfg.cargo_max_t, cfg.capital_cr // buy_p) <= 0:
                continue  # капитала не хватает хотя бы на 1 т
            if max_sell_by_sym[symbol] <= buy_p:
                continue  # ни на одном рынке области нет маржи по этой закупке
            good_buys.append((symbol, bc, buy_p, supply, cat))
        for symbol, bc, buy_p, supply, cat in good_buys:
            b_id64 = b_sys.get("id64")
            b_coords = b_sys.get("coords")
            for (_sid, _sname_st, s_sys_name, s_id64, s_coords,
                 sell_p, demand, s_info, s_contr) in sells_by_sym[symbol]:
                if s_info.station_id == b_info.station_id and s_sys_name == b_sys.get("name"):
                    continue
                if sell_p <= buy_p:
                    continue  # дальше в списке по убыванию цены только ниже
                vol = min(cfg.cargo_max_t, cfg.capital_cr // buy_p)
                if supply > 0:
                    vol = min(vol, supply)
                if demand > 0:
                    vol = min(vol, demand)
                if vol <= 0:
                    continue
                unit_margin = sell_p - buy_p
                margin_pct = unit_margin / buy_p * 100.0
                if margin_pct < cfg.min_margin_pct:
                    continue
                profit_cr = vol * unit_margin
                if profit_cr < cfg.min_profit_cr:
                    continue
                if b_sys.get("name") == s_sys_name:
                    dist_ab = 0.0
                    hops_ab = 0
                    time_min = estimate_time_min([None], 2, cfg)
                else:
                    dk = (b_id64 if isinstance(b_id64, int) else id(b_sys),
                          s_id64 if isinstance(s_id64, int) else (s_id64, str(s_sys_name)))
                    dist_ab = dist_cache.get(dk)
                    if dist_ab is None:
                        if not (isinstance(b_coords, dict) and isinstance(s_coords, dict)):
                            continue
                        try:
                            dist_ab = math.sqrt(sum(
                                (float(b_coords[k]) - float(s_coords[k])) ** 2
                                for k in ("x", "y", "z")))
                        except (KeyError, TypeError, ValueError):
                            continue
                        dist_cache[dk] = dist_ab
                    hops_ab = max(1, math.ceil(dist_ab / cfg.jump_range_ly)) \
                        if dist_ab > 1e-9 else 0
                    time_min = estimate_time_min([dist_ab], 2, cfg)
                if cfg.max_hops is not None and hops_ab > cfg.max_hops:
                    continue
                dates = [_parse_ts(b_info.data_date or None),
                         _parse_ts(s_info.data_date or None)]
                oldest = min(d for d in dates if d is not None) if any(
                    d is not None for d in dates) else now
                data_age_h = max(0.0, (now - oldest).total_seconds() / 3600.0)
                if cfg.max_price_age_h is not None and data_age_h > cfg.max_price_age_h:
                    continue
                offers.append(InterstellarOffer(
                    buy_station_id=b_info.station_id or None,
                    buy_station_name=b_info.station_name,
                    buy_system_name=str(b_sys.get("name") or ""),
                    buy_system_id64=b_id64 if isinstance(b_id64, int) else None,
                    sell_station_id=s_info.station_id or None,
                    sell_station_name=s_info.station_name,
                    sell_system_name=str(s_sys_name or ""),
                    sell_system_id64=s_id64 if isinstance(s_id64, int) else None,
                    symbol=symbol, commodity_name=str(bc.get("name") or symbol),
                    category=cat, unit_margin_cr=unit_margin, margin_pct=margin_pct,
                    volume_t=vol, profit_cr=profit_cr, hops=hops_ab,
                    distance_ly=dist_ab, time_min=time_min,
                    cr_per_h=profit_cr / time_min * 60.0 if time_min > 0 else 0.0,
                    legs=1, data_age_h=data_age_h,
                    data_date=b_info.data_date or "", source=source_tag,
                    contraband=s_contr,
                    age_flag=_age_flag(data_age_h, b_info, s_info, now)))
    return offers