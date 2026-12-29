"""Трекер активного маршрута (вердикт 03, раздел 4; проект S3).

Ведёт покупки/продажи ОДНОГО маршрута (купить символ на станции A -> продать
на станции B) по локальному игровому журналу Journal.*.log.

Железные границы (вердикт §4.3, условие возврата §4.2):
- только чтение локальных файлов журнала (механизмы journal_tracker /
  ED_JOURNAL_DIR) — НОЛЬ сетевых вызовов, НОЛЬ подпроцессов;
- без трея/оверлеев/авто-действий/перехвата ввода;
- честность чисел — только фактические поля событий; частичная сделка
  показывается честно; чужой/ранний груз помечается «не сопоставлено с
  покупкой маршрута»; profit = TotalSale - TotalCost сопоставленных сделок
  (в событиях журнала полей комиссии/Profit НЕТ — они не вычитываются и
  об этом прямо сказано в строке завершения).

Состав полей событий проверен read-only на живых журналах игрока
2026-12-29 (Journal.2026-12-27T000719.01.log, Journal.2026-12-27T145418.01.log):
- MarketBuy: timestamp, event, MarketID(int), Type, Type_Localised, Count,
  BuyPrice, TotalCost — имени станции в событии НЕТ;
- MarketSell: timestamp, event, MarketID(int), Type, Type_Localised, Count,
  SellPrice, TotalSale, AvgPricePaid — поля Profit/комиссии НЕТ;
- Docked: StarSystem, StationName, SystemAddress, MarketID;
  Location: Docked(bool), StarSystem; FSDJump/CarrierJump: StarSystem;
  Loadout: CargoCapacity (фактический трюм с модулями).
Принадлежность MarketBuy/MarketSell определяется ТЕКУЩИМ состоянием стыковки
трекера; совпадение с точкой маршрута — по (имя станции, система) с
нормализацией регистра/пробелов; MarketID события — только ДОПОЛНИТЕЛЬНАЯ
сверка, никогда не основной ключ (вердикт §4.7, §8.2 В: id-пространства
источников НЕ смешиваются).

Модуль чистый: без Qt, без сети, без записи настроек. Персист состояния —
ответ вызывающей стороны (вердикт §4.8: AppSettings.active_route в
settings.json; поле читается вызывающей стороной через getattr). Модуль даёт
to_dict/from_dict и явный API с путём, переданным вызывающей стороной:
load_route_state(path)/save_route_state(path, state).

Производный view «следующая цель» для оверлея (batch 2026-12-29-major,
EXEC-P4) — ЧИСТАЯ функция next_goal(state, position, now=None): машину шагов
RouteTracker не дублирует, читает состояние и позицию как факт журнала
(план _expert_reports/major-p4-analysis.md §2).

Timestamp-правило (вердикт §4.8): событие засчитывается в план ТОЛЬКО если
timestamp события >= started_ts (момент взятия маршрута, UTC ISO); события до
старта — «история» (закрывает вчерашний хвост журнала и перезапуск в середине
маршрута). Битые/недописанные JSON-строки пропускаются со счётчиком в
log.debug (живой журнал пишется посимвольно); непредвиденные ошибки —
log.warning; пустых except НЕТ.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

from app import journal_tracker

log = logging.getLogger("app.route_tracker")

# Версия состояния маршрута (вердикт §4.8: version:int>=1).
STATE_VERSION = 1
# Допустимые статусы плана (вердикт §4.8).
VALID_STATUSES = ("active", "done", "unmatched")
# События журнала, которые читает трекер (вердикт §4.6 п.5).
WATCHED_EVENTS = ("MarketBuy", "MarketSell", "Docked", "Undocked", "FSDJump",
                  "Location", "CarrierJump", "Loadout", "SupercruiseEntry")
# Возраст последнего события, при котором панель помечает «данные могут быть
# устарели» (вердикт §4.5: интервал таймера 15 с + запас).
STALE_MINUTES = 15
# Дата в имени файла журнала: Journal.YYYY-MM-DDTHHMMSS.01.log
# (паттерн — game_session.py:700-702).
_JOURNAL_DATE_RE = re.compile(r"Journal\.(\d{4}-\d{2}-\d{2})T\d{6}")


def _parse_ts(s):
    """Разбор timestamp журнала -> datetime с tz (UTC по умолчанию).
    Логика — копия game_session._parse_ts (game_session.py:40-47)."""
    if not isinstance(s, str) or not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _num(v):
    """Число из поля события (bool НЕ число) — как game_session._num
    (game_session.py:50-52)."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    return None


def _clean_str(v):
    """Строка для поля плана: strip; не-строка -> None."""
    if isinstance(v, str) and v.strip():
        return v.strip()
    return None


def normalize_name(name) -> str:
    """Нормализация имени станции/системы для ключа сопоставления:
    strip().lower(), без транслитерации (вердикт §8.2 В п.1)."""
    if not isinstance(name, str):
        return ""
    return name.strip().lower()


def _fmt_t(v) -> str:
    """Тоннаж: целые без дробной части, дробные — до одного знака."""
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        return "%.1f" % v
    return str(v)


def _fmt_cr(v) -> str:
    """Сумма CR: целое с разделителем разрядов пробелом («2 560 CR»,
    формат примеров вердикта §4.5)."""
    try:
        n = round(v)
    except (TypeError, ValueError):
        return str(v)
    return f"{n:,}".replace(",", " ")


