"""Модуль риска (EXEC-P2, major batch 2026-12-29): шкала уровня закона
системы и заметки для деталей маршрута/контракта.

ЧИСТЫЙ Python, БЕЗ Qt и БЕЗ сети (образец: app/age_scale.py, app/i18n.py).
Контракт для планировщика сессии (P1) и для UI-слоя окна — анализ
major-p2-analysis §5(г):

- ``normalize_security(raw)`` — токен данных -> ординальная категория
  ('high'/'medium'/'low'/'criminal'/'unpoliced'); неизвестный токен -> None
  («н/д» — полноценное состояние, не выдуманный класс);
- ``SECURITY_ORDER`` — ординальная шкала категорий (0 = самый низкий закон);
- ``meets_threshold(category, min_level)`` — порог фильтра «Уровень закона»;
  система БЕЗ данных (None) допускается ВСЕГДА (решение ГЧ 2026-12-29:
  исключение unknown-систем обнулило бы выдачу — 324 из 325 систем в ed.db
  security не имеют);
- ``security_token(category)`` / ``security_pair_label(buy, sell)`` —
  текстовые значения ячейки колонки «Риск» (EN-токены игры в RU-интерфейсе —
  паттерн проекта);
- ``risk_label(category)`` — RU-пояснение категории для блока «Риск и закон»
  в деталях (только из подтверждённых источников, выдуманных переводов нет);
- ``station_state_notes(station_state, faction_states)`` — событийные заметки
  для деталей (состояние станции/фракций — НЕ шкала);
- ``SECURITY_FILTER_OPTIONS`` — единый список пунктов комбо «Уровень закона».

Источники фактов (правило «ничего не выдумывать»):
- Наблюдено в ed.db (замеры 2026-12-29, major-p2-analysis §1):
  econ_systems.security = 'High' (Sol, дамп Spansh; у 324 из 325 систем NULL);
  econ_markets.station_state = 'UnderRepairs'/'None'/NULL;
  econ_factions.state = 'None' (6 строк, только Sol).
- knowledge/game_mechanics.md:181 [консенсус]: «Anarchy Government ->
  Criminal Government; Anarchy Security Level для uninhabited -> Un-Policed;
  security-уровни расширены состояниями Criminal (Low/Medium/High Criminal)».
- Официальные заметки 4.5.0.0 (elitedangerous.com/news/updates/4-5-0-0,
  обращение 2026-12-29): обитые Anarchy-системы реклассифицированы в
  Criminal; «higher-security systems posing a greater threat to would-be
  smugglers» (риск для контрабандистов растёт с уровнем закона системы).
- Полный официальный enum security-токенов НЕ подтверждён (GAPS ED-39(а)):
  нормализация tolerant — неизвестный токен -> None («н/д»). Числовая шкала
  EDSM 0–10 — [не проверено], НЕ хардкодится: в ed.db хранится строка
  Spansh-формата.
"""
from __future__ import annotations

# «н/д» — ЕДИНАЯ метка отсутствующих данных (решение ГЧ 2026-12-29 п.4:
# unknown -> «н/д», не выдумывать значение).
UNKNOWN_LABEL = "н/д"

# Ординальная шкала уровней закона (major-p2-analysis §4.1). 0 = самый
# низкий закон (максимальное внимание к контрабанде со стороны патрулей НЕ
# утверждается — см. оговорку _SMUGGLER_NOTE; шкала отражает уровень закона,
# а не «безопасность маршрута»).
SECURITY_ORDER: dict = {
    "criminal": 0,
    "unpoliced": 0,
    "low": 1,
    "medium": 2,
    "high": 3,
}

