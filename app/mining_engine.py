"""Расчёт прибыльных мест добычи по сканам колец (без Qt и БЕЗ сети).

Вход:
- sites — нормализованные кольца из кэша fetch_mining (реальные сканы Spansh);
- symbol_lookup(mineral_name) -> FDEV symbol | None — точное совпадение по
  названию товара в fdev_commodity (локальная ed.db; ничего не выдумывается);
- market_lookup(symbol) -> список рынков сбыта из локальной ed.db
  {system_name, x, y, z, station_name, sell_price, demand, data_date}.

Модель цикла — стационарный цикл «кольцо ↔ лучший рынок сбыта» (для каждого
места выбирается рынок с максимальным CR/час, а не просто максимальной ценой):
  t_mine  = volume_t / yield_t_per_h * 60          [ОЦЕНКА — yield задаёт игрок]
  t_fly   = ceil(d / jump_range) * t_jump_min      [ОЦЕНКА], для d<0.1 ly внутри
            одной системы — t_intra_min            [ОЦЕНКА]
  time_min = 2*t_fly + t_dock_min + t_mine         (перелёт к рынку + назад +
            посадка/продажа + добыча полного трюма)
  revenue = volume_t * sell_price (закупки товара нет — добыча);
  profit/cr_per_h считаются БЕЗ учёта стоимости топлива (пометка в UI/деталях).

Важно о фактах: `hotspot_count` — число хотспотов минерала в кольце по базе
сканов Spansh; присутствие нескольких минералов в `signals` кольца означает
только «все они встречаются в этом кольце» — геометрическое пересечение их
контуров без координат хотспотов не утверждается.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass(frozen=True)
class MiningConfig:
    cargo_max_t: float = 60.0
    yield_t_per_h: float = 50.0     # [ОЦЕНКА] допуск пользователя, НЕ факт игры
    t_jump_min: float = 4.0         # [ОЦЕНКА] из настроек игрока
    t_intra_min: float = 3.0        # [ОЦЕНКА] перелёт внутри одной системы
    t_dock_min: float = 3.0         # [ОЦЕНКА] посадка и продажа
    jump_range_ly: float = 15.0     # [ОЦЕНКА] дальность прыжка игрока
    max_sell_dist_ly: float | None = None  # макс. перелёт от кольца до рынка сбыта
    max_sell_jumps: int | None = None      # макс. прыжков кольцо -> рынок (1 сторона)
    sell_system_name: str | None = None    # если задано — сбыт только в этой системе
    min_cr_per_h: float = 0.0


@dataclass
class MiningOffer:
    system_name: str
    planet_name: str
    ring_name: str
    ring_type: str
    reserve_level: str
    distance_ly: float
    target_mineral: str
    symbol: str
    hotspot_count: int | None
    x: float
    y: float
    z: float
    sell_station_name: str
    sell_system_name: str
    sell_price: int
    sell_distance_ly: float
    demand: int | None
    volume_t: float
    revenue_cr: float
    time_min: float
    cr_per_h: float
    signals: list = field(default_factory=list)
    signals_updated_at: str | None = None
    price_data_date: str = ""
    sell_jumps: int = 0            # прыжков в одну сторону до рынка (0 — внутрисист.)


def _f(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def euclidean_ly(x1, y1, z1, x2, y2, z2) -> float:
    return math.sqrt((x1 - x2) ** 2 + (y1 - y2) ** 2 + (z1 - z2) ** 2)


def leg_time_min(dist_ly: float, cfg: MiningConfig) -> float:
    if dist_ly < 0.1:
        return cfg.t_intra_min
    jumps = max(1, math.ceil(dist_ly / max(0.1, cfg.jump_range_ly)))
    return jumps * cfg.t_jump_min


def evaluate_sites(sites, cfg: MiningConfig, symbol_lookup, market_lookup):
    """Чистый расчёт. Возвращает (отсортированные по cr_per_h MiningOffer, stats)."""
    stats = {"input_sites": len(sites or []), "unmapped_symbol": 0,
             "no_local_market": 0, "offers": 0}
    if cfg.cargo_max_t <= 0 or cfg.yield_t_per_h <= 0 or cfg.jump_range_ly <= 0:
        raise ValueError("cargo/yield/jump_range должны быть > 0")

    best_by_pair = {}
    for site in sites or []:
        mineral_name = site.get("target_mineral") or ""
        sym = site.get("symbol") or symbol_lookup(mineral_name)
        if not sym:
            stats["unmapped_symbol"] += 1
            continue
        sx, sy, sz = _f(site.get("x")), _f(site.get("y")), _f(site.get("z"))
        markets = []
        for m in market_lookup(sym) or []:
            if cfg.sell_system_name and str(m.get("system_name") or "").strip().lower() \
                    != cfg.sell_system_name.strip().lower():
                continue  # фильтр «только текущая система» рынка сбыта
            if m.get("x") is None or m.get("y") is None or m.get("z") is None:
                continue
            sell_p = int(m.get("sell_price") or 0)
            if sell_p <= 0:
                continue
            m_sys = str(m.get("system_name") or "").strip().lower()
            s_sys_name = str(site.get("system_name") or "").strip().lower()
            same_sys = bool(m_sys and s_sys_name and m_sys == s_sys_name)
            d_ring = 0.0 if same_sys else euclidean_ly(
                sx, sy, sz, float(m["x"]), float(m["y"]), float(m["z"]))
            if cfg.max_sell_dist_ly is not None and d_ring > cfg.max_sell_dist_ly:
                continue
            n_jumps = 0 if d_ring < 0.1 else max(
                1, math.ceil(d_ring / max(0.1, cfg.jump_range_ly)))
            if cfg.max_sell_jumps is not None and n_jumps > cfg.max_sell_jumps:
                continue
            markets.append((m, sell_p, d_ring, n_jumps))
        if not markets:
            stats["no_local_market"] += 1
            continue

        t_mine_min = (cfg.cargo_max_t / cfg.yield_t_per_h) * 60.0
        best = None
        for m, sell_p, d_ring, n_jumps in markets:
            t_fly = leg_time_min(d_ring, cfg)
            cycle_min = 2.0 * t_fly + cfg.t_dock_min + t_mine_min
            revenue = cfg.cargo_max_t * sell_p
            cr_per_h = (revenue / cycle_min * 60.0) if cycle_min > 0 else 0.0
            if cr_per_h < cfg.min_cr_per_h:
                continue
            cand = (cr_per_h, cycle_min, m, sell_p, d_ring, revenue, n_jumps)
            if best is None or cand[0] > best[0]:
                best = cand
        if best is None:
            stats["no_local_market"] += 1
            continue
        cr_per_h, cycle_min, m, sell_p, d_ring, revenue, n_jumps = best
        off = MiningOffer(
            system_name=str(site.get("system_name") or ""),
            planet_name=str(site.get("planet_name") or ""),
            ring_name=str(site.get("ring_name") or ""),
            ring_type=str(site.get("ring_type") or ""),
            reserve_level=str(site.get("reserve_level") or "—"),
            distance_ly=_f(site.get("distance_ly")),
            target_mineral=str(mineral_name or sym),
            symbol=sym,
            hotspot_count=(int(site["hotspot_count"])
                           if site.get("hotspot_count") is not None else None),
            x=sx, y=sy, z=sz,
            sell_station_name=str(m.get("station_name") or ""),
            sell_system_name=str(m.get("system_name") or ""),
            sell_price=sell_p, sell_distance_ly=d_ring,
            demand=(int(m["demand"]) if m.get("demand") is not None else None),
            volume_t=cfg.cargo_max_t, revenue_cr=revenue, time_min=cycle_min,
            cr_per_h=cr_per_h, signals=list(site.get("signals") or []),
            signals_updated_at=site.get("signals_updated_at"),
            price_data_date=str(m.get("data_date") or ""), sell_jumps=n_jumps)
        # одно и то же кольцо по одному и тому же минералу могло прийти со
        # страниц — дедуп по (кольцо, символ) с лучшим CR/ч
        key = (off.ring_name, off.symbol)
        prev = best_by_pair.get(key)
        if prev is None or off.cr_per_h > prev.cr_per_h:
            best_by_pair[key] = off

    out = sorted(best_by_pair.values(), key=lambda o: o.cr_per_h, reverse=True)
    stats["offers"] = len(out)
    return out, stats


def mining_offer_details_text(o: MiningOffer, cfg: MiningConfig,
                              attribution: str = "") -> str:
    """Текст детального окна места добычи — с честными источниками и допусками."""
    sig_lines = ["  %s — хотспотов: %s" % (
        s.get("name"), s.get("count") if s.get("count") is not None else "—")
        for s in (o.signals or [])]
    others = [s.get("name") for s in (o.signals or [])
              if s.get("name") != o.target_mineral]
    lines = [
        "Кольцо для добычи: %s" % o.ring_name,
        "  система: %s (координаты %.2f, %.2f, %.2f)" % (o.system_name, o.x, o.y, o.z),
        "  планета/тело: %s; тип кольца: %s; запасы: %s"
        % (o.planet_name, o.ring_type, o.reserve_level),
        "  расстояние от выбранной точки отсчёта: %.1f ly" % o.distance_ly,
        "",
        "Хотспоты и состав кольца (данные сканов базы, не мои домыслы):",
        "  выбранный минерал: %s (%s в базе), хотспотов этого минерала в кольце: %s"
        % (o.target_mineral, o.symbol, o.hotspot_count if o.hotspot_count is not None else "—"),
    ]
    lines += sig_lines[:20]
    if len(sig_lines) > 20:
        lines.append("  ... ещё %d сигналов" % (len(sig_lines) - 20))
    lines += [
        "  Примечание: присутствие других минералов в этом же кольце"
        + ((" (" + ", ".join(others[:8]) + (", ..." if len(others) > 8 else "") + ")")
           if others else "") + " означает только «тоже есть в этом кольце». "
        "Координат контуров отдельных хотспотов в базе Spansh нет — их точное "
        "геометрическое пересечение на месте покажет только сканер в игре.",
        "",
        "Рынок сбыта (только цены из локальной БД проекта, без сети):",
        "  станция продажи: %s (система %s)" % (o.sell_station_name, o.sell_system_name),
        "  перелёт кольцо → рынок: %.1f ly (межсистемное расстояние между "
        "звёздами); прыжков в одну сторону: %d (при дальности прыжка %.1f ly)%s%s"
        % (o.sell_distance_ly, o.sell_jumps, cfg.jump_range_ly,
           ("; лимит фильтра: %d пр." % cfg.max_sell_jumps)
           if cfg.max_sell_jumps is not None else "; лимит прыжков не задан",
           ("; лимит дистанции: %g ly" % cfg.max_sell_dist_ly)
           if cfg.max_sell_dist_ly is not None else ""),
        ("  Рынок сбыта в ТОЙ ЖЕ системе: прыжков 0, дистанция "
         "между системами 0 ly; внутрисистемный перелёт до станции в модели "
         "времени идёт фиксированно t_intra_min (%.1f мин [ОЦЕНКА]), а не 0 мин."
         % cfg.t_intra_min) if o.sell_jumps == 0 else
        "  Дальность считается между координатами систем (не от контура хотспота "
        "на карте кольца) — время суперкруиза внутри системы моделируется через "
        "t_intra / t_jump [ОЦЕНКА].",
        "  цена скупки: %s CR/т; спрос в данных рынка: %s" % (
            "{:,}".format(o.sell_price).replace(",", " "),
            o.demand if o.demand is not None else "—"),
        "  дата цен в локальной БД: %s" % (o.price_data_date or "—"),
        "  дата обновления сканов кольца в базе Spansh: %s" % (o.signals_updated_at or "—"),
        "",
        "Расчёт прибыли (все скорости и времена — [ОЦЕНКА] с вашими параметрами):",
        "  объём трюма: %g т (товар добывается, закупки нет)" % o.volume_t,
        "  выручка за полный трюм: %g т × %s CR = %s CR"
        % (o.volume_t, "{:,}".format(o.sell_price).replace(",", " "),
           "{:,}".format(int(o.revenue_cr)).replace(",", " ")),
        "  время добычи трюма = %g т / %g т/ч [ОЦЕНКА] × 60 = %.1f мин"
        % (o.volume_t, cfg.yield_t_per_h, (o.volume_t / cfg.yield_t_per_h) * 60.0),
        "  время цикла (перелёт к рынку и обратно + посадка + добыча) = %.1f мин"
        % o.time_min,
        "  доходность CR/ч = выручка / время цикла × 60 = %s CR/ч"
        % "{:,.0f}".format(o.cr_per_h).replace(",", " "),
        "  Дисклеймер: расход топлива не учтён; реальная скорость добычи зависит "
        "от инструмента, типа астероидов/хотспотов, навыка и ухода от пиратов. "
        "Цены скупки в сторонних системах зависят от спроса — проверяйте в игре.",
    ]
    if attribution:
        lines += ["", "Источник сканов колец: %s" % attribution]
    return "\n".join(lines)
