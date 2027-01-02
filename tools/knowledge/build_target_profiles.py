"""Генератор датасета профилей целей PvE: data/target_profiles.json (заказ F1-B,
instructions/2027-01-02-followup/PLAN.md §F1-B, 2027-01-02).

НАЗНАЧЕНИЕ. Датасет — пресеты ЦЕЛЕЙ для «Урона по цели»
(app/fit_target_damage.py). Источник «истинных» резистов игровых NPC в открытых
источниках НЕ найден (исследование 2027-01-02: Inara/EDSM/Spansh/EDDB отдают
журнальные/рыночные данные; coriolis-data содержит только каталог ships/modules
без NPC-оснащения; «резистансы» вики — резисты модулей, не NPC-кораблей).
Поэтому пресеты строятся как СТОКОВАЯ модель оснащения корпуса (та же логика,
что профиль 'stock_hull' в рантайме: hardness/base_shield_mj из ships, броня —
минимальная масса из ship_bulkheads, щит-генератор — модуль grp='sg' класса
слота рейтинга 'E'), а допущение «NPC в стоковом оснащении» несёт метку
[ОЦЕНКА] (estimate=true + estimate_note в каждой записи). Логика стокового
оснащения НЕ дублируется: импортируется app.fit_target_damage._fetch_target_profile.

PROVENANCE (docs/db-rules.md правило 3): каждая запись несёт source (датасеты
coriolis-data + FDevIDs через knowledge/ed.db, tools/sync) и verified_at —
дату сверки исходных датасетов из data/sync_state.json (ed_db.last_sync), НЕ
дату запуска скрипта. Прямых «чисел из головы» в датасете нет: все значения
читаются из ed.db (mode=ro).

ИДЕМПОТЕНТНОСТЬ (правило 2 по образцу): детерминированный вывод
(sort_keys, ensure_ascii=False, indent=2, trailing newline, порядок пресетов
фиксирован списком SHIP_PRESETS); повторный запуск при неизменных исходниках
даёт побитово идентичный файл. Acceptance внутри сборки (правило 6, fail-fast):
число записей ==len(SHIP_PRESETS), у каждой — hardness>0, резисты T/K/E в
[-1.0..1.0], provenance-поля непустые; расхождение — exit(1) с сообщением.

Запуск:
    PYTHONIOENCODING=utf-8 python tools/knowledge/build_target_profiles.py
    [--db knowledge/ed.db] [--output data/target_profiles.json]
    [--sync-state data/sync_state.json]

Stdlib only. ed.db открывается строго mode=ro и не изменяется. Сети нет.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import fit_target_damage as ftd  # noqa: E402

SOURCE_DESC = ("knowledge/ed.db: ships/ship_bulkheads/modules "
               "(датасеты coriolis-data + FDevIDs, tools/sync)")

# Пресеты — известные PvE-цели. ОГРАНИЧЕНИЕ (зафиксировано 2027-01-02): id в
# таблицах ed.db рассогласованы (ships: 'fer_de_lance'/'cobra_mk_iii'/'keelback',
# ship_slots/ship_bulkheads: 'ferdelance'/'cobramkiii' и т.п.; у части корпусов
# slots/bulkheads нет вовсе) — в пресеты взяты корпусы, где id совпадают во
# всех трёх таблицах (иначе стоковая модель недостижима без правки датасета).
SHIP_PRESETS = (
    ("vulture", "Vulture — лёгкий истребитель, типичная цель пиратов/бойцов"),
    ("python", "Python — многоцелевой NPC среднего класса"),
    ("anaconda", "Anaconda — тяжёлый боевой NPC"),
    ("cobramkv", "Cobra Mk V — боевой NPC среднего класса"),
    ("mamba", "Mamba — быстрый боевой NPC"),
    ("adder", "Adder — лёгкий транспорт, стартовая цель"),
)

_ESTIMATE_NOTE = (
    "[ОЦЕНКА] Оснащение конкретных NPC-целей в открытых источниках не "
    "документировано (Inara/EDSM/EDDB/coriolis-data резистов NPC не дают) — "
    "использована стоковая модель оснащения корпуса (минимальная масса брони, "
    "генератор щита класса слота рейтинга E); реальные щит/броня/резисты "
    "конкретной NPC-цели могут отличаться.")

_RES_RANGE = (-1.0, 1.0)


def _read_verified_at(sync_state_path: Path) -> str:
    """verified_at = дата сверки исходных датасетов (ed_db.last_sync из
    data/sync_state.json), НЕ дата запуска (docs/db-rules.md правило 3)."""
    if not sync_state_path.is_file():
        raise SystemExit(
            "нет %s — provenance (verified_at) взять негде; выполните "
            "python tools/sync/run_all.py (правило 3 docs/db-rules.md)"
            % sync_state_path)
    state = json.loads(sync_state_path.read_text(encoding="utf-8"))
    last_sync = str((state.get("ed_db") or {}).get("last_sync") or "")
    m = re.match(r"(\d{4}-\d{2}-\d{2})", last_sync)
    if not m:
        raise SystemExit("data/sync_state.json: ed_db.last_sync отсутствует или "
                         "не разбирается (%r) — provenance не собрать" % last_sync)
    return m.group(1)


def build_profile(ship_id: str, label_ru: str, verified_at: str, db_path) -> dict:
    prof = ftd._fetch_target_profile(ship_id, db_path)
    sg = prof.get("sg_extra") or {}
    bh = prof.get("bulkhead") or {}
    missing = [t for t, k in (("T", "thermres"), ("K", "kinres"), ("E", "explres"))
               if not isinstance(sg.get(k), (int, float)) or isinstance(sg.get(k), bool)]
    if missing:
        raise SystemExit("цель %s: стоковый генератор щита не дал резистов %s — "
                         "пресет не строится (выдумывать значения запрещено)"
                         % (ship_id, ",".join(missing)))
    if not isinstance(bh.get("kinres"), (int, float)) or bh.get("name") is None:
        raise SystemExit("цель %s: стоковая броня не найдена в ed.db — пресет не "
                         "строится" % ship_id)
    return {
        "id": "npc_" + ship_id,
        "ship_id": ship_id,
        "label_ru": label_ru,
        "kind": "npc_pve",
        "estimate": True,
        "estimate_note": _ESTIMATE_NOTE,
        "source": SOURCE_DESC,
        "verified_at": verified_at,
        "hardness": float(prof["hardness"]),
        "base_shield_mj": (float(prof["base_shield_mj"])
                           if prof.get("base_shield_mj") is not None else None),
        "shield_res": {"T": float(sg["thermres"]), "K": float(sg["kinres"]),
                       "E": float(sg["explres"])},
        "hull_res": {"T": float(bh["thermres"]), "K": float(bh["kinres"]),
                     "E": float(bh["explres"])},
        "bulkhead_name": bh.get("name"),
        "shield_module_label": prof.get("sg_label"),
    }


def accept(profiles: dict) -> None:
    """Acceptance-сверки (правило 6): fail-fast, не чиним молча."""
    if len(profiles) != len(SHIP_PRESETS):
        raise SystemExit("acceptance: записей %d, ожидалось %d"
                         % (len(profiles), len(SHIP_PRESETS)))
    for pid, e in profiles.items():
        if not str(e.get("source") or "").strip():
            raise SystemExit("acceptance: %s — пустой source" % pid)
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(e.get("verified_at") or "")):
            raise SystemExit("acceptance: %s — verified_at не ISO-дата" % pid)
        if not (isinstance(e.get("hardness"), (int, float))
                and e["hardness"] > 0):
            raise SystemExit("acceptance: %s — hardness не положительное число" % pid)
        for key in ("shield_res", "hull_res"):
            for t in ("T", "K", "E"):
                v = e[key].get(t)
                if not isinstance(v, (int, float)) or isinstance(v, bool) \
                        or not _RES_RANGE[0] <= v <= _RES_RANGE[1]:
                    raise SystemExit("acceptance: %s — %s[%s]=%r вне [-1..1]"
                                     % (pid, key, t, v))


def main() -> int:
    ap = argparse.ArgumentParser(description="сборка data/target_profiles.json")
    ap.add_argument("--db", default=str(ROOT / "knowledge" / "ed.db"))
    ap.add_argument("--output", default=str(ROOT / "data" / "target_profiles.json"))
    ap.add_argument("--sync-state",
                    default=str(ROOT / "data" / "sync_state.json"))
    args = ap.parse_args()

    db_path = Path(args.db)
    if not db_path.is_file():
        raise SystemExit("нет %s — датасет не собрать (выполните tools/sync)" % db_path)
    verified_at = _read_verified_at(Path(args.sync_state))

    profiles = {}
    for ship_id, label_ru in SHIP_PRESETS:
        profiles["npc_" + ship_id] = build_profile(ship_id, label_ru, verified_at,
                                                   db_path)
    accept(profiles)

    out = {
        "meta": {
            "generated_by": "tools/knowledge/build_target_profiles.py",
            "source": SOURCE_DESC,
            "verified_at": verified_at,
            "count": len(profiles),
            "notes": [
                "Резисты задаются только T/K/E: тип A процентных резистов не "
                "получает (Calculations.js:988–989), X — ксено-канал.",
                "Значения — стоковая модель оснащения корпуса (ed.db); допущение "
                "«NPC в стоковом оснащении» — [ОЦЕНКА] (estimate=true).",
                "Пересборка идемпотентна: при неизменных исходниках файл "
                "побитово идентичен (sort_keys/indent=2/trailing newline).",
            ],
        },
        "profiles": profiles,
    }
    text = json.dumps(out, ensure_ascii=False, indent=2, sort_keys=True) + "\n"

    out_path = Path(args.output)
    old = out_path.read_text(encoding="utf-8") if out_path.is_file() else None
    if old == text:
        print("target_profiles: без изменений (%d пресетов, verified_at=%s)"
              % (len(profiles), verified_at))
        return 0
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8", newline="\n")
    print("target_profiles: записано %s (%d пресетов, verified_at=%s)"
          % (out_path, len(profiles), verified_at))
    return 0


if __name__ == "__main__":
    sys.exit(main())