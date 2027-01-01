"""Тесты памятки обозначений фита (app/fit_legend.py, заказ W1-J4,
instructions/2027-01-02-fit-tiers/NIGHT-GOAL-INSTRUCTION.md §4.4 п.4).

Проверяют: ключевые блоки legend_markdown()/legend_text() (монтажи F/G/T,
турели и экипаж, три режима огня, типы урона T/K/E/A/X с Е — ВЗРЫВНОЙ и без
«эмпульсный», Merc Coins, пометки [ОЦЕНКА]/[МОДЕЛЬ]) и ширину строк
compact_legend_lines() (до 130 знаков — вертикальный монитор).

Данные — только строки модуля; БД/сеть не нужны. Запуск: через раннер
_scratch/night-fit-tools/run_target_tests.py.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import fit_legend as fl  # noqa: E402

FAILURES = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def run():
    md = fl.legend_markdown()
    tx = fl.legend_text()
    md_low, tx_low = md.lower(), tx.lower()

    # Ключевые блоки в обеих формах (DOD п.4, test_fit_legend)
    for name, text, low in (("markdown", md, md_low), ("text", tx, tx_low)):
        for kw in ("fixed", "gimbal", "turret", "турел", "экипаж",
                   "forward fire", "target only", "fire at will",
                   "взрывной", "абсолютн", "merc coins",
                   "[оценка]", "[модель]", "подвес", "hardpoint"):
            ok(kw in low, "памятка (%s): содержит блок «%s»" % (name, kw))
        # Автономной турели экипаж НЕ нужен — явное утверждение
        ok("экипаж не нужен" in low,
           "памятка (%s): есть утверждение «экипаж не нужен» для автономных турелей" % name)
        # E — ВЗРЫВНОЙ (Explosive), нигде «эмпульсный» (ловушка combat_math/window из репорта)
        ok("e — взрывной" in low, "памятка (%s): расшифровка «E — взрывной»" % name)
        ok("эмпульс" not in low,
           "памятка (%s): нет слова «эмпульс*» при расшифровке типа E" % name)
        # Двойной смысл «подвес» разведён
        ok("оружейный подвес" in low and "подвесное наведение" in low,
           "памятка (%s): разведены «оружейный подвес» (hardpoint) и «подвесное наведение» (gimbal)" % name)

    # compact_legend_lines: 4–8 строк, каждая до 130 знаков
    lines = fl.compact_legend_lines()
    ok(isinstance(lines, list) and all(isinstance(s, str) and s.strip() for s in lines),
       "compact_legend_lines(): непустой список строк")
    ok(4 <= len(lines) <= 8, "compact_legend_lines(): 4–8 строк (факт %d)" % len(lines))
    too_long = [(i, len(s)) for i, s in enumerate(lines) if len(s) > 130]
    ok(not too_long, "compact_legend_lines(): все строки <= 130 знаков (слишком длинные: %s)" % too_long)
    joined_low = " ".join(lines).lower()
    for kw in ("fixed", "gimbal", "turret", "forward fire", "target only", "fire at will"):
        ok(kw in joined_low, "compact_legend_lines(): упоминает «%s»" % kw)


if __name__ == "__main__":
    try:
        run()
    finally:
        pass
    print("RESULT: %s (%d провалов)" % ("OK — все тесты зелёные" if not FAILURES else "FAIL", len(FAILURES)))
    sys.exit(1 if FAILURES else 0)