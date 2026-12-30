"""Тесты: функции вечера 2026-12-28 (#6) — запрос пользователя.

Запуск из корня проекта:
    python app/tests/test_app_extras.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и временные ED_TRADER_USER_DATA/
ED_JOURNAL_DIR до импорта PySide6/app — изоляция как у run_all.py).

Покрытие:
  1. app/autostart.py: enable/disable/is_enabled на фейковом реестре —
     РЕАЛЬНЫЙ реестр тесты не трогают (winreg не импортируется: все вызовы
     с reg=<фейк>);
  2. closeEvent: close_to_tray=True + трей доступен — ignore+hide+баллун;
     выключено или трея нет — accept (обычное закрытие);
  3. settings: дефолты close_to_tray=True / autostart_with_windows=False +
     round-trip save/load;
  4. _notify_long_search_finished: баллун только при длительности >=
     SEARCH_NOTIFY_MIN_S, маркер _search_t0 сбрасывается;
  5. вкладка «Помощь»: тема «О программе» с APP_VERSION и RELEASE_NOTES,
     привязка темы к секции карты;
  6. якоря проводки: трей (activated -> DoubleClick -> _show_window),
     _search_t0 в proceed-функциях, вызовы _notify_long_search_finished
     в обработчиках завершения поиска.

Сеть не используется.
"""
import inspect
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATION_TMP = tempfile.mkdtemp(prefix="ed_app_extras_")
os.environ.setdefault("ED_TRADER_USER_DATA", _ISOLATION_TMP)
_JDIR = Path(_ISOLATION_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


# ------------------------------------------------- 1. autostart (фейковый реестр)


class FakeReg:
    """Мини-подмена winreg: ключи — dict (path -> {name: value})."""

    HKEY_CURRENT_USER = "HKCU"
    KEY_SET_VALUE = 2
    KEY_READ = 131097
    REG_SZ = 1

    def __init__(self):
        self.store = {}
        self.closed = 0

    # Реальная сигнатура winreg.CreateKeyEx — (key, sub_key, reserved=0,
    # access=131078): ровно четыре параметра. Фейк обязан повторять
    # НАСТОЯЩУЮ сигнатуру, иначе тест «соглашается» с неверным вызовом
    # (урок WM6-A / P0: раньше здесь был CreateKey с пятью параметрами —
    # под ту же ошибку, что была в production-коде). Сверка с реальностью:
    # app/tests/test_wm6_autostart_sig.py.
    def CreateKeyEx(self, root, path, reserved=0, access=131078):
        return self.store.setdefault((root, path), {})

    def OpenKey(self, root, path, _reserved, _access):
        if (root, path) not in self.store:
            raise OSError("ключ не найден")
        return self.store[(root, path)]

    def SetValueEx(self, key, name, _res, _type, value):
        key[name] = value

    def DeleteValue(self, key, name):
        if name not in key:
            raise OSError("значение не найдено")
        del key[name]

    def QueryValueEx(self, key, name):
        if name not in key:
            raise OSError("значение не найдено")
        return (key[name], self.REG_SZ)

    def CloseKey(self, _key):
        self.closed += 1


def test_autostart_enable_disable():
    from app import autostart

    fake = FakeReg()
    check(autostart.enable(reg=fake) is True, "enable возвращает True")
    check(autostart.is_enabled(reg=fake) is True,
          "после enable значение присутствует")
    check(autostart.enable(reg=fake) is True, "повторный enable — перезапись")
    check(autostart.disable(reg=fake) is True, "disable возвращает True")
    check(autostart.is_enabled(reg=fake) is False,
          "после disable значения нет")
    # Идемпотентность: ключ в реестре обычно остаётся (общий для многих
    # программ) — повторный disable без значения не бросает и не падает.
    check(autostart.disable(reg=fake) is True,
          "повторный disable без значения — идемпотентен")
    # Совершенно пустой реестр (ключа нет) — False, без исключения.
    check(autostart.disable(reg=FakeReg()) is False,
          "disable без ключа — False, без ошибки")
    check(fake.closed >= 5, "все ключи закрыты")
    check(hasattr(fake, "CreateKeyEx") and not hasattr(fake, "CreateKey"),
          "фейк повторяет НАСТОЯЩУЮ сигнатуру winreg (CreateKeyEx, не "
          "устаревший 5-аргументный CreateKey); сверка с реальностью — "
          "app/tests/test_wm6_autostart_sig.py")
    check(autostart.is_available() == (sys.platform == "win32"),
          "is_available соответствует платформе")


# ------------------------------------------------- 2-4. окно: closeEvent, настройки, поиск


def _ensure_qapp():
    """QApplication должен существовать до любого QMainWindow: без него
    создание QWidget роняет процесс (Qt abort, код 127) вместо падения
    теста. В dual-режиме его уже создаёт main(); под `pytest <файл>`
    обёртки нет — создаём здесь (идемпотентно)."""
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _make_window():
    _ensure_qapp()
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    return MainWindow(FakeDataLayer(), default_settings(), None)


def test_close_event_to_tray():
    import app.window as wm
    from PySide6.QtGui import QCloseEvent

    win = _make_window()
    try:
        msgs = []
        cleanup_calls = []
        win.region_tray_message.connect(lambda t, x: msgs.append((t, x)))
        # стаб отслеживает очистку закрытия (у QCloseEvent нет isIgnored;
        # isAccepted по умолчанию True — отличие даёт только выполнение
        # ветки очистки)
        win._save_layout_silent = lambda: cleanup_calls.append(1)
        win.show()
        check(win.isVisible(), "окно показано до closeEvent")

        orig = wm.QSystemTrayIcon.isSystemTrayAvailable
        try:
            # случай 1: close_to_tray=True + трей доступен — сворачивание
            wm.QSystemTrayIcon.isSystemTrayAvailable = staticmethod(lambda: True)
            win._settings.close_to_tray = True
            ev = QCloseEvent()
            win.closeEvent(ev)
            check(not ev.isAccepted(),
                  "close_to_tray=True: событие проигнорировано (ignore)")
            check(win.isHidden(), "окно скрыто (свёрнуто в трей)")
            check(len(msgs) == 1 and msgs[0][0] == "Свёрнуто в трей",
                  "баллун-пояснение отправлен: %s" % (msgs,))
            check(not cleanup_calls,
                  "при сворачивании очистка НЕ выполняется (работа в трее)")

            # случай 2: close_to_tray=False — обычное закрытие с очисткой
            win.show()
            win._settings.close_to_tray = False
            ev = QCloseEvent()
            win.closeEvent(ev)
            check(ev.isAccepted() and cleanup_calls == [1],
                  "close_to_tray=False: принято + очистка выполнена")
            check(len(msgs) == 1, "баллун при обычном закрытии не отправлен")

            # случай 3: включено, но трей недоступен — обычное закрытие
            win._settings.close_to_tray = True
            wm.QSystemTrayIcon.isSystemTrayAvailable = staticmethod(lambda: False)
            ev = QCloseEvent()
            win.closeEvent(ev)
            check(ev.isAccepted() and len(cleanup_calls) == 2,
                  "трей недоступен: обычное закрытие с очисткой")
        finally:
            wm.QSystemTrayIcon.isSystemTrayAvailable = orig
    finally:
        win.close()


def test_settings_defaults_and_roundtrip():
    from app.settings import (default_settings, load_settings, save_settings)

    s = default_settings()
    check(s.close_to_tray is True, "дефолт close_to_tray=True")
    check(s.autostart_with_windows is False,
          "дефолт autostart_with_windows=False")
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        s.close_to_tray = False
        s.autostart_with_windows = True
        save_settings(s, p)
        loaded, warns = load_settings(p)
        check(loaded.close_to_tray is False, "round-trip close_to_tray")
        check(loaded.autostart_with_windows is True,
              "round-trip autostart_with_windows")
        check(not warns, "round-trip без предупреждений: %s" % warns)


def test_notify_long_search():
    win = _make_window()
    try:
        msgs = []
        win.region_tray_message.connect(lambda t, x: msgs.append((t, x)))

        # короткий поиск — молчим
        win._search_t0 = time.monotonic() - 2.0
        win._notify_long_search_finished("Контрактов найдено: 5")
        check(not msgs, "поиск < порога — без уведомления")
        check(win._search_t0 is None, "маркер сброшен после вызова")

        # долгий поиск — баллун
        win._search_t0 = time.monotonic() - 10.0
        win._notify_long_search_finished("Контрактов найдено: 5")
        check(len(msgs) == 1, "поиск >= порога — уведомление отправлено")
        check("(10 с)" in msgs[0][1] or "(11 с)" in msgs[0][1],
              "текст с длительностью: %s" % msgs[0][1])

        # повторный вызов без маркера — молчит (защита от дублей)
        win._notify_long_search_finished("Контрактов найдено: 5")
        check(len(msgs) == 1, "повтор без маркера — без дубля")

        # маркера нет вовсе — без падения
        win._search_t0 = None
        win._notify_long_search_finished("х")
        check(len(msgs) == 1, "без маркера — без уведомления")
    finally:
        win.close()


def test_settings_tab_widgets():
    win = _make_window()
    try:
        chk_tray = win.set_close_to_tray_chk
        chk_auto = win.set_autostart_chk
        check(chk_tray.isChecked() is True,
              "чекбокс «в трей» включён по умолчанию")
        check(chk_auto.isChecked() is False,
              "чекбокс автозапуска выключен по умолчанию")
    finally:
        win.close()


def test_help_topic_and_version():
    from app.version_info import APP_VERSION, RELEASE_NOTES

    check(APP_VERSION.strip() != "", "APP_VERSION непустой")
    check(RELEASE_NOTES and RELEASE_NOTES[0][2],
          "RELEASE_NOTES непустой")

    win = _make_window()
    try:
        # Обобщённая нумерация (вердикт 03 §8.8): темы №33/№34 дописаны В
        # КОНЕЦ списка в том же коммите — прежняя проверка
        # «_help_topics[-1] == тема №32» ЗАМЕНЕНА полной проверкой
        # нумерации без ослабления: номера 1..39 последовательны и уникальны,
        # объединение _HELP_SECTIONS == {1..39}, тема №32 цела (версия +
        # список изменений + привязка к секции), темы 28-31 на местах.
        # Тема №35 «Оверлей поверх игры» дописана в КОНЕЦ (вердикт 06 §15.3,
        # OX-3) — номера 1-34 не сдвинуты. Тема №36 «Инженерия (справка)»
        # дописана в КОНЕЦ (вердикт 07 §4.5) — номера 1-35 не сдвинуты.
        # Темы №37-39 (пакет фич 2026-12-29: «Проверка обновлений»,
        # «Фильтр контрактов», «История цен») дописаны в КОНЕЦ — номера
        # 1-36 не сдвинуты. Тема №40 «Риск и закон» (EXEC-P2, major batch
        # 2026-12-29) дописана в КОНЕЦ — номера 1-39 не сдвинуты.
        topics = win._help_topics
        check(len(topics) == 40,
              "число тем == 40 (получено %d)" % len(topics))
        for i, (title, _text) in enumerate(topics):
            head = title.split(".", 1)[0]
            check(head.isdigit() and int(head) == i + 1,
                  "номер темы %d совпадает с индексом списка: «%s»"
                  % (i + 1, title[:48]))
        sec_nums = dict(win._HELP_SECTIONS)
        union = {n for nums in sec_nums.values() for n in nums}
        # EXEC-P2: тема №40 в карте секций («Поиск контрактов»)
        check(union == set(range(1, 41)),
              "объединение _HELP_SECTIONS == {1..40}")
        check(all(nums for nums in sec_nums.values()),
              "каждая секция непуста")
        check(28 in sec_nums.get("Сессии и разное", ()),
              "тема №28 на месте (секция «Сессии и разное»)")
        # тема №32 «О программе» — цела (вердикт: остаётся №32 в прежней
        # секции; нумерация существующих тем 1-32 НЕ сдвинута)
        topic32 = topics[31]
        check(topic32[0].startswith("32."), "тема «О программе» — №32")
        check("О программе" in topic32[0], "заголовок темы")
        check(APP_VERSION in topic32[1], "тема содержит версию")
        first_bullet = RELEASE_NOTES[0][2][0]
        check(first_bullet in topic32[1],
              "тема содержит первый пункт изменений")
        # Порядок «новая версия — первой» (обещание в тексте темы 32):
        # заголовок ПОСЛЕДНЕЙ версии встречается в тексте РАНЬШЕ заголовка
        # ПЕРВОЙ (RELEASE_NOTES хранит старые первыми — показ через reversed).
        if len(RELEASE_NOTES) >= 2:
            last_head = "Версия %s от %s:" % (RELEASE_NOTES[-1][0],
                                              RELEASE_NOTES[-1][1])
            first_head = "Версия %s от %s:" % (RELEASE_NOTES[0][0],
                                               RELEASE_NOTES[0][1])
            check(last_head in topic32[1] and first_head in topic32[1]
                  and topic32[1].index(last_head) < topic32[1].index(first_head),
                  "список изменений: новая версия — первой (обещание темы)")
        check(32 in sec_nums.get("Сессии и разное", ()),
              "тема №32 в карте секций")
        check(33 in sec_nums.get("Сессии и разное", ())
              and 34 in sec_nums.get("Сессии и разное", ())
              and 35 in sec_nums.get("Сессии и разное", ()),
              "темы №33/№34/№35 в карте секций «Сессии и разное»")
    finally:
        win.close()


# ------------------------------------------------- 6. якоря проводки (source)


def test_wiring_anchors():
    import app.tray as tray_mod
    import app.window as wm

    tray_src = inspect.getsource(tray_mod)
    check("activated.connect(self._on_tray_activated)" in tray_src,
          "tray: activated подключён")
    check("DoubleClick" in tray_src and "_show_window" in tray_src,
          "tray: DoubleClick -> _show_window")

    for name in ("_proceed_region_search", "_proceed_hybrid_search"):
        src = inspect.getsource(getattr(wm.MainWindow, name))
        check("_search_t0" in src, "%s: ставит маркер начала поиска" % name)

    for name in ("_on_quick_check_finished", "_on_region_search_finished",
                 "_on_hybrid_cache_read"):
        src = inspect.getsource(getattr(wm.MainWindow, name))
        check("_notify_long_search_finished" in src,
              "%s: вызывает уведомление о долгом поиске" % name)

    src = inspect.getsource(wm.MainWindow.closeEvent)
    check("event.ignore()" in src and "isSystemTrayAvailable" in src,
          "closeEvent: ignore + проверка доступности трея")
    check("_save_layout_silent" in src,
          "closeEvent: очистка при обычном закрытии сохранена")

    iss = (ROOT / "tools" / "build" / "installer"
           / "EDTraderAssistant.iss").read_text(encoding="utf-8")
    from app.version_info import APP_VERSION
    check(('#define MyAppVersion "%s"' % APP_VERSION) in iss,
          "версия в .iss синхронна с app/version_info.py")


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    # QApplication — до любых QMainWindow (как у test_sync_progress)
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    for t in tests:
        t()
        print("OK: %s" % t.__name__)
    print("RESULT: PASS — %d проверок в %d тестах" % (CHECKS, len(tests)))
    return 0


if __name__ == "__main__":
    sys.exit(main())