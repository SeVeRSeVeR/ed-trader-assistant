"""E3-B (2027-01-02): персист пресетов «радиус+фильтры» между сессиями и
UI-хук цены топлива (открытый пункт E3-A).

Пункт 1 — round-trip каждого нового персист-поля (UI -> settings -> файл ->
новый виджет/загрузка): region_only_anchor, region_area_mode,
region_area_jumps, search_pad_size + хуки записи уже существующих полей
(max_hops, min_profit_cr, min_margin_pct, max_price_age_h, mode,
capital_cr — аудит E3-B выявил: восстановление было, записи из UI НЕ было).
Пункт 2 — чекбокс «Учитывать издержки топлива» ВЫКЛ по умолчанию (прежний
путь, fuel_cost_cr=None); включён без явной цены -> оценочная
(fuel_cost_source='estimate', в итогах [ОЦЕНКА]); явная цена -> приоритет
'user'; round-trip персиса флага/цены.

Self-check стиль app/tests (запуск из корня: python app/tests/test_e3b_presets_fuel_ui.py).
Реальный app/settings.json и профиль НЕ трогаются: round-trip'ы — во
временном каталоге; при автономном запуске профиль ED_TRADER_USER_DATA
изолируется (образец test_ui_smoke). 0 реальной сети (данные — фейк).
"""
import json
import os
import sys
import tempfile
from dataclasses import fields
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Самодостаточная изоляция профиля (образец test_ui_smoke): при прямом
# запуске персист-хук окна пишет в profile-путь — реальный профиль НЕ должен
# затрагиваться. setdefault сохраняет окружение run_all/run_target_tests.
if not os.environ.get("ED_TRADER_USER_DATA"):
    import atexit
    import shutil
    _UD = tempfile.mkdtemp(prefix="ed_e3b_ud_")
    os.environ["ED_TRADER_USER_DATA"] = _UD
    _JDIR = Path(_UD) / "empty_journal"
    _JDIR.mkdir(parents=True, exist_ok=True)
    os.environ["ED_JOURNAL_DIR"] = str(_JDIR)
    atexit.register(shutil.rmtree, _UD, ignore_errors=True)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


# ------------------------------------------------------- пункт 1: settings

NEW_FIELDS = ("region_only_anchor", "region_area_mode", "region_area_jumps",
              "search_pad_size", "session_fuel_cost_enabled",
              "session_fuel_price_cr_per_t")


def test_settings_defaults():
    from app.settings import AppSettings, default_settings
    s = default_settings()
    check(s.region_only_anchor is False, "дефолт region_only_anchor == False")
    check(s.region_area_mode == "anchor", "дефолт region_area_mode == 'anchor'")
    check(s.region_area_jumps == 3, "дефолт region_area_jumps == 3")
    check(s.search_pad_size == "", "дефолт search_pad_size == '' (любая)")
    check(s.session_fuel_cost_enabled is False,
          "дефолт session_fuel_cost_enabled == False (выкл — прежнее "
          "поведение)")
    check(s.session_fuel_price_cr_per_t is None,
          "дефолт session_fuel_price_cr_per_t == None (цена не задана; "
          "ноль «по умолчанию» запрещён)")
    names = {f.name for f in fields(AppSettings)}
    check(all(n in names for n in NEW_FIELDS),
          "все новые поля присутствуют в dataclass AppSettings")


def test_settings_old_file():
    """Soft-миграция: старый settings.json без новых полей -> дефолты,
    без warnings и без raise (образец test_settings_filters)."""
    from app.settings import load_settings
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        p.write_text(json.dumps({"player_system": "Sol",
                                 "capital_cr": 500_000}), encoding="utf-8")
        s, warnings = load_settings(p)
        check(s.region_only_anchor is False and s.region_area_mode == "anchor"
              and s.region_area_jumps == 3 and s.search_pad_size == ""
              and s.session_fuel_cost_enabled is False
              and s.session_fuel_price_cr_per_t is None,
              "старый файл без полей E3-B -> дефолты")
        check(not any(n in w for w in warnings for n in NEW_FIELDS),
              "отсутствие новых полей НЕ даёт warnings: %s" % warnings)
        check(s.capital_cr == 500_000, "остальные поля прочитаны как обычно")


