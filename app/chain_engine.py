"""app/chain_engine.py — chain-builder фичи «Сложные маршруты» (цепочки лег).

Основание: docs/complex-routes-spec.md (§1–§4, решения пользователя 1–10),
_expert_reports/night-13-algo-feasibility.md (§1 формализация, §3 модель
времени, §4 фильтры/риски). ЧИСТЫЙ слой: без сети/UI/Qt; вход — распарсенный
региональный кэш (формат tools/sync/fetch_region.py: {"meta","anchor",
"systems":[{"name","coords","distance_ly","stations":[{"id","name",
"landing_pads","market_update_time","data_date","commodities"}]}]}),
выход — список ChainOffer, отранжированных выбранным критерием.

ФИКСИРОВАННЫЙ ИНТЕРФЕЙС (часть D кодит против него — имена не менять):
ChainConfig, ChainLeg, ChainOffer, build_chains(region, cfg, now).

Решения (фиксация; подробности — в отчёте _expert_reports/night-14-exec-C.md):
- n_legs = ОБЩЕЕ число лег (2..10), ВКЛЮЧАЯ лега возврата: при closed=True
  цепочка = (n_legs−1) торговых лег + лега ВОЗВРАТА (step n_legs, терминал —
  станция якоря); при closed=False — n_legs торговых лег, лега возврата нет.
  Если последняя торговая лега уже завершается в якоре — лега возврата НЕ
  добавляется (петля уже замкнута; лега anchor->anchor недопустима, app-spec
  §5.4), finished_at_anchor=True; closed=True и n_legs<2 -> ValueError;
- якорь = станция anchor_station_id (станция покупки лега 1 — решение 9
  спеки); станция не найдена в кэше -> [];
- ребро P->Q допустимо, если P != Q (лег всегда между РАЗНЫМИ станциями,
  app-spec §5.4); та же система -> intra (distance_ly=None, hops=0, время
  t_intra); разные системы -> у обеих систем есть coords и 3D-евклид
  <= jump_range_ly (нет coords -> ребро исключено); товар: buy_price > 0
  в P, sell_price > 0 в Q, sell - buy > 0 (семантика нулей v1); объём =
  min(cargo_max, capital//buy, supply|инф, demand|инф) (v1: 0 = «неизвестно/∞»);
- capital_{i+1} = capital_i + profit_i (леги не независимы);
- фильтры на каждом ребре: forbidden_symbols; возраст цен (парный возраст по
  САМОЙ СТАРОЙ дате, CR-7; max_price_age_h — жёсткий фильтр); палы (данные
  есть -> can_land v1; landing_pads=None -> допуск — решение исполнителя A);
  min_profit_cr на торговую лега (на лега возврата НЕ распространяется);
  контрабанда (вердикт §1.6): товар из prohibited_commodities станции
  ПРОДАЖИ леги (target; для легги возврата — якорь) отсеивается при
  allow_prohibited=False; список станции None -> ChainLeg.contraband=
  'unknown' (отсева нет);
- время леги: estimate_time_min v1 ([dist], 1 остановка) — перелёт
  (hops*t_jump, SCO x0.5 на плечах <= 15 ly) + t_dock НА КАЖДОЙ леге
  (решение 5 спеки); в ChainConfig нет SCO-полей — адаптер TradeConfig
  использует дефолты v1;
- closed: лега возврата = ЛУЧШИЙ загруженный вариант (макс. прибыль;
  убыточное плечо видно как есть — решение 3 спеки, прибыль не скрывать);
  если в якоре нечего продавать — порожний возврат (profit 0, age_flag
  «unknown», note «порожний возврат»); если якорь геометрически недостижим
  из последней станции (dist > jump_range или нет coords) — цепочка
  truncated, truncation_note «возврат в якорь невозможен»;
- обрыв (нет допустимых продолжений): truncated=True, note «продолжений нет»;
  continue_with_best=True -> достраивание лучшим доступным (рёбра margin == 0,
  «near-zero»; отрицательные маржи в best-available НЕ входят); лега помечена
  note «продолжено с лучшим доступным»;
- N5 (вечерний batch 2026-12-29, волна C): топливо лега и динамическая
  дальность по кораблю. Топливо — алгебраическая инверЦИЯ СУЩЕСТВУЮЩЕЙ
  формулы дальности (app/jump_range.py:296-297, EDCD/coriolis
  Calculations.js): fuel(range) = fuelmul*(range*mass/optmass)^fuelpower,
  r = dist/hops (leg_fuel_t); ChainLeg.fuel_t / ChainOffer.total_fuel_t —
  [ОЦЕНКА] (масса без internal-модулей, GAPS ED-22(б) — расход занижен).
  При ChainConfig.ship движок резолвит FSD/массу/топливо через публичные
  функции app.jump_range (чтение data/ НЕ дублируется) и для гружёных лег
  проверяет laden-дальность одного прыжка (масса пустого + объём лега,
  r = dist/hops): превышение — лега не строится, лега возврата — обрыв
  «возврат в якорь невозможен». Данных корабля нет — честный фолбэк:
  fuel_t=None (UI показывает «н/д», не ноль), дальность — константа
  jump_range_ly. Суперкруз/внутрисистемный полёт топливо НЕ моделируют
  (формулы расхода в проекте нет — GAPS); SCO-дозаправка не моделируется.
- поиск: beam search по графу станций (ширина BEAM_WIDTH=64, отбор по
  частичному счёту критерия); жадный — частный случай ширины 1;
- time_budget: цепочки с total_time_min > бюджета исключаются из выдачи
  (beam дополнительно отсекает состояния, превысившие бюджет, на середине);
- ранжирование: сначала ПОЛНЫЕ цепочки (по критерию), затем truncated
  (тоже по критерию); ограничение — top_n.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone

from app.data_layer import _parse_ts
from app.trade_engine import (_age_flag, _v2_station_info, TradeConfig,
                              can_land, contraband_status, estimate_time_min,
                              _prohibited_set, CONTRABAND_OK,
                              CONTRABAND_PROHIBITED)

_CRITERIA = frozenset({"cr_per_h", "profit", "time_budget"})
BEAM_WIDTH = 64          # ~50–100 кандидатов на шаг (постановка задачи C)

NOTE_NO_CONTINUATIONS = "продолжений нет"
NOTE_CONTINUE_BEST = "продолжено с лучшим доступным"
NOTE_NO_RETURN = "возврат в якорь невозможен"
NOTE_EMPTY_RETURN = "порожний возврат"


# ------------------------------------------------------------------ модель

@dataclass(frozen=True)
class ChainConfig:
    anchor_station_id: int          # станция покупки лега 1 (якорь возврата петли)
    n_legs: int = 2                 # общее число лег 2..10 (включая лега возврата при closed=True)
    closed: bool = True             # True = строгая петля (финал = anchor_station_id)
    criterion: str = "cr_per_h"     # "cr_per_h" | "profit" | "time_budget"
    time_budget_min: float | None = None  # для criterion="time_budget"
    cargo_max_t: float = 30.0
    capital_cr: float = 10_000_000.0
    pad_size: str | None = None     # "S"/"M"/"L" или None
    max_price_age_h: float | None = None
    forbidden_symbols: frozenset[str] = frozenset()
    allow_prohibited: bool = False    # вердикт §1.6: товар из запрещённых
    # станции ПРОДАЖИ леги отсеивается при False; «неизвестно» (список
    # станции None) — пометка ChainLeg.contraband='unknown', не отсев
    continue_with_best: bool = False # True = достраивать с лучшим доступным при обрыве
    min_profit_cr: float = 0.0       # порог прибыли на каждую лега (0 = выкл)
    jump_range_ly: float = 15.0
    t_jump_min: float = 4.0
    t_intra_min: float = 3.0
    t_dock_min: float = 3.0          # НА КАЖДОЙ леге
    top_n: int = 10                  # сколько лучших цепочек вернуть
    strict_stock: bool = False       # True: лег покупки только при stock/supply>0
    strict_demand: bool = False      # True: явный demand=0 лег не допускается
    # N5 (волна C): корабль для топлива и laden-дальности лег. Имя резолвится
    # через app.jump_range.resolve_ship (ключ coriolis / имя ed_commons / id);
    # None — топливо не оценивается (fuel_t=None), дальность только
    # константа jump_range_ly. Расширение контракта (имена не меняются).
    ship: str | None = None
    mass_empty_t: float | None = None  # масса пустого корабля (т): фит
    # (fit_engine.power_stats.mass_total_t); None — оценка coriolis
    # (hullMass + 7 стандартных модулей, internal-модули НЕ учтены)
    # E3-A (2027-01-02): СПРАВОЧНАЯ CR-стоимость топлива (не входит в
    # ранжирование/прибыль/бюджет): fuel_price_cr_per_t — ТОЛЬКО явный
    # ввод пользователя (приоритет); use_fuel_price_estimate — опционная
    # оценка FUEL_PRICE_ESTIMATE_CR_PER_T (~50 CR/т, услуга «Refuel»
    # портов, varies по станциям; заправка от звезды бесплатна). Ни того,
    # ни другого — ChainOffer.fuel_cost_cr=None (честно, НЕ ноль).
    fuel_price_cr_per_t: float | None = None
    use_fuel_price_estimate: bool = False


@dataclass(frozen=True)
class ChainLeg:
    step: int                 # 1..n; при closed лега n — возврат в якорь
    system_name: str
    station_id: int | None
    station_name: str
    symbol: str
    commodity_name: str
    buy_price: int
    sell_price: int
    volume_t: float
    unit_margin_cr: int
    profit_cr: int
    hops: int
    distance_ly: float | None # None = intra-системная лега
    time_min: float
    data_age_h: float
    age_flag: str             # fresh/aged/stale (пороги как в v1)
    data_date: str
    source: str
    note: str | None          # например «продолжено с лучшим доступным»
    # контрабанда леги (вердикт §1.6): 'ok' | 'prohibited' (явная метка при
    # allow_prohibited=True; при False такие пары отсеиваются в _make_leg/
    # _return_leg) | 'unknown' (список запрещёнок станции продажи отсутствует)
    contraband: str = CONTRABAND_OK
    # N5: топливо леги (т) — [ОЦЕНКА]: алгебраическая инверсия формулы
    # дальности прыжка (leg_fuel_t, источник — app/jump_range.py:296-297).
    # None — intra-системная лега (перелёта нет) либо данные корабля
    # недоступны (UI честно показывает «н/д», не ноль)
    fuel_t: float | None = None


@dataclass(frozen=True)
class ChainOffer:
    legs: tuple[ChainLeg, ...]           # лег 1..n; при closed лега n — возврат в якорь
    total_profit_cr: int
    total_time_min: float
    cr_per_h: float
    jumps_total: int
    systems_count: int
    chain_age_h: float
    finished_at_anchor: bool             # True при closed
    truncated: bool                      # цепочка оборвана (недостижим n_legs)
    truncation_note: str | None          # «продолжений нет» / «продолжено с лучшим доступным»
    # N5: суммарное топливо всех лег (т) — сумма ChainLeg.fuel_t (intra-леги
    # дают 0); None — данные корабля недоступны (топливо не оценивается)
    total_fuel_t: float | None = None
    # E3-A (2027-01-02): СПРАВОЧНАЯ CR-стоимость топлива (total_fuel_t ×
    # цена): только при явной цене пользователя ('user', приоритет) либо
    # включённой оценке ('estimate'); None — цена не задана (честно
    # «неизвестно», не ноль). С прибылью товара и ранжированием НЕ
    # смешивается.
    fuel_cost_cr: float | None = None
    fuel_cost_source: str | None = None  # 'user' | 'estimate' | None


# ------------------------------------------------------------------ граф

class _Node:
    __slots__ = ("key", "name", "system", "station_id", "info", "coms",
                 "edges", "zero_edges", "prohibited")


class _Graph:
    """Узлы — станции кэша; рёбра предрассчитаны (нормальные margin>0 и
    zero-рёбра margin==0 для режима «лучшим доступным»); дистанции систем
    — 3D-евклид по coords, соседства через сеточный бакет jump_range."""

    __slots__ = ("nodes", "sys_coords", "jump_range", "near",
                 "stations_by_system", "_dist_cache")

    def __init__(self, nodes, sys_coords, jump_range):
        self.nodes = nodes
        self.sys_coords = sys_coords
        self.jump_range = jump_range
        self._dist_cache = {}
        self.stations_by_system: dict = {}
        for node in nodes.values():
            self.stations_by_system.setdefault(node.system, []).append(node)
        for lst in self.stations_by_system.values():
            lst.sort(key=lambda n: n.key)
        self.near = self._build_near()

    def _build_near(self):
        cell = self.jump_range
        buckets: dict = {}
        for name, coords in self.sys_coords.items():
            if coords is None:
                continue
            bkey = (math.floor(coords["x"] / cell),
                    math.floor(coords["y"] / cell),
                    math.floor(coords["z"] / cell))
            buckets.setdefault(bkey, []).append(name)
        near: dict = {}
        for name, coords in self.sys_coords.items():
            if coords is None:
                near[name] = []
                continue
            bx = math.floor(coords["x"] / cell)
            by = math.floor(coords["y"] / cell)
            bz = math.floor(coords["z"] / cell)
            hits = []
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for other in buckets.get((bx + dx, by + dy, bz + dz), ()):
                            if other == name:
                                continue
                            if _euclid(coords, self.sys_coords[other]) \
                                    <= self.jump_range:
                                hits.append(other)
            near[name] = sorted(hits)
        return near

    def dist(self, a_key, b_key):
        """(dist_ly, hops) или None — недостижимо. Та же система -> (None, 0)."""
        a_sys = self.nodes[a_key].system
        b_sys = self.nodes[b_key].system
        if a_sys == b_sys:
            return (None, 0)
        ck = (a_sys, b_sys) if a_sys <= b_sys else (b_sys, a_sys)
        if ck in self._dist_cache:
            return self._dist_cache[ck]
        result = None
        ca = self.sys_coords.get(a_sys)
        cb = self.sys_coords.get(b_sys)
        if ca is not None and cb is not None:
            d = _euclid(ca, cb)
            if d <= self.jump_range:
                hops = math.ceil(d / self.jump_range) if d > 0 else 0
                result = (d, hops)
        self._dist_cache[ck] = result
        return result


class _Context:
    __slots__ = ("graph", "anchor", "cfg", "now", "adapter", "source_tag",
                 "fuel")

    def __init__(self, graph, anchor, cfg, now, adapter, source_tag,
                 fuel=None):
        self.graph = graph
        self.anchor = anchor
        self.cfg = cfg
        self.now = now
        self.adapter = adapter
        self.source_tag = source_tag
        # N5: (fsd_entry, mass_empty_t, fuel_available_t) или None — данные
        # корабля для топлива/laden-дальности (_resolve_fuel_data)
        self.fuel = fuel


class _State:
    __slots__ = ("key", "capital", "legs", "profit", "time", "relaxed")

    def __init__(self, key, capital, legs, profit, time, relaxed):
        self.key = key
        self.capital = capital
        self.legs = legs
        self.profit = profit
        self.time = time
        self.relaxed = relaxed


def _euclid(a, b):
    return math.sqrt((a["x"] - b["x"]) ** 2 + (a["y"] - b["y"]) ** 2
                     + (a["z"] - b["z"]) ** 2)


def _coords_of(coords):
    if isinstance(coords, dict) and all(
            isinstance(coords.get(k), (int, float))
            and not isinstance(coords[k], bool) for k in ("x", "y", "z")):
        return {"x": float(coords["x"]), "y": float(coords["y"]),
                "z": float(coords["z"])}
    return None


def _build_nodes(region: dict, cfg: ChainConfig, now: datetime):
    """Станции кэша -> (nodes, sys_coords). Палы: данные есть -> can_land v1;
    landing_pads=None -> допуск (решение исполнителя A). Станции без
    commodities отбрасываются (узлом быть не могут)."""
    nodes: dict = {}
    sys_coords: dict = {}
    for sysrec in region.get("systems") or []:
        if not isinstance(sysrec, dict):
            continue
        s_name = sysrec.get("name")
        if not s_name:
            continue
        s_name = str(s_name)
        sys_coords[s_name] = _coords_of(sysrec.get("coords"))
        s_id64 = sysrec.get("id64")
        s_id64 = s_id64 if isinstance(s_id64, int) else None
        for st in sysrec.get("stations") or []:
            if not isinstance(st, dict) or not st.get("name"):
                continue
            info = _v2_station_info(st, s_id64, "region", now)
            pads = st.get("landing_pads")
            if cfg.pad_size and isinstance(pads, dict) \
                    and not can_land(cfg.pad_size, info):
                continue
            coms = {}
            for c in st.get("commodities") or []:
                if not isinstance(c, dict):
                    continue
                symbol = str(c.get("symbol") or c.get("name") or "")
                if not symbol or symbol in cfg.forbidden_symbols:
                    continue
                coms[symbol] = {
                    "name": str(c.get("name") or symbol),
                    "buy_price": int(c.get("buy_price") or 0),
                    "sell_price": int(c.get("sell_price") or 0),
                    "supply": int(c.get("supply") or 0),
                    "demand": int(c.get("demand") or 0),
                    "demand_strict_zero": (c.get("demand") is not None
                                           and int(c.get("demand") or 0) == 0),
                }
            if not coms:
                continue
            node = _Node()
            node.key = (s_name, str(st["name"]))
            node.name = str(st["name"])
            node.system = s_name
            node.station_id = st.get("id")
            node.info = info
            node.prohibited = _prohibited_set(st)   # вердикт §1.6
            node.coms = coms
            node.edges = []
            node.zero_edges = []
            nodes[node.key] = node
    return nodes, sys_coords


def _build_edges(graph: _Graph, cfg: ChainConfig,
                 stats: dict | None = None) -> None:
    """Рёбра всех узлов: нормальные (margin > 0) и zero-рёбра (margin == 0,
    «near-zero» для continue_with_best). Максимально возможный объём без
    ограничения по капиталу (capital только уменьшает) <= 0 -> ребро мёртвое,
    в граф не попадает. stats — выходной dict (WM2-E): число отсечённых
    DEF-024 позиций под ключом def024_skipped_n (без отсева ключа нет)."""
    for node in sorted(graph.nodes.values(), key=lambda n: n.key):
        buyables = sorted(sym for sym, c in node.coms.items()
                          if c["buy_price"] > 0)
        if not buyables:
            continue
        target_systems = [node.system] + graph.near.get(node.system, [])
        for t_sys in target_systems:
            for target in graph.stations_by_system.get(t_sys, []):
                if target.key == node.key:
                    continue
                pair = graph.dist(node.key, target.key)
                if pair is None:
                    continue
                dist, hops = pair
                for symbol in buyables:
                    bc = node.coms[symbol]
                    tc = target.coms.get(symbol)
                    if tc is None or tc["sell_price"] <= 0:
                        continue
                    margin = tc["sell_price"] - bc["buy_price"]
                    if margin > 0:
                        bucket = node.edges
                    elif margin == 0:
                        bucket = node.zero_edges
                    else:
                        continue
                    # DEF-024 (контракт 04 §2): demand buy-строки — через
                    # готовый флаг demand_strict_zero (построитель): None не
                    # свёрнут в ноль, правило срабатывает только на явном 0
                    if bc["supply"] == 0 and bc.get("demand_strict_zero"):
                        if stats is not None:
                            stats["def024_skipped_n"] = \
                                stats.get("def024_skipped_n", 0) + 1
                        continue  # рынок не торгует товаром — лег невозможна
                    if cfg.strict_stock and bc["supply"] == 0:
                        continue  # нет остатка на складе продавца — лег невозможна
                    vmax = cfg.cargo_max_t
                    if bc["supply"] > 0:
                        vmax = min(vmax, bc["supply"])
                    if tc["demand"] > 0:
                        vmax = min(vmax, tc["demand"])
                    if cfg.strict_demand and tc.get("demand_strict_zero"):
                        continue  # строгий спрос: явный demand=0 лег не строит
                    if vmax <= 0:
                        continue
                    bucket.append((target.key, symbol, bc["name"],
                                   bc["buy_price"], tc["sell_price"],
                                   bc["supply"], tc["demand"], dist, hops))


# ------------------------------------------------------------------ механика леги

def _volume(capital: float, cargo: float, buy_price: int,
            supply: int, demand: int) -> float:
    """Объём леги (семантика v1: supply/demand 0 = «неизвестно/∞»);
    buy_price > 0 гарантирован вызывающей стороной."""
    v = min(cargo, capital // buy_price)
    if supply > 0:
        v = min(v, supply)
    if demand > 0:
        v = min(v, demand)
    return v


def leg_fuel_t(dist_ly, hops, mass_t, fsd_params) -> float | None:
    """Топливо лега (т) — алгебраическая инверЦИЯ формулы дальности прыжка
    (app/jump_range.py:296-297, EDCD/coriolis Calculations.js):

        range = (fuel / fuelmul) ** (1 / fuelpower) * optmass / mass
        =>    fuel  = fuelmul * (range * mass / optmass) ** fuelpower

    Для лега с `hops` прыжками длина одного прыжка r = dist_ly / hops;
    результат — СУММАРНОЕ топливо всех прыжков лега (hops * fuel(r)).
    None (честно, не ноль): intra-системная лега (dist_ly=None или hops<=0 —
    перелёта нет); невалидные входные данные (dist_ly<=0, mass_t<=0,
    fuelmul/fuelpower/optmass <= 0, отсутствующие ключи fsd_params).
    [ОЦЕНКА]: масса лега — оценка (internal-модули не учитываются,
    GAPS ED-22(б)) -> расход занижен (оптимистичное смещение); суперкруз
    и внутрисистемный полёт топливо НЕ моделируют.
    fsd_params — запись FSD с полями fuelmul/fuelpower/optmass
    (app.jump_range.resolve_fsd)."""
    try:
        dist = float(dist_ly)
        n = int(hops)
        mass = float(mass_t)
        fm = float(fsd_params["fuelmul"])
        fp = float(fsd_params["fuelpower"])
        om = float(fsd_params["optmass"])
    except (KeyError, TypeError, ValueError):
        return None
    if dist <= 0 or n <= 0 or mass <= 0 or fm <= 0 or fp <= 0 or om <= 0:
        return None
    r = dist / n
    return n * fm * (r * mass / om) ** fp


# ------------------------------------------------------------------ E3-A:
# цена топлива (2027-01-02, research заказа)

# Оценочная цена станционного топлива — СПРАВОЧНЫЙ учёт CR-издержек
# перелётов (заказ E3-A). ФАКТ (research 2027-01-02): в Elite Dangerous
# топливо на докупку продаётся службой «Refuel» портов (есть не у всех);
# средняя цена ~50 CR/тонну, ВАРИРУЕТСЯ по станциям (местное предложение/
# спрос водорода); заправка от звезды fuel scoop'ом БЕСПЛАТНА.
# Источник: https://elite-dangerous.fandom.com/wiki/Fuel (доступ
# 2027-01-02): «The average price of fuel is roughly 50 CR per metric ton.
# Prices vary based on location as well as the supply and demand of
# hydrogen fuel at that location.» В данных проекта цены топлива НЕТ
# (ed.db: Hydrogen Fuel — торговый commodity, не топливо корабля).
FUEL_PRICE_ESTIMATE_CR_PER_T = 50.0
FUEL_PRICE_SOURCE = ("https://elite-dangerous.fandom.com/wiki/Fuel "
                     "(доступ 2027-01-02)")


def resolve_fuel_cost_cr(total_fuel_t, fuel_price_cr_per_t=None,
                         use_estimate=False):
    """(fuel_cost_cr, fuel_cost_source) — СПРАВОЧНАЯ CR-стоимость топлива
    total_fuel_t тонн (в прибыль/ранжирование НЕ входит).

    Приоритет: ЯВНАЯ цена пользователя ('user') > включённая оценка
    FUEL_PRICE_ESTIMATE_CR_PER_T ('estimate', opt-in) > ничего. Ноль по
    умолчанию ЗАПРЕЩЁН: нет цены и нет флага либо нет данных о топливе —
    (None, None): честное «неизвестно», не ноль."""
    if total_fuel_t is None:
        return None, None
    if fuel_price_cr_per_t is not None:
        return float(total_fuel_t) * float(fuel_price_cr_per_t), "user"
    if use_estimate:
        return (float(total_fuel_t) * FUEL_PRICE_ESTIMATE_CR_PER_T,
                "estimate")
    return None, None


def _resolve_fuel_data(cfg: ChainConfig):
    """N5: данные корабля для топлива и laden-дальности лег —
    (fsd_entry, mass_empty_t, fuel_available_t) или None (корабль не задан /
    данные coriolis недоступны — честный фолбэк: топливо «н/д», дальность
    только константа jump_range_ly). Источники — ТОЛЬКО публичные функции
    app.jump_range (resolve_ship / resolve_fsd / compute_jump_range);
    чтение data/ здесь НЕ дублируется."""
    if not cfg.ship:
        return None
    try:
        from app import jump_range as _jr
        _key, ship_data, _display = _jr.resolve_ship(cfg.ship)
        defaults = (ship_data.get("defaults") or {}).get("standard")
        if not isinstance(defaults, list) \
                or len(defaults) != len(_jr.SLOT_GROUPS):
            return None
        fsd_entry = _jr.resolve_fsd(defaults[_jr.FSD_GROUP_INDEX])
        res = _jr.compute_jump_range(cfg.ship,
                                     mass_override_t=cfg.mass_empty_t)
        mass = (float(cfg.mass_empty_t)
                if cfg.mass_empty_t is not None else float(res.mass_t))
        if mass <= 0:
            return None
        return fsd_entry, mass, float(res.fuel_available_t)
    except Exception:  # noqa: BLE001 — нет данных корабля -> фолбэк без топлива
        return None


def _laden_range_ly(fuel_data, mass_t) -> float | None:
    """N5: дальность ОДНОГО прыжка при массе mass_t — та же методика laden
    (jump_range.compute_laden_jump_range: масса пустого корабля + груз),
    через jump_range.jump_range_from_fsd. None — данных нет / расчёт
    невалиден (проверку дальности в этом случае не выполняем)."""
    if fuel_data is None:
        return None
    fsd_entry, _mass_empty, fuel_available = fuel_data
    try:
        from app import jump_range as _jr
        return _jr.jump_range_from_fsd(fsd_entry, float(mass_t),
                                       fuel_available)
    except Exception:  # noqa: BLE001
        return None


def _pair_age_h(buy_info, sell_info, now: datetime) -> float:
    """Парный возраст по САМОЙ СТАРОЙ дате (CR-7, как в v1/v2)."""
    dates = [_parse_ts(buy_info.data_date or None),
             _parse_ts(sell_info.data_date or None)]
    parsed = [d for d in dates if d is not None]
    oldest = min(parsed) if parsed else now
    return max(0.0, (now - oldest).total_seconds() / 3600.0)


def _make_leg(ctx: _Context, node, target, symbol, cname, buy, sell,
              supply, demand, capital, dist, hops, step, note):
    """ChainLeg из данных ребра при текущем капитале (объём/прибыль/возраст/
    время). Возвращает (leg, capital_after) или None (объём/возраст/порог)."""
    cfg = ctx.cfg
    volume = _volume(capital, cfg.cargo_max_t, buy, supply, demand)
    if volume <= 0:
        return None
    margin = sell - buy
    profit = int(round(volume * margin))
    if profit < cfg.min_profit_cr:
        return None
    age_h = _pair_age_h(node.info, target.info, ctx.now)
    if cfg.max_price_age_h is not None and age_h > cfg.max_price_age_h:
        return None
    # контрабанда леги (вердикт §1.6): сбыт — на СТАНЦИИ ПРОДАЖИ (target);
    # запрещёнка отсеивается при allow_prohibited=False, «неизвестно» — метка
    contr = contraband_status(target.prohibited, symbol, cname)
    if contr == CONTRABAND_PROHIBITED and not cfg.allow_prohibited:
        return None
    # N5: laden-дальность гружёного лега + топливо ([ОЦЕНКА]). ctx.fuel —
    # (fsd_entry, масса пустого, доступное топливо) или None (фолбэк).
    fuel_t = None
    if ctx.fuel is not None and dist is not None and hops > 0:
        mass_loaded = ctx.fuel[1] + float(volume)
        laden_r = _laden_range_ly(ctx.fuel, mass_loaded)
        if laden_r is not None and dist / hops > laden_r + 1e-9:
            return None  # гружёный корабль прыжок не вытягивает (r > laden)
        fuel_t = leg_fuel_t(dist, hops, mass_loaded, ctx.fuel[0])
    return (ChainLeg(
        step=step, system_name=target.system, station_id=target.station_id,
        station_name=target.name, symbol=symbol, commodity_name=cname,
        buy_price=buy, sell_price=sell, volume_t=float(volume),
        unit_margin_cr=margin, profit_cr=profit, hops=hops,
        distance_ly=dist, time_min=estimate_time_min([dist], 1, ctx.adapter),
        data_age_h=age_h,
        age_flag=_age_flag(age_h, node.info, target.info, ctx.now),
        data_date=node.info.data_date or "", source=ctx.source_tag,
        note=note, contraband=contr, fuel_t=fuel_t), capital + profit)


def _expand(ctx: _Context, node, capital: float, step: int,
            note: str | None):
    """Все нормальные продолжения леги из node при капитале capital."""
    out = []
    for (tkey, symbol, cname, buy, sell, supply, demand, dist,
         hops) in node.edges:
        made = _make_leg(ctx, node, ctx.graph.nodes[tkey], symbol, cname,
                         buy, sell, supply, demand, capital, dist, hops,
                         step, note)
        if made is not None:
            out.append((made[0], tkey, made[1]))
    return out


def _best_zero_extension(ctx: _Context, node, capital: float, step: int):
    """«Лучшим доступным» (continue_with_best): лучшее zero-рёбро (margin == 0,
    near-zero) — единственное продолжение, минимум хофов, затем ключ станции."""
    best = None
    for (tkey, symbol, cname, buy, sell, supply, demand, dist,
         hops) in node.zero_edges:
        made = _make_leg(ctx, node, ctx.graph.nodes[tkey], symbol, cname,
                         buy, sell, supply, demand, capital, dist, hops,
                         step, NOTE_CONTINUE_BEST)
        if made is None:
            continue
        cand = (hops, tkey)
        if best is None or cand < best[0]:
            best = (cand, made, tkey)
    if best is None:
        return None
    return best[1][0], best[2], best[1][1]


def _return_leg(ctx: _Context, node, capital: float, dist: float | None,
                hops: int):
    """Лега возврата в якорь (closed): лучший загруженный вариант (макс.
    прибыль; убыток НЕ скрывается — решение 3 спеки); нечего продавать в
    якоре -> порожний возврат. min_profit_cr НЕ применяется (лега принудительная)."""
    cfg = ctx.cfg
    anchor = ctx.anchor
    age_h = _pair_age_h(node.info, anchor.info, ctx.now)
    age_ok = cfg.max_price_age_h is None or age_h <= cfg.max_price_age_h
    best = None
    if age_ok:
        for symbol in sorted(node.coms):
            bc = node.coms[symbol]
            if bc["buy_price"] <= 0:
                continue
            ac = anchor.coms.get(symbol)
            if ac is None or ac["sell_price"] <= 0:
                continue
            # контрабанда леги возврата (вердикт §1.6): сбыт — в ЯКОРЕ
            contr = contraband_status(anchor.prohibited, symbol,
                                      str(ac.get("name") or symbol))
            if contr == CONTRABAND_PROHIBITED and not cfg.allow_prohibited:
                continue  # запрещёнка якоря — символ не кандидат сбыта
            volume = _volume(capital, cfg.cargo_max_t, bc["buy_price"],
                             bc["supply"], ac["demand"])
            if volume <= 0:
                continue
            margin = ac["sell_price"] - bc["buy_price"]
            profit = int(round(volume * margin))
            cand = (profit, symbol)
            if best is None or cand > best[0]:
                best = (cand, symbol, bc, ac, volume, margin, profit, contr)
    # N5: топливо лег возврата ([ОЦЕНКА]): порожний возврат — по массе
    # пустого корабля, загруженный — по массе пустого + объём возврата
    fuel_t = None
    if ctx.fuel is not None and dist is not None and hops > 0:
        vol_return = float(best[4]) if best is not None else 0.0
        fuel_t = leg_fuel_t(dist, hops, ctx.fuel[1] + vol_return,
                            ctx.fuel[0])
    time_min = estimate_time_min([dist], 1, ctx.adapter)
    if best is None:
        return ChainLeg(step=cfg.n_legs, system_name=anchor.system,
                        station_id=anchor.station_id, station_name=anchor.name,
                        symbol="", commodity_name="", buy_price=0,
                        sell_price=0, volume_t=0.0, unit_margin_cr=0,
                        profit_cr=0, hops=hops, distance_ly=dist,
                        time_min=time_min, data_age_h=0.0,
                        age_flag="unknown", data_date="",
                        source=ctx.source_tag, note=NOTE_EMPTY_RETURN,
                        fuel_t=fuel_t)
    (_, symbol, bc, ac, volume, margin, profit, contr) = best
    return ChainLeg(step=cfg.n_legs, system_name=anchor.system,
                    station_id=anchor.station_id, station_name=anchor.name,
                    symbol=symbol, commodity_name=ac["name"],
                    buy_price=bc["buy_price"], sell_price=ac["sell_price"],
                    volume_t=float(volume), unit_margin_cr=margin,
                    profit_cr=profit, hops=hops, distance_ly=dist,
                    time_min=time_min, data_age_h=age_h,
                    age_flag=_age_flag(age_h, node.info, anchor.info,
                                       ctx.now),
                    data_date=node.info.data_date or "",
                    source=ctx.source_tag, note=None, contraband=contr,
                    fuel_t=fuel_t)


def _finish(ctx: _Context, legs, truncated: bool,
            truncation_note: str | None, relaxed_used: bool) -> ChainOffer:
    anchor = ctx.anchor
    total_profit = sum(l.profit_cr for l in legs)
    total_time = sum(l.time_min for l in legs)
    systems = {anchor.system} | {l.system_name for l in legs}
    finished = bool(legs) and legs[-1].system_name == anchor.system \
        and legs[-1].station_name == anchor.name
    if truncation_note is None and not truncated and relaxed_used:
        truncation_note = NOTE_CONTINUE_BEST
    # N5: суммарное топливо ([ОЦЕНКА]); None — данные корабля недоступны
    total_fuel = None
    if ctx.fuel is not None:
        total_fuel = sum((l.fuel_t or 0.0) for l in legs)
    # E3-A: справочная CR-стоимость топлива (опция; в ранжирование и
    # прибыль НЕ входит — сравнение цепочек не искажается)
    fuel_cost, fuel_cost_source = resolve_fuel_cost_cr(
        total_fuel, ctx.cfg.fuel_price_cr_per_t,
        ctx.cfg.use_fuel_price_estimate)
    return ChainOffer(
        legs=tuple(legs), total_profit_cr=total_profit,
        total_time_min=total_time,
        cr_per_h=total_profit / total_time * 60.0 if total_time > 0 else 0.0,
        jumps_total=sum(l.hops for l in legs),
        systems_count=len(systems),
        chain_age_h=max((l.data_age_h for l in legs), default=0.0),
        finished_at_anchor=finished, truncated=truncated,
        truncation_note=truncation_note, total_fuel_t=total_fuel,
        fuel_cost_cr=fuel_cost, fuel_cost_source=fuel_cost_source)


def _close(ctx: _Context, st: _State):
    """Завершение цепочки после торговых лег (closed: торговая глубина =
    n_legs−1): лега возврата в якорь (или eReturn, если торговая лега уже
    завершилась в якоре; или truncated, если якорь геометрически недостижим)."""
    cfg = ctx.cfg
    if not cfg.closed:
        return _finish(ctx, st.legs, False, None, st.relaxed)
    cur = ctx.graph.nodes[st.key]
    if cur.key == ctx.anchor.key:
        return _finish(ctx, st.legs, False, None, st.relaxed)
    pair = ctx.graph.dist(cur.key, ctx.anchor.key)
    if pair is None:
        return _finish(ctx, st.legs, True, NOTE_NO_RETURN, st.relaxed)
    dist, hops = pair
    ret = _return_leg(ctx, cur, st.capital, dist, hops)
    # N5: загруженная лега возврата обязана вытягивать прыжок по laden-
    # дальности (масса пустого + объём возврата); иначе — честный обрыв
    if (ctx.fuel is not None and dist is not None and hops > 0
            and ret.volume_t > 0):
        laden_r = _laden_range_ly(ctx.fuel,
                                  ctx.fuel[1] + float(ret.volume_t))
        if laden_r is not None and dist / hops > laden_r + 1e-9:
            return _finish(ctx, st.legs, True, NOTE_NO_RETURN, st.relaxed)
    return _finish(ctx, st.legs + (ret,), False, None, st.relaxed)


# ------------------------------------------------------------------ поиск

def _partial_score(st: _State, criterion: str) -> float:
    if criterion == "cr_per_h":
        return st.profit / st.time * 60.0 if st.time > 0 else 0.0
    return float(st.profit)


def _prune(states, criterion: str):
    """Beam-отбор: дедуп по (станция, капитал) с сохранением лучшего
    частичного счёта, сортировка по счёту, ширина BEAM_WIDTH."""
    if not states:
        return []
    best: dict = {}
    for st in states:
        k = (st.key, st.capital)
        score = _partial_score(st, criterion)
        if k not in best or score > best[k][0]:
            best[k] = (score, st)
    ordered = sorted(best.values(), key=lambda p: (-p[0], p[1].key))
    return [st for _, st in ordered[:BEAM_WIDTH]]


def _search(ctx: _Context):
    cfg = ctx.cfg
    anchor = ctx.anchor
    # n_legs = ОБЩЕЕ число лег: при closed лега n_legs — возврат, поэтому
    # торговых лег (n_legs−1); при open — все n_legs леги торговые
    trade_depth = cfg.n_legs - 1 if cfg.closed else cfg.n_legs
    complete: list = []
    truncated_out: list = []
    beam = [_State(anchor.key, float(cfg.capital_cr), (), 0, 0.0, False)]
    for step in range(1, trade_depth + 1):
        next_beam = []
        for st in beam:
            node = ctx.graph.nodes[st.key]
            exts = _expand(ctx, node, st.capital, step, None)
            relaxed = st.relaxed
            if not exts and cfg.continue_with_best:
                zext = _best_zero_extension(ctx, node, st.capital, step)
                if zext is not None:
                    exts = [zext]
                    relaxed = True
            if not exts:
                if st.legs:  # обрыв без единой леги -> цепочки нет вовсе
                    truncated_out.append(_finish(ctx, st.legs, True,
                                                 NOTE_NO_CONTINUATIONS,
                                                 st.relaxed))
                continue
            for (leg, tkey, cap_after) in exts:
                new_st = _State(tkey, cap_after, st.legs + (leg,),
                                st.profit + leg.profit_cr,
                                st.time + leg.time_min, relaxed)
                if step == trade_depth:
                    complete.append(_close(ctx, new_st))
                else:
                    next_beam.append(new_st)
        if cfg.criterion == "time_budget":
            next_beam = [s for s in next_beam if s.time <= cfg.time_budget_min]
        beam = _prune(next_beam, cfg.criterion)
        if not beam:
            break
    return complete + truncated_out


# ------------------------------------------------------------------ ранжир и вход

def _rank(offers, cfg: ChainConfig):
    if cfg.criterion == "time_budget" and cfg.time_budget_min is not None:
        offers = [o for o in offers if o.total_time_min <= cfg.time_budget_min]

    def key(o):
        if cfg.criterion == "cr_per_h":
            primary = (-o.cr_per_h, -o.total_profit_cr, o.total_time_min)
        else:
            primary = (-o.total_profit_cr, -o.cr_per_h)
        return (1 if o.truncated else 0,) + primary

    return sorted(offers, key=key)[:cfg.top_n]


def _validate(cfg: ChainConfig) -> None:
    if not isinstance(cfg.n_legs, int) or isinstance(cfg.n_legs, bool):
        raise ValueError("n_legs должен быть целым (получено %r)"
                         % (cfg.n_legs,))
    if cfg.closed and cfg.n_legs < 2:
        raise ValueError("для петли нужно минимум 2 лега: торговая + возврат "
                         "(n_legs=%r при closed=True)" % (cfg.n_legs,))
    if not 2 <= cfg.n_legs <= 10:
        raise ValueError("n_legs должен быть целым 2..10 (получено %r)"
                         % (cfg.n_legs,))
    if cfg.criterion not in _CRITERIA:
        raise ValueError("criterion должен быть одним из %s (получено %r)"
                         % (sorted(_CRITERIA), cfg.criterion))
    if cfg.criterion == "time_budget" \
            and (not isinstance(cfg.time_budget_min, (int, float))
                 or isinstance(cfg.time_budget_min, bool)
                 or cfg.time_budget_min <= 0):
        raise ValueError("criterion='time_budget' требует time_budget_min > 0 "
                         "(получено %r)" % (cfg.time_budget_min,))
    if cfg.jump_range_ly <= 0 or cfg.cargo_max_t <= 0 or cfg.top_n < 1 \
            or cfg.capital_cr < 0:
        raise ValueError("jump_range_ly/cargo_max_t/top_n должны быть > 0, "
                         "capital_cr >= 0 (получено jump=%r cargo=%r "
                         "top_n=%r capital=%r)"
                         % (cfg.jump_range_ly, cfg.cargo_max_t, cfg.top_n,
                            cfg.capital_cr))
    # E3-A: валидация опционного CR-учёта топлива (ноль по умолчанию
    # запрещён; невалидные значения — fail-fast как у остальных полей)
    if cfg.fuel_price_cr_per_t is not None:
        if not isinstance(cfg.fuel_price_cr_per_t, (int, float)) \
                or isinstance(cfg.fuel_price_cr_per_t, bool) \
                or cfg.fuel_price_cr_per_t < 0:
            raise ValueError("fuel_price_cr_per_t должен быть >= 0 или None "
                             "(получено %r)" % (cfg.fuel_price_cr_per_t,))
    if not isinstance(cfg.use_fuel_price_estimate, bool):
        raise ValueError("use_fuel_price_estimate должен быть bool "
                         "(получено %r)" % (cfg.use_fuel_price_estimate,))


def _time_adapter(cfg: ChainConfig) -> TradeConfig:
    """Адаптер ChainConfig -> TradeConfig для estimate_time_min v1 (время леги:
    перелёт + 1 посадка t_dock). SCO-полей в ChainConfig нет — дефолты v1."""
    return TradeConfig(
        ship_name="", cargo_max_t=int(cfg.cargo_max_t),
        pad_size=cfg.pad_size or "S", capital_cr=int(cfg.capital_cr),
        t_intra_min=cfg.t_intra_min, t_jump_min=cfg.t_jump_min,
        t_dock_min=cfg.t_dock_min, jump_range_ly=cfg.jump_range_ly,
        max_price_age_h=None, forbidden_symbols=frozenset(),
        min_profit_cr=0, min_margin_pct=0.0, mode="loops")


def build_chains(region: dict, cfg: ChainConfig, now: datetime,
                 stats: dict | None = None) -> list[ChainOffer]:
    """Ядро: цепочки лег из регионального кэша (решения — в docstring модуля).
    n_legs = ОБЩЕЕ число лег, включая лега возврата при closed=True.
    stats — выходной dict (WM2-E): число отсечённых DEF-024 позиций под
    ключом def024_skipped_n (без отсева ключа нет — .get(..., 0)).
    now=None -> datetime.now(timezone.utc). Входной кэш НЕ мутируется.
    [замер 2026-12-27, реальный кэш r=30: 286 систем / 590 станций
    (после исключения carrier): build_chains петля N=2 — 1.1–2.2 с,
    v2-поиск — 0.75 с; r=60–100 ly (~700–2000 систем) — не замерялся]
    """
    if now is None:
        now = datetime.now(timezone.utc)
    _validate(cfg)
    if not isinstance(region, dict):
        raise ValueError("region должен быть словарём (схема кэша fetch_region)")
    systems = region.get("systems")
    if not isinstance(systems, list) or not systems:
        return []
    nodes, sys_coords = _build_nodes(region, cfg, now)
    if not nodes:
        return []
    graph = _Graph(nodes, sys_coords, cfg.jump_range_ly)
    _build_edges(graph, cfg, stats)
    anchor = None
    for key in sorted(nodes):
        if nodes[key].station_id == cfg.anchor_station_id:
            anchor = nodes[key]
            break
    if anchor is None:
        return []
    source_tag = "region:%s" % ((region.get("meta") or {}).get("source")
                                or "cache")
    ctx = _Context(graph, anchor, cfg, now, _time_adapter(cfg), source_tag,
                   fuel=_resolve_fuel_data(cfg))
    offers = _search(ctx)
    return _rank(offers, cfg)