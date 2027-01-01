"""Интеграционный тест подвкладки «6. Тиры по цели» и диалога
«Характеристики корабля и урон против цели» (ночное задание W2,
WAVE-2.md §4.1–§4.2). Offscreen Qt, без сети и модальных окон.

Проверяется: подвкладка добавлена В КОНЕЦ ft_subtabs (индексы 0–4 прежних
подвкладок не сдвигаются, главных вкладок 8); обработчик пересчёта строит
строки ступеней и передаёт их в виджет; контент диалога сравнения содержит
ключевые разделы и не выдаёт Merc Coins за ARX; одноразовое применение
тира в состав фита не падает.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_TMP = tempfile.TemporaryDirectory(prefix="ed_ui_tiers_it_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "userdata")
JDIR = Path(_TMP.name) / "journal"
JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(JDIR)

from PySide6.QtWidgets import QApplication  # noqa: E402

import app.window as wm  # noqa: E402
from app.data_layer import DataLayer  # noqa: E402
from app.settings import AppSettings  # noqa: E402

FAILURES = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def main():
    app = QApplication.instance() or QApplication([])
    captured = []
    orig_dialog = wm._show_text_dialog
    orig_save = wm.save_settings
    wm._show_text_dialog = lambda parent, title, text: captured.append((title, text))
    wm.save_settings = lambda s, path=None: None

    dl = DataLayer()
    settings = AppSettings()
    win = wm.MainWindow(dl, settings, None)
    win.resize(1200, 900)
    try:
        # --- структура вкладок (WAVE-2.md §4.1) ---
        ok(win.tabs.count() == 8 and win.tabs.tabText(7) == "Помощь",
           "главных вкладок 8, «Помощь» последняя")
        ft = win.ft_subtabs
        names = [ft.tabText(i) for i in range(ft.count())]
        ok(names[:5] == ["1. Состав фита", "2. План закупки", "3. Корабли под метод",
                         "4. Инженерия (справка)", "5. Инженерия-расчёт [ОЦЕНКА]"],
           "первые 5 подвкладок не сдвинуты: %r" % (names[:5],))
        # WAVE-3.md §4.3: в конец добавлена подвкладка «7. Синтез и ресурсы»
        # (индексы 0–5 прежних подвкладок не сдвинуты).
        ok(ft.count() == 7 and names[5] == "6. Тиры по цели"
           and names[6] == "7. Синтез и ресурсы",
           "подвкладки «6. Тиры по цели» и «7. Синтез и ресурсы» в конце: %r"
           % (names,))
        w = win.ft_tiers_widget
        ok(w is not None, "виджет тиров создан")
        ok(w.preset_combo.count() == 5, "пресеты подтянуты из fit_engine.PRESETS")

        # --- пересчёт строк ступеней (обработчик recalc_requested) ---
        ship = win._ft_selected_ship()
        ok(ship is not None, "корабль по умолчанию выбран: %s" % (ship or {}).get("name"))
        t0 = time.perf_counter()
        win._on_tiers_recalc({
            "preset_key": "trade", "budget_cr": None, "preferred_mount": None,
            "allow_special_currency": False, "price_mode": "zero",
            "target_ship_id": None})
        dt = time.perf_counter() - t0
        rows = getattr(w, "_rows", None) or []
        ok(len(rows) >= 3, "пересчёт построил строки ступеней (строк: %d)" % len(rows))
        tiers_seen = [r.get("tier") for r in rows if r.get("tier")]
        ok("T0" in tiers_seen and "T1" in tiers_seen and "T2" in tiers_seen,
           "среди строк есть стоковые T0/T1/T2: %r" % (tiers_seen,))
        ok(any(str(t).startswith("T3") for t in tiers_seen),
           "инженерные ступени T3a/T3b присутствуют или честно недоступны")
        cur_rows = [r for r in rows if r.get("is_current_loadout")]
        ok(all(r.get("tier") in (None, "") for r in cur_rows),
           "строка «Ваш корабль сейчас» не помечена тиром")
        ok(dt < 10.0, "пересчёт занял %.2f с (замер для отчёта сессии)" % dt)

        # --- контент диалога сравнения (§4.2) ---
        tier_row = next((r for r in rows if r.get("tier") == "T1"), None)
        if tier_row is None:
            tier_row = next((r for r in rows if r.get("tier")), {"tier": "?", "positions": []})
        content = win._build_tier_compare_content(tier_row, None)
        ok(isinstance(content, str) and "[ОЦЕНКА]" in content,
           "контент диалога содержит [ОЦЕНКА]")
        ok("ARX" not in content, "в контенте нет «ARX» (Merc Coins не ARX)")
        ok("Броня в сравнении" in content, "в шапке указано еди сборнение брони")

        # --- одноразовое применение тира в состав фита (§4.1) ---
        before = win.ft_table.rowCount()
        win._on_tiers_apply({"tier": "T1", "ship_id": (ship or {}).get("id"),
                             "positions": tier_row.get("positions") or [],
                             "title": "T1"})
        ok(win._ft_tier_override is None, "override очищен после применения (одноразовый)")
        ok(win.ft_table.rowCount() >= 0, "применение тира не уронило таблицу фита")

        # --- сигнал сравнения ведёт в немодалый захват диалога ---
        win._on_tiers_compare(tier_row)
        ok(captured and "Характеристики" in captured[-1][0],
           "диалог «Характеристики и урон…» открыт через _show_text_dialog")
        win._ft_tier_override = None
    finally:
        wm._show_text_dialog = orig_dialog
        wm.save_settings = orig_save
        win.close()
        win.deleteLater()
        app.processEvents()

    if FAILURES:
        print("FAILURES: %d" % len(FAILURES))
        sys.exit(1)
    print("PASS: интеграция «Тиры по цели» — все проверки зелёные")
    sys.exit(0)


if __name__ == "__main__":
    main()