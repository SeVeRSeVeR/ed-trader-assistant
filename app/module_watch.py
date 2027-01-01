"""app/module_watch.py — Watchlist модулей и онлайн-проверка наличия (EDDN lookup).

Заказ W4-J2 (instructions/2027-01-02-fit-tiers/WAVE-4.md §1.2). Чистая модельная
часть без Qt; единственная сетевая точка — `default_fetch_json` (urllib,
таймаут ≤30 с, лимит размера ответа `MAX_RESPONSE_BYTES`); все функции цепочки
проверки наличия принимают параметр `fetch_json=None` (в тестах подаётся
`fake_fetch_json`, реальная сеть из `app/tests/test_module_watch.py` не вызывается
ни разу — гарантия закреплена тестом с падающим моком `urllib.request.urlopen`).

Сетевые форматы проверены живыми HTTP-запросами к edgalaxydata.space
(02.01.2027, см. отчёт заказа W4-J2) — не отходь от этих фактов по догадкам:
- Шаг 1: GET LOOKUP_BASE + quote(name) + ?limitMatches=N&minDate=YYYY-MM-DD →
  JSON-СПИСОК карточек станций; внутри карточки `Matches` — список метаданных
  событий (ключи Schema/Timestamp/Extract/SoftwareName), БЕЗ поля message и
  БЕЗ списка модулей. Признак искомой схемы — подстрока "/outfitting/" в
  `Schema`, приоритет endswith("/outfitting/3"), запасной вариант "/outfitting/2";
  из подходящих выбирается самый свежий по `Timestamp` (ISO-строки с "Z"
  сортируются лексикографически корректно, reverse=True).
- Шаг 2: GET по URL `Extract` → JSON-словарь {$schemaRef, header, message};
  `message.modules` — полный список витрины станции; `message.timestamp` —
  время репорта в игре (его берём для возраста данных, а НЕ время запроса).
- Безопасность: сервер отдаёт `Extract` со схемой http:// — перед запросом
  hostname обязан входить в жёсткий список ALLOWED_EXTRACT_HOSTS
  (подставная ссылка на сторонний сервер не проходит), схема http
  заменяется на https приоритетно (`_safe_extract_url`). Живая разведка
  02.01.2027 подтвердила: https для edgalaxydata.space отвечает 200 (результат
  — в отчёте W4-J2); если https когда-либо перестанет отвечать, единственно
  допустимый запасной вариант — исходная схема http ТОГО ЖЕ хоста из
  ALLOWED_EXTRACT_HOSTS (решение основано на факте разведки, не на догадке).
- Цены (железное правило): `BuyMercCoinsPrice` — цена в MERC COINS, а не ARX;
  при `BuyMercCoinsPrice > 0` и `BuyPrice == 0` позиция ВСЕГДА
  `price_kind="merc_coins"` с ценой в `price_merc_coins` — никогда не «ARX»
  и никогда не сложение с CR.

Ловушка дублей symbol в каталоге (проверена SQL на ed.db): у одного symbol
может быть несколько строк (стандартная + отдельная Merc-строка, например
'Int_ModuleReinforcement_Size5_Class2' → 'Module Reinforcement Package'
и 'Heavy Duty MRP' с extra.mercCoin=450) — индекс by_symbol хранит СПИСОК
строк, выбор варианта делает `match_module_row` через `module_access`.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import equipment_engine, module_access
from app.fit_cost import format_cr
from app.paths import project_root, user_data_root

# --- Сетевые константы (факты проверены живыми запросами 02.01.2027) ---------

LOOKUP_BASE = "https://edgalaxydata.space/eddn-lookup-v2/stations/"

#: Жёсткий разрешённый список хостов для URL Extract (защита от подставной
#: ссылки на сторонний сервер). Единственный допустимый хост — проверенный.
ALLOWED_EXTRACT_HOSTS = {"edgalaxydata.space"}

#: Максимальный размер ответа (защита от бесконечного ответа в память).
MAX_RESPONSE_BYTES = 20 * 1024 * 1024  # ~20 МБ

DEFAULT_TIMEOUT_S = 30.0

USER_AGENT = ("EDTraderAssistant/module_watch (EDDN outfitting lookup; "
              "https://github.com/edtrader-assistant)")

# --- Текст-предупреждения (проверяются тестом на вхождение в note_ru) --------

DISCLAIMER_RU = (
    "Подтверждения наличия — по репортам других игроков в EDDN на указанное "
    "время отчёта; в игре на момент перелёта витрина может измениться. "
    "Пустой результат не доказывает отсутствие модуля на станции (недавних "
    "репортов мало, часть Powerplay/sku модулей EDDN не передаёт, лимит "
    "станций за проход). Пустой поиск не означает поломку проверки — "
    "окно репортов EDDN ограничено."
)

#: Честный текст станции без outfitting-репортов в окне (DOD §1.2, шаг 1 п.3).
NO_OUTFITTING_NOTE_RU = (
    "в окне последних событий станции в EDDN сообщений Outfitting не найдено "
    "— это не значит, что у станции нет магазина модулей или нужного модуля"
)

PRESET_CAVEATS_RU = {
    "powerplay": (
        "Часть модулей Powerplay и tech broker отбрасывается публикациями "
        "EDDN из-за правила sku — отсутствие модуля в результатах НЕ "
        "доказывает, что его нет у станции в игре"
    ),
    "preeng_cg": (
        "Преинженерные модули за Community Goal обычно выдавались только как "
        "награды за кампании и в постоянной витрине магазинов не продаются — "
        "сигнал по ним почти всегда пустой, и пустой результат не означает "
        "поломку поиска"
    ),
}

PRESET_KEYS = ("custom", "merc_coins", "powerplay", "preeng_cg")

# Внутренние управляющие исключения цикла проверки (не сетевые ошибки).


class WatchFetchError(Exception):
    """Сетевая/таймаут/HTTP != 200/невалидный JSON — единая ошибка загрузки.

    Все ошибки внутри вызова fetch_json сводятся к этому типу, поэтому цикл
    check_system_watchlist ловит именно WatchFetchError (без широкого
    except Exception, который спрятал бы баги сопоставления).
    """


class _StopRequested(Exception):
    """Внутренний сигнал: пакет прерван пользователем (should_stop/sleep)."""


class _UnsafeExtractUrl(Exception):
    """Внутренний сигнал: URL Extract с неразрешённого хоста/схемы."""


# --- Единственная сетевая точка ----------------------------------------------


def default_fetch_json(url, timeout_s=DEFAULT_TIMEOUT_S):
    """GET url → разобранный JSON (словарь/список). Исключение — WatchFetchError.

    Таймаут не более 30 с; ответ читается с жёстким лимитом MAX_RESPONSE_BYTES
    (известный огромный Content-Length отсекается сразу, либо переполнение
    ловится на read(max_bytes + 1)).
    """
    try:
        timeout_s = float(timeout_s)
    except (TypeError, ValueError):
        timeout_s = DEFAULT_TIMEOUT_S
    if timeout_s <= 0 or timeout_s > 30.0:
        timeout_s = max(1.0, min(timeout_s, 30.0))
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            status = getattr(resp, "status", None)
            if status is None:
                status = resp.getcode()
            if status != 200:
                raise WatchFetchError("HTTP %s для %s" % (status, url))
            content_length = 0
            try:
                content_length = int(resp.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                content_length = 0
            if content_length > MAX_RESPONSE_BYTES:
                raise WatchFetchError(
                    "ответ слишком большой (Content-Length=%d > %d): %s"
                    % (content_length, MAX_RESPONSE_BYTES, url))
            data = resp.read(MAX_RESPONSE_BYTES + 1)
    except WatchFetchError:
        raise
    except (OSError, urllib.error.URLError) as exc:
        # URLError и socket.timeout — подклассы OSError; сетевые ошибки — сюда.
        raise WatchFetchError("сетевая ошибка при загрузке %s: %s" % (url, exc)) from exc
    if len(data) > MAX_RESPONSE_BYTES:
        raise WatchFetchError(
            "ответ больше %d байт: %s" % (MAX_RESPONSE_BYTES, url))
    try:
        return json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise WatchFetchError("невалидный JSON в ответе %s" % url) from exc


def _lookup_url(station_name, limit_matches, min_date):
    """URL шага 1: имя станции через quote(safe="") (пробелы → %20)."""
    quoted = urllib.parse.quote(str(station_name or ""), safe="")
    return "%s%s?limitMatches=%d&minDate=%s" % (
        LOOKUP_BASE, quoted, int(limit_matches), min_date)


def default_min_date(days=14):
    """minDate по умолчанию: дата минус `days` суток от текущей UTC даты."""
    return (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()


def _safe_extract_url(extract_url):
    """URL Extract перед шагом 2 или None (небезопасный URL).

    hostname строго из ALLOWED_EXTRACT_HOSTS, схема http/https; http
    заменяется на https (приоритет https подтверждён живой разведкой
    02.01.2027 — https для edgalaxydata.space отвечает HTTP 200).
    """
    try:
        parsed = urllib.parse.urlparse(str(extract_url or ""))
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https"):
        return None
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_EXTRACT_HOSTS:
        return None
    if parsed.scheme == "http":
        parsed = parsed._replace(scheme="https")
    return parsed.geturl()


def _pos_int(v):
    """Положительное целое число или None (bool/нечисла/≤0 — не цена)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        iv = int(v)
    except (OverflowError, ValueError):
        return None
    return iv if iv > 0 else None


