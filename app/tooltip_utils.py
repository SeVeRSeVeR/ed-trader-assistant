"""Нормализация тултипов (этап 08, UXP-7, волна 1).

Binding-спецификация: instructions/2026-12-29/reports/08-ux-current-consensus.md §2/§3.1.

Правила normalize_tooltip:
  - неразрывные токены длиннее 40 симв. разбиваются U+200B (ZWSP) после
    разделителей ``/``, ``\\``, ``-``; если кусок между разделителями всё ещё
    длиннее 40 симв. — жёсткая разбивка через 40 симв. (страховка: все
    неделимые куски ≤ 40 симв., Qt рвёт тултип по ZWSP без потери символов);
  - строки длиннее 85 симв. переносятся по границам слов (вставка перевода
    строки); точки переноса — пробел или уже вставленный ZWSP; обрезка
    ЗАПРЕЩЕНА;
  - тултип с явной \n-структурой, где каждая строка ≤ 85 симв., и короткие
    подсказки (≤ 85 симв. без длинных токенов) возвращаются текстуально
    идентично;
  - идемпотентность: normalize(normalize(t)) == normalize(t);
  - символы и числа НЕ теряются: снятие ZWSP и добавленных переносов
    восстанавливает исходный текст;
  - пустой/None-вход → пустой выход (тултип никогда не становится «непустым
    наоборот»: гарантия для test_area_position_help.py:256).

Модуль не зависит от Qt (обёртки set_item_tooltip/set_widget_tooltip —
duck-typed вызовы setToolTip, как в §3.1 вердикта).
"""
from __future__ import annotations

import re

ZWSP = "\u200b"
MAX_LINE = 85
MAX_TOKEN = 40
_BREAK_AFTER = ("/", "\\", "-")
_SPLIT_RE = re.compile(r"([\s\u200b]+)")


def _split_long_token(segment: str) -> str:
    """Разбивает токен > 40 симв.: ZWSP после ``/``, ``\\``, ``-`` + жёсткая
    разбивка кусков > 40 симв. через каждые 40 симв. Пустые куски (хвостовой
    разделитель) не получают ZWSP."""
    pieces: list[str] = []
    buf: list[str] = []
    for ch in segment:
        buf.append(ch)
        if ch in _BREAK_AFTER:
            pieces.append("".join(buf))
            buf = []
    if buf:
        pieces.append("".join(buf))
    final: list[str] = []
    for piece in pieces:
        while len(piece) > MAX_TOKEN:
            final.append(piece[:MAX_TOKEN])
            piece = piece[MAX_TOKEN:]
        if piece:
            final.append(piece)
    return ZWSP.join(final)


def _wrap_line(line: str) -> str:
    """Гребо-перенос строки > 85 симв. по границам слов (пробел или ZWSP).
    Обрезки нет: все символы остаются, перенос — вставка перевода строки."""
    if len(line) <= MAX_LINE:
        return line
    cut = None
    for i in range(MAX_LINE, 0, -1):
        # линия[i-1] — символ на позиции i-1; перенос ставим ПОСЛЕ него,
        # так prefix = line[:i] длиной ≤ 85, а пробел/ZWSP сохраняется
        # (обратимость: снятие переноса восстанавливает исходную строку).
        if line[i - 1] in (" ", ZWSP):
            cut = i
            break
    if cut is None:
        # Недостижимо после ZWSP-разбивки (куски ≤ 40), но как страховка:
        return line[:MAX_LINE] + "\n" + _wrap_line(line[MAX_LINE:])
    return line[:cut] + "\n" + _wrap_line(line[cut:])


def normalize_tooltip(text: str) -> str:
    """Нормализация тултипа по стандарту §2 вердикта 08 (см. докстринг модуля)."""
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    if not text:
        return ""

    # Контур 1: ZWSP в длинных неразрывных токенах.
    parts = _SPLIT_RE.split(text)
    rebuilt = []
    for idx, part in enumerate(parts):
        if idx % 2 == 0 and len(part) > MAX_TOKEN:
            rebuilt.append(_split_long_token(part))
        else:
            rebuilt.append(part)
    result = "".join(rebuilt)

    # Контур 2: перенос строк > 85 симв. (существующая \n-структура с короткими
    # строками сохраняется как есть — длинные строки переносаются по словам).
    lines = [_wrap_line(line) for line in result.split("\n")]
    return "\n".join(lines)


def set_item_tooltip(item, text: str) -> None:
    """Обёртка §3.1: item.setToolTip(normalize_tooltip(text))."""
    item.setToolTip(normalize_tooltip(text))


def set_widget_tooltip(widget, text: str) -> None:
    """Обёртка §3.1: widget.setToolTip(normalize_tooltip(text))."""
    widget.setToolTip(normalize_tooltip(text))