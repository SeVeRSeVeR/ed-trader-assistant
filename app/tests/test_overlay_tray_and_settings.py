"""Тесты настроек и трея оверлея (этап 06, исполнитель OX-2).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_overlay_tray_and_settings.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и изолированные
ED_TRADER_USER_DATA/ED_JOURNAL_DIR до импорта PySide6/app — образец
test_tracker_ui.py:37-46).

Покрытие (вердикт 06-overlay-consensus §5/§5.1/§6/§12.4/§15.1/§15.4/§20):
  1. дефолты ВСЕХ 10 полей AppSettings оверлея (§5);
  2. overlay_x/overlay_y через _NULLABLE_FIELDS: любой int принимается
     (в т.ч. отрицательный — clamp делает окно оверлея, §11), None — да,
     строка/bool — отвергаются с warning -> default;
  3. испорченный settings.json во временной папке (x=999999, строка вместо
     int, отрицательный масштаб шрифта, transparency=50) — load_settings НЕ
     роняет (default + warning, не raise); границы диапазонов 80–150 / 0–25;
  4. «чистый старт» (§5.1): persisted overlay_enabled=true -> рантайм-сброс
     в False через apply_overlay_clean_start; settings.json НЕ перезаписан;
  5. антирекурсия синхронизации (§6, тест-спека §20 «0/1/0»): программный
     setChecked под blockSignals -> 0 вызовов toggled; явный клик -> ровно 1;
     повторная синхронизация тем же значением -> 0;
  6. трей: checkable-пункт «Показать оверлей»/«Скрыть оверлей» присутствует,
     текст/состояние актуальны при пересборке (aboutToShow), действие зовёт
     те же show_overlay()/hide_overlay() через окно (обёртки MainWindow —
     контракт OX-3; фолбэк — методы объекта оверлея; no-op без оверлея).

Сеть не используется; реальные настройки/журналы игрока не трогаются.
"""
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ROOT_TMP = tempfile.mkdtemp(prefix="ed_overlay_tray_")
os.environ.setdefault("ED_TRADER_USER_DATA",
                      str(Path(_ROOT_TMP) / "userdata"))
_JDIR = Path(_ROOT_TMP) / "journal_empty"
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))
_JDIR.mkdir(parents=True, exist_ok=True)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


OVERLAY_FIELDS_DEFAULTS = {
    "overlay_enabled": False,
    "overlay_click_through": False,
    "overlay_show_route": True,
    "overlay_show_status": True,
    "overlay_show_cargo": False,
    "overlay_show_age": False,
    "overlay_x": None,
    "overlay_y": None,
    "overlay_font_scale_pct": 100,
    "overlay_transparency_pct": 0,
}


def _write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


# ------------------------------------------------- 1. дефолты 10 полей


def test_settings_defaults():
    from app.settings import default_settings
    s = default_settings()
    check(len(OVERLAY_FIELDS_DEFAULTS) == 10, "в таблице вердикта 10 полей")
    for name, expected in OVERLAY_FIELDS_DEFAULTS.items():
        check(hasattr(s, name), "поле '%s' присутствует в AppSettings" % name)
        check(getattr(s, name) == expected
              and type(getattr(s, name)) is type(expected),
              "дефолт '%s' == %r (тип %s)" % (
                  name, expected, type(expected).__name__))


# ------------------- 2. overlay_x/y через _NULLABLE_FIELDS (грабля §1.1)


