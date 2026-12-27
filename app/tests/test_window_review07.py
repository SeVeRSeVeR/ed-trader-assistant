"""Этап 07 — регрессии правок по ревью night28-07 (R71-1/R72-1/R73-1..R73-5).

Покрытие (отчёты _expert_reports/night28-07-review-R7-{1,2,3}.md):
  R72-1  кап истории рейсов: фикстура 25 файлов Journal.*.log (mtime-ступень)
         → диалог содержит «Показаны 20 последних файлов журнала из 25»,
         маркеры самых свежих файлов присутствуют, самых старых — нет;
         game_session.list_trip_history(limit=...) — срез по mtime; без limit
         поведение прежнее (ВСЕ файлы);
  R73-1  янтарная строка (chain_stale_label/region_note_label, _amber_note_style):
         WCAG-ratio >= 4.5 к фону Window и Base в ОБОИХ темах (R73-5 — ratio-
         проверка вместо субстринг-гейта); субстринг «d9b36c» сохранён в
         stylesheet (гейт test_window_wave3 и визуальная сверка тем);
  R73-2  AGE_COLORS theme-aware: все 4 порога (fresh/aged/stale/unknown) >= 4.5
         к Window и Base в обеих темах; .get с дефолтом работает;
  R73-3  тема «Помощи» 19: реальные имена («Найти места добычи», «Детали
         выбранного места»), цитаты «Лучшие места» БОЛЬШЕ нет;
  R73-4  темы 22/31 и подсказка поиска: полная цитата кнопки
         «Энергия и масса: расчёт»;
  R71-1  грамматика имени шаблона цепочки: plural() («1 лега», «3 леги»,
         «5 лег», «11 лег», «21 лега»).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python -m pytest app/tests/test_window_review07.py -x -q
или скриптом:
    QT_QPA_PLATFORM=offscreen python app/tests/test_window_review07.py

Изоляция — как в test_window_wave3/4/6/7.py: sync_service.ROOT/STATE_FILE —
временный каталог; сеть — subprocess-заглушка; ED_TRADER_USER_DATA/
ED_JOURNAL_DIR — временный каталог (setdefault ДО импорта app). knowledge/ed.db
и data/ — только чтение. Палитра тем принудительно ставится и восстанавливается.
"""
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_UD_TMP = tempfile.mkdtemp(prefix="ed_rev07_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD_TMP)
_JDIR = os.path.join(_UD_TMP, "empty_journal")
os.makedirs(_JDIR, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JDIR)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_window_trust_fixes import (  # noqa: E402
    _IsolatedSync, check, wait_until, _make_window, _qapp)
from test_window_wave3 import _env_journal, _patched, _FakeMsgBox  # noqa: E402

from app import game_session, sync_service  # noqa: E402

sync_service.sphere_systems = lambda anchor, radius_ly, **kw: []

try:  # pytest-запуск
    import pytest

    @pytest.fixture(autouse=True)
    def _qt_app():
        _qapp()
except ImportError:
    pass


# ------------------------------------------------- WCAG-контраст (как в
# _scratch/r73_contrast_check.py и test_ui_equipment: относительная яркость)


def _lum(c) -> float:
    def ch(v: int) -> float:
        v = v / 255.0
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c.red()) + 0.7152 * ch(c.green()) + 0.0722 * ch(c.blue())


