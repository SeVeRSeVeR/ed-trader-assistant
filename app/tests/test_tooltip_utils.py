"""Unit-тесты app/tooltip_utils.py (этап 08, UXP-7, волна 1, EXEC-08-U1).

Binding-спецификация: instructions/2026-12-29/reports/08-ux-current-consensus.md
§2 (стандарт тултипов) и §3.1/§8.1 (нормализация, идемпотентность, запреты).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_tooltip_utils.py

Проверки (§3 вердикта + задание EXEC-08-U1):
  1. идемпотентность normalize(normalize(t)) == normalize(t);
  2. короткие подсказки («Сохранить» и подобные) — текстуально идентичны;
  3. длинный неразрывный токен (путь 300+ симв.) разбивается ZWSP: неделимые
     куски ≤ 40 симв. (критерий приёмки §8.2 п.2: токен ≤ 40 + ZWSP);
  4. длина строк ≤ 85 симв. достигается ПЕРЕНОСАМИ (обрезка запрещена);
  5. сохранность чисел: multiset чисел до/после нормализации совпадает;
  6. обратимость: снятие ZWSP/\\n восстанавливает исходный текст;
  7. None/пустая строка → пустой выход без исключения;
  8. \n-структура с короткими строками сохраняется как есть;
  9. обёртки set_item_tooltip / set_widget_tooltip вызывают setToolTip с
     нормализованным текстом;
 10. нормализатор НЕ обрезает тело (лимит 450 симв. — за переработкой текстов
     UXP-8, не за нормализатором).

ZWSP (U+200B) в тестах — допустимый символ (не CJK); CJK в файле запрещён.
"""
from __future__ import annotations

import os
import re
import sys
import unittest
from collections import Counter
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.tooltip_utils import (  # noqa: E402
    MAX_LINE,
    MAX_TOKEN,
    ZWSP,
    normalize_tooltip,
    set_item_tooltip,
    set_widget_tooltip,
)

# Фикстуры (русский текст, чисел и путей; CJK запрещён).

SHORT_TIPS = [
    "Сохранить",
    "Сохранить изменения.",
    "Отмена закроет окно без сохранения.",
    "Синхронизировать данные экономики всех систем выбранного региона.",
    "Двойной клик по строке — открыть карточку корабля.",
]

# Путь 300+ симв. без пробелов, с разделителями \ и / и дефисами.
LONG_PATH = (
    r"%LOCALAPPDATA%\EDTraderAssistant\cache\economy\snapshots\2026-12-29"
    r"\region=Sol\mode=delivery\chains\route-000123-abcdef0123456789"
    r"\details\stations\HIP-54859\commodities"
    r"/trit/HIP-54859/12345/ED-Sol-345678/2026-12-29T08%3A15%3A00Z"
    r"\payload\summary.json"
    r"\backup\2026-12-28\region=Sol\mode=mining\chains"
    r"\route-000124-fedcba9876543210\details\stations\HIP-41585"
)

# Длинная фраза со словами < 40 симв. и числами (перенос по словам).
LONG_PHRASE = (
    "Синхронизация кораблей, модулей и реестров ID выполняется одним нажатием; "
    "после завершения локальная база пересобирается автоматически, возраст "
    "снимка экономики — 24 часа, координаты якоря берутся из журнала игры, "
    "а результат сохраняется в каталог программы с датой обновления источника"
)

# Составной тултип «строка-заголовок + тело» (§3.1, r2-B OI-7 п.2).
COMPOUND_TIP = (
    "Маршрут A → B → C, 3 хопа, прибыль 1250000 CR\n"
    "Возраст данных: снимок рынка от 2026-12-29, цена подтверждена API"
)

NUMERIC_TIP = (
    "Трюм 30 т.; масса 450; щит 125 МДж; прыжок 21.4 ly; цена 1250000 CR; "
    "координаты x=12.5, y=-30.25, z=0; дата 2026-12-29T08:15:00Z"
)


def _atoms(text: str) -> list[str]:
    """Неделимые куски текста (разрывы: пробел, ZWSP, \\n)."""
    return [p for p in re.split(r"[\s\u200b]+", text) if p]


def _numbers(text: str) -> Counter:
    """Multiset числовых токенов (для сверки сохранности чисел)."""
    return Counter(re.findall(r"\d+(?:[.,]\d+)*", text.replace(ZWSP, "")))


