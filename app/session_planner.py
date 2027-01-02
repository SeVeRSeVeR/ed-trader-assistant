"""app/session_planner.py — планировщик сессии («собери план на вечер»)
(EXEC-P1, крупный batch 2026-12-29).

ЧИСТЫЙ слой: без Qt/UI, без сети, без записи файлов (образцы: app/chain_engine.py,
app/risk.py). Вход — распарсенный региональный кэш (формат
tools/sync/fetch_region.py — ТОТ ЖЕ источник, что у chain_engine:
{"meta","anchor","systems":[{"name","coords","distance_ly","stations":
[{"id","name","landing_pads","market_update_time","data_date","commodities"}]}]});
выход — упорядоченный SessionPlan из PlanStep. ed.db econ_* — НЕ путь цен
(единственный источник цен — региональный кэш; анализ major-p1-analysis §2.3).

Что делает (TASKS.md P1): склейка НЕСКОЛЬКИХ торговых шагов в один план
сессии. Система продажи шага N = система входа шага N+1 («стыковка»: 0
прыжков, покупка в станции продажи предыдущего шага). Алгоритм — детерминированный
жадный обход (без random, все списки сортируются полным явным ключом):
кандидат шага — ребро «купить в текущей станции -> продать в достижимой»
(нормальные рёбра margin > 0); рангируются CR/час лега [модель времени —
ОЦЕНКА], затем прибылью, тай-брейк (ключ станции продажи, символ).

ФИКСИРОВАННЫЙ ИНТЕРФЕЙС (имена не менять): SessionPlanConfig, PlanStep,
SessionPlan, build_session_plan(region, cfg, now, security_map).

Механики (решение ГЧ 2026-12-29: дублирование ~строк edge-логики chain_engine
допустимо под тестами; приватные API chain_engine НЕ вскрываются и НЕ
импортируются):
- leg_fuel_t/resolve_fuel_cost_cr/FUEL_PRICE_* — ПУБЛИЧНЫЕ API chain_engine
  (переиспользуются как есть; E3-A 2027-01-02);
- дублируются здесь под тестовым покрытием: _volume (min(трюм, capital//buy,
  supply|∞, demand|∞), v1: 0 = «неизвестно/∞»), laden-guard (масса пустого +
  объём лега; jump_range.jump_range_from_fsd), _pair_age_h (парный возраст по
  САМОЙ СТАРОЙ дате, CR-7), _resolve_fuel_data/_laden_range_ly (ТОЛЬКО
  публичные функции app.jump_range), _euclid/_coords_of, построение узлов/
  рёбер и сеточные бакеты соседств (образец chain_engine.py:186-401);
- импортируются из trade_engine/data_layer (_age_flag, can_land,
  contraband_status, estimate_time_min, _v2_station_info, _prohibited_set,
  _parse_ts) — тот же кросс-модульный импорт, что у chain_engine.py:79-83;
- уровень закона (риск P2, app/risk.py — готовый модуль): normalize_security/
  meets_threshold/security_token; enum здесь НЕ хардкодится; системы БЕЗ
  данных (None) фильтром НЕ исключаются (решение ГЧ 2026-12-29, risk.py:13-15).

Честность (Железное правило 5; анализ major-p1-analysis §2.2/§2.4):
- топливо — ТОЧНО В ТОННАХ, [ОЦЕНКА] (масса без internal-модулей — GAPS
  ED-22(б): расход занижен; суперкруз и внутрисистемный полёт топливо НЕ
  моделируют). CR-стоимость топлива по умолчанию НЕ вычисляется (GAPS-P1-1;
  research E3-A 2027-01-02: в данных проекта цены топлива нет — ed.db
  Hydrogen Fuel есть, но это торговый commodity, НЕ топливо корабля).
  Учёт CR — только опционный: fuel_price_cr_per_t (ЯВНАЯ цена
  пользователя, ПРИОРИТЕТ, пометка «пользовательская оценка») либо
  use_fuel_price_estimate=True (ОЦЕНКА ~50 CR/т — средняя цена услуги
  «Refuel» портов, varies по станциям; заправка от звезды fuel scoop'ом
  бесплатна; источник — chain_engine.FUEL_PRICE_SOURCE); ни того, ни
  другого — fuel_cost_cr=None («неизвестно», НЕ ноль);
- время — [ОЦЕНКА]: модель t_intra/t_jump/t_dock/SCO — те же константы, что
  в chain_engine/trade_engine; в дислеймерах явно;
- прыжки — прямое расстояние / дальность прыжка; реальная цепочка систем
  между точками НЕ проверялась (конвенция route_order.py:38-40);
- бюджет времени: если ЛУЧШИЙ кандидат не влезает в остаток — он добавляется
  как ПОСЛЕДНИЙ шаг с явной пометкой, budget_status='last_step_over_budget'
  (честный незавершённый последний шаг; молчаливой обрезки хвоста нет);
- возраст данных: max_price_age_h — жёсткий фильтр по парному возрасту (CR-7);
  age_flag каждого шага виден; сводка max_data_age_h;
- капитал реинвестируется (capital_{i+1} = capital_i + profit_i — как в
  цепочках); объём лега ограничен трюмом и капиталом.

Шаг «переход» (покупка в ДРУГОЙ системе без прибыли, «лучшим доступным») —
по умолчанию ВЫКЛ (решение ГЧ 2026-12-29): жадный обход ВСЕГДА стартует из
текущей станции продажи, все стыковки — 0 прыжков. Поля PlanStep.transition_*
сохранены в контракте на будущее.

Производительность (GAPS-P1-3): жадный обход O(шаги × рёбра станции); рёбра
станции ограничены jump_range-соседством; регионы r=60-100 ly не замерялись —
UI-слой запускает планировщик в QThreadPool-воркере (окно не блокируется).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone

from app import risk
from app.chain_engine import (FUEL_PRICE_ESTIMATE_CR_PER_T,
                              FUEL_PRICE_SOURCE, leg_fuel_t,
                              resolve_fuel_cost_cr)
from app.data_layer import _parse_ts
from app.trade_engine import (_age_flag, _prohibited_set, _v2_station_info,
                              CONTRABAND_OK, CONTRABAND_PROHIBITED,
                              TradeConfig, can_land, contraband_status,
                              estimate_time_min)

# Статусы бюджета (контракт §2.2 анализа P1).
BUDGET_FITS = "fits"
BUDGET_LAST_OVER = "last_step_over_budget"
BUDGET_NO_PLAN = "no_plan"

# Стыковка шагов: система продажи шага N = вход шага N+1 (0 прыжков).
TRANSITION_STYKOVKA = "стыковка"

# Пометки шага/бюджета (честный незавершённый последний шаг).
NOTE_TIME_UP_PREFIX = "время вышло"


# ------------------------------------------------------------------ модель

@dataclass(frozen=True)
class SessionPlanConfig:
    """Вход планировщика (контракт major-p1-analysis §2.1).

    Значения по умолчанию — как у ChainConfig/TradeConfig ([ОЦЕНКА] время/
    дальность); новые поля settings НЕ обязательны — UI-слой собирает конфиг
    из AppSettings/диалога напрямую (образец _start_chain_build в window.py).
    """
    # Корабль/трюм/капитал
    ship: str | None = None            # имя/ключ корабля (резолв через
                                       # app.jump_range, образец
                                       # chain_engine._resolve_fuel_data)
    mass_empty_t: float | None = None  # полная масса пустого (фит); None —
                                       # оценка coriolis (internal-модули не
                                       # учтены — GAPS ED-22(б))
    cargo_max_t: float = 30.0          # трюм (settings.cargo_capacity_t или фит)
    capital_cr: float = 1_000_000.0
    pad_size: str | None = None        # 'S'/'M'/'L' или None
    # Бюджет
    time_budget_h: float = 2.0         # ЧАСЫ; валидация > 0
    # Стартовая точка
    anchor_system: str = "Sol"         # = settings.player_system
    anchor_station_id: int | None = None
    anchor_coords: tuple | None = None  # (x,y,z) из журнала — опционально,
                                        # только метка (в расчёте не участвует)
    # Фильтры
    max_price_age_h: float | None = 6.0  # возраст данных; None — не фильтровать
    allow_prohibited: bool = False        # «исключить чёрный рынок» = False
    forbidden_symbols: frozenset = frozenset()
    min_profit_cr: float = 0.0
    security_min: str | None = None       # хук риска P2: порог уровня закона
                                          # (значения risk.SECURITY_FILTER_OPTIONS;
                                          # None/«» — выключено; enum НЕ
                                          # хардкодится — контракт risk.py)
    fuel_price_cr_per_t: float | None = None
                                          # цена топлива CR/т — ТОЛЬКО явный
                                          # ввод пользователя (ПРИОРИТЕТ над
                                          # оценкой); в данных проекта цены
                                          # топлива нет (GAPS-P1-1);
                                          # None — цена не задана
    use_fuel_price_estimate: bool = False
                                          # E3-A (2027-01-02): включить
                                          # ОЦЕНОЧНУЮ цену топлива
                                          # (chain_engine.FUEL_PRICE_ESTIMATE_
                                          # CR_PER_T ~50 CR/т — средняя цена
                                          # услуги «Refuel» портов, varies по
                                          # станциям; заправка от звезды
                                          # бесплатна). По умолчанию ВЫКЛ
                                          # (обратная совместимость);
                                          # приоритет — явная цена
                                          # пользователя; дислеймеры —
                                          # [ОЦЕНКА] + provenance
    # Движок/время (дефолты как ChainConfig/TradeConfig [ОЦЕНКА])
    jump_range_ly: float = 15.0
    t_jump_min: float = 4.0
    t_intra_min: float = 3.0
    t_dock_min: float = 3.0
    sco_multiplier: float = 0.5
    sco_threshold_ly: float = 15.0
    strict_stock: bool = True          # покупка только при supply > 0
    strict_demand: bool = False
    top_n_steps: int = 12              # максимум шагов плана


@dataclass(frozen=True)
class PlanStep:
    """Один торговый шаг плана (контракт §2.2).

    transition_from_prev: None — первый шаг (старт в якоре); иначе «стыковка»
    (0 прыжков: покупка в станции продажи шага N-1). Поля transition_hops/
    transition_fuel_t зарезервированы контрактом под будущий шаг «переход»
    (по умолчанию ВЫКЛ — решение ГЧ 2026-12-29).
    fuel_t/cr_per_h/total_* — [ОЦЕНКА] (масса без internal-модулей; модель
    времени t_intra/t_jump/t_dock/SCO).
    """
    index: int                    # 1..N
    transition_from_prev: str | None
    transition_hops: int = 0
    transition_fuel_t: float | None = None   # [ОЦЕНКА] (шаг «переход» — ВЫКЛ)
    symbol: str = ""
    commodity_name: str = ""
    buy_station_name: str = ""
    buy_system_name: str = ""
    sell_station_name: str = ""
    sell_system_name: str = ""
    volume_t: float = 0.0
    unit_margin_cr: int = 0
    profit_cr: int = 0
    cr_per_h: float = 0.0         # [ОЦЕНКА] модели времени лега
    hops: int = 0
    distance_ly: float | None = None   # None — intra-системная лега
    fuel_t: float | None = None        # [ОЦЕНКА]; None — нет данных корабля
    time_min: float = 0.0              # [ОЦЕНКА] estimate_time_min
    data_age_h: float = 0.0
    age_flag: str = "unknown"
    data_date: str = ""
    contraband: str = CONTRABAND_OK    # 'ok'|'prohibited'|'unknown'
    security_label: str = risk.UNKNOWN_LABEL  # уровень закона системы ПРОДАЖИ
    note: str | None = None             # «время вышло — …» и пр.


@dataclass(frozen=True)
class SessionPlan:
    """Итог планирования (контракт §2.2). budget_status: 'fits' |
    'last_step_over_budget' | 'no_plan'. total_fuel_t — [ОЦЕНКА], тонны;
    fuel_cost_cr/fuel_cost_source — E3-A: CR-стоимость топлива только при
    явной цене пользователя ('user', приоритет) либо включённой оценке
    ('estimate'); иначе None (честно «неизвестно», не ноль)."""
    steps: tuple = ()
    total_profit_cr: int = 0
    total_time_min: float = 0.0      # [ОЦЕНКА]
    total_jumps: int = 0
    total_fuel_t: float | None = None  # [ОЦЕНКА]; None — нет данных корабля
    fuel_cost_cr: float | None = None  # E3-A: цена пользователя > оценка
    fuel_cost_source: str | None = None  # 'user' | 'estimate' | None
    cr_per_h: float = 0.0              # [ОЦЕНКА]
    budget_status: str = BUDGET_NO_PLAN
    budget_note: str | None = None
    max_data_age_h: float = 0.0
    anchor_system: str = ""
    disclaimers: tuple = ()# ------------------------------------------------------------------ граф

class _Node:
    __slots__ = ("key", "name", "system", "station_id", "info", "coms",
                 "edges", "prohibited")


class _PlannerGraph:
    """Узлы — станции кэша; рёбра предрассчитаны (нормальные margin > 0;
    zero-рёбра НЕ строятся — шаг «переход/лучшим доступным» по умолчанию
    ВЫКЛ, решение ГЧ 2026-12-29). Дистанции систем — 3D-евклид по coords,
    соседства через сеточный бакет jump_range (образец chain_engine._Graph)."""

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


def _build_nodes(region: dict, cfg: SessionPlanConfig, now: datetime):
    """Станции кэша -> (nodes, sys_coords). Дублирование chain_engine.
    _build_nodes (301-354) под тестовым покрытием: палы — данные есть ->
    can_land v1; landing_pads=None -> допуск (решение исполнителя A, как
    chain_engine:31-32). Станции без commodities (после forbidden-фильтра)
    отбрасываются."""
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
            node.prohibited = _prohibited_set(st)
            node.coms = coms
            node.edges = []
            nodes[node.key] = node
    return nodes, sys_coords


def _build_edges(graph: _PlannerGraph, cfg: SessionPlanConfig) -> None:
    """Рёбра всех узлов (дублирование chain_engine._build_edges 357-401 под
    тестовым покрытием): ТОЛЬКО нормальные (margin > 0). Максимально возможный
    объём без ограничения по капиталу (capital только уменьшает) <= 0 ->
    ребро мёртвое, в граф не попадает."""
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
                    if margin <= 0:
                        continue  # zero-рёбра не строятся (шаг «переход» ВЫКЛ)
                    if cfg.strict_stock and bc["supply"] == 0:
                        continue  # нет остатка на складе продавца — лег невозможен
                    vmax = cfg.cargo_max_t
                    if bc["supply"] > 0:
                        vmax = min(vmax, bc["supply"])
                    if tc["demand"] > 0:
                        vmax = min(vmax, tc["demand"])
                    if cfg.strict_demand and tc.get("demand_strict_zero"):
                        continue  # строгий спрос: явный demand=0 лег не строит
                    if vmax <= 0:
                        continue
                    node.edges.append((target.key, symbol, bc["name"],
                                       bc["buy_price"], tc["sell_price"],
                                       bc["supply"], tc["demand"], dist, hops))


# ------------------------------------------------------------------ механика леги

def _volume(capital: float, cargo: float, buy_price: int,
            supply: int, demand: int) -> float:
    """Объём леги (дублирование chain_engine._volume 406-415 под тестовым
    покрытием; семантика v1: supply/demand 0 = «неизвестно/∞»); buy_price > 0
    гарантирован вызывающей стороной."""
    v = min(cargo, capital // buy_price)
    if supply > 0:
        v = min(v, supply)
    if demand > 0:
        v = min(v, demand)
    return v


def _resolve_fuel_data(cfg: SessionPlanConfig):
    """Данные корабля для топлива и laden-дальности лег —
    (fsd_entry, mass_empty_t, fuel_available_t) или None (корабль не задан /
    данные coriolis недоступны — честный фолбэк: топливо «н/д», дальность
    только константа jump_range_ly). Дублирование chain_engine.
    _resolve_fuel_data (450-475): источники — ТОЛЬКО публичные функции
    app.jump_range (resolve_ship / resolve_fsd / compute_jump_range)."""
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
    """Дальность ОДНОГО прыжка при массе mass_t (дублирование
    chain_engine._laden_range_ly 478-491 через jump_range.
    jump_range_from_fsd). None — данных нет / расчёт невалиден (проверку
    дальности в этом случае не выполняем)."""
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
    """Парный возраст по САМОЙ СТАРОЙ дате (дублирование chain_engine.
    _pair_age_h 494-500, CR-7)."""
    dates = [_parse_ts(buy_info.data_date or None),
             _parse_ts(sell_info.data_date or None)]
    parsed = [d for d in dates if d is not None]
    oldest = min(parsed) if parsed else now
    return max(0.0, (now - oldest).total_seconds() / 3600.0)


def _time_adapter(cfg: SessionPlanConfig) -> TradeConfig:
    """Адаптер SessionPlanConfig -> TradeConfig для estimate_time_min (образец
    chain_engine._time_adapter 802-811; SCO-поля планировщик НЕСЁТ — передаются
    как есть)."""
    return TradeConfig(
        ship_name="", cargo_max_t=int(cfg.cargo_max_t),
        pad_size=cfg.pad_size or "S", capital_cr=int(cfg.capital_cr),
        t_intra_min=cfg.t_intra_min, t_jump_min=cfg.t_jump_min,
        t_dock_min=cfg.t_dock_min, jump_range_ly=cfg.jump_range_ly,
        sco_multiplier=cfg.sco_multiplier,
        sco_threshold_ly=cfg.sco_threshold_ly,
        max_price_age_h=None, forbidden_symbols=frozenset(),
        min_profit_cr=0, min_margin_pct=0.0, mode="loops")


def _security_category(security_map, system_name):
    """Категория уровня закона системы (app.risk.normalize_security); None —
    «н/д». security_map: {имя системы (lower) -> сырой токен}; карты нет /
    системы нет — None (системы без данных фильтром НЕ исключаются —
    решение ГЧ 2026-12-29, risk.meets_threshold)."""
    if not security_map:
        return None
    raw = security_map.get(str(system_name or "").strip().lower())
    return risk.normalize_security(raw)# ------------------------------------------------------------------ жадный обход

def _make_candidate(graph: _PlannerGraph, cfg: SessionPlanConfig, node,
                    target_key, symbol, cname, buy, sell, supply, demand,
                    dist, hops, capital: float, now: datetime, adapter,
                    fuel, security_map):
    """Кандидат шага из ребра при текущем капитале: объём/прибыль/возраст/
    контрабанда/риск/laden-guard/топливо/время. None — кандидат мёртв
    (объём, порог прибыли, возраст, запрещёнка, уровень закона, laden).
    dict содержит полный сортировочный ключ (детерминизм: без random и
    порядка HashSet)."""
    target = graph.nodes[target_key]
    volume = _volume(capital, cfg.cargo_max_t, buy, supply, demand)
    if volume <= 0:
        return None
    margin = sell - buy
    profit = int(round(volume * margin))
    if profit < cfg.min_profit_cr:
        return None
    age_h = _pair_age_h(node.info, target.info, now)
    if cfg.max_price_age_h is not None and age_h > cfg.max_price_age_h:
        return None
    # контрабанда: сбыт — на СТАНЦИИ ПРОДАЖИ (target); запрещёнка отсеивается
    # при allow_prohibited=False, «неизвестно» (список None) — метка (образец
    # chain_engine._make_leg 518-522).
    contr = contraband_status(target.prohibited, symbol, cname)
    if contr == CONTRABAND_PROHIBITED and not cfg.allow_prohibited:
        return None
    # риск P2: уровень закона системы ПРОДАЖИ (целевой системы шага); системы
    # без данных (н/д) фильтром не исключаются (risk.meets_threshold).
    cat = _security_category(security_map, target.system)
    if not risk.meets_threshold(cat, cfg.security_min):
        return None
    # laden-guard гружёного лега + топливо [ОЦЕНКА] (образец chain_engine.
    # _make_leg 523-531): масса пустого + объём лега; fuel — (fsd_entry,
    # масса пустого, доступное топливо) или None (честный фолбэк).
    fuel_t = None
    if fuel is not None and dist is not None and hops > 0:
        mass_loaded = fuel[1] + float(volume)
        laden_r = _laden_range_ly(fuel, mass_loaded)
        if laden_r is not None and dist / hops > laden_r + 1e-9:
            return None  # гружёный корабль прыжок не вытягивает (r > laden)
        fuel_t = leg_fuel_t(dist, hops, mass_loaded, fuel[0])
    time_min = estimate_time_min([dist], 1, adapter)
    crph = profit / time_min * 60.0 if time_min > 0 else 0.0
    return {
        "tkey": target.key, "target": target, "symbol": symbol,
        "cname": cname, "volume": float(volume), "margin": margin,
        "profit": profit, "dist": dist, "hops": hops, "fuel_t": fuel_t,
        "time_min": time_min, "age_h": age_h,
        "age_flag": _age_flag(age_h, node.info, target.info, now),
        "data_date": node.info.data_date or "", "contr": contr,
        "crph": crph,
        # Полный сортировочный ключ: CR/час лега [ОЦЕНКА] -> прибыль ->
        # (ключ станции продажи, символ). Тай-брейк детерминирован.
        "sort_key": (-crph, -profit, target.key, symbol),
    }


def _candidates(graph: _PlannerGraph, cfg: SessionPlanConfig, node,
                capital: float, now: datetime, adapter, fuel, security_map):
    """Все живые кандидаты из node при капитале capital — отсортированы
    полным явным ключом (детерминизм)."""
    out = []
    for (tkey, symbol, cname, buy, sell, supply, demand, dist,
         hops) in node.edges:
        cand = _make_candidate(graph, cfg, node, tkey, symbol, cname, buy,
                               sell, supply, demand, dist, hops, capital,
                               now, adapter, fuel, security_map)
        if cand is not None:
            out.append(cand)
    out.sort(key=lambda c: c["sort_key"])
    return out


def _build_step(cfg: SessionPlanConfig, index: int, current, cand,
                security_map, note: str | None) -> PlanStep:
    """PlanStep из кандидата; уровень закона — системы ПРОДАЖИ (целевой
    системы шага), текстовая метка risk.security_token («н/д» — нет данных)."""
    target = cand["target"]
    cat = _security_category(security_map, target.system)
    return PlanStep(
        index=index,
        transition_from_prev=None if index == 1 else TRANSITION_STYKOVKA,
        transition_hops=0,
        transition_fuel_t=None,
        symbol=cand["symbol"],
        commodity_name=cand["cname"],
        buy_station_name=current.name,
        buy_system_name=current.system,
        sell_station_name=target.name,
        sell_system_name=target.system,
        volume_t=cand["volume"],
        unit_margin_cr=cand["margin"],
        profit_cr=cand["profit"],
        cr_per_h=cand["crph"],
        hops=cand["hops"],
        distance_ly=cand["dist"],
        fuel_t=cand["fuel_t"],
        time_min=cand["time_min"],
        data_age_h=cand["age_h"],
        age_flag=cand["age_flag"],
        data_date=cand["data_date"],
        contraband=cand["contr"],
        security_label=risk.security_token(cat),
        note=note,
    )


def _resolve_start_node(graph: _PlannerGraph, cfg: SessionPlanConfig):
    """(node, note) — стартовая станция. anchor_station_id задан — поиск по
    id по всему кэшу (детерминированно по ключу); иначе — ПЕРВАЯ станция
    системы-якоря по имени с товаром для покупки (сортировка по ключу
    (система, имя станции)). note — честное объяснение, если старт не найден.
    """
    if cfg.anchor_station_id is not None:
        for key in sorted(graph.nodes):
            node = graph.nodes[key]
            if node.station_id == cfg.anchor_station_id:
                return node, None
        return None, ("якорная станция (id=%s) не найдена в кэше региона"
                      % (cfg.anchor_station_id,))
    want = str(cfg.anchor_system or "").strip().lower()
    matches = [node for _key, node in sorted(graph.nodes.items())
               if str(node.system).lower() == want]
    if not matches:
        return None, ("система «%s» не входит в синхронизированный регион "
                      "(кэш региона)" % (cfg.anchor_system,))
    for node in matches:
        if any(c["buy_price"] > 0 for c in node.coms.values()):
            return node, None
    return None, ("в системе «%s» в кэше нет станции с товаром для покупки"
                  % (cfg.anchor_system,))


def _walk(graph: _PlannerGraph, cfg: SessionPlanConfig, start, now: datetime,
          adapter, fuel, security_map, budget_min: float):
    """Жадный обход с состоянием (текущая станция, капитал, время).

    Бюджет (контракт §2.3 п.4): шаг добавляется, пока
    time_used + leg_time <= budget. Если ЛУЧШИЙ кандидат не влезает в
    остаток — он всё равно добавляется как ПОСЛЕДНИЙ шаг с явной пометкой
    (budget_status='last_step_over_budget'), после чего обход завершается.
    Капитал реинвестируется (capital += profit). Возврат: (steps, over_info),
    over_info — dict {step, leg_time, remaining} или None."""
    steps: list = []
    capital = float(cfg.capital_cr)
    time_used = 0.0
    current = start
    over_info = None
    while len(steps) < cfg.top_n_steps:
        cands = _candidates(graph, cfg, current, capital, now, adapter,
                            fuel, security_map)
        if not cands:
            break
        best = cands[0]
        remaining = budget_min - time_used
        if time_used + best["time_min"] > budget_min + 1e-9:
            note = ("%s — шаг не укладывается в остаток бюджета (%g мин при "
                    "остатке %g мин)" % (NOTE_TIME_UP_PREFIX,
                                         best["time_min"], remaining))
            steps.append(_build_step(cfg, len(steps) + 1, current, best,
                                     security_map, note))
            over_info = {"step": len(steps), "leg_time": best["time_min"],
                         "remaining": remaining}
            break
        steps.append(_build_step(cfg, len(steps) + 1, current, best,
                                 security_map, None))
        time_used += best["time_min"]
        capital += best["profit"]
        current = graph.nodes[best["tkey"]]
    return steps, over_info


# ------------------------------------------------------------------ вход

def _validate(cfg: SessionPlanConfig) -> None:
    """Образец chain_engine._validate (774-799): пустой/битый конфиг —
    ValueError (UI-воркер переводит в статус-строку, не в модалку)."""
    if not isinstance(cfg.time_budget_h, (int, float)) \
            or isinstance(cfg.time_budget_h, bool) or cfg.time_budget_h <= 0:
        raise ValueError("time_budget_h должен быть > 0 (получено %r)"
                         % (cfg.time_budget_h,))
    if not isinstance(cfg.cargo_max_t, (int, float)) \
            or isinstance(cfg.cargo_max_t, bool) or cfg.cargo_max_t <= 0:
        raise ValueError("cargo_max_t должен быть > 0 (получено %r)"
                         % (cfg.cargo_max_t,))
    if not isinstance(cfg.jump_range_ly, (int, float)) \
            or isinstance(cfg.jump_range_ly, bool) or cfg.jump_range_ly <= 0:
        raise ValueError("jump_range_ly должен быть > 0 (получено %r)"
                         % (cfg.jump_range_ly,))
    if not isinstance(cfg.capital_cr, (int, float)) \
            or isinstance(cfg.capital_cr, bool) or cfg.capital_cr < 0:
        raise ValueError("capital_cr должен быть >= 0 (получено %r)"
                         % (cfg.capital_cr,))
    if not isinstance(cfg.top_n_steps, int) or isinstance(cfg.top_n_steps,
                                                          bool) \
            or cfg.top_n_steps < 1:
        raise ValueError("top_n_steps должен быть целым >= 1 (получено %r)"
                         % (cfg.top_n_steps,))
    if cfg.fuel_price_cr_per_t is not None:
        if not isinstance(cfg.fuel_price_cr_per_t, (int, float)) \
                or isinstance(cfg.fuel_price_cr_per_t, bool) \
                or cfg.fuel_price_cr_per_t < 0:
            raise ValueError("fuel_price_cr_per_t должен быть >= 0 или None "
                             "(получено %r)" % (cfg.fuel_price_cr_per_t,))
    if not isinstance(cfg.use_fuel_price_estimate, bool):
        raise ValueError("use_fuel_price_estimate должен быть bool "
                         "(получено %r)" % (cfg.use_fuel_price_estimate,))
    if not isinstance(cfg.anchor_system, str) or not cfg.anchor_system.strip():
        raise ValueError("anchor_system должен быть непустой строкой "
                         "(получено %r)" % (cfg.anchor_system,))


def _disclaimers(cfg: SessionPlanConfig, has_fuel_data: bool) -> tuple:
    """Фиксированный список строк честности (контракт §2.2)."""
    out = []
    if has_fuel_data:
        out.append("Топливо — [ОЦЕНКА], тонны: инверсия формулы дальности "
                   "прыжка (данные coriolis). Масса корабля без internal-"
                   "модулей — расход занижен; суперкруз и внутрисистемный "
                   "полёт топливо не моделируют.")
    else:
        out.append("Данные корабля недоступны: топливо не оценивается "
                   "(«н/д», не ноль), дальность прыжка — константа.")
    out.append("Время — [ОЦЕНКА]: модель перелётов и посадки (константы "
               "t_intra/t_jump/t_dock, SCO-множитель).")
    out.append("Прыжки — прямое расстояние / дальность прыжка; реальная "
               "цепочка систем между точками не проверялась.")
    out.append("План ограничен синхронизированным регионом (кэш «От текущей "
               "точки»); цены — на момент синхронизации.")
    out.append("Жадная эвристика: последовательность лучших шагов, а не "
               "оптимальный маршрут.")
    if cfg.fuel_price_cr_per_t is not None:
        out.append("Цена топлива (%g CR/т) — пользовательская оценка: "
                   "источник цены задан пользователем, в данных проекта "
                   "цены топлива нет." % (cfg.fuel_price_cr_per_t,))
    if cfg.fuel_price_cr_per_t is None and cfg.use_fuel_price_estimate:
        out.append("CR-стоимость топлива — [ОЦЕНКА]: ~%g CR/т — средняя "
                   "цена услуги «Refuel» портов, варируется по станциям; "
                   "заправка от звезды fuel scoop'ом бесплатна. Источник: "
                   "%s." % (FUEL_PRICE_ESTIMATE_CR_PER_T, FUEL_PRICE_SOURCE))
    return tuple(out)


def build_session_plan(region: dict, cfg: SessionPlanConfig,
                       now: datetime | None = None,
                       security_map: dict | None = None) -> SessionPlan:
    """Ядро: план сессии из регионального кэша (решения — в docstring
    модуля). now=None -> datetime.now(timezone.utc). security_map:
    {имя системы (lower) -> сырой токен уровня закона} (UI-слой строит из
    ed.db; None — все системы «н/д», фильтр уровня закона выключен).
    Входной кэш НЕ мутируется. Пустой/битый регион -> SessionPlan
    (budget_status='no_plan'), БЕЗ исключения.

    Детерминизм: одинаковый вход (region, cfg, now, security_map) ->
    одинаковый план: сортировка кандидатов полным ключом, все обходы —
    по отсортированным спискам, now — явный параметр."""
    if now is None:
        now = datetime.now(timezone.utc)
    _validate(cfg)
    anchor_system = str(cfg.anchor_system or "").strip()
    fuel = _resolve_fuel_data(cfg)
    disc = _disclaimers(cfg, fuel is not None)

    def _no_plan(note: str) -> SessionPlan:
        return SessionPlan(budget_status=BUDGET_NO_PLAN, budget_note=note,
                           anchor_system=anchor_system, disclaimers=disc)

    if not isinstance(region, dict):
        return _no_plan("региональный кэш пуст или повреждён (не словарь)")
    systems = region.get("systems")
    if not isinstance(systems, list) or not systems:
        return _no_plan("региональный кэш пуст: систем нет")
    nodes, sys_coords = _build_nodes(region, cfg, now)
    if not nodes:
        return _no_plan("в кэше региона нет станций с товарами")
    graph = _PlannerGraph(nodes, sys_coords, cfg.jump_range_ly)
    _build_edges(graph, cfg)
    start, note = _resolve_start_node(graph, cfg)
    if start is None:
        return _no_plan(note)
    budget_min = float(cfg.time_budget_h) * 60.0
    adapter = _time_adapter(cfg)
    steps, over_info = _walk(graph, cfg, start, now, adapter, fuel,
                             security_map, budget_min)
    if not steps:
        return _no_plan("нет выгодных шагов в пределах ограничений "
                        "(дальность, капитал, трюм, возраст, фильтры)")
    total_profit = sum(s.profit_cr for s in steps)
    total_time = sum(s.time_min for s in steps)
    total_fuel = None
    if fuel is not None:
        total_fuel = sum((s.fuel_t or 0.0) for s in steps)
    fuel_cost, fuel_cost_source = resolve_fuel_cost_cr(
        total_fuel, cfg.fuel_price_cr_per_t, cfg.use_fuel_price_estimate)
    budget_note = None
    if over_info is not None:
        budget_note = ("%s: шаг %d занимает %g мин при остатке %g мин"
                       % (NOTE_TIME_UP_PREFIX, over_info["step"],
                          over_info["leg_time"], over_info["remaining"]))
    return SessionPlan(
        steps=tuple(steps),
        total_profit_cr=total_profit,
        total_time_min=total_time,
        total_jumps=sum(s.hops for s in steps),
        total_fuel_t=total_fuel,
        fuel_cost_cr=fuel_cost,
        fuel_cost_source=fuel_cost_source,
        cr_per_h=total_profit / total_time * 60.0 if total_time > 0 else 0.0,
        budget_status=(BUDGET_LAST_OVER if over_info is not None
                       else BUDGET_FITS),
        budget_note=budget_note,
        max_data_age_h=max((s.data_age_h for s in steps), default=0.0),
        anchor_system=anchor_system,
        disclaimers=disc,
    )