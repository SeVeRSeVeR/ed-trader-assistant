"""DEF-027 + ENH-JR-1 (контракт 04 §5): кнопка «Корабль из игры» в панели
«От текущей точки», общий хелпер подстановки корабля/трюма/дальности,
дополнение тултипа «Из игры» и плашка расхождения журнала и настроек.
Журналы — синтетические (ED_JOURNAL_DIR), настройки — профиль wm2, сеть не
используется. Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python -m pytest app/tests/test_ship_from_journal_btn.py -q
или python app/tests/test_ship_from_journal_btn.py"""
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

LAB_PROFILE = ROOT / "_scratch" / "night30-lab" / "profiles" / "wm2"
(LAB_PROFILE / "userdata").mkdir(parents=True, exist_ok=True)
(LAB_PROFILE / "journal").mkdir(parents=True, exist_ok=True)
os.environ["ED_TRADER_USER_DATA"] = str(LAB_PROFILE / "userdata")
# чистый профиль на старте модуля: default_settings() — без наследия прошлых
# прогонов (лабораторная папка, не реаль %LOCALAPPDATA%)
_f = LAB_PROFILE / "userdata" / "settings.json"
if _f.exists():
    try:
        _f.unlink()
    except OSError:
        pass

import app.window as window_module  # noqa: E402
from app.data_layer import ShipInfo  # noqa: E402
from app.settings import default_settings  # noqa: E402
from app.window import MainWindow  # noqa: E402
from test_ui_smoke import DATA_DATE, FakeDataLayer  # noqa: E402


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso_days_ago(days):
    return (datetime.now(timezone.utc)
            - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ship_dl():
    class FakeShipDL(FakeDataLayer):
        def get_ship_by_journal_id(self, jid):
            if (jid or "").lower() == "type6":
                return ShipInfo("Type-6 Transporter", "M", 34, 724_900,
                                "test", DATA_DATE)
            return None
    return FakeShipDL()


def _loadout_line(ts):
    return json.dumps({"timestamp": ts, "event": "Loadout", "Ship": "type6",
                       "ShipName": "", "CargoCapacity": 50,
                       "MaxJumpRange": 13.378673}, ensure_ascii=False)


def _loc_line():
    return json.dumps({"timestamp": _now_iso(), "event": "Location",
                       "StarSystem": "Sol", "Docked": False},
                      ensure_ascii=False)


def _write_journal(d, with_loadout=True, loadout_age_days=0.0):
    p = Path(d) / "Journal.2026-12-30T100000.01.log"
    lines = [_loc_line()]
    if with_loadout:
        lines.append(_loadout_line(_iso_days_ago(loadout_age_days)))
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def _make_win(s):
    from PySide6.QtWidgets import QApplication
    qapp = QApplication.instance() or QApplication([])
    return qapp, MainWindow(_ship_dl(), s, None)


def _mismatched_settings():
    s = default_settings()
    s.ship_name = "Adder"
    s.jump_range_ly = 15.0
    s.cargo_capacity_t = 2.0
    return s


def test_module_constants():
    """Пороги ENH-JR-1 — константы модуля window (НЕ поля settings)."""
    assert getattr(window_module, "JR_LOADOUT_MAX_AGE_DAYS", None) == 3, \
        "FAIL: константа JR_LOADOUT_MAX_AGE_DAYS должна быть 3"
    assert getattr(window_module, "JR_JUMP_RANGE_DIFF_LY", None) == 0.5, \
        "FAIL: константа JR_JUMP_RANGE_DIFF_LY должна быть 0.5"


def test_ship_btn_applies_loadout():
    """Клик «Корабль из игры»: корабль/трюм/дальность подставлены, якорь НЕ
    изменился, модалки нет, настройки записаны (явный клик)."""
    with tempfile.TemporaryDirectory() as d:
        os.environ["ED_JOURNAL_DIR"] = d
        try:
            _write_journal(d)
            s = _mismatched_settings()
            qapp, win = _make_win(s)
            try:
                assert hasattr(win, "missions_ship_from_game_btn"), \
                    "FAIL: DEF-027 — кнопка missions_ship_from_game_btn не реализована"
                anchor_before = win.region_anchor_combo.currentText()
                from PySide6.QtWidgets import QMessageBox
                orig_info = QMessageBox.information
                mb_calls = []
                QMessageBox.information = staticmethod(
                    lambda *a, **k: mb_calls.append(a)
                    or QMessageBox.StandardButton.Ok)
                orig_save = window_module.save_settings
                save_calls = []
                window_module.save_settings = \
                    lambda s_, path=None: save_calls.append(s_)
                try:
                    win.missions_ship_from_game_btn.click()
                    assert not mb_calls, \
                        "FAIL: модалка всплыла (DEF-027 — отчёт НЕМОДАЛЬНО)"
                    assert s.ship_name == "Type-6 Transporter", \
                        "FAIL: корабль не подставлен: %s" % s.ship_name
                    assert win.ship_combo.currentText() == "Type-6 Transporter"
                    assert s.cargo_capacity_t == 50.0
                    assert win.search_cargo_spin.value() == 50
                    assert abs(s.jump_range_ly - 13.38) < 1e-9, \
                        "FAIL: дальность %s != 13.38" % s.jump_range_ly
                    assert win.region_anchor_combo.currentText() == anchor_before, \
                        "FAIL: якорь изменился (DEF-027 — позиция НЕ меняется)"
                    assert "Корабль из игры" in win.game_pos_label.text(), \
                        "FAIL: отчёт в game_pos_label: %s" % win.game_pos_label.text()
                    assert len(save_calls) == 1, \
                        "FAIL: save_settings при явном клике — ровно 1, было %d" \
                        % len(save_calls)
                finally:
                    window_module.save_settings = orig_save
                    QMessageBox.information = orig_info
            finally:
                win.close()
        finally:
            os.environ.pop("ED_JOURNAL_DIR", None)


def test_ship_btn_no_loadout_keeps_values():
    """Loadout нет нигде: значения прежние, дословный честный текст, без
    подстановки и без записи настроек."""
    with tempfile.TemporaryDirectory() as d:
        os.environ["ED_JOURNAL_DIR"] = d
        try:
            _write_journal(d, with_loadout=False)
            s = _mismatched_settings()
            s.jump_range_ly = 7.75
            qapp, win = _make_win(s)
            try:
                assert hasattr(win, "missions_ship_from_game_btn"), \
                    "FAIL: DEF-027 — кнопка missions_ship_from_game_btn не реализована"
                from PySide6.QtWidgets import QMessageBox
                orig_info = QMessageBox.information
                mb_calls = []
                QMessageBox.information = staticmethod(
                    lambda *a, **k: mb_calls.append(a)
                    or QMessageBox.StandardButton.Ok)
                orig_save = window_module.save_settings
                save_calls = []
                window_module.save_settings = \
                    lambda s_, path=None: save_calls.append(s_)
                try:
                    win.missions_ship_from_game_btn.click()
                    assert s.jump_range_ly == 7.75, \
                        "FAIL: дальность изменилась без Loadout"
                    assert s.cargo_capacity_t == 2.0
                    assert s.ship_name == "Adder"
                    txt = win.game_pos_label.text()
                    assert ("Данные корабля, трюма и дальности прыжка в журнале "
                            "пока не найдены") in txt, \
                        "FAIL: нет честного текста в отчёте: %s" % txt
                    assert "Зайдите в игру на корабле и повторите." in txt
                    assert not mb_calls, "FAIL: модалка на пути «нет Loadout»"
                    assert len(save_calls) == 0, \
                        "FAIL: настройки не менялись — записи быть не должно"
                finally:
                    window_module.save_settings = orig_save
                    QMessageBox.information = orig_info
            finally:
                win.close()
        finally:
            os.environ.pop("ED_JOURNAL_DIR", None)


def test_ship_btn_honest_line_from_previous_file():
    """Loadout в не-новейшем файле: подстановка + честная строка «Снимок
    фита корабля взят из журнала <имя> (событие <дата/время>)»."""
    with tempfile.TemporaryDirectory() as d:
        os.environ["ED_JOURNAL_DIR"] = d
        try:
            import time as _time
            old = Path(d) / "Journal.2026-12-29T080000.01.log"
            new = Path(d) / "Journal.2026-12-30T100000.01.log"
            ts = _iso_days_ago(0.0)
            old.write_text(_loadout_line(ts) + "\n", encoding="utf-8")
            new.write_text(_loc_line() + "\n", encoding="utf-8")
            mnow = _time.time()
            os.utime(old, (mnow - 7200, mnow - 7200))
            os.utime(new, (mnow, mnow))
            s = _mismatched_settings()
            qapp, win = _make_win(s)
            orig_save = window_module.save_settings
            save_calls = []
            window_module.save_settings = \
                lambda s_, path=None: save_calls.append(s_)
            try:
                assert hasattr(win, "missions_ship_from_game_btn"), \
                    "FAIL: DEF-027 — кнопка missions_ship_from_game_btn не реализована"
                win.missions_ship_from_game_btn.click()
                assert s.ship_name == "Type-6 Transporter"
                txt = win.game_pos_label.text()
                assert "Снимок фита корабля взят из журнала" in txt, \
                    "FAIL: нет честной строки о источнике: %s" % txt
                assert old.name in txt, "FAIL: имя файла журнала не в отчёте"
                assert ts in txt, "FAIL: дата события Loadout не в отчёте"
                assert len(save_calls) == 1
            finally:
                window_module.save_settings = orig_save
                win.close()
        finally:
            os.environ.pop("ED_JOURNAL_DIR", None)


def test_tooltips_ship_and_from_game():
    """Тултип «Из игры» дополнен фразой про НЕменяющиеся параметры; у новой
    кнопки — тултип про Loadout и НЕсмену позиции."""
    with tempfile.TemporaryDirectory() as d:
        os.environ["ED_JOURNAL_DIR"] = d
        try:
            _write_journal(d)
            qapp, win = _make_win(_mismatched_settings())
            try:
                tip = win.region_from_journal_btn.toolTip()
                assert "НЕ меняются" in tip, \
                    "FAIL: тултип «Из игры» без фразы «НЕ меняются»: %s" % tip
                assert "Корабль из игры" in tip
                assert hasattr(win, "missions_ship_from_game_btn"), \
                    "FAIL: DEF-027 — кнопка missions_ship_from_game_btn не реализована"
                tip2 = win.missions_ship_from_game_btn.toolTip()
                assert "событие Loadout" in tip2
                assert "Позицию (система, станция, якорь) НЕ меняет" in tip2
            finally:
                win.close()
        finally:
            os.environ.pop("ED_JOURNAL_DIR", None)


def test_jr_mismatch_plate_show_and_apply():
    """Плашка расхождения: скрыта по умолчанию, видна после триггера, применение
    — только по клику (save_settings ровно +1), после — скрыта."""
    with tempfile.TemporaryDirectory() as d:
        os.environ["ED_JOURNAL_DIR"] = d
        try:
            _write_journal(d)
            s = _mismatched_settings()
            qapp, win = _make_win(s)
            try:
                assert hasattr(win, "missions_jr_mismatch_label"), \
                    "FAIL: ENH-JR-1 — метка missions_jr_mismatch_label не реализована"
                assert hasattr(win, "missions_jr_apply_btn"), \
                    "FAIL: ENH-JR-1 — кнопка missions_jr_apply_btn не реализована"
                assert hasattr(win, "_evaluate_jr_mismatch"), \
                    "FAIL: ENH-JR-1 — _evaluate_jr_mismatch не реализован"
                from PySide6.QtWidgets import QMessageBox
                orig_info = QMessageBox.information
                mb_calls = []
                QMessageBox.information = staticmethod(
                    lambda *a, **k: mb_calls.append(a)
                    or QMessageBox.StandardButton.Ok)
                orig_save = window_module.save_settings
                save_calls = []
                window_module.save_settings = \
                    lambda s_, path=None: save_calls.append(s_)
                try:
                    assert win.jr_mismatch_panel.isHidden(), \
                        "FAIL: плашка должна быть скрыта по умолчанию"
                    # триггер — ручное чтение «Из игры»
                    win.region_from_journal_btn.click()
                    assert not win.jr_mismatch_panel.isHidden(), \
                        "FAIL: плашка не появилась после триггера"
                    txt = win.missions_jr_mismatch_label.text()
                    assert "По журналу:" in txt and "Подставить из игры?" in txt, \
                        "FAIL: текст плашки: %s" % txt
                    # сама оценка настроек НЕ перезаписывает
                    assert s.ship_name == "Adder" and s.jump_range_ly == 15.0
                    n1 = len(save_calls)
                    win._evaluate_jr_mismatch()
                    assert len(save_calls) == n1, \
                        "FAIL: повторная оценка без клика не пишет настройки"
                    # применение — только по клику
                    win.missions_jr_apply_btn.click()
                    assert len(save_calls) == n1 + 1, \
                        "FAIL: apply — ровно +1 save_settings, было +%d" \
                        % (len(save_calls) - n1)
                    assert s.ship_name == "Type-6 Transporter"
                    assert abs(s.jump_range_ly - 13.38) < 1e-9
                    assert s.cargo_capacity_t == 50.0
                    assert win.jr_mismatch_panel.isHidden(), \
                        "FAIL: плашка не скрылась после подстановки"
                    assert not mb_calls, "FAIL: модалки на JR-пути быть не должно"
                finally:
                    window_module.save_settings = orig_save
                    QMessageBox.information = orig_info
            finally:
                win.close()
        finally:
            os.environ.pop("ED_JOURNAL_DIR", None)


def test_jr_old_loadout_plate_hidden():
    """Loadout старше трёх суток (или отсутствует) — плашка скрыта."""
    with tempfile.TemporaryDirectory() as d:
        os.environ["ED_JOURNAL_DIR"] = d
        try:
            _write_journal(d, loadout_age_days=4)
            qapp, win = _make_win(_mismatched_settings())
            try:
                assert hasattr(win, "_evaluate_jr_mismatch"), \
                    "FAIL: ENH-JR-1 — _evaluate_jr_mismatch не реализован"
                win._evaluate_jr_mismatch()
                assert win.jr_mismatch_panel.isHidden(), \
                    "FAIL: плашка видна при Loadout старше 3 суток"
            finally:
                win.close()
        finally:
            os.environ.pop("ED_JOURNAL_DIR", None)
    with tempfile.TemporaryDirectory() as d:
        os.environ["ED_JOURNAL_DIR"] = d
        try:
            _write_journal(d, with_loadout=False)
            qapp, win = _make_win(_mismatched_settings())
            try:
                assert hasattr(win, "_evaluate_jr_mismatch"), \
                    "FAIL: ENH-JR-1 — _evaluate_jr_mismatch не реализован"
                win._evaluate_jr_mismatch()
                assert win.jr_mismatch_panel.isHidden(), \
                    "FAIL: плашка видна без Loadout"
            finally:
                win.close()
        finally:
            os.environ.pop("ED_JOURNAL_DIR", None)


def test_jr_match_plate_hidden():
    """Корабль и дальность совпадают (в пределах 0.5 ly) — плашка скрыта."""
    with tempfile.TemporaryDirectory() as d:
        os.environ["ED_JOURNAL_DIR"] = d
        try:
            _write_journal(d)
            s = default_settings()
            s.ship_name = "Type-6 Transporter"
            s.jump_range_ly = 13.38
            qapp, win = _make_win(s)
            try:
                assert hasattr(win, "_evaluate_jr_mismatch"), \
                    "FAIL: ENH-JR-1 — _evaluate_jr_mismatch не реализован"
                win._evaluate_jr_mismatch()
                assert win.jr_mismatch_panel.isHidden(), \
                    "FAIL: плашка видна при совпадении корабля и дальности"
            finally:
                win.close()
        finally:
            os.environ.pop("ED_JOURNAL_DIR", None)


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
    print("%s test_ship_from_journal_btn: %d/%d" %
          ("OK" if not failed else "FAILED", len(tests) - failed, len(tests)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())