# --- Каталог модулей из ed.db (один mode=ro коннект на вызов) ----------------


def _catalog_module_index(db_path=None):
    """Индекс каталога modules из ed.db. Возвращает (index, available).

    index = {"by_symbol": {symbol.strip().lower(): [список строк-модулей]},
             "by_edid": {int(edid): строка}}
    Строка каталога: {"symbol", "name", "class", "rating", "edid", "cost",
    "extra"} (extra — разобранный dict extra_json). One соединение mode=ro на
    весь вызов (не по строке EDDN!), закрывается в finally. При недоступной
    БД — (пустой индекс, False) БЕЗ исключения (вызывающий ставит флаг
    catalog_unavailable).
    """
    if db_path is None:
        db_path = project_root() / "knowledge" / "ed.db"
    p = Path(db_path)
    by_symbol: dict = {}
    by_edid: dict = {}
    if not p.exists():
        return {"by_symbol": by_symbol, "by_edid": by_edid}, False
    con = None
    try:
        con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
        cur = con.cursor()
        for sym, name, cls, rating, edid, cost, extra_json in cur.execute(
                "SELECT symbol, name, class, rating, edid, cost, extra_json "
                "FROM modules"):
            if sym is None or not str(sym).strip():
                continue
            row = {"symbol": str(sym).strip(), "name": name, "class": cls,
                   "rating": rating, "edid": None, "cost": 0, "extra": {}}
            row["edid"] = _pos_int(edid)
            try:
                row["cost"] = int(cost or 0)
            except (TypeError, ValueError):
                row["cost"] = 0
            ex = extra_json
            if isinstance(ex, str):
                try:
                    ex = json.loads(ex)
                except (ValueError, TypeError):
                    ex = None
            if isinstance(ex, dict):
                row["extra"] = ex
            by_symbol.setdefault(row["symbol"].lower(), []).append(row)
            if row["edid"] is not None:
                prev = by_edid.get(row["edid"])
                # При дублях edid приоритет — первая стандартная строка cost>0.
                if prev is None or (prev.get("cost", 0) <= 0
                                    and row["cost"] > 0):
                    by_edid[row["edid"]] = row
    except (sqlite3.Error, OSError):
        return {"by_symbol": {}, "by_edid": {}}, False
    finally:
        if con is not None:
            con.close()
    return {"by_symbol": by_symbol, "by_edid": by_edid}, True


