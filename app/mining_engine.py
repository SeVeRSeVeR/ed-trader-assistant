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
    is_res: bool = False           # True — точка Resource Extraction Site из журнала FSS, не кольцо
    player_scanned_at: str | None = None  # дата события Scan игрока, подтвердившего это кольцо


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

    t_mine_min = (cfg.cargo_max_t / cfg.yield_t_per_h) * 60.0
    best_by_pair = {}
    for site in sites or []:
        # Если target_mineral задан (скан с фильтром конкретного минерала) — считаем его.
        # Если НЕ задан («Любой минерал») — перебираем ВСЕ сигналы кольца и выбираем
        # минерал + рынок сбыта с максимальным CR/час цикла (раньше здесь стоял
        # target_mineral=None -> поиск символа по пустой строке -> unmapped_symbol
        # на каждом сайте и полный ноль результатов).
        target_fixed = (site.get("target_mineral") or "").strip()
        if target_fixed:
            hmap = {str(s.get("name") or "").strip().lower(): s.get("count")
                    for s in (site.get("signals") or []) if isinstance(s, dict)}
            hc0 = site.get("hotspot_count")
            if hc0 is None:
                hc0 = hmap.get(target_fixed.lower())
            mineral_cands = [(target_fixed, hc0)]
        else:
            mineral_cands = [(str(s["name"]), int(s.get("count") or 0))
                             for s in (site.get("signals") or [])
                             if isinstance(s, dict) and s.get("name")]
        if not mineral_cands:
            stats["unmapped_symbol"] += 1
            continue

        sx, sy, sz = _f(site.get("x")), _f(site.get("y")), _f(site.get("z"))
        best_site = None
        any_symbol_mapped = False
        for mineral_name, hc in mineral_cands:
            sym = site.get("symbol") or symbol_lookup(mineral_name)
            if not sym:
                continue
            any_symbol_mapped = True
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
            for m, sell_p, d_ring, n_jumps in markets:
                t_fly = leg_time_min(d_ring, cfg)
                cycle_min = 2.0 * t_fly + cfg.t_dock_min + t_mine_min
                revenue = cfg.cargo_max_t * sell_p
                cr_per_h = (revenue / cycle_min * 60.0) if cycle_min > 0 else 0.0
                if cr_per_h < cfg.min_cr_per_h:
                    continue
                cand = (cr_per_h, cycle_min, m, sell_p, d_ring, revenue, n_jumps,
                        sym, mineral_name, hc)
                if best_site is None or cand[0] > best_site[0]:
                    best_site = cand
        if best_site is None:
            if any_symbol_mapped:
                stats["no_local_market"] += 1
            else:
                stats["unmapped_symbol"] += 1
            continue
        cr_per_h, cycle_min, m, sell_p, d_ring, revenue, n_jumps, sym, chosen_min, chosen_hc = best_site
        off = MiningOffer(
            system_name=str(site.get("system_name") or ""),
            planet_name=str(site.get("planet_name") or ""),
            ring_name=str(site.get("ring_name") or ""),
            ring_type=str(site.get("ring_type") or ""),
            reserve_level=str(site.get("reserve_level") or "—"),
            distance_ly=_f(site.get("distance_ly")),
            target_mineral=str(chosen_min or sym),
            symbol=sym,
            hotspot_count=(int(chosen_hc)
                           if chosen_hc is not None else None),
            x=sx, y=sy, z=sz,
            sell_station_name=str(m.get("station_name") or ""),
            sell_system_name=str(m.get("system_name") or ""),
            sell_price=sell_p, sell_distance_ly=d_ring,
            demand=(int(m["demand"]) if m.get("demand") is not None else None),
            volume_t=cfg.cargo_max_t, revenue_cr=revenue, time_min=cycle_min,
            cr_per_h=cr_per_h, signals=list(site.get("signals") or []),
            signals_updated_at=site.get("signals_updated_at"),
            price_data_date=str(m.get("data_date") or ""), sell_jumps=n_jumps)
        # одно кольцо — одна итоговая строка с его лучшим минералом и лучшим рынком
        key = (off.ring_name, off.system_name)
        prev = best_by_pair.get(key)
        if prev is None or off.cr_per_h > prev.cr_per_h:
            best_by_pair[key] = off

    out = sorted(best_by_pair.values(), key=lambda o: o.cr_per_h, reverse=True)
    stats["offers"] = len(out)
    return out, stats


