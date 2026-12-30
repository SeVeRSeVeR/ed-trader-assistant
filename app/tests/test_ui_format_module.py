"""Тесты app/ui_format.py (DEF-011, волна W1-D): единый форматтер чисел
пользовательского интерфейса. Канон — консенсус 5/5 (вердикт 04 §3 DEF-011,
§5 п.5; контракт M5-UXV-005: decimal_sep='comma', thousands_sep='space'):
дробная часть — ЗАПЯТАЯ («12,5»), тысячи — ПРОБЕЛ («1 234 567»).

Юнит-ассерты: fmt_dec/fmt_cr/fmt_pct — запятая, тысячи пробелом, None -> dash,
точность контекста сохранена (фикс. десятичные %.*f — таблицы; значащие цифры
%g без хвостовых нулей — fmt_sig оверлея; целые кредиты — fmt_cr).
Меняется ТОЛЬКО разделитель; точность каждого контекста сохраняется.

КРАСНЫЙ (до правки W1-D): app/ui_format.py отсутствует -> AssertionError
из _mod() (падение на УТВЕРЖДЕНИИ, не на импорте — правило вердикта 04 §10 п.5).
ЗЕЛЁНЫЙ: после создания app/ui_format.py.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_ui_format_module.py
или `python -m pytest app/tests/test_ui_format_module.py -q`.
Сеть не используется; модуль чистый (без Qt и данных игрока)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_IMPORT_ERR = None
try:
    from app import ui_format
except ImportError as _exc:      # DEF-011 красный: модуль до правки W1-D
    ui_format = None
    _IMPORT_ERR = _exc


def _mod():
    assert ui_format is not None, (
        "DEF-011 красный: app/ui_format.py отсутствует — единый модуль "
        "форматтера (запятая + пробел) создаётся в волне W1-D; "
        "ошибка импорта: %r" % (_IMPORT_ERR,))
    return ui_format


def test_module_exists():
    _mod()


def test_fmt_dec_comma_separator():
    m = _mod()
    assert m.fmt_dec(12.5) == "12,5"
    assert m.fmt_dec(1234.567) == "1234,6"
    assert m.fmt_dec(-3.14159) == "-3,1"
    assert m.fmt_dec(0.0) == "0,0"
    assert m.fmt_dec(7) == "7,0"
    assert "." not in m.fmt_dec(1234567.891)


def test_fmt_dec_precision_contexts():
    m = _mod()
    # точность контекста сохранена: дефолт — 1 знак (таблицы window.py %.1f)
    assert m.fmt_dec(160.0) == "160,0"
    assert m.fmt_dec(33.333) == "33,3"     # кейс колонки маржи (карта W4)
    assert m.fmt_dec(1 / 3) == "0,3"
    assert m.fmt_dec(12.25, ndigits=2) == "12,25"
    assert m.fmt_dec(0.25, ndigits=2) == "0,25"
    assert m.fmt_dec(12.6, ndigits=0) == "13"
    assert m.fmt_dec(12.4, ndigits=0) == "12"


def test_fmt_cr_thousands_space():
    m = _mod()
    assert m.fmt_cr(250000) == "250 000"
    assert m.fmt_cr(1500000) == "1 500 000"
    assert m.fmt_cr(1234567) == "1 234 567"
    assert m.fmt_cr(40) == "40"
    assert m.fmt_cr(0) == "0"
    assert m.fmt_cr(-1234567) == "-1 234 567"
    # кредиты — целые с округлением (семейство window/overlay/fit_export)
    assert m.fmt_cr(12.4) == "12"
    assert m.fmt_cr(12.6) == "13"
    assert "," not in m.fmt_cr(1234567)


def test_fmt_pct_is_fmt_dec():
    m = _mod()
    assert m.fmt_pct is m.fmt_dec
    assert m.fmt_pct(12.5) == "12,5"       # оверлей «12,5 %» (test_overlay_window.py:737)
    assert m.fmt_pct(0.0) == "0,0"


def test_fmt_sig_overlay_precision():
    m = _mod()
    # точность «%g» оверлея: значащие цифры БЕЗ хвостовых нулей
    assert m.fmt_sig(160.0) == "160"
    assert m.fmt_sig(28.0) == "28"
    assert m.fmt_sig(12) == "12"
    assert m.fmt_sig(12.5) == "12,5"
    assert m.fmt_sig(0.5) == "0,5"
    assert m.fmt_sig(1234.5) == "1234,5"
    assert m.fmt_sig(1 / 3) == "0,333333"


def test_none_dash():
    m = _mod()
    assert m.fmt_dec(None) == "—"
    assert m.fmt_cr(None) == "—"
    assert m.fmt_pct(None) == "—"
    assert m.fmt_sig(None) == "—"
    assert m.fmt_dec(None, dash="-") == "-"


def test_overlay_strings_contract():
    m = _mod()
    # якоря [Z] test_overlay_window.py (:737 «12,5 %», :743 трюм, :745 баланс)
    plan = "План: %s CR (%s %%)" % (m.fmt_cr(250000), m.fmt_pct(12.5))
    assert plan == "План: 250 000 CR (12,5 %)"
    cargo = "Трюм: занято %s из %s т (свободно %s т)" % (
        m.fmt_sig(12), m.fmt_sig(40), m.fmt_sig(28))
    assert cargo == "Трюм: занято 12 из 40 т (свободно 28 т)"
    assert "Баланс: %s CR" % m.fmt_cr(1500000) == "Баланс: 1 500 000 CR"


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("ok:", t.__name__)
    print("UI FORMAT: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())