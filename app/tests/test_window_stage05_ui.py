"""Этап 05, волна W: UI-контракт вердикта 05-sync-economy-trust (§4, §5, §11.2).

Покрытие:
  1. Кнопка «Быстро обновить цены (у якоря)»: существование/дословный текст,
     запуск через существующий quick_check.run_quick_check (мок), якорь/радиус
     из полей региона, текст успеха/ошибки, баллун трея;
  2. Взаимная блокировка busy (_quick_running/_region_sync_running/
     _route_refresh_running) ДО запуска + _fast_manual_running в гейтах
     sync_region()/_start_sync();
  3. Разблокировка кнопки ВСЕГДА: успех, error-статус и ИСКЛЮЧЕНИЕ воркера
     (инвариант 6); смена режима во время прогона — результат не применяется;
  4. Offline-политика (§4.3 «Только сохранённые данные (без сети)» = 0 сети):
     все явные сетевые кнопки disabled с единым тултипом, defense-in-depth
     гейты sync_region()/_start_sync()/_fast_manual_clicked();
  5. «Детали» строки fast_economy при «нет данных» — непустое пояснение (§4.1);
     контракт «Детали» при error: причина первой, одна строка, <=300 (§2.1);
  6. Кнопка «Собрать диагностику…» (§5): мок getSaveFileName, разблокировка
     при ИСКЛЮЧЕНИИ сбора (мок diagnostics.collect_diagnostics), текст успеха
     с путём, БЕЗ QDesktopServices (анкор по исходнику);
  7. Дословные тексты кнопок/тултипов и отсутствие внутренних кодов.

Сеть не используется: quick_check.run_quick_check и diagnostics — моки.
Запуск из корня проекта:
    python app/tests/test_window_stage05_ui.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_stage05_ui_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _same_after_denorm(live: str, expected: str) -> bool:
    """Сравнение тултипа ПОСЛЕ снятия нормализации (образец §3.3 вердикта
    08, этап 08): нормализатор вставляет ZWSP/переносы — они не несут
    смысла; сравнение с исходной строкой сохраняет смысл проверки
    («тултип = дословный текст», без потерь символов)."""
    return (live.replace("\u200b", "").replace("\n", "")
            == expected.replace("\u200b", "").replace("\n", ""))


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
    return win, app


def _pump(app, cond, timeout=10.0):
    """Прокачать цикл событий до условия (воркеры — в QThreadPool)."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return bool(cond())


def _tray_log(win):
    msgs = []
    win.region_tray_message.connect(
        lambda title, text: msgs.append((title, text)))
    return msgs


class _StubQuickCheck:
    """Мок quick_check.run_quick_check: запись вызовов, готовый результат /
    исключение / блокировка до release."""

    def __init__(self, result=None, exc=None, block=None):
        self.calls = []
        self.result = result if result is not None else {
            "status": "ok", "stations_ok": 3, "detail": ""}
        self.exc = exc
        self.block = block

    def __call__(self, settings, within_ly, requires_large_pad=False,
                 anchor_system=None):
        self.calls.append({"within_ly": float(within_ly),
                           "anchor": anchor_system,
                           "requires_large_pad": requires_large_pad})
        if self.block is not None:
            self.block.wait(10)
        if self.exc is not None:
            raise self.exc
        return dict(self.result)


class _FakeDiagnostics:
    """Мок app.diagnostics (сигнатура §8.1 вердикта 05): запись kwargs
    collect_diagnostics; режим 'raise' — исключение сбора."""

    def __init__(self, mode="ok"):
        self.mode = mode
        self.calls = []

    def collect_diagnostics(self, **kwargs):
        self.calls.append(kwargs)
        if self.mode == "raise":
            raise RuntimeError("тест: запись zip невозможна")
        return {"app_version": "1.0.0", "notes": []}

    def default_zip_name(self):
        return "ed-diagnostics-20261229-0530-v1.0.0.zip"


