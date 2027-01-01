"""Тесты app/fit_power_priorities.py — приоритеты питания и два баланса
мощности (волна 2, заказ W2-J3, DOD п.5).

Изоляция:fixtures — чистые словари позиций с заданными power/pp_gen;
настоящий knowledge/ed.db читается mode=ro только в тесте реальных grp и
пропускается при его отсутствии. Сеть не используется (отдельный тест
патчит socket в «падающий»). Запуск из корня:
`python _scratch/night-fit-tools/run_target_tests.py app/tests/test_fit_power_priorities.py`."""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import fit_power_priorities as fpp  # noqa: E402
from app.fit_power_priorities import (  # noqa: E402
    compute_priority_plan, format_priority_checklist,
)

# Классический пример перегруза: pp_gen=30 МВт.
#   критическая группа: t=9 + pd=2 + sg=6 + ls=1 + 2 орудия×3 = 24 (влезает)
#   полёт (стволы убраны, оружие 0): 24-6 + fsd=3 + отключаемые 6 = 27 (влезает)
#   бой (полное): 27 + 6 оружия = 33 > 30 — перегруз
#   снятие группы 5 (топливозаборник+сканеры = 6): 27 <= 30 — сходится
PP_GEN = 30


def _base_positions():
    return [
        {"key": "t1", "label": "Двигатели", "grp": "t", "kind": "standard",
         "power": 9},
        {"key": "pd1", "label": "Распределитель", "grp": "pd", "kind": "standard",
         "power": 2},
        {"key": "sg1", "label": "Генератор щита", "grp": "sg", "kind": "internal",
         "power": 6},
        {"key": "ls1", "label": "Life Support", "grp": "ls", "kind": "standard",
         "power": 1, "rating": "E"},
        {"key": "w1", "label": "Мультикэннон №1", "grp": "mc", "kind": "hardpoint",
         "power": 3},
        {"key": "w2", "label": "Мультикэннон №2", "grp": "mc", "kind": "hardpoint",
         "power": 3},
        {"key": "fsd1", "label": "FSD", "grp": "fsd", "kind": "standard",
         "power": 3},
        {"key": "fs1", "label": "Fuel Scoop", "grp": "fs", "kind": "internal",
         "power": 2},
        {"key": "kw1", "label": "Сканер килл-варрант", "grp": "kw",
         "kind": "utility", "power": 1},
        {"key": "cs1", "label": "Грузовой сканер", "grp": "cs", "kind": "hardpoint",
         "power": 1},
        {"key": "ws1", "label": "Сканер вейков", "grp": "ws", "kind": "utility",
         "power": 1},
        {"key": "xs1", "label": "Ксено-сканер", "grp": "xs", "kind": "utility",
         "power": 1},
    ]


def test_auto_shed_classic_overload():
    plan = compute_priority_plan(_base_positions(), PP_GEN)
    assert plan["pp_gen_mw"] == 30.0
    # честный перегруз без снятия: combat_draw_mw_full = 33 > 30
    assert plan["combat_draw_mw_full"] == 33.0
    assert plan["combat_ok"] is False
    # после детерминированного снятия группы 5 фит сходится
    assert plan["combat_draw_mw_after_shed"] == 27.0
    assert plan["combat_ok_after_shed"] is True
    assert plan["combat_balance_mw"] == 3.0
    assert plan["requires_ingame_priorities"] is True
    shed = plan["combat_shed_groups"]
    assert len(shed) == 1 and shed[0]["group"] == 5
    mods = shed[0]["modules"]
    # снимаются именно Fuel Scoop и сканеры...
    for label in ("Fuel Scoop", "Сканер килл-варрант", "Грузовой сканер",
                  "Сканер вейков", "Ксено-сканер"):
        assert label in mods, mods
    # ...и НЕ снимаются критические модули и оружие
    for label in ("Двигатели", "Распределитель", "Генератор щита",
                  "Life Support", "Мультикэннон №1", "Мультикэннон №2", "FSD"):
        assert label not in mods, mods
    # схема «защищённые=1, вспомогательные=3, отключаемые=5»
    groups = {a["label"]: a["group"] for a in plan["assignments"]}
    assert groups["Двигатели"] == 1 and groups["Генератор щита"] == 1
    assert groups["Life Support"] == 1 and groups["Мультикэннон №1"] == 1
    assert groups["FSD"] == 3 and groups["Fuel Scoop"] == 5


def test_flight_mode_weapons_zero_and_flight_ok():
    plan = compute_priority_plan(_base_positions(), PP_GEN)
    # стволы убраны: оружие 0 МВт → 27 МВт, остаток 3
    assert plan["flight_draw_mw"] == 27.0
    assert plan["flight_balance_mw"] == 3.0
    assert plan["flight_ok"] is True
    # потребление в полёте ниже, чем полное в бою
    assert plan["flight_draw_mw"] < plan["combat_draw_mw_full"]
    # модуль с On=True/фlag absent потребляет; On=False — не потребляет
    pos = _base_positions()
    pos[7]["on"] = False  # Fuel Scoop выключен игроком
    plan2 = compute_priority_plan(pos, PP_GEN)
    assert plan2["flight_draw_mw"] == 25.0
    assert plan2["combat_draw_mw_full"] == 31.0