def evaluate_res_sites(res_items, cfg: MiningConfig, target_mineral: str | None,
                       candidate_minerals: list[str], symbol_lookup, market_lookup,
                       origin_coords=None, max_dist_ly: float | None = None,
                       only_system_name: str | None = None):
    """Оценка точек «Место добычи ресурсов» (Resource Extraction Site), найденных
    сканером игрока FSS (события журнала FSSSignalDiscovered).

    Важно о фактах: RES — НЕ планетарное кольцо с минеральным хотспотом. Состав
    астероидов внутри точки RES в журнале не фиксируется. Поэтому:
    - если задан target_mineral — оценка сбыта строго по этому товару (при условии,
      что игрок добыл им полный трюм);
    - если target_mineral=None («Любой») — для оценки подбирается лучший по CR/ч
      товар из candidate_minerals (список торгуемых минералов), и это прямо
      подписывается как МОДЕЛЬНЫЙ допуск, а НЕ факт состава астероидов точки.
    hotspоt_count у RES всегда None (контуров хотспотов там нет)."""
    stats = {"input_items": len(res_items or []), "out_of_scope": 0,
             "no_local_market": 0, "offers": 0}
    t_mine_min = (cfg.cargo_max_t / cfg.yield_t_per_h) * 60.0
    ox, oy, oz = origin_coords if origin_coords is not None else (None, None, None)
    want_sys = (only_system_name or "").strip().lower()
    out: dict = {}
    for item in res_items or []:
        sname = str(item.get("system_name") or "").strip()
        if not sname:
            continue
        if want_sys and sname.lower() != want_sys:
            stats["out_of_scope"] += 1
            continue
        ix, iy, iz = item.get("x"), item.get("y"), item.get("z")
        if ix is not None and ox is not None:
            dist_sys = math.sqrt((float(ix) - ox) ** 2 + (float(iy) - oy) ** 2
                                 + (float(iz) - oz) ** 2)
        else:
            dist_sys = 0.0 if (not want_sys or sname.lower() == want_sys) else None
        if max_dist_ly is not None and dist_sys is not None and dist_sys > float(max_dist_ly) + 1e-6:
            stats["out_of_scope"] += 1
            continue
        min_names = [target_mineral.strip()] if target_mineral else list(candidate_minerals or [])
        best_cand = None
        any_mapped = False
        for mname in min_names:
            sym = symbol_lookup(mname)
            if not sym:
                continue
            any_mapped = True
            for m in market_lookup(sym) or []:
                if cfg.sell_system_name and str(m.get("system_name") or "").strip().lower() \
                        != cfg.sell_system_name.strip().lower():
                    continue
                if m.get("x") is None or m.get("y") is None or m.get("z") is None:
                    continue
                sell_p = int(m.get("sell_price") or 0)
                if sell_p <= 0:
                    continue
                m_sys = str(m.get("system_name") or "").strip().lower()
                same_sys = bool(m_sys and m_sys == sname.lower())
                if same_sys:
                    d_ring = 0.0
                else:
                    if ix is None or m.get("x") is None:
                        continue
                    d_ring = math.sqrt((float(ix) - float(m["x"])) ** 2
                                       + (float(iy) - float(m["y"])) ** 2
                                       + (float(iz) - float(m["z"])) ** 2)
                if cfg.max_sell_dist_ly is not None and d_ring > cfg.max_sell_dist_ly:
                    continue
                n_jumps = 0 if d_ring < 0.1 else max(
                    1, math.ceil(d_ring / max(0.1, cfg.jump_range_ly)))
                if cfg.max_sell_jumps is not None and n_jumps > cfg.max_sell_jumps:
                    continue
                t_fly = leg_time_min(d_ring, cfg)
                cycle_min = 2.0 * t_fly + cfg.t_dock_min + t_mine_min
                revenue = cfg.cargo_max_t * sell_p
                cr_per_h = (revenue / cycle_min * 60.0) if cycle_min > 0 else 0.0
                if cr_per_h < cfg.min_cr_per_h:
                    continue
                cand = (cr_per_h, cycle_min, m, sell_p, d_ring, revenue, n_jumps, sym, mname)
                if best_cand is None or cand[0] > best_cand[0]:
                    best_cand = cand
        if best_cand is None:
            if any_mapped:
                stats["no_local_market"] += 1
            continue
        cr_per_h, cycle_min, m, sell_p, d_ring, revenue, n_jumps, sym, chosen_min = best_cand
        off = MiningOffer(
            system_name=sname, planet_name="точка RES в космосе (не планета)",
            ring_name=str(item.get("label") or "Место добычи ресурсов"),
            ring_type="RES", reserve_level="—",
            distance_ly=(dist_sys if dist_sys is not None else 0.0),
            target_mineral=chosen_min, symbol=sym, hotspot_count=None,
            x=float(ix or 0.0), y=float(iy or 0.0), z=float(iz or 0.0),
            sell_station_name=str(m.get("station_name") or ""),
            sell_system_name=str(m.get("system_name") or ""),
            sell_price=sell_p, sell_distance_ly=d_ring,
            demand=(int(m["demand"]) if m.get("demand") is not None else None),
            volume_t=cfg.cargo_max_t, revenue_cr=revenue, time_min=cycle_min,
            cr_per_h=cr_per_h, signals=[],
            signals_updated_at=item.get("timestamp"),
            price_data_date=str(m.get("data_date") or ""), sell_jumps=n_jumps,
            is_res=True)
        key = (sname.lower(), off.ring_name.lower(), sym)
        if key not in out or off.cr_per_h > out[key].cr_per_h:
            out[key] = off
    offers = sorted(out.values(), key=lambda o: o.cr_per_h, reverse=True)
    stats["offers"] = len(offers)
    return offers, stats


