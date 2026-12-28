"""Анализ локальной игровой сессии и груза игрока (БЕЗ Qt и БЕЗ сети).

Источники — только локальные файлы игры (Journal.*.log, Cargo.json, Status.json),
форматы проверены на живых журналах игрока 2026-12-27:
- MarketBuy: Type ('lepidolite'), Type_Localised ('Лепидолит'), Count, BuyPrice, TotalCost;
- MarketSell: Type, Count, SellPrice, TotalSale, AvgPricePaid (поля Profit в событии НЕТ —
  фактическая прибыль считается как TotalSale − AvgPricePaid×Count, при целых ценах равно
  (SellPrice − AvgPricePaid)×Count);
- MissionCompleted: Reward (CR);
- Docked: StationServices (строки, чёрный рынок — элемент 'blackmarket');
- Cargo.json: Count и Inventory (Name/Type, Name_Localised/Type_Localised, Count).

Никаких выдуманных полей (JumpDist/StarPos/FuelUsed на локальных журналах игрока
2026-12-27 не обнаружены — на них код НЕ опирается).

История рейсов (list_trip_history): сессия = файл Journal.*.log; разбираются ТОЛЬКО
те же события, что уже читает этот модуль (граница R10-safe), майнинг-события
(MiningRefined и пр.) НЕ парсятся; время CR/ч — та же модель, что у
compute_session_profit.
"""
from __future__ import annotations

import json
import math
import re
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app import journal_tracker
from app.trade_engine import (FRESH_LIMIT_H, STALE_LIMIT_H, TradeConfig,
                              TradeOffer, estimate_time_min)

# Окна отсечения явных простоев/AFK для калибровки [методика отбора замеров]:
MIN_CALIB_SAMPLES = 3
SESSION_MAX_BYTES = 16 * 1024 * 1024
LOOKUP_MAX_BYTES = 8 * 1024 * 1024


def _parse_ts(s):
    if not isinstance(s, str) or not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _num(v) -> float | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    return None


