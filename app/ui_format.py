"""app/ui_format.py — ЕДИНЫЙ форматтер чисел пользовательского интерфейса
(DEF-011, волна W1-D; вердикт 04 §3 DEF-011, §5 п.5).

Канон (консенсус 5/5; контракт M5-UXV-005: decimal_sep='comma',
thousands_sep='space'):
  - дробная часть — ЗАПЯТАЯ («12,5»);
  - тысячи — ПРОБЕЛ («1 234 567»);
  - точность определяется контекстом вызова и ЗДЕСЬ НЕ унифицируется
    (менять только разделитель): fmt_dec/fmt_pct — фиксированная точность
    («%.*f», дефолт 1 знак — таблицы); fmt_sig — значащие цифры без
    хвостовых нулей («%g» — оверлей); fmt_cr — целые кредиты с округлением.

Все пользовательские числа проходят через этот модуль (инвариант
ui_numbers_single_formatter): обёртки app/overlay_window.py
(_fmt_t/_fmt_pct/_fmt_cr) — тонкие над fmt_sig/fmt_cr; точки app/window.py
(таблицы, детали, возраст) и fit_export.format_cr подключаются волной W4
к fmt_dec/fmt_cr. Существующие имена-обёртки сохраняются.
"""
from __future__ import annotations

DEC_SEP = ","
THOUS_SEP = " "
DASH = "—"


def _comma(text: str) -> str:
    """Точка разделителя -> каноническая запятая."""
    return text.replace(".", DEC_SEP)


def fmt_dec(value, ndigits: int = 1, dash: str = DASH) -> str:
    """Фиксированная точность: None -> dash, иначе «%.*f» с запятой
    (12.5 -> «12,5»; 160.0 -> «160,0» — дефолт ndigits=1)."""
    if value is None:
        return dash
    return _comma("%.*f" % (ndigits, value))


def fmt_sig(value, dash: str = DASH) -> str:
    """Значащие цифры без хвостовых нулей (точность «%g» оверлея):
    None -> dash; 160.0 -> «160», 12.5 -> «12,5»."""
    if value is None:
        return dash
    return _comma("%g" % value)


def fmt_cr(value, dash: str = DASH) -> str:
    """Кредиты: целое с округлением, тысячи пробелом (250000 -> «250 000»);
    None -> dash. Единая реализация семейства (window._fmt_cr,
    overlay._fmt_cr, fit_export.format_cr — волна W4)."""
    if value is None:
        return dash
    return format(int(round(value)), ",d").replace(",", THOUS_SEP)


fmt_pct = fmt_dec