def _res_details_text(o: MiningOffer, cfg: MiningConfig, attribution: str = "") -> str:
    sell_s = "{:,}".format(o.sell_price).replace(",", " ")
    rev_s = "{:,}".format(int(o.revenue_cr)).replace(",", " ")
    lines = [
        "Место добычи: %s" % o.ring_name,
        "  тип: точка Resource Extraction Site (RES) — скопление астероидов в космосе,",
        "  а не кольцо планеты с минеральным хотспотом.",
        "  система: %s (координаты системы %.2f, %.2f, %.2f)" % (o.system_name, o.x, o.y, o.z),
        "  дата сканирования этого сигнала вашим FSS в игре: %s" % (o.signals_updated_at or "—"),
        "  расстояние от точки отсчёта до системы точки RES: %.1f ly" % o.distance_ly,
        "",
        "Что проверено фактом, а что — модель:",
        "  ФАКТ: этот сигнал (тип ResourceExtraction, название «%s») зафиксирован в вашем" % o.ring_name,
        "  игровом журнале событием FSSSignalDiscovered (сканер системы FSS). В базе Spansh",
        "  поля для точек RES нет, поэтому поиск колец его раньше не показывал.",
        "  ФАКТ: состав конкретных астероидов внутри этой точки RES в журнале НЕ записан.",
        "  Поэтому программа НЕ присваивает точке «число хотспотов» и не утверждает состав руды.",
        "  РАСЧЁТНЫЙ ТОВАР ДЛЯ ОЦЕНКИ: «%s» (%s). Если вы выбрали «Любой минерал», "
        "программа подобрала товар с лучшей доходностью из торгуемых минералов — "
        "проверьте состав руды в игре на самой точке; расчёт ниже справедлив, "
        "если вы загрузите этим товаром полный трюм." % (o.target_mineral, o.symbol),
    ]
    lines += [
        "",
        "Рынок сбыта (цены только из локальной ed.db, без сети):",
        "  станция продажи: %s (система %s)" % (o.sell_station_name, o.sell_system_name),
        "  перелёт система точки RES → рынок: %.1f ly (межсистемное расстояние между "
        "звёздами); прыжков в одну сторону: %d (дальность прыжка %.1f ly)"
        % (o.sell_distance_ly, o.sell_jumps, cfg.jump_range_ly),
        "  цена скупки: %s CR/т; спрос в данных рынка: %s" % (
            sell_s, o.demand if o.demand is not None else "—"),
        "  дата цен в локальной БД: %s" % (o.price_data_date or "—"),
        "",
        "Расчёт доходности (все времена и скорость — [ОЦЕНКА] с вашими параметрами):",
        "  объём трюма: %g т; выручка за полный трюм = %g × %s = %s CR" % (
            o.volume_t, o.volume_t, sell_s, rev_s),
        "  время добычи трюма = %g т / %g т/ч × 60 = %.1f мин [ОЦЕНКА]" % (
            o.volume_t, cfg.yield_t_per_h, (o.volume_t / cfg.yield_t_per_h) * 60.0),
        "  время цикла (перелёт к рынку и обратно + посадка + добыча) = %.1f мин; "
        "внутри одной системы перелёт моделируется t_intra_min (%.1f мин)" % (
            o.time_min, cfg.t_intra_min),
        "  доходность = выручка / время цикла × 60 = %s CR/ч" % (
            "{:,.0f}".format(o.cr_per_h).replace(",", " ")),
        "  Дисклеймер: топливо не вычтено; реальная скорость зависит от лазеров/буров и "
        "состава астероидов; уровень угрозы в названии точки ([низк.] и т.п.) — пометка "
        "сложности от игры. Координат самой точки RES внутри системы в событии FSS нет — "
        "в навигации игры она выбирается по её названию.",
    ]
    if attribution:
        lines += ["", "Источники: %s" % attribution]
    return "\n".join(lines)