def _patch_quick_check(stub):
    import app.window as w
    orig = w.quick_check.run_quick_check
    w.quick_check.run_quick_check = stub
    return orig


def _restore_quick_check(orig):
    import app.window as w
    w.quick_check.run_quick_check = orig


def _inject_diagnostics(fake):
    """Подмена app.diagnostics (модуль пишет параллельный исполнитель D):
    sys.modules + атрибут пакета + статический handle окна."""
    import app as app_pkg
    import app.window as w
    saved = (sys.modules.get("app.diagnostics"),
             getattr(app_pkg, "diagnostics", None),
             w._diagnostics_module)
    sys.modules["app.diagnostics"] = fake
    app_pkg.diagnostics = fake
    w._diagnostics_module = fake
    return saved


def _restore_diagnostics(saved):
    import app as app_pkg
    import app.window as w
    mod, attr, wnd = saved
    if mod is None:
        sys.modules.pop("app.diagnostics", None)
    else:
        sys.modules["app.diagnostics"] = mod
    if attr is None:
        try:
            del app_pkg.diagnostics
        except AttributeError:
            pass
    else:
        app_pkg.diagnostics = attr
    w._diagnostics_module = wnd


def _patch_save_dialog(path):
    """Мок QFileDialog.getSaveFileName -> (path, фильтр)."""
    import app.window as w
    orig = w.QFileDialog.getSaveFileName
    w.QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (path, "Архив (*.zip)"))
    return orig


def _row_of(win, label):
    for r in range(win.sync_table.rowCount()):
        if win.sync_table.item(r, 0).text() == label:
            return r
    return None


# ---------------------------------------------------------------- 1. запуск


def test_fast_button_exists_and_clickable():
    """§4.2: кнопка существует с дословным именем; клик спавнит воркер
    существующего пути (мок run_quick_check); якорь/радиус — из полей
    региона; успех — дословный текст + баллун трея."""
    from app.window import FAST_MANUAL_TIP
    win, app = _make_win()
    stub = _StubQuickCheck(result={"status": "ok", "stations_ok": 3})
    orig = _patch_quick_check(stub)
    try:
        check(win.fast_manual_btn.text() == "Быстро обновить цены (у якоря)",
              "дословное имя кнопки: %r" % win.fast_manual_btn.text())
        check(_same_after_denorm(win.fast_manual_btn.toolTip(),
                                 FAST_MANUAL_TIP),
              "тултип кнопки = дословный текст вердикта (после снятия "
              "нормализации, §3.3)")
        check(win.fast_manual_btn.isEnabled(), "в hybrid кнопка активна")
        win.sync_region_anchor_combo.setCurrentText("HIP 97950")
        win.sync_region_radius_spin.setValue(15)
        msgs = _tray_log(win)
        win.fast_manual_btn.click()
        check(_pump(app, lambda: bool(stub.calls)
                    and not win._fast_manual_running),
              "воркер завершился")
        check(len(stub.calls) == 1, "ровно один запуск")
        check(stub.calls[0]["anchor"] == "HIP 97950",
              "якорь из комбо региона: %r" % stub.calls[0]["anchor"])
        check(stub.calls[0]["within_ly"] == 15.0,
              "радиус из спинбокса региона: %r" % stub.calls[0]["within_ly"])
        txt = win.sync_status_label.text()
        check(txt.startswith("Быстрое обновление цен завершено: 3 станции "
                             "от «HIP 97950»"),
              "дословный текст успеха: %r" % txt)
        check(msgs and msgs[-1][1].startswith("Быстрое обновление цен "
                                              "завершено"),
              "баллун трея: %r" % (msgs[-1:] ,))
        check(not win._fast_manual_running, "флаг сброшен")
        check(win.fast_manual_btn.isEnabled(), "кнопка разблокирована")
    finally:
        _restore_quick_check(orig)
        win.close()