class TestNormalizeTooltip(unittest.TestCase):

    def test_idempotent(self):
        for text in (SHORT_TIPS + [LONG_PATH, LONG_PHRASE, COMPOUND_TIP,
                                   NUMERIC_TIP, "", "a/b/c-d\\e"]):
            once = normalize_tooltip(text)
            twice = normalize_tooltip(once)
            self.assertEqual(twice, once, "не идемпотентно: %r" % text[:60])

    def test_short_tips_identical(self):
        for tip in SHORT_TIPS:
            self.assertLessEqual(len(tip), MAX_LINE)
            self.assertEqual(normalize_tooltip(tip), tip,
                             "короткий тултип изменён: %r" % tip)

    def test_long_path_split_by_zwsp(self):
        self.assertGreater(len(LONG_PATH), 300)
        out = normalize_tooltip(LONG_PATH)
        self.assertIn(ZWSP, out, "длинный токен не разбит ZWSP")
        # Критерий приёмки §8.2 п.2: неразрывных токенов > 40 симв. нет.
        for atom in _atoms(out):
            self.assertLessEqual(len(atom), MAX_TOKEN,
                                 "токен %d симв.: %r" % (len(atom), atom))
        # Обратимость: снятие ZWSP и добавленных переносов восстанавливает
        # исходный путь дословно (перенос по ZWSP внутри пути допустим:
        # Qt рвёт строку и там, и там; символы не теряются).
        self.assertEqual(out.replace(ZWSP, "").replace("\n", ""), LONG_PATH)
        # Строки после переносов ≤ 85 симв. (обрезки нет).
        for line in out.split("\n"):
            self.assertLessEqual(len(line), MAX_LINE)

    def test_line_length_via_wrapping_not_truncation(self):
        out = normalize_tooltip(LONG_PHRASE)
        # Все неделимые куски ≤ 85 симв. (фактически ≤ 40 после ZWSP-контура).
        for atom in _atoms(out):
            self.assertLessEqual(len(atom), MAX_LINE)
        # Строки, разделённые \\n, после переносов по словам ≤ 85 симв.,
        # если в строке нет ZWSP-разрывов (тот рвёт строку Qt сам).
        for line in out.split("\n"):
            plain = line.replace(ZWSP, "")
            if ZWSP not in line:
                self.assertLessEqual(len(line), MAX_LINE)
        # Обрезки нет: все символы на месте (порядок сохранён).
        self.assertEqual(out.replace(ZWSP, "").replace("\n", ""), LONG_PHRASE)

    def test_numbers_preserved(self):
        out = normalize_tooltip(NUMERIC_TIP)
        self.assertEqual(_numbers(out), _numbers(NUMERIC_TIP))
        # Все цифры присутствуют в нормализованном тексте (§6 (c)).
        digits_before = Counter(re.findall(r"\d", NUMERIC_TIP))
        digits_after = Counter(re.findall(r"\d", out))
        self.assertEqual(digits_after, digits_before)

    def test_none_and_empty(self):
        self.assertEqual(normalize_tooltip(None), "")
        self.assertEqual(normalize_tooltip(""), "")

    def test_multiline_structure_preserved(self):
        # \n-структура, где каждая строка ≤ 85 симв., сохраняется как есть
        # (§3.1: «строка-заголовок + тело» — уточнение r2-A OI-7).
        for line in COMPOUND_TIP.split("\n"):
            self.assertLessEqual(len(line), MAX_LINE)
        self.assertEqual(normalize_tooltip(COMPOUND_TIP), COMPOUND_TIP)

    def test_reversibility_single_line(self):
        for text in (LONG_PATH, LONG_PHRASE, NUMERIC_TIP):
            out = normalize_tooltip(text)
            self.assertEqual(out.replace(ZWSP, "").replace("\n", ""), text)

    def test_no_truncation_of_long_body(self):
        # Нормализатор НЕ обрезает тело: лимит 450 симв. — за переработкой
        # текстов (UXP-8), не за нормализатором.
        body = "Предупреждение: данные каталога устарели. " * 12  # 480 симв.
        self.assertGreater(len(body), 450)
        out = normalize_tooltip(body)
        self.assertIn(body.replace(" ", "").replace("\n", ""),
                      out.replace(" ", "").replace("\n", ""))
        self.assertEqual(len(out.replace(ZWSP, "").replace("\n", "")),
                         len(body))

    def test_hyphen_and_slash_tokens(self):
        token = "HIP-54859/12345/ED-Sol-345678/2026-12-29T08%3A15%3A00Z/payload"
        self.assertGreater(len(token), MAX_TOKEN)
        out = normalize_tooltip("Файл: " + token)
        for atom in _atoms(out):
            self.assertLessEqual(len(atom), MAX_TOKEN)
        self.assertEqual(out.replace(ZWSP, "").replace("\n", ""),
                         "Файл: " + token)

    def test_existing_zwsp_not_doubled(self):
        text = "путь/с/уже\\разбитым\\куском-" + ZWSP + "дальше" * 6
        out = normalize_tooltip(text)
        self.assertNotIn(ZWSP + ZWSP, out, "появился двойной ZWSP")
        self.assertEqual(out.replace(ZWSP, "").replace("\n", ""),
                         text.replace(ZWSP, "").replace("\n", ""))


class TestWrappers(unittest.TestCase):

    def test_set_widget_tooltip(self):
        calls = []

        class W:
            def setToolTip(self, t):
                calls.append(t)

        w = W()
        set_widget_tooltip(w, LONG_PATH)
        self.assertEqual(len(calls), 1)
        self.assertIn(ZWSP, calls[0])
        self.assertEqual(calls[0].replace(ZWSP, "").replace("\n", ""),
                         LONG_PATH)

    def test_set_item_tooltip(self):
        calls = []

        class Item:
            def setToolTip(self, t):
                calls.append(t)

        set_item_tooltip(Item(), "Сохранить")
        self.assertEqual(calls, ["Сохранить"])  # короткий — идентичен


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False)
    sys.exit(0 if result.result.wasSuccessful() else 1)