def test_settings_roundtrip():
    from app.settings import load_settings, save_settings, default_settings
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        s = default_settings()
        s.region_only_anchor = True
        s.region_area_mode = "jumps"
        s.region_area_jumps = 7
        s.search_pad_size = "L"
        s.session_fuel_cost_enabled = True
        # Целая цена: существующее правило CR-4 _type_ok для nullable-
        # чисел принимает только целые (как max_price_age_h); спин цены в
        # диалога — целый, дробная цена в settings.json не возникает.
        s.session_fuel_price_cr_per_t = 61.0
        save_settings(s, p)
        data = json.loads(p.read_text(encoding="utf-8"))
        check(data.get("session_fuel_price_cr_per_t") == 61.0,
              "asdict: цена топлива записана")
        loaded, warnings = load_settings(p)
        check(loaded == s, "round-trip: load(save(s)) == s")
        check(warnings == [], "round-trip без warnings, получено: %s"
              % warnings)


def test_settings_bad_values():
    """Вне набора/диапазона -> дефолт + warning (не raise); ноль цены
    топлива запрещён."""
    from app.settings import load_settings
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        p.write_text(json.dumps({
            "region_area_mode": "bogus",
            "region_area_jumps": 0,
            "search_pad_size": "XL",
            "region_only_anchor": "yes",
            "session_fuel_cost_enabled": 1,
            "session_fuel_price_cr_per_t": 0,
        }), encoding="utf-8")
        s, warnings = load_settings(p)
        check(s.region_area_mode == "anchor", "region_area_mode 'bogus' -> 'anchor'")
        check(s.region_area_jumps == 3, "region_area_jumps 0 -> 3")
        check(s.search_pad_size == "", "search_pad_size 'XL' -> ''")
        check(s.region_only_anchor is False,
              "region_only_anchor 'yes' -> False (bool НЕ считается int)")
        check(s.session_fuel_cost_enabled is False,
              "session_fuel_cost_enabled 1 -> False")
        check(s.session_fuel_price_cr_per_t is None,
              "цена 0 -> None (ноль «по умолчанию» запрещён)")
        check(len(warnings) >= 6,
              "warning на каждое битое поле, получено: %s" % warnings)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        p.write_text(json.dumps({"session_fuel_price_cr_per_t": -5.0}),
                     encoding="utf-8")
        s, warnings = load_settings(p)
        check(s.session_fuel_price_cr_per_t is None,
              "отрицательная цена -> None")
        check(any("session_fuel_price_cr_per_t" in w for w in warnings),
              "warning по отрицательной цене есть")


# --------------------------------------------- пункт 2: хелпер и строки итогов

def test_session_fuel_cfg_fields():
    """Маппинг параметров диалога в поля SessionPlanConfig: выкл -> прежнее
    поведение; вкл без цены -> оценка; вкл с ценой -> приоритет user."""
    from app.window import _session_fuel_cfg_fields
    off = _session_fuel_cfg_fields({})
    check(off == {"fuel_price_cr_per_t": None,
                  "use_fuel_price_estimate": False},
          "выключено -> None/False (прежний путь): %s" % off)
    off2 = _session_fuel_cfg_fields({"use_fuel_estimate": False,
                                     "fuel_price_cr_per_t": 80.0})
    check(off2 == {"fuel_price_cr_per_t": None,
                   "use_fuel_price_estimate": False},
          "выключено при заданной цене -> цена НЕ передаётся: %s" % off2)
    est = _session_fuel_cfg_fields({"use_fuel_estimate": True})
    check(est == {"fuel_price_cr_per_t": None,
                  "use_fuel_price_estimate": True},
          "включено без цены -> оценка: %s" % est)
    user = _session_fuel_cfg_fields({"use_fuel_estimate": True,
                                     "fuel_price_cr_per_t": 80})
    check(user == {"fuel_price_cr_per_t": 80.0,
                   "use_fuel_price_estimate": True},
          "включено с ценой -> цена: %s" % user)
    zero = _session_fuel_cfg_fields({"use_fuel_estimate": True,
                                     "fuel_price_cr_per_t": 0})
    check(zero["fuel_price_cr_per_t"] is None and zero[
        "use_fuel_price_estimate"] is True,
          "нулевая цена -> «оценка» (ноль как цена запрещён): %s" % zero)
    from app.session_planner import SessionPlanConfig
    cfg = SessionPlanConfig(**user)
    check(cfg.fuel_price_cr_per_t == 80.0
          and cfg.use_fuel_price_estimate is True,
          "SessionPlanConfig принимает поля топлива")
    cfg2 = SessionPlanConfig(**off)
    check(cfg2.fuel_price_cr_per_t is None
          and cfg2.use_fuel_price_estimate is False,
          "дефолты конфига — прежнее поведение")