def test_fast_button_row_order():
    """§4.2/§5 п.1: правый ряд панели — порядок «Быстро обновить цены
    (у якоря)» -> «Собрать диагностику…» -> «Обновить статусы» (анкор по
    исходнику _build_sync_tab: addWidget в этом порядке)."""
    import inspect
    import app.window as w
    src = inspect.getsource(w.MainWindow._build_sync_tab)
    i_fast = src.find("Быстро обновить цены (у якоря)")
    i_diag = src.find("Собрать диагностику…")
    i_refresh = src.find("Обновить статусы")
    check(0 <= i_fast < i_diag < i_refresh,
          "порядок кнопок правого ряда: fast=%d diag=%d refresh=%d"
          % (i_fast, i_diag, i_refresh))


# ---------------------------------------------------------------- 2. busy


def test_fast_button_disabled_while_running():
    """§4.2: на время прогона кнопка И региональные кнопки disabled;
    финал разблокирует ВСЕГДА."""
    win, app = _make_win()
    release = threading.Event()
    stub = _StubQuickCheck(block=release,
                           result={"status": "ok", "stations_ok": 1})
    orig = _patch_quick_check(stub)
    try:
        win.sync_region_anchor_combo.setCurrentText("HIP 97950")
        win.fast_manual_btn.click()
        check(_pump(app, lambda: win._fast_manual_running),
              "прогон запущен")
        check(not win.fast_manual_btn.isEnabled(),
              "fast-кнопка disabled на время работы")
        check(not win.sync_region_tab_btn.isEnabled(),
              "региональная кнопка disabled на время прогона")
        check(not win.sync_region_refresh_btn.isEnabled(),
              "кнопка принудительного обновления disabled")
        check(not win.econ_from_pos_btn.isEnabled(),
              "«Экономика от текущей точки» disabled")
        release.set()
        check(_pump(app, lambda: not win._fast_manual_running),
              "прогон завершён")
        check(win.fast_manual_btn.isEnabled(), "разблокировка ВСЕГДА")
        check(win.sync_region_tab_btn.isEnabled(),
              "региональные кнопки разблокированы")
    finally:
        release.set()
        _restore_quick_check(orig)
        win.close()


def test_fast_button_mutual_exclusion():
    """§4.2: при занятых других сетевых задачах НЕ запускаемся — статус
    «Дождитесь завершения текущей синхронизации или поиска…»."""
    from app.window import NETWORK_BUSY_TEXT
    win, app = _make_win()
    stub = _StubQuickCheck()
    orig = _patch_quick_check(stub)
    try:
        for flag in ("_quick_running", "_region_sync_running",
                     "_region_running", "_route_refresh_running"):
            setattr(win, flag, True)
            win._fast_manual_clicked()
            app.processEvents()
            check(not stub.calls, "запуска не было при %s=True" % flag)
            check(win.sync_status_label.text() == NETWORK_BUSY_TEXT,
                  "статус занятости при %s: %r"
                  % (flag, win.sync_status_label.text()))
            setattr(win, flag, False)
        # _fast_manual_running — в busy-проверках sync_region/_start_sync
        win._fast_manual_running = True
        check(win.sync_region() is False, "sync_region отклонён")
        check(win.sync_status_label.text() == "Дождитесь завершения "
                                              "быстрого обновления цен…",
              "единый текст занятости sync_region: %r"
              % win.sync_status_label.text())
        emitted = []
        win.sync_requested.connect(lambda m: emitted.append(m))
        win._start_sync("ships")
        check(not emitted, "_start_sync отклонён при быстром обновлении")
        check(win.sync_status_label.text() == "Дождитесь завершения "
                                              "быстрого обновления цен…",
              "единый текст занятости _start_sync: %r"
              % win.sync_status_label.text())
    finally:
        win._fast_manual_running = False
        _restore_quick_check(orig)
        win.close()