# EN-токены для ячеек/пояснений (паттерн проекта: EN-токен в RU-пояснении,
# выдуманные переводы game-механик запрещены — решение ГЧ п.4). 'criminal'
# показывается токеном Criminal: обитые anarchy-системы реклассифицированы
# в criminal (официальные заметки 4.5.0.0); исторический токен 'Anarchy'
# маппится в ту же категорию.
SECURITY_TOKENS: dict = {
    "high": "High",
    "medium": "Medium",
    "low": "Low",
    "criminal": "Criminal",
    "unpoliced": "Un-Policed",
}

# Пороги фильтра «Уровень закона» (data-значения комбо на вкладке поиска):
# минимальный ДОПУСТИМЫЙ ранг категории. «criminal» отсекает категории
# ранга 0 (criminal/unpoliced); «low» и «medium» функционально эквивалентны
# (между рангами 1 и 2 промежуточных категорий нет — обе оставляют medium
# и выше); «high» оставляет только High. Неизвестный токен порога ->
# фильтр выключен (tolerant, как и неизвестный токен данных).
_THRESHOLD_MIN_RANK: dict = {
    "criminal": 1,
    "low": 2,
    "medium": 2,
    "high": 3,
}

# Пункты комбо «Уровень закона» (единый источник для UI и тестов):
# (подпись, data-значение). Дефолт — «Не важно» (фильтр выключен, выдача
# не меняется; решение ГЧ п.2).
SECURITY_FILTER_OPTIONS: tuple = (
    ("Не важно", ""),
    ("Исключать Anarchy/Criminal", "criminal"),
    ("Исключать Low и ниже", "low"),
    ("Только Medium и выше", "medium"),
    ("Только High", "high"),
)

# Мысль из официальных заметок 4.5.0.0 (дословный перевод цитаты; для всех
# известных категорий — НЕ обещание безопасности low-законных систем).
_SMUGGLER_NOTE = (
    "Для контрабандистов: офиц. заметки 4.5.0.0 — риск растёт вместе "
    "с уровнем закона системы (higher-security systems posing a greater "
    "threat to would-be smugglers).")

# Заметки для неизвестной категории (единый текст).
_UNKNOWN_NOTE = (
    "уровень закона — %s (не синхронизирован): источник данных уровень "
    "закона этой системы не несёт." % UNKNOWN_LABEL)


def normalize_security(raw) -> str | None:
    """Токен уровня закона -> категория ординальной шкалы.

    Наблюдённые/консенсусные токены: 'High', 'Medium', 'Low', 'Anarchy',
    'Criminal' и варианты 'Low/Medium/High Criminal' (game_mechanics.md:181),
    'Un-Policed' (uninhabited). Нормализация tolerant: lower()/strip(),
    дефисы/подчёркивания/пробелы сворачиваются; префиксный разбор
    ('High Security' — формат тест-данных проекта) допустим.
    Неизвестный токен / None / пусто -> None («н/д») — НЕ выдуманный класс
    (GAPS ED-39(а): полный enum не подтверждён).
    """
    if raw is None:
        return None
    t = str(raw).strip().lower()
    if not t:
        return None
    compact = t.replace("-", "").replace("_", "").replace(" ", "")
    # Варианты Criminal — ПЕРЕД разбором префиксов low/medium/high
    # ('low criminal' и т.п. — это criminal, а не low; game_mechanics.md:181).
    if "criminal" in compact:
        return "criminal"
    if "anarchy" in compact:
        # L&D: обитые anarchy-системы реклассифицированы в criminal
        # (официальные заметки 4.5.0.0; knowledge/game_mechanics.md:181).
        return "criminal"
    if compact.startswith("unpoliced"):
        return "unpoliced"
    for cat in ("high", "medium", "low"):
        if compact == cat or compact.startswith(cat):
            return cat
    return None


def security_token(category: str | None) -> str:
    """EN-токен категории для ячейки/пояснения; None -> «н/д»."""
    if category is None:
        return UNKNOWN_LABEL
    return SECURITY_TOKENS.get(category, UNKNOWN_LABEL)


