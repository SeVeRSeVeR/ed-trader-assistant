# -*- coding: utf-8 -*-
"""app/tests/test_engineering_user_notes.py — UX-A7 (вердикт 05, волна WM-UX-B).

Видимые пользователю заметки инженерного справочника — ТОЛЬКО через белый
список `engineering_lookup.user_note_for(fdname)` (единый источник для ОБЕИХ
модулей: `engineering_lookup` и `engineering_calc`):
  - `Weapon_Overcharged` — одна человеческая фраза (дословный пин шага C
    `UX-5`: тело ≤450 зн., строка ≤85 зн., токен ≤41 зн. — строка и токен
    замеряются на пути рендеринга тултипа ячейки
    `app.tooltip_utils.normalize_tooltip`, который переносит строки по
    границам слов; само поле хранится одной строкой);
  - `ShieldGenerator_Reinforced` и запись `*` — НЕ показываются (вне
    белого списка);
  - blueprint вне белого списка — заметки нет вовсе (пустая строка,
    колонка «Заметка» показывает «—»);
  - сырой `issue` из `meta.known_discrepancies` остаётся только в датасете и
    в тестах интенсивности (`test_engineering_dataset_integrity.py`) — в
    видимых полях ни одной строки его быть не должно.

UNIT-уровень (БЕЗ Qt): `user_note_for`, заметки `build_rows` и
`engineering_calc._discrepancy_notes`. Свип живого окна — отдельная
проверка другого исполнителя (не дублируется здесь).
Запуск из корня проекта: `python app/tests/test_engineering_user_notes.py`.
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="ed_eng_user_notes_test_")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "ud")
os.environ["ED_JOURNAL_DIR"] = str(Path(_TMP.name) / "j_empty")
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import engineering_calc as ec  # noqa: E402
from app import engineering_lookup as el  # noqa: E402
from app.tooltip_utils import normalize_tooltip  # noqa: E402

try:  # консоль Windows может быть cp1251
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

CHECKS = 0

# Binding-числа §2 стандарта тултипов (вердикт 08): тело/строка/токен.
MAX_BODY = 450
MAX_LINE = 85
MAX_TOKEN = 41

# Дословная формулировка шага C (UX-5, P1-1):
# _expert_reports/night30-ux5/night30-05-uxC-ux5.md, «Что показывать игроку».
WEAPON_OVERCHARGED_NOTE = (
    "Обратите внимание: в справочнике две разные модификации с именем "
    "«Overcharged» для оружия (с ограничением магазина у Multi-cannon и "
    "общий вариант) — сохранены обе.")

# Паттерны внутренних идентификаторов (UX-A7 вердикта 05): ноль хитов
# в видимых строках.
INTERNAL_PATTERNS = [
    r"GAPS\s+ED-\d+",
    r"EXEC-[A-Z0-9]+",
    r"meta\.[a-z_]+",
    r"known_discrepancies",
    r"\bfdname\b",
    r"\bMC_[A-Z]\w+",
    r"\bid \d{2,3}\b",
    r"cross_check",
]


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _hits(text):
    return [p for p in INTERNAL_PATTERNS if re.search(p, text or "")]


def _dataset():
    p = el.dataset_path()
    if not p.is_file():
        return None
    return el.load_dataset(path=p)


def test_user_note_for_whitelist_only():
    """Белый список: ровно Weapon_Overcharged; ShieldGenerator_Reinforced и
    запись '*' не показываются; всё остальное — пустая строка (заметки нет)."""
    check(el.user_note_for("Weapon_Overcharged") == WEAPON_OVERCHARGED_NOTE,
          "Weapon_Overcharged: дословная заметка белого списка")
    check(el.user_note_for("ShieldGenerator_Reinforced") == "",
          "ShieldGenerator_Reinforced: вне белого списка -> заметки нет (UX-A7)")
    check(el.user_note_for("*") == "", "запись '*': не показывается (UX-A7)")
    for fd in ("Weapon_RapidFire", "FSD_LongRange", "Armour_HeavyDuty",
               "", "   ", "weapon_overcharged"):
        check(el.user_note_for(fd) == "",
              "вне белого списка %r -> пустая строка" % fd)
    check(el.user_note_for(None) == "", "None -> пустая строка")


def test_weapon_overcharged_note_pin():
    """Дословный пин заметки Weapon_Overcharged: тело ≤450 зн., строка ≤85
    зн. и токен ≤41 зн. на пути рендеринга тултипа ячейки; фраза без
    внутренних идентификаторов."""
    note = el.user_note_for("Weapon_Overcharged")
    check(note == WEAPON_OVERCHARGED_NOTE,
          "дословное равенство формулировке шага C")
    check(len(note) <= MAX_BODY,
          "тело ≤%d зн. (получено %d)" % (MAX_BODY, len(note)))
    rendered = normalize_tooltip(note)
    for ln in rendered.split("\n"):
        check(len(ln) <= MAX_LINE,
              "строка ≤%d зн.: %r" % (MAX_LINE, ln[:60]))
    for tok in re.split(r"[\s\u200b]+", rendered):
        check(len(tok) <= MAX_TOKEN,
              "токен ≤%d зн.: %r" % (MAX_TOKEN, tok[:60]))
    check(not _hits(note),
          "в заметке нет внутренних идентификаторов: %s" % _hits(note))


def test_build_rows_notes_clean():
    """Видимые поля build_rows реального датасета: сырой issue из
    known_discrepancies не попал ни в одну строку; заметки — только белый
    список (и заметка брони); SG Reinforced — пусто, Weapon_Overcharged —
    заметка белого списка."""
    ds = _dataset()
    if ds is None:
        print("ОЖИДАЕТ датасета: %s не найден" % el.dataset_path())
        return
    rows = el.build_rows(ds)
    check(rows, "реальный датасет: строк > 0 (получено %d)" % len(rows))
    meta = ds.get("meta") or {}
    issues = [str(d.get("issue") or "").strip()
              for d in (meta.get("known_discrepancies") or [])
              if isinstance(d, dict)]
    visible = []
    for r in rows:
        for field in ("note", "gist_ru", "values", "values_full", "name_ru"):
            visible.append(str(r.get(field) or ""))
    joined = "\n".join(visible)
    for issue in issues:
        if issue:
            check(issue not in joined,
                  "сырой issue не показан ни в одной строке: %r" % issue[:60])
    for r in rows:
        hits = _hits(r.get("note") or "")
        check(not hits, "заметка строки %r без внутренних идентификаторов: %s"
              % (r.get("fdname"), hits))
    sg = [r for r in rows
          if r.get("fdname") == "ShieldGenerator_Reinforced"]
    check(sg and all(not str(r.get("note") or "").strip() for r in sg),
          "SG Reinforced: заметка пуста — вне белого списка (UX-A7)")
    wo = [r for r in rows if r.get("fdname") == "Weapon_Overcharged"]
    check(wo and all(r.get("note") == WEAPON_OVERCHARGED_NOTE for r in wo),
          "Weapon_Overcharged: заметка белого списка во всех строках (UX-A7)")


def test_discrepancy_notes_clean():
    """engineering_calc._discrepancy_notes: только белый список; сырые issue
    (реальные и синтетические) не проходят ни через какой blueprint."""
    ds = _dataset()
    if ds is None:
        print("ОЖИДАЕТ датасета: %s не найден" % el.dataset_path())
        return
    meta = ds.get("meta") or {}
    check(ec._discrepancy_notes(meta, "Weapon_Overcharged") ==
          [WEAPON_OVERCHARGED_NOTE],
          "Weapon_Overcharged: заметка белого списка")
    check(ec._discrepancy_notes(meta, "ShieldGenerator_Reinforced") == [],
          "ShieldGenerator_Reinforced: пусто (UX-A7)")
    check(ec._discrepancy_notes(meta, "*") == [], "запись '*': пусто (UX-A7)")
    for fd in ("Weapon_RapidFire", "FSD_LongRange"):
        check(ec._discrepancy_notes(meta, fd) == [],
              "%s: вне белого списка -> пусто" % fd)
    # Синтетическая meta со ВСЕМИ сырыми паттернами: результат от этого не
    # меняется — хелпер берёт только белый список.
    fake_meta = {"known_discrepancies": [
        {"blueprint": "Weapon_Overcharged",
         "issue": "GAPS ED-35 EXEC-F3 meta.cross_check MC_Overcharged "
                  "id 88 fdname known_discrepancies cross_check"},
        {"blueprint": "ShieldGenerator_Reinforced", "issue": "raw issue"},
        {"blueprint": "*", "issue": "raw star issue"},
    ]}
    for fd in ("Weapon_Overcharged", "ShieldGenerator_Reinforced", "*"):
        for n in ec._discrepancy_notes(fake_meta, fd):
            check(not _hits(n),
                  "без внутренних идентификаторов %r: %s" % (fd, _hits(n)))


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("OK: %s" % t.__name__)
    print("RESULT: PASS — %d проверок в %d тестах" % (CHECKS, len(tests)))
    return 0


if __name__ == "__main__":
    sys.exit(main())