# -*- coding: utf-8 -*-
"""app/tests/test_user_visible_internal_ids.py — волна WM-UX-A (вердикт 05,
правило видимых текстов): в ВИДИМЫХ строках живого окна НЕ должно быть
внутренних идентификаторов.

Свип (все видимые строки состояния окна):
  (a) виджеты: text() + toolTip() (findChildren), элементы QComboBox,
      заголовки QGroupBox, текст+тултип вкладок QTabWidget, заголовок окна;
  (b) ВСЕ таблицы (results/region/chain/sync/mining/eq/ft/ft_plan/
      ft_guide/ft_eng): заголовки+ячейки, text() и toolTip();
  (c) экран инженерии-расчёта: ft_eng_calc_notes_label + таблицы расчёта —
      наполняются выбором модуля/модификации (идиом test_engineering_calc_ui
      (в)); нет ed.db/датасета/таксономии — честный пропуск «ОЖИДАЕТ»;
  (d) текст экспорта «Обоснование и ограничения фита» (show_fit_notes ->
      _show_text_dialog — перехват вместо диалога);
  (e) on-demand диалоги (WM-UX-C1 P1 — открываются ПО ДЕЙСТВИЮ
      пользователя, findChildren их не видит): «Детали наличия»
      (_eq_details_text), темы «Помощи», «План закупки фита» (placeholder).

Запрещённые паттерны (internal-ids): «GAPS ED-NN», «EXEC-XX», «meta.<ключ>»,
known_discrepancies, fdname, MC_..., «id NN» (2-3 цифры), cross_check,
fast_markets/fast_prices/price_ts, «ED-NN» (однопунктная ссылка на решение —
WM-UX-C1 P1); W6-B T-4 (R3-1): «F-TR-NN», «DEF-NN», «GAPS», «GAP-N»,
«FIX-N», «WM-*», «BD-N», «N#-анализ», «N#-N», «R#/P#-», «M#-», «QA-N»,
«этап NN», «вердикт» (набор расширен — усиление). Пути (local_cache.db,
Market.json, Journal.*.log) НЕ запрещены — это допустимые видимые строки.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_user_visible_internal_ids.py
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_user_vis_ids_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:  # консоль Windows может быть cp1251
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

CHECKS = 0
SCANNED = 0

_PATTERNS = (
    ("GAPS ED-NN", re.compile(r"GAPS\s+ED-\d+")),
    ("EXEC-XX", re.compile(r"EXEC-[A-Z0-9]+")),
    # «meta.<ключ>» — ключи служебных dict; имена ФАЙЛОВ (publish_update_
    # meta.py) и пути НЕ запрещены (вердикт: пути допустимы) — lookbehind
    # отсекает «*_meta.py» и «meta.py» внутри слов.
    ("meta.<key>", re.compile(r"(?<![\w.])meta\.[a-z_]+")),
    ("known_discrepancies",
     re.compile(r"known_discrepancies", re.IGNORECASE)),
    ("fdname", re.compile(r"\bfdname\b", re.IGNORECASE)),
    ("MC_*", re.compile(r"\bMC_[A-Z]\w+")),
    ("id NN", re.compile(r"\bid \d{2,3}\b", re.IGNORECASE)),
    ("cross_check", re.compile(r"cross_check", re.IGNORECASE)),
    ("fast ids", re.compile(r"\b(?:fast_markets|fast_prices|price_ts)\b",
                            re.IGNORECASE)),
    # WM-UX-C1 P1: однопунктные ссылки на внутренние решения («ED-26» и т.п.)
    ("ED-NN", re.compile(r"\bED-\d+\b")),
    # W6-B T-4 (R3-1): префиксы класса «F-TR-1» в видимом тултипе колонки
    # прошли мимо набора — хит не ловился. Набор расширен (усиление, не
    # ослабление): те же классы идентификаторов/жаргона, что и в статическом
    # зонде _scratch/night30-lab/w6b_ids_sweep.py.
    ("F-TR-NN", re.compile(r"\bF-TR-\d+")),
    ("DEF-NN", re.compile(r"\bDEF-\d+")),
    ("GAPS", re.compile(r"\bGAPS\b")),
    ("GAP-N", re.compile(r"\bGAP-\d+\b")),
    ("FIX-N", re.compile(r"\bFIX-\d+\b")),
    ("WM-*", re.compile(r"\bWM-[A-Z0-9]")),
    ("BD-N", re.compile(r"\bBD-\d+\b")),
    ("N#-анализ", re.compile(r"\bN\d+-анализ\b")),
    ("N#-N", re.compile(r"\bN\d+-\d+\b")),
    ("R#/P#-", re.compile(r"\b[RP]\d+-[A-ZА-ЯЁ0-9]")),
    ("M#-", re.compile(r"\bM\d-[A-ZА-ЯЁ0-9]")),
    ("QA-N", re.compile(r"\bQA-\d+\b")),
    ("этап NN", re.compile(r"\bэтап \d+\b", re.IGNORECASE)),
    ("вердикт", re.compile(r"\bвердикт", re.IGNORECASE)),
    # Предложение 12 отчёта 06: имя файла локального кэша приложения —
    # служебное; в видимом тексте должно быть «локальный кэш региона» /
    # «папка данных программы». Хит в видимом тексте = ошибка.
    ("имя файла кэша", re.compile(r"\blocal_cache(?:_db)?\b", re.IGNORECASE)),
)

# Кросс-волновой allowlist («почему хит не падает») — СТРОГИЙ: запись живёт
# только пока хит реально присутствует; после починки владельцем запись
# СТАНЕТ ОШИБКОЙ (тест потребует её удалить). Пополнять — только хитами,
# которые НЕ принадлежат этой волне, с атрибуцией.
_CROSS_WAVE_ALLOWLIST: set = set()

_TABLES = ("results_table", "region_table", "chain_table", "sync_table",
           "mining_table", "eq_table", "ft_table", "ft_plan_table",
           "ft_guide_table", "ft_eng_table")


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _context(text, m):
    a = max(0, m.start() - 40)
    b = min(len(text), m.end() + 40)
    return text[a:b].replace("\n", "\\n")


def _scan(loc, text, hits):
    global SCANNED
    if not text:
        return
    SCANNED += 1
    text = str(text)
    for pname, pat in _PATTERNS:
        for m in pat.finditer(text):
            hits.append((loc, pname, m.group(0), _context(text, m)))


def _make_win():
    from PySide6.QtWidgets import QApplication
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    app = QApplication.instance() or QApplication([])
    s = default_settings()
    s.player_system = "HIP 97950"
    s.close_to_tray = False
    win = MainWindow(FakeDataLayer(), s, None)
    win.show()
    app.processEvents()
    # Дренаж стартового поиска (идиом test_tooltips_and_help._make_win).
    deadline = time.time() + 5.0
    while getattr(win, "_search_running", False) and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    return win, app


def _sweep_widgets(win, hits):
    from PySide6.QtWidgets import (QComboBox, QGroupBox, QTabWidget,
                                   QWidget)
    for w in win.findChildren(QWidget):
        loc = "widget:%s" % (w.objectName() or w.__class__.__name__)
        getter = getattr(w, "text", None)
        if callable(getter):
            try:
                _scan(loc + ".text", getter(), hits)
            except Exception:  # noqa: BLE001 — у exotic-виджетов нет text()
                pass
        _scan(loc + ".tip", w.toolTip(), hits)
        if isinstance(w, QComboBox):
            for i in range(w.count()):
                _scan(loc + ".item[%d]" % i, w.itemText(i), hits)
        elif isinstance(w, QGroupBox):
            _scan(loc + ".title", w.title(), hits)
        elif isinstance(w, QTabWidget):
            for i in range(w.count()):
                _scan(loc + ".tab[%d]" % i, w.tabText(i), hits)
                _scan(loc + ".tabtip[%d]" % i, w.tabToolTip(i), hits)
    _scan("window.title", win.windowTitle(), hits)


def _sweep_tables(win, hits):
    for tname in _TABLES:
        tbl = getattr(win, tname, None)
        if tbl is None:
            continue
        hdr = tbl.horizontalHeader()
        for c in range(hdr.count()):
            item = tbl.horizontalHeaderItem(c)
            if item is None:
                continue
            _scan("%s.hdr[%d]" % (tname, c), item.text(), hits)
            _scan("%s.hdr[%d].tip" % (tname, c), item.toolTip(), hits)
        for r in range(tbl.rowCount()):
            for c in range(tbl.columnCount()):
                item = tbl.item(r, c)
                if item is None:
                    continue
                _scan("%s[*].text" % tname, item.text(), hits)
                _scan("%s[*].tip" % tname, item.toolTip(), hits)


def _sweep_eng_calc(win, hits):
    """Экран инженерии-расчёта: выбор модуля/модификации наполняет таблицу
    диапазонов, сводку и ft_eng_calc_notes_label (идиом test_engineering_calc
    _ui (в)). Нет ed.db/датасета/таксономии — честный пропуск."""
    try:
        from test_engineering_calc_ui import _synthetic_fit
    except ImportError:
        print("ОЖИДАЕТ test_engineering_calc_ui._synthetic_fit: "
              "eng-calc свип пропущен")
        return
    fit = _synthetic_fit()
    if fit is None:
        print("ОЖИДАЕТ ed.db: eng-calc свип пропущен")
        return
    try:
        from app import engineering_calc as ec
        from app import engineering_lookup as el
        if ec.load_taxonomy() is None or el.load_dataset() is None:
            print("ОЖИДАЕТ датасета/таксономии: eng-calc свип пропущен")
            return
    except Exception:  # noqa: BLE001
        print("ОЖИДАЕТ датасета/таксономии: eng-calc свип пропущен")
        return
    win._fit_result = fit
    win._refresh_eng_calc()
    combo = win.ft_eng_calc_module_combo
    mod = win.ft_eng_calc_mod_combo
    if combo.count() == 0 or mod.count() == 0:
        return
    # Ограниченный перебор: все позиции фита × первые 8 модификаций.
    for ci in range(combo.count()):
        combo.setCurrentIndex(ci)
        for mi in range(min(mod.count(), 8)):
            mod.setCurrentIndex(mi)
    # Контроль информативности: экран расчёта реально наполнен (иначе свип
    # его строк ничего не проверял бы).
    check(bool(win.ft_eng_calc_notes_label.text().strip()),
          "eng-calc: ft_eng_calc_notes_label пуст после выбора — свип не "
          "информативен")
    check(win.ft_eng_calc_table.rowCount() > 0,
          "eng-calc: таблица диапазонов пуста после выбора — свип не "
          "информативен")
    _sweep_widgets(win, hits)
    _sweep_tables(win, hits)


def _sweep_fit_notes_export(win, hits):
    """Текст экспорта «Обоснование и ограничения фита» — диалог
    перехватывается (окно не показываем). У FakeDataLayer каталога нет —
    каталог кораблей/модулей инжектируется из РЕАЛЬНОГО ed.db (DataLayer,
    прецедент test_combat_math), выбор корабля подменяется (прецедент
    test_engineering_calc_ui (в)); ed.db нет — честный пропуск."""
    from unittest import mock
    import app.window as win_mod
    try:
        from app.data_layer import DataLayer
        cat = DataLayer().get_equipment_catalog()
    except Exception:  # noqa: BLE001
        cat = None
    ships = {sh["id"]: sh for sh in (cat or {}).get("ships") or []}
    if not ships:
        print("ОЖИДАЕТ ed.db/каталога кораблей: экспорт фита пропущен")
        return
    captured = []

    def fake_dialog(parent, title, text):
        captured.append((title, text))

    win._equip_cat_cache = cat
    win._ft_selected_ship = lambda: (
        ships.get("adder") or next(iter(ships.values())))
    win._fit_result = None
    with mock.patch.object(win_mod, "_show_text_dialog", fake_dialog):
        win.show_fit_notes()
    if not captured:
        print("ОЖИДАЕТ сборки фита: экспорт фита пропущен")
        return
    check(len(captured[0][1].strip()) > 0,
          "экспорт: текст заметок фита непустой — свип информативен")
    for title, text in captured:
        _scan("export.fit_notes.title", title, hits)
        _scan("export.fit_notes.text", text, hits)


# Фикстуры строки «Наличия» для _eq_details_text (диалог «Детали наличия»):
# rich — все ветки (редкость, ARX, stale, game_files); minimal — дефолты.
_EQ_ROW_RICH = {
    "item_label": "Beam Laser I",
    "rarity_marks": ["Powerplay", "preEngineered"],
    "price": 214680, "price_kind": "arx",
    "station_price": 214680, "catalog_price": 214680,
    "station_name": "Test Depot", "system_name": "Test System",
    "body_name": None, "station_type": "Orbis Starport",
    "large_pads": True, "medium_pads": True, "small_pads": False,
    "max_pad": "M", "distance_ly": 12.34, "jumps": None,
    "distance_ls": 456, "age_text": "2 ч назад", "age_h": 2.0,
    "age_basis": "market_update_time рынка станции",
    "source_ts": "2026-12-30T10:00:00Z",
    "synced_at": "2026-12-30T11:00:00Z",
    "data_source": "game_files", "stale": True,
}
_EQ_ROW_MINIMAL = {
    "item_label": "Test Module", "price_kind": "unknown",
    "price": 0, "station_price": 0, "catalog_price": 0,
    "distance_ly": 0.0, "jumps": 0, "distance_ls": None,
    "age_text": "—", "age_h": 0.0, "age_basis": "—",
    "data_source": "spansh", "stale": False,
}


def _sweep_on_demand_dialogs(win, hits):
    """Диалоги, открывающиеся ПО ДЕЙСТВИЮ пользователя (в базовом свипе
    findChildren их не видит — хит «GAPS ED-26» прошёл мимо волны WM-UX-A):
    (а) «Детали наличия» (_eq_details_text — двойной клик по строке /
    «Детали выбранной строки», window.py _open_eq_details);
    (б) темы «Помощи» (заголовок + тело каждой);
    (в) «План закупки фита» — placeholder без фита/каталога.
    Плюс негативный пин: в тексте «Детали наличия» нет «GAPS» (WM-UX-C1 P1)."""
    rich = win._eq_details_text(_EQ_ROW_RICH)
    minimal = win._eq_details_text(_EQ_ROW_MINIMAL)
    check("GAPS" not in rich and "GAPS" not in minimal,
          "WM-UX-C1 P1: «GAPS» в тексте «Детали наличия» отсутствует "
          "(негативный пин)")
    _scan("eq_details.rich", rich, hits)
    _scan("eq_details.minimal", minimal, hits)
    for ti, topic in enumerate(win._help_topics):
        title, body = topic[0], topic[1]
        _scan("help[%d].title" % ti, title, hits)
        _scan("help[%d].body" % ti, body, hits)
    from unittest import mock
    import app.window as win_mod
    captured = []
    with mock.patch.object(win_mod, "_show_text_dialog",
                           lambda parent, title, text:
                           captured.append((title, text))):
        win.show_fit_plan_text()
    for title, text in captured:
        _scan("export.fit_plan.title", title, hits)
        _scan("export.fit_plan.text", text, hits)


def main():
    win, app = _make_win()
    try:
        # (a)+(b) состояние окна при инициализации (после дренажа поиска).
        hits = []
        _sweep_widgets(win, hits)
        _sweep_tables(win, hits)
        # (c) экран инженерии-расчёта (наполняется выбором).
        _sweep_eng_calc(win, hits)
        # (d) экспорт заметок фита (фит перестраивается из каталога).
        _sweep_fit_notes_export(win, hits)
        # (e) on-demand диалоги (открываются по действию пользователя).
        _sweep_on_demand_dialogs(win, hits)

        # Свип информативен: окно реально наполнено (иначе проверка пустых
        # строк ничего не доказывает).
        check(SCANNED >= 100,
              "свип информативен: просканировано строк: %d (< 100 — окно "
              "не наполнено)" % SCANNED)
        uniq = sorted(set(hits))
        seen = {(h[1], h[2]) for h in uniq}
        unexpected = [h for h in uniq
                      if (h[1], h[2]) not in _CROSS_WAVE_ALLOWLIST]
        check(not unexpected,
              "внутренние идентификаторы в видимых строках (%d): %s"
              % (len(unexpected), "; ".join(
                  "%s [%s]: %r …%s…" % (loc, pname, frag, ctx)
                  for loc, pname, frag, ctx in unexpected[:20])))
        # Allowlist САМООЧИЩАЕТСЯ: каждая запись обязана присутствовать
        # реальным хитом — после починки владельцем запись удалить.
        for entry in sorted(_CROSS_WAVE_ALLOWLIST):
            check(entry in seen,
                  "запись _CROSS_WAVE_ALLOWLIST устарела (владелец починил?) "
                  "— удалить запись: %r" % (entry,))
        # Позитивный контроль свипа: паттерны ловят подставной хит.
        probe = []
        _scan("probe", "ошибка GAPS ED-35 и EXEC-F3, id 88, meta.cross_check",
              probe)
        check(len(probe) >= 4,
              "позитивный контроль: паттерны ловят подставные хиты: %r"
              % probe)
    finally:
        win.close()
    print("OK test_user_visible_internal_ids: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())