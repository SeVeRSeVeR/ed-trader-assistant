"""app/tests/test_wm6_autostart_sig.py — WM6-A: сверка app/autostart.py
с НАСТОЯЩИМИ сигнатурами winreg (P0 «тихая ложь» в автозапуске).

Контекст дефекта (волна WM6-A, срез 0a7b61c):
  app/autostart.py вызывал
      reg.CreateKey(HKEY_CURRENT_USER, run_key, 0, KEY_SET_VALUE, 0)
  — пять аргументов. Реальная сигнатура winreg.CreateKey в этом окружении
  (Python 3.14.3) — `(key, sub_key, /)`, ровно два позиционных параметра.
  Итог: любой реальный enable() падал с TypeError, а тесты были зелёными,
  потому что фейковый реестр в test_app_extras.py был объявлен
  `CreateKey(self, root, path, _reserved, _access, _options)` — то есть
  фейк был написан ПОД ту же ошибку, что и production-код. Прогон с
  reg=<фейк> физически не может поймать расхождение с настоящим winreg.

Что делает этот файл:
  (а) test_enable_disable_match_real_winreg_signature — «шпион», у которого
      методы создаются ДИНАМИЧЕСКИ из настоящих сигнатур winreg через
      inspect.signature + Signature.bind (bind бросает TypeError ровно при
      том расхождении аргументов, которое бросил бы настоящий C-вызов).
      Реестр НЕ трогает: все операции идут в память. Прогоняются через
      шпиона enable()/disable()/is_enabled().
  (б) test_real_winreg_createkey_arity — прямой контроль самой сигнатуры:
      документирует реальность (CreateKey = 2 позиционных параметра,
      CreateKeyEx = 4 параметра с дефолтами), чтобы будущий фейк снова
      не разъехался с winreg. Этот тест зелёный и ДО, и ПОСЛЕ правки —
      он «канарейка».
  (в) test_spy_rejects_wrong_arity — контроль самого шпиона: доказывает,
      что (а) не «зелёный по умолчанию», а реально сверяет аргументы.

РЕАЛЬНЫЙ РЕЕСТР НЕ ТРОГАЕТСЯ: ни одной записи в
HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run. Тесты работают
только со шпионом; winreg используется исключительно как источник
сигнатур (inspect.signature), его функции не вызываются.

Запуск:
    python -m pytest app/tests/test_wm6_autostart_sig.py -q
"""
import inspect
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_TMP = tempfile.mkdtemp(prefix="ed_wm6_autostart_sig_")
os.environ.setdefault("ED_TRADER_USER_DATA", str(Path(_TMP) / "ud"))
_JDIR = Path(_TMP) / "journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


try:
    import winreg
except ImportError:  # pragma: no cover — не-Windows
    winreg = None

# Имена функций winreg, которые app/autostart.py имеет право вызывать.
_WATCHED = ("CreateKey", "CreateKeyEx", "OpenKey", "OpenKeyEx",
            "SetValueEx", "QueryValueEx", "DeleteValue", "CloseKey")


def _real_sig(name):
    """Настоящая сигнатура winreg.<name> (None, если функции нет)."""
    fn = getattr(winreg, name, None)
    return inspect.signature(fn) if fn is not None else None


# ---------------------------------------------------------------------------
# (а) Шпион: методы собираются из НАСТОЯЩИХ сигнатур winreg.
# ---------------------------------------------------------------------------