def read_session_events(journal_dir=None, max_bytes: int = SESSION_MAX_BYTES) -> dict:
    """Читает НОВЕЙШИЙ Journal.*.log — это журнал текущей/последней игровой сессии
    (Frontier создаёт новый файл при каждом запуске игры). Возвращает список
    интересующих событий (dict), отсортированных по порядку строк файла."""
    path = journal_tracker.newest_journal_path(journal_dir)
    if path is None:
        return {"events": [], "file": None, "truncated": False}
    try:
        size = path.stat().st_size
        with open(path, "rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
                raw = fh.read().decode("utf-8", errors="replace")
                lines = raw.splitlines()[1:]
                truncated = True
            else:
                raw = fh.read().decode("utf-8", errors="replace")
                lines = raw.splitlines()
                truncated = False
    except OSError:
        return {"events": [], "file": None, "truncated": False}
    wanted = ("MarketBuy", "MarketSell", "MissionCompleted", "Docked", "Undocked",
              "FSDJump", "Loadout")
    out = []
    for line in lines:
        s = line.strip()
        if not s or '"event"' not in s:
            continue
        try:
            ev = json.loads(s)
        except (ValueError, TypeError):
            continue
        if isinstance(ev, dict) and ev.get("event") in wanted:
            out.append(ev)
    return {"events": out, "file": path.name, "truncated": truncated}


def _median_round(vals: list[float]) -> float | None:
    if not vals:
        return None
    return round(statistics.median(vals), 1)


def compute_time_calibration(events: list[dict]) -> dict:
    """Медианы времени игрока по фактическим интервалам timestamp в журнале сессии.

    Смысл интервалов (совпадает с назначением параметров модели trade_engine):
      - t_dock_min — от Docked до следующего Undocked (пребывание/торговля на
        станции; отбираются интервалы 0.2–30 мин, чтобы не брать ночёвку/AFK);
      - t_intra_min — от Undocked до следующего Docked БЕЗ FSDJump между ними
        (перелёт до другой станции/точки с посадкой; 0.2–30 мин);
      - t_jump_min — от FSDJump до следующего Docked БЕЗ другого FSDJump между
        ними (перелёт после выхода из прыжка до стыковки; 0.2–25 мин).
    Если замеров меньше MIN_CALIB_SAMPLES — value=None (не подставляем шум).
    """
    dock_vals, intra_vals, jump_vals = [], [], []
    last_docked_t = None
    last_undocked_t = None
    last_jump_t = None
    jump_pending = False
    undock_pending = False

    for ev in events:
        t = _parse_ts(ev.get("timestamp"))
        if t is None:
            continue
        kind = ev.get("event")
        if kind == "Docked":
            if jump_pending and last_jump_t is not None:
                m = (t - last_jump_t).total_seconds() / 60.0
                if 0.2 <= m <= 25.0:
                    jump_vals.append(m)
                jump_pending = False
            if undock_pending and last_undocked_t is not None:
                m = (t - last_undocked_t).total_seconds() / 60.0
                if 0.2 <= m <= 30.0:
                    intra_vals.append(m)
                undock_pending = False
            last_docked_t = t
        elif kind == "Undocked":
            if last_docked_t is not None:
                m = (t - last_docked_t).total_seconds() / 60.0
                if 0.2 <= m <= 30.0:
                    dock_vals.append(m)
            last_undocked_t = t
            undock_pending = True
            last_docked_t = None
            jump_pending = False
        elif kind == "FSDJump":
            jump_pending = True
            last_jump_t = t
            # После FSDJump перелёт между станциями этой новой системы считается
            # отдельно; сбрасываем внутрисистемный замер предыдущей системы
            undock_pending = False
    out = {}
    for key, vals in (("t_dock_min", dock_vals), ("t_intra_min", intra_vals),
                      ("t_jump_min", jump_vals)):
        out[key] = {"median": _median_round(vals), "n": len(vals),
                    "value": _median_round(vals) if len(vals) >= MIN_CALIB_SAMPLES else None}
    return out


def compute_session_profit(events: list[dict], session_file: str | None = None,
                           truncated: bool = False) -> dict:
    """Фактический торговый и миссионный результат ТЕКУЩЕЙ игровой сессии (по
    новейшему файлу журнала): считается по проверенным полям событий, без домыслов."""
    trade_profit = 0.0
    trade_rev = 0.0
    sold_t = 0.0
    trades_n = 0
    no_cost_n = 0
    missions_cr = 0.0
    missions_n = 0
    first_all = None
    last_trade = None
    for ev in events:
        ts = ev.get("timestamp") if isinstance(ev.get("timestamp"), str) else None
        if ts and first_all is None:
            first_all = ts
        kind = ev.get("event")
        if kind == "MarketSell":
            sell_p = _num(ev.get("SellPrice"))
            cnt = _num(ev.get("Count"))
            total_sale = _num(ev.get("TotalSale"))
            avg_paid = _num(ev.get("AvgPricePaid"))
            if sell_p is None or cnt is None:
                continue
            trades_n += 1
            rev = total_sale if total_sale is not None else sell_p * cnt
            trade_rev += rev
            sold_t += cnt
            if ts:
                last_trade = ts
            if avg_paid is not None:
                trade_profit += (rev - avg_paid * cnt)
            else:
                no_cost_n += 1
        elif kind == "MissionCompleted":
            rw = _num(ev.get("Reward"))
            if rw is not None:
                missions_cr += rw
                missions_n += 1
                if ts:
                    last_trade = ts
    t0 = _parse_ts(first_all)
    t1 = _parse_ts(last_trade)
    span_h = max(0.0, (t1 - t0).total_seconds() / 3600.0) if (t0 and t1 and t1 >= t0) else 0.0
    cr_h_trade = (trade_profit / span_h) if (span_h >= 0.05 and trades_n > 0) else None
    cr_h_total = ((trade_profit + missions_cr) / span_h) if (span_h >= 0.05 and (trades_n > 0 or missions_n > 0)) else None
    return {
        "file": session_file, "truncated": truncated,
        "first_ts": first_all, "last_ts": last_trade, "span_h": span_h,
        "trades_n": trades_n, "sold_t": sold_t, "trade_revenue_cr": round(trade_rev),
        "trade_profit_cr": round(trade_profit), "no_cost_n": no_cost_n,
        "missions_n": missions_n, "missions_cr": round(missions_cr),
        "cr_per_h_trade": cr_h_trade, "cr_per_h_total": cr_h_total,
    }


def read_last_buy_prices(journal_dir=None) -> dict:
    """Последние закупочные цены из событий MarketBuy (новые события перекрывают
    старые) — читаем хвосты до 5 последних файлов журнала суммарно ≤8 МБ.
    Возвращает {type_lower: {'buy_price': float, 'timestamp': str, 'ru': str}}."""
    d = journal_tracker.default_journal_dir() if journal_dir is None else journal_dir
    if d is None:
        return {}
    from pathlib import Path
    d = Path(d)
    try:
        files = sorted(d.glob("Journal.*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return {}
    out: dict = {}
    budget = LOOKUP_MAX_BYTES
    wanted = []
    for p in files[:5]:
        if budget <= 0:
            break
        try:
            size = p.stat().st_size
            take = min(size, budget)
            budget -= take
            with open(p, "rb") as fh:
                fh.seek(size - take)
                raw = fh.read().decode("utf-8", errors="replace")
        except OSError:
            continue
        lines = raw.splitlines()
        # идём с конца файла (новые записи раньше старых) — первая встреча и есть последняя покупка
        for line in reversed(lines):
            if '"MarketBuy"' not in line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("event") != "MarketBuy":
                continue
            tkey = str(ev.get("Type") or "").strip().lower()
            bp = _num(ev.get("BuyPrice"))
            if tkey and bp is not None and tkey not in out:
                out[tkey] = {"buy_price": bp, "timestamp": ev.get("timestamp"),
                             "ru": ev.get("Type_Localised"), "count": ev.get("Count")}
        # не собираем больше файлов сверх бюджета; самое свежее уже в out
        wanted.append(p.name)
    return out


def read_cargo_inventory(journal_dir=None) -> dict:
    """Текущий груз игрока из Cargo.json (точные тонны и названия)."""
    raw = journal_tracker.read_json_file(journal_dir, "Cargo.json")
    if not raw:
        return {"timestamp": None, "count_t": None, "items": [], "found": False}
    items = []
    for it in raw.get("Inventory") or []:
        if not isinstance(it, dict):
            continue
        cnt = _num(it.get("Count"))
        if cnt is None or cnt <= 0:
            continue
        token = it.get("Name") or it.get("Type") or ""
        ru = it.get("Name_Localised") or it.get("Type_Localised") or ""
        items.append({"token": str(token), "name": str(ru or token), "count_t": cnt})
    return {"timestamp": raw.get("timestamp"), "count_t": _num(raw.get("Count")),
            "items": items, "found": True}


def read_blackmarket_stations(journal_dir=None) -> dict:
    """Станции, где в вашем журнале в StationServices события Docked встречался
    элемент 'blackmarket': {station_name_lower: {'name', 'system', 'last_docked'}}.
    Присутствие — проверенный факт вашей посадки; ОТСУТСТВИЕ в этом словаре НЕ
    доказывает отсутствие чёрного рынка (вы могли не причаливать с логом)."""
    lines = journal_tracker._read_tail_lines(journal_tracker.newest_journal_path(journal_dir)) \
        if journal_tracker.newest_journal_path(journal_dir) else None
    out: dict = {}
    from pathlib import Path
    d = journal_tracker.default_journal_dir() if journal_dir is None else Path(journal_dir)
    try:
        files = sorted(d.glob("Journal.*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        files = []
    all_lines = list(lines or [])
    if not all_lines and not files:
        return out
    for p in files[1:6]:
        try:
            raw = p.read_bytes()[-LOOKUP_MAX_BYTES // 6:]
            all_lines.extend(raw.decode("utf-8", errors="replace").splitlines()[1:])
        except OSError:
            continue
    for line in all_lines:
        if '"Docked"' not in line or "blackmarket" not in line.lower():
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("event") != "Docked":
            continue
        svcs = ev.get("StationServices") or []
        if not isinstance(svcs, list):
            continue
        if not any(str(s).lower() == "blackmarket" for s in svcs):
            continue
        name = ev.get("StationName")
        if not isinstance(name, str) or not name.strip():
            continue
        ts = ev.get("timestamp") if isinstance(ev.get("timestamp"), str) else ""
        prev = out.get(name.strip().lower())
        if prev is None or ts >= (prev.get("last_docked") or ""):
            out[name.strip().lower()] = {
                "name": name.strip(), "system": ev.get("StarSystem"), "last_docked": ts}
    return out


def read_player_status_extras(journal_dir=None) -> dict:
    """Топливо, Destination (цель навигатора) и LegalState из Status.json — поля
    проверены на живом Status.json игрока 2026-12-27 (ключи Flags, Fuel, Balance)."""
    raw = journal_tracker.read_json_file(journal_dir, "Status.json")
    if not raw:
        return {}
    fuel = raw.get("Fuel") if isinstance(raw.get("Fuel"), dict) else {}
    dest = raw.get("Destination") if isinstance(raw.get("Destination"), dict) else {}
    return {
        "timestamp": raw.get("timestamp"),
        "fuel_main_t": _num(fuel.get("FuelMain")),
        "fuel_reserve_t": _num(fuel.get("FuelReservoir")),
        "balance_cr": int(raw["Balance"]) if isinstance(raw.get("Balance"), (int, float)) and not isinstance(raw.get("Balance"), bool) else None,
        "legal_state": raw.get("LegalState") if isinstance(raw.get("LegalState"), str) else None,
        "dest_name": dest.get("Name") if isinstance(dest.get("Name"), str) else None,
        "dest_system_id64": int(dest["System"]) if isinstance(dest.get("System"), int) else None,
    }


def _age_flag_simple(age_h: float) -> str:
    """Флаг возраста по порогам 6/24 ч для предложений С Известной датой
    снимка данных рынка; при отсутствии даты вызывающий код сам передаёт
    'unknown' (вердикт 05 §3.2 п.9)."""
    if age_h < FRESH_LIMIT_H:
        return "fresh"
    if age_h <= STALE_LIMIT_H:
        return "aged"
    return "stale"


def evaluate_cargo_offers(items: list[dict], buy_price_lookup: dict,
                          symbol_lookup, market_lookup,
                          origin_coords, origin_system_name: str,
                          origin_id64: int, cfg: TradeConfig,
                          max_radius_ly: float | None = None,
                          max_jumps: int | None = None,
                          now: datetime | None = None) -> list[TradeOffer]:
    """Расчёт выгодного сбыта УЖЕ ЛЕЖАЩЕГО в трюме груза (Cargo.json).

    Объём в строке — РЕАЛЬНЫЕ тонны товара в вашем трюме, ограниченные спросом
    рынка сбыта (demand>0): volume = min(count_t, demand|count_t). Остаток товара
    в трюме сверх спроса честно виден в деталях. Если найдена цена вашей последней
    закупки (MarketBuy журнала) — маржа и прибыль считаются относительно неё
    (source='cargo_sell'); если цена закупки в доступном журнале не найдена —
    в колонках прибыли показана ОЖИДАЕМАЯ ВЫРУЧКА за сбыт (source='cargo_sell_nocost',
    margin_pct=0, чтобы не выдавать выручку за маржу), и это прямо подписано.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    out: list[TradeOffer] = []
    details: dict = {}
    ox, oy, oz = origin_coords if origin_coords is not None else (None, None, None)
    for it in items or []:
        # symbol_lookup(token, ru_or_name) -> FDEV symbol | None
        sym = symbol_lookup(it.get("token"), it.get("name"))
        if not sym:
            continue
        # цена вашей закупки: ищем по внутреннему токену (lepidolite) и символу
        lp = (buy_price_lookup.get(str(it.get("token") or "").strip().lower())
              or buy_price_lookup.get(str(sym).strip().lower()))
        buy_paid = float(lp["buy_price"]) if lp else None
        for m in market_lookup(sym) or []:
            sell_p = int(m.get("sell_price") or 0)
            if sell_p <= 0:
                continue
            m_sys = str(m.get("system_name") or "")
            same_sys = (m_sys.strip().lower() == (origin_system_name or "").strip().lower())
            if same_sys:
                dist = 0.0
                hops = 0
            else:
                if ox is None or m.get("x") is None or m.get("y") is None or m.get("z") is None:
                    continue
                dist = math.sqrt((float(ox) - float(m["x"])) ** 2
                                 + (float(oy) - float(m["y"])) ** 2
                                 + (float(oz) - float(m["z"])) ** 2)
                hops = max(1, math.ceil(dist / cfg.jump_range_ly)) if dist > 1e-9 else 0
            if max_radius_ly is not None and dist > max_radius_ly:
                continue
            if max_jumps is not None and hops > max_jumps:
                continue
            raw_dem = m.get("demand")
            demand = int(raw_dem or 0)
            if cfg.strict_demand and raw_dem is not None and demand == 0:
                continue
            cargo_t = it["count_t"]
            vol = min(cargo_t, demand) if demand > 0 else cargo_t
            if vol <= 0:
                continue
            has_cost = buy_paid is not None and buy_paid > 0
            unit_m = (sell_p - buy_paid) if has_cost else sell_p
            profit = vol * unit_m
            margin_pct = (unit_m / buy_paid * 100.0) if has_cost else 0.0
            if has_cost and unit_m < 0:
                # убыточный сбыт показываем в самом низу, но не выбрасываем —
                # иногда игрок хочет знать, где выйти с минимальным убытком
                pass
            legs_t = [None] if hops == 0 else [dist]
            time_min = estimate_time_min(legs_t, 1, cfg)
            cr_h = (profit / time_min * 60.0) if time_min > 0 else 0.0
            ts_dt = _parse_ts(m.get("data_date"))
            age_h = max(0.0, (now - ts_dt).total_seconds() / 3600.0) if ts_dt else 0.0
            off = TradeOffer(
                buy_station_id=0,
                buy_station_name="Трюм (%s)" % (origin_system_name or "игрок"),
                buy_system_id64=int(origin_id64 or 0),
                sell_station_id=int(m.get("station_id") or 0),
                sell_station_name=str(m.get("station_name") or ""),
                sell_system_id64=int(m.get("system_id64") or 0),
                symbol=sym,
                commodity_name=str(it.get("name") or m.get("system_name") or sym),
                category="",
                unit_margin_cr=int(round(unit_m)),
                margin_pct=margin_pct,
                volume_t=vol, profit_cr=int(round(profit)),
                hops=hops, distance_ly=dist, time_min=time_min,
                cr_per_h=cr_h, legs=1, data_age_h=age_h,
                data_date=str(m.get("data_date") or ""),
                source="cargo_sell" if has_cost else "cargo_sell_nocost",
                # Вердикт 05 §3.2 п.9: data_date отсутствует — честный
                # 'unknown' вместо ложного 'fresh' (образец quick_check).
                age_flag=("unknown" if ts_dt is None
                          else _age_flag_simple(age_h)))
            out.append(off)
            details[(off.sell_station_id, off.symbol)] = {
                "sell_p": sell_p, "buy_paid": buy_paid, "cargo_t": cargo_t,
                "sell_system_name": m_sys,
                "buy_ts": (lp or {}).get("timestamp"), "demand": demand}
    out.sort(key=lambda o: (0 if o.source == "cargo_sell" else 1, -o.cr_per_h, -o.profit_cr))
    return out, details


def read_res_sites(journal_dir=None, max_files: int = 10,
                   max_total_bytes: int = 10 * 1024 * 1024) -> list[dict]:
    """Точки «Место добычи ресурсов» (Resource Extraction Site) из журнала игрока.

    Формат проверен живьём 2026-12-27: событие FSSSignalDiscovered с
    SignalType='ResourceExtraction', поля SystemAddress (id64 системы),
    SignalName (внутренний токен сценария), SignalName_Localised (точное
    русское название игрока — напр. 'Место добычи ресурсов [низк.]'), timestamp.
    Имя и координаты системы берём из событий положения (Location/FSDJump/Docked
    с StarSystem и StarPos — поле StarPos проверено в живом журнале). Координат
    самой точки RES внутри системы в этом событии НЕТ — мы их не выдумываем.
    """
    from pathlib import Path
    d = journal_tracker.default_journal_dir() if journal_dir is None else Path(journal_dir)
    if d is None:
        return []
    try:
        files = sorted(d.glob("Journal.*.log"), key=lambda p: p.stat().st_mtime)
    except OSError:
        return []
    files = files[-max_files:]
    budget = max_total_bytes
    chunks = []
    for p in reversed(files):
        if budget <= 0:
            break
        try:
            size = p.stat().st_size
            take = min(size, budget)
            budget -= take
            with open(p, "rb") as fh:
                fh.seek(size - take)
                raw = fh.read().decode("utf-8", errors="replace")
            lines = raw.splitlines()
            if size > take:
                lines = lines[1:]
            chunks.append(lines)
        except OSError:
            continue
    # восстанавливаем хронологию (от старого блока к новому)
    sys_pos: dict = {}
    sys_names: dict = {}
    cur_id, cur_name, cur_xyz = None, None, (None, None, None)
    dedup: dict = {}
    ordered_lines = [ln for block in reversed(chunks) for ln in block]
    for line in ordered_lines:
        if '"event"' not in line:
            continue
        if not ('"StarSystem"' in line or '"ResourceExtraction"' in line):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        kind = ev.get("event")
        if kind in ("Location", "FSDJump", "Docked", "Undocked", "CarrierJump"):
            sn = ev.get("StarSystem")
            sa = ev.get("SystemAddress")
            sp = ev.get("StarPos")
            xyz = tuple(float(v) for v in sp[:3]) if (isinstance(sp, list) and len(sp) >= 3
                                                      and all(isinstance(v, (int, float)) for v in sp[:3])) else cur_xyz
            if kind in ("Location", "FSDJump", "CarrierJump") and isinstance(sn, str) and sn.strip():
                cur_name = sn.strip()
            if isinstance(sa, int):
                cur_id = sa
            cur_xyz = xyz
            if cur_id is not None and cur_name:
                sys_names[cur_id] = cur_name
                sys_pos[cur_id] = cur_xyz
        elif kind == "FSSSignalDiscovered" and ev.get("SignalType") == "ResourceExtraction":
            sa = ev.get("SystemAddress") if isinstance(ev.get("SystemAddress"), int) else cur_id
            sname = sys_names.get(sa) or cur_name
            if not sname:
                continue
            label = ev.get("SignalName_Localised") or ev.get("SignalName")
            if not isinstance(label, str) or not label.strip():
                continue
            token = ev.get("SignalName") if isinstance(ev.get("SignalName"), str) else ""
            key = (sa or sname.lower(), label.strip(), token)
            xyz = sys_pos.get(sa) or cur_xyz
            ts = ev.get("timestamp") if isinstance(ev.get("timestamp"), str) else None
            dedup[key] = {
                "system_name": sname, "system_id64": sa, "label": label.strip(),
                "timestamp": ts, "x": xyz[0] if xyz else None,
                "y": xyz[1] if xyz else None, "z": xyz[2] if xyz else None,
                "signal_token": token,
            }
    return list(dedup.values())


def read_scanned_ring_confirmations(journal_dir=None) -> dict:
    """Подтверждённые вашим бортовым сканером кольца из событий `Scan` журнала.

    Формат проверен живьём на журнале игрока 2026-12-27:
    {"event":"Scan","BodyName":"HIP 97940 2","Rings":[{"Name":"HIP 97940 2 A Ring",
      "RingClass":"eRingClass_Icy",...}]}. Возвращает {ring_name: last_timestamp}.
    Это подтверждение существования кольца у тела — НЕ скан хотспотов (те только DSS)."""
    path = journal_tracker.newest_journal_path(journal_dir)
    if path is None:
        return {}
    lines = journal_tracker._read_tail_lines(path)
    out: dict = {}
    for line in lines or []:
        if '"Scan"' not in line or '"Rings"' not in line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("event") != "Scan" or not isinstance(ev.get("Rings"), list):
            continue
        ts = ev.get("timestamp") if isinstance(ev.get("timestamp"), str) else ""
        for rg in ev["Rings"]:
            if isinstance(rg, dict) and isinstance(rg.get("Name"), str) and rg["Name"].strip():
                rname = rg["Name"].strip()
                if rname not in out or ts >= out[rname]:
                    out[rname] = ts
    return out


# === История рейсов из журнала (пункт 10 этапа 06B; R10-safe граница) =========

TRIP_FILE_MAX_BYTES = 8 * 1024 * 1024

_CR_PER_H_MODEL_NOTE = ("CR/ч — [ОЦЕНКА]: прибыль строки делится на длительность сессии "
                        "(первое событие → последняя сделка; та же модель времени, что "
                        "у compute_session_profit)")


@dataclass
class TripRow:
    """Одна строка истории рейсов: сессия (файл Journal.*.log) × товар.

    system/station — последняя разобранные события положения файла (Location/
    FSDJump/CarrierJump/Docked/Undocked через journal_tracker.parse_player_location;
    если сессия закончилась вне станции — последняя Docked этого файла); если не
    разбирается — пустая строка (честно, без домыслов).
    profit_cr = None, если у продаж файла нет AvgPricePaid (прибыль неизвестна).
    """
    file: str
    date_iso: str = ""
    system: str = ""
    station: str = ""
    commodity: str = ""
    volume_t: float = 0.0
    revenue_cr: float = 0.0
    profit_cr: float | None = None
    cr_per_h: float | None = None
    model_note: str = ""
    warnings: list = field(default_factory=list)


def _commodity_names_from_db(db_path) -> dict:
    """{symbol.lower(): имя} из таблицы fdev_commodity ed.db (только чтение).
    Используется как резервное имя товара, если в событии журнала нет
    Type_Localised. При недоступной БД — пустой словарь (имена из журнала)."""
    out: dict = {}
    if not db_path:
        return out
    try:
        import sqlite3 as _sqlite3
        from pathlib import Path as _Path
        p = _Path(db_path)
        if not p.exists():
            return out
        con = _sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            for sym, name in con.execute(
                    "SELECT symbol, name FROM fdev_commodity "
                    "WHERE symbol IS NOT NULL AND name IS NOT NULL"):
                key = str(sym).strip().lower()
                if key:
                    out.setdefault(key, str(name).strip())
        finally:
            con.close()
    except Exception:  # noqa: BLE001 — имена товара не должны ронять историю рейсов
        return {}
    return out


def _trip_rows_from_file(path, commodity_names: dict) -> list[TripRow]:
    """Строки истории рейсов ОДНОГО файла журнала (сессия = файл). Обрезанный
    или битый файл не роняет разбор: хвост читается с бюджетом TRIP_FILE_MAX_BYTES,
    первая (возможно обрезанная) строка после seek отбрасывается, битые строки
    JSON пропускаются с честной пометкой в warnings."""
    warns: list[str] = []
    truncated = False
    try:
        size = path.stat().st_size
        with open(path, "rb") as fh:
            if size > TRIP_FILE_MAX_BYTES:
                fh.seek(size - TRIP_FILE_MAX_BYTES)
                raw = fh.read().decode("utf-8", errors="replace")
                truncated = True
            else:
                raw = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return [TripRow(file=path.name,
                        warnings=["файл не читается (ошибка доступа) — данные рейса пропущены"])]
    lines = raw.splitlines()
    if truncated:
        lines = lines[1:]
        warns.append("файл больше %d МБ — прочитан только хвост, старые события могут отсутствовать"
                     % (TRIP_FILE_MAX_BYTES // (1024 * 1024)))
    # Те же события, что уже читает read_session_events (R10-safe: майнинг НЕ парсим)
    wanted = ("MarketBuy", "MarketSell", "MissionCompleted", "Docked", "Undocked",
              "FSDJump", "Loadout")
    events = []
    broken_n = 0
    first_any_ts = None
    for line in lines:
        s = line.strip()
        if not s or '"event"' not in s:
            continue
        try:
            ev = json.loads(s)
        except (ValueError, TypeError):
            broken_n += 1
            continue
        if not isinstance(ev, dict):
            continue
        ts = ev.get("timestamp")
        if first_any_ts is None and isinstance(ts, str) and ts:
            first_any_ts = ts
        if ev.get("event") in wanted:
            events.append(ev)
    if broken_n:
        warns.append("%d повреждённых/недописанных строк пропущено (журнал пишется живьём)" % broken_n)
    # Позиция (система/станция) — существующий парсер положения журнала; если
    # сессия закончилась в космосе (Undocked сбросил станцию) — последняя
    # разобранная стыковка (Docked) файла, честно из тех же событий
    loc = journal_tracker.parse_player_location(lines)
    last_docked = ""
    for ev in events:
        if ev.get("event") == "Docked":
            sn = ev.get("StationName")
            if isinstance(sn, str) and sn.strip():
                last_docked = sn.strip()
    station = (loc or {}).get("station") or last_docked
    date_iso = first_any_ts[:10] if (first_any_ts and len(first_any_ts) >= 10) else ""
    if not date_iso:
        m = re.search(r"Journal\.(\d{4}-\d{2}-\d{2})T\d{6}", path.name)
        if m:
            date_iso = m.group(1)
    # Группировка продаж по товару (поля — те же, что проверял compute_session_profit)
    agg: dict = {}
    order: list = []
    for ev in events:
        if ev.get("event") != "MarketSell":
            continue
        sell_p = _num(ev.get("SellPrice"))
        cnt = _num(ev.get("Count"))
        if sell_p is None or cnt is None:
            continue
        total_sale = _num(ev.get("TotalSale"))
        rev = total_sale if total_sale is not None else sell_p * cnt
        avg_paid = _num(ev.get("AvgPricePaid"))
        token = str(ev.get("Type") or "").strip()
        key = token.lower()
        if key not in agg:
            agg[key] = {"token": token, "ru": str(ev.get("Type_Localised") or "").strip(),
                        "volume_t": 0.0, "revenue_cr": 0.0,
                        "profit_cr": 0.0, "has_cost": False, "no_cost_n": 0}
            order.append(key)
        a = agg[key]
        a["volume_t"] += cnt
        a["revenue_cr"] += rev
        if avg_paid is not None:
            a["profit_cr"] += rev - avg_paid * cnt
            a["has_cost"] = True
        else:
            a["no_cost_n"] += 1
    if not order:
        return []
    # Длительность сессии — ТА ЖЕ модель, что у compute_session_profit (не изобретаем)
    prof = compute_session_profit(events, path.name, truncated)
    span_h = prof.get("span_h") or 0.0
    rows: list[TripRow] = []
    for key in order:
        a = agg[key]
        name = a["ru"] or commodity_names.get(key) or a["token"]
        profit = a["profit_cr"] if a["has_cost"] else None
        row_warns = list(warns)
        if a["no_cost_n"]:
            row_warns.append("%d продажа(ы) без AvgPricePaid — в прибыль не вошли "
                             "(выручка учтена)" % a["no_cost_n"])
        cr_h = round(profit / span_h) if (profit is not None and span_h >= 0.05) else None
        rows.append(TripRow(
            file=path.name, date_iso=date_iso,
            system=(loc or {}).get("system") or "",
            station=station,
            commodity=name, volume_t=round(a["volume_t"], 2),
            revenue_cr=round(a["revenue_cr"]),
            profit_cr=round(profit) if profit is not None else None,
            cr_per_h=cr_h, model_note=_CR_PER_H_MODEL_NOTE,
            warnings=row_warns))
    return rows


def list_trip_history(journal_dir=None, db_path=None, limit=None) -> list[TripRow]:
    """История рейсов из ВСЕХ файлов Journal.*.log каталога журнала (те же пути,
    что и у существующих кнопок: journal_dir по умолчанию = ED_JOURNAL_DIR /
    папка игры). Сессия = файл; строки — по товару (группировка MarketSell).
    Разбираются ТОЛЬКО уже читаемые этим модулем события (R10-safe); майнинг-
    события (MiningRefined и пр.) игнорируются. Обрезанные/старые/битые файлы
    не роняют разбор — честные пометки в warnings. db_path (ed.db, только
    чтение) — резервные имена товара из fdev_commodity, если в журнале нет
    Type_Localised. Пустой журнал/каталог — пустой список (сообщение даёт
    format_trip_history_text).

    limit (опционально, R72-1): максимум разбираемых файлов — самые свежие по
    mtime (каталог журнала растёт годами; полный обход в UI-потоке блокировал
    окно). По умолчанию None — разбираются ВСЕ файлы (прежнее поведение)."""
    from pathlib import Path
    d = journal_tracker.default_journal_dir() if journal_dir is None else Path(journal_dir)
    if d is None or not d.is_dir():
        return []
    try:
        files = sorted(d.glob("Journal.*.log"), key=lambda p: p.name)
    except OSError:
        return []
    if limit is not None and int(limit) > 0:
        try:
            files = sorted(files, key=lambda p: p.stat().st_mtime,
                           reverse=True)[:int(limit)]
        except OSError:
            files = files[-int(limit):]
    names = _commodity_names_from_db(db_path)
    rows: list[TripRow] = []
    for p in files:
        rows.extend(_trip_rows_from_file(p, names))
    rows.sort(key=lambda r: (r.date_iso or "", r.file), reverse=True)
    return rows


def format_trip_history_text(rows) -> str:
    """Текст диалога «История рейсов из журнала» для интегратора (window.py)."""
    if not rows:
        return ("Рейсы не найдены: в каталоге журнала нет файлов Journal.*.log "
                "с событиями продажи на рынке (MarketSell) — либо каталог журнала "
                "не найден/пуст. Разбираются только события рынка; майнинг и "
                "прочие события в этот отчёт не входят.")
    lines = ["История рейсов из игрового журнала (сессия = один файл Journal.*.log).",
             "Модель времени: " + _CR_PER_H_MODEL_NOTE, ""]
    for r in rows:
        place = " / ".join(x for x in (r.system, r.station) if x) or "система/станция не разобрана"
        profit_s = ("%d CR" % r.profit_cr) if r.profit_cr is not None \
            else "неизвестна (нет AvgPricePaid)"
        crh_s = ("%d CR/ч [ОЦЕНКА]" % r.cr_per_h) if r.cr_per_h is not None else "—"
        lines.append("%s | %s | %s" % (r.date_iso or "дата неизвестна", r.file, place))
        lines.append("    %s: %g т, выручка %d CR, прибыль %s, %s"
                     % (r.commodity, r.volume_t, round(r.revenue_cr), profit_s, crh_s))
        for w in r.warnings:
            lines.append("    ! %s" % w)
    return "\n".join(lines)