def test_mode_switch_during_fast_run():
    """§4.2: смена режима во время прогона — результат НЕ применяется,
    строка «Режим сменился — результат быстрого обновления не применён»;
    разблокировка всё равно происходит."""
    win, app = _make_win()
    release = threading.Event()
    stub = _StubQuickCheck(block=release,
                           result={"status": "ok", "stations_ok": 7})
    orig = _patch_quick_check(stub)
    try:
        win.sync_region_anchor_combo.setCurrentText("HIP 97950")
        win.fast_manual_btn.click()
        check(_pump(app, lambda: win._fast_manual_running), "прогон идёт")
        win._settings.economy_mode = "offline"   # смена режима на месте
        release.set()
        check(_pump(app, lambda: not win._fast_manual_running),
              "прогон завершён")
        txt = win.sync_status_label.text()
        check(txt.startswith("Режим сменился — результат быстрого обновления "
                             "не применён"),
              "check-and-discard: %r" % txt)
        check(not win._fast_manual_running, "флаг сброшен (блокировки нет)")
        # Offline-политика (§4.3) сильнее: режим сменился на offline —
        # кнопка stays disabled с offline-тултипом (это НЕ «вечная
        # блокировка»: после возврата в hybrid кнопка снова активна).
        check(not win.fast_manual_btn.isEnabled(),
              "offline-политика: кнопка disabled")
        win._settings.economy_mode = "hybrid"
        win._update_network_buttons_enabled()
        check(win.fast_manual_btn.isEnabled(),
              "разблокировка после возврата в hybrid")
    finally:
        release.set()
        win._settings.economy_mode = "hybrid"
        _restore_quick_check(orig)
        win.close()


# ------------------------------------------------- 3. разблокировка при сбоe


def test_fast_button_unlock_on_error_and_exception():
    """Инвариант 6: разблокировка в success И error И при ИСКЛЮЧЕНИИ;
    ошибка — одна строка без traceback."""
    win, app = _make_win()
    try:
        # (а) error-статус сервиса
        orig = _patch_quick_check(
            _StubQuickCheck(result={"status": "error",
                                    "detail": "сетевая ошибка сервера"}))
        try:
            win.fast_manual_btn.click()
            check(_pump(app, lambda: not win._fast_manual_running
                        and win.sync_status_label.text()), "финал (а)")
            txt = win.sync_status_label.text()
            check(txt.startswith("Быстрое обновление цен не выполнено: "),
                  "дословный префикс ошибки: %r" % txt)
            check("\n" not in txt, "ошибка одной строкой")
            check(win.fast_manual_btn.isEnabled(), "разблокировка (а)")
        finally:
            _restore_quick_check(orig)
        # (б) ИСКЛЮЧЕНИЕ внутри воркера (мок бросает) — worker ловит сам
        orig = _patch_quick_check(_StubQuickCheck(exc=RuntimeError("boom")))
        try:
            win.fast_manual_btn.click()
            check(_pump(app, lambda: not win._fast_manual_running
                        and "boom" in win.sync_status_label.text()),
                  "финал (б)")
            check(win.fast_manual_btn.isEnabled(), "разблокировка (б)")
        finally:
            _restore_quick_check(orig)
    finally:
        win.close()


# ---------------------------------------------------------------- 4. offline


