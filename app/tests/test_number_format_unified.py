"""app/tests/test_number_format_unified.py — DEF-011 (вердикт 04 §3, волна W4).

Интеграция «ячейка таблицы == формат оверлея» на одинаковых данных:
пользовательские числа таблицы выдачи v2 (region_table) проходят через
app/ui_format (канон M5-UXV-005: decimal_sep='comma', thousands_sep='space')
и совпадают по разделителю с форматом оверлея (обёртки _fmt_t/_fmt_pct/
_fmt_cr — волна W1-D). Точность контекстов сохранена (таблицы — 1 знак,
%f оверлея — значащие цифры): расхождение «1234,6» vs «1234,57» инвариант
НЕ нарушает (проверяются только разделители — вердикт 04 §3 DEF-011).

Красный ДО переключения call-site window.py: ячейка таблицы «12.5» !=
оверлей «12,5» (AssertionError на parity-утверждении).

Изоляция: offscreen; ED_TRADER_USER_DATA/ED_JOURNAL_DIR — временный
каталог (setdefault ДО импорта app, как в run_all); knowledge/ed.db —
только чтение; save_settings не вызывается (таблица не пишет профиль).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_number_format_unified.py
"""
from __future__ import annotations

import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_numfmt_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app" / "tests"))

from test_quick_activity_pairing import _make_win  # noqa: E402

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _offer(margin_pct, distance_ly, time_min, profit_cr, cr_per_h):
    class _O:
        pass

    o = _O()
    o.commodity_name = "Gold"
    o.symbol = "Gold"
    o.category = "Metals"
    o.contraband = "ok"
    o.buy_system_name = "HIP 97950"
    o.buy_station_name = "Chamberlain's Rest"
    o.sell_system_name = "Alpha Centauri"
    o.sell_station_name = "Daedalus"
    o.margin_pct = margin_pct
    o.volume_t = 2
    o.profit_cr = profit_cr
    o.hops = 1
    o.distance_ly = distance_ly
    o.time_min = time_min
    o.cr_per_h = cr_per_h
    o.data_age_h = 1.0
    o.age_flag = "fresh"
    return o


def test_table_cell_parity_with_overlay():
    """Ячейка таблицы v2 == формат оверлея на тех же данных (DEF-011)."""
    from app import ui_format
    from app.overlay_window import _fmt_cr as ov_fmt_cr, _fmt_pct, _fmt_t
    from app.window import _RegionRow

    win, app = _make_win()
    try:
        # Маржа 12.5: таблица (fmt_dec, 1 знак) и оверлей (fmt_sig) —
        # «12,5» в обоих. ДО фикса таблица давала «12.5» (точка).
        row = _RegionRow(
            _offer(12.5, 1234.57, 10.0, 1234567, 12000.0), 30000, 40000)
        win._populate_region_results([row])
        app.processEvents()

        margin_cell = win.region_table.item(0, 5).text()
        check(margin_cell == "12,5",
              "ячейка «Маржа, %%» == «12,5» (канон запятая): %s" % margin_cell)
        check(margin_cell != "12.5",
              "красный ДО фикс: таблица НЕ отдаёт точку «12.5»: %s"
              % margin_cell)
        check(margin_cell == _fmt_pct(12.5) == _fmt_t(12.5),
              "ячейка таблицы == формат оверлея (12.5 -> «12,5»): "
              "таблица %s / оверлей %s" % (margin_cell, _fmt_pct(12.5)))

        # Дистанция 1234.57 ly: точности контекстов РАЗНЫЕ (таблица — 1
        # знак, оверлей — значащие цифры) — инвариант проверяет только
        # разделитель: в обеих строках нет ASCII-точки, есть запятая.
        dist_cell = win.region_table.item(0, 9).text()
        check(dist_cell == ui_format.fmt_dec(1234.57),
              "дистанция таблицы == fmt_dec (точность контекста 1 знак): %s"
              % dist_cell)
        check("." not in dist_cell and "," in dist_cell,
              "ячейка дистанции: разделитель запятая, без точки: %s"
              % dist_cell)
        check("." not in _fmt_t(1234.57) and "," in _fmt_t(1234.57),
              "оверлей дистанции: разделитель запятая, без точки: %s"
              % _fmt_t(1234.57))

        # Тысячи — ПРОБЕЛ: прибыль 1 234 567 CR (fmt_cr) и оверлейный
        # семейный формат (_fmt_cr) дают одну и ту же запись.
        profit_cell = win.region_table.item(0, 7).text()
        check(profit_cell == ui_format.fmt_cr(1234567) == "1 234 567",
              "прибыль таблицы == fmt_cr (тысячи пробелом): %s" % profit_cell)
        check(profit_cell == ov_fmt_cr(1234567).replace(" CR", ""),
              "ячейка таблицы == формат оверлея для тысяч: %s vs %s"
              % (profit_cell, ov_fmt_cr(1234567)))

        # CR/час (float -> целые с округлением, тысячи пробелом).
        cph_cell = win.region_table.item(0, 11).text()
        check(cph_cell == ui_format.fmt_cr(12000.0) == "12 000",
              "CR/час таблицы == fmt_cr: %s" % cph_cell)

        # Цены покупки/продажи — семейство fmt_cr (тысячи пробелом).
        buy_cell = win.region_table.item(0, 3).text()
        sell_cell = win.region_table.item(0, 4).text()
        check(buy_cell == "30 000" and sell_cell == "40 000",
              "цены таблицы: тысячи пробелом (30 000/40 000): %s/%s"
              % (buy_cell, sell_cell))

        # Канон модуля (контракт M5-UXV-005 подписан и не менялся).
        check(ui_format.DEC_SEP == "," and ui_format.THOUS_SEP == " ",
              "канон ui_format: запятая + пробел")
    finally:
        win.close()


def test_age_and_details_comma():
    """Возрастная лексика и ячейки деталей — тот же канон (DEF-011,
    точки :994-1003 карточки): «%.1f ч назад» -> fmt_dec (запятая)."""
    import app.window as wm
    # fmt_hours — единая возрастная лексика окна (карточка DEF-011).
    h = wm.fmt_hours(15.3)
    check("," in h and "." not in h,
          "fmt_hours: запятая, без точки: %s" % h)
    check(h == "15,3 ч назад", "fmt_hours дословно (docstring обещал запятую): %s" % h)
    d = wm.fmt_hours(72.0)
    check("." not in d and "," in d, "fmt_hours (дни): запятая: %s" % d)

    # Ячейка возраста таблицы — fmt_dec в лексике «N ч» (единый разделитель
    # с остальными ячейками; лексика flag-подписи сохранена).
    import app.ui_format as uf
    check(uf.fmt_dec(2.0) == "2,0", "fmt_dec(2.0) == «2,0»")
    check(uf.fmt_sig(160.0) == "160", "fmt_sig: значащие без хвостовых нулей")
    check(uf.fmt_cr(250000) == "250 000", "fmt_cr: тысячи пробелом")


if __name__ == "__main__":
    test_table_cell_parity_with_overlay()
    test_age_and_details_comma()
    print("OK test_number_format_unified: %d checks" % CHECKS)