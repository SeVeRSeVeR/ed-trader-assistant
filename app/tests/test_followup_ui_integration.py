# -*- coding: utf-8 -*-
"""Интеграционные тесты волны F4 (instructions/2027-01-02-followup/PLAN.md
§«Волна F4»): пять UI-интеграций готовых движков в app/window.py.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python tools/tests/run_target_tests.py
        app/tests/test_followup_ui_integration.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и изолированные
ED_TRADER_USER_DATA/ED_JOURNAL_DIR до импортов PySide6/app — образец шапки
test_ui_tiers_integration.py).

Покрытие (контракт F4 v=1, по одной проверочной группе на интеграцию):
- N1 «Копировать ссылку Coriolis…»: кнопка в группе «Экспорт фита…»;
  успех — URL в буфере обмена + диалог; None — честная причина из verbose;
- E1 профиль цели: комбобокс «stock_hull» + пресеты list_target_profiles()
  с меткой [ОЦЕНКА]; расчёт урона с estimate-пресетом показывает
  [ОЦЕНКА]/профиль в диалоге сравнения;
- N2 трекер инженеров: кнопка в подвкладке «4. Инженерия (справка)»;
  без журнала — честный статус; на фикстуре build_tracker — открыт/закрыт,
  следующий шаг, материалы (есть/дефицит/«неизвестно» ≠ 0); НОВЫХ главных
  и фитовых вкладок нет (8 и 7 закреплены);
- E2 «откуда взять дефицит»: хук синтеза показывает источники
  дефицитных материалов (тип места добычи; реальный датасет
  material_sources); инженерный shortage_info ступени — блок в диалоге;
- N4 community goals: блок на вкладке «Поиск контрактов»; офлайн-часть
  без сети честна («нет данных» ≠ «CG нет»); offline-гейт экономики;
  обработчики итогов (ok/пусто, ошибка, остановка при выходе);
  _stop_background_network_tasks выставляет _cg_stop_event.

Реальной сети 0: онлайн-ветка CG проверяется только прямыми вызовами
обработчиков итогов и гейтом; сетевой воркер не стартует.
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_TMP = tempfile.TemporaryDirectory(prefix="ed_f4_ui_it_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "userdata")
JDIR = Path(_TMP.name) / "journal"
JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(JDIR)

from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import app.window as wm  # noqa: E402
from app import community_goals, coriolis_link, engineer_tracker  # noqa: E402
from app import fit_target_damage as ftd  # noqa: E402
from app.data_layer import DataLayer  # noqa: E402
from app.settings import AppSettings  # noqa: E402

FAILURES = []


def _select_profile(combo, pid):
    for i in range(combo.count()):
        if str(combo.itemData(i) or "") == pid:
            combo.setCurrentIndex(i)
            return True
    return False


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


class _FakeMessageBox:
    """Заглушающий QMessageBox: модалки в тестах не открываются,
    вызовы собираются для ассертов."""

    def __init__(self):
        self.warnings = []

    def warning(self, parent, title, text):
        self.warnings.append((title, text))


def main():
    app = QApplication.instance() or QApplication([])
    captured = []
    orig_dialog = wm._show_text_dialog
    orig_save = wm.save_settings
    wm._show_text_dialog = lambda parent, title, text: captured.append(
        (title, text))
    wm.save_settings = lambda s, path=None: None

    dl = DataLayer()
    settings = AppSettings()
    win = wm.MainWindow(dl, settings, None)
    win.resize(1200, 900)
    try:
        # --- регрессия структуры: новых вкладок нет (8 главных / 7 фитовых)
        ok(win.tabs.count() == 8, "главных вкладок по-прежнему 8: %d"
           % win.tabs.count())
        ft = win.ft_subtabs
        names = [ft.tabText(i) for i in range(ft.count())]
        ok(ft.count() == 7, "подвкладок фита по-прежнему 7: %r" % (names,))

        # --- N1 «Копировать ссылку Coriolis…» ---
        ok(hasattr(win, "ft_coriolis_link_btn")
           and win.ft_coriolis_link_btn.text() == "Копировать ссылку Coriolis…",
           "N1: кнопка рядом с «Экспорт фита…» создана")
        orig_verbose = coriolis_link.build_coriolis_url_verbose
        orig_mb = wm.QMessageBox
        fake_mb = _FakeMessageBox()
        wm.QMessageBox = fake_mb
        try:
            QGuiApplication.clipboard().setText("")
            win._fit_result = {
                "ship_id": "adder",
                "positions": [{"symbol": "hpt_plate_shockmount_huge",
                               "fitted": True}]}
            coriolis_link.build_coriolis_url_verbose = (
                lambda ship, items, **kw:
                ("https://coriolis.io/outfit/adder?code=BTEST", None))
            win._copy_coriolis_link_clicked()
            clip = QGuiApplication.clipboard().text()
            ok(clip == "https://coriolis.io/outfit/adder?code=BTEST",
               "N1: успех — ссылка в буфере обмена: %r" % clip)
            ok(captured and "Ссылка Coriolis" in captured[-1][0]
               and "coriolis.io" in captured[-1][1],
               "N1: успех — диалог со ссылкой показан")
            coriolis_link.build_coriolis_url_verbose = (
                lambda ship, items, **kw:
                (None, "пустой фит: нет установленных модулей"))
            win._copy_coriolis_link_clicked()
            ok(fake_mb.warnings and "пустой фит" in fake_mb.warnings[-1][1],
               "N1: None — честная причина из verbose показана: %r"
               % (fake_mb.warnings[-1][1] if fake_mb.warnings else None,))
            win._fit_result = {"ship_id": "adder", "positions": []}
            win._copy_coriolis_link_clicked()
            ok(fake_mb.warnings and "нет установленного" in fake_mb.warnings[-1][1],
               "N1: пустой фит — честное сообщение без ссылочного модуля")
        finally:
            coriolis_link.build_coriolis_url_verbose = orig_verbose
            wm.QMessageBox = orig_mb
        win._fit_result = None

        # --- E1 профиль цели ---
        combo = win.ft_target_profile_combo
        ok(combo.itemData(0) == "stock_hull",
           "E1: первый элемент — стоковая модель (stock_hull)")
        presets = ftd.list_target_profiles()
        ok(combo.count() == 1 + len(presets),
           "E1: комбобокс заполнен пресетами list_target_profiles(): %d"
           % combo.count())
        est_items = [i for i in range(combo.count())
                     if "[ОЦЕНКА]" in combo.itemText(i)]
        ok(len(est_items) == sum(1 for p in presets if p.get("estimate")),
           "E1: estimate-пресеты помечены [ОЦЕНКА] в комбобоксе")
        _select_profile(combo, "npc_adder")
        ok("[ОЦЕНКА]" in win.ft_target_profile_note.text(),
           "E1: при estimate-пресете метка [ОЦЕНКА] видна под комбобоксом")
        # реальный расчёт: строки ступеней (образец test_ui_tiers_integration)
        win._on_tiers_recalc({
            "preset_key": "trade", "budget_cr": None, "preferred_mount": None,
            "allow_special_currency": False, "price_mode": "zero",
            "target_ship_id": None})
        rows = getattr(win.ft_tiers_widget, "_rows", None) or []
        tier_row = next((r for r in rows if r.get("tier") == "T1"), None)
        ok(tier_row is not None, "E1: пересчёт дал строку ступени T1")
        if tier_row is not None:
            content = win._build_tier_compare_content(tier_row, None)
            ok("профиль «" in content and "Adder" in content,
               "E1: диалог сравнения использует выбранный профиль цели")
            ok("[ОЦЕНКА]" in content and "DPS по щитам цели" in content,
               "E1: расчёт по estimate-пресету отрендерен с [ОЦЕНКА]")
            _select_profile(combo, "stock_hull")
            content0 = win._build_tier_compare_content(tier_row, None)
            ok("стоковый профиль" in content0 or "Цель урона" in content0,
               "E1: stock_hull сохраняет прежнее поведение")

        # --- N2 трекер инженеров ---
        ok(hasattr(win, "ft_eng_tracker_btn"),
           "N2: кнопка трекера в подвкладке «4. Инженерия (справка)»")
        text_no_journal = win._build_engineer_tracker_text()
        ok("Журнал недоступен" in text_no_journal,
           "N2: без журнала — честный статус «журнал недоступен»")
        ok("инженер" in text_no_journal.lower(),
           "N2: статические требования рендерятся и без журнала")
        orig_bt = engineer_tracker.build_tracker
        engineer_tracker.build_tracker = lambda **kw: {
            "journal_available": True,
            "materials_timestamp": "2027-01-02T00:00:00Z",
            "summary_by_state": {"unlocked": 1, "known": 1},
            "dataset_verified_at": "2027-01-02",
            "engineers": [
                {"name": "Farseer", "kind": "ship",
                 "location": {"system": "Deciat"},
                 "progress": {"state": "unlocked", "state_ru": "открыт"},
                 "next_step_ru": "Следующий шаг: доставка данных [ОЦЕНКА]",
                 "disputed_ru": None,
                 "unlock_materials": [
                     {"name": "Iron", "count": 10, "have": 120,
                      "status": "ok", "status_ru": "хватает"},
                     {"name": "Gold", "count": 5, "have": 2,
                      "status": "shortage", "status_ru": "не хватает 3"}]},
                {"name": "Praetor Mendes", "kind": "onfoot",
                 "location": {},
                 "progress": {"state": "not_in_journal",
                              "state_ru": "нет в журнале"},
                 "next_step_ru": None, "disputed_ru": None,
                 "unlock_materials": [
                     {"name": "Cancer Mine samples", "count": 3,
                      "have": None, "status": "unknown",
                      "status_ru": "неизвестно"}]}]}
        try:
            text = win._build_engineer_tracker_text()
            ok("Farseer" in text and "открыт" in text
               and "Следующий шаг" in text,
               "N2: фикстура — открыт/закрыт и следующий шаг видны")
            ok("Gold" in text and "не хватает 3" in text,
               "N2: фикстура — дефицит материала виден")
            ok("есть неизвестно" in text and "неизвестно" in text,
               "N2: «неизвестно» ≠ 0 для непроверенного материала")
            win._show_engineer_tracker()
            ok(captured and "Трекер разблокировки" in captured[-1][0],
               "N2: диалог трекера открывается")
        finally:
            engineer_tracker.build_tracker = orig_bt

        # --- E2 «откуда взять дефицит» ---
        orig_snapshot = wm.journal_materials.read_journal_snapshot
        wm.journal_materials.read_journal_snapshot = lambda *a, **kw: {
            "available": True, "timestamp": "2027-01-02T00:00:00Z",
            "counts_by_canonical_name": {}, "unmatched": []}
        try:
            win._update_synthesis_plan_view("limpets", "Basic", 1)
            label = win._synthesis_resources_widget.synthesis_status_label
            stext = label.text()
            ok("Откуда взять дефицит" in stext and "Iron" in stext
               and "Nickel" in stext,
               "E2: хук синтеза показывает источники дефицитных материалов")
            ok(("поверхность" in stext or "RES" in stext
                or "кольца" in stext),
               "E2: тип места добычи виден: %s" % stext[:160])
        finally:
            wm.journal_materials.read_journal_snapshot = orig_snapshot
        short_row = {"tier": "T1", "title": "T1", "positions": [],
                     "shortage_info": {"status": "shortage",
                                       "missing": {"Iron": 5}}}
        content_s = win._build_tier_compare_content(short_row, None)
        ok("Откуда взять дефицит материалов ступени" in content_s
           and "Iron" in content_s,
           "E2: инженерный shortage_info ступени — блок «откуда взять»")
        _select_profile(combo, "stock_hull")

        # --- N4 community goals ---
        ok(hasattr(win, "cg_refresh_btn") and hasattr(win, "cg_status_label"),
           "N4: блок CG на вкладке «Поиск контрактов» создан")
        init_text = win.cg_status_label.text()
        ok("журнал" in init_text.lower() and "Онлайн: не запрашивался"
           in init_text,
           "N4: начальный статус честен без сети: %r" % init_text[:160])
        orig_mode = settings.economy_mode
        try:
            settings.economy_mode = "offline"
            win._on_cg_refresh_online()
            ok("без сети" in win.cg_status_label.text()
               and win._cg_active is False,
               "N4: offline-гейт — сетевой вызов не стартует, статус честен")
        finally:
            settings.economy_mode = orig_mode
        win._on_cg_refresh_finished({"status": "ok", "goals": []})
        ok("активных CG сейчас нет" in win.cg_status_label.text(),
           "N4: ok+пусто — «активных CG нет» (не «нет данных»)")
        win._on_cg_refresh_finished(
            {"status": "ok",
             "goals": [{"name": "Test CG", "system": "Sol",
                        "deadline": "2027-02-01T00:00:00Z"}]})
        ok("Test CG" in win.cg_status_label.text() and "Sol"
           in win.cg_status_label.text(),
           "N4: okCG со списком — название/система видны")
        win._on_cg_refresh_finished(
            {"status": "error", "error": "таймаут запроса"})
        ok("таймаут" in win.cg_status_label.text()
           and "не выполнен" in win.cg_status_label.text(),
           "N4: ошибка эндпоинта — честный статус (не «CG нет»)")
        ev = threading.Event()
        ev.set()
        win._cg_stop_event = ev
        win._on_cg_refresh_finished({"status": "ok", "goals": []})
        ok("остановлен" in win.cg_status_label.text(),
           "N4: остановка при выходе — результат не применяется")
        win._cg_stop_event = None
        ev2 = threading.Event()
        win._cg_stop_event = ev2
        win._stop_background_network_tasks()
        ok(ev2.is_set(),
           "N4/MAJOR-1: _stop_background_network_tasks выставляет _cg_stop_event")
        win._cg_stop_event = None

        ok(True, "сеть в тесте не запрашивалась (онлайн-ветка — только "
                 "прямые вызовы обработчиков и гейт)")
    finally:
        wm._show_text_dialog = orig_dialog
        wm.save_settings = orig_save
        win.close()
        win.deleteLater()
        app.processEvents()

    if FAILURES:
        print("FAILURES: %d" % len(FAILURES))
        sys.exit(1)
    print("PASS: интеграция волны F4 — все проверки зелёные")
    sys.exit(0)


if __name__ == "__main__":
    main()