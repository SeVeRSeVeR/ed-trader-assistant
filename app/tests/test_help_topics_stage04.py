"""Тесты тем «Помощи» этапа 04 (волна UI-2, EXEC-04-F).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_help_topics_stage04.py

Покрытие (вердикт 03 §8.8, §8.6 Е/Ж; инструкция §1 п.5):
  1. нумерация: len(_help_topics) == 36; номера 1..36 последовательны и
     уникальны; объединение _HELP_SECTIONS == {1..36}; каждая секция
     непуста; тема №32 «О программе» остаётся в секции «Сессии и разное»
     (нумерация 1-32 НЕ сдвинута); тема №36 «Инженерия (справка)» дописана
     в КОНЕЦ (вердикт 07 §4.5 — числа 1-35 не сдвинуты);
  2. тема №33 «Перенос настроек и кэша между компьютерами» — обязательные
     смыслы (пошагово; «не импортируйте во время синхронизации»; «резервная
     копия»; «проверьте позицию/корабль»; «реестр автозапуска не меняется»;
     «программа ничего не отправляет сама») + реальные названия кнопок ТОЧНО
     как подписи виджетов;
  3. тема №34 «Активный маршрут» — обязательные смыслы (§8.8: что такое
     «Взять маршрут в работу»; журнал БЕЗ сети; возраст; строка завершения с
     оговоркой про комиссии; ЗАПРЕТ слов «чистая прибыль»/«итоговая
     прибыль»/«прибыль после комиссии»; сброс вручную) + реальные названия
     («Сбросить маршрут» == текст кнопки; «Взять маршрут в работу» ==
     заголовок пункта меню);
  4. тема №32 — блок «Метка сборки»: при present=True — коммит/время/
     контрольная сумма (дословный формат §8.6 Е); при present=False —
     честная фраза «запуск из исходного кода — файл метки отсутствует»;
  5. тема №11 — абзац «Полный выход перед проверкой обновления» (§8.6 Ж);
  6. фильтр _filter_help_topics находит новые темы; CJK в текстах 0.

Сеть не используется; реальные настройки/журналы не трогаются.
"""
import os
import re
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATION_TMP = tempfile.mkdtemp(prefix="ed_help04_")
os.environ.setdefault("ED_TRADER_USER_DATA", _ISOLATION_TMP)
_JDIR = Path(_ISOLATION_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0
CJK = re.compile(r"[\u3400-\u9fff]")


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _make_window():
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    return MainWindow(FakeDataLayer(), default_settings(), None)


def _topic(win, number):
    for title, text in win._help_topics:
        if title.startswith("%d." % number):
            return title, text
    raise AssertionError("тема №%d не найдена" % number)


def test_numbering_34():
    """Пункт 1: нумерация 1..40 и карта секций (обобщение §8.8 + тема 35
    вердикта 06 + тема 36 вердикта 07 + темы 37-39 пакета фич 2026-12-29:
    «Проверка обновлений», «Фильтр контрактов», «История цен» + тема 40
    «Риск и закон» EXEC-P2 major batch 2026-12-29 — дописана в конец)."""
    win = _make_window()
    try:
        topics = win._help_topics
        check(len(topics) == 40,
              "len(_help_topics) == 40 (получено %d)" % len(topics))
        for i, (title, _text) in enumerate(topics):
            head = title.split(".", 1)[0]
            check(head.isdigit() and int(head) == i + 1,
                  "номер темы %d == индекс+1: «%s»" % (i + 1, title[:48]))
        sec_nums = dict(win._HELP_SECTIONS)
        union = {n for nums in sec_nums.values() for n in nums}
        # EXEC-P2: тема №40 «Риск и закон» — в карте секций
        check(union == set(range(1, 41)),
              "объединение _HELP_SECTIONS == {1..40}")
        check(all(nums for nums in sec_nums.values()),
              "каждая секция непуста")
        # тема №32 «О программе» — в прежней секции, нумерация не сдвинута
        check(32 in sec_nums.get("Сессии и разное", ()),
              "тема №32 в секции «Сессии и разное»")
        check(topics[31][0].startswith("32.")
              and "О программе" in topics[31][0],
              "тема №32 — «О программе» на месте (индекс 31)")
        check(33 in sec_nums.get("Сессии и разное", ())
              and 34 in sec_nums.get("Сессии и разное", ())
              and 35 in sec_nums.get("Сессии и разное", ()),
              "темы №33/№34/№35 дописаны в кортеж «Сессии и разное»")
        # темы 28-31 на своих местах
        for n in (28, 29, 30, 31):
            check(n in union, "тема №%d присутствует в карте секций" % n)
    finally:
        win.close()


def test_topic_33_transfer():
    """Пункт 2: тема №33 — обязательные смыслы + ТОЧНЫЕ названия кнопок."""
    win = _make_window()
    try:
        title, text = _topic(win, 33)
        check(title == "33. Перенос настроек и кэша между компьютерами",
              "заголовок темы №33: %s" % title)
        # реальные названия кнопок — ТОЧНО как подписи виджетов (§1 п.5)
        check(win.profile_export_btn.text() in text,
              "тема №33 содержит точное название кнопки «%s»"
              % win.profile_export_btn.text())
        check(win.profile_import_btn.text() in text,
              "тема №33 содержит точное название кнопки «%s»"
              % win.profile_import_btn.text())
        check("Перенос настроек и кэша (резервная копия)" in text,
              "тема №33 содержит точное название группы")
        # обязательные смыслы (вердикт §6.6 / S4-r1 §4.4)
        for phrase in ("1.", "2.", "3.", "4.", "5.",
                       "импортируйте во время идущей синхронизации",
                       "резервную копию",
                       "проверьте «Систему игрока», станцию и корабль",
                       "НЕ меняется импортом",
                       "программа ничего не отправляет сама"):
            check(phrase in text, "тема №33 содержит смысл «%s»" % phrase)
    finally:
        win.close()


def test_topic_34_route():
    """Пункт 3: тема №34 — обязательные смыслы §8.8 + реальные названия."""
    win = _make_window()
    try:
        title, text = _topic(win, 34)
        check(title == "34. Активный маршрут", "заголовок темы №34: %s"
              % title)
        # реальные названия: пункт меню и кнопка сброса
        check(win._tracker_menu_title() == "Взять маршрут в работу"
              and win._tracker_menu_title() in text,
              "тема №34 содержит точное название пункта меню «Взять "
              "маршрут в работу»")
        check(win.route_reset_btn.text() == "Сбросить маршрут"
              and win.route_reset_btn.text() in text,
              "тема №34 содержит точное название кнопки «Сбросить маршрут»")
        check("Заменить активный маршрут…" in text,
              "тема №34 упоминает замену с подтверждением")
        # обязательные смыслы
        for phrase in ("журнал", "без сети", "фактические",
                       "никогда не пишет «сейчас на станции»",
                       "Комиссии рынка в полях события журнала нет — из "
                       "расчёта не вычитались; фактическое зачисление в "
                       "игре может отличаться.",
                       "не подтверждён журналом"):
            check(phrase in text, "тема №34 содержит смысл «%s»" % phrase)
        # ЗАПРЕТЫ формулировок (§4.5 вердикта)
        for bad in ("чистая прибыль", "итоговая прибыль",
                    "прибыль после комиссии"):
            check(bad not in text.lower(),
                  "тема №34 НЕ содержит запрещённой формулировки «%s»" % bad)
    finally:
        win.close()


def test_topic_32_build_marker():
    """Пункт 4: блок «Метка сборки» темы №32 (§8.6 Е) — обе ветки."""
    from unittest import mock

    import app.window as wm
    from app.settings import default_settings
    from test_ui_smoke import FakeDataLayer

    # (а) маркер есть — коммит/время/контрольная сумма дословно
    fake_info = {
        "present": True, "format_version": 1,
        "git_head": "d388f98",
        "built_at_utc": "2026-12-29T21:35:45Z",
        "sources_sha256": "ab12cd34ef56" + "0" * 52,
        "git_error": None,
    }
    with mock.patch.object(wm, "read_build_info", lambda path=None: fake_info):
        win = wm.MainWindow(FakeDataLayer(), default_settings(), None)
    try:
        _t, text = _topic(win, 32)
        check("Метка сборки: коммит d388f98, сборка 29.12.2026 21:35 UTC, "
              "контрольная сумма исходников ab12cd34ef56." in text,
              "тема №32 (present=True): дословный блок метки: %s"
              % text[:400])
        check("Зачем это нужно: чтобы после обновления убедиться, что "
              "открыта именно свежая версия программы." in text,
              "тема №32: пояснение зачем метка нужна")
        check("полный выход через «Выход» в меню трея" in text,
              "тема №32: инструкция полного выхода перед обновлением")
    finally:
        win.close()
    # (б) маркера нет — честная фраза (запуск из исходников)
    absent = {"present": False, "reason": "file_missing"}
    with mock.patch.object(wm, "read_build_info", lambda path=None: absent):
        win2 = wm.MainWindow(FakeDataLayer(), default_settings(), None)
    try:
        _t2, text2 = _topic(win2, 32)
        check("Метка сборки: запуск из исходного кода — файл метки "
              "отсутствует." in text2,
              "тема №32 (present=False): честная фраза: %s" % text2[:300])
    finally:
        win2.close()
    # (в) без мока (реальная среда: маркера в репозитории нет) — тема
    # строится без падения и содержит либо одну из двух веток
    win3 = _make_window()
    try:
        _t3, text3 = _topic(win3, 32)
        check(("Метка сборки:" in text3),
              "тема №32 в реальной среде содержит блок «Метка сборки»")
    finally:
        win3.close()


def test_topic_11_full_exit():
    """Пункт 5: тема №11 — абзац полного выхода (§8.6 Ж) + фраза про
    недоступный системный трей."""
    win = _make_window()
    try:
        _t, text = _topic(win, 11)
        check("Полный выход перед проверкой обновления: крестик по окну НЕ "
              "завершает программу" in text,
              "тема №11: абзац полного выхода (§8.6 Ж)")
        check("правый клик по значку в трее → «Выход»" in text,
              "тема №11: «Выход» в меню трея")
        check("системный трей недоступен" in text,
              "тема №11: фраза про недоступный системный трей")
    finally:
        win.close()


def test_filter_finds_new_topics():
    """Пункт 6 (доп.): фильтр находит новые темы; выбор строки показывает
    текст; CJK в текстах новых тем 0."""
    win = _make_window()
    try:
        win._filter_help_topics("Перенос настроек")
        found = [win.help_list.item(i).text()
                 for i in range(win.help_list.count())]
        check(any(t.startswith("33.") for t in found),
              "фильтр «Перенос настроек» находит тему №33: %s" % found)
        win._filter_help_topics("Активный маршрут")
        found = [win.help_list.item(i).text()
                 for i in range(win.help_list.count())]
        check(any(t.startswith("34.") for t in found),
              "фильтр «Активный маршрут» находит тему №34: %s" % found)
        win._filter_help_topics("")
        # выбор строки темы №34 → текст в браузере (механика UserRole)
        for i in range(win.help_list.count()):
            item = win.help_list.item(i)
            idx = item.data(0x0100)  # Qt.UserRole
            if idx == 33:
                win.help_list.setCurrentRow(i)
                break
        check("Активный маршрут" in win.help_browser.toPlainText(),
              "выбор строки №34 показывает текст темы")
        for num in (33, 34):
            _t, text = _topic(win, num)
            check(not CJK.search(text), "тема №%d: CJK-символов 0" % num)
    finally:
        win.close()


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    for t in tests:
        t()
        print("OK: %s" % t.__name__)
    print("RESULT: PASS — %d проверок в %d тестах" % (CHECKS, len(tests)))
    return 0


if __name__ == "__main__":
    sys.exit(main())