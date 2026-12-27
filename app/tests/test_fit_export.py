"""Тесты app/fit_export.py — текстовые билдеры «Экспорт фита» и «Экспорт плана
закупки» (06B волна 4A, пункт 8).

Изоляция: ED_TRADER_USER_DATA и ED_JOURNAL_DIR — временный каталог (до импорта
app.*); каталог экспорта пишется ТОЛЬКО в tmp; RU-имена читаются из настоящих
data/fdevids/module_ru.json (только чтение, 948 записей) — тест сверяется с
i18n.module_name_ru, а не с хардкодным переводом. Запуск: из корня
`python -m pytest app/tests/test_fit_export.py -q` или `python
app/tests/test_fit_export.py` (run_all.py)."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
_TMP = tempfile.TemporaryDirectory(prefix="ed_fit_export_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "ud")
os.environ["ED_JOURNAL_DIR"] = str(Path(_TMP.name) / "j_empty")
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

from app import fit_export, i18n  # noqa: E402


def _fit_fixture():
    """Синтетический результат fit_engine.build_fit (формат позиций — как в
    fit_engine: label/slot_label/symbol/module/cost/mass)."""
    return {
        "preset_key": "core_mining", "preset_title": "Ядерная добыча",
        "ship_id": "python", "ship_name": "Python",
        "positions": [
            {"key": "bl1", "label": "Бункер 1", "kind": "hardpoint",
             "fitted": True, "slot_label": "HP 1 (разм. 2)", "symbol":
             "Hpt_Mining_AbrBlstr_Fixed_Small", "cls": 1, "rating": "D",
             "cost": 9700, "mass": 2.0, "installed": None, "cost_is_est": False,
             "module": {"name": "Abrasion Blaster", "power": 0.34}},
            {"key": "fsd1", "label": "ФД", "kind": "internal", "fitted": True,
             "slot_label": "Opt 1 (разм. 6)", "symbol": "Hpt_Unknown_Symbol_XYZ",
             "cls": 5, "rating": "E", "cost": 500000, "mass": 20.0,
             "installed": None, "cost_is_est": True,
             "module": {"name": "Unknown Module EN", "power": 1.2}},
        ],
    }


def test_fit_text_has_ru_en_slot_price_mass_power():
    text = fit_export.build_fit_text(_fit_fixture(),
                                     db_path=Path(_TMP.name) / "нет.db")
    # позиция 1: RU-имя из module_ru.json (fallback не сработал) + EN + символ
    ru1 = i18n.module_name_ru("hpt_mining_abrblstr_fixed_small")
    assert ru1, "в module_ru.json должна быть запись для абразивника"
    assert ru1 in text
    assert "Abrasion Blaster" in text
    assert "Hpt_Mining_AbrBlstr_Fixed_Small" in text
    assert "HP 1" in text  # слот
    assert "9 700 CR" in text  # цена
    assert "2 т" in text       # масса
    assert "мощность: 0.34 МВт" in text  # мощность из каталога модуля
    # позиция 2: RU нет в словаре — честный fallback на EN
    assert i18n.module_name_ru("hpt_unknown_symbol_xyz") is None
    assert "Unknown Module EN" in text
    assert "Hpt_Unknown_Symbol_XYZ" in text
    assert "Opt 1" in text
    assert "[ОЦЕНКА]" in text  # cost_is_est помечен
    # каталожная цена корпуса: БД нет — честное сообщение
    assert "не найдена" in text


def test_empty_fit_message():
    msg = fit_export.build_fit_text({"positions": []})
    assert "Фит пуст" in msg
    msg2 = fit_export.build_fit_text(
        {"positions": [{"fitted": False, "label": "x"}]})
    assert "Фит пуст" in msg2


def test_shopping_plan_text_ru_en_and_empty():
    plan = {
        "meta": {"anchor_name": "HIP 97950"},
        "stops": [{
            "station_name": "Hoffman Installation", "system_name": "HIP 97950",
            "stop_cost": 19400,
            "items": [
                {"label": "Бункер 1", "symbol": "Hpt_Mining_AbrBlstr_Fixed_Small",
                 "qty": 2, "unit_price": 9700, "price_kind": "station",
                 "line_cost": 19400},
                {"label": "Странная позиция", "symbol": "Hpt_No_Ru_Yet",
                 "qty": 1, "unit_price": None, "price_kind": "unknown",
                 "line_cost": 0},
            ],
        }],
        "uncovered": [{"label": "Не найдено", "symbol": "Hpt_Missing"}],
        "positions_covered": 3, "positions_total": 4, "total_cost": 19400,
    }
    text = fit_export.build_shopping_plan_text(plan)
    ru1 = i18n.module_name_ru("hpt_mining_abrblstr_fixed_small")
    assert ru1 in text
    assert "Hpt_Mining_AbrBlstr_Fixed_Small" in text  # EN-символ для поиска в игре
    assert "2 шт." in text and "9 700 CR/шт." in text and "19 400 CR" in text
    assert "Hpt_No_Ru_Yet" in text  # fallback EN-символ
    assert "в каталоге не найдена" in text
    assert "НЕ НАЙДЕНО" in text and "Hpt_Missing" in text

    empty = fit_export.build_shopping_plan_text(
        {"stops": [], "uncovered": [], "meta": {}})
    assert "План закупки пуст" in empty


def test_export_text_creates_file_in_tmp():
    content = "Экспорт фита: тест\n• строка\n"
    out_dir = Path(_TMP.name) / "exports"
    path, msg = fit_export.export_text(content, "fit_test", out_dir=out_dir)
    assert path is not None and path.exists()
    assert path.suffix == ".txt"
    assert path.read_text(encoding="utf-8") == content
    assert str(path).startswith(str(out_dir))


def test_export_text_empty_no_file():
    out_dir = Path(_TMP.name) / "exports_empty"
    path, msg = fit_export.export_text("   \n ", "empty", out_dir=out_dir)
    assert path is None
    assert "Нечего экспортировать" in msg
    assert not out_dir.exists() or not any(out_dir.glob("*.txt"))


def test_default_export_dir_follows_user_data_env():
    d = fit_export.default_export_dir()
    assert str(d).startswith(os.environ["ED_TRADER_USER_DATA"])
    assert d.name == "exports"


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("ok:", t.__name__)
    print("FIT EXPORT: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())