def _row_merc_coins(row):
    """Число mercCoin строки каталога (extra/preEngineered) или None."""
    try:
        info = module_access.classify_module(row)
    except Exception:  # noqa: BLE001 — классификация не должна ронять выбор
        return None
    if info.get("kind") != module_access.KIND_MERCOIN:
        return None
    return _pos_int(info.get("merc_coins"))


def _row_is_merc(row):
    try:
        info = module_access.classify_module(row)
    except Exception:  # noqa: BLE001
        return False
    return info.get("kind") == module_access.KIND_MERCOIN


def match_module_row(eddn_item, catalog_idx):
    """Выбор строки каталога под элемент EDDN. Возвращает (row|None, way).

    way: "symbol_variant" (Merc-вариант с точным/близким mercCoin), "symbol"
    (стандартная строка по symbol), "edid" (fallback по FDevID), "unmatched".
    Для режима Merc Coins (BuyMercCoinsPrice > 0, BuyPrice == 0): точное
    совпадение каталожного mercCoin с ценой EDDN (наш живой пример:
    Heavy Duty MRP, mercCoin=450); если точного нет — первая Merc-строка
    (matched_variant_exact=False, docstring-фиксация); если Merc-строк нет —
    fallback по edid. Иначе — стандартная (не Merc) строка, предпочтительно
    с edid == id из EDDN. Не нашли нигде — (None, "unmatched"): вызывающий
    всё равно формирует позицию по данным EDDN (сырой Name), модули новых
    патчей не теряются.
    """
    if not isinstance(eddn_item, dict):
        return None, "unmatched"
    by_symbol = (catalog_idx or {}).get("by_symbol") or {}
    sym_l = str(eddn_item.get("Name") or "").strip().lower()
    cands = by_symbol.get(sym_l) or []
    merc_price = _pos_int(eddn_item.get("BuyMercCoinsPrice"))
    raw_id = eddn_item.get("id")
    edid = None
    if isinstance(raw_id, int) and not isinstance(raw_id, bool) and raw_id > 0:
        edid = raw_id
    elif isinstance(raw_id, float) and raw_id > 0:
        edid = int(raw_id)

    if merc_price is not None:
        merc_rows = [r for r in cands if _row_is_merc(r)]
        if merc_rows:
            for r in merc_rows:
                if _row_merc_coins(r) == merc_price:
                    return r, "symbol_variant"
            return merc_rows[0], "symbol_variant"
        # Merc-строк среди кандидатов нет — падаем в fallback по edid ниже.
    else:
        std_rows = [r for r in cands if not _row_is_merc(r)]
        if std_rows:
            if edid is not None:
                for r in std_rows:
                    if r.get("edid") == edid:
                        return r, "symbol"
            pref = [r for r in std_rows if (r.get("cost") or 0) > 0]
            return (pref or std_rows)[0], "symbol"

    if edid is not None:
        row = ((catalog_idx or {}).get("by_edid") or {}).get(edid)
        if row is not None:
            return row, "edid"
    return None, "unmatched"# --- Чистый разбор ответов EDDN (без сети) ------------------------------------