def test_nullable_overlay_position():
    from app.settings import load_settings
    tmp = Path(_ROOT_TMP) / "nullable"
    tmp.mkdir(exist_ok=True)

    # любой int принимается, в т.ч. отрицательный/вне экрана — range-валидации
    # в settings НЕТ (clamp делает окно оверлея при показе, вердикт 06 §11)
    p = tmp / "ints.json"
    _write_json(p, {"overlay_x": 123, "overlay_y": -500})
    s, warns = load_settings(p)
    check(s.overlay_x == 123, "overlay_x=123 (int) принят")
    check(s.overlay_y == -500, "overlay_y=-500 (int<0) принят (clamp — окно)")
    check(not any("overlay_" in w for w in warns),
          "int-значения позиции — без warning'ов")

    # None принимается (default-семантика «позиция по умолчанию»)
    p = tmp / "nulls.json"
    _write_json(p, {"overlay_x": None, "overlay_y": None})
    s, warns = load_settings(p)
    check(s.overlay_x is None and s.overlay_y is None,
          "overlay_x/y=null приняты (nullable)")
    check(not any("overlay_" in w for w in warns), "null — без warning'ов")

    # строка отвергается с warning -> default None
    p = tmp / "str.json"
    _write_json(p, {"overlay_x": "123", "overlay_y": "левый"})
    s, warns = load_settings(p)
    check(s.overlay_x is None and s.overlay_y is None,
          "строка в overlay_x/y — default None")
    check(any("overlay_x" in w for w in warns)
          and any("overlay_y" in w for w in warns),
          "строка в overlay_x/y — warning по каждому полю")

    # bool НЕ считается int (правило _type_ok) — отвергается
    p = tmp / "bool.json"
    _write_json(p, {"overlay_x": True})
    s, warns = load_settings(p)
    check(s.overlay_x is None, "bool в overlay_x отвергнут (default None)")
    check(any("overlay_x" in w for w in warns),
          "bool в overlay_x — warning")


# --------------------- 3. испорченный settings.json — не роняет (§20)


def test_corrupted_settings_no_crash():
    from app.settings import load_settings
    tmp = Path(_ROOT_TMP) / "corrupt"
    tmp.mkdir(exist_ok=True)
    p = tmp / "settings.json"
    _write_json(p, {
        "overlay_x": 999999,
        "overlay_y": "abc",
        "overlay_font_scale_pct": -10,
        "overlay_transparency_pct": 50,
        "overlay_enabled": "yes",
    })
    s, warns = load_settings(p)   # НЕ роняет
    check(s.overlay_x == 999999,
          "x=999999 — валидный int принят (clamp позиции — окно оверлея, §11)")
    check(s.overlay_y is None, "overlay_y='abc' — default None + warning")
    check(any("overlay_y" in w for w in warns), "warning по overlay_y")
    check(s.overlay_font_scale_pct == 100,
          "отрицательный масштаб — default 100")
    check(any("overlay_font_scale_pct" in w for w in warns),
          "warning по overlay_font_scale_pct")
    check(s.overlay_transparency_pct == 0,
          "transparency=50 (>25) — default 0")
    check(any("overlay_transparency_pct" in w for w in warns),
          "warning по overlay_transparency_pct")
    check(s.overlay_enabled is False,
          "overlay_enabled='yes' (строка в bool) — default False")

    # границы диапазонов: 80/150 и 0/25 приняты; 79/151 и 26 — default+warning
    p2 = tmp / "bounds_ok.json"
    _write_json(p2, {"overlay_font_scale_pct": 80,
                     "overlay_transparency_pct": 25})
    s2, w2 = load_settings(p2)
    check(s2.overlay_font_scale_pct == 80 and s2.overlay_transparency_pct == 25,
          "границы 80 и 25 приняты")
    check(not any("overlay_font_scale" in w or "overlay_transp" in w
                  for w in w2), "границы — без warning'ов")
    p3 = tmp / "bounds_bad.json"
    _write_json(p3, {"overlay_font_scale_pct": 151,
                     "overlay_transparency_pct": 26})
    s3, w3 = load_settings(p3)
    check(s3.overlay_font_scale_pct == 100
          and s3.overlay_transparency_pct == 0,
          "151/26 — default 100/0")
    check(sum(1 for w in w3 if "overlay_" in w) == 2,
          "151/26 — ровно два warning'а")
    # 79 (ниже минимума масштаба) — тоже default
    p4 = tmp / "bounds_low.json"
    _write_json(p4, {"overlay_font_scale_pct": 79})
    s4, _ = load_settings(p4)
    check(s4.overlay_font_scale_pct == 100, "79 (<80) — default 100")


# ----------------------------- 4. «чистый старт» (§5.1, binding)


