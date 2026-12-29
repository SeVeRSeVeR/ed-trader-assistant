"""F4 / ED-36 (пакет фич 2026-12-29, волна 2): спин «Радиус» при галочке
«Только система якоря» гасится ТОЛЬКО в охватах, где радиус не используется.

Логика — чистая функция app.window._radius_spin_enabled(area_mode,
only_anchor) + живое поведение окна:
  - охваты «Покупка в системе-якоре» (anchor) и «В текущей системе» (system)
    при галочке: кэш = ровно система якоря (sync_service.region_cache_path:
    region_<slug>_anchor.json, радиус в ключе не участвует) -> спин гаснет;
  - охваты «В радиусе R ly» (radius) и «В пределах N прыжков» (jumps):
    радиус задаёт охват/кэш -> спин активен при ЛЮБОМ состоянии галочки
    (раньше гасился безусловно — ED-36);
  - без галочки спин активен во всех охватах (радиус — часть ключа кэша);
  - зеркало на вкладку «Синхронизация» сохранено: там галочка по-прежнему
    гасит спин синка (синк только системы якоря, радиус не используется).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_radius_spin_gate.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_radius_gate_ud_")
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
    deadline = time.time() + 5.0
    while getattr(win, "_search_running", False) and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    return win, app


def test_pure_logic_matrix():
    """Чистая функция: матрица 4 охвата × 2 состояния галочки."""
    from app.window import _radius_spin_enabled
    # без галочки радиус участвует в ключе кэша во всех охватах
    for mode in ("anchor", "system", "radius", "jumps"):
        check(_radius_spin_enabled(mode, False) is True,
              "без галочки спин активен: %s" % mode)
    # с галочкой: anchor/system — радиус не используется; radius/jumps — задан охват
    check(_radius_spin_enabled("anchor", True) is False,
          "галочка + охват «Покупка в системе-якоре»: спин погашен")
    check(_radius_spin_enabled("system", True) is False,
          "галочка + охват «В текущей системе»: спин погашен")
    check(_radius_spin_enabled("radius", True) is True,
          "ED-36: галочка + охват «В радиусе»: спин активен")
    check(_radius_spin_enabled("jumps", True) is True,
          "ED-36: галочка + охват «В пределах N прыжков»: спин активен")
    # неизвестный/пустой охват трактуется как anchor (консервативно)
    check(_radius_spin_enabled("", True) is False, "пустой охват = anchor")
    check(_radius_spin_enabled(None, False) is True, "None-охват, без галочки")


def test_live_widget_behavior():
    """Живое поведение: галочка + смена охвата переключают enabled спина."""
    win, app = _make_win()
    try:
        spin = win.region_radius_spin
        chk = win.region_only_anchor_chk
        combo = win.area_mode_combo
        modes = {combo.itemData(i): i for i in range(combo.count())}
        check(set(modes) == {"anchor", "system", "radius", "jumps"},
              "охваты в комбо: %s" % sorted(modes))
        # старт: галочка выключена — спин активен в любом охвате
        check(not chk.isChecked(), "старт: галочка выключена")
        check(spin.isEnabled(), "старт: спин «Радиус» активен")
        # галочка ВКЛ при охвате anchor (дефолт) — спин гаснет
        chk.setChecked(True)
        app.processEvents()
        check(combo.currentData() == "anchor", "дефолтный охват — anchor")
        check(not spin.isEnabled(),
              "ED-36: галочка + anchor — спин погашен")
        # смена охвата при включённой галочке
        combo.setCurrentIndex(modes["radius"])
        app.processEvents()
        check(spin.isEnabled(),
              "ED-36: галочка + radius — спин АКТИВЕН (раньше гасся)")
        combo.setCurrentIndex(modes["jumps"])
        app.processEvents()
        check(spin.isEnabled(),
              "ED-36: галочка + jumps — спин АКТИВЕН (раньше гасся)")
        combo.setCurrentIndex(modes["system"])
        app.processEvents()
        check(not spin.isEnabled(),
              "галочка + system — спин погашен (радиус не используется)")
        combo.setCurrentIndex(modes["anchor"])
        app.processEvents()
        check(not spin.isEnabled(),
              "галочка + anchor — спин погашен (возврат)")
        # галочка ВЫКЛ — спин активен при смене охвата
        chk.setChecked(False)
        app.processEvents()
        check(spin.isEnabled(), "галочка снята в охвате anchor — спин активен")
        for m in ("system", "radius", "jumps", "anchor"):
            combo.setCurrentIndex(modes[m])
            app.processEvents()
            check(spin.isEnabled(),
                  "без галочки спин активен в охвате %s" % m)
        # зеркало «Синхронизация»: спин синка гасится галочкой БЕЗУСЛОВНО
        # (на вкладке синка охватов нет; галочка = кэш только системы якоря)
        chk.setChecked(True)
        app.processEvents()
        check(not win.sync_region_radius_spin.isEnabled(),
              "зеркало: спин радиуса синка погашен галочкой")
        chk.setChecked(False)
        app.processEvents()
        check(win.sync_region_radius_spin.isEnabled(),
              "зеркало: спин радиуса синка активен без галочки")
    finally:
        win.close()


def test_toggle_reads_current_coverage():
    """Обработчик галочки читает ТЕКУЩИЙ охват: в radius/jumps включение
    галочки НЕ гасит спин, в anchor/system — гасит."""
    win, app = _make_win()
    try:
        spin = win.region_radius_spin
        chk = win.region_only_anchor_chk
        combo = win.area_mode_combo
        modes = {combo.itemData(i): i for i in range(combo.count())}
        for m, expected in (("radius", True), ("jumps", True),
                            ("anchor", False), ("system", False)):
            combo.setCurrentIndex(modes[m])
            app.processEvents()
            chk.setChecked(True)
            app.processEvents()
            check(spin.isEnabled() is expected,
                  "галочка в охвате %s: спин активен=%s" % (m, expected))
            chk.setChecked(False)
            app.processEvents()
            check(spin.isEnabled(),
                  "галочка снята (охват %s): спин активен" % m)
    finally:
        win.close()


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("PASS: %s" % t.__name__)
    print("OK: %s — %d проверок" % (Path(__file__).name, CHECKS))
    return 0


if __name__ == "__main__":
    sys.exit(main())