def mining_offer_details_text(o: MiningOffer, cfg: MiningConfig,
                              attribution: str = "") -> str:
    """Текст детального окна места добычи — с честными источниками и допусками."""
    if getattr(o, "is_res", False):
        return _res_details_text(o, cfg, attribution)
    sig_lines = ["  %s — хотспотов: %s" % (
        s.get("name"), s.get("count") if s.get("count") is not None else "—")
        for s in (o.signals or [])]
    others = [s.get("name") for s in (o.signals or [])
              if s.get("name") != o.target_mineral]
    lines = [
        "Кольцо для добычи: %s" % o.ring_name,
        "  система: %s (координаты %.2f, %.2f, %.2f)" % (o.system_name, o.x, o.y, o.z),
        "  планета/тело (владелец кольца): %s; тип кольца: %s; запасы: %s"
        % (o.planet_name, o.ring_type, o.reserve_level),
        "  расстояние от выбранной точки отсчёта: %.1f ly" % o.distance_ly,
        "",
        "Куда лететь и почему в списке FSS нет строки этого кольца:",
        "  В навигации выбирайте именно тело «%s» — кольцо принадлежит ему. Не путайте" % o.planet_name,
        "  с его спутниками: спутник с маленькой буквой a/b/c в имени (например «... a») —",
        "  это отдельное тело, и это кольцо у него не находится.",
        ("  Подтверждение вашим бортовым сканером: ВАШ журнал записал это кольцо в событии"
         if getattr(o, "player_scanned_at", None) else
         "  Подтверждение вашим бортовым сканером: в текущем хвосте журнала события Scan с"),
        (("  Scan по этому кольцу на %s — кольцо подтверждено игрой." % o.player_scanned_at)
         if getattr(o, "player_scanned_at", None) else
         "  этим кольцом пока не найдено (кольцо пока только из базы сканов Spansh)."),
        "  Хотспоты минералов внутри кольца в игре проявляются после запуска в ЭТО кольцо",
        "  зондов модуля Detailed Surface Scanner (DSS — детализированный сканер поверхности).",
        "  Короткий бортовой скан планеты показывает только само кольцо, а панель FSS выдаёт",
        "  навигационные сигналы (напр. «Место добычи ресурсов» — точка RES в космосе) и сигналы",
        "  «Участок для планетарной добычи ресурсов» — это НАЗЕМНЫЕ участки на поверхности",
        "  планеты для SRV, а не хотспоты космического кольца.",
        "",
        "Хотспоты и состав кольца (данные чужих сканов из базы Spansh, не ваш скан в игре):",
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
        "  дата сканов кольца в базе Spansh (прошлые сканы других игроков, не ваш скан): %s" % (o.signals_updated_at or "—"),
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