def test_clean_start():
    import app.settings as settings_mod
    from app.settings import apply_overlay_clean_start, load_settings
    tmp = Path(_ROOT_TMP) / "clean"
    tmp.mkdir(exist_ok=True)
    p = tmp / "settings.json"
    _write_json(p, {"overlay_enabled": True, "overlay_show_route": True})

    s, _ = load_settings(p)
    check(s.overlay_enabled is True,
          "persisted true прочитан в рантайм-копию (load_settings его не гасит)")
    raw_before = p.read_text(encoding="utf-8")

    with mock.patch.object(settings_mod.log, "info") as log_info:
        check(apply_overlay_clean_start(s) is True,
              "хук вернул True (сброс выполнялся)")
    check(s.overlay_enabled is False,
          "«чистый старт»: рантайм-сброс в False")
    check(log_info.called, "факт сброса записан в лог (§5.1)")
    check(p.read_text(encoding="utf-8") == raw_before,
          "settings.json НЕ перезаписан при старте (§5.1)")
    check('"overlay_enabled": true' in raw_before,
          "на диске persisted-значение осталось true")

    # повторный вызов и default-случай — False, без сброса
    check(apply_overlay_clean_start(s) is False, "повторный вызов — False")
    from app.settings import default_settings
    d = default_settings()
    check(apply_overlay_clean_start(d) is False,
          "default False — хук ничего не делает")


# ------- 5. антирекурсия синхронизации blockSignals (§6, спека «0/1/0»)


def test_sync_blocksignals_pattern():
    from PySide6.QtWidgets import QCheckBox
    chk = QCheckBox()
    calls = []
    chk.toggled.connect(lambda v: calls.append(v))

    # Образец _sync_overlay_checkbox (вердикт 06 §6): программная синхронизация
    # БЕЗ повторного toggled-сигнала (blockSignals-откат).
    def sync(visible: bool):
        chk.blockSignals(True)
        try:
            chk.setChecked(bool(visible))
        finally:
            chk.blockSignals(False)

    sync(True)
    check(len(calls) == 0, "программный setChecked -> 0 вызовов toggled")
    check(chk.isChecked() is True, "состояние при программной синхронизации "
                                   "применено")

    chk.click()   # явный клик пользователя
    check(len(calls) == 1 and calls[-1] is False,
          "явный клик -> ровно 1 вызов toggled (False)")

    sync(False)   # повторная синхронизация ТЕМ ЖЕ значением
    check(len(calls) == 1, "повторная синхронизация тем же значением -> 0 "
                           "новых вызовов")

    sync(True)    # синхронизация другим значением — снова без toggled
    check(len(calls) == 1, "программная смена значения -> 0 toggled")
    check(chk.isChecked() is True, "значение синхронизировано")

    chk.click()
    check(len(calls) == 2 and calls[-1] is False,
          "ещё один явный клик -> ровно второй вызов toggled")


# ------------------------------- 6. трей: пункт оверлея (§12.4/§15.4)


class FakeOverlay:
    """Стаб оверлея: видимость + счётчики вызовов (модалок/сети нет)."""

    def __init__(self, visible: bool = False):
        self._visible = visible
        self.show_calls = 0
        self.hide_calls = 0

    def isVisible(self) -> bool:
        return self._visible

    def show_overlay(self):
        self._visible = True
        self.show_calls += 1

    def hide_overlay(self):
        self._visible = False
        self.hide_calls += 1


def _fake_window_classes():
    from PySide6.QtCore import QObject, Signal

    class FakeWindow(QObject):
        """Окно БЕЗ обёрток: оверлей доступен как атрибут _overlay."""
        new_offers_found = Signal(list)

        def __init__(self, overlay):
            super().__init__()
            self._overlay = overlay

    class FakeWindowWrappers(QObject):
        """Окно С обёртками show_overlay()/hide_overlay() — контракт OX-3."""
        new_offers_found = Signal(list)

        def __init__(self, overlay):
            super().__init__()
            self._overlay = overlay
            self.show_calls = 0
            self.hide_calls = 0

        def show_overlay(self):
            self.show_calls += 1
            self._overlay.show_overlay()

        def hide_overlay(self):
            self.hide_calls += 1
            self._overlay.hide_overlay()

    class FakeWindowEnsure(QObject):
        """Окно без оверлея и без обёрток, но с ленивым _ensure_overlay()."""
        new_offers_found = Signal(list)

        def __init__(self):
            super().__init__()
            self._overlay = None
            self.ensure_calls = 0

        def _ensure_overlay(self):
            self.ensure_calls += 1
            self._overlay = FakeOverlay()
            return self._overlay

    class FakeWindowEmpty(QObject):
        """Окно без оверлея вовсе — пункт должен быть no-op (без raise)."""
        new_offers_found = Signal(list)

        def __init__(self):
            super().__init__()
            self._overlay = None

    return FakeWindow, FakeWindowWrappers, FakeWindowEnsure, FakeWindowEmpty


