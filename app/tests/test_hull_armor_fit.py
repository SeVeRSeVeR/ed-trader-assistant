"""Тесты чистых формул брони/массы (app/hull_armor.py) и параметра
bulkhead_mass_t в fit_engine.compute_power_stats — волна 1 EXEC-02-CORE
(вердикт этапа 01 §5/§5.4/§7.1/§10.2 файл 1; инструкция этапа 02 §1).

Эталонные числа — вердикт 01 §5.4 (Python: baseArmour=260, hullMass=350):
  Lightweight Alloy        mass=0  hullboost=0.8  -> броня 468,   масса 350
  Reinforced Alloy         mass=26 hullboost=1.52 -> броня 655.2, масса 376
  Military Grade Composite mass=53 hullboost=2.5  -> броня 910,   масса 403
Сырые значения сверяются с реальным data/coriolis/ships/python.json (bO/bP/bQ).
Производные числа (468/655.2/910) — РАСЧЁТ по формуле источника
(Calculations.js:616), НЕ игровой факт: игровая сверка не выполнена
(CLIENT_CHECKS этапа 02/12).

Слой HRP: значение промилле — СИНТЕТИЧЕСКОЕ (1234), явно помечено ниже;
игровые данные HRP НЕ выдумываются (вердикт §5.2: формула промилле / 10000).

Тест отсутствия сети (инструкция этапа 02 §1 «Сеть приложения не добавляется»):
мок socket/urllib/requests -> любое подключение бросает исключение; функции
расчёта должны отработать без обращения к мокам.

Изоляция: ED_TRADER_USER_DATA/ED_JOURNAL_DIR во временную папку ДО импортов
app. Реальная ed.db НЕ читается (каталог не требуется: compute_power_stats
вызывается с минимальными входными списками). Запуск:
`python app/tests/test_hull_armor_fit.py` (или run_all.py). БЕЗ pytest.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
_TMP = tempfile.TemporaryDirectory(prefix="ed_hull_armor_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "ud")
os.environ["ED_JOURNAL_DIR"] = str(Path(_TMP.name) / "j_empty")
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

from app import hull_armor as ha  # noqa: E402
from app import fit_engine as fe  # noqa: E402

FAILURES: list[str] = []


def ok(cond: bool, msg: str) -> None:
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def close(a: float, b: float, tol: float = 1e-9) -> bool:
    return abs(a - b) <= tol


# --- эталон из вердикта 01 §5.4 (Python baseArmour=260, hullMass=350) --------
PY_ARMOUR = 260.0
PY_HULL_MASS = 350.0
# (id, имя, масса т, hullboost, эталонная броня, эталонная масса корпуса) — вердикт §5.4
BULKHEADS = [
    ("bO", "Lightweight Alloy", 0.0, 0.8, 468.0, 350.0),
    ("bP", "Reinforced Alloy", 26.0, 1.52, 655.2, 376.0),
    ("bQ", "Military Grade Composite", 53.0, 2.5, 910.0, 403.0),
]


def run() -> int:
    print("== формулы bulkhead_armor / hull_mass_with_bulkhead (эталон §5.4) ==")
    for bid, name, mass_t, hullboost, ref_armor, ref_mass in BULKHEADS:
        got = ha.bulkhead_armor(PY_ARMOUR, hullboost)
        ok(close(got, ref_armor),
           "bulkhead_armor(260, %s) [%s] = %.4f == эталон %.1f" % (hullboost, name, got, ref_armor))
        got_m = ha.hull_mass_with_bulkhead(PY_HULL_MASS, mass_t)
        ok(close(got_m, ref_mass),
           "hull_mass_with_bulkhead(350, %s) [%s] = %.4f == эталон %.1f" % (mass_t, name, got_m, ref_mass))
    # Lightweight (mass=0) — масса голого корпуса, удвоения нет (вердикт §5.3)
    ok(close(ha.hull_mass_with_bulkhead(PY_HULL_MASS, 0.0), PY_HULL_MASS),
       "Lightweight mass=0 -> масса == hullMass (удвоения нет)")

    print("== сырые значения из реального data/coriolis/ships/python.json ==")
    pj = json.loads((ROOT / "data" / "coriolis" / "ships" / "python.json")
                    .read_text(encoding="utf-8"))["python"]
    props = pj.get("properties") or {}
    ok(props.get("baseArmour") == 260 and props.get("hullMass") == 350,
       "python.json: baseArmour=260, hullMass=350 (замер H1/H3 вердикта §5.4)")
    bh = {b.get("id"): b for b in (pj.get("bulkheads") or [])}
    for bid, name, mass_t, hullboost, ref_armor, ref_mass in BULKHEADS:
        b = bh.get(bid)
        ok(b is not None and float(b.get("mass") or 0.0) == mass_t
           and float(b.get("hullboost") or 0.0) == hullboost,
           "python.json %s [%s]: mass=%s, hullboost=%s (эталон §5.4)"
           % (bid, name, mass_t, hullboost))
        # формула на СЫРЫХ значениях файла == эталон вердикта
        ok(close(ha.bulkhead_armor(float(props["baseArmour"]),
                                   float(b.get("hullboost") or 0.0)), ref_armor)
           and close(ha.hull_mass_with_bulkhead(float(props["hullMass"]),
                                                float(b.get("mass") or 0.0)), ref_mass),
           "%s: расчёт по сырым значениям файла == эталон вердикта" % bid)

    print("== слой HRP (промилле; синтетика, игровые данные HRP не выдумываются) ==")
    SYNTH_PERMILLE = 1234.0  # СИНТЕТИЧЕСКОЕ значение: проверка формулы /10000,
    # не игровые данные HRP (вердикт §5.2: промилле = значение модуля / 10000)
    got_hrp = ha.hrp_armor(PY_ARMOUR, SYNTH_PERMILLE)
    ok(close(got_hrp, 260.0 * 1234.0 / 10000.0),
       "hrp_armor(260, 1234 [синтетика]) = %.6f == 260*1234/10000" % got_hrp)
    ok(close(ha.total_armor(PY_ARMOUR, 0.8), 468.0),
       "total_armor(260, 0.8) без HRP = 468 (HRP по умолчанию 0)")
    ok(close(ha.total_armor(PY_ARMOUR, 0.8, SYNTH_PERMILLE), 468.0 + got_hrp),
       "total_armor(260, 0.8, 1234) = bulkhead + hrp (Calculations.js:649)")

    print("== compute_power_stats: параметр bulkhead_mass_t ==")
    ship = {"id": "python", "name": "Python", "hull_mass_t": PY_HULL_MASS,
            "core_slots": []}
    base = fe.compute_power_stats(ship, [], [], {})
    explicit_zero = fe.compute_power_stats(ship, [], [], {}, bulkhead_mass_t=0.0)
    ok(base == explicit_zero,
       "вызов без параметра == вызов с bulkhead_mass_t=0.0 (стоковый расчёт НЕ меняется)")
    ok(close(base["mass_total_t"], PY_HULL_MASS),
       "стоковый mass_total_t = 350.0 (голый корпус; core/fit пустые)")
    ok(close(base["mass_hull_t"], PY_HULL_MASS),
       "mass_hull_t = 350.0 — семантика hull_mass_t не изменилась")
    mil = fe.compute_power_stats(ship, [], [], {}, bulkhead_mass_t=53.0)
    ok(close(mil["mass_total_t"], 403.0) and close(mil["mass_hull_t"], PY_HULL_MASS),
       "bulkhead_mass_t=53 -> mass_total_t=403, mass_hull_t остался 350 (прибавка РОВНО один раз)")
    lig = fe.compute_power_stats(ship, [], [], {}, bulkhead_mass_t=0.0)
    ok(close(lig["mass_total_t"], base["mass_total_t"]),
       "Lightweight (bulkhead_mass_t=0) -> дельта массы 0.0")

    print("== отсутствие сети (мок socket/urllib/requests -> исключение) ==")
    src = (ROOT / "app" / "hull_armor.py").read_text(encoding="utf-8")
    banned = ("import socket", "import requests", "import urllib", "from urllib",
              "import http", "from http")
    ok(not any(b in src for b in banned),
       "исходник hull_armor.py не импортирует socket/requests/urllib/http")

    def _boom(*a, **kw):
        raise RuntimeError("сетевое подключение из расчёта брони недопустимо")

    orig = (socket.socket, socket.create_connection, urllib.request.urlopen)
    fake_requests = type(sys)("requests")
    fake_requests.get = _boom
    fake_requests.request = _boom
    saved_requests = sys.modules.get("requests")
    sys.modules["requests"] = fake_requests
    socket.socket = _boom            # type: ignore[assignment]
    socket.create_connection = _boom  # type: ignore[assignment]
    urllib.request.urlopen = _boom    # type: ignore[assignment]
    try:
        vals = [ha.bulkhead_armor(PY_ARMOUR, 0.8),
                ha.hull_mass_with_bulkhead(PY_HULL_MASS, 53.0),
                ha.hrp_armor(PY_ARMOUR, SYNTH_PERMILLE),
                ha.total_armor(PY_ARMOUR, 1.52, SYNTH_PERMILLE)]
        ok(close(vals[0], 468.0) and close(vals[1], 403.0) and close(vals[2], 32.084),
           "все функции расчёта отработали под моками без обращения к сети: %s" % vals)
    finally:
        socket.socket, socket.create_connection, urllib.request.urlopen = orig
        if saved_requests is None:
            del sys.modules["requests"]
        else:
            sys.modules["requests"] = saved_requests

    print()
    if FAILURES:
        print("ПРОВАЛЕНО: %d" % len(FAILURES))
        for m in FAILURES:
            print("  -", m)
        return 1
    print("ВСЕ ПРОВЕРКИ ПРОЙДЕНЫ")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(run())