def security_pair_label(buy_category, sell_category) -> str:
    """Значение ячейки «Риск» для пары систем (покупка -> продажа).

    Правило (major-p2-analysis §4.3): обе системы известны и уровень равен —
    один токен; уровни разные — «ТокенПокупки/ТокенПродажи» (порядок
    покупка -> продажа); ХОТЯ БЫ одна система неизвестна — «н/д» («н/д» НЕ
    смешивается с известным риском).
    """
    if buy_category is None or sell_category is None:
        return UNKNOWN_LABEL
    tb = security_token(buy_category)
    ts = security_token(sell_category)
    return tb if tb == ts else "%s/%s" % (tb, ts)


def meets_threshold(category, min_level) -> bool:
    """Допускает ли система с данной категорией активный фильтр.

    - category is None («н/д», данных о законе нет) -> ВСЕГДА True:
      системы без данных НЕ исключаются (решение ГЧ 2026-12-29 п.1 —
      иначе выдача обнулилась бы: 324 из 325 систем ed.db без security);
    - min_level пуст/None/неизвестен -> True (фильтр «Не важно» выключен);
    - иначе — ранг категории >= минимального ранга порога (_THRESHOLD_MIN_RANK).
    """
    if category is None:
        return True
    if min_level is None:
        return True
    key = str(min_level).strip().lower()
    if not key:
        return True
    floor = _THRESHOLD_MIN_RANK.get(key)
    if floor is None:
        # Неизвестный токен порога (битые настройки) — фильтр выключен,
        # tolerant (не ронять выдачу).
        return True
    rank = SECURITY_ORDER.get(category)
    if rank is None:
        return True
    return rank >= floor


def risk_label(category: str | None) -> str:
    """RU-пояснение категории для блока «Риск и закон» в деталях.

    Только подтверждённые источники (game_mechanics.md:181 [консенсус],
    офиц. заметки 4.5.0.0); EN-токены в RU-пояснении — паттерн проекта,
    выдуманные переводы game-механик запрещены (решение ГЧ п.4).
    """
    if category is None:
        return _UNKNOWN_NOTE
    if category == "criminal":
        return ("уровень закона: Criminal. Обитые системы Anarchy "
                "реклассифицированы в Criminal (офиц. заметки 4.5.0.0). "
                + _SMUGGLER_NOTE)
    if category == "unpoliced":
        return ("уровень закона: Un-Policed — уровень закона для "
                "необитаемых систем (консенсусная заметка проекта). "
                + _SMUGGLER_NOTE)
    token = SECURITY_TOKENS.get(category)
    if token is None:
        return _UNKNOWN_NOTE
    return "уровень закона: %s. %s" % (token, _SMUGGLER_NOTE)


def station_state_notes(station_state, faction_states) -> list:
    """Событийные заметки для деталей маршрута/контракта (НЕ шкала).

    - station_state: токен состояния станции; 'None'/NULL/пусто -> без
      заметки; иное значение -> «Состояние станции: <токен>» (токен как
      есть, EN — полный enum состояний станции не подтверждён, GAPS
      ED-39(в); наблюдено 'UnderRepairs'). Влияние на торговлю НЕ
      утверждается (механика под вопросом).
    - faction_states: итерируемая последовательность пар (имя, состояние) —
      для каждой пары, у которой состояние не 'None'/NULL/пусто, заметка
      «Активное состояние фракции <имя>: <токен>» (в ed.db сейчас все
      state='None' — код на будущее; GAPS ED-39(г)).
    Детерминированно: порядок заметок = порядок входных данных.
    """
    out: list = []
    if station_state is not None:
        t = str(station_state).strip()
        if t and t.lower() != "none":
            out.append("Состояние станции: %s" % t)
    for pair in (faction_states or []):
        try:
            name, state = pair
        except (TypeError, ValueError):
            continue
        if state is None:
            continue
        t = str(state).strip()
        if t and t.lower() != "none":
            out.append("Активное состояние фракции %s: %s" % (name, t))
    return out