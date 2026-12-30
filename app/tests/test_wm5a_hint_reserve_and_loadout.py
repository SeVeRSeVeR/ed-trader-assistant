"""WM5-A (QA-план этапа 04, P0-1 + P2-2), срез 22254f8.

P0-1 (контракт 04 :31, арбитраж R3-4): подсказка «≈ N прыжков» блока
«От текущей точки» считается по ЭФФЕКТИВНОЙ дальности прыжка
(effective_jump_range_ly — запас под груз); хвост «(с запасом N % под
груз)» добавляется только при запасе > 0; при дефолтном запасе 0 текст
не меняется; нулевая/отрицательная дальность — подсказка пустая.

P2-2 (контракт 04 §4): сообщение «событие Loadout не появилось» — только
когда события действительно нет; если Loadout прочитан, но данных корабля
нет (корабль вне каталога / нет CargoCapacity и MaxJumpRange) — отдельная
честная формулировка, без ложной подстановки и без записи настроек.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_wm5a_hint_reserve_and_loadout.py
или python -m pytest app/tests/test_wm5a_hint_reserve_and_loadout.py -q

Сеть не используется; реальные профили/журналы не трогаются (изоляция
ED_TRADER_USER_DATA/ED_JOURNAL_DIR -> _scratch/night30-lab/profiles/wm5a)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

LAB_PROFILE = ROOT / "_scratch" / "night30-lab" / "profiles" / "wm5a"
(LAB_PROFILE / "userdata").mkdir(parents=True, exist_ok=True)
(LAB_PROFILE / "journal").mkdir(parents=True, exist_ok=True)
os.environ["ED_TRADER_USER_DATA"] = str(LAB_PROFILE / "userdata")
os.environ["ED_JOURNAL_DIR"] = str(LAB_PROFILE / "journal")
_f = LAB_PROFILE / "userdata" / "settings.json"
if _f.exists():
    try:
        _f.unlink()
    except OSError:
        pass

import app.window as window_module  # noqa: E402
from app.settings import default_settings  # noqa: E402
from app.window import MainWindow  # noqa: E402
from test_ui_smoke import FakeDataLayer  # noqa: E402

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _make_win(s=None):
    from PySide6.QtWidgets import QApplication
    qapp = QApplication.instance() or QApplication([])
    win = MainWindow(FakeDataLayer(), s or default_settings(), None)
    return qapp, win


def _settings_hint(jump_range, reserve, radius=30):
    s = default_settings()
    s.jump_range_ly = float(jump_range)
    s.jump_range_reserve_pct = float(reserve)
    s.region_radius_ly = float(radius)
    return s


def _hint_text(win):
    win._update_region_hint()
    return win.region_radius_hint.text()


# ---------------------------------------------------------------- P0-1

def test_hint_default_reserve_unchanged():
    """Запас 0 (дефолт): текст подсказки ДОСЛОВНО прежний, хвоста нет."""
    qapp, win = _make_win(_settings_hint(15.0, 0.0))
    try:
        txt = _hint_text(win)
        check(txt == "≈ 2 прыжка при дальности прыжка 15.0 ly",
              "запас 0 -> прежний текст: %r" % txt)
        check("запас" not in txt,
              "при запасе 0 хвоста нет: %r" % txt)
    finally:
        win.close()


def test_hint_reserve_20pct_effective_range():
    """Запас 20 % при дальности 15 ly и радиусе 30 ly -> 3 прыжка от
    эффективной дальности 12.0 ly + хвост «(с запасом 20 % под груз)»."""
    qapp, win = _make_win(_settings_hint(15.0, 20.0))
    try:
        txt = _hint_text(win)
        check("3 прыжка" in txt,
              "3 прыжка от эффективной дальности (30/12): %r" % txt)
        check("12.0 ly" in txt,
              "дальность 12.0 ly (эффективная): %r" % txt)
        check("(с запасом 20 % под груз)" in txt,
              "хвост про запас дословно из контракта :31: %r" % txt)
        check("15.0" not in txt,
              "сырая дальность 15.0 в подсказке не показывается: %r" % txt)
    finally:
        win.close()


def test_hint_nonpositive_range_empty():
    """Нулевая/отрицательная дальность (сырая и эффективная) — подсказка
    пустая: существующее поведение сохранено."""
    for jr, reserve in ((0.0, 0.0), (-5.0, 0.0), (0.0, 20.0), (-10.0, 90.0)):
        qapp, win = _make_win(_settings_hint(jr, reserve))
        try:
            txt = _hint_text(win)
            check(txt == "",
                  "дальность %s запас %s -> пустая подсказка: %r"
                  % (jr, reserve, txt))
        finally:
            win.close()


# ---------------------------------------------------------------- P2-2

def _write_journal(d, lines):
    p = Path(d) / "Journal.2026-12-31T120000.01.log"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def _location_line():
    return json.dumps({"timestamp": _now_iso(), "event": "Location",
                       "Docked": True, "StarSystem": "Sol",
                       "StationName": "Abraham Lincoln"}, ensure_ascii=False)


def _click_ship_from_game(lines):
    """Синтетический журнал -> клик «Корабль из игры»; возвращает
    (текст отчёта, настройки, списки вызовов save_settings/модалок)."""
    from PySide6.QtWidgets import QMessageBox
    with tempfile.TemporaryDirectory() as d:
        os.environ["ED_JOURNAL_DIR"] = d
        try:
            _write_journal(d, lines)
            s = default_settings()
            s.ship_name = "Adder"
            s.jump_range_ly = 7.75
            s.cargo_capacity_t = 2.0
            qapp, win = _make_win(s)
            orig_info = QMessageBox.information
            mb_calls = []
            QMessageBox.information = staticmethod(
                lambda *a, **k: mb_calls.append(a)
                or QMessageBox.StandardButton.Ok)
            orig_save = window_module.save_settings
            save_calls = []
            window_module.save_settings = lambda s_, path=None: \
                save_calls.append(s_)
            try:
                check(hasattr(win, "missions_ship_from_game_btn"),
                      "кнопка «Корабль из игры» есть в окне")
                win.missions_ship_from_game_btn.click()
                txt = win.game_pos_label.text()
            finally:
                window_module.save_settings = orig_save
                QMessageBox.information = orig_info
                win.close()
                qapp.processEvents()
            return txt, s, save_calls, mb_calls
        finally:
            os.environ["ED_JOURNAL_DIR"] = str(LAB_PROFILE / "journal")


def test_empty_loadout_honest_message():
    """Loadout ПРИСУТСТВУЕТ, но данных корабля нет (пустое событие; корабль
    вне каталога) — отдельная честная формулировка, без «не появилось»,
    без ложной подстановки и без записи настроек."""
    empty_loadout = json.dumps({"timestamp": _now_iso(),
                                "event": "Loadout"}, ensure_ascii=False)
    unknown_ship = json.dumps(
        {"timestamp": _now_iso(), "event": "Loadout",
         "Ship": "unknown_ship9000", "ShipName": "Корабль-призрак"},
        ensure_ascii=False)
    cases = (
        ("пустое событие Loadout", [_location_line(), empty_loadout]),
        ("Loadout с кораблём вне каталога", [_location_line(), unknown_ship]),
    )
    for name, lines in cases:
        txt, s, save_calls, mb_calls = _click_ship_from_game(lines)
        check("Событие Loadout в журнале прочитано" in txt,
              "%s: отдельная честная формулировка: %s" % (name, txt))
        check("ложной подстановки нет" in txt,
              "%s: «ложной подстановки нет»: %s" % (name, txt))
        check("CargoCapacity и MaxJumpRange отсутствуют" in txt,
              "%s: причина названа прямо: %s" % (name, txt))
        check("не появилось" not in txt,
              "%s: ложь «событие Loadout не появилось» недопустима: %s"
              % (name, txt))
        check(s.jump_range_ly == 7.75 and s.cargo_capacity_t == 2.0
              and s.ship_name == "Adder",
              "%s: ложной подстановки нет: %s/%s/%s"
              % (name, s.jump_range_ly, s.cargo_capacity_t, s.ship_name))
        check(len(save_calls) == 0,
              "%s: настройки не записаны: %d вызовов" % (name, len(save_calls)))
        check(not mb_calls, "%s: модалка не вызвана" % name)


def test_no_loadout_event_verbatim_preserved():
    """Контроль: события Loadout ДЕЙСТВИТЕЛЬНО нет — дословный текст
    контракта §4 сохранён («событие Loadout не появилось»)."""
    txt, s, save_calls, mb_calls = _click_ship_from_game([_location_line()])
    check("Данные корабля, трюма и дальности прыжка в журнале пока не найдены"
          in txt, "без Loadout — прежний дословный текст: %s" % txt)
    check("(событие Loadout не появилось)" in txt,
          "без Loadout — формулировка «не появилось» уместна: %s" % txt)
    check("Зайдите в игру на корабле и повторите." in txt,
          "без Loadout — совет сохранён: %s" % txt)
    check(s.jump_range_ly == 7.75 and s.cargo_capacity_t == 2.0,
          "без Loadout значения прежние")
    check(len(save_calls) == 0, "без Loadout настройки не записаны")
    check(not mb_calls, "без Loadout модалка не вызвана")


def main() -> int:
    tests = [(k, v) for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("PASS %s" % name)
        except AssertionError as exc:
            failed += 1
            print("FAIL %s: %s" % (name, exc))
    print("%s test_wm5a_hint_reserve_and_loadout: %d/%d (%d checks)" %
          ("OK" if not failed else "FAILED",
           len(tests) - failed, len(tests), CHECKS))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())