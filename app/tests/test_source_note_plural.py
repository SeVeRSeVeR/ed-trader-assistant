"""app/tests/test_source_note_plural.py — петля 04 §5 «нашёл → исправил →
перепроверил» (spot-check ГЧ этапа 04 §3): строка «Источник:» в
_source_note_for_cache дублировала число — «…— 1 1 станция.» вместо
«…— 1 станция.» (plural() УЖЕ содержит число; формат «%d %s» добавлял
его повторно во ВСЕХ четырёх ветках: anchor_import / fast / generated_at /
unknown-age).

Красный ДО: прогон spot-check S7 (лог _expert_reports/
night30-04-main-spotcheck-data.json, первый запуск) — «…— 1 1 станция.»;
повторяющийся дубль фиксируется регуляркой _DUP (см. ниже).

Изоляция: offscreen; ED_TRADER_USER_DATA/ED_JOURNAL_DIR — временный
каталог (setdefault ДО импорта app); knowledge/ed.db — только чтение.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_source_note_plural.py
"""
from __future__ import annotations

import os
import re
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_srcnote_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

import sys  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app" / "tests"))

from test_quick_activity_pairing import _make_win  # noqa: E402

CHECKS = 0
_DUP = re.compile(r"\b(\d+)\s+\1\b")


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


_GAME_SRC = "game_Market.json"


def _cache(n_st, meta, st_source=None):
    """Фикстура кэша. `st_source` — по-станционный маркер происхождения
    рынка (`app/market_import.py:137` пишет "game_Market.json", сетевые
    скрипты — "edsm"/"spansh"); None — маркера нет (кэш без данных о
    происхождении). Реальный anchor-импорт ВСЕГДА пишет маркер станциям,
    поэтому ветка anchor_import фиксируется с ним (корень D-6, QA-раунд
    2027-01-01: происхождение читается по станциям, а не по одному
    `meta.fallback_source`)."""
    stations = []
    for i in range(n_st):
        st = {"name": "Станция %d" % i}
        if st_source:
            st["source"] = st_source
        stations.append(st)
    return {"meta": meta,
            "systems": [{"name": "HIP 97950", "stations": stations}]}


def test_no_double_count_all_branches():
    """Все четыре ветки «Источник:» — число ОДИН раз, склонение верное."""
    win, app = _make_win()
    try:
        cases = [
            # (метаданные кэша, ожидаемый хвост, ожидаемое склонение,
            #  по-станционный маркер происхождения)
            ({"fallback_source": "anchor_import"},
             "импорт рынка из игры", "1 станция", _GAME_SRC),
            ({"source": "fast"}, "быстрый кэш рынков", "2 станции", None),
            ({"generated_at": "2026-12-29T12:00:00Z"},
             "сохранённый региональный кэш от", "5 станций", None),
            ({}, "возраст неизвестен", "3 станции", None),
        ]
        for meta, marker, plural_word, st_src in cases:
            n = int(plural_word.split()[0])
            note = win._source_note_for_cache(_cache(n, meta, st_src))
            check(bool(note) and marker in note,
                  "ветка %r: заметка содержит маркер %r: %r"
                  % (meta, marker, note))
            check(not _DUP.search(note or ""),
                  "ветка %r: число НЕ дублируется (паттерн «1 1»): %r"
                  % (meta, note))
            check(plural_word in (note or ""),
                  "ветка %r: склонение %r на месте: %r"
                  % (meta, plural_word, note))
        # 1 станция anchor_import — дословный хвост карточки вердикта 04
        # §6.6 (импорт назван ИМПОРТОМ РЫНКА ИЗ ИГРЫ, не «синхронизацией»)
        note1 = win._source_note_for_cache(
            _cache(1, {"fallback_source": "anchor_import"}, _GAME_SRC))
        check(note1.endswith("— 1 станция."),
              "хвост дословен «— 1 станция.»: %r" % note1)
        check("синхрониз" not in note1.lower(),
              "импорт НЕ подаётся как «синхронизация»: %r" % note1)
    finally:
        win.close()


def main():
    test_no_double_count_all_branches()
    print("OK  test_source_note_plural")
    print("Итого проверок: %d, провалено: 0" % CHECKS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())