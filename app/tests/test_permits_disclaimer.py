"""Тесты Permit-ветви B (вердикт 03 §7; инструкция §1а.2).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_permits_disclaimer.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и временные ED_TRADER_USER_DATA/
ED_JOURNAL_DIR до импорта PySide6/app — изоляция как у run_all.py).

Покрытие (вердикт §7.5, 6 критериев):
  1. новый текст v1-дисклеймера содержит «не знает», «карте галактики»,
     «inara.cz/elite/logbook/78774», «могло быть получено» и НЕ содержит
     «GAPS», «EDSM sphere-systems», «нет данных в проекте»;
  2. то же для chain_disclaimer;
  3. _status_footer_text содержит новую фразу и НЕ содержит «GAPS ED-26»;
  4. темы «Помощи» 4/8/14 содержат фразу про permits; тема 14 НЕ содержит
     «GAPS ED-26»;
  5. регресс §4а: в новых/заменённых текстах нет паттернов F-TR, N-\\d+,
     CR-\\d+, §\\d, «вердикт», «инвариант», «GAPS»;
  6. сид data/permits/ НЕ создан (ветвь B: ни сида, ни кода загрузки,
     ни маркера «требуется permit» как функции).

Дополнительно: тултипы обеих меток (§7.3 — ОДИНАКОВЫЙ текст, ссылка
community-справочника). Сеть не используется; knowledge/ed.db не читается.
"""
import os
import re
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATION_TMP = tempfile.mkdtemp(prefix="ed_permits_disc_")
os.environ.setdefault("ED_TRADER_USER_DATA", _ISOLATION_TMP)
_JDIR = Path(_ISOLATION_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0

INARA_LINK = "https://inara.cz/elite/logbook/78774/"
# Внутренние коды §4а (GOAL.md) — в пользовательских текстах запрещены.
FORBIDDEN_PATTERNS = [
    re.compile(r"F-TR"),
    re.compile(r"N-\d+"),
    re.compile(r"CR-\d+"),
    re.compile(r"§\d"),
    re.compile(r"вердикт", re.IGNORECASE),
    re.compile(r"инвариант", re.IGNORECASE),
    re.compile(r"GAPS"),
]


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _make_window():
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    return MainWindow(FakeDataLayer(), default_settings(), None)


def _topic(win, number):
    for title, text in win._help_topics:
        if title.startswith("%d." % number):
            return text
    raise AssertionError("тема №%d не найдена" % number)


def test_v1_disclaimer():
    """Критерий 1: новый текст v1-дисклеймера (правка 1, вердикт §7.2)."""
    win = _make_window()
    try:
        text = win.disclaimer.text()
        for phrase in ("не знает", "карте галактики", INARA_LINK,
                       "могло быть получено", "данные сообщества, могут "
                       "устаревать"):
            check(phrase in text,
                  "v1-дисклеймер содержит «%s»: %s" % (phrase, text[:220]))
        for bad in ("GAPS", "EDSM sphere-systems", "нет данных в проекте"):
            check(bad not in text,
                  "v1-дисклеймер НЕ содержит «%s»" % bad)
    finally:
        win.close()


def test_chain_disclaimer():
    """Критерий 2: то же для chain_disclaimer (правка 2)."""
    win = _make_window()
    try:
        text = win.chain_disclaimer.text()
        for phrase in ("не проверяются", "программа не знает ваши разрешения",
                       "карте галактики игры", INARA_LINK,
                       "могло быть получено"):
            check(phrase in text,
                  "chain_disclaimer содержит «%s»: %s" % (phrase, text[:220]))
        for bad in ("GAPS", "EDSM sphere-systems", "нет данных в проекте"):
            check(bad not in text,
                  "chain_disclaimer НЕ содержит «%s»" % bad)
    finally:
        win.close()


def test_status_footer():
    """Критерий 3: футер деталей «Состояние игрока» (правка 3) — без
    «GAPS ED-26» и сырого имени источника."""
    from unittest import mock

    import app.window as wm

    win = _make_window()
    try:
        with mock.patch.object(wm.game_session, "read_player_status_extras",
                               lambda *a, **k: {}), \
             mock.patch.object(wm.game_session, "read_blackmarket_stations",
                               lambda *a, **k: {}):
            text = win._status_footer_text("Test Station")
        for phrase in ("программа НЕ проверяет", "могло быть получено",
                       "карте галактики игры", INARA_LINK):
            check(phrase in text,
                  "футер содержит «%s»: %s" % (phrase, text[-300:]))
        check("GAPS ED-26" not in text, "футер НЕ содержит «GAPS ED-26»")
        check("EDSM sphere-systems" not in text,
              "футер НЕ содержит «EDSM sphere-systems»")
    finally:
        win.close()


def test_help_topics_permits():
    """Критерий 4: темы 4/8/13/14 — фразы про permits (вердикт §7.3);
    тема 14 без «GAPS ED-26» (правка 4)."""
    win = _make_window()
    try:
        for num in (4, 8, 13, 14):
            text = _topic(win, num)
            check("permits" in text.lower() or "разрешени" in text.lower(),
                  "тема №%d содержит фразу про permits" % num)
            check(INARA_LINK in text,
                  "тема №%d содержит ссылку community-справочника" % num)
            check("карте галактики игры" in text,
                  "тема №%d содержит «карте галактики игры»" % num)
        t14 = _topic(win, 14)
        check("GAPS ED-26" not in t14, "тема №14 НЕ содержит «GAPS ED-26»")
        check("EDSM" not in t14, "тема №14 НЕ содержит внутреннего кода "
                                 "«EDSM»")
        # обязательный смысл: программа НЕ проверяет репутацию/permits
        # игрока, доступ нужно сверять в карте игры
        t4 = _topic(win, 4)
        check("Программа не знает ваши полученные разрешения (permits)" in t4,
              "тема №4: дословная фраза про то, что программа не знает "
              "разрешения игрока")
    finally:
        win.close()


def test_no_internal_codes_in_new_texts():
    """Критерий 5 (§4а): в новых/заменённых пользовательских текстах нет
    внутренних кодов."""
    from app.window import TRACKER_MENU_TIP

    win = _make_window()
    try:
        texts = {
            "disclaimer": win.disclaimer.text(),
            "chain_disclaimer": win.chain_disclaimer.text(),
            "disclaimer tooltip": win.disclaimer.toolTip(),
            "chain_disclaimer tooltip": win.chain_disclaimer.toolTip(),
            "topic 4": _topic(win, 4),
            "topic 8": _topic(win, 8),
            "topic 13": _topic(win, 13),
            "topic 14": _topic(win, 14),
            "topic 33": _topic(win, 33),
            "topic 34": _topic(win, 34),
            "export tooltip": win.profile_export_btn.toolTip(),
            "import tooltip": win.profile_import_btn.toolTip(),
            "reset tooltip": win.route_reset_btn.toolTip(),
            "tracker menu tip": TRACKER_MENU_TIP,
        }
        for name, text in texts.items():
            for pat in FORBIDDEN_PATTERNS:
                check(not pat.search(text),
                      "%s: паттерн %r не допускается: %s"
                      % (name, pat.pattern, text[:160]))
    finally:
        win.close()


def test_disclaimer_tooltips_identical():
    """§7.3: ОДИНАКОВЫЙ тултип на обе метки (disclaimer и chain_disclaimer),
    со ссылкой community-справочника."""
    win = _make_window()
    try:
        t1 = win.disclaimer.toolTip()
        t2 = win.chain_disclaimer.toolTip()
        check(t1 == t2 and t1.strip() != "",
              "тултипы обеих меток одинаковы и непусты")
        check(INARA_LINK in t1, "тултип содержит ссылку справочника")
        check("программа не знает" in t1.lower(),
              "тултип содержит смысл «программа не знает»")
    finally:
        win.close()


def test_no_permits_seed():
    """Критерий 6 (инструкция §1а.2): ветвь B — сид НЕ создан."""
    check(not (ROOT / "data" / "permits").exists(),
          "data/permits/ НЕ существует (ветвь B: сид не создаётся)")
    check(not (ROOT / "app" / "permits_seed.py").exists(),
          "app/permits_seed.py НЕ существует (механика ветви A вне объёма)")


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    for t in tests:
        t()
        print("OK: %s" % t.__name__)
    print("RESULT: PASS — %d проверок в %d тестах" % (CHECKS, len(tests)))
    return 0


if __name__ == "__main__":
    sys.exit(main())