def test_fast_button_offline_disabled():
    """§4.3: в offline новая fast-кнопка disabled + единый offline-тултип;
    defense-in-depth — прямой вызов НЕ запускает воркер."""
    from app.window import OFFLINE_NETWORK_TIP
    win, app = _make_win()
    stub = _StubQuickCheck()
    orig = _patch_quick_check(stub)
    try:
        win._settings.economy_mode = "offline"
        win._update_network_buttons_enabled()
        check(not win.fast_manual_btn.isEnabled(),
              "fast-кнопка disabled в offline")
        check(_same_after_denorm(win.fast_manual_btn.toolTip(),
                                 OFFLINE_NETWORK_TIP),
              "единый offline-тултип fast-кнопки (после снятия "
              "нормализации, §3.3)")
        for btn in (win.sync_region_tab_btn, win.sync_region_refresh_btn,
                    win.econ_from_pos_btn):
            check(not btn.isEnabled(), "региональная кнопка disabled")
            check(_same_after_denorm(btn.toolTip(), OFFLINE_NETWORK_TIP),
                  "единый offline-тултип региональной кнопки (после снятия "
                  "нормализации, §3.3)")
        win._fast_manual_clicked()
        app.processEvents()
        check(not stub.calls, "defense-in-depth: воркер не запущен")
        check("недоступно" in win.sync_status_label.text(),
              "честный статус в строке: %r" % win.sync_status_label.text())
        # восстановление в hybrid
        win._settings.economy_mode = "hybrid"
        win._update_network_buttons_enabled()
        check(win.fast_manual_btn.isEnabled(), "в hybrid кнопка активна")
        check(win.fast_manual_btn.toolTip() != OFFLINE_NETWORK_TIP,
              "обычный тултип восстановлен")
    finally:
        win._settings.economy_mode = "hybrid"
        _restore_quick_check(orig)
        win.close()


def test_region_button_offline_gate():
    """§4.3 пп.1-2/4 (ОБЯЗАТЕЛЬНЫЙ): regional-кнопки + «Освежить цены
    этого маршрута» disabled в offline с тултипом, enabled в hybrid;
    прямой вызов sync_region()/_start_sync() в offline — 0 сетевых задач
    (воркер не спавнится) + честный текст."""
    win, app = _make_win()
    stub = _StubQuickCheck()
    orig = _patch_quick_check(stub)
    emitted = []
    win.sync_requested.connect(lambda m: emitted.append(m))
    try:
        win._settings.economy_mode = "offline"
        win._update_network_buttons_enabled()
        win._update_chain_refresh_btn()
        chain_btn = getattr(win, "chain_refresh_btn", None)
        if chain_btn is not None:
            check(not chain_btn.isEnabled(),
                  "«Освежить цены этого маршрута» disabled в offline")
        check(win.sync_region() is False, "sync_region отклонён в offline")
        check("синхронизация региона недоступна"
              in win.sync_status_label.text(),
              "дословный гейт-текст: %r" % win.sync_status_label.text())
        win._start_sync("all")
        check(not emitted, "_start_sync: мост НЕ дёргается в offline")
        check("синхронизация «Всё» недоступна"
              in win.sync_status_label.text(),
              "гейт-текст _start_sync: %r" % win.sync_status_label.text())
        check(not stub.calls, "0 подпроцессов в offline")
        # hybrid — кнопки снова активны
        win._settings.economy_mode = "hybrid"
        win._update_network_buttons_enabled()
        check(win.sync_region_tab_btn.isEnabled(), "регион-кнопка активна")
        check(win.econ_from_pos_btn.isEnabled(), "«Экономика от текущей "
                                                 "точки» активна")
    finally:
        win._settings.economy_mode = "hybrid"
        _restore_quick_check(orig)
        win.close()


# ---------------------------------------------------------------- 5. детали


def test_fast_details_never_empty():
    """§4.1: «Детали» строки fast_economy при «нет данных/никогда» —
    непустое человеческое пояснение (дословная константа вердикта)."""
    from app import sync_service as ss
    from app.window import FAST_ECONOMY_DETAIL_HINT
    win, app = _make_win()
    orig = ss.get_status
    ss.get_status = lambda: {}
    try:
        win._refresh_sync_tab()
        row = _row_of(win, "Быстрое обновление цен")
        check(row is not None, "строка fast_economy есть в таблице")
        detail = win.sync_table.item(row, 3).text()
        check(detail.strip() != "", "«Детали» не пустые при «никогда»")
        check(detail == FAST_ECONOMY_DETAIL_HINT,
              "пояснение дословно: %r" % detail[:80])
        check("Заполняется автоматически" in detail, "суть пояснения")
        # серая метка — дословное имя быстрого режима (без сокращения)
        check("режиме «Быстрый: поиск + онлайн-обновление лучших "
              "предложений»" in win.fast_economy_label.text(),
              "серая метка: %r" % win.fast_economy_label.text())
    finally:
        ss.get_status = orig
        win.close()


