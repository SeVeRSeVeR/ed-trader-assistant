"""app/tests/test_wm6_window_texts.py — волна WM6-B (петля 04 §5): текстовые
находки в app/window.py + откат сбоя реестра автозапуска.

Срез-основа: 0a7b61c852470fb0f7615d86606b9e80ca32bc2a.

Находки (вердикт ГЧ, отчёт _expert_reports/night30-wm6b-report.md):
  1. P1 — пустая страница после онлайн-проверки (scope-ветка):
     (A) текст упоминает петли сервера, но исполнимого пути к ним нет
         (кнопка «Показать петли сервера» на пустой странице отсутствует)
         — требуется честная формулировка о недоступности пути;
     (B) условие замены текста парсилось по собственному тексту пустой
         страницы («автоматически») — текст ожидания N-12 («…дождитесь
         онлайн-проверки…», без слова «автоматически») оставался НЕЗАМЕНЁННЫМ
         после завершения проверки (устаревшее обещание).
  2. P2 — дубль числа в плашке покрытия: «Покрытие текущей выдачи: 0 из
     1 1 система со свежими ценами» (plural() УЖЕ содержит число; скриншот
     пользователя 30.12).
  3. P2 — дубль числа в «Источник: локальная база данных — 5 5 станций»
     (пятый call-site семьи фикса bec9d2f — ветка v1/eddb пропущена).
  4. P2 — «возраст до неизвестен»: висячий предлог «до» при неизвестном
     возрасте (ср. канон «возраст неизвестен», _offline_age_note).
  5. (жёсткое правило 7, вторая половина P0) — _toggle_autostart: ветка
     сбоя реестра except OSError расширена до except Exception — ЛЮБОЙ сбой
     откатывается и не даёт тихой лжи; порядок вызовов НЕ переворочен
     (DEF-015).

Красный ДО: прогон на срезе 0a7b61c — лог _scratch/night30-wm6b/red.log.
Зелёный ПОСЛЕ: лог _scratch/night30-wm6b/green.log.

Изоляция: офлайн, без сети; ED_TRADER_USER_DATA/ED_JOURNAL_DIR —
_scratch/night30-wm6b/profiles (setdefault ДО импорта app); реестр Windows
НЕ пишется (autostart.enable подменён); knowledge/ed.db — только чтение;
реальные %LOCALAPPDATA% не трогаются.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python -m pytest app/tests/test_wm6_window_texts.py -q
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Изоляция (жёсткое правило 4): профиль — в _scratch/night30-wm6b/profiles.
_ROOT0 = Path(__file__).resolve().parents[2]
_PROF = _ROOT0 / "_scratch" / "night30-wm6b" / "profiles" / "wm6b_texts"
_PROF.mkdir(parents=True, exist_ok=True)
_JD = _PROF / "journal"
_JD.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_TRADER_USER_DATA", str(_PROF))
os.environ.setdefault("ED_JOURNAL_DIR", str(_JD))

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app" / "tests"))

from test_quick_activity_pairing import (  # noqa: E402
    _FakeWorker, _make_win, check)

# Дубль числа: «1 1», «5 5» — одно и то же число дважды подряд.
_DUP = re.compile(r"\b(\d+)\s+\1\b")


def _qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _fake_offer(symbol: str = "Gold", buy_sys: str = "Vafthruva",
                sell_sys: str = "Wailtsu"):
    class _O:
        pass

    o = _O()
    o.commodity_name = symbol
    o.symbol = symbol
    o.category = "Metals"
    o.contraband = "ok"
    o.buy_system_name = buy_sys
    o.buy_station_name = "Gentle Platform"
    o.sell_system_name = sell_sys
    o.sell_station_name = "Barreiros Depot"
    o.margin_pct = 30.0
    o.volume_t = 2
    o.profit_cr = 1000
    o.hops = 1
    o.distance_ly = 2.6
    o.time_min = 5.0
    o.cr_per_h = 12000.0
    o.data_age_h = 1.0
    o.age_flag = "fresh"
    return o


# ------------------------------------------------- находка 2: покрытие выдачи


def test_coverage_label_no_double_count():
    """P2 (санкция ГЧ): плашка покрытия НЕ дублирует число («0 из 1 1
    система» -> «0 из 1 системы»); хвост «; N система/системы/систем
    старее» грамматичен для older=1/2-4/5+."""
    win, app = _make_win()
    try:
        from app.window import _RegionRow

        def row(sell_sys: str, age_h: float):
            o = _fake_offer("Gold", "BuySys", sell_sys)
            o.data_age_h = age_h
            o.age_flag = "fresh" if age_h < 6.0 else "stale"
            return _RegionRow(o, 100, 200)

        # (a) total=1, свежая — ровно дефект скриншота 30.12 («1 из 1 1
        # система») — число ОДИН раз, род верен (из одной СИСТЕМЫ).
        win._populate_region_results([row("SysA", 1.0)])
        text = win.region_coverage_label.text()
        check("1 из 1 системы" in text,
              "total=1: «1 из 1 системы» (дубль устранён): %r" % text)
        check(not _DUP.search(text), "total=1: число НЕ дублируется: %r" % text)
        # (b) total=3, все свежие — «3 из 3 3 системы» -> «3 из 3 систем»
        # (из трёх СИСТЕМ — родительный падеж после «из»).
        win._populate_region_results([row("S1", 1.0), row("S2", 2.0),
                                      row("S3", 3.0)])
        text = win.region_coverage_label.text()
        check("3 из 3 систем" in text,
              "total=3: «3 из 3 систем»: %r" % text)
        check(not _DUP.search(text), "total=3: число НЕ дублируется: %r" % text)
        # (c) older=1: «; 1 система старее» (plural() без числа слева — дубля нет).
        win._populate_region_results([row("S1", 1.0), row("S2", 10.0)])
        text = win.region_coverage_label.text()
        check("1 из 2 систем" in text and "; 1 система старее" in text,
              "older=1: «1 из 2 систем…; 1 система старее»: %r" % text)
        check(not _DUP.search(text), "older=1: число НЕ дублируется: %r" % text)
        # (d) older=3 (2-4): «; 3 системы старее».
        win._populate_region_results([row("S1", 1.0), row("S2", 10.0),
                                      row("S3", 11.0), row("S4", 12.0)])
        text = win.region_coverage_label.text()
        check("1 из 4 систем" in text and "; 3 системы старее" in text,
              "older=3: «1 из 4 систем…; 3 системы старее»: %r" % text)
        check(not _DUP.search(text), "older=3: число НЕ дублируется: %r" % text)
        # (e) older=5 (5+): «; 5 систем старее».
        win._populate_region_results([row("S1", 1.0), row("S2", 10.0),
                                      row("S3", 11.0), row("S4", 12.0),
                                      row("S5", 13.0), row("S6", 14.0)])
        text = win.region_coverage_label.text()
        check("1 из 6 систем" in text and "; 5 систем старее" in text,
              "older=5: «1 из 6 систем…; 5 систем старее»: %r" % text)
        check(not _DUP.search(text), "older=5: число НЕ дублируется: %r" % text)
    finally:
        win.close()


# ------------------------------------------------- находка 3: «Источник:» v1


def test_v1_source_note_no_double_count():
    """P2 (санкция ГЧ): «Источник: локальная база данных» ветки v1/eddb —
    число ОДИН раз («— 5 станций», не «— 5 5 станций»); склонение верное
    для 1 и 5 (фикс bec9d2f починил 4 ветки _source_note_for_cache —
    этот пятый call-site был пропущен)."""
    import app.window as wm
    from app.data_layer import StationInfo
    win, app = _make_win()
    try:
        sys_id = win.system_combo.currentData()

        def fake_stations(n: int):
            return [StationInfo(
                station_id=i, system_id64=sys_id,
                station_name="Станция %d" % i, station_type="Orbis",
                pads_large=True, pads_medium=True, pads_small=True,
                market_update_time=None, update_time_valid=False,
                data_date=None, source="test", verified_at=None)
                for i in range(1, n + 1)]

        from PySide6.QtCore import QRunnable, QObject, Signal

        class _FakeSearch(QRunnable, QObject):
            finished = Signal(object)
            unknown_pad_names = []

            def __init__(self, rows, cfg, stations, pad_filter):
                super().__init__()
                QObject.__init__(self)
                self.stations = stations

            def run(self):
                pass  # воркер не выполняется — сеть/поток не трогаем

        with mock.patch.object(wm, "SearchWorker", _FakeSearch):
            win._data.get_stations = lambda *a, **k: fake_stations(5)
            win.run_search()
        note5 = str((win._v1_search_ctx or {}).get("source_note") or "")
        check(note5 == "Источник: локальная база данных — 5 станций",
              "5 станций: дубль устранён, дословно: %r" % note5)
        check(not _DUP.search(note5), "5 станций: число НЕ дублируется: %r"
              % note5)

        win._search_running = False
        with mock.patch.object(wm, "SearchWorker", _FakeSearch):
            win._data.get_stations = lambda *a, **k: fake_stations(1)
            win.run_search()
        note1 = str((win._v1_search_ctx or {}).get("source_note") or "")
        check(note1 == "Источник: локальная база данных — 1 станция",
              "1 станция: дубль устранён, дословно: %r" % note1)
        check(not _DUP.search(note1), "1 станция: число НЕ дублируется: %r"
              % note1)
    finally:
        win.close()


# ------------------------------------------------- находка 1: пустая страница


def test_empty_page_stale_awaiting_replaced():
    """P1 (находка 1B): текст ожидания N-12 («…дождитесь онлайн-проверки…»,
    БЕЗ слова «автоматически») — после завершения онлайн-проверки
    ЗАМЕНЯЕТСЯ честным текстом о текущем состоянии. Условие замены —
    явный признак ожидания, а не парсинг собственного текста."""
    import app.window as wm
    win, app = _make_win()
    fake = _FakeWorker.make()
    try:
        win.region_radius_spin.setValue(10.0)
        win._quick_seq = 1
        win._quick_token = win._search_token
        win._search_t0 = None
        win._region_area_mode = "anchor"
        win._region_offers = []
        win._v2_search_ctx = {"area_mode": "anchor", "only_anchor": False}
        win.states.setCurrentWidget(win._empty_page)
        # Реальный путь установки текста ожидания: _on_hybrid_cache_read
        # с cache=None (N-12) — текст БЕЗ слова «автоматически».
        with mock.patch.object(wm, "QuickCheckWorker", fake):
            win._hybrid_read_ctx = {
                "anchor": "HIP 97950", "radius": 10.0, "only_anchor": False,
                "cfg": win._v2_cfg_from_form(10.0),
                "area_mode": "anchor", "area_jumps": 3, "ttl_s": 600.0,
                "token": win._search_token}
            win._quick_running = False
            win._quick_seq += 1
            win._on_hybrid_cache_read(
                {"seq": win._quick_seq, "cache": None, "age_h": None,
                 "unknown_n": 0, "fresh": None})
            app.processEvents()
        win._quick_mode_snapshot = win._economy_mode()
        label0 = win._empty_label.text()
        check("дождитесь онлайн-проверки" in label0,
              "преусловие: текст ожидания N-12 установлен: %r" % label0[:160])
        check("автоматически" not in label0,
              "преусловие: в тексте ожидания НЕТ «автоматически»: %r"
              % label0[:160])
        loop_offer = _fake_offer("Silver", "Wailtsu", "Col 285 Sector")
        with mock.patch.object(
                wm.quick_check, "normalize_loops",
                lambda items, cfg, **kw: {
                    "loops": [], "rows": [(loop_offer, 100, 200)]}):
            win._on_quick_check_finished(
                {"seq": win._quick_seq, "status": "ok", "loops_items": [{}],
                 "detail": "", "stations_ok": 0, "stations_attempted": 0,
                 "verify_requested": 0, "verify_note": ""})
        app.processEvents()
        label = win._empty_label.text()
        check("дождитесь онлайн-проверки" not in label,
              "устаревшее обещание ожидания СНЯТО после финала: %r"
              % label[:200])
        check("завершена" in label.lower(),
              "текст описывает ТЕКУЩЕЕ состояние (проверка завершена): %r"
              % label[:200])
        check("автоматически" not in label,
              "без обещаний будущего: %r" % label[:200])
    finally:
        win.close()


def test_empty_page_loops_honest_path():
    """P1 (находка 1A): текст пустой страницы упоминает петли — исполнимый
    путь на пустой странице отсутствует, значит обязана быть ЧЕСТНАЯ
    формулировка о недоступности пути (иначе — обещание без действия)."""
    import app.window as wm
    win, app = _make_win()
    try:
        win.region_radius_spin.setValue(10.0)
        win._quick_mode_snapshot = win._economy_mode()
        win._quick_seq = 1
        win._quick_token = win._search_token
        win._search_t0 = None
        win._region_area_mode = "anchor"
        win._region_offers = []
        win._v2_search_ctx = {"area_mode": "anchor", "only_anchor": False}
        win.states.setCurrentWidget(win._empty_page)
        # Промежуточное состояние: фаза 0 пуста, фаза 1 ещё шла.
        win._show_region_searching_empty("HIP 97950")
        check("автоматически" in win._empty_label.text(),
              "преусловие: обещание «автоматически» на пустой странице")
        loop_offer = _fake_offer("Silver", "Wailtsu", "Col 285 Sector")
        with mock.patch.object(
                wm.quick_check, "normalize_loops",
                lambda items, cfg, **kw: {
                    "loops": [], "rows": [(loop_offer, 100, 200)]}):
            win._on_quick_check_finished(
                {"seq": 1, "status": "ok", "loops_items": [{}],
                 "detail": "", "stations_ok": 0, "stations_attempted": 0,
                 "verify_requested": 0, "verify_note": ""})
        app.processEvents()
        label = win._empty_label.text()
        low = label.lower()
        check("завершена" in low,
              "текст описывает ТЕКУЩЕЕ состояние: %r" % label[:200])
        check("автоматически" not in label,
              "без обещаний будущего: %r" % label[:200])
        check("найдено" in low,
              "число петель сервера названо: %r" % label[:200])
        if "петл" in low:
            # Упоминание петель без исполнимого пути (кнопки на пустой
            # странице нет) допустимо ТОЛЬКО с честной формулировкой.
            check(("нельзя" in low) or ("недоступн" in low),
                  "упоминание петель — с честной формулировкой о недоступности "
                  "пути в этом состоянии: %r" % label[:240])
    finally:
        win.close()


# ------------------------------------------------- находка 4: «до неизвестен»


def test_age_unknown_no_dangling_preposition():
    """P2 (находка 4): при неизвестном возрасте — «возраст неизвестен»
    БЕЗ висячего предлога «до» (канон _offline_age_note); известный возраст
    — прежние формулировки НЕ изменены (золотое)."""
    import app.window as wm
    from app.window import _RegionRow
    win, app = _make_win()
    try:
        # (a) серая метка фазы 0 (_fast_age_note_text).
        txt = win._fast_age_note_text(None, 0)
        check("до неизвестен" not in txt,
              "метка фазы 0: без висячего «до»: %r" % txt)
        check("возраст неизвестен" in txt,
              "метка фазы 0: честная формулировка: %r" % txt)
        txt_u = win._fast_age_note_text(None, 3)
        check("до неизвестен" not in txt_u
              and "возраст неизвестен" in txt_u
              and "у 3 станции время рынка неизвестно" in txt_u,
              "метка фазы 0 + неизвестные станции: %r" % txt_u)
        # золотое: известный возраст — формулировка НЕ изменена (предложение 12
        # отчёта 06: десятичный разделитель — ЗАПЯТАЯ, канон app/ui_format).
        check(win._fast_age_note_text(1.0, 0)
              == "Сохранённые данные, возраст до 1,0 ч",
              "известный возраст — прежняя формулировка (запятая): %r"
              % win._fast_age_note_text(1.0, 0))
        # (b) плашка 1 (error-итог) при неизвестном возрасте.
        win._quick_mode_snapshot = win._economy_mode()
        win._quick_seq = 1
        win._quick_token = win._search_token
        win._search_t0 = None
        win._region_area_mode = "anchor"
        row0 = _RegionRow(_fake_offer("Gold"), 46000, 48000)
        win._region_offers = [row0]
        win._populate_region_results([row0])
        win.states.setCurrentWidget(win._region_results_page)
        with mock.patch.object(wm.quick_check, "fast_overall_age_h",
                               lambda: (None, 2)):
            win._on_quick_check_finished(
                {"seq": 1, "status": "error",
                 "detail": "URLError: нет сети (мок)", "loops_items": []})
        plate = win.quick_plate_label.text()
        check("до неизвестен" not in plate,
              "плашка 1: без висячего «до»: %r" % plate[:200])
        check("возраст неизвестен" in plate,
              "плашка 1: честная формулировка: %r" % plate[:200])
        # золотое: известный возраст — «возраст до X» сохранён.
        with mock.patch.object(wm.quick_check, "fast_overall_age_h",
                               lambda: (2.0, 0)):
            win._on_quick_check_finished(
                {"seq": win._quick_seq, "status": "error",
                 "detail": "URLError: нет сети (мок)", "loops_items": []})
        plate2 = win.quick_plate_label.text()
        check("возраст до 2,0 ч" in plate2,
              "известный возраст — «возраст до 2,0 ч»: %r" % plate2[:200])
    finally:
        win.close()


def test_partial_and_phase0_notes_no_dangling_preposition():
    """P2 (находка 4, продолжение): partial-плашка («Остальные — из базы
    (…)») и заметка чтения кэша фазы 0 — без висячего «до неизвестен»."""
    import app.window as wm
    from app.window import _RegionRow
    win, app = _make_win()
    try:
        # (c) partial-текст scope-ветки при неизвестном общем возрасте.
        win.region_radius_spin.setValue(10.0)
        win._quick_mode_snapshot = win._economy_mode()
        win._quick_seq = 1
        win._quick_token = win._search_token
        win._search_t0 = None
        win._region_area_mode = "anchor"
        row0 = _RegionRow(_fake_offer("Gold"), 46000, 48000)
        win._region_offers = [row0]
        win._populate_region_results([row0])
        win.states.setCurrentWidget(win._region_results_page)
        loop_offer = _fake_offer("Silver", "Wailtsu", "Col 285 Sector")
        with mock.patch.object(
                wm.quick_check, "normalize_loops",
                lambda items, cfg, **kw: {
                    "loops": [], "rows": [(loop_offer, 100, 200)]}), \
                mock.patch.object(wm.quick_check, "fast_overall_age_h",
                                  lambda: (None, 0)):
            win._on_quick_check_finished(
                {"seq": 1, "status": "ok", "loops_items": [{}],
                 "detail": "", "stations_ok": 0, "stations_attempted": 2,
                 "verify_requested": 3, "verify_note": ""})
        app.processEvents()
        plate = win.quick_plate_label.text()
        check("до неизвестен" not in plate,
              "partial-плашка: без висячего «до»: %r" % plate[:240])
        check("(возраст неизвестен)" in plate,
              "partial-плашка: честная формулировка: %r" % plate[:240])
    finally:
        win.close()

    # (d) заметка после чтения кэша фазы 0 (age_h=None) — отдельное окно.
    win2, app2 = _make_win()
    try:
        from PySide6.QtCore import QRunnable, QObject, Signal

        class _FakeFast(QRunnable, QObject):
            finished = Signal(object)

            def __init__(self, *a, **kw):
                super().__init__()
                QObject.__init__(self)

            def run(self):
                pass

        import app.window as wm2
        win2._quick_mode_snapshot = "hybrid"
        win2._hybrid_read_ctx = {
            "anchor": "HIP 97950", "radius": 10.0, "only_anchor": True,
            "area_mode": "anchor", "area_jumps": 3, "cfg": object()}
        win2._quick_seq = 7
        with mock.patch.object(wm2, "RegionCacheReadWorker",
                               _FakeFast), \
                mock.patch.object(wm2, "FastLocalWorker", _FakeFast):
            started = win2._start_phase0_price_refresh(
                {"persisted": {"markets": 4}, "stations_ok": 5}, "")
            check(started is True, "преусловие: чтение кэша фазы 0 стартовало")
            win2._on_phase0_refresh_read(
                {"seq": 7, "cache": {"systems": []}, "age_h": None,
                 "unknown_n": 0})
        note = win2._quick_age_note
        check("до неизвестен" not in note,
              "заметка фазы 0: без висячего «до»: %r" % note[:200])
        check("возраст рынков неизвестен" in note,
              "заметка фазы 0: честная формулировка: %r" % note[:200])
    finally:
        win2.close()


# ------------------------------------------------- жёсткое правило 7: откат


def test_autostart_registry_failure_any_exception_rolls_back():
    """Жёсткое правило 7 (вторая половина P0): _toggle_autostart — любой
    сбой реестра (не только OSError, напр. RuntimeError) откатывает
    память+чекбокс+файл и показывает предупреждение (тихой лжи нет);
    порядок вызовов save -> enable НЕ переворочен (DEF-015). Реестр
    Windows НЕ пишется: autostart.enable подменён (образец
    test_autostart_disk_sync.py)."""
    from PySide6.QtWidgets import QApplication, QMessageBox
    import app.autostart as autostart
    import app.window as wm
    from app.settings import default_settings
    from test_ui_smoke import FakeDataLayer

    app = QApplication.instance() or QApplication([])
    s = default_settings()
    s.player_system = "HIP 97950"
    s.close_to_tray = False
    win = wm.MainWindow(FakeDataLayer(), s, None)
    app.processEvents()
    td = tempfile.mkdtemp(prefix="ed_wm6b_auto_")
    try:
        chk = win.set_autostart_chk
        check(bool(chk.isChecked()) is False,
              "дефолт автозапуска выключен (settings False)")
        disk_file = Path(td) / "settings.json"
        order: list = []

        def spy_save(st, path=None):
            order.append("save_settings")
            disk_file.write_text(
                json.dumps({"autostart_with_windows":
                            bool(st.autostart_with_windows)}),
                encoding="utf-8")

        def fake_enable(*a, **kw):
            order.append("autostart.enable")
            raise RuntimeError("мок-реестр: сбой НЕ-OSError")

        modals: list = []
        propagated: list = []
        with mock.patch.object(wm, "save_settings", spy_save), \
                mock.patch.object(autostart, "enable", fake_enable), \
                mock.patch.object(QMessageBox, "warning",
                                  lambda *a, **k: modals.append(a)):
            try:
                win._toggle_autostart(True)
            except Exception as exc:  # noqa: BLE001 — красный ДО: провал наверх
                propagated.append(exc)
        check(not propagated,
              "сбой реестра НЕ проваливается наверх (откат внутри слота): %r"
              % (repr(propagated[0]) if propagated else None,))
        check(bool(chk.isChecked()) is False, "чекбокс откатан")
        check(s.autostart_with_windows is False, "память откатана")
        disk = json.loads(disk_file.read_text(encoding="utf-8"))
        check(disk.get("autostart_with_windows") is False,
              "диск откатан компенсным save (диск консистентен с памятью): %r"
              % disk)
        check(bool(modals), "предупреждение показано (тихой лжи нет)")
        check(order[:2] == ["save_settings", "autostart.enable"],
              "порядок вызовов НЕ переворочен (DEF-015): %r" % order)
    finally:
        win.close()
        shutil.rmtree(td, ignore_errors=True)


def main() -> int:
    _qapp()
    test_coverage_label_no_double_count()
    test_v1_source_note_no_double_count()
    test_empty_page_stale_awaiting_replaced()
    test_empty_page_loops_honest_path()
    test_age_unknown_no_dangling_preposition()
    test_partial_and_phase0_notes_no_dangling_preposition()
    test_autostart_registry_failure_any_exception_rolls_back()
    import test_quick_activity_pairing as _nbr
    print("OK test_wm6_window_texts: %d checks" % _nbr.CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())