def _ratio(c1, c2) -> float:
    l1, l2 = sorted((_lum(c1), _lum(c2)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


def _set_theme(dark: bool):
    """Принудительная палитра темы (как тёмная палитра test_ui_equipment)."""
    from PySide6.QtGui import QColor, QPalette
    pal = QPalette()
    if dark:
        vals = {"Window": (38, 40, 43), "Base": (35, 37, 40),
                "WindowText": (240, 240, 240), "Text": (240, 240, 240),
                "ButtonText": (240, 240, 240)}
    else:
        vals = {"Window": (240, 240, 240), "Base": (255, 255, 255),
                "WindowText": (0, 0, 0), "Text": (0, 0, 0),
                "ButtonText": (0, 0, 0)}
    for role, rgb in vals.items():
        pal.setColor(getattr(QPalette.ColorRole, role),
                     QColor(*rgb))
    from PySide6.QtGui import QGuiApplication
    QGuiApplication.setPalette(pal)


# --------------------------------------------- R72-1: кап истории рейсов


def _trip_dir_25_files() -> Path:
    """25 файлов Journal.*.log с mtime-ступенью (файл 0 — самый старый,
    24 — самый свежий) и уникальным маркером товара testcommodityNN."""
    d = Path(tempfile.mkdtemp(prefix="ed_rev07_trips_"))
    base_t = time.time() - 25 * 3600
    for i in range(25):
        p = d / ("Journal.2026-12-%02dT000000.01.log" % (i + 1))
        p.write_text(json.dumps({
            "timestamp": "2026-12-%02dT00:00:00Z" % (i + 1),
            "event": "MarketSell", "Type": "testcommodity%02d" % i,
            "Count": 5, "SellPrice": 100, "TotalSale": 500},
            ensure_ascii=False) + "\n", encoding="utf-8")
        os.utime(p, (base_t + i * 3600, base_t + i * 3600))
    return d


def test_trip_history_limit_unit():
    """R72-1 (юнит): list_trip_history без limit разбирает ВСЕ файлы (прежнее
    поведение); с limit=20 — только 20 самых свежих по mtime."""
    d = _trip_dir_25_files()
    rows_all = game_session.list_trip_history(journal_dir=d)
    check(len({r.file for r in rows_all}) == 25,
          "без limit: все 25 файлов разобраны: %d" % len({r.file for r in rows_all}))
    rows_lim = game_session.list_trip_history(journal_dir=d, limit=20)
    files_lim = {r.file for r in rows_lim}
    check(len(files_lim) == 20, "с limit=20: 20 файлов: %d" % len(files_lim))
    check(all(r.commodity.startswith("testcommodity") for r in rows_lim),
          "строки limit-режима — разбор MarketSell")
    newest = {r.commodity for r in rows_lim}
    check("testcommodity24" in newest and "testcommodity05" in newest,
          "самые свежие по mtime вошли в срез")
    check("testcommodity04" not in newest,
          "самый старый файл выпал из среза limit=20")


def test_trip_history_button_cap_dialog():
    """R72-1 (UI): клик по «История рейсов из журнала» на 25 файлах — диалог
    с честной пометкой «Показаны 20 последних файлов журнала из 25»; маркеры
    старых файлов отсутствуют."""
    d = _trip_dir_25_files()
    import app.window as wmod
    cap_calls = []

    def _cap(parent, title, text):
        cap_calls.append((title, text))

    with _env_journal(d), _patched(wmod, "_show_text_dialog", _cap), \
            _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            win.trip_history_btn.click()
            check(cap_calls, "диалог истории рейсов открыт")
            text = cap_calls[-1][1]
            check("Показаны 20 последних файлов журнала из 25" in text,
                  "честная пометка капа: %r" % text[-260:])
            check("testcommodity24" in text,
                  "маркер самого свежего файла в отчёте")
            check("testcommodity00" not in text
                  and "Journal.2026-12-01T000000.01.log" not in text,
                  "маркеры/имена самых старых файлов отсутствуют")
        finally:
            win.close()


# ------------------------- R73-1/R73-5: янтарная строка — ratio в обеих темах


def test_amber_note_contrast_both_themes():
    """R73-1+R73-5: цвет янтарной метки даёт WCAG >= 4.5 к Window и Base в
    обеих темах; субстринг «d9b36c» в stylesheet сохранён (гейт волны 3);
    метки окна строятся тем же хелпером."""
    import app.window as wm
    from PySide6.QtGui import QColor, QGuiApplication
    orig_pal = QGuiApplication.palette()
    try:
        for dark in (False, True):
            _set_theme(dark)
            style = wm._amber_note_style()
            m = re.search(r"color: (#[0-9a-fA-F]{6});", style)
            check(m is not None, "stylesheet янтарной метки: %r" % style)
            col = QColor(m.group(1))
            pal = QGuiApplication.palette()
            r_win = _ratio(col, pal.color(_pal_role("Window")))
            r_base = _ratio(col, pal.color(_pal_role("Base")))
            check(r_win >= 4.5 and r_base >= 4.5,
                  "янтарный цвет темы dark=%s: %s — ratio %.2f/%.2f >= 4.5"
                  % (dark, m.group(1), r_win, r_base))
            check("d9b36c" in style,
                  "субстринг-гейт «d9b36c» сохранён (тема dark=%s): %r"
                  % (dark, style))
        # метки окна строятся хелпером под текущую (светлую) тему
        _set_theme(False)
        with _IsolatedSync():
            win = _make_window(economy_mode="offline")
            try:
                for lbl_name in ("chain_stale_label", "region_note_label"):
                    lbl = getattr(win, lbl_name)
                    check("#4d3800" in lbl.styleSheet()
                          and "d9b36c" in lbl.styleSheet(),
                          "%s: theme-aware stylesheet: %r" % (lbl_name, lbl.styleSheet()))
            finally:
                win.close()
    finally:
        QGuiApplication.setPalette(orig_pal)


def _pal_role(name: str):
    from PySide6.QtGui import QPalette
    return getattr(QPalette.ColorRole, name)


# ------------------------------- R73-2: AGE_COLORS — ratio в обеих темах


def test_age_colors_contrast_both_themes():
    """R73-2: все 4 порога возрастной маркировки >= 4.5 к Window и Base в
    обеих темах; .get с дефолтом работает как раньше."""
    import app.window as wm
    from PySide6.QtGui import QColor, QGuiApplication
    orig_pal = QGuiApplication.palette()
    try:
        for dark in (False, True):
            _set_theme(dark)
            for flag in ("fresh", "aged", "stale", "unknown"):
                col = QColor(wm.AGE_COLORS[flag])
                pal = QGuiApplication.palette()
                r_win = _ratio(col, pal.color(_pal_role("Window")))
                r_base = _ratio(col, pal.color(_pal_role("Base")))
                check(r_win >= 4.5 and r_base >= 4.5,
                      "AGE_COLORS[%s] темы dark=%s: %s — %.2f/%.2f >= 4.5"
                      % (flag, dark, col.name(), r_win, r_base))
            check(wm.AGE_COLORS.get("нет_такого", "#000000") == "#000000",
                  "AGE_COLORS.get с дефолтом (тема dark=%s)" % dark)
    finally:
        QGuiApplication.setPalette(orig_pal)


# ------------------------- R73-3/R73-4: цитаты «Помощи» — реальные имена


def test_help_topic_quotes_fixed():
    """R73-3: тема 19 без выдуманного «Лучшие места», с реальными именами;
    R73-4: темы 22/31 и подсказка поиска цитируют «Энергия и масса: расчёт»."""
    with _IsolatedSync():
        win = _make_window(economy_mode="offline")
        try:
            topics = dict(win._help_topics)
            t19 = topics[next(t for t in topics if t.startswith("19."))]
            check("Лучшие места" not in t19,
                  "тема 19: цитаты «Лучшие места» больше нет: %r" % t19[:200])
            check("Найти места добычи" in t19
                  and "Детали выбранного места" in t19,
                  "тема 19: реальные имена кнопок вкладки «Добыча»")
            t22 = topics[next(t for t in topics if t.startswith("22."))]
            check("Энергия и масса: расчёт" in t22
                  and "Карточка «Энергия и масса»" not in t22,
                  "тема 22: полная цитата кнопки: %r" % t22[:160])
            t31 = topics[next(t for t in topics if t.startswith("31."))]
            check("Энергия и масса: расчёт" in t31,
                  "тема 31: полная цитата кнопки: %r" % t31[:160])
            check("Энергия и масса: расчёт" in win.search_jump_label.text(),
                  "подсказка поиска: полная цитата: %r"
                  % win.search_jump_label.text())
        finally:
            win.close()


# ------------------------------- R71-1: грамматика имени шаблона цепочки


def test_chain_template_grammar_plural():
    """R71-1: имя шаблона цепочки склоняет число лег через plural():
    «1 лега», «3 леги», «5 лег», «11 лег», «21 лега» (раньше «3 лег»)."""
    import app.window as wm
    orig_save = wm.save_settings
    wm.save_settings = lambda s, path=None: None
    try:
        with _IsolatedSync():
            win = _make_window(economy_mode="offline")
            try:
                for n, expect in ((1, "1 лега"), (3, "3 леги"), (5, "5 лег"),
                                  (11, "11 лег"), (21, "21 лега")):
                    win._last_chain_params = {
                        "anchor_station": "S", "n_legs": n, "closed": True,
                        "criterion": "cr_per_h"}
                    win._save_chain_template()
                    names = list(win._settings.saved_searches)
                    check(any(expect in k for k in names),
                          "шаблон n_legs=%d: %r содержит %r" % (n, names, expect))
            finally:
                win.close()
    finally:
        wm.save_settings = orig_save


if __name__ == "__main__":
    import inspect
    import test_window_trust_fixes as _twf
    _qapp()
    _only = set(sys.argv[1:])
    fails = 0
    skipped = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            if _only and name not in _only:
                continue
            if inspect.signature(fn).parameters:
                skipped += 1
                print("SKIP %s (требует pytest-фикстуры)" % name)
                continue
            try:
                fn()
                print("OK  %s" % name)
            except Exception as exc:  # noqa: BLE001
                fails += 1
                import traceback
                traceback.print_exc()
                print("FAIL %s: %s" % (name, exc))
    print("Итого проверок: %d, провалено: %d, пропущено (pytest-only): %d"
          % (_twf.CHECKS, fails, skipped))
    sys.exit(1 if fails else 0)