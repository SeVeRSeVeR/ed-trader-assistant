"""app/autostart.py — автозапуск приложения вместе с Windows.

Запись в HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run (текущий
пользователь — права администратора не нужны). winreg импортируется лениво
внутри функций: модуль импортируется везде (в т.ч. тестами с фейковым
реестром) и не должен падать на не-Windows платформах.

Реестр меняется ТОЛЬКО по явному действию пользователя (чекбокс
«Запускать приложение вместе с Windows» на вкладке «Настройки»);
по умолчанию выключено (settings.autostart_with_windows = False).

Параметры reg/run_key/value_name во всех функциях — точки подмены для
тестов: реальный реестр тесты не трогают.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

log = logging.getLogger("app.autostart")

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "EDTraderAssistant"


def is_available() -> bool:
    """Автозапуск через HKCU\\...\\Run поддерживается только в Windows."""
    return sys.platform == "win32"


def _command_line() -> str:
    """Команда автозапуска: frozen-сборка — исполняемый файл; запуск из
    исходников — python + main.py проекта."""
    if getattr(sys, "frozen", False):
        return '"%s"' % sys.executable
    main_py = Path(__file__).resolve().parent / "main.py"
    return '"%s" "%s"' % (sys.executable, main_py)


def enable(reg=None, run_key=None, value_name=None) -> bool:
    """Добавить (или перезаписать) значение автозапуска. Бросает OSError
    при отказе реестра — обработчик в окне показывает ошибку и откатывает
    чекбокс.

    Ключ создаётся через winreg.CreateKeyEx(key, sub_key, reserved=0,
    access=…): ровно четыре аргумента, как в реальной сигнатуре.
    Урок WM6-A (P0 «тихая ложь»): раньше здесь вызывался
    CreateKey с пятью аргументами при реальной сигнатуре
    `(key, sub_key, /)`, из-за чего любой enable() падал с TypeError, а
    тесты оставались зелёными — фейковый реестр был написан под ту же
    ошибку. Фейк/шпион в тестах обязан повторять НАСТОЯЩУЮ сигнатуру
    winreg (см. app/tests/test_wm6_autostart_sig.py — Spy сверяет
    аргументы через inspect.signature(winreg.<имя>).bind)."""
    import winreg
    reg = reg if reg is not None else winreg
    run_key = run_key or RUN_KEY
    value_name = value_name or VALUE_NAME
    key = reg.CreateKeyEx(reg.HKEY_CURRENT_USER, run_key, 0,
                          reg.KEY_SET_VALUE)
    try:
        reg.SetValueEx(key, value_name, 0, reg.REG_SZ, _command_line())
    finally:
        reg.CloseKey(key)
    log.info("Автозапуск включён (%s\\%s)", run_key, value_name)
    return True


def disable(reg=None, run_key=None, value_name=None) -> bool:
    """Убрать значение автозапуска. Отсутствующий ключ/значение — не
    ошибка (уже выключено)."""
    import winreg
    reg = reg if reg is not None else winreg
    run_key = run_key or RUN_KEY
    value_name = value_name or VALUE_NAME
    try:
        key = reg.OpenKey(reg.HKEY_CURRENT_USER, run_key, 0,
                          reg.KEY_SET_VALUE)
    except OSError:
        return False
    try:
        try:
            reg.DeleteValue(key, value_name)
        except OSError:
            pass  # значения нет — уже выключено
    finally:
        reg.CloseKey(key)
    log.info("Автозапуск выключен (%s\\%s)", run_key, value_name)
    return True


def is_enabled(reg=None, run_key=None, value_name=None) -> bool:
    """Значение автозапуска присутствует в реестре."""
    import winreg
    reg = reg if reg is not None else winreg
    run_key = run_key or RUN_KEY
    value_name = value_name or VALUE_NAME
    try:
        key = reg.OpenKey(reg.HKEY_CURRENT_USER, run_key, 0, reg.KEY_READ)
    except OSError:
        return False
    try:
        value, _type = reg.QueryValueEx(key, value_name)
        return bool(value)
    except OSError:
        return False
    finally:
        reg.CloseKey(key)