def select_latest_outfitting_extract(cards_payload, *, station_name,
                                     market_id=None):
    """Выбор карточки станции и свежего outfitting-события в её Matches.

    Возвращает (item, info):
    - item — словарь метаданных выбранного элемента Matches (с Extract и
      Timestamp) или None, если карточки/подходящих событий нет;
    - info = {"status": "ok" | "lookup_no_card" | "no_outfitting_in_window",
              "matched_by_market_id": True/False/None,
              "matches_seen": int, "outfitting_seen": int}.

    Приоритет схемы — endswith("/outfitting/3"), иначе любой "/outfitting/"
    (в том числе /2); из выбранных берётся самый свежий по Timestamp
    (строковая сортировка ISO с "Z" корректна, reverse=True). Shipyard и
    прочие схемы игнорируются, даже если их Timestamp свежнее.
    """
    info = {"status": "lookup_no_card", "matched_by_market_id": None,
            "matches_seen": 0, "outfitting_seen": 0}
    cards = cards_payload if isinstance(cards_payload, list) else []
    name_l = str(station_name or "").strip().lower()
    by_name = [c for c in cards if isinstance(c, dict)
               and str(c.get("StationName") or "").strip().lower() == name_l]
    card = None
    if by_name:
        card = by_name[0]
        if market_id is not None:
            for c in by_name:
                if c.get("MarketId") == market_id:
                    card = c
                    break
        info["matched_by_market_id"] = (card.get("MarketId") == market_id
                                        if market_id is not None else None)
    if card is None:
        return None, info
    info["status"] = "ok"
    matches = card.get("Matches")
    matches = matches if isinstance(matches, list) else []
    info["matches_seen"] = len(matches)
    outfitting = []
    for m in matches:
        if not isinstance(m, dict):
            continue
        if "/outfitting/" in str(m.get("Schema") or ""):
            outfitting.append(m)
    info["outfitting_seen"] = len(outfitting)
    v3 = [m for m in outfitting
          if str(m.get("Schema") or "").endswith("/outfitting/3")]
    pool = v3 if v3 else outfitting
    if not pool:
        info["status"] = "no_outfitting_in_window"
        return None, info
    pool.sort(key=lambda m: str(m.get("Timestamp") or ""), reverse=True)
    return pool[0], info


def _normalize_module_entry(item, row, way):
    """Нормализованная запись одного модуля витрины станции.

    Железное правило цены: BuyMercCoinsPrice > 0 и BuyPrice == 0 →
    price_kind="merc_coins" и цена в price_merc_coins (НИКОГДА в price_cr,
    никогда не «ARX», никогда не сложение с CR).
    """
    raw_name = str(item.get("Name") or "")
    merc_price = _pos_int(item.get("BuyMercCoinsPrice"))
    buy_price = _pos_int(item.get("BuyPrice"))
    merc_mode = merc_price is not None and buy_price in (None, 0)
    if merc_mode:
        price_kind, price_cr, price_mc = "merc_coins", None, merc_price
    else:
        price_kind, price_cr, price_mc = "cr", buy_price, None
    return {
        "symbol": row["symbol"] if row else raw_name,
        "symbol_key": raw_name.strip().lower(),
        "name": (row.get("name") or raw_name) if row else raw_name,
        "price_cr": price_cr,
        "price_merc_coins": price_mc,
        "price_kind": price_kind,
        "matched_by": way,
        "cls": row.get("class") if row else None,
        "rating": row.get("rating") if row else None,
        "unmatched_catalog": way == "unmatched",
    }


