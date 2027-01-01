"""Тесты app/material_catalog.py (заказ W1-J3, DOD п.1): пары symbol↔name по реальному
data/fdevids/material.csv, нормализация токенов журнала, extra-материалы Thargoid и
сценарий «CSV отсутствует» без traceback.

Самостоятельный скрипт (как app/tests/test_fit_cost.py): FAILURES-счётчик, sys.exit
в __main__. Изоляция: ED_TRADER_USER_DATA и ED_JOURNAL_DIR — временные папки,
выставляются ДО импортов app. Запуск: из корня
`python _scratch/night-fit-tools/run_target_tests.py app/tests/test_material_catalog.py`
или `python app/tests/test_material_catalog.py`."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_tmpdir = tempfile.TemporaryDirectory(prefix="ed_w1j3_mc_")
os.environ["ED_TRADER_USER_DATA"] = _tmpdir.name
os.environ["ED_JOURNAL_DIR"] = str(Path(_tmpdir.name) / "empty_journal")

if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app import material_catalog  # noqa: E402

FAILURES: list[str] = []


def test_csv_available():
    """Файл скачан в Фазе 0 — реестр обязан быть доступен (DOD п.1)."""
    assert material_catalog.DEFAULT_CSV_PATH.is_file(), (
        f"нет {material_catalog.DEFAULT_CSV_PATH} (Фаза 0 не выполнена)")
    assert material_catalog.reload_catalog() is True
    assert material_catalog.is_available() is True


def test_required_symbol_pairs():
    """Обязательные точные пары из DOD п.1 (проверены в CSV заранее)."""
    assert (material_catalog.canonical_name_from_symbol("ShieldDensityReports")
            == "Untypical Shield Scans")
    assert (material_catalog.canonical_name_from_symbol("shielddensityreports")
            == "Untypical Shield Scans")
    assert (material_catalog.canonical_name_from_symbol("BulkScanData")
            == "Anomalous Bulk Scan Data")
    assert (material_catalog.canonical_name_from_symbol("WornShieldEmitters")
            == "Worn Shield Emitters")
    assert material_catalog.canonical_name_from_symbol("UncutFocusCrystals") \
        == "Flawed Focus Crystals"


def test_journal_token_without_separators():
    """Токен журнала без подчёркиваний/в другом регистре (примеры DOD п.1)."""
    assert (material_catalog.canonical_name_from_symbol("archivedemissiondata")
            == "Irregular Emission Data")
    assert material_catalog.canonical_name_from_symbol("bulkscandata") \
        == "Anomalous Bulk Scan Data"


def test_resolve_material_name_by_name():
    """resolve_material_name: символ, имя из components и нормализованный ключ."""
    assert (material_catalog.resolve_material_name("Worn Shield Emitters")
            == "Worn Shield Emitters")
    assert material_catalog.resolve_material_name("WornShieldEmitters") \
        == "Worn Shield Emitters"
    assert material_catalog.resolve_material_name("wornshieldemitters") \
        == "Worn Shield Emitters"
    info = material_catalog.info_by_name("Worn Shield Emitters")
    assert info is not None and info["symbol"] == "WornShieldEmitters"


def test_info_by_name_fields():
    """info_by_name('Proto Radiolic Alloys'): rarity/grade/type/category из DOD."""
    info = material_catalog.info_by_name("Proto Radiolic Alloys")
    assert info is not None
    assert info["rarity"] == 5 and info["grade"] == 5
    assert info["type"] == "Manufactured"
    assert info["category"] == "Alloys"


def test_thargoid_extra_materials():
    """Два материала Thargoid из provenance.extra_material_info (DOD п.1):
    category=None, from_extra_info=True; символы журнала НЕ угадываются."""
    for name, grade in (("Caustic Shard", 2), ("Corrosive Mechanisms", 3)):
        info = material_catalog.info_by_name(name)
        assert info is not None, f"нет extra-материала {name}"
        assert info["grade"] == grade and info["rarity"] == grade
        assert info["type"] == "Manufactured"
        assert info["category"] is None
        assert info.get("from_extra_info") is True
    # токены журнала для Thargoid не подтверждены — resolver ничего не угадывает
    assert material_catalog.canonical_name_from_symbol("causticshard") is None


def test_lookup_indexes():
    by_symbol, by_normalized, by_name = material_catalog.lookup_indexes()
    assert "shielddensityreports" in by_symbol
    assert "bulkscandata" in by_symbol
    assert "worn shield emitters" in by_name
    assert len(by_symbol) == len(by_name) == 137


def test_missing_csv_no_traceback(tmp_csv=_ROOT / "_no_such_material.csv"):
    """CSV отсутствует → None без traceback + is_available()=False (DOD п.1)."""
    try:
        assert material_catalog.reload_catalog(
            csv_path=Path(tmp_csv), synth_path=Path(tmp_csv)) is False
        assert material_catalog.is_available() is False
        assert material_catalog.canonical_name_from_symbol("Iron") is None
        assert material_catalog.resolve_material_name("Iron") is None
        assert material_catalog.info_by_name("Iron") is None
        assert material_catalog.lookup_indexes() == ({}, {}, {})
    finally:
        material_catalog.reload_catalog()  # вернуть боевой кэш


def main() -> int:
    tests = [(k, v) for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for name, t in tests:
        try:
            t()
            print("ok:", name)
        except Exception as exc:  # noqa: BLE001
            FAILURES.append(name)
            print(f"FAIL: {name}: {exc}")
    try:
        _tmpdir.cleanup()
    except OSError:
        pass
    if FAILURES:
        print(f"MATERIAL CATALOG: FAIL — {len(FAILURES)} из {len(tests)}: "
              + ", ".join(FAILURES))
        return 1
    print("MATERIAL CATALOG: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())