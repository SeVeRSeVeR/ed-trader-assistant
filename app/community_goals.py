"""Трекер community goals Elite Dangerous: офлайн (журнал) + онлайн (публичный API).

Две независимые части, обе без Qt:

1. ОФЛАЙН — `goals_from_journal(journal_dir)`: статус CG из последнего журнала
   (`Journal.2*.log`, чтение ТОЛЬКО, папка — параметр или `ED_JOURNAL_DIR`,
   образец — app/journal_materials.py; его функции `default_journal_dir` /
   `newest_journal_path` переиспользуются напрямую). События журнала (официальный
   Player Journal Manual, сверено по PDF v18 И v32 с hosting.zaonce.net):
   - `CommunityGoal` — снимок ВСЕХ подписанных CG (`CurrentGoals[]`: CGID, Title,
     SystemName, MarketName, Expiry, IsComplete, CurrentTotal, PlayerContribution,
     NumContributors, PlayerPercentileBand, TopTier{Name,Bonus}, опционально
     TopRankSize/PlayerInTopRank, TierReached/Bonus). Берётся ПОСЛЕДНЕЕ событие
     (v32: игра пишет его, когда данные с сервера изменились);
   - `CommunityGoalJoin` / `CommunityGoalDiscard` / `CommunityGoalReward`
     (CGID, Name, System[, Reward]) — действия игрока; суммируются по CGID.
   ВРИЯДИЕ: события `CommunityGoalInvite`/`CommunityGoalProgress`/
   `CommunityGoalExchange` в официальных Manual v18 и v32 ОТСУТСТВУЮТ — модуль
   их не поддерживает (не выдумывает); неизвестные имена событий молча
   игнорируются. Фиксация расхождения — в отчёте F3-A (GAPS).

2. ОНЛАЙН — `fetch_goals_online(...)`: единственная сетевая точка модуля.
   Эндпоинт (проверен ЖИВЬЁМ 2027-01-02 через FetchURL, без ключей):
   `https://api.orerve.net/2.0/website/initiatives/list?lang=en` — публичный
   эндпоинт сайта Frontier (документация EDCD/FDevIDs «Frontier API/
   FrontierDevelopments-other-APIs.md» и gist corenting). Ответ:
   `{"activeInitiatives": [...]}` (JSON при Accept: application/json; без
   параметра lang= эндпоинт отвечает 401 — параметр ОБЯЗАТЕЛЕН). На момент
   проверки активных CG не было (`[]`), поэтому схема ЭЛЕМЕНТА списка
   oficialno НЕ задокументирована: нормализация терпима (несколько кандидатов
   ключей), неизвестные поля — None, исходный элемент сохраняется в `raw`.
   Эндпоинт неофициальный (прокси сайта FDev) и может быть нестабилен: при
   любой ошибке (сеть/HTTP/JSON) — ЧЕСТНЫЙ status="error" с текстом, goals=None,
   БЕЗ фолбэков-обманок и без подмены «пусто вместо ошибка».

ЖЕЛЕЗНЫЙ офлайн-гейт (образец app/module_watch.py):
- сетевые вызовы происходят ТОЛЬКО внутри `fetch_goals_online` и только когда
  вызывающий ЯВНО попросил онлайн (`online=True` в `get_goal_summary`);
- `offline=True` → немедленный возврат status="skipped_offline" без единого
  вызова fetch/URL;
- `goals_from_journal` не трогает сеть никогда;
- injection: параметр `fetch_json` (callable url->JSON) — в тестах подаётся мок,
  реальная сеть не вызывается (гарантия закреплена тестом с падающим
  `urllib.request.urlopen`).

ПРАВИЛО «неизвестно ≠ 0»: все числовые поля (прогресс, дедлайн, награда) —
None при отсутствии данных; 0 означает именно ноль из события.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from app.journal_materials import default_journal_dir, newest_journal_path

DEFAULT_ENDPOINT = ("https://api.orerve.net/2.0/website/initiatives/list"
                    "?lang=en")
DEFAULT_TIMEOUT_S = 10.0
MAX_TIMEOUT_S = 30.0
MAX_RESPONSE_BYTES = 1024 * 1024  # список CG мал; 1 МБ — с запасом
USER_AGENT = ("EDTraderAssistant/community_goals (public FDev website "
              "initiatives endpoint; no key required)")

_CG_EVENT_MARKER = '"CommunityGoal'
_CG_EVENTS = ("CommunityGoal", "CommunityGoalJoin", "CommunityGoalDiscard",
              "CommunityGoalReward")


class CGFetchError(Exception):
    """Сетевая/таймаут/HTTP != 200/битый JSON — единая ошибка загрузки CG."""


# --- Единственная сетевая точка ------------------------------------------------


def default_fetch_json(url, timeout_s=DEFAULT_TIMEOUT_S):
    """GET url (Accept: application/json) -> разобранный JSON. Исключение —
    CGFetchError. Таймаут клампится в (0, 30] с; ответ ограничивается по
    Content-Length и по факту чтения."""
    try:
        timeout_s = float(timeout_s)
    except (TypeError, ValueError):
        timeout_s = DEFAULT_TIMEOUT_S
    if timeout_s <= 0 or timeout_s > MAX_TIMEOUT_S:
        timeout_s = max(1.0, min(timeout_s, MAX_TIMEOUT_S))
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT,
                      "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            status = getattr(resp, "status", None)
            if status is None:
                status = resp.getcode()
            if status != 200:
                raise CGFetchError("HTTP %s для %s" % (status, url))
            content_length = 0
            try:
                content_length = int(resp.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                content_length = 0
            if content_length > MAX_RESPONSE_BYTES:
                raise CGFetchError(
                    "ответ слишком большой (Content-Length=%d > %d): %s"
                    % (content_length, MAX_RESPONSE_BYTES, url))
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
    except CGFetchError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise CGFetchError("эндпоинт FDev недоступен (%s): %s" % (url, exc))
    if len(raw) > MAX_RESPONSE_BYTES:
        raise CGFetchError("ответ слишком большой (> %d байт): %s"
                           % (MAX_RESPONSE_BYTES, url))
    try:
        return json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError as exc:
        raise CGFetchError("битый JSON в ответе %s: %s" % (url, exc))


# --- Онлайн ---------------------------------------------------------------------


_ONLINE_NAME_KEYS = ("Name", "Title", "name", "title")
_ONLINE_SYSTEM_KEYS = ("System", "SystemName", "system", "systemName",
                       "starSystem")
_ONLINE_STATION_KEYS = ("Station", "StationName", "Market", "MarketName",
                        "station", "market")
_ONLINE_FACTION_KEYS = ("Faction", "faction", "InitiatorFaction")
_ONLINE_TYPE_KEYS = ("Type", "GoalType", "type", "goalType")
_ONLINE_EXPIRY_KEYS = ("Expiry", "EndTime", "EndDateTime", "endDate",
                       "expiry", "endTime")
_ONLINE_REWARD_KEYS = ("Reward", "RewardText", "reward", "rewardText")


def _first_str(item, keys):
    for key in keys:
        value = item.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _normalize_online_item(item):
    """Элемент activeInitiatives -> единый словарь CG. Схема элемента эндпоинта
    официально не задокументирована (на момент проверки активных CG не было),
    поэтому: терпимый поиск по кандидатам ключей, всё недостающее — None,
    исходный словарь сохраняется в `raw` (данные не теряются)."""
    if not isinstance(item, dict):
        return {"name": None, "faction": None, "system": None,
                "station": None, "goal_type": None, "deadline": None,
                "reward": None, "cg_id": None, "source": "online",
                "raw": item}
    return {
        "name": _first_str(item, _ONLINE_NAME_KEYS),
        "faction": _first_str(item, _ONLINE_FACTION_KEYS),
        "system": _first_str(item, _ONLINE_SYSTEM_KEYS),
        "station": _first_str(item, _ONLINE_STATION_KEYS),
        "goal_type": _first_str(item, _ONLINE_TYPE_KEYS),
        "deadline": _first_str(item, _ONLINE_EXPIRY_KEYS),
        "reward": _first_str(item, _ONLINE_REWARD_KEYS),
        "cg_id": item.get("CGID") if isinstance(item.get("CGID"), int) else None,
        "source": "online",
        "raw": item,
    }


def fetch_goals_online(*, offline=False, fetch_json=None,
                       timeout_s=DEFAULT_TIMEOUT_S, endpoint=DEFAULT_ENDPOINT):
    """Список активных CG с публичного эндпоинта (без ключей).

    ЖЕЛЕЗНЫЙ офлайн-гейт: offline=True -> status="skipped_offline", goals=None,
    НИ ОДНОГО вызова fetch_json/URL. Иначе fetch_json (инъекция для тестов) или
    default_fetch_json. Успех: {"status": "ok", "goals": [...], "endpoint": ...}.
    Любая ошибка: {"status": "error", "goals": None, "error": <текст>} — goals
    именно None (не пустой список): «нет данных» и «CG нет» не смешиваются.
    """
    if offline:
        return {"status": "skipped_offline", "goals": None, "error": None,
                "endpoint": endpoint, "source": "online"}
    fetch = fetch_json if callable(fetch_json) else None
    # Таймаут применяется к стандартному транспорту; инъектированный fetch_json
    # принимает только url (образец app/module_watch.py).
    try:
        if fetch is not None:
            data = fetch(endpoint)
        else:
            data = default_fetch_json(endpoint, timeout_s=timeout_s)
    except CGFetchError as exc:
        return {"status": "error", "goals": None, "error": str(exc),
                "endpoint": endpoint, "source": "online"}
    except Exception as exc:  # мок/транспорт может бросить что угодно
        return {"status": "error", "goals": None,
                "error": "сбой транспорта: %s" % exc,
                "endpoint": endpoint, "source": "online"}
    if not isinstance(data, dict) or "activeInitiatives" not in data:
        return {"status": "error", "goals": None,
                "error": ("неожиданный формат ответа эндпоинта "
                          "(нет ключа activeInitiatives)"),
                "endpoint": endpoint, "source": "online"}
    items = data.get("activeInitiatives")
    if not isinstance(items, list):
        return {"status": "error", "goals": None,
                "error": "activeInitiatives не является списком",
                "endpoint": endpoint, "source": "online"}
    return {"status": "ok", "goals": [_normalize_online_item(it) for it in items],
            "error": None, "endpoint": endpoint, "source": "online"}


# --- Журнал (офлайн) -------------------------------------------------------------


def _iter_cg_events(path):
    """Построчно отдаёт распарсенные JSON-события CommunityGoal*. Битые строки
    (в т.ч. недописанная последняя) молча пропускаются."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"event"' not in line or _CG_EVENT_MARKER not in line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict):
                    yield ev
    except OSError:
        return