def test_details_error_truncated():
    """§2.1 (кейс 5): ячейка «Детали» из state-поля error — причина
    присутствует, count("\\n")==0, len<=300 (усечение UI сохранено)."""
    from app import sync_service as ss
    win, app = _make_win()
    cause = "причина сброса региона " * 40   # длинная, ОДНА строка
    state = {"edsm_region": {"status": "error", "error": cause}}
    orig = ss.get_status
    ss.get_status = lambda: state
    try:
        win._refresh_sync_tab()
        row = _row_of(win, "Регион «от текущей точки»")
        check(row is not None, "строка региона есть")
        check(win.sync_table.item(row, 1).text() == "ошибка", "статус error")
        detail = win.sync_table.item(row, 3).text()
        check(cause[:50] in detail, "причина первой в «Деталях»")
        check(detail.count("\n") == 0, "без переводов строк")
        check(len(detail) <= 300, "обрезок <=300: %d" % len(detail))
    finally:
        ss.get_status = orig
        win.close()


# ---------------------------------------------------------------- 6. диагностикa


def test_diagnostics_button_exists_and_texts():
    """§5: кнопка «Собрать диагностику…» с дословным тултипом; offline-гейт
    НЕ нужен (кнопка активна и в offline — сбор локальный)."""
    from app.window import DIAGNOSTICS_TIP
    win, app = _make_win()
    try:
        check(win.diag_btn.text() == "Собрать диагностику…",
              "дословное имя: %r" % win.diag_btn.text())
        check(_same_after_denorm(win.diag_btn.toolTip(), DIAGNOSTICS_TIP),
              "дословный тултип (после снятия нормализации, §3.3)")
        win._settings.economy_mode = "offline"
        win._update_network_buttons_enabled()
        check(win.diag_btn.isEnabled(),
              "сбор локальный — offline-гейт НЕ нужен (§5 п.7)")
        win._settings.economy_mode = "hybrid"
    finally:
        win.close()


def test_diagnostics_button_unlocks_on_collect_exception():
    """§5 п.7: ИСКЛЮЧЕНИЕ сбора (мок collect_diagnostics бросает) —
    разблокировка ВСЕГДА, честная ошибка в строке, полный текст в лог."""
    win, app = _make_win()
    fake = _FakeDiagnostics(mode="raise")
    saved = _inject_diagnostics(fake)
    tmp = Path(_UD)
    orig_dialog = _patch_save_dialog(str(tmp / "diag.zip"))
    try:
        win.diag_btn.click()
        check(_pump(app, lambda: not win._diag_running), "сбор завершился")
        check(win.diag_btn.isEnabled(), "разблокировка при исключении")
        txt = win.sync_status_label.text()
        check(txt.startswith("Не удалось собрать диагностический архив: "),
              "текст ошибки: %r" % txt)
        check("тест: запись zip невозможна" in txt, "короткая причина")
        check(len(fake.calls) == 1, "collect_diagnostics вызвана один раз")
    finally:
        _restore_diagnostics(saved)
        w_qfd = sys.modules["app.window"].QFileDialog
        w_qfd.getSaveFileName = orig_dialog
        win.close()