def test_flight_overload_is_critical_not_masked():
    # перегруз и в мирном режиме — критическая ошибка баланса,
    # приоритеты её НЕ маскируют
    plan = compute_priority_plan(_base_positions(), 20)
    assert plan["flight_ok"] is False
    assert plan["flight_balance_mw"] == -7.0
    assert plan["combat_ok_after_shed"] is False
    assert any("полёт" in w or "критическая" in w for w in plan["warnings"]), \
        plan["warnings"]


def test_fsd_not_shed_by_default_and_warning_when_allowed():
    # фит без сканеров: отключаемый только Fuel Scoop (2 МВт)
    pos = [p for p in _base_positions() if p["grp"] not in ("kw", "cs", "ws", "xs")]
    gen = 25
    plan = compute_priority_plan(pos, gen)  # allow_fsd_shed=False по умолчанию
    assert plan["combat_draw_mw_full"] == 29.0
    # даже после снятия Fuel Scoop не хватает: FSD по умолчанию НЕ снимается
    assert plan["combat_draw_mw_after_shed"] == 27.0
    assert plan["combat_ok_after_shed"] is False
    assert all("FSD" not in g["modules"] for g in plan["combat_shed_groups"])
    # явное разрешение снять FSD — снимается + обязательное предупреждение
    plan2 = compute_priority_plan(pos, gen, allow_fsd_shed=True)
    assert plan2["combat_ok_after_shed"] is True
    assert any("FSD" in g["modules"] for g in plan2["combat_shed_groups"])
    assert any("мгновенный гиперпрыжок" in w for w in plan2["warnings"]), \
        plan2["warnings"]


def test_afmu_shed_only_when_allowed():
    pos = _base_positions() + [
        {"key": "am1", "label": "AFMU", "grp": "am", "kind": "internal",
         "power": 1},
    ]
    plan = compute_priority_plan(pos, PP_GEN)
    assert all("AFMU" not in g["modules"] for g in plan["combat_shed_groups"])
    plan2 = compute_priority_plan(pos, PP_GEN, allow_afmu_shed=True)
    assert any("AFMU" in g["modules"] for g in plan2["combat_shed_groups"])
    assert any("ремонт" in w for w in plan2["warnings"]), plan2["warnings"]


def test_scb_protected_by_default():
    pos = _base_positions() + [
        {"key": "scb1", "label": "SCB", "grp": "scb", "kind": "internal",
         "power": 1},
    ]
    plan = compute_priority_plan(pos, 34)  # 33+1=34 — ровно генератор
    groups = {a["label"]: a["group"] for a in plan["assignments"]}
    assert groups["SCB"] == 1  # SCB нужен в бою — защищён по умолчанию
    assert all("SCB" not in g["modules"] for g in plan["combat_shed_groups"])
    plan2 = compute_priority_plan(pos, 33, allow_scb_shed=True)
    assert any("SCB" in g["modules"] for g in plan2["combat_shed_groups"])


def test_ls_never_auto_shedded_and_custom_minutes_warning():
    # auto: LS никогда не в отключаемых
    plan = compute_priority_plan(_base_positions(), PP_GEN)
    assert all("Life Support" not in g["modules"]
               for g in plan["combat_shed_groups"])
    # custom: LS в группе 5 → жёсткое предупреждение с минутами по рейтингу
    pos = _base_positions()
    ls_idx = next(i for i, p in enumerate(pos) if p["grp"] == "ls")
    plan2 = compute_priority_plan(pos, PP_GEN, priority_profile="custom",
                                  custom_assignments={ls_idx: 5})
    warn = [w for w in plan2["warnings"] if "Life Support" in w]
    assert warn, plan2["warnings"]
    assert "ОПАСНО" in warn[0] and "Remlok" in warn[0]
    # рейтинг E → 5 минут подставлено в текст
    assert "5 мин" in warn[0], warn[0]
    # нестандартная буква — честное «время не указано»
    pos[ls_idx]["rating"] = "F"
    plan3 = compute_priority_plan(pos, PP_GEN, priority_profile="custom",
                                  custom_assignments={ls_idx: 5})
    assert any("время не указано" in w for w in plan3["warnings"]), plan3["warnings"]


def test_priority_1_overflow():
    # критическая группа сама не влезает в генератор
    pos = [p for p in _base_positions() if p["grp"] not in ("kw", "cs", "ws", "xs", "fs")]
    plan = compute_priority_plan(pos, 10)
    assert plan["priority_1_overflow"] is True
    assert plan["priority_1_draw_mw"] == 24.0
    assert plan["combat_ok_after_shed"] is False
    assert any("порядок отключения внутри одной группы в игре не гарантирован"
               in w for w in plan["warnings"]), plan["warnings"]


