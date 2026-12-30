"""app/tests/test_status_missing_keys_named.py — DEF-016 (вердикт 04 §3,
волна W4; имя — D5-карточка; имена D3/D4 «дубликаты» НЕ вводить).

Status.json прочитан, но индикаторы отсутствуют: текст статус-метки
называет, ЧЕГО именно нет (инвариант status_json_missing_keys_named,
M4-STATUS-002, must_name_missing: balance/fuel/destination) — нейтральная
формулировка ГЧ-решения R2-3 (§6.3 вердикта, БЕЗ совет-клаузы):

  «Из Status.json (снимок %s): файл прочитан, но нет баланса, топлива
  и цели навигатора — данные появятся после обновления Status.json игрой.»

Частичный случай: перечисляются ТОЛЬКО отсутствующие категории (сырые
ключи Balance/Fuel.FuelMain/Destination.Name НЕ печатаются); ветка
«файл не прочитан» — отдельный текст, НЕ смешивается (вердикт §3 DEF-016).

Красный ДО: текст generic «ключи не найдены» без перечня (прогон V1/
EXB-F4; names_missing=[]).

Изоляция: offscreen; фикстура Status.json {timestamp, Flags} — в ИЗОЛИРОВАННОМ
временном ED_JOURNAL_DIR (переопределение до вызова _refresh_game_fuel_label);
knowledge/ed.db — только чтение; реестр/сеть не нужны.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_status_missing_keys_named.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_status_named_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app" / "tests"))

from test_quick_activity_pairing import _make_win  # noqa: E402

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _refresh_with_status(win, payload: dict) -> str:
    """Фикстура Status.json в изолированном журнальном каталоге +
    перерисовка метки; возвращает текст game_fuel_label."""
    jd = tempfile.mkdtemp(prefix="ed_status_jd_")
    (Path(jd) / "Status.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    prev = os.environ.get("ED_JOURNAL_DIR")
    os.environ["ED_JOURNAL_DIR"] = jd
    try:
        win._refresh_game_fuel_label()
        return win.game_fuel_label.text()
    finally:
        if prev is not None:
            os.environ["ED_JOURNAL_DIR"] = prev


def test_missing_keys_named_neutrally():
    """Полный случай: нет баланса/топлива/цели — текст называет все три
    категории нейтрально (без совет-клаузы, без сырых ключей)."""
    win, app = _make_win()
    try:
        text = _refresh_with_status(win, {
            "timestamp": "2026-12-30T12:00:00Z", "Flags": 0})
        check("ключи не найдены" not in text,
              "generic «ключи не найдены» УБРАН: %s" % text)
        for frag in ("баланс", "топлив", "цел"):
            check(frag in text,
                  "текст называет отсутствующую категорию %r: %s" % (frag, text))
        check("файл прочитан" in text,
              "чаткий случай: файл прочитан (не смешение с «не прочитан»): %s"
              % text)
        check("данные появятся после обновления Status.json игрой" in text,
              "нейтральная клауза R2-3 (без совета «сохранитесь на станции»): %s"
              % text)
        check("сохранитесь" not in text.lower()
              and "markets" not in text.lower(),
              "совет-клауза ОТСУТСТВУет (решение W5 с верификацией): %s" % text)
        check("2026-12-30T12:00:00Z" in text,
              "снимок (timestamp) показан: %s" % text)
        # Сырые ключи Status.json НЕ печатаются (сверено D3: game_session.py).
        for raw in ("Balance", "FuelMain", "Destination.Name", "Flags"):
            check(raw not in text, "сырой ключ %r не печатается: %s"
                  % (raw, text))
        # Ветка «файл не прочитан» НЕ тронута (отдельный текст).
        os.environ["ED_JOURNAL_DIR"] = tempfile.mkdtemp(prefix="ed_status_jd2_")
        win._refresh_game_fuel_label()
        unread = win.game_fuel_label.text()
        check("не прочитан" in unread
              and "файл прочитан" not in unread,
              "ветка «файл не прочитан» отдельна: %s" % unread)
    finally:
        win.close()


def test_partial_case_names_only_missing():
    """Частичный случай: топливо ЕСТЬ — текст НЕ заявляет его отсутствующим
    (перечень — только отсутствующие категории; fuel не в перечне недостающих)."""
    win, app = _make_win()
    try:
        text = _refresh_with_status(win, {
            "timestamp": "2026-12-30T12:00:00Z", "Flags": 0,
            "Fuel": {"FuelMain": 50.0, "FuelReservoir": 10.0}})
        check("ключи не найдены" not in text,
              "generic не возвращается и в частичном случае: %s" % text)
        check("топлив" in text,
              "наличное топливо показано: %s" % text)
        check("нет баланса, топлива и цели навигатора" not in text,
              "полный перечень недостающих НЕ заявляется при наличии топлива: %s"
              % text)
        check("Balance" not in text and "FuelMain" not in text,
              "сырые ключи не печатаются (частичный): %s" % text)
    finally:
        win.close()


if __name__ == "__main__":
    test_missing_keys_named_neutrally()
    test_partial_case_names_only_missing()
    print("OK test_status_missing_keys_named: %d checks" % CHECKS)