def parse_outfitting_extract(extract_payload, catalog_idx, *,
                             expected_market_id=None, station_name=None):
    """Разбор ответа шага 2 (Extract) в сводку магазина станции.

    Мягкий fallback: если пришёл сразу словарь message — используется он.
    Возвращает: {"module_entries": [...], "by_symbol_key": {key: [записи]},
    "entries_count": int, "unmatched_module_count": int, "format_error":
    str|None, "report_timestamp" (message.timestamp — время репорта в игре,
    НЕ время запроса!), "market_id", "station_name", "system_name"}.
    """
    payload = extract_payload if isinstance(extract_payload, dict) else {}
    msg = payload.get("message")
    if not isinstance(msg, dict):
        msg = payload
    result = {
        "module_entries": [], "by_symbol_key": {}, "entries_count": 0,
        "unmatched_module_count": 0, "format_error": None,
        "report_timestamp": msg.get("timestamp"),
        "market_id": msg.get("marketId")
        if msg.get("marketId") is not None else expected_market_id,
        "station_name": msg.get("stationName") or station_name,
        "system_name": msg.get("systemName"),
    }
    modules = msg.get("modules")
    if not isinstance(modules, list):
        result["format_error"] = (
            "в ответе Extract нет списка message.modules — формат повреждён")
        return result
    by_key: dict = {}
    unmatched = 0
    for item in modules:
        if not isinstance(item, dict):
            continue
        row, way = match_module_row(item, catalog_idx or {})
        entry = _normalize_module_entry(item, row, way)
        result["module_entries"].append(entry)
        by_key.setdefault(entry["symbol_key"], []).append(entry)
        if way == "unmatched":
            unmatched += 1
    result["by_symbol_key"] = by_key
    result["entries_count"] = len(result["module_entries"])
    result["unmatched_module_count"] = unmatched
    return result


# --- Пресеты правила отбора ---------------------------------------------------


def preset_watch_rules(preset_key, *, custom_symbols=None, db_path=None):
    """Структура правила отбора находок под пресет.

    {"preset_key", "symbols_lower": set, "require_price_kind": None |
    "merc_coins", "caveat": str|None, "catalog_unavailable": bool}.
    - "custom": конкретные символы игрока (хит по symbol_key, цена — своей
      валютой, условия по валюте нет);
    - "merc_coins": все Merc-модули каталога (module_access kind=='MERCOIN')
      + ОБЯЗАТЕЛЬНОЕ двойное условие: хит только при price_kind ==
      "merc_coins" у найденной записи (иначе обычный кредитный модуль с тем
      же symbol дал бы ложный сигнал о Merc-модуле);
    - "powerplay": extra_json.powerplay или extra_json.pp — то же условие,
      что в equipment_engine.rarity_marks_by_symbol (не выдумано новое);
    - "preeng_cg": extra_json.preEngineered.availability == 'CG'
      (условие как в module_access: str().strip().lower() == 'cg').
    Для powerplay/preeng_cg прикреплён обязательный preset_caveat.
    """
    key = str(preset_key or "").strip().lower()
    if key == "custom":
        symbols = {str(s).strip().lower()
                   for s in (custom_symbols or []) if str(s).strip()}
        return {"preset_key": "custom", "symbols_lower": symbols,
                "require_price_kind": None, "caveat": None,
                "catalog_unavailable": False}
    if key not in PRESET_KEYS:
        raise ValueError("неизвестный пресет watchlist: %r" % (preset_key,))
    idx, available = _catalog_module_index(db_path)
    symbols = set()
    for rows in idx.get("by_symbol", {}).values():
        for row in rows:
            ex = row.get("extra") or {}
            if key == "merc_coins":
                if _row_is_merc(row):
                    symbols.add(row["symbol"].lower())
            elif key == "powerplay":
                if ex.get("powerplay") or ex.get("pp"):
                    symbols.add(row["symbol"].lower())
            elif key == "preeng_cg":
                pre = ex.get("preEngineered")
                if isinstance(pre, dict) and str(
                        pre.get("availability") or "").strip().lower() == "cg":
                    symbols.add(row["symbol"].lower())
    return {
        "preset_key": key,
        "symbols_lower": symbols,
        "require_price_kind": "merc_coins" if key == "merc_coins" else None,
        "caveat": PRESET_CAVEATS_RU.get(key),
        "catalog_unavailable": not available,
    }


# --- Хранение пользовательского watchlist --------------------------------------


def default_watchlist_path():
    """Файл watchlist в папке профиля приложения (app.paths.user_data_root —
    с учётом ED_TRADER_USER_DATA; %LOCALAPPDATA% вручную не собирается)."""
    return user_data_root() / "module_watchlist.json"


def load_watchlist(path=None):
    """Список символов watchlist. Отсутствующий файл или битый JSON → []."""
    p = Path(path) if path is not None else default_watchlist_path()
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError:
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    syms = data.get("symbols") if isinstance(data, dict) else None
    if not isinstance(syms, list):
        return []
    return [str(s) for s in syms if isinstance(s, str) and s.strip()]