class SigSpy:
    """Подмена winreg с ЖЁСТКОЙ сверкой аргументов по реальной сигнатуре.

    Каждое watched-функции соответствует метод-обёртка, который сначала
    выполняет ``real_sig.bind(*args, **kwargs)`` — то есть повторяет
    проверку числа/имён/позиционности аргументов, которую сделал бы
    настоящий C-вызов (несовпадение → TypeError), — и только потом
    выполняет фейковую операцию в памяти. Так Spy НЕ может «согласиться»
    с неверным вызовом: расхождение с winreg падает тем же TypeError.
    """

    def __init__(self):
        self.store = {}
        self.calls = []
        self.closed = 0
        # константы winreg — берём настоящие (только чтение)
        self.HKEY_CURRENT_USER = winreg.HKEY_CURRENT_USER
        self.KEY_SET_VALUE = winreg.KEY_SET_VALUE
        self.KEY_READ = winreg.KEY_READ
        self.KEY_ALL_ACCESS = winreg.KEY_ALL_ACCESS
        self.REG_SZ = winreg.REG_SZ
        for name in _WATCHED:
            if _real_sig(name) is None:
                continue
            setattr(self, name, self._make_method(name))

    def _make_method(self, name):
        real_sig = _real_sig(name)

        def method(*args, **kwargs):
            # ровно та проверка, которую сделал бы настоящий winreg
            real_sig.bind(*args, **kwargs)
            self.calls.append(name)
            return self._impl(name, args, kwargs)

        method.__name__ = name
        method.__qualname__ = "SigSpy.%s" % name
        return method

    def _impl(self, name, args, kwargs):
        if name in ("CreateKey", "CreateKeyEx"):
            key, sub_key = args[0], args[1]
            return self.store.setdefault((key, sub_key), {})
        if name in ("OpenKey", "OpenKeyEx"):
            key, sub_key = args[0], args[1]
            if (key, sub_key) not in self.store:
                raise OSError("ключ не найден")
            return self.store[(key, sub_key)]
        if name == "SetValueEx":
            key, value_name = args[0], args[1]
            value = args[4] if len(args) > 4 else kwargs.get("value")
            key[value_name] = value
            return None
        if name == "QueryValueEx":
            key, value_name = args[0], args[1]
            if value_name not in key:
                raise OSError("значение не найдено")
            return (key[value_name], self.REG_SZ)
        if name == "DeleteValue":
            key, value_name = args[0], args[1]
            if value_name not in key:
                raise OSError("значение не найдено")
            del key[value_name]
            return None
        if name == "CloseKey":
            self.closed += 1
            return None
        raise AssertionError("неизвестная операция winreg: %s" % name)


# ---------------------------------------------------------------------------
# (а) Сверка с настоящей сигнатурой
# ---------------------------------------------------------------------------


def test_enable_disable_match_real_winreg_signature():
    """enable/disable/is_enabled обязаны вызывать winreg с аргументами,
    которые принимает НАСТОЯЩАЯ сигнатура (иначе TypeError).

    Красный ДО: app/autostart.py передаёт в CreateKey пять аргументов при
    реальной сигнатуре (key, sub_key, /) — падает на enable()."""
    check(winreg is not None,
          "winreg недоступен: тест осмыслен только на Windows")
    from app import autostart

    spy = SigSpy()
    # ДО правки здесь падает TypeError: CreateKey expected 2 arguments, got 5
    check(autostart.enable(reg=spy) is True, "enable возвращает True")
    check(spy.calls and spy.calls[0] in ("CreateKey", "CreateKeyEx"),
          "enable открыл/создал ключ через winreg (%r)" % spy.calls)
    check(autostart.is_enabled(reg=spy) is True,
          "после enable значение присутствует")
    check(autostart.enable(reg=spy) is True, "повторный enable — перезапись")
    check(autostart.disable(reg=spy) is True, "disable возвращает True")
    check(autostart.is_enabled(reg=spy) is False,
          "после disable значения нет")
    check(autostart.disable(reg=spy) is True,
          "повторный disable идемпотентен (ключа-значения нет)")
    check(spy.closed >= 6,
          "все открытые ключи закрыты (closed=%d)" % spy.closed)
    # ни одного «лишнего» имени функции: только то, что есть в winreg
    check(set(spy.calls) <= set(_WATCHED),
          "вызваны только известные winreg-функции: %r" % sorted(set(spy.calls)))


def test_enable_writes_expected_value_name():
    """Смысловой контроль: значение пишется под VALUE_NAME в Run-ключе."""
    from app import autostart

    spy = SigSpy()
    autostart.enable(reg=spy)
    run_key = (spy.HKEY_CURRENT_USER, autostart.RUN_KEY)
    check(run_key in spy.store, "ключ Run создан")
    check(autostart.VALUE_NAME in spy.store[run_key],
          "значение записано под именем %s" % autostart.VALUE_NAME)
    check(bool(spy.store[run_key][autostart.VALUE_NAME]),
          "значение автозапуска непустое")