def _age_str(age_sec: float) -> str:
    """Возраст события для панели: «N мин назад»/«N ч назад» (вердикт §4.5)."""
    if age_sec < 0:
        age_sec = 0.0
    if age_sec < 60:
        return "%d с" % int(age_sec)
    minutes = int(age_sec // 60)
    if minutes < 60:
        return "%d мин" % minutes
    return "%d ч" % (minutes // 60)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _step2_plan(state: dict) -> float:
    """План шага 2 = min(план, куплено) (вердикт §4.7)."""
    return min(state["planned_t"], state["bought_t"])


# --------------------------------------------------------------------------
# next_goal — производный view «следующая цель» для оверлея (batch
# 2026-12-29-major, EXEC-P4; план _expert_reports/major-p4-analysis.md §2,
# UX-контракт _expert_reports/major-ux-1.md). ЧИСТАЯ функция — конвенция
# модуля: без Qt, без сети, без файлового ввода-вывода; машину шагов
# RouteTracker НЕ дублирует.
# --------------------------------------------------------------------------
# Фазы «следующей цели» (план §2.1): действие × позиция + терминальные.
GOAL_PHASES = ("buy_travel", "buy_docked", "sell_travel", "sell_docked",
               "done", "unmatched")
# Честная формулировка «маршрут не засчитан» — ЕДИНЫЙ источник для строки
# цели оверлея, строки B1 и темы помощи (сверено со status_text: «Маршрут не
# засчитан: … сбросьте маршрут или начните заново»; UX-контракт
# major-ux-1 предл. 11, решение ГЧ 6-7 EXEC-P4).
GOAL_UNMATCHED_HINT = "маршрут не засчитан — сбросьте или начните заново"


def _goal_num(state: dict, key: str) -> float:
    """Числовое поле состояния как float; отсутствие/мусор — 0.0 (оборона:
    next_goal вызывается и «сырыми» dict из тестов, валидированная форма —
    обычай модуля)."""
    v = _num(state.get(key))
    return 0.0 if v is None else v


def next_goal(state, position, now=None):
    """Следующая цель маршрута — ПРОИЗВОДНЫЙ view (state, position), а не
    новая машина шагов (план P4 §2.1): цель меняется только вместе с
    фактами журнала, которые уже ведёт RouteTracker.

    Аргументы:
    - state: dict маршрута (RouteTracker.state / to_dict()) или None;
    - position: позиция журнала {"system", "station", "docked", ...} | None;
    - now: aware-datetime для признака stale; по умолчанию — текущее время.

    Возврат: плоский dict либо None (state не dict / статус вне
    VALID_STATUSES — «цели нет», честно). Поля (план §2.1):
    - phase: "buy_travel" | "buy_docked" | "sell_travel" | "sell_docked" |
      "done" | "unmatched" (GOAL_PHASES);
    - action: "купить" | "продать" (None у done/unmatched);
    - commodity: commodity_name или symbol (None у done/unmatched);
    - station / system: целевая станция и система ТЕКУЩЕЙ фазы (None у
      done/unmatched);
    - remaining_t: остаток тонн — ФАКТ журнала: шаг 1 planned_t - bought_t,
      шаг 2 min(planned_t, bought_t) - sold_t (та же формула, что
      _step2_plan, вердикт §4.7); у done/unmatched — None;
    - at_target: bool — стыковка (docked) на целевой станции фазы; ключ
      сопоставления — normalize_name пара (станция, система), тот же, что у
      _is_buy_station/_is_sell_station (одиноимые станции в разных системах
      не путаются);
    - in_same_system: bool — система позиции совпадает с системой цели;
    - position_status: "на станции" (at_target) | "в системе" | None —
      короткий сегмент статуса позиции для строки оверлея (UX-контракт
      major-ux-1 предл. 4); None = в другой системе ИЛИ позиция неизвестна
      — сегмент опущен, «вы рядом» НЕ утверждаем (принцип честности:
      «сейчас на станции» пишется только как следствие события Docked);
    - stale: bool — возраст timestamp позиции >= STALE_MINUTES (если
      timestamp у позиции есть; позиция трекера его не несёт — False).
      Оверлей строку цели по stale НЕ рисует (anti-flicker, UX-контракт
      major-ux-1 предл. 9): возраст события — работа блока B6.

    Дистанция (distance_ly) и оценка прыжков (jumps_est) ЗДЕСЬ НЕ
    вычисляются: журнал даёт только имена систем, координаты — в ed.db/
    кэше окна; их ищет ОКНО (честная деградация: нет координат — сегмент
    дистанции опущен, план §2.4).
    """
    if not isinstance(state, dict):
        return None
    status = state.get("status")
    if status not in VALID_STATUSES:
        return None
    commodity = (_clean_str(state.get("commodity_name"))
                 or _clean_str(state.get("symbol")))
    if status == "done":
        return {"phase": "done", "action": None, "commodity": None,
                "station": None, "system": None, "remaining_t": None,
                "at_target": False, "in_same_system": False,
                "position_status": None, "stale": False}
    if status == "unmatched":
        return {"phase": "unmatched", "action": None, "commodity": commodity,
                "station": None, "system": None, "remaining_t": None,
                "at_target": False, "in_same_system": False,
                "position_status": None, "stale": False}
    planned = _goal_num(state, "planned_t")
    bought = _goal_num(state, "bought_t")
    sold = _goal_num(state, "sold_t")
    if state.get("step") == 2:
        action = "продать"
        station = _clean_str(state.get("sell_station"))
        system = _clean_str(state.get("sell_system"))
        remaining = min(planned, bought) - sold
    else:
        action = "купить"
        station = _clean_str(state.get("buy_station"))
        system = _clean_str(state.get("buy_system"))
        remaining = planned - bought
    if remaining < 0:
        remaining = 0.0
    pos = position if isinstance(position, dict) else None
    at_target = False
    in_same_system = False
    if pos:
        at_target = (bool(pos.get("docked"))
                     and normalize_name(pos.get("station"))
                     == normalize_name(station)
                     and normalize_name(pos.get("system"))
                     == normalize_name(system))
        in_same_system = (normalize_name(pos.get("system"))
                          == normalize_name(system))
    if at_target:
        position_status = "на станции"
    elif in_same_system:
        position_status = "в системе"
    else:
        position_status = None
    stale = False
    if pos is not None:
        ts = _parse_ts(pos.get("timestamp"))
        if ts is not None:
            now_dt = now if isinstance(now, datetime) else _now_utc()
            stale = (now_dt - ts).total_seconds() >= STALE_MINUTES * 60
    if state.get("step") == 2:
        phase = "sell_docked" if at_target else "sell_travel"
    else:
        phase = "buy_docked" if at_target else "buy_travel"
    return {"phase": phase, "action": action, "commodity": commodity,
            "station": station, "system": system, "remaining_t": remaining,
            "at_target": at_target, "in_same_system": in_same_system,
            "position_status": position_status, "stale": stale}


# --------------------------------------------------------------------------
# resolve_buy_station — общий хелпер контракта точки закупки (вердикт §8.2 В;
# размещение в app/route_tracker.py — решение вердикта, §8.7 матрица владения).
# --------------------------------------------------------------------------

def resolve_buy_station(journal_loc, stations, system_name):
    """Резолв точки закупки «моя текущая станция (по журналу)».

    journal_loc — результат journal_tracker.read_current_location() (или
    совместимый dict: system/station/docked/market_id); stations — станции
    ИСПОЛЬЗУЕМОГО источника (региональный кэш st["name"] либо ed.db
    econ_markets.station_name × econ_systems.name): dict минимум с "name",
    опционально "system" (если нет — системой станции считается system_name)
    и "id"/"station_id"; system_name — система текущего расчёта
    (якорь/охват). Ключ сопоставления — (имя станции, система), нормализация
    strip/lower; id-пространства источников НЕ смешиваются; MarketID журнала
    — только доп. сверка (возвращается в info), сравнение в смешанных
    пространствах запрещено.

    Возврат (id|None, status, info): status — "ok" (ровно 1 совпадение, id =
    id станции ЭТОГО источника), "not_found" (0 совпадений; станция журнала
    вне загруженного охвата — та же ветка), "ambiguous" (>1 в ОДНОЙ системе —
    НЕ угадывать, в info список найденных), "no_docked" (journal_loc отсутствует
    или docked=False).
    """
    if not isinstance(journal_loc, dict) or journal_loc.get("docked") is not True:
        return None, "no_docked", {}
    j_station = normalize_name(journal_loc.get("station"))
    j_system = normalize_name(journal_loc.get("system"))
    j_name = journal_loc.get("station") if isinstance(journal_loc.get("station"), str) else ""
    j_sys = journal_loc.get("system") if isinstance(journal_loc.get("system"), str) else ""
    if not j_station:
        return None, "not_found", {"station": j_name, "system": j_sys}
    matches = []
    for st in stations or []:
        if not isinstance(st, dict):
            continue
        if normalize_name(st.get("name")) != j_station:
            continue
        st_sys_raw = st.get("system")
        if isinstance(st_sys_raw, str) and st_sys_raw.strip():
            st_sys = normalize_name(st_sys_raw)
        else:
            st_sys = normalize_name(system_name)
        if st_sys == j_system:
            matches.append(st)
    if not matches:
        return None, "not_found", {"station": j_name, "system": j_sys}
    if len(matches) > 1:
        found = []
        for m in matches:
            sid = m.get("id")
            if not isinstance(sid, int) or isinstance(sid, bool):
                sid = m.get("station_id")
                if not isinstance(sid, int) or isinstance(sid, bool):
                    sid = None
            found.append({"name": m.get("name"), "id": sid})
        return None, "ambiguous", {"station": j_name, "system": j_sys,
                                   "matches": found}
    st = matches[0]
    sid = st.get("id")
    if not isinstance(sid, int) or isinstance(sid, bool):
        sid = st.get("station_id")
        if not isinstance(sid, int) or isinstance(sid, bool):
            sid = None
    st_sys = st.get("system") if isinstance(st.get("system"), str) and st.get("system").strip() else system_name
    mid = journal_loc.get("market_id")
    info = {
        "station": st.get("name"),
        "system": st_sys,
        # MarketID журнала — только доп. сверка там, где пространство id
        # источника явно игровое (вердикт §8.2 В п.6); решение о сверке —
        # за вызывающей стороной (владелец источника).
        "market_id_journal": mid if isinstance(mid, int) and not isinstance(mid, bool) else None,
    }
    return sid, "ok", info


# --------------------------------------------------------------------------
# Состояние маршрута: валидация, сериализация, взятие (вердикт §4.8).
# --------------------------------------------------------------------------

def validate_state(d):
    """Валидация сохранённого состояния маршрута (вердикт §4.8).

    Обязательные ключи: version:int>=1, started_ts:str (ISO, парсится),
    symbol:str, buy_station/buy_system/sell_station/sell_system:str,
    planned_t:number>0, step:int in (1,2), status:str in
    ("active","done","unmatched"). Прогресс bought_t/spent_cr/sold_t/
    revenue_cr — defaults 0. Опционально: commodity_name:str,
    buy_market_id/sell_market_id:int|None (доп. сверка). Битый dict -> None
    (вызывающая сторона обязана сделать предупреждение — авто-очистка молча
    НЕ допускается)."""
    if not isinstance(d, dict):
        return None
    version = d.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        return None
    started_ts = d.get("started_ts")
    if not isinstance(started_ts, str) or not started_ts.strip():
        return None
    if _parse_ts(started_ts) is None:
        return None
    for key in ("symbol", "buy_station", "buy_system", "sell_station", "sell_system"):
        if not _clean_str(d.get(key)):
            return None
    planned_t = d.get("planned_t")
    pnum = _num(planned_t)
    if pnum is None or pnum <= 0:
        return None
    step = d.get("step")
    if not isinstance(step, int) or isinstance(step, bool) or step not in (1, 2):
        return None
    status = d.get("status")
    if not isinstance(status, str) or status not in VALID_STATUSES:
        return None
    out = {
        "version": version,
        "started_ts": started_ts.strip(),
        "symbol": d["symbol"].strip(),
        "buy_station": d["buy_station"].strip(),
        "buy_system": d["buy_system"].strip(),
        "sell_station": d["sell_station"].strip(),
        "sell_system": d["sell_system"].strip(),
        "planned_t": planned_t if isinstance(planned_t, int) and not isinstance(planned_t, bool) else pnum,
        "step": step,
        "status": status,
    }
    cname = _clean_str(d.get("commodity_name"))
    if cname:
        out["commodity_name"] = cname
    for key in ("buy_market_id", "sell_market_id"):
        mid = d.get(key)
        out[key] = mid if isinstance(mid, int) and not isinstance(mid, bool) else None
    for key in ("bought_t", "spent_cr", "sold_t", "revenue_cr"):
        v = d.get(key)
        if v is None:
            out[key] = 0
            continue
        num = _num(v)
        if num is None or num < 0:
            return None
        out[key] = v if isinstance(v, int) and not isinstance(v, bool) else num
    return out


def from_dict(d):
    """Сериализация из сохранённого dict (вердикт §4.3 to_dict/from_dict):
    валидация + defaults прогресса; битый dict -> None без исключения."""
    return validate_state(d)


def take_from_offer(offer, planned_t, *, buy_system=None, sell_system=None,
                    now=None):
    """Построение состояния активного маршрута из оффера таблицы результатов
    (вердикт §4.4: вход — строка region_table (InterstellarOffer) или
    results_table (TradeOffer); поля читаются по имени, duck-typing).

    У v1 TradeOffer НЕТ имён систем — вызывающая сторона передаёт систему
    формы через buy_system/sell_system. planned_t — план в тоннах (> 0).
    started_ts — момент взятия (UTC ISO): события журнала раньше него не
    засчитываются (вердикт §4.8). Неверный вход -> None + log.warning
    (исключение НЕ бросается). Повторное взятие при уже существующем
    маршруте требует подтверждения пользователя — см. begin_route."""
    symbol = _clean_str(getattr(offer, "symbol", None))
    buy_station = _clean_str(getattr(offer, "buy_station_name", None))
    sell_station = _clean_str(getattr(offer, "sell_station_name", None))
    b_sys = _clean_str(getattr(offer, "buy_system_name", None)) or _clean_str(buy_system)
    s_sys = _clean_str(getattr(offer, "sell_system_name", None)) or _clean_str(sell_system)
    if not symbol:
        log.warning("Трекер маршрута: маршрут не взят — у оффера нет символа товара.")
        return None
    if not buy_station or not sell_station:
        log.warning("Трекер маршрута: маршрут не взят — нет имени станции покупки/продажи.")
        return None
    if not b_sys or not s_sys:
        log.warning("Трекер маршрута: маршрут не взят — нет имён систем покупки/продажи "
                    "(для оффера v1 передайте buy_system/sell_system из формы).")
        return None
    pnum = _num(planned_t)
    if pnum is None or pnum <= 0:
        log.warning("Трекер маршрута: маршрут не взят — план %r не число > 0.", planned_t)
        return None
    ts_dt = now if isinstance(now, datetime) else _now_utc()
    if ts_dt.tzinfo is None:
        ts_dt = ts_dt.replace(tzinfo=timezone.utc)
    started_ts = ts_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    buy_mid = getattr(offer, "buy_station_id", None)
    sell_mid = getattr(offer, "sell_station_id", None)
    commodity_name = _clean_str(getattr(offer, "commodity_name", None)) or symbol
    return {
        "version": STATE_VERSION,
        "started_ts": started_ts,
        "symbol": symbol,
        "commodity_name": commodity_name,
        "buy_station": buy_station,
        "buy_system": b_sys,
        "buy_market_id": buy_mid if isinstance(buy_mid, int) and not isinstance(buy_mid, bool) else None,
        "sell_station": sell_station,
        "sell_system": s_sys,
        "sell_market_id": sell_mid if isinstance(sell_mid, int) and not isinstance(sell_mid, bool) else None,
        "planned_t": planned_t if isinstance(planned_t, int) and not isinstance(planned_t, bool) else pnum,
        "step": 1,
        "status": "active",
        "bought_t": 0,
        "spent_cr": 0,
        "sold_t": 0,
        "revenue_cr": 0,
    }


def begin_route(offer, planned_t, *, current=None, confirmed=False, **kwargs):
    """Взятие/замена активного маршрута (вердикт §4.4).

    current — уже существующее состояние active_route (dict) или None. Если
    маршрут уже есть и confirmed=False (подтверждение замены через
    QMessageBox.question — ответственность UI-волны) — взятие ОТКЛОНЯЕТСЯ
    (возврат None). confirmed=True или текущего маршрута нет — новый state
    (замена; вызывающая сторона пишет замену в лог одной строкой log.info)."""
    if isinstance(current, dict) and validate_state(current) is not None and not confirmed:
        return None
    return take_from_offer(offer, planned_t, **kwargs)


def load_route_state(path):
    """Чтение состояния маршрута из ЯВНОГО пути, переданного вызывающей
    стороной (JSON-файл; путь модуль сам не решает). Валидация §4.8; битая
    структура -> None + log.warning (молча не сбрасываем); файла нет ->
    None без предупреждения (нормальное состояние «маршрута нет»)."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except OSError as e:
        if isinstance(e, FileNotFoundError):
            return None
        log.warning("route_tracker: не удалось прочитать состояние маршрута %s: %s", path, e)
        return None
    except ValueError as e:
        log.warning("route_tracker: состояние маршрута %s — битый JSON (%s) — сброшено в None", path, e)
        return None
    if raw is None:
        return None
    validated = validate_state(raw)
    if validated is None:
        log.warning("route_tracker: %s — active_route битая структура — сброшено в None", path)
    return validated


def save_route_state(path, state):
    """Запись состояния маршрута в ЯВНЫЙ путь, переданный вызывающей
    стороной. OSError/сериализация -> False + log.warning (падения нет)."""
    try:
        Path(path).write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        return True
    except (OSError, TypeError, ValueError) as e:
        log.warning("route_tracker: не удалось записать состояние маршрута %s: %s", path, e)
        return False


def newest_journal_date(journal_dir=None):
    """Дата новейшего журнала (YYYY-MM-DD из имени файла) или None.
    Паттерн имени — game_session.py:700-702."""
    path = journal_tracker.newest_journal_path(journal_dir)
    if path is None:
        return None
    m = _JOURNAL_DATE_RE.search(path.name)
    return m.group(1) if m else None


# --------------------------------------------------------------------------
# Инкрементальный offset-читатель журнала (вердикт §4.6).
# --------------------------------------------------------------------------

class JournalReader:
    """Чтение только НОВЫХ байтов журнала между тиками (вердикт §4.6).

    Состояние {"journal_path": str, "byte_offset": int}. Ротация (путь
    изменился — новая игровая сессия) ИЛИ файл усёк (size < offset) ->
    offset = 0, чтение с начала; правило started_ts продолжает фильтровать
    старые события.

    ОСОБЕННОСТЬ реализации (осознанная, зафиксирована в отчёте EXEC-C):
    offset продвигается ТОЛЬКО до границ строк (до последнего '\\n' дельты).
    Дословный вариант вердикта «byte_offset = size + отбросить первую строку»
    при записи игры частями потерял бы событие: неполная строка consumed'алась
    бы в одном тике, а её завершение в следующем тике отбросилось бы как
    «обрезанная первая строка». Границы строк дают тот же результат без потерь
    и без двойного учёта; приём journal_tracker.py:129-131 (отброс первой
    строки) здесь не нужен, т.к. offset всегда на границе строки."""

    def __init__(self):
        self.journal_path = None
        self.byte_offset = 0
        self.bad_lines = 0

    def read_delta(self, journal_dir=None):
        """Список НОВЫХ целых строк журнала (пустой — новизны нет)."""
        path = journal_tracker.newest_journal_path(journal_dir)
        if path is None:
            return []
        path_s = str(path)
        try:
            size = path.stat().st_size
        except OSError as e:
            log.warning("route_tracker: не удалось определить размер журнала %s: %s", path.name, e)
            return []
        if self.journal_path != path_s:
            if self.journal_path is not None:
                # Ротация посреди маршрута (вердикт §4.8): текст — по-русски
                # (замечание 1 подписи S3: «continued» — артефакт r1).
                log.info("Трекер маршрута: новый файл журнала %s — счётчик сброшен, план продолжается", path.name)
            self.journal_path = path_s
            self.byte_offset = 0
        elif size < self.byte_offset:
            log.info("Трекер маршрута: журнал %s усёк/пересоздан — чтение с начала, план продолжается", path.name)
            self.byte_offset = 0
        if self.byte_offset >= size:
            return []
        try:
            with open(path_s, "rb") as fh:
                fh.seek(self.byte_offset)
                raw = fh.read()
        except OSError as e:
            log.warning("route_tracker: не удалось прочитать журнал %s: %s", path.name, e)
            return []
        last_nl = raw.rfind(b"\n")
        if last_nl < 0:
            # Целой строки нет (журнал дописывается) — offset не сдвигаем,
            # строка будет дочитана целиком следующим тиком.
            return []
        complete = raw[:last_nl + 1]
        self.byte_offset += len(complete)
        return complete.decode("utf-8", errors="replace").splitlines()# --------------------------------------------------------------------------
# Машина шагов маршрута (вердикт §4.7; обобщена до step i/n, UI-вход этапа 04 —
# одиночный контракт из таблицы результатов, §4.9).
# --------------------------------------------------------------------------

class RouteTracker:
    """Трекер активного маршрута: состояние плана + позиция + факт-примечания.

    state — валидированный dict (validate_state/take_from_offer); позиция
    ведётся по тем же событиям, что journal_tracker.parse_player_location, и
    ЗАСЕИВАЕТСЯ одним полным вызовом seed() при взятии/восстановлении
    (вердикт §4.6), дальше — только инкрементальные дельты (poll).

    dirty-флаг: прогресс/шаг/статус меняются — вызывающая сторона сохраняет
    состояние НЕ чаще одного раза на тик таймера (вердикт §4.8: flush в конце
    тика, финальный flush при выходе). Примечания (notes) — рантайм, в
    персист не входят (после перезапуска их нет — честно).
    """

    def __init__(self, state, journal_dir=None, position=None, last_event=None,
                 cargo_capacity_t=None, restore_note=None):
        validated = validate_state(state)
        if validated is None:
            raise ValueError("route_tracker: состояние маршрута не валидно — "
                             "используйте take_from_offer/restore_state")
        self.state = validated
        self.journal_dir = journal_dir
        self.reader = JournalReader()
        self.position = position          # {"system","station","docked","market_id"}|None
        self.last_event = last_event      # {"event","timestamp","detail"}|None
        self.cargo_capacity_t = cargo_capacity_t
        self.cargo_warning = None         # строка «план больше трюма» (замена, не накопление)
        self.notes = []                   # факт-примечания панели (рантайм)
        self.restore_note = restore_note  # строка восстановления (рантайм)
        self.dirty = False
        self.wrong_station_sold_t = 0.0   # факт: продано не на целевой станции
        self.wrong_station_revenue_cr = 0.0

    # -- сериализация -------------------------------------------------------

    def to_dict(self):
        """Копия состояния для персиста (вердикт §4.3); после reset -> None."""
        return dict(self.state) if self.state else None

    def clear_dirty(self):
        self.dirty = False

    def reset(self):
        """Явный сброс (вердикт §4.5: clear + log.info; автосбросов нет)."""
        self.state = None
        self.notes = []
        self.restore_note = None
        self.position = None
        self.last_event = None
        self.cargo_warning = None
        self.cargo_capacity_t = None
        self.wrong_station_sold_t = 0.0
        self.wrong_station_revenue_cr = 0.0
        self.dirty = True
        log.info("Трекер маршрута: маршрут сброшен.")

    # -- засев позиции ------------------------------------------------------

    def seed(self):
        """Засев позиции и трюма ОДНИМ полным вызовом из журнала
        (вердикт §4.6: при взятии маршрута и при восстановлении после
        перезапуска). Журнала нет — позиция остаётся None (не выдумываем)."""
        snap = journal_tracker.read_game_snapshot(self.journal_dir)
        if not snap:
            return
        loc = snap.get("location")
        if isinstance(loc, dict) and loc.get("system"):
            self.position = {
                "system": loc["system"],
                "station": loc.get("station"),
                "docked": bool(loc.get("docked")),
                "market_id": loc.get("market_id") if isinstance(loc.get("market_id"), int)
                and not isinstance(loc.get("market_id"), bool) else None,
            }
            if isinstance(loc.get("timestamp"), str):
                self.last_event = {
                    "event": str(loc.get("event") or "Location"),
                    "timestamp": loc["timestamp"],
                    "detail": self._position_detail(self.position),
                }
        ship = snap.get("ship")
        if isinstance(ship, dict):
            cap = ship.get("cargo_capacity_t")
            if isinstance(cap, (int, float)) and not isinstance(cap, bool) and cap > 0:
                self.cargo_capacity_t = float(cap)
                self._check_cargo_warning()

    def _position_detail(self, pos):
        if not pos:
            return ""
        if pos.get("docked") and pos.get("station"):
            return "«%s»" % pos["station"]
        if pos.get("system"):
            return "«%s»" % pos["system"]
        return ""

    def _check_cargo_warning(self):
        """Сверка плана с фактическим трюмом (вердикт §4.8: факт, без
        авто-подгонки плана)."""
        cap = self.cargo_capacity_t
        if cap is None:
            self.cargo_warning = None
            return
        planned = self.state["planned_t"] if self.state else None
        if planned is None or planned <= cap:
            self.cargo_warning = None
            return
        self.cargo_warning = "план %s т больше трюма %s т — покупка будет частичной." % (
            _fmt_t(planned), _fmt_t(cap))

    # -- тик: дельта журнала -------------------------------------------------

    def poll(self, journal_dir=None):
        """Тик: прочитать НОВЫЕ байты журнала и скормить их машине шагов.
        Возврат — число обработанных событий (0 — новизны нет; панель при этом
        НЕ меняет статус, вердикт §4.8 «игра закрыта»)."""
        d = journal_dir if journal_dir is not None else self.journal_dir
        lines = self.reader.read_delta(d)
        return self.feed_journal(lines)

    def feed_journal(self, lines):
        """Обработка строк журнала (вердикт §4.6): префильтр '\"event\"',
        только WATCHED_EVENTS, timestamp >= started_ts. Битые строки
        пропускаются со счётчиком (log.debug); непредвиденная ошибка строки —
        log.warning, трекер НЕ падает. Возврат — число обработанных событий.
        После reset (state=None) — no-op: нечего вести."""
        if not self.state:
            return 0
        started = _parse_ts(self.state["started_ts"])
        processed = 0
        bad = 0
        for line in lines or []:
            line = (line or "").strip()
            if not line or '"event"' not in line:
                continue
            try:
                ev = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                bad += 1
                continue
            except Exception as e:  # непредвиденное — не роняем трекер
                bad += 1
                log.warning("route_tracker: сбой разбора строки журнала: %s", e)
                continue
            if not isinstance(ev, dict):
                continue
            kind = ev.get("event")
            if kind not in WATCHED_EVENTS:
                continue
            ts_raw = ev.get("timestamp")
            ts_dt = _parse_ts(ts_raw) if isinstance(ts_raw, str) else None
            # Timestamp-правило (вердикт §4.8): события до старта — «история».
            if started is not None:
                if ts_dt is None:
                    bad += 1
                    log.debug("route_tracker: событие %s без разбираемого timestamp — пропущено", kind)
                    continue
                if ts_dt < started:
                    continue
            try:
                self._handle_event(ev, kind)
            except Exception as e:  # защита от непредвиденных данных в событии
                log.warning("route_tracker: сбой обработки события %s: %s", kind, e)
                continue
            processed += 1
            self._remember_event(ev, kind)
        self.reader.bad_lines += bad
        if bad:
            log.debug("route_tracker: пропущено битых/неполных строк журнала: %d (всего %d)",
                      bad, self.reader.bad_lines)
        return processed

    # -- обработка одного события -------------------------------------------

    def _remember_event(self, ev, kind):
        detail = ""
        if kind in ("Docked", "Undocked", "Location", "FSDJump", "CarrierJump"):
            detail = self._position_detail(self.position)
        elif kind == "Loadout":
            cap = ev.get("CargoCapacity")
            if isinstance(cap, (int, float)) and not isinstance(cap, bool):
                detail = "трюм %s т" % _fmt_t(cap)
        elif kind in ("MarketBuy", "MarketSell"):
            name = _clean_str(ev.get("Type_Localised")) or _clean_str(ev.get("Type")) or "?"
            cnt = ev.get("Count")
            detail = "«%s»%s" % (name, (" %s т" % _fmt_t(cnt)) if isinstance(cnt, (int, float))
                                 and not isinstance(cnt, bool) else "")
        self.last_event = {
            "event": kind,
            "timestamp": ev.get("timestamp") if isinstance(ev.get("timestamp"), str) else None,
            "detail": detail,
        }

    def _handle_event(self, ev, kind):
        if kind in ("Docked", "Location", "FSDJump", "CarrierJump", "Undocked",
                    "SupercruiseEntry"):
            self._update_position(ev, kind)
        elif kind == "Loadout":
            self._handle_loadout(ev)
        elif kind == "MarketBuy":
            self._handle_market_buy(ev)
        elif kind == "MarketSell":
            self._handle_market_sell(ev)

    def _update_position(self, ev, kind):
        """Позиция по тем же правилам, что journal_tracker.parse_player_location
        (journal_tracker.py:54-110): отлёт от станции A фиксирует шаг 1 как
        частичный; FSDJump/Location в чужую систему — строка отклонения."""
        s = self.state
        pos = self.position
        was_docked_at_buy = bool(
            pos and pos.get("docked") and self._is_buy_station(pos))
        system_raw = ev.get("StarSystem")
        system = system_raw.strip() if isinstance(system_raw, str) and system_raw.strip() else None
        if kind == "Docked":
            station_raw = ev.get("StationName")
            station = station_raw.strip() if isinstance(station_raw, str) and station_raw.strip() else None
            if system is None:
                log.debug("route_tracker: Docked без StarSystem — позиция не обновлена")
                return
            mid = ev.get("MarketID")
            self.position = {
                "system": system,
                "station": station,
                "docked": station is not None,
                "market_id": mid if isinstance(mid, int) and not isinstance(mid, bool) else None,
            }
            self._on_docked(ev)
            return
        if kind == "Location":
            docked = bool(ev.get("Docked"))
            if system is None:
                return
            station = None
            if docked:
                st_raw = ev.get("StationName")
                station = st_raw.strip() if isinstance(st_raw, str) and st_raw.strip() else None
            mid = ev.get("MarketID")
            self.position = {
                "system": system,
                "station": station if docked else None,
                "docked": docked and station is not None,
                "market_id": mid if isinstance(mid, int) and not isinstance(mid, bool) else None,
            }
            self._check_deviation(system)
            if not self.position["docked"] and was_docked_at_buy:
                self._maybe_finalize_step1()
            return
        if kind in ("FSDJump", "CarrierJump"):
            if system is None:
                return
            self._maybe_finalize_step1_if_leaving(was_docked_at_buy)
            self.position = {"system": system, "station": None, "docked": False,
                             "market_id": None}
            self._check_deviation(system)
            if s["step"] == 2 and normalize_name(system) == normalize_name(s["sell_system"]):
                self._add_note("Прибытие в систему «%s» — шаг 2 готов." % system)
            return
        # Undocked / SupercruiseEntry — вылет со станции (журнал: станция
        # сбрасывается, система остаётся).
        self._maybe_finalize_step1_if_leaving(was_docked_at_buy)
        if pos:
            self.position = dict(pos, station=None, docked=False, market_id=None)

    def _maybe_finalize_step1_if_leaving(self, was_docked_at_buy):
        if was_docked_at_buy:
            self._maybe_finalize_step1()

    def _is_buy_station(self, pos):
        s = self.state
        return (normalize_name(pos.get("station")) == normalize_name(s["buy_station"])
                and normalize_name(pos.get("system")) == normalize_name(s["buy_system"]))

    def _is_sell_station(self, pos):
        s = self.state
        return (bool(pos) and pos.get("docked")
                and normalize_name(pos.get("station")) == normalize_name(s["sell_station"])
                and normalize_name(pos.get("system")) == normalize_name(s["sell_system"]))

    def _maybe_finalize_step1(self):
        """Отъезд от A при bought_t < план — шаг 1 фиксируется ЗАВЕРШЁННЫМ как
        частичный (вердикт §4.7); план шага 2 = min(план, bought_t)."""
        s = self.state
        if s["step"] != 1 or s["status"] != "active":
            return
        if s["bought_t"] >= s["planned_t"]:
            s["step"] = 2
            self.dirty = True
            return
        if s["bought_t"] > 0:
            s["step"] = 2
            self.dirty = True
            step2_plan = _step2_plan(s)
            self._add_note(
                "Отъезд от «%s»: шаг 1 зафиксирован частичным — куплено %s из %s т; "
                "шаг 2 — продажа до %s т." % (
                    s["buy_station"], _fmt_t(s["bought_t"]), _fmt_t(s["planned_t"]),
                    _fmt_t(step2_plan)))
        else:
            # Отъезд без покупок: план шага 2 = 0 т — маршрут невыполним.
            s["status"] = "unmatched"
            self.dirty = True
            self._add_note(
                "Отъезд от «%s» без покупок (0 т) — маршрут не может быть выполнен; "
                "сбросьте маршрут или начните заново." % s["buy_station"])

    def _check_deviation(self, system):
        """Отклонение (вердикт §4.5): система, отличная от систем покупки И
        продажи, — строка панели + log.info (НЕ warning)."""
        s = self.state
        n = normalize_name(system)
        if n == normalize_name(s["buy_system"]) or n == normalize_name(s["sell_system"]):
            return
        self._add_note("Вы в системе «%s» — маршрут предполагает покупку в «%s» / "
                       "продажу в «%s»." % (system, s["buy_system"], s["sell_system"]))
        log.info("Трекер маршрута: отклонение — игрок в системе «%s» (план: покупка «%s» / "
                 "продажа «%s»)", system, s["buy_station"], s["sell_station"])

    def _on_docked(self, ev):
        """Docked: подтверждение целевой станции, сверка MarketID (доп.),
        примечание о стыковке не на станцию маршрута."""
        s = self.state
        pos = self.position
        if not pos or not pos.get("station"):
            return
        at_buy = self._is_buy_station(pos)
        at_sell = self._is_sell_station(pos)
        if at_buy or at_sell:
            plan_mid = s["buy_market_id"] if at_buy else s["sell_market_id"]
            ev_mid = pos.get("market_id")
            if plan_mid is not None and ev_mid is not None and plan_mid != ev_mid:
                # MarketID — только ДОПОЛНИТЕЛЬНАЯ сверка (вердикт §4.7):
                # пространства id могут различаться, поэтому формулировка
                # честная в обе стороны, решение по имени+системе не меняем.
                self._add_note(
                    "MarketID стыковки %s отличается от MarketID плана %s на «%s» — "
                    "станция сопоставлена по имени и системе; пространства id могут "
                    "различаться (сверка дополнительная)." % (ev_mid, plan_mid, pos["station"]))
                log.warning("Трекер маршрута: MarketID стыковки %s != MarketID плана %s "
                            "на «%s» (%s)", ev_mid, plan_mid, pos["station"],
                            pos.get("system"))
            if at_buy and s["step"] == 2:
                self._add_note("Стыковка на «%s» — система покупки маршрута." % pos["station"])
            elif at_sell and s["step"] == 2:
                self._add_note("Стыковка на «%s» — подтверждение шага 2." % pos["station"])
            return
        self._add_note("Стыковка на «%s» — не станция маршрута («%s» / «%s»)." % (
            pos["station"], s["buy_station"], s["sell_station"]))
        log.info("Трекер маршрута: стыковка на «%s» (%s) — вне станций маршрута",
                 pos["station"], pos.get("system"))

    def _handle_loadout(self, ev):
        """Смена корабля (вердикт §4.8): сверка плана с фактическим трюмом —
        факт, без авто-подгонки плана."""
        cap = ev.get("CargoCapacity")
        if not (isinstance(cap, (int, float)) and not isinstance(cap, bool) and cap > 0):
            return
        self.cargo_capacity_t = float(cap)
        self._check_cargo_warning()

    def _market_symbol_match(self, ev):
        sym = _clean_str(ev.get("Type"))
        return bool(sym) and sym.lower() == self.state["symbol"].lower()

    def _handle_market_buy(self, ev):
        s = self.state
        if not self._market_symbol_match(ev):
            return  # другой товар — вне плана маршрута (минимум, без шума)
        cnt = _num(ev.get("Count"))
        if cnt is None or cnt <= 0:
            log.debug("route_tracker: MarketBuy без корректного Count — пропущен")
            return
        name = _clean_str(ev.get("Type_Localised")) or _clean_str(ev.get("Type")) or s["symbol"]
        pos = self.position
        at_buy = bool(pos and pos.get("docked") and self._is_buy_station(pos))
        if at_buy and s["step"] == 1 and s["status"] == "active":
            cost = _num(ev.get("TotalCost"))
            note = ""
            if cost is None:
                unit = _num(ev.get("BuyPrice"))
                if unit is None:
                    log.debug("route_tracker: MarketBuy без TotalCost/BuyPrice — пропущен")
                    return
                cost = unit * cnt
                note = " (цена закупки по BuyPrice×Count — TotalCost в событии нет)"
            s["bought_t"] += cnt
            s["spent_cr"] += cost
            self.dirty = True
            if s["bought_t"] >= s["planned_t"]:
                s["step"] = 2
                self._add_note("Закупка по плану завершена на «%s»%s — шаг 2: продажа на «%s»."
                               % (s["buy_station"], note, s["sell_station"]))
            elif note:
                self._add_note("Куплено «%s» %s т за %s CR%s" % (name, _fmt_t(cnt),
                                                                 _fmt_cr(s["spent_cr"]), note))
            return
        if at_buy:
            self._add_note("Куплено «%s» %s т на «%s» — маршрут уже не в шаге 1 "
                           "(статус/шаг изменены): в план не входит."
                           % (name, _fmt_t(cnt), s["buy_station"]))
            return
        where = "стыковка не подтверждена"
        if pos:
            st = pos.get("station") if pos.get("docked") else None
            if st:
                where = "«%s»" % st
            elif pos.get("system"):
                where = "система «%s»" % pos["system"]
        self._add_note("Куплено «%s» %s т (%s) — не сопоставлено с покупкой маршрута "
                       "(другая станция): в план не входит." % (name, _fmt_t(cnt), where))

    def _handle_market_sell(self, ev):
        s = self.state
        if not self._market_symbol_match(ev):
            return  # другой товар — в план не входит (вердикт §4.7: минимально, без шума)
        cnt = _num(ev.get("Count"))
        if cnt is None or cnt <= 0:
            log.debug("route_tracker: MarketSell без корректного Count — пропущен")
            return
        name = _clean_str(ev.get("Type_Localised")) or _clean_str(ev.get("Type")) or s["symbol"]
        rev = _num(ev.get("TotalSale"))
        rev_note = ""
        if rev is None:
            unit = _num(ev.get("SellPrice"))
            if unit is None:
                log.debug("route_tracker: MarketSell без TotalSale/SellPrice — пропущен")
                return
            rev = unit * cnt
            rev_note = " (выручка по SellPrice×Count — TotalSale в событии нет)"
        pos = self.position
        at_sell = bool(pos and pos.get("docked") and self._is_sell_station(pos))
        if at_sell and s["step"] == 2 and s["status"] == "active":
            s["sold_t"] += cnt
            s["revenue_cr"] += rev
            self.dirty = True
            avg = _num(ev.get("AvgPricePaid"))
            if avg is not None:
                # Контрольная строка (вердикт §4.7): AvgPricePaid события против
                # цены закупки маршрута TotalCost/Count — расхождение показываем
                # честно, НЕ выбираем молча одно.
                line = "средняя цена закупки в событии: AvgPricePaid=%s CR/т" % _fmt_cr(avg)
                if s["bought_t"] > 0:
                    route_avg = s["spent_cr"] / s["bought_t"]
                    if abs(avg - route_avg) > 0.5:
                        line += " — расходится с ценой закупки маршрута %s CR/т (TotalCost/Count): " \
                                "показано честно, не молча выбрано одно" % _fmt_cr(route_avg)
                self._add_note(line + rev_note)
            step2_plan = _step2_plan(s)
            if step2_plan > 0 and s["sold_t"] >= step2_plan:
                s["status"] = "done"
                self.dirty = True
                return
            return
        if at_sell and s["step"] == 1:
            self._add_note("Продано «%s» %s т на «%s» — шаг 1 маршрута (закупка на «%s») "
                           "не завершён: в план не засчитано%s." % (
                               name, _fmt_t(cnt), s["sell_station"], s["buy_station"], rev_note))
            return
        if at_sell:
            self._add_note("Продано «%s» %s т на «%s» — план маршрута уже не активен "
                           "(статус «%s»): в план не засчитано%s." % (
                               name, _fmt_t(cnt), s["sell_station"], s["status"], rev_note))
            return
        # Продажа НЕ на целевой станции B (или стыковка не подтверждена):
        # выручка — факт, план НЕ завершается (вердикт §4.5/§4.7).
        self.wrong_station_sold_t += cnt
        self.wrong_station_revenue_cr += rev
        where = "«%s»" % pos.get("station") if pos and pos.get("docked") and pos.get("station") \
            else "неподтверждённая стыковка"
        self._add_note("Продано «%s» %s т на %s — НЕ целевая станция маршрута «%s»: "
                       "выручка %s CR учтена как факт, завершение плана НЕ засчитано%s." % (
                           name, _fmt_t(cnt), where, s["sell_station"], _fmt_cr(rev), rev_note))
        log.info("Трекер маршрута: продажа «%s» %s т вне целевой станции «%s» — выручка %s CR "
                 "как факт", name, _fmt_t(cnt), s["sell_station"], _fmt_cr(rev))

    # -- вывод ---------------------------------------------------------------

    def _add_note(self, text):
        if text and text not in self.notes:
            self.notes.append(text)

    def _last_event_text(self, now):
        le = self.last_event
        if not le:
            return "Последнее событие журнала: нет событий после старта маршрута."
        ts = le.get("timestamp")
        dt = _parse_ts(ts) if ts else None
        if dt is None:
            return "Последнее событие журнала: %s (%s)." % (
                le.get("event"), ts or "без timestamp")
        age = (now - dt).total_seconds()
        if age < 0:
            age = 0.0
        detail = le.get("detail")
        mid = (" %s" % detail) if detail else ""
        txt = "Последнее событие журнала: %s%s (%s, %s назад)." % (
            le.get("event"), mid, ts, _age_str(age))
        if age >= STALE_MINUTES * 60:
            txt += " данные могут быть устарели."
        return txt

    def status_text(self, now=None):
        """Текст панели трекера (вердикт §4.5). Числа — только фактические;
        «сейчас на станции» НЕ пишется никогда — только «последнее событие» с
        возрастом; возраст >= 15 мин помечается «данные могут быть устарели».
        Строки разделены '\\n' (панель — QLabel wordwrap, вызывающая сторона)."""
        s = self.state
        if s is None:
            return ""
        now = now if isinstance(now, datetime) else _now_utc()
        cname = s.get("commodity_name") or s["symbol"]
        lines = []
        if s["status"] == "done":
            profit = s["revenue_cr"] - s["spent_cr"]
            lines.append(
                "Маршрут выполнен: выручка %s CR − закупка %s CR = прибыль %s CR. "
                "Комиссии рынка в полях события журнала нет — из расчёта не "
                "вычитались; фактическое зачисление в игре может отличаться." % (
                    _fmt_cr(s["revenue_cr"]), _fmt_cr(s["spent_cr"]), _fmt_cr(profit)))
        elif s["step"] == 2:
            step2_plan = _step2_plan(s)
            lines.append("Шаг 2/2 — продать до %s т на «%s» (%s)." % (
                _fmt_t(step2_plan), s["sell_station"], s["sell_system"]))
            if s["sold_t"] > 0:
                lines.append("Продано %s из %s т за %s CR (TotalSale)." % (
                    _fmt_t(s["sold_t"]), _fmt_t(step2_plan), _fmt_cr(s["revenue_cr"])))
            else:
                lines.append("Продано: 0 т.")
        else:
            lines.append("Активный маршрут: шаг 1/2 — купить «%s» (%s), план %s т на «%s» (%s) "
                         "→ продать на «%s» (%s)." % (
                             cname, s["symbol"], _fmt_t(s["planned_t"]),
                             s["buy_station"], s["buy_system"],
                             s["sell_station"], s["sell_system"]))
            if s["bought_t"] <= 0:
                lines.append("Куплено: 0 т.")
            else:
                lines.append("Куплено %s из %s т за %s CR (TotalCost). Отъезд от «%s» "
                             "зафиксирует шаг 1 как частичный." % (
                                 _fmt_t(s["bought_t"]), _fmt_t(s["planned_t"]),
                                 _fmt_cr(s["spent_cr"]), s["buy_station"]))
        if s["status"] == "unmatched":
            lines.append("Маршрут не засчитан: груз не сопоставлен с покупкой по маршруту — "
                         "факты в примечаниях; сбросьте маршрут или начните заново.")
        if self.restore_note:
            lines.append(self.restore_note)
        if self.cargo_warning:
            lines.append(self.cargo_warning)
        lines.append(self._last_event_text(now))
        for note in self.notes:
            lines.append(note)
        return "\n".join(lines)


def restore_state(state, journal_dir=None):
    """Восстановление активного маршрута при старте (вердикт §4.8).

    Возврат (tracker|None, note|None):
    - state None/не dict — (None, None): маршрута нет, тихо;
    - битая структура — (None, строка) + log.warning (авто-очистка молча
      ЗАПРЕЩЕНА);
    - журнал старше started_ts или не найден — (None, «маршрут не подтверждён
      журналом (журнал от <дата>) — начать заново»); кнопка сброса —
      ответственность UI;
    - валидно и журнал не старше — tracker + «маршрут восстановлен; событий
      после перезапуска ещё не было» (позиция засевается одним полным вызовом)."""
    if state is None:
        return None, None
    if not isinstance(state, dict):
        log.warning("route_tracker: active_route — не dict (%s) — сброшен в None",
                    type(state).__name__)
        return None, "Маршрут не подтверждён: сохранённое состояние повреждено — начать заново."
    validated = validate_state(state)
    if validated is None:
        log.warning("route_tracker: active_route — битая структура — сброшен в None")
        return None, "Маршрут не подтверждён: битая структура состояния — начать заново."
    jdate = newest_journal_date(journal_dir)
    sdate = validated["started_ts"][:10]
    if jdate is None or (sdate and jdate < sdate):
        log.info("route_tracker: маршрут не подтверждён журналом (дата журнала %s, "
                 "старт плана %s)", jdate or "не найдена", sdate)
        return None, ("Маршрут не подтверждён журналом (журнал от %s) — начать заново."
                      % (jdate if jdate else "неизвестную дату"))
    note = "Маршрут восстановлен; событий после перезапуска ещё не было."
    tracker = RouteTracker(validated, journal_dir=journal_dir, restore_note=note)
    tracker.seed()
    return tracker, note