"""DEF-013 (вердикт 04 §3): clicked(bool) НЕ должен затирать дефолтный url
у _open в кнопке «Открыть страницу релиза» диалога проверки обновлений.

Контракт (M4-UPD-001 update_open_url_only_on_click): pre_click_calls=0,
post_click_calls=1 с ПРАВИЛЬНЫМ URL; без TypeError. До фикса PySide6
передаёт checked=False позиционно в слот -> _open(False) -> QUrl(False) ->
TypeError в excepthook (прогон V4/EXE-002).

Фикс (форма D3, консенсус C1 п.4): window.py `open_btn.clicked.connect`
-> `lambda _=False: _open()` (идиома :9604/:9606, tray.py:172).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_update_btn_clicked.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_update_btn_ud_")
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


RELEASE_URL = "https://github.com/ed-trader/edtraderassistant/releases/tag/v9.9.9"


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


class _FakeDesktopServices:
    """Счётчик QDesktopServices.openUrl (мок — реальной сети/браузера нет)."""

    def __init__(self):
        self.calls: list = []

    def openUrl(self, url):  # noqa: N802 — имя API Qt
        self.calls.append(url)
        return True


def _result(update_available=True, release_page=RELEASE_URL):
    from app import update_check
    return update_check.UpdateCheckResult(
        status=update_check.STATUS_OK,
        message="Доступна новая версия программы.",
        update_available=update_available,
        latest_version="9.9.9",
        current_version="1.5.3",
        release_page=release_page)


def _find_open_btn(box):
    for b in box.buttons():
        if b.text() == "Открыть страницу релиза":
            return b
    return None


def test_open_url_only_on_click():
    """Клик по «Открыть страницу релиза» — РОВНО 1 вызов openUrl с
    release_page; до клика — 0; TypeError отсутствует."""
    from unittest import mock
    import app.window as wm
    win, app = _make_win()
    fake = _FakeDesktopServices()
    box = win._update_result_dialog(_result())
    try:
        btn = _find_open_btn(box)
        check(btn is not None,
              "кнопка «Открыть страницу релиза» есть при update_available")
        check(btn.isDefault(), "кнопка — по умолчанию")
        with mock.patch.object(wm, "QDesktopServices", fake):
            check(len(fake.calls) == 0,
                  "до клика openUrl = 0: %d" % len(fake.calls))
            err = None
            try:
                btn.click()
            except TypeError as exc:
                err = exc
            app.processEvents()
            check(err is None,
                  "TypeError при клике (clicked(bool) затирает url): %s" % err)
            check(len(fake.calls) == 1,
                  "openUrl после клика = %d при ожидании 1" % len(fake.calls))
            if fake.calls:
                got = str(fake.calls[0].toString())
                check(got == RELEASE_URL,
                      "openUrl получил не release_page: %r" % got)
    finally:
        box.deleteLater()
        win.close()


def test_no_open_btn_without_update():
    """Без обновления кнопка «Открыть страницу релиза» НЕ добавляется
    (контракт M4-UPD-001: открытие только по явному наличию обновления)."""
    import app.window as wm
    from unittest import mock
    win, app = _make_win()
    fake = _FakeDesktopServices()
    box = win._update_result_dialog(_result(update_available=False))
    try:
        check(_find_open_btn(box) is None,
              "update_available=False -> кнопки открытия нет")
        with mock.patch.object(wm, "QDesktopServices", fake):
            check(fake.calls == [], "без кнопки нет вызовов openUrl")
    finally:
        box.deleteLater()
        win.close()


def test_open_btn_release_page_fallback_download_url():
    """release_page пуст, download_url есть — кнопка открывается с
    download_url (прежний fallback НЕ сломан фиксом)."""
    from unittest import mock
    import app.window as wm
    win, app = _make_win()
    fake = _FakeDesktopServices()
    dl = "https://example.com/download"
    box = win._update_result_dialog(_result(release_page=None))
    # подменяем download_url в результате
    from app import update_check
    res = update_check.UpdateCheckResult(
        status=update_check.STATUS_OK,
        message="Доступна новая версия программы.",
        update_available=True, latest_version="9.9.9",
        current_version="1.5.3", download_url=dl, release_page=None)
    box.deleteLater()
    box = win._update_result_dialog(res)
    try:
        btn = _find_open_btn(box)
        check(btn is not None, "кнопка есть при fallback download_url")
        with mock.patch.object(wm, "QDesktopServices", fake):
            err = None
            try:
                btn.click()
            except TypeError as exc:
                err = exc
            check(err is None, "TypeError при клике (fallback): %s" % err)
            check(len(fake.calls) == 1,
                  "fallback: openUrl = %d при ожидании 1" % len(fake.calls))
            if fake.calls:
                check(str(fake.calls[0].toString()) == dl,
                      "fallback: openUrl получил download_url: %r"
                      % str(fake.calls[0].toString()))
    finally:
        box.deleteLater()
        win.close()


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    test_open_url_only_on_click()
    test_no_open_btn_without_update()
    test_open_btn_release_page_fallback_download_url()
    app.processEvents()
    print("OK test_update_btn_clicked: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())