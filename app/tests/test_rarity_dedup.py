"""Тест дедупа меток редкости (F-EQ-2, app/equipment_engine.py:rarity_marks_by_symbol).

Фикстура — временная копия схемы ed.db (ships/modules/fdev_outfitting) в tmp:
символ с ДВУМЯ строками modules и двумя одинаковыми entitlement — метки должны
прийти БЕЗ дублей, с сохранением порядка вставки. Реальный knowledge/ed.db и
data/sync_state.json НЕ трогаются.
"""
from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _make_db(path: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE ships (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE modules (id INTEGER PRIMARY KEY, symbol TEXT, extra_json TEXT);
        CREATE TABLE fdev_outfitting (id INTEGER PRIMARY KEY, symbol TEXT, entitlement TEXT);
        INSERT INTO ships VALUES (1, 'Keelback');
        -- ДВЕ строки modules на один symbol: powerplay встречается дважды
        INSERT INTO modules VALUES (1, 'Test_Module', '{"powerplay": true}');
        INSERT INTO modules VALUES (2, 'Test_Module', '{"powerplay": true, "ship": "1"}');
        INSERT INTO modules VALUES (3, 'Test_Module', '{"preEngineered": true}');
        -- два одинаковых entitlement на тот же symbol
        INSERT INTO fdev_outfitting VALUES (1, 'Test_Module', 'ELITE_SPECIFIC_V_POWER_1');
        INSERT INTO fdev_outfitting VALUES (2, 'Test_Module', 'ELITE_SPECIFIC_V_POWER_1');
        -- символ без дублей — контроль порядка
        INSERT INTO modules VALUES (4, 'Single_Module', '{"ship": "1", "preEngineered": true}');
    """)
    con.commit()
    con.close()


def main() -> int:
    checks = 0

    def ok(cond, msg):
        nonlocal checks
        assert cond, "FAIL: %s" % msg
        checks += 1

    from app import equipment_engine as ee

    with tempfile.TemporaryDirectory() as td:
        dbp = Path(td) / "ed_test.db"
        _make_db(dbp)
        marks = ee.rarity_marks_by_symbol(dbp)

        lst = marks.get("test_module")
        ok(lst is not None, "символ с двумя строками ed.db разобран: %r" % marks)
        ok(len(lst) == len(set(lst)), "метки БЕЗ дублей (F-EQ-2): %r" % lst)
        # порядок вставки сохраняется: powerplay -> только корабль -> преинж -> entitlement
        ok(lst == ["Powerplay", "только корабль: Keelback", "преинженерный/CG",
                   "доступ по entitlement: ELITE_SPECIFIC_V_POWER_1"],
           "порядок меток сохранён, дубли схлопнуты: %r" % lst)

        single = marks.get("single_module")
        ok(single == ["только корабль: Keelback", "преинженерный/CG"],
           "символ без дублей не изменился (контроль): %r" % single)

        # несуществующая БД — пустой словарь (поведение не сломано)
        ok(ee.rarity_marks_by_symbol(Path(td) / "no_such.db") == {},
           "недоступная БД — пустой словарь меток")

    print("OK test_rarity_dedup: %d checks" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())