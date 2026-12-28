"""Тесты резервной копии settings.json.bak (вердикт 05 §7; кейсы 1-9).

Покрывает (E5-r1 §5.3 / E4-r2 §1.1, §2, §5.1):
  1. первое сохранение без старого файла — .bak не создаётся, без исключения;
  2. два сохранения A->B — в .bak состояние A, в основном B;
  3. повреждение основного -> восстановление из .bak через ту же _coerce +
     дословная warns-строка «повреждён ... резервная копия settings.json.bak»;
  4. испорчены основной и .bak -> defaults + warning, без raise;
  5. валидный JSON-список в основном (не-dict корень) -> та же ветка .bak;
  6. битый основной НЕ затирает хороший .bak при следующем save;
  7. .bak проходит ЕДИНУЮ нормализацию (_coerce: дефектные поля -> default +
     field-warnings, а не сырой AppSettings(**data));
  8. best-effort: сбой записи .bak не ломает сохранение основного, log.warning,
     остатков .bak.tmp не остаётся;
  9. основной отсутствует + .bak есть -> НЕ восстанавливать (defaults +
     «не найден»), .bak байтово не меняется; устаревший .bak используется
     только при последующей ПОРЧЕ основного (задокументированное поведение).
  + интеграционный кейс: warns ПУСТ при здоровом основном файле (прямая
    защита test_settings.py:42/110, test_app_extras.py:196).
  + K-1 (QA-план 05-r1): НЕ-UTF8 основной — save НЕ падает (UnicodeDecodeError
    — подкласс ValueError, перехват в `_backup_valid_old` расширен), .bak
    байтово цел, load-восстановление до save; не-UTF8 БЕЗ .bak — save не
    падает, .bak не создаётся.

Запуск из корня проекта: python app/tests/test_settings_backup.py
(или pytest). Реальный settings.json игрока НЕ трогается: все кейсы — на
явных временных путях (path=...), ED_TRADER_USER_DATA/ED_JOURNAL_DIR —
изолированный scratch-каталог до импортов (образец test_settings_stage04.py).
"""
import json
import logging
import os
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