def _journal_goal_from_entry(entry):
    """Элемент CurrentGoals события CommunityGoal -> единый словарь CG."""
    def _num(key):
        value = entry.get(key)
        return value if isinstance(value, (int, float)) and not isinstance(
            value, bool) else None

    top_tier = entry.get("TopTier")
    top_name = top_bonus = None
    if isinstance(top_tier, dict):
        top_name = top_tier.get("Name") if isinstance(
            top_tier.get("Name"), str) else None
        top_bonus = top_tier.get("Bonus")
    goal = {
        "name": entry.get("Title") if isinstance(entry.get("Title"), str)
        else None,
        "cg_id": entry.get("CGID") if isinstance(entry.get("CGID"), int)
        else None,
        "faction": None,  # журнал CG-событий фракцию не содержит — НЕ выдумываем
        "system": entry.get("SystemName") if isinstance(
            entry.get("SystemName"), str) else None,
        "station": entry.get("MarketName") if isinstance(
            entry.get("MarketName"), str) else None,
        "goal_type": None,  # тип CG (exploit/trade/...) в журнале отсутствует
        "deadline": entry.get("Expiry") if isinstance(entry.get("Expiry"), str)
        else None,
        "reward": None,  # награда из снимка недоступна; см. reward_total (события)
        "is_complete": entry.get("IsComplete") if isinstance(
            entry.get("IsComplete"), bool) else None,
        "current_total": _num("CurrentTotal"),
        "player_contribution": _num("PlayerContribution"),
        "num_contributors": _num("NumContributors"),
        "player_percentile_band": _num("PlayerPercentileBand"),
        "top_tier_name": top_name,
        "top_tier_bonus": top_bonus,
        "top_rank_size": _num("TopRankSize"),
        "player_in_top_rank": entry.get("PlayerInTopRank") if isinstance(
            entry.get("PlayerInTopRank"), bool) else None,
        "tier_reached": entry.get("TierReached") if isinstance(
            entry.get("TierReached"), str) else None,
        "bonus": _num("Bonus"),
        "source": "journal",
        "joined": None,
        "opted_out": None,
        "reward_total": None,
        "timestamp": None,
    }
    return goal