def test_fuel_engine_and_lines():
    """Движок (E3-A, только импорт) + строки итогов window.py: [ОЦЕНКА] /
    «цена пользователя» / None — «неизвестно» != 0."""
    from app.chain_engine import (FUEL_PRICE_ESTIMATE_CR_PER_T,
                                  resolve_fuel_cost_cr)
    from app.window import (_chain_fuel_cost_line, _fuel_cost_source_note,
                            _plan_fuel_cost_line)
    check(FUEL_PRICE_ESTIMATE_CR_PER_T == 50.0,
          "оценочная цена ~50 CR/т (константа E3-A)")
    cost, src = resolve_fuel_cost_cr(2.0, None, True)
    check(cost == 100.0 and src == "estimate",
          "оценка без цены: 2 т -> 100 CR, source=estimate: %s/%s" % (cost, src))
    cost, src = resolve_fuel_cost_cr(2.0, 80.0, True)
    check(cost == 160.0 and src == "user",
          "явная цена приоритетна: 2 т -> 160 CR, source=user")
    cost, src = resolve_fuel_cost_cr(2.0, None, False)
    check(cost is None and src is None,
          "выключено -> (None, None) — «неизвестно», НЕ ноль")
    plan_est = SimpleNamespace(fuel_cost_cr=100.0,
                               fuel_cost_source="estimate")
    line = _plan_fuel_cost_line(plan_est)
    check(line is not None and "[ОЦЕНКА]" in line and "100" in line,
          "строка итогов [ОЦЕНКА]: %s" % line)
    plan_user = SimpleNamespace(fuel_cost_cr=160.0,
                                fuel_cost_source="user")
    line = _plan_fuel_cost_line(plan_user)
    check(line is not None and "цена пользователя" in line,
          "строка итогов «цена пользователя»: %s" % line)
    plan_none = SimpleNamespace(fuel_cost_cr=None, fuel_cost_source=None)
    check(_plan_fuel_cost_line(plan_none) is None,
          "стоимость не считалась -> строки НЕТ (прежнее поведение)")
    check(_chain_fuel_cost_line(
        SimpleNamespace(fuel_cost_cr=50.0, fuel_cost_source="estimate"))
        is not None, "строка цепочки рендерится (хелпер E3-A)")
    check("[ОЦЕНКА]" in _fuel_cost_source_note("estimate")
          and _fuel_cost_source_note("user") == "цена пользователя",
          "пометки источника")


# ------------------------------------------------------- пункт 2: диалог

def _dialog(app, **kw):
    from app.window import SessionPlanDialog
    stations = [("A Station", 1), ("B Station", 2)]
    return SessionPlanDialog(None, "Sol", stations, "Test ship (30 т)",
                             "1 000 000 CR", None, **kw)


def test_dialog_fuel_defaults(app):
    from app.window import _session_fuel_cfg_fields
    dlg = _dialog(app)
    check(dlg.fuel_cost_chk.isChecked() is False,
          "чекбокс «Учитывать издержки топлива» ВЫКЛ по умолчанию")
    check(dlg.fuel_price_spin.isEnabled() is False,
          "спин цены выключен при выключенном чекбоксе")
    tip = dlg.fuel_cost_chk.toolTip()
    check("50 CR/т" in tip and "бесплатна" in tip
          and "elite-dangerous.fandom.com/wiki/Fuel" in tip,
          "тултип чекбокса: оценка ~50 CR/т + скугин бесплатен + источник")
    params = dlg.plan_params()
    check(params["use_fuel_estimate"] is False
          and params["fuel_price_cr_per_t"] is None,
          "plan_params по умолчанию: выкл/None (прежний путь): %s" % params)
    check(_session_fuel_cfg_fields(params) == {
        "fuel_price_cr_per_t": None, "use_fuel_price_estimate": False},
          "дефолт диалога -> прежнее поведение конфига")