# ---------------------------------------------------------------------------
# (б) Прямой контроль настоящей сигнатуры (канарейка, зелёный ДО и ПОСЛЕ)
# ---------------------------------------------------------------------------


def test_real_winreg_createkey_arity():
    """Документируем РЕАЛЬНОСТЬ, а не наш фейк.

    winreg.CreateKey в этом окружении — (key, sub_key, /): ровно 2
    позиционных-only параметра. Пять аргументов (как в старом
    app/autostart.py) недопустимы. CreateKeyEx — 4 параметра,
    reserved/access с дефолтами."""
    check(winreg is not None,
          "winreg недоступен: тест осмыслен только на Windows")

    sig = _real_sig("CreateKey")
    params = list(sig.parameters.values())
    check(len(params) == 2,
          "winreg.CreateKey имеет 2 параметра, реально %d: %s"
          % (len(params), sig))
    check(all(p.kind is inspect.Parameter.POSITIONAL_ONLY for p in params),
          "оба параметра CreateKey — positional-only: %s" % sig)

    sig_ex = _real_sig("CreateKeyEx")
    check(sig_ex is not None, "winreg.CreateKeyEx существует")
    params_ex = list(sig_ex.parameters.values())
    check(len(params_ex) == 4,
          "winreg.CreateKeyEx имеет 4 параметра, реально %d: %s"
          % (len(params_ex), sig_ex))
    defaulted = [p for p in params_ex
                 if p.default is not inspect.Parameter.empty]
    check(len(defaulted) == 2,
          "у CreateKeyEx ровно 2 параметра с дефолтами (reserved, access): %s"
          % sig_ex)

    sig_open = _real_sig("OpenKey")
    params_open = list(sig_open.parameters.values())
    check(len(params_open) == 4,
          "winreg.OpenKey имеет 4 параметра, реально %d: %s"
          % (len(params_open), sig_open))
    # OpenKey(key, sub_key, reserved=0, access=…) — вызов из disable()/
    # is_enabled() с четырьмя аргументами корректен.
    sig_open.bind(1, "sub", 0, 2)


# ---------------------------------------------------------------------------
# (в) Контроль самого шпиона
# ---------------------------------------------------------------------------


def test_spy_rejects_wrong_arity():
    """Шпион не «зелёный по умолчанию»: неверная арность падает TypeError.

    Без этого теста (а) было бы бессмысленным — Spy мог бы принимать что
    угодно. Здесь доказывается, что сверка реальна."""
    check(winreg is not None,
          "winreg недоступен: тест осмыслен только на Windows")
    spy = SigSpy()

    wrong = (spy.HKEY_CURRENT_USER, r"Software\X", 0,
             spy.KEY_SET_VALUE, 0)
    try:
        spy.CreateKey(*wrong)
    except TypeError as exc:
        check("argument" in str(exc).lower() or "positional" in str(exc).lower(),
              "CreateKey(5 аргументов) отвергнут как TypeError: %s" % exc)
    else:
        raise AssertionError(
            "FAIL: Spy принял CreateKey с 5 аргументами при реальной "
            "сигнатуре %s — сверка не работает" % _real_sig("CreateKey"))

    right = (spy.HKEY_CURRENT_USER, r"Software\X")
    spy.CreateKeyEx(*right, 0, spy.KEY_SET_VALUE)  # 4 аргумента — ок
    check((spy.HKEY_CURRENT_USER, r"Software\X") in spy.store,
          "CreateKeyEx с 4 аргументами принят")


def main():
    test_enable_disable_match_real_winreg_signature()
    test_enable_writes_expected_value_name()
    test_real_winreg_createkey_arity()
    test_spy_rejects_wrong_arity()
    print("OK test_wm6_autostart_sig: %d checks" % CHECKS)


if __name__ == "__main__":
    main()