def save_watchlist(symbols, path=None):
    """Атомарное сохранение: {"version": 1, "symbols": [...]} во временный
    файл той же папки + os.replace (обрыв записи не оставляет полупустой
    module_watchlist.json). Пустые строки и дубли отбрасываются, порядок
    сохранения."""
    p = Path(path) if path is not None else default_watchlist_path()
    seen = set()
    out = []
    for s in symbols or []:
        if not isinstance(s, str):
            continue
        s2 = s.strip()
        if not s2 or s2 in seen:
            continue
        seen.add(s2)
        out.append(s2)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"version": 1, "symbols": out}, ensure_ascii=False,
                   indent=1),
        encoding="utf-8")
    os.replace(str(tmp), str(p))


# --- Хиты против правила (чистая функция) ---------------------------------------


def _parse_now_ts(now_ts):
    """now_ts → datetime (ISO-строка с 'Z' или datetime) или None."""
    if isinstance(now_ts, datetime):
        return now_ts
    if isinstance(now_ts, str) and now_ts.strip():
        try:
            dt = datetime.fromisoformat(now_ts.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return None


def find_hits_for_rule(store_summary, rule, *, now_ts=None, seen_keys=None):
    """Хиты магазина станции под правило watchlist. ЧИСТАЯ: не мутирует
    `seen_keys` (если передан — хит получает is_new = dedup_key не в наборе;
    при отсутствии seen_keys is_new=True). Перенос ключей в набор делает
    отдельная `mark_seen` после показа.

    Хит: station_name/system_name/market_id, symbol/name/cls/rating,
    price_kind/price_cr/price_merc_coins + готовая price_text (для
    "merc_coins" — ровно f"{n} Merc Coins", НИКОГДА «ARX» и не сложение с CR;
    для "cr" — fit_cost.format_cr + " CR"), unmatched_catalog,
    report_timestamp (message.timestamp — НЕ время запроса!),
    report_age_hours/report_age_text (equipment_engine), dedup_key =
    f"{market_id}|{symbol}|{report_timestamp}|{price_kind}".
    """
    store = store_summary if isinstance(store_summary, dict) else {}
    entries = store.get("module_entries") or []
    rule = rule if isinstance(rule, dict) else {}
    symbols = rule.get("symbols_lower")
    require_kind = rule.get("require_price_kind")
    now_dt = _parse_now_ts(now_ts)
    rt = store.get("report_timestamp")
    age_hours = None
    if rt is not None:
        try:
            age_hours = equipment_engine.age_hours_from_iso(rt, now=now_dt)
        except Exception:  # noqa: BLE001 — сбой парсинга даты не роняет хиты
            age_hours = None
    if age_hours is None:
        age_text = "время репорта не распознано: %s" % (rt,)
    else:
        age_text = equipment_engine.format_age_ru(age_hours)
    hits = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        if symbols is not None and e.get("symbol_key") not in symbols:
            continue
        if require_kind is not None and e.get("price_kind") != require_kind:
            continue
        price_kind = e.get("price_kind") or "cr"
        price_cr = e.get("price_cr")
        price_mc = e.get("price_merc_coins")
        if price_kind == "merc_coins":
            price_text = ("%d Merc Coins" % price_mc
                          if price_mc is not None
                          else "цена Merc Coins не указана")
        else:
            price_text = "%s CR" % format_cr(price_cr)
        market_id = store.get("market_id")
        symbol = e.get("symbol") or ""
        dedup_key = "%s|%s|%s|%s" % (market_id, symbol, rt, price_kind)
        hits.append({
            "station_name": store.get("station_name"),
            "system_name": store.get("system_name"),
            "market_id": market_id,
            "symbol": symbol,
            "name": e.get("name") or symbol,
            "cls": e.get("cls"),
            "rating": e.get("rating"),
            "price_kind": price_kind,
            "price_cr": price_cr,
            "price_merc_coins": price_mc,
            "price_text": price_text,
            "unmatched_catalog": bool(e.get("unmatched_catalog")),
            "report_timestamp": rt,
            "report_age_hours": age_hours,
            "report_age_text": age_text,
            "dedup_key": dedup_key,
            "is_new": True if seen_keys is None
            else dedup_key not in seen_keys,
        })
    return hits


def mark_seen(hits, seen_keys):
    """Добавить dedup_key найденных хитов в набор просмотренных (отдельная
    функция — find_hits_for_rule остаётся чистой)."""
    if seen_keys is None:
        return
    for h in hits or []:
        key = h.get("dedup_key")
        if key:
            seen_keys.add(key)# --- Полная проверка наличия в пакете станций ----------------------------------


def _default_sleep_or_stop(seconds, should_stop=None):
    """Пейсер по умолчанию: при переданном should_stop ждёт срезами по 0,1 с
    с проверкой остановки; иначе — простой time.sleep. Возвращает True, если
    ожидание прервано остановкой."""
    if should_stop is None:
        time.sleep(seconds)
        return False
    waited = 0.0
    while waited < seconds:
        if should_stop():
            return True
        step = min(0.1, seconds - waited)
        time.sleep(step)
        waited += step
    return False


def check_system_watchlist(stations, rule, *, offline=False, max_stations=12,
                           lookup_matches=150, second_pass_limit=300,
                           min_date=None, min_interval_s=2.0, fetch_json=None,
                           sleep_or_stop=None, should_stop=None,
                           seen_keys=None, db_path=None, now_iso=None):
    """Проверка наличия модулей по watchlist в пакете станций системы (EDDN).

    Stations — список словарей станций (вызывающий отсортирует разумно):
    имя читается как st["name"] или st["station_name"], market_id как
    st["market_id"] или st["MarketId"]; станции с явным has_outfitting == 0 /
    False пропускаются в skipped_no_outfitting (HTTP на них не тратится).

    Пейсер: между ЛЮБЫМИ двумя подряд вызовами fetch_json (шаг 1 разных
    станций, повторный шаг 1, шаг 2 Extract) ровно один вызов
    sleep_or_stop(min_interval_s); если sleep_or_stop вернул True — пакет
    немедленно прерван (stopped=True), следующий HTTP не выполняется.

    Коды статуса (зафиксированы здесь и в тестах):
    - "skipped_offline" — ЖЕЛЕЗНЫЙ офлайн-гейт: offline=True → немедленный
      возврат без единого вызова fetch_json/индекса/URL;
    - "ok" — все запланированные станции обработаны без ошибок;
    - "partial_errors" — часть станций упала на сетевых ошибках
      (WatchFetchError), но хотя бы одна проверена;
    - "errors" — все запланированные станции упали на сетевых ошибках;
    - "partial" — остановлено пользователем (should_stop), проверены >0;
    - "stopped" — остановлено пользователем до проверки первой станции.
    Статусы отдельной станции (station_summaries[].status): "ok",
    "lookup_no_card", "no_outfitting_in_window", "network_error",
    "unsafe_extract_url", "format_error".

    Возвращает: {"status", "hits" (отсортированы: сначала is_new=True, затем
    по возрастанию report_age_hours, None — в конец), "station_summaries",
    "station_errors", "meta" {"stations_available", "stations_planned",
    "stations_checked", "catalog_unavailable", ...}, "stopped", "note_ru"
    (содержит DISCLAIMER_RU: «не доказывает»/«не означает» — проверка тестом)}.
    """
    # ЖЕЛЕЗНЫЙ офлайн-гейт: ни fetch_json, ни индекса, ни URL.
    if offline:
        return {
            "status": "skipped_offline",
            "stations_checked": 0,
            "hits": [],
            "station_summaries": [],
            "station_errors": [],
            "stopped": False,
            "note_ru": ("Проверка пропущена: активен режим «Только сохранённые "
                        "данные (без сети)» — сетевые запросы не выполнялись"),
        }

    fetch = fetch_json if callable(fetch_json) else default_fetch_json
    if sleep_or_stop is None:
        def sleep_or_stop(seconds):  # noqa: D401 — привязка should_stop в замыкании
            return _default_sleep_or_stop(seconds, should_stop)
    if min_date is None:
        min_date = default_min_date()

    # Пейсер между ЛЮБЫМИ двумя вызовами fetch_json: ровно одна пауза.
    net = {"calls": 0}

    def _fetch(url):
        if net["calls"]:
            if sleep_or_stop(min_interval_s):
                raise _StopRequested()
        net["calls"] += 1
        return fetch(url)

    # Подбор станций: явный has_outfitting == 0/False — пропуск без HTTP.
    suitable = []
    skipped_no_outfitting = []
    for st in stations or []:
        if not isinstance(st, dict):
            continue
        name = st.get("name") or st.get("station_name")
        mid = st.get("market_id")
        if mid is None:
            mid = st.get("MarketId")
        has_out = st.get("has_outfitting")
        if has_out is False or (isinstance(has_out, (int, float))
                                and not isinstance(has_out, bool)
                                and has_out == 0):
            skipped_no_outfitting.append(str(name or ""))
            continue
        suitable.append({"name": str(name or ""), "market_id": mid})
    stations_available = len(suitable)
    planned = min(stations_available, max_stations)

    # Каталог строится ОДИН раз на вызов (одно соединение mode=ro).
    catalog_idx, catalog_available = _catalog_module_index(db_path)

    results_by_station = []
    all_hits = []
    station_errors = []
    checked = 0
    stopped = False

    try:
        for st_info in suitable[:planned]:
            if should_stop is not None and should_stop():
                raise _StopRequested()
            name = st_info["name"]
            mid = st_info["market_id"]
            checked += 1
            summary = {"station_name": name, "status": "ok",
                       "report_timestamp": None, "entries_count": 0,
                       "matched_hits_count": 0, "unmatched_module_count": 0}
            try:
                item, sel_info = select_latest_outfitting_extract(
                    _fetch(_lookup_url(name, lookup_matches, min_date)),
                    station_name=name, market_id=mid)
                if item is None and sel_info["status"] == "no_outfitting_in_window":
                    # Ровно ОДИН повторный шаг 1 с limitMatches=300 (с пейсером).
                    item, sel_info = select_latest_outfitting_extract(
                        _fetch(_lookup_url(name, second_pass_limit, min_date)),
                        station_name=name, market_id=mid)
                if item is None:
                    summary["status"] = sel_info["status"]
                    if sel_info["status"] == "no_outfitting_in_window":
                        summary["note"] = NO_OUTFITTING_NOTE_RU
                    results_by_station.append(summary)
                    continue
                summary["matched_by_market_id"] = sel_info.get(
                    "matched_by_market_id")
                safe_url = _safe_extract_url(str(item.get("Extract") or ""))
                if safe_url is None:
                    raise _UnsafeExtractUrl()
                if should_stop is not None and should_stop():
                    raise _StopRequested()
                store = parse_outfitting_extract(
                    _fetch(safe_url), catalog_idx,
                    expected_market_id=mid, station_name=name)
                if store.get("market_id") is None:
                    store["market_id"] = mid
                if not store.get("station_name"):
                    store["station_name"] = name
                summary["report_timestamp"] = store.get("report_timestamp")
                summary["entries_count"] = store.get("entries_count", 0)
                summary["unmatched_module_count"] = store.get(
                    "unmatched_module_count", 0)
                if store.get("format_error"):
                    summary["status"] = "format_error"
                    summary["note"] = store["format_error"]
                hits = find_hits_for_rule(store, rule, now_ts=now_iso,
                                          seen_keys=seen_keys)
                if seen_keys is not None:
                    mark_seen(hits, seen_keys)
                summary["matched_hits_count"] = len(hits)
                all_hits.extend(hits)
                results_by_station.append(summary)
            except _StopRequested:
                raise
            except _UnsafeExtractUrl:
                station_errors.append({
                    "station_name": name,
                    "error": ("unsafe_extract_url — URL Extract с неразрешённого "
                              "хоста пропущен (защита от подставной ссылки)")})
                summary["status"] = "unsafe_extract_url"
                results_by_station.append(summary)
            except WatchFetchError as exc:
                station_errors.append({"station_name": name, "error": str(exc)})
                summary["status"] = "network_error"
                results_by_station.append(summary)
    except _StopRequested:
        stopped = True

    # Сортировка хитов: сначала is_new=True, затем по свежести репорта.
    all_hits.sort(key=lambda h: (
        not h.get("is_new", True),
        h["report_age_hours"] if h.get("report_age_hours") is not None
        else float("inf")))

    if stopped:
        status = "partial" if checked > 0 else "stopped"
    elif station_errors:
        status = "partial_errors" if checked > 0 else "errors"
    else:
        status = "ok"

    notes = [DISCLAIMER_RU]
    caveat = rule.get("caveat") if isinstance(rule, dict) else None
    if caveat:
        notes.append(caveat)
    if not catalog_available:
        notes.append("Каталог модулей ed.db недоступен — названия модулей "
                     "показаны по данным EDDN без сопоставления с каталогом")
    if skipped_no_outfitting:
        notes.append("Пропущены станции без магазина модулей по локальному "
                     "кэшу: %d" % len(skipped_no_outfitting))
    if station_errors:
        notes.append("Не удалось проверить станций из-за сетевых ошибок: %d "
                     "(список причин доступен в station_errors)"
                     % len(station_errors))
    if stopped:
        notes.append("Проверка остановлена пользователем после станций %d из "
                     "%d; показаны результаты, успевшие прийти до остановки"
                     % (checked, planned))

    return {
        "status": status,
        "hits": all_hits,
        "station_summaries": results_by_station,
        "station_errors": station_errors,
        "stopped": stopped,
        "meta": {
            "stations_available": stations_available,
            "stations_planned": planned,
            "stations_checked": checked,
            "catalog_unavailable": not catalog_available,
            "skipped_no_outfitting": skipped_no_outfitting,
            "net_calls": net["calls"],
            "price_note": ("Цены — из репортов EDDN на момент report_timestamp; "
                           "BuyMercCoinsPrice — цена в Merc Coins (не ARX)"),
        },
        "note_ru": "\n".join(notes),
    }