def test_diagnostics_button_saves_to_mocked_path():
    """§5 пп.2-3/6: мок getSaveFileName -> путь в tmp; фактические пути в
    collect_diagnostics (§8.1); успех — «Архив сохранён: <путь> — …»;
    ОТМЕНА диалога — no-op; БЕЗ QDesktopServices.openUrl (анкор по
    исходнику window.py)."""
    win, app = _make_win()
    fake = _FakeDiagnostics(mode="ok")
    saved = _inject_diagnostics(fake)
    out = Path(_UD) / "diag_out.zip"
    orig_dialog = _patch_save_dialog(str(out))
    try:
        win.diag_btn.click()
        check(_pump(app, lambda: not win._diag_running and fake.calls),
              "сбор завершился")
        check(win.diag_btn.isEnabled(), "разблокировка")
        txt = win.sync_status_label.text()
        check(txt.startswith("Архив сохранён: %s — перешлите этот файл при "
                             "обращении" % str(out)),
              "текст успеха с путём: %r" % txt)
        kw = fake.calls[0]
        check(str(kw["settings_path"]).endswith("settings.json"),
              "settings_path: %s" % kw["settings_path"])
        # Сравниваем с ФАКТИЧЕСКИМ корнем профиля (env задан до импортов;
        # setdefault мог сохранить внешнее значение run_all/оболочки).
        real_root = Path(os.environ["ED_TRADER_USER_DATA"])
        check(str(kw["settings_path"]).startswith(str(real_root)),
              "путь настроек — из изолированного профиля: %s (root %s)"
              % (kw["settings_path"], real_root))
        check(str(kw["sync_state_path"]).endswith("sync_state.json"),
              "sync_state_path")
        check(str(kw["app_log_path"]).endswith("app.log"), "app_log_path")
        check(str(kw["sync_log_path"]).endswith("sync.log"),
              "sync_log_path")
        check(str(kw["ed_db_path"]).endswith("ed.db"), "ed_db_path")
        check(str(kw["lock_path"]).endswith(".app.lock"), "lock_path")
        check(kw["build_info_path"] is None, "build_info_path=None")
        # ОТМЕНА диалога — no-op: состояние не меняется, сбор не запускается
        fake.calls.clear()
        fake2 = _FakeDiagnostics(mode="ok")
        _restore_diagnostics(saved)
        saved2 = _inject_diagnostics(fake2)
        try:
            import app.window as w
            w.QFileDialog.getSaveFileName = staticmethod(
                lambda *a, **k: ("", ""))
            try:
                win.diag_btn.click()
                app.processEvents()
                time.sleep(0.05)
                app.processEvents()
                check(not fake2.calls and not win._diag_running
                      and win.diag_btn.isEnabled(),
                      "отмена — no-op")
            finally:
                w.QFileDialog.getSaveFileName = orig_dialog
        finally:
            _restore_diagnostics(saved2)
        # Анкор: в исходнике window.py нет вызова QDesktopServices.openUrl
        # (§5 п.6: без АВТОоткрытия почты/папки). Уточнение 2026-12-29
        # (1.5.2): openUrl разрешён ТОЛЬКО в явной кнопке «Открыть страницу
        # релиза» результата проверки обновлений (клик пользователя);
        # автооткрытие по-прежнему запрещено — анкор скоупится телом метода.
        src = (ROOT / "app" / "window.py").read_text(encoding="utf-8")
        dlg_start = src.find("def _update_result_dialog")
        check(dlg_start != -1, "метод _update_result_dialog существует")
        dlg_end = src.find("\n    def ", dlg_start + 1)
        dlg_body = src[dlg_start:dlg_end if dlg_end != -1 else len(src)]
        outside = src.replace(dlg_body, "", 1)
        check("QDesktopServices.openUrl" not in outside
              and "openUrl(" not in outside,
              "openUrl вне кнопки обновления не встречается (анкор)")
        check("openUrl(" in dlg_body,
              "кнопка «Открыть страницу релиза» использует openUrl")
    finally:
        _restore_diagnostics(saved)
        win.close()