def test_custom_value_range_errors():
    pos = _base_positions()
    for bad in ({0: 0}, {0: 6}, {len(pos): 3}, {-1: 3}):
        try:
            compute_priority_plan(pos, PP_GEN, priority_profile="custom",
                                  custom_assignments=bad)
        except ValueError as e:
            assert str(e)
        else:
            raise AssertionError("ожидался ValueError для %r" % (bad,))
    # неизвестный профиль — тоже явная ошибка
    try:
        compute_priority_plan(pos, PP_GEN, priority_profile="turbo")
    except ValueError:
        pass
    else:
        raise AssertionError("ожидался ValueError для неизвестного профиля")


def test_all_standard_honest_shortage():
    # «как стандарт в игре»: все в одной группе 3, без авто-снятия —
    # честная нехватка энергии при раскрытых стволах
    plan = compute_priority_plan(_base_positions(), PP_GEN,
                                 priority_profile="all_standard")
    assert all(a["group"] == 3 for a in plan["assignments"])
    assert plan["combat_shed_groups"] == []
    assert plan["combat_draw_mw_after_shed"] == plan["combat_draw_mw_full"]
    assert plan["combat_ok_after_shed"] is False
    assert plan["requires_ingame_priorities"] is False


def test_checklist_and_journal_loadout():
    pos = _base_positions()
    plan = compute_priority_plan(
        pos, PP_GEN,
        loadout_modules=[{"Item": "Thrusters", "Priority": 2, "On": True},
                         {"Item": "Fuel Scoop", "Priority": 0, "On": True}])
    assert plan["journal_loadout_power"] is not None
    jmod = {m["item"]: m for m in plan["journal_loadout_power"]["modules"]}
    assert jmod["Thrusters"]["priority_journal"] == 2
    assert jmod["Fuel Scoop"]["priority_journal"] == 0
    lines = format_priority_checklist(plan)
    text = "\n".join(lines)
    assert isinstance(lines, list) and lines
    # человеческие подписи групп
    assert "Двигатели" in text and "Генератор щита" in text
    assert "отключать последним" in text  # группа 1
    assert "Fuel Scoop" in text and "отключать первыми" in text  # группа 5
    # напоминание о сбросе после крафта/замены
    assert "после крафта" in text and "сбрасывается" in text
    # никаких обещаний автозаписи в игру и команд «смените 2 на 5»
    assert "автоматически установ" not in text.lower()
    assert "смените" not in text.lower()
    assert "2 на 5" not in text
    # шкала журнала — только «как записано», без калибровки (CLIENT_CHECKS C-32)
    assert "как записано" in text
    # пояснение про WEP присутствует в предупреждениях плана
    assert any("WEP" in w and "НЕ увеличивают" in w for w in plan["warnings"])
    # обязательное пояснение про сброс приоритета
    assert any("сбрасывается на максимальный" in w for w in plan["warnings"])


def test_no_network_calls():
    import socket
    import ssl

    def _boom(*a, **k):
        raise AssertionError("сетевой вызов в расчёте приоритетов!")

    orig = (socket.socket, socket.create_connection, socket.getaddrinfo,
            ssl.SSLContext)
    socket.socket = _boom
    socket.create_connection = _boom
    socket.getaddrinfo = _boom
    try:
        plan = compute_priority_plan(_base_positions(), PP_GEN)
        format_priority_checklist(plan)
    finally:
        (socket.socket, socket.create_connection, socket.getaddrinfo,
         ssl.SSLContext) = orig


def test_real_grps_from_edb_readonly():
    db = ROOT / "knowledge" / "ed.db"
    if not db.is_file():
        return  # БД нет — тест пропускается (само-изоляция)
    con = sqlite3.connect("file:%s?mode=ro" % db.as_posix(), uri=True)
    try:
        def grp_of(name):
            return {r[0] for r in con.execute(
                "SELECT DISTINCT grp FROM modules WHERE name=?", (name,))}
        # Fuel Scoop — фактический grp 'fs' (не 'fuelscoop') в нашей константе
        assert grp_of("Fuel Scoop") == {"fs"}
        assert "fs" in fpp.SHED_FUEL_GRPS
        # сканеры: фактические grp покрыты константой SCANNER_GRPS
        scanners = ("Kill Warrant Scanner", "Cargo Scanner",
                    "Frame Shift Wake Scanner", "Xeno Scanner")
        for name in scanners:
            grps = grp_of(name)
            assert grps, "модуль %r не найден в ed.db" % name
            assert grps <= fpp.SCANNER_GRPS, (name, grps)
        # FSD и базовые группы — фактические значения из БД
        assert grp_of("Frame Shift Drive") == {"fsd"}
        assert fpp.FSD_GRP == "fsd"
        assert grp_of("Life Support") == {"ls"} and "ls" in fpp.CRITICAL_GRPS
        assert grp_of("Thrusters") & {"t"} and "t" in fpp.CRITICAL_GRPS
        assert grp_of("Power Distributor") == {"pd"} and "pd" in fpp.CRITICAL_GRPS
        assert grp_of("Shield Generator") == {"sg"} and "sg" in fpp.CRITICAL_GRPS
    finally:
        con.close()


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("ok:", t.__name__)
    print("FIT POWER PRIORITIES: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())