def goals_from_journal(journal_dir=None):
    """Статус CG из последнего журнала (офлайн, сеть не трогается никогда).

    Берётся ПОСЛЕДНЕЕ событие `CommunityGoal` (снимок подписанных CG) плюс
    события Join/Discard/Reward по CGID. Возвращает: available,
    unavailable_reason, source_file_name, timestamp, goals (None при
    available=False — НЕ пустой список), warnings.
    """
    result = {
        "available": False,
        "unavailable_reason": None,
        "source_file_name": None,
        "timestamp": None,
        "goals": None,
        "warnings": [],
        "source": "journal",
    }
    path = newest_journal_path(journal_dir)
    if path is None:
        result["unavailable_reason"] = (
            "журнал не найден в указанной папке (Journal.2*.log)")
        return result
    result["source_file_name"] = path.name

    last_snapshot = None
    join_ids = set()
    discard_ids = set()
    reward_totals = {}
    for ev in _iter_cg_events(path):
        name = ev.get("event")
        if name == "CommunityGoal":
            last_snapshot = ev
        elif name == "CommunityGoalJoin":
            cid = ev.get("CGID")
            if isinstance(cid, int):
                join_ids.add(cid)
        elif name == "CommunityGoalDiscard":
            cid = ev.get("CGID")
            if isinstance(cid, int):
                discard_ids.add(cid)
        elif name == "CommunityGoalReward":
            cid = ev.get("CGID")
            reward = ev.get("Reward")
            if isinstance(cid, int) and isinstance(reward, (int, float)) \
                    and not isinstance(reward, bool):
                reward_totals[cid] = reward_totals.get(cid, 0) + reward

    if last_snapshot is None:
        result["unavailable_reason"] = (
            "события CommunityGoal в доступном журнале не найдены")
        # События Join/Reward могут встречаться и без снимка — не теряем их.
        actions = []
        for cid in sorted(join_ids | set(discard_ids) | set(reward_totals)):
            actions.append({
                "cg_id": cid,
                "joined": cid in join_ids,
                "opted_out": cid in discard_ids,
                "reward_total": reward_totals.get(cid),
                "name": None, "system": None,
            })
        if actions:
            result["warnings"].append(
                "событий CommunityGoal (снимок) нет, но есть действия игрока "
                "по CG (Join/Discard/Reward) — см. goal_actions")
        result["goal_actions"] = actions
        return result

    result["timestamp"] = last_snapshot.get("timestamp")
    goals = []
    entries = last_snapshot.get("CurrentGoals")
    if not isinstance(entries, list):
        result["warnings"].append(
            "в событии CommunityGoal отсутствует массив CurrentGoals")
    else:
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            goal = _journal_goal_from_entry(entry)
            goal["timestamp"] = last_snapshot.get("timestamp")
            cid = goal["cg_id"]
            if cid is not None:
                goal["joined"] = True if cid in join_ids else None
                goal["opted_out"] = True if cid in discard_ids else None
                goal["reward_total"] = reward_totals.get(cid)
            goals.append(goal)
    if not goals and not entries:
        result["warnings"].append(
            "CurrentGoals пуст — подписанных CG у игрока на момент снимка нет")
    result["goals"] = goals
    result["available"] = True
    return result