def _make_tray(window):
    from app.settings import default_settings
    from app.tray import TrayController
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    return TrayController(app, window, None, default_settings())


def _find_action(menu, text):
    for a in menu.actions():
        if a.text() == text:
            return a
    return None


def test_tray_overlay_item_state():
    FakeWindow, *_ = _fake_window_classes()
    overlay = FakeOverlay(visible=False)
    tc = _make_tray(FakeWindow(overlay))

    # пункт присутствует и checkable; скрытый оверлей -> «Показать оверлей»
    a = _find_action(tc.menu, "Показать оверлей")
    check(a is not None, "пункт «Показать оверлей» присутствует в меню")
    check(a.isCheckable(), "пункт checkable")
    check(not a.isChecked(), "скрытый оверлей — пункт не checked")
    check(_find_action(tc.menu, "Скрыть оверлей") is None,
          "скрытый оверлей — «Скрыть оверлей» отсутствует")

    # оверлей стал видимым -> пересборка по aboutToShow даёт актуальное
    # состояние (вердикт §12.4: меню перестраивается по aboutToShow)
    overlay.show_overlay()
    tc.menu.aboutToShow.emit()
    a = _find_action(tc.menu, "Скрыть оверлей")
    check(a is not None, "видимый оверлей — пункт «Скрыть оверлей»")
    check(a.isCheckable() and a.isChecked(),
          "видимый оверлей — пункт checked")

    # triggered зовёт ТОТ ЖЕ путь видимости (фолбэк: методы объекта оверлея)
    a.trigger()
    check(overlay.hide_calls == 1, "trigger «Скрыть оверлей» -> hide_overlay")
    tc.menu.aboutToShow.emit()
    check(_find_action(tc.menu, "Показать оверлей") is not None,
          "после скрытия пункт снова «Показать оверлей»")
    base_show = overlay.show_calls   # 1 — прямой вызов выше (имитация видимости)
    _find_action(tc.menu, "Показать оверлей").trigger()
    check(overlay.show_calls == base_show + 1,
          "trigger «Показать оверлей» -> show_overlay")
    tc.menu.aboutToShow.emit()
    check(_find_action(tc.menu, "Скрыть оверлей").isChecked(),
          "видимость после show актуальна при пересборке")


def test_tray_overlay_wrappers_and_noop():
    _, FakeWindowWrappers, FakeWindowEnsure, FakeWindowEmpty = \
        _fake_window_classes()

    # основной путь: обёртки MainWindow (контракт OX-3) — вызываются ИМЕННО
    # они (единый путь видимости, вердикт 06 §6/§15.3-15.4)
    overlay = FakeOverlay(visible=False)
    win = FakeWindowWrappers(overlay)
    tc = _make_tray(win)
    _find_action(tc.menu, "Показать оверлей").trigger()
    check(win.show_calls == 1, "показ — через обёртку окна show_overlay()")
    check(overlay.show_calls == 1, "обёртка зовёт оверлей.show_overlay()")
    tc.menu.aboutToShow.emit()   # пересборка: оверлей видим -> «Скрыть оверлей»
    _find_action(tc.menu, "Скрыть оверлей").trigger()
    check(win.hide_calls == 1 and overlay.hide_calls == 1,
          "скрытие — через обёртку окна hide_overlay()")

    # фолбэк _ensure_overlay: окна-обёртки нет, оверлей не создан
    win2 = FakeWindowEnsure()
    tc2 = _make_tray(win2)
    _find_action(tc2.menu, "Показать оверлей").trigger()
    check(win2.ensure_calls == 1, "оверлей не создан — вызван _ensure_overlay")
    check(win2._overlay is not None and win2._overlay.show_calls == 1,
          "созданный оверлей показан")

    # no-op: ни оверлея, ни обёрток — пункт не роняет трей
    win3 = FakeWindowEmpty()
    tc3 = _make_tray(win3)
    a = _find_action(tc3.menu, "Показать оверлей")
    check(a is not None and a.isEnabled(),
          "без оверлея пункт присутствует и enabled")
    a.trigger()   # не должен бросить
    check(True, "trigger без оверлея — no-op без исключения")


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