"""app/age_scale.py — единый язык возраста данных (06B волна 2A, пункт 4).

Зачем: в приложении несколько источников времени (время рынка станции price_ts,
время скачивания, время синка региона, fast-TTL кэш). Метки возраста должны говорить одним и
тем же языком на всех поверхностях и показывать, ЧТО именно за время
отображает данная шкала возраста.

Пороги (единый источник — trade_engine.FRESH_LIMIT_H/STALE_LIMIT_H, значения
6 ч / 24 ч, уже живут в AGE_COLORS/FRESH_LIMIT_H приложения):
  fresh  < 6 ч            — «свежие»
  aged   6–24 ч (вкл. 6)  — «возможно устарело»
  stale  > 24 ч           — «устарело»
  unknown — метка отсутствует или не парсится — «возраст неизвестен»

Формулировки слов совпадают с AGE_LABELS приложения (window.py) — единый язык.
Возраст считается через equipment_engine.age_hours_from_iso (образец порогов,
модуль НЕ менялся), текст возраста — equipment_engine.format_age_ru.

Модуль чистый: без Qt, без сети, без записи; только арифметика над ISO-метками.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from app.equipment_engine import age_hours_from_iso, format_age_ru
from app.trade_engine import FRESH_LIMIT_H, STALE_LIMIT_H

# Источник времени для метки возраста.
SOURCE_MARKET_PRICE = "market_price"   # время рынка станции (price_ts)
SOURCE_DOWNLOAD = "download"           # время скачивания данных
SOURCE_REGION_SYNC = "region_sync"     # время синка региона (region-кэш)
SOURCE_FAST_TTL = "fast_ttl"           # fast-TTL кэш (fast_economy.ts)
SOURCE_DUMP_DATE = "dump_date"         # снимок цен Spansh в локальной БД
# План 06 K-C (предложение UXO-5 r2, имя финально): время ДАННЫХ оффера
# экономики (econ_data_date TradeOffer) — оверлей B3/B7. Маппинг
# «region:*» -> market_price ЗАПРЕЩЁН (у станции data_date !=
# market_update_time — P3 вердикта 05), поэтому у оффера свой kind.
SOURCE_OFFER_DATA_DATE = "offer_data_date"

SOURCE_KINDS = (SOURCE_MARKET_PRICE, SOURCE_DOWNLOAD,
                SOURCE_REGION_SYNC, SOURCE_FAST_TTL, SOURCE_DUMP_DATE,
                SOURCE_OFFER_DATA_DATE)

# «Что за время показано» — формулировки для тултипов у меток возраста.
SOURCE_TIME_DESC = {
    SOURCE_MARKET_PRICE: "время рынка станции (price_ts / market_update_time)",
    SOURCE_DOWNLOAD: "время скачивания данных",
    SOURCE_REGION_SYNC: "время синхронизации региона (кэш region-данных)",
    SOURCE_FAST_TTL: "время fast-TTL кэша (быстрая проверка экономики)",
    SOURCE_DUMP_DATE: "время снимка данных Spansh (когда Spansh выгрузил цены)",
    SOURCE_OFFER_DATA_DATE: "время данных оффера экономики (econ_data_date)",
}

# Флаги и подписи — те же слова, что AGE_LABELS приложения.
FLAG_FRESH = "fresh"
FLAG_AGED = "aged"
FLAG_STALE = "stale"
FLAG_UNKNOWN = "unknown"
AGE_LABELS = {
    FLAG_FRESH: "свежие",
    FLAG_AGED: "возможно устарело",
    FLAG_STALE: "устарело",
    FLAG_UNKNOWN: "возраст неизвестен",
}


@dataclass(frozen=True)
class AgeLabel:
    """Результат age_label: флаг/подпись возраста + тултип «что за время»."""
    source_kind: str          # один из SOURCE_KINDS
    flag: str                 # fresh | aged | stale | unknown
    label: str                # «свежие» / «возможно устарело» / «устарело» / ...
    age_hours: float | None   # возраст в часах; None — дата нет/не разобрана
    tooltip: str              # «что за время показано» + возраст


def _check_source_kind(source_kind: str) -> str:
    if source_kind not in SOURCE_TIME_DESC:
        raise ValueError("неизвестный source_kind %r (ожидаются: %s)"
                         % (source_kind, ", ".join(SOURCE_KINDS)))
    return source_kind


def age_tooltip(source_kind: str) -> str:
    """Тултип «что за время показано» для источника (без возраста)."""
    _check_source_kind(source_kind)
    return "Показано время: %s." % SOURCE_TIME_DESC[source_kind]


def age_flag(hours: float | None) -> str:
    """Флаг возраста по порогам 6/24 ч (единый язык с trade_engine):
    None → 'unknown'; < 6 ч → 'fresh'; 6–24 ч → 'aged'; > 24 ч → 'stale'."""
    if hours is None:
        return FLAG_UNKNOWN
    if hours < FRESH_LIMIT_H:
        return FLAG_FRESH
    if hours <= STALE_LIMIT_H:
        return FLAG_AGED
    return FLAG_STALE


def age_label(source_kind: str, ts, now=None) -> AgeLabel:
    """Метка возраста для метки времени `ts` (ISO-строка) источника
    `source_kind`. None/битая метка -> флаг 'unknown' (честно, без выдумки).

    now — момент отсчёта (aware datetime); по умолчанию текущее время.
    Возвращает AgeLabel(flag, label, age_hours, tooltip) — тултип содержит
    формулировку «что за время показано» для данного источника и возраст."""
    _check_source_kind(source_kind)
    hours = age_hours_from_iso(ts, now)
    flag = age_flag(hours)
    label = AGE_LABELS[flag]
    desc = SOURCE_TIME_DESC[source_kind]
    if hours is None:
        tooltip = ("Показано время: %s. Метка времени отсутствует или не "
                   "разобрана — возраст неизвестен." % desc)
    else:
        tooltip = ("Показано время: %s. Возраст: %s назад."
                   % (desc, format_age_ru(hours)))
    return AgeLabel(source_kind=source_kind, flag=flag, label=label,
                    age_hours=hours, tooltip=tooltip)


def age_text(source_kind: str, ts, now=None) -> str:
    """Короткий текст метки для строки/ячейки: '<подпись>, <возраст>' или
    '<подпись>' при неизвестном возрасте (единый язык с age_flag_label
    приложения)."""
    a = age_label(source_kind, ts, now)
    if a.age_hours is None:
        return a.label
    return "%s, %s" % (a.label, format_age_ru(a.age_hours))


# ---------------------------------------------------------------- формат
# Канон человеческой даты данных — ЗДЕСЬ (план 06 N-4: канон возраста —
# единый источник; window.py ре-экспортирует fmt_data_date отсюда,
# поведение без изменений). Зависимости _parse/_fmt_hours — локальные
# копии конвенций window.py (_parse_iso: naive -> UTC, CR-10; fmt_hours:
# лексика «N ч назад»); модуль остаётся чистым (без Qt/сети/записи).
def _parse_iso_utc(ts):
    """ISO-метка -> aware datetime (UTC); None/битая -> None."""
    if not ts or not isinstance(ts, str):
        return None
    try:
        dt = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _fmt_hours(h: float | None) -> str:
    """'15,3 ч назад' / '<1 ч назад'; None -> '—' (лексика window.fmt_hours —
    перенесена вместе с fmt_data_date, план 06 N-4)."""
    if h is None:
        return "—"
    if h < 1.0:
        return "<1 ч назад"
    if h < 48.0:
        return "%.1f ч назад" % h
    return "%.1f дн назад" % (h / 24.0)


def fmt_data_date(iso: str | None) -> str:
    """Человеческая дата данных (D11/U4): '26.12.2026 21:41 UTC (2.1 ч назад)'.
    Сырой ISO с T/Z в пользовательском тексте не показывается."""
    dt = _parse_iso_utc(iso)
    if dt is None:
        return "нет данных" if not iso else str(iso)
    age_h = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 3600.0)
    return "%s (%s)" % (dt.strftime("%d.%m.%Y %H:%M UTC"), _fmt_hours(age_h))