def test_dialog_fuel_from_settings(app):
    from app.window import _session_fuel_cfg_fields
    dlg = _dialog(app, fuel_cost_enabled=True, fuel_price_cr_per_t=73.6)
    check(dlg.fuel_cost_chk.isChecked() is True,
          "галочка восстановлена из settings")
    check(dlg.fuel_price_spin.isEnabled() is True
          and dlg.fuel_price_spin.value() == 73,
          "явная цена восстановлена (73.6 -> спин 73)")
    params = dlg.plan_params()
    check(params["use_fuel_estimate"] is True
          and params["fuel_price_cr_per_t"] == 73.0,
          "plan_params: флаг + цена: %s" % params)
    fields_map = _session_fuel_cfg_fields(params)
    check(fields_map["fuel_price_cr_per_t"] == 73.0,
          "конфиг получает явную цену (приоритет user)")
    dlg.fuel_cost_chk.setChecked(False)
    check(dlg.fuel_price_spin.isEnabled() is False,
          "снятие галочки гасит спин цены")
    dlg2 = _dialog(app, fuel_cost_enabled=True, fuel_price_cr_per_t=None)
    check(dlg2.fuel_price_spin.value() == 0
          and dlg2.plan_params()["fuel_price_cr_per_t"] is None,
          "включено без цены -> «оценка» (0 спина = не задана)")


# ------------------------------------------- пункт 1: round-trip через окно

class FakeDataLayer:
    """Минимальный duck-typing фейк (0 сети): пустые системы/корабли —
    автопоиск честно уходит в состояние ошибки «Корабль не выбран»."""

    def get_systems(self):
        return []

    def get_ships(self):
        return []

    def get_stations(self, system_id=None):
        return []

    def get_market_rows(self, liquid_only=False):
        return []

    def get_commodity_categories(self):
        return []


def test_mainwindow_presets_roundtrip(app):
    from app.main import SyncBridge
    from app.settings import default_settings, load_settings, save_settings
    from app.window import MainWindow

    s = default_settings()
    s.region_only_anchor = True
    s.region_area_mode = "radius"
    s.region_area_jumps = 7
    s.search_pad_size = "M"
    s.max_hops = 5
    save_settings(s)  # профильный файл — читается хуками персиса окна
    bridge = SyncBridge(app)
    win = MainWindow(FakeDataLayer(), s, bridge)

    # восстановление из settings при построении окна
    check(win.region_only_anchor_chk.isChecked() is True,
          "region_only_anchor восстановлен")
    check(win.sync_region_only_anchor_chk.isChecked() is True,
          "зеркало «Только система якоря» на вкладке «Синхронизация»")
    check(win.area_mode_combo.currentData() == "radius",
          "region_area_mode восстановлен (охват 'radius')")
    check(win.area_jumps_spin.value() == 7,
          "region_area_jumps восстановлен (7)")
    check(win.pad_combo.currentData() == "M",
          "search_pad_size восстановлен ('M')")
    check(win.region_max_hops_spin.value() == 5,
          "max_hops восстановлен (5)")

    # действия пользователя -> файл настроек
    win.region_only_anchor_chk.setChecked(False)
    win.area_mode_combo.setCurrentIndex(0)          # 'anchor'
    win.area_jumps_spin.setValue(4)
    win.pad_combo.setCurrentIndex(0)                # 'любая'
    win.region_max_hops_spin.setValue(0)            # 'без лимита'
    loaded, warnings = load_settings()
    check(loaded.region_only_anchor is False,
          "region_only_anchor: UI -> settings")
    check(loaded.region_area_mode == "anchor",
          "region_area_mode: UI -> settings")
    check(loaded.region_area_jumps == 4, "region_area_jumps: UI -> settings")
    check(loaded.search_pad_size == "",
          "search_pad_size: UI -> settings ('любая' -> '')")
    check(loaded.max_hops is None,
          "max_hops: 0 = «без лимита» -> None в settings")

    # хуки записи СУЩЕСТВУЮЩИХ полей (аудит E3-B: записи из UI не было)
    win.min_profit_edit.setValue(4242)
    win.min_margin_edit.setValue(3.5)
    win.age_check.setChecked(True)
    win.age_edit.setValue(9)
    win.mode_combo.setCurrentIndex(
        win.mode_combo.findData("from_station"))
    win.capital_edit.setText("555000")
    win.capital_edit.editingFinished.emit()
    loaded, warnings = load_settings()
    check(loaded.min_profit_cr == 4242, "min_profit_cr: UI -> settings")
    check(loaded.min_margin_pct == 3.5, "min_margin_pct: UI -> settings")
    check(loaded.max_price_age_h == 9.0,
          "max_price_age_h: чекбокс ВКЛ -> 9 ч в settings")
    check(loaded.mode == "from_station", "mode: UI -> settings")
    check(loaded.capital_cr == 555000, "capital_cr: UI -> settings")
    win.age_check.setChecked(False)
    loaded, _ = load_settings()
    check(loaded.max_price_age_h is None,
          "max_price_age_h: чекбокс ВЫКЛ -> None («без фильтра»)")

    # второй запуск: значения переживают перезапуск
    win.close()
    s2, _ = load_settings()
    check(s2.region_area_jumps == 4 and s2.region_area_mode == "anchor"
          and s2.search_pad_size == "" and s2.max_hops is None,
          "файл после действий пользователя готов ко «второму запуску»")
    win2 = MainWindow(FakeDataLayer(), s2, bridge)
    check(win2.area_jumps_spin.value() == 4
          and win2.area_mode_combo.currentData() == "anchor"
          and win2.region_max_hops_spin.value() == 0
          and win2.min_profit_edit.value() == 4242
          and win2.min_margin_edit.value() == 3.5
          and win2.mode_combo.currentData() == "from_station"
          and win2.capital_edit.text() == "555000",
          "второй запуск: контролы восстановлены из персиснувших значений")
    win2.close()