# ---------------------------------------------------------------- 7. тексты


def test_ui_texts_no_internal_codes():
    """GOAL.md §4а: во ВСЕХ новых пользовательских текстах этапа 05 нет
    внутренних кодов и сырых имён полей."""
    import re
    import app.window as w
    texts = {
        "FAST_MANUAL_TIP": w.FAST_MANUAL_TIP,
        "DIAGNOSTICS_TIP": w.DIAGNOSTICS_TIP,
        "OFFLINE_NETWORK_TIP": w.OFFLINE_NETWORK_TIP,
        "OFFLINE_SYNC_REGION_TEXT": w.OFFLINE_SYNC_REGION_TEXT,
        "NETWORK_BUSY_TEXT": w.NETWORK_BUSY_TEXT,
        "FAST_BUSY_TEXT": w.FAST_BUSY_TEXT,
        "FAST_ECONOMY_DETAIL_HINT": w.FAST_ECONOMY_DETAIL_HINT,
    }
    banned = re.compile(
        r"(F-TR|ED-\d|\bR2\b|\bCR-\d|§|инвариант|арбитраж|quick_check|"
        r"ttl_min|market_update_time|price_ts|fetched_at|_running|"
        r"sync_state|ed\.db)")
    for name, txt in texts.items():
        plain = txt.replace("<br>", " ")
        m = banned.search(plain)
        check(m is None, "%s: запрещённый фрагмент %r в %r"
              % (name, m.group(0) if m else None, plain[:100]))
    # Dosловные тексты — дословно (якоря вердикта)
    check("Обновить цены лучших станций вокруг системы-якоря прямо сейчас"
          in w.FAST_MANUAL_TIP, "тултип fast-кнопки дословно (1)")
    check("В режиме «Только сохранённые данные (без сети)» кнопка "
          "недоступна." in w.FAST_MANUAL_TIP, "тултип fast-кнопки (3)")
    check("Собрать диагностический архив для разбора сбоев"
          in w.DIAGNOSTICS_TIP, "тултип диагностики дословно")
    check("Архив сохраняется только в выбранную папку" in w.DIAGNOSTICS_TIP,
          "тултип диагностики (2)")
    check("Подробнее — вкладка «Помощь»." in w.DIAGNOSTICS_TIP,
          "тултип диагностики (3)")
    # Явные переносы <br> по стандарту тултипов (≤~90 симв./строка)
    for name in ("FAST_MANUAL_TIP", "DIAGNOSTICS_TIP"):
        txt = getattr(w, name)
        check("<br>" in txt, "%s: явные переносы <br> есть" % name)
        for line in txt.split("<br>"):
            check(len(line) <= 95,
                  "%s: строка длиннее ориентира: %d симв. (%r)"
                  % (name, len(line), line[:60]))
    # Дословность после нормализации переносов (сущность текста не искажена)
    norm = " ".join(w.FAST_MANUAL_TIP.split("<br>")).replace("  ", " ")
    check("Обновить цены лучших станций вокруг системы-якоря прямо сейчас "
          "(онлайн-запрос к сервисам Spansh, обычно ~30–60 секунд)."
          in " ".join(norm.split()),
          "дословность fast-тултипа сохранена переносами")


def main():
    test_fast_button_exists_and_clickable()
    test_fast_button_row_order()
    test_fast_button_disabled_while_running()
    test_fast_button_mutual_exclusion()
    test_mode_switch_during_fast_run()
    test_fast_button_unlock_on_error_and_exception()
    test_fast_button_offline_disabled()
    test_region_button_offline_gate()
    test_fast_details_never_empty()
    test_details_error_truncated()
    test_diagnostics_button_exists_and_texts()
    test_diagnostics_button_unlocks_on_collect_exception()
    test_diagnostics_button_saves_to_mocked_path()
    test_ui_texts_no_internal_codes()
    print("OK test_window_stage05_ui: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())