# --- Объединённая сводка для UI-хука (F4) ----------------------------------------


def _merge_goals(journal_goals, online_goals):
    """Слияние списков по cg_id (если есть у обоих); без id — обе записи."""
    merged = []
    online_by_id = {}
    for goal in online_goals or []:
        cid = goal.get("cg_id")
        if cid is not None:
            online_by_id.setdefault(cid, goal)
    for goal in journal_goals or []:
        cid = goal.get("cg_id")
        online = online_by_id.pop(cid, None) if cid is not None else None
        if online is None:
            merged.append(dict(goal))
            continue
        combined = dict(online)
        for key in ("current_total", "player_contribution", "num_contributors",
                    "is_complete", "top_tier_name", "tier_reached", "bonus",
                    "joined", "opted_out", "reward_total", "timestamp"):
            if key in goal:
                combined[key] = goal[key]
        combined["source"] = "journal+online"
        merged.append(combined)
    for goal in (online_goals or []):
        cid = goal.get("cg_id")
        if cid is None or cid in online_by_id:
            merged.append(dict(goal))
    return merged


def get_goal_summary(*, online=False, offline=False, journal_dir=None,
                     fetch_json=None, timeout_s=DEFAULT_TIMEOUT_S,
                     endpoint=DEFAULT_ENDPOINT):
    """Сводка для UI-хука F4: «что сейчас в CG и стоит ли участвовать».

    - offline=True — ЖЕЛЕЗНЫЙ гейт: онлайн-секция skipped_offline без сетевых
      вызовов; журнал (локальные файлы) при этом читается как обычно;
    - online=False — сетевых вызовов НЕТ (секция online: status
      "not_requested");
    - online=True и offline=False — fetch_goals_online (инъекция fetch_json
      для тестов).
    Возвращает: status ("ok"/"partial"/"error"/"skipped_offline"), goals —
    объединённый список (name, faction, system, station, goal_type, deadline,
    reward, прогресс-поля; неизвестное — None, НЕ 0), journal — секция журнала,
    online — секция онлайна, warnings.
    """
    journal = goals_from_journal(journal_dir)
    if offline:
        online_section = {"status": "skipped_offline", "goals": None,
                          "error": None, "endpoint": endpoint,
                          "source": "online"}
    elif online:
        online_section = fetch_goals_online(
            fetch_json=fetch_json, timeout_s=timeout_s, endpoint=endpoint)
    else:
        online_section = {"status": "not_requested", "goals": None,
                          "error": None, "endpoint": endpoint,
                          "source": "online"}

    warnings = list(journal.get("warnings") or [])
    if online_section["status"] == "error":
        warnings.append("онлайн-эндпоинт CG недоступен: %s"
                        % online_section.get("error"))

    journal_goals = journal.get("goals") or []
    online_goals = online_section.get("goals") or []
    merged = _merge_goals(journal_goals, online_goals)
    merged.sort(key=lambda g: (g.get("deadline") is None,
                               g.get("deadline") or "",
                               g.get("name") or ""))

    journal_ok = bool(journal.get("available"))
    online_status = online_section["status"]
    online_ok = online_status == "ok"
    online_failed = online_status == "error"
    if offline:
        status = "skipped_offline"
    elif online_failed:
        status = "partial" if journal_ok else "error"
    elif journal_ok or online_ok:
        status = "ok"
    else:
        # Данные ни из одного источника не получены: журнал недоступен (норма —
        # игра не запускалась) и онлайн не запрашивался/не подтверждён.
        status = "partial"
        if not journal_ok:
            warnings.append("журнал недоступен: %s"
                            % journal.get("unavailable_reason"))
    return {
        "status": status,
        "goals": merged,
        "journal": journal,
        "online": online_section,
        "warnings": warnings,
    }