def test_session_fuel_persist_roundtrip(app):
    """Пункт 2: флаг/цена топлива — UI(диалог) -> settings -> новый диалог;
    персист-хук окна + инициализация диалога из settings (образец вызова
    _open_session_plan_dialog)."""
    from app.main import SyncBridge
    from app.settings import default_settings, load_settings, save_settings
    from app.window import (MainWindow, SessionPlanDialog,
                            _session_fuel_cfg_fields)

    s = default_settings()
    save_settings(s)
    bridge = SyncBridge(app)
    win = MainWindow(None, s, bridge)
    # «Построить план» с включённым учётом и ценой 55 CR/т
    dlg = SessionPlanDialog(win, "Sol", [("A Station", 1)], "Ship (30 т)",
                            "1 CR", None, fuel_cost_enabled=True,
                            fuel_price_cr_per_t=55.0)
    params = dlg.plan_params()
    win._persist_session_fuel_params(params)
    loaded, warnings = load_settings()
    check(loaded.session_fuel_cost_enabled is True,
          "флаг учёта топлива: диалог -> settings")
    check(loaded.session_fuel_price_cr_per_t == 55.0,
          "цена топлива: диалог -> settings")
    check(not [w for w in warnings if "fuel" in w],
          "персист без warnings: %s" % warnings)
    # «второй запуск»: новый диалог получает дефолты из settings
    dlg2 = SessionPlanDialog(win, "Sol", [("A Station", 1)], "Ship (30 т)",
                             "1 CR", None,
                             fuel_cost_enabled=bool(
                                 getattr(loaded, "session_fuel_cost_enabled",
                                         False)),
                             fuel_price_cr_per_t=getattr(
                                 loaded, "session_fuel_price_cr_per_t",
                                 None))
    check(dlg2.fuel_cost_chk.isChecked() is True
          and dlg2.fuel_price_spin.value() == 55,
          "второй запуск: чекбокс и цена восстановлены из settings")
    check(_session_fuel_cfg_fields(dlg2.plan_params()) == {
        "fuel_price_cr_per_t": 55.0, "use_fuel_price_estimate": True},
          "конфиг второго запуска получает user-цену")
    # выключение -> прежнее поведение
    win._persist_session_fuel_params({"use_fuel_estimate": False,
                                      "fuel_price_cr_per_t": None})
    loaded, _ = load_settings()
    check(loaded.session_fuel_cost_enabled is False
          and loaded.session_fuel_price_cr_per_t is None,
          "выключено -> дефолты (прежний путь, fuel_cost_cr=None)")
    win.close()


# ------------------------------------------------------------------ запуск

def main():
    test_settings_defaults()
    test_settings_old_file()
    test_settings_roundtrip()
    test_settings_bad_values()
    test_session_fuel_cfg_fields()
    test_fuel_engine_and_lines()
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    test_dialog_fuel_defaults(app)
    test_dialog_fuel_from_settings(app)
    test_mainwindow_presets_roundtrip(app)
    test_session_fuel_persist_roundtrip(app)
    print("OK test_e3b_presets_fuel_ui: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())