_BASE = Path(__file__).resolve().parents[2] / "_scratch" / "night29-05-exec-S"
_BASE.mkdir(parents=True, exist_ok=True)
_TMP = tempfile.mkdtemp(prefix="settings_backup_", dir=str(_BASE))
os.environ["ED_TRADER_USER_DATA"] = _TMP
_JDIR = Path(_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(_JDIR)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import app.settings as settings_mod
from app.settings import (_settings_backup_path, default_settings,
                          load_settings, save_settings)

CHECKS = 0

BAK_NAME = "settings.json.bak"
# Дословная строка восстановления (вердикт 05 §7.3 п.2 / E4-r2 §1.1):
RECOVERY_TAIL = ("— применена резервная копия settings.json.bak "
                 "(последние сохранённые настройки)")


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _mk(**kw):
    s = default_settings()
    for k, v in kw.items():
        setattr(s, k, v)
    return s


def _json_of(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def _bak(p: Path) -> Path:
    return _settings_backup_path(p)


# ---------------------------------------------------------------- кейс 1


def test_case1_first_save_no_bak():
    with tempfile.TemporaryDirectory(dir=str(_BASE)) as td:
        p = Path(td) / "settings.json"
        sA = _mk(player_system="Alpha Centauri")
        save_settings(sA, p)
        check(p.exists(), "кейс1: основной файл создан")
        check(_json_of(p) == asdict(sA), "кейс1: основной валиден")
        check(not _bak(p).exists(), "кейс1: .bak НЕ создан при первом сохранении")
        check(not list(p.parent.glob("*.bak")), "кейс1: никаких *.bak рядом нет")


# ---------------------------------------------------------------- кейс 2


def test_case2_two_saves_bak_holds_previous():
    with tempfile.TemporaryDirectory(dir=str(_BASE)) as td:
        p = Path(td) / "settings.json"
        sA = _mk(player_system="Alpha Centauri", capital_cr=111_000)
        sB = _mk(player_system="Beta Hydri", capital_cr=222_000)
        save_settings(sA, p)
        save_settings(sB, p)
        bak = _bak(p)
        check(bak.exists() and bak.name == BAK_NAME,
              "кейс2: имя .bak ровно %s" % BAK_NAME)
        check(_json_of(bak) == asdict(sA), "кейс2: в .bak состояние A")
        check(_json_of(p) == asdict(sB), "кейс2: в основном B")


# ---------------------------------------------------------------- кейс 3


def test_case3_broken_main_restores_from_bak():
    with tempfile.TemporaryDirectory(dir=str(_BASE)) as td:
        p = Path(td) / "settings.json"
        sA = _mk(player_system="Alpha Centauri", capital_cr=111_000)
        sB = _mk(player_system="Beta Hydri", capital_cr=777_000,
                 ship_name="Python")
        sC = _mk(player_system="Gamma", capital_cr=333_000)
        save_settings(sA, p)
        save_settings(sB, p)
        save_settings(sC, p)          # bak = B, основной = C
        bak_before = _bak(p).read_bytes()
        p.write_text("{broken", encoding="utf-8")
        loaded, warns = load_settings(p)
        check(loaded.player_system == "Beta Hydri"
              and loaded.capital_cr == 777_000
              and loaded.ship_name == "Python",
              "кейс3: поля из .bak (состояние B), не из основного/дефолта")
        check(loaded != default_settings(),
              "кейс3: настройки НЕ сброшены на дефолт (B отличался от дефолта)")
        check(len(warns) >= 1, "кейс3: warns непустой")
        check(warns[0].startswith("settings.json повреждён (")
              and RECOVERY_TAIL in warns[0],
              "кейс3: дословная строка восстановления первой: %s" % warns[0])
        check("повреждён" in warns[0] and "резерв" in warns[0]
              and BAK_NAME in warns[0],
              "кейс3: подстроки-якоря «повреждён»/«резерв»/«settings.json.bak»")
        check(_bak(p).read_bytes() == bak_before,
              "кейс3: load не изменил .bak")


# ---------------------------------------------------------------- кейс 4


def test_case4_both_broken_defaults_no_raise():
    with tempfile.TemporaryDirectory(dir=str(_BASE)) as td:
        p = Path(td) / "settings.json"
        p.write_text("{broken", encoding="utf-8")
        _bak(p).write_text("{broken2", encoding="utf-8")
        loaded, warns = load_settings(p)   # не должно бросить
        check(loaded == default_settings(),
              "кейс4: оба биты -> defaults (без raise)")
        check(len(warns) >= 1
              and any("применены настройки по умолчанию" in w for w in warns),
              "кейс4: текущая ветка «по умолчанию» сохранена: %s" % warns)
        check(not any("резервн" in w for w in warns),
              "кейс4: без фразы про резервную копию")


# ---------------------------------------------------------------- кейс 5


def test_case5_list_root_same_recovery_branch():
    with tempfile.TemporaryDirectory(dir=str(_BASE)) as td:
        p = Path(td) / "settings.json"
        sA = _mk(player_system="Alpha Centauri", capital_cr=444_000)
        sB = _mk(player_system="Beta Hydri", capital_cr=555_000)
        save_settings(sA, p)
        save_settings(sB, p)          # bak = A
        p.write_text(json.dumps([1, 2]), encoding="utf-8")
        loaded, warns = load_settings(p)
        check(loaded.player_system == "Alpha Centauri"
              and loaded.capital_cr == 444_000,
              "кейс5: не-dict корень -> восстановление из .bak (состояние A)")
        check(warns[0].startswith("settings.json повреждён (")
              and RECOVERY_TAIL in warns[0],
              "кейс5: та же строка восстановления: %s" % warns[0])


# ---------------------------------------------------------------- кейс 6


def test_case6_broken_main_does_not_overwrite_good_bak():
    with tempfile.TemporaryDirectory(dir=str(_BASE)) as td:
        p = Path(td) / "settings.json"
        sA = _mk(player_system="Alpha Centauri")
        sB = _mk(player_system="Beta Hydri")
        sC = _mk(player_system="Gamma", capital_cr=999_000)
        save_settings(sA, p)
        save_settings(sB, p)          # bak = A, основной = B
        p.write_text("{broken", encoding="utf-8")
        save_settings(sC, p)          # битый основной НЕ затирает хороший .bak
        check(_json_of(_bak(p)) == asdict(sA),
              "кейс6: .bak остался состоянием A")
        check(_json_of(p) == asdict(sC), "кейс6: основной перезаписан валидным C")


# ---------------------------------------------------------------- кейс 7


def test_case7_bak_goes_through_same_coerce():
    with tempfile.TemporaryDirectory(dir=str(_BASE)) as td:
        p = Path(td) / "settings.json"
        d = default_settings()
        # .bak с дефектными полями: путь восстановления обязан идти через
        # _coerce (default + field-warnings), а не сырой AppSettings(**data).
        _bak(p).write_text(json.dumps({
            "player_system": "Gamma", "capital_cr": "миллион",
            "economy_mode": "turbo"}), encoding="utf-8")
        p.write_text("{broken", encoding="utf-8")
        loaded, warns = load_settings(p)
        check(loaded.player_system == "Gamma", "кейс7: валидное поле из .bak")
        check(loaded.capital_cr == d.capital_cr,
              "кейс7: дефектный capital_cr -> default (_coerce)")
        check(loaded.economy_mode == "hybrid",
              "кейс7: economy_mode='turbo' -> default (_validate_values)")
        check(warns[0].startswith("settings.json повреждён (")
              and RECOVERY_TAIL in warns[0],
              "кейс7: строка восстановления ПЕРВАЯ")
        check(any("capital_cr" in w for w in warns[1:])
              and any("economy_mode" in w for w in warns[1:]),
              "кейс7: field-warnings от _coerce ПОСЛЕ строки восстановления: %s"
              % warns)


# ---------------------------------------------------------------- кейс 8


class _Capture(logging.Handler):
    def __init__(self):
        logging.Handler.__init__(self)
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())


def test_case8_bak_write_failure_best_effort():
    with tempfile.TemporaryDirectory(dir=str(_BASE)) as td:
        p = Path(td) / "settings.json"
        sA = _mk(player_system="Alpha Centauri")
        sB = _mk(player_system="Beta Hydri")
        sC = _mk(player_system="Gamma", capital_cr=123_456)
        save_settings(sA, p)
        save_settings(sB, p)          # bak = A, основной = B
        bak_before = _bak(p).read_bytes()

        cap = _Capture()
        logger = logging.getLogger("app.settings")
        logger.addHandler(cap)
        real_replace = os.replace

        def _fail_bak_replace(src, dst):
            if str(dst).endswith(".bak"):
                raise OSError("мок-сбой записи .bak")
            return real_replace(src, dst)

        settings_mod.os.replace = _fail_bak_replace
        try:
            save_settings(sC, p)      # НЕ должно бросить
        finally:
            settings_mod.os.replace = real_replace
            logger.removeHandler(cap)

        check(_json_of(p) == asdict(sC),
              "кейс8: основной файл сохранён несмотря на сбой .bak")
        check(_bak(p).read_bytes() == bak_before,
              "кейс8: .bak не изменён сбоем записи")
        bak_tmp = p.with_name(BAK_NAME + ".tmp")
        check(not bak_tmp.exists(), "кейс8: остатков .bak.tmp не осталось")
        check(any("settings.json.bak не записан" in m for m in cap.messages),
              "кейс8: log.warning о сбое .bak: %s" % cap.messages)


# ---------------------------------------------------------------- кейс 9


def test_case9_missing_main_does_not_restore_from_bak():
    with tempfile.TemporaryDirectory(dir=str(_BASE)) as td:
        p = Path(td) / "settings.json"
        sA = _mk(player_system="Alpha Centauri", capital_cr=111_000)
        sB = _mk(player_system="Beta Hydri")
        save_settings(sA, p)
        save_settings(sB, p)          # bak = A
        os.remove(p)
        bak_before = _bak(p).read_bytes()
        # (а) основной отсутствует -> defaults + «не найден», .bak НЕ читается
        loaded, warns = load_settings(p)
        check(loaded == default_settings(), "кейс9а: defaults при отсутствии")
        check(len(warns) == 1 and "не найден" in warns[0],
              "кейс9а: ровно одна строка «не найден»: %s" % warns)
        check(not any("резервн" in w or "восстановлен" in w for w in warns),
              "кейс9а: без фраз о восстановлении из .bak")
        check(_bak(p).read_bytes() == bak_before,
              "кейс9а: .bak байтово не изменён")
        # (б) следующее сохранение не трогает устаревший .bak
        sC = _mk(player_system="Gamma", capital_cr=333_000)
        save_settings(sC, p)
        check(_json_of(p) == asdict(sC), "кейс9б: основной = C")
        check(_bak(p).read_bytes() == bak_before,
              "кейс9б: .bak остался устаревшим (состояние A), не затёрт")
        # (в) порча основного -> восстановление из устаревшего .bak
        p.write_text("{broken", encoding="utf-8")
        loaded, warns = load_settings(p)
        check(loaded.player_system == "Alpha Centauri"
              and loaded.capital_cr == 111_000,
              "кейс9в: восстановление из устаревшего .bak (задокументировано)")
        check(warns[0].startswith("settings.json повреждён (")
              and RECOVERY_TAIL in warns[0],
              "кейс9в: строка восстановления §7.3 п.2: %s" % warns[0])


# ------------------------------------------------- K-1 (QA-план 05-r1, волна S)


def test_k1_non_utf8_main_with_good_bak():
    """Не-UTF8 основной + ХОРОШИЙ .bak: save НЕ падает (UnicodeDecodeError —
    подкласс ValueError, перехват расширен по QA-плану 05-r1 K-1), .bak
    байтово цел, основной перезаписан валидным. Порядок под-сценариев — по
    оговорке подписи B: сначала load-восстановление (основной ещё битый),
    затем save."""
    with tempfile.TemporaryDirectory(dir=str(_BASE)) as td:
        p = Path(td) / "settings.json"
        sA = _mk(player_system="Alpha Centauri")
        sB = _mk(player_system="Beta Hydri", capital_cr=222_000)
        save_settings(sA, p)
        save_settings(sB, p)          # bak = A, основной = B
        bak_before = _bak(p).read_bytes()
        p.write_bytes(b"\xff\xfe\x00broken utf8\x00")   # НЕ-UTF8 основной
        # (а) load до save: путь восстановления из .bak (основной не читается
        # как UTF-8 -> ValueError -> ветка восстановления)
        loaded, warns = load_settings(p)
        check(loaded.player_system == "Alpha Centauri",
              "K-1а: восстановление из .bak при НЕ-UTF8 основном")
        check(warns[0].startswith("settings.json повреждён (")
              and RECOVERY_TAIL in warns[0],
              "K-1а: дословная строка восстановления: %s" % warns[0])
        # (б) save при НЕ-UTF8 основном: НЕ падает, .bak цел байтово
        sC = _mk(player_system="Gamma", capital_cr=333_000)
        save_settings(sC, p)          # падение здесь = провал K-1
        check(_bak(p).read_bytes() == bak_before,
              "K-1б: .bak байтово цел (битый НЕ-UTF8 не затирает хороший .bak)")
        check(_json_of(p) == asdict(sC),
              "K-1б: основной перезаписан валидным C (save дошёл до конца)")


def test_k1_non_utf8_main_without_bak():
    """Не-UTF8 основной БЕЗ .bak: save НЕ падает (бэкап не нужен), создаёт
    валидный основной, .bak не появляется."""
    with tempfile.TemporaryDirectory(dir=str(_BASE)) as td:
        p = Path(td) / "settings.json"
        p.write_bytes(b"\xff\xfe\x00broken utf8\x00")
        sD = _mk(player_system="Delta")
        save_settings(sD, p)          # не должно бросить
        check(_json_of(p) == asdict(sD), "K-1в: основной создан валидным")
        check(not _bak(p).exists(), "K-1в: .bak не создан")


# ------------------------------------------------- интеграционный кейс + якорь


def test_warns_empty_when_healthy():
    with tempfile.TemporaryDirectory(dir=str(_BASE)) as td:
        p = Path(td) / "settings.json"
        sA = _mk(player_system="Alpha Centauri")
        save_settings(sA, p)
        loaded, warns = load_settings(p)
        check(warns == [], "интеграционный: warns пуст после первого save")
        sB = _mk(player_system="Beta Hydri", capital_cr=456_000)
        save_settings(sB, p)          # теперь рядом есть валидный .bak
        loaded, warns = load_settings(p)
        check(warns == [],
              "интеграционный: при здоровом основном .bak не читается, "
              "warns пуст: %s" % warns)
        check(loaded == sB, "интеграционный: load == последнее сохранённое B")


def test_backup_path_single_source():
    p = Path(_TMP) / "settings.json"
    check(_settings_backup_path(p) == p.with_name("settings.json.bak"),
          "якорь: единая функция пути бэкапа")


def main():
    test_case1_first_save_no_bak()
    test_case2_two_saves_bak_holds_previous()
    test_case3_broken_main_restores_from_bak()
    test_case4_both_broken_defaults_no_raise()
    test_case5_list_root_same_recovery_branch()
    test_case6_broken_main_does_not_overwrite_good_bak()
    test_case7_bak_goes_through_same_coerce()
    test_case8_bak_write_failure_best_effort()
    test_case9_missing_main_does_not_restore_from_bak()
    test_k1_non_utf8_main_with_good_bak()
    test_k1_non_utf8_main_without_bak()
    test_warns_empty_when_healthy()
    test_backup_path_single_source()
    print("OK test_settings_backup: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())