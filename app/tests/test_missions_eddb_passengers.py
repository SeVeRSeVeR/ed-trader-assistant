"""WM1-B (контракт этапа 04, §6 «Пассажирские места», §9) — read-only проверка
подсчёта пассажирских мест по каютам `knowledge/ed.db`.

Проверяемое поведение (контракт `app/missions_helper.py`):
    passenger_cabin_slots(module_names, db_path=None) -> int

Что проверяется (все ожидания берутся из РЕАЛЬНЫХ строк базы тем же read-only
SQL — выдуманных чисел в ассертах нет):
  1. каждая из шести групп кают `pce`, `pci`, `pcm`, `pcq`, `pcemkii`,
     `pcimkii` даёт положительный вклад по своим строкам базы;
  2. `grp='pc'` — Prospector Limpet Controller (у его строк ключа `passengers`
     в `extra_json` НЕТ): 0 мест, без исключения и без ложного вклада. Это
     главная ловушка: префикс `pc` совпадает с префиксом групп кают;
  3. пустой список, `None` и неизвестный модуль — 0 без исключения;
  4. mix-фит из кают разных групп — точная сумма мест;
  5. sha256 `knowledge/ed.db` до и после теста равен каноническому
     `cf867dc9…aaa8` (база открыта строго `mode=ro`).

Идентификаторы модулей — значения `modules.symbol` (прецедент проекта:
`app/combat_math.py:101` и `app/engineering_calc.py:233` сопоставляют модуль
по `lower(symbol)`, `app/loadout_fit.py:81` берёт `symbol, name, …`).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen PYTHONIOENCODING=utf-8 \
    python -m pytest app/tests/test_missions_eddb_passengers.py -q

Изоляция: реальные `%LOCALAPPDATA%` и `Saved Games\…` не читаются и не пишутся;
`ED_TRADER_USER_DATA`/`ED_JOURNAL_DIR` выставлены во временные каталоги ДО
импорта `app` (setdefault бережёт переменные, которые ставит `run_all.py`).
"""
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_UD_TMP = tempfile.mkdtemp(prefix="ed_wm1b_ud_")
_JD_TMP = tempfile.mkdtemp(prefix="ed_wm1b_jd_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD_TMP)
os.environ.setdefault("ED_JOURNAL_DIR", _JD_TMP)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DB_PATH = ROOT / "knowledge" / "ed.db"
DB_SHA256 = "cf867dc989f7f1869eefe0e9ae4a68afd8c1da9ac24e9f5baf6e488665a0aaa8"

CABIN_GROUPS = ("pce", "pci", "pcm", "pcq", "pcemkii", "pcimkii")
LIMPET_GRP = "pc"

CHECKS = 0


def _ok(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _db_rows(grps):
    """Строки modules по указанным группам: только mode=ro, без записи."""
    uri = "file:%s?mode=ro" % DB_PATH.as_posix()
    con = sqlite3.connect(uri, uri=True)
    try:
        q = ("SELECT grp, symbol, name, class, rating, extra_json "
             "FROM modules WHERE grp IN (%s) ORDER BY grp, class, rating"
             % ",".join("?" * len(grps)))
        out = []
        for grp, sym, name, cls, rating, extra in con.execute(q, tuple(grps)):
            try:
                ex = json.loads(extra) if extra else {}
            except ValueError:
                ex = {}
            out.append({"grp": grp, "symbol": sym, "name": name,
                        "class": cls, "rating": rating, "extra": ex})
        return out
    finally:
        con.close()


def _slots(*symbols, **kw):
    """Вызов проверяемой функции (импорт ленивый: до WM1-A модуля нет)."""
    from app.missions_helper import passenger_cabin_slots
    return passenger_cabin_slots(list(symbols), **kw)


def _one_per_group():
    """По одной реальной строке на каждую из шести групп кают."""
    rows = _db_rows(CABIN_GROUPS)
    by_grp = {}
    for r in rows:
        by_grp.setdefault(r["grp"], []).append(r)
    missing = [g for g in CABIN_GROUPS if g not in by_grp]
    _ok(not missing, "в базе нет строк групп кают: %s" % missing)
    return {g: v[0] for g, v in by_grp.items()}


def test_cabin_groups_give_positive_contribution():
    """П.1: каждая группа кают даёт вклад, равный passengers её строки."""
    for grp, row in sorted(_one_per_group().items()):
        seats = row["extra"].get("passengers")
        _ok(isinstance(seats, int) and seats > 0,
            "у строки %s (%s) в базе нет положительного passengers: %r"
            % (grp, row["symbol"], seats))
        got = _slots(row["symbol"])
        _ok(got == seats,
            "группа %s: passenger_cabin_slots(%r) = %r, в базе passengers = %r"
            % (grp, row["symbol"], got, seats))


def test_all_rows_of_each_group_are_counted():
    """П.1 (дополнительно): все строки группы считаются, а не только первая."""
    rows = _db_rows(CABIN_GROUPS)
    for grp in CABIN_GROUPS:
        grp_rows = [r for r in rows if r["grp"] == grp]
        _ok(len(grp_rows) > 0, "группа %s пуста в базе" % grp)
        total = sum(int(r["extra"].get("passengers") or 0) for r in grp_rows)
        got = _slots(*[r["symbol"] for r in grp_rows])
        _ok(got == total,
            "группа %s: сумма по %d строкам = %r, посчитано %r"
            % (grp, len(grp_rows), total, got))


def test_prospector_limpet_controller_is_not_a_cabin():
    """П.2: grp='pc' — Prospector Limpet Controller, 0 мест, без исключения."""
    limpets = _db_rows((LIMPET_GRP,))
    _ok(len(limpets) > 0, "в базе нет строк группы %s" % LIMPET_GRP)
    for r in limpets:
        _ok("passengers" not in r["extra"],
            "у строки %s (grp=%s) появился ключ passengers: %r"
            % (r["symbol"], r["grp"], r["extra"]))
        _ok("Prospector Limpet Controller" in (r["name"] or ""),
            "строка %s группы %s — не Prospector Limpet Controller: %r"
            % (r["symbol"], r["grp"], r["name"]))
    got = _slots(*[r["symbol"] for r in limpets])
    _ok(got == 0, "Prospector Limpet Controller дал %r мест (ожидалось 0)" % got)

    one_cabin = _one_per_group()["pce"]
    mixed = _slots(one_cabin["symbol"], limpets[0]["symbol"])
    _ok(mixed == one_cabin["extra"]["passengers"],
        "каюта + Prospector Limpet Controller: %r мест, ожидалось %r"
        % (mixed, one_cabin["extra"]["passengers"]))


def test_empty_none_and_unknown_modules():
    """П.3: пустой список, None и неизвестный модуль — 0 без исключения."""
    _ok(_slots() == 0, "пустой список дал %r (ожидалось 0)" % _slots())
    _ok(_slots([]) == 0, "пустой список: %r" % _slots([]))
    from app.missions_helper import passenger_cabin_slots
    _ok(passenger_cabin_slots(None) == 0, "None должен давать 0")
    unknown = ["Int_Nope_Cabin_Size9_Class9", "Какая-то неизвестная модель", ""]
    _ok(_slots(*unknown) == 0,
        "неизвестные модули дали %r (ожидалось 0)" % _slots(*unknown))


def test_mixed_fit_sum_across_groups():
    """П.4: mix-фит из кают разных групп — точная сумма."""
    pick = _one_per_group()
    symbols = [pick[g]["symbol"] for g in CABIN_GROUPS]
    expect = sum(int(pick[g]["extra"]["passengers"]) for g in CABIN_GROUPS)
    got = _slots(*symbols)
    _ok(got == expect,
        "mix-фит из 6 кают: %r мест, ожидалось %r" % (got, expect))

    limp = _db_rows((LIMPET_GRP,))[0]
    got2 = _slots(*symbols, limp["symbol"])
    _ok(got2 == expect,
        "mix-фит + Prospector Limpet Controller: %r, ожидалось %r"
        % (got2, expect))


def test_explicit_db_path_and_default_agree():
    """Явный db_path и путь по умолчанию дают один результат."""
    row = _one_per_group()["pcm"]
    default = _slots(row["symbol"])
    explicit = _slots(row["symbol"], db_path=DB_PATH)
    _ok(default == explicit == row["extra"]["passengers"],
        "pcm %r: по умолчанию %r, явный путь %r, в базе %r"
        % (row["symbol"], default, explicit, row["extra"]["passengers"]))


def test_edb_sha256_unchanged():
    """П.5: база только чтение — sha256 не изменился."""
    _ok(DB_PATH.is_file(), "нет базы %s" % DB_PATH)
    _ok(_sha256(DB_PATH) == DB_SHA256,
        "sha256 knowledge/ed.db изменился: %s" % _sha256(DB_PATH))


def main() -> int:
    import inspect
    before = _sha256(DB_PATH) if DB_PATH.is_file() else None
    fails = 0
    for name, fn in sorted(globals().items()):
        if not name.startswith("test_") or not callable(fn):
            continue
        if inspect.signature(fn).parameters:
            print("SKIP %s (требует pytest-фикстуры)" % name)
            continue
        try:
            fn()
            print("OK  %s" % name)
        except Exception as exc:  # noqa: BLE001
            fails += 1
            print("FAIL %s: %s" % (name, exc))
    after = _sha256(DB_PATH) if DB_PATH.is_file() else None
    _ok(before == after == DB_SHA256,
        "sha256 knowledge/ed.db до/после прогона: %s / %s" % (before, after))
    print("Итого проверок: %d, провалено: %d" % (CHECKS, fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
