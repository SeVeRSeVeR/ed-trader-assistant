"""Тесты RU-словаря названий модулей (этап 03, 2026-12-28).

Часть 1 — поведение i18n.module_name_ru на фикстуре во временной папке
(путь словаря подменяется): регистронезависимый матч, None/пустые аргументы,
отсутствующая запись, битый/отсутствующий JSON, force-перезагрузка.
Часть 2 — тест РЕАЛЬНОГО data/fdevids/module_ru.json: count из метаданных ==
фактическое число записей, покрытие сверяется пересчётом из ed.db (read-only),
нет пустых значений / CJK / ключей missing / неразрешённых ссылок, золотые
примеры из первичного источника russian_ru.json матчатся.
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FAILURES = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def test_fixture(tmp: Path):
    from app import i18n

    dict_path = tmp / "module_ru.json"
    orig_path = i18n._module_path
    orig_cache = i18n._MODULE_CACHE
    try:
        i18n._module_path = lambda: dict_path
        i18n._MODULE_CACHE = None

        def write(payload):
            dict_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            i18n._MODULE_CACHE = None

        # отсутствующий файл не роняет
        ok(i18n.module_name_ru("Hpt_PulseLaser_Fixed_Small") is None,
           "отсутствующий JSON: module_name_ru -> None (без исключения)")

        write({"meta": {"count": 2}, "modules": {
            "hpt_pulselaser_fixed_small": "Импульсный лазер",
            "int_shieldgenerator_size3_class2": "Генератор щита",
        }})
        ok(i18n.module_name_ru("Hpt_PulseLaser_Fixed_Small") == "Импульсный лазер"
           and i18n.module_name_ru("hpt_pulselaser_fixed_small") == "Импульсный лазер"
           and i18n.module_name_ru("  HPT_PULSELASER_FIXED_SMALL  ") == "Импульсный лазер",
           "матч регистронезависим и устойчив к пробелам (Hpt_... vs hpt_...)")
        ok(i18n.module_name_ru(None) is None and i18n.module_name_ru("") is None
           and i18n.module_name_ru() is None,
           "None/пустой символ не падает -> None")
        ok(i18n.module_name_ru("Hpt_ТочноНет9000") is None,
           "отсутствующая запись -> None (fallback на EN в UI)")

        # force-перезагрузка видит изменения файла без сброса кэша вручную
        write({"meta": {"count": 1}, "modules": {"hpt_pulselaser_fixed_small": "Новое имя"}})
        ok(i18n.module_name_ru("Hpt_PulseLaser_Fixed_Small") == "Новое имя",
           "force-кэш инвалидируется (_MODULE_CACHE=None после записи фикстуры)")

        # битый JSON не роняет
        dict_path.write_text("{это не json", encoding="utf-8")
        i18n._MODULE_CACHE = None
        ok(i18n.module_name_ru("Hpt_PulseLaser_Fixed_Small") is None,
           "битый JSON -> None, приложение не падает")

        # структура без ключа "modules" / не-строковые значения игнорируются
        write({"meta": {}, "modules": {"Hpt_X_Fixed_Small": "", "Hpt_Y_Fixed_Small": 42,
                                       "Hpt_Z_Fixed_Small": "  Пробелы  "}})
        ok(i18n.module_name_ru("hpt_x_fixed_small") is None
           and i18n.module_name_ru("hpt_y_fixed_small") is None
           and i18n.module_name_ru("hpt_z_fixed_small") == "Пробелы",
           "пустые/нестроковые значения отсеиваются, пробелы вокруг строки срезаются")
    finally:
        i18n._module_path = orig_path
        i18n._MODULE_CACHE = orig_cache


def test_real_dict():
    from app import i18n

    p = ROOT / "data" / "fdevids" / "module_ru.json"
    ok(p.is_file(), "data/fdevids/module_ru.json существует")
    if not p.is_file():
        return
    data = json.loads(p.read_text(encoding="utf-8"))
    meta, mods = data.get("meta") or {}, data.get("modules") or {}
    ok(meta.get("count") == len(mods),
       "meta.count == фактическое число записей (%s)" % meta.get("count"))

    bad_empty = [k for k, v in mods.items() if not isinstance(v, str) or not v.strip()]
    cjk = [k for k, v in mods.items() if isinstance(v, str)
           and re.search(r"[\u4e00-\u9fff\u00ad]", v)]
    missing = [k for k in mods if "_missing_" in k.lower()]
    refs = [k for k, v in mods.items() if isinstance(v, str) and "$" in v]
    ok(not bad_empty and not cjk and not missing and not refs,
       "нет пустых значений, CJK/soft-hyphen, ключей *_missing_* и неразрешённых ссылок $Ключ; "
       "(пустые=%d cjk=%d missing=%d refs=%d)" % (len(bad_empty), len(cjk), len(missing), len(refs)))
    ok(all(k == k.strip().lower() and not k.endswith("_name") for k in mods),
       "все ключи — lower(symbol) без суффикса _name")

    # покрытие: пересчёт из ed.db (read-only) должен сойтись с метаданными
    db = ROOT / "knowledge" / "ed.db"
    con = sqlite3.connect("file:%s?mode=ro" % db.as_posix(), uri=True)
    try:
        rows = con.execute(
            "SELECT DISTINCT lower(symbol), MAX(CASE WHEN cost > 0 THEN 1 ELSE 0 END) "
            "FROM modules GROUP BY lower(symbol)").fetchall()
    finally:
        con.close()
    total = len(rows)
    purch = sum(1 for _, pr in rows if pr)
    mapped = sum(1 for s, _ in rows if s in mods and "_missing_" not in s)
    purch_mapped = sum(1 for s, pr in rows if pr and s in mods and "_missing_" not in s)
    cov = meta.get("coverage") or {}
    ok(cov.get("total_symbols") == total and cov.get("mapped") == mapped
       and cov.get("purchasable") == purch and cov.get("purchasable_mapped") == purch_mapped,
       "coverage из ed.db пересчитан и совпадает с meta: total=%d mapped=%d purch=%d/%d (%.1f%%)"
       % (total, mapped, purch_mapped, purch, 100.0 * purch_mapped / purch if purch else 0.0))
    unmapped = [s for s, _ in rows if s not in mods]
    ok(all("_missing_" in s for s in unmapped),
       "все непокрытые symbol — служебные плейсхолдеры *_missing_* (непокрыто %d из %d)"
       % (len(unmapped), total))

    # золотые примеры — сверены главным чатом с ПЕРВИЧНЫМ russian_ru.json
    gold = {
        "hpt_pulselaser_gimbal_small": "Импульсный лазер",
        "hpt_beamlaser_gimbal_medium": "Пучковый лазер",
        "hpt_mininglaser_turret_small": "Проходочный лазер",
        "int_lifesupport_size6_class4": "Сист. жизнеобеспечения",
        "int_hyperdrive_overcharge_size3_class5": "FSD (ПГР)",
        "int_dronecontrol_fueltransfer_size1_class2": "«Заправщик»",
        "hpt_drunkmissilerack_fixed_medium": "«Гончие»",
        "int_modulereinforcement_size2_class2": "Усилитель для модуля",
        "int_metaalloyhullreinforcement_size5_class1": "Метасплавное усиление корпуса",
        "int_guardianmodulereinforcement_size3_class2": "Усилитель для модуля Стражей",
        "hpt_cannon_fixed_small": "Орудие",
        "hpt_slugshot_fixed_large": "Залп. орудие",
        "hpt_slugshot_fixed_large_range": "«Миротворец»",
        "hpt_pulselaserburst_turret_medium": "Пульсирующий лазер",
        "hpt_mining_abrblstr_turret_small": "Абразивный бластер",
        "int_fsdinterdictor_size1_class1": "Перехватчик FSD",
        "int_hyperdrive_size2_class1": "FSD",
    }
    bad = [(k, mods.get(k), v) for k, v in gold.items() if mods.get(k) != v]
    ok(not bad, "17 золотых примеров symbol->RU совпадают с первичным источником: %s" % (bad or "все"))

    # реальный загрузчик i18n видит словарь
    i18n._MODULE_CACHE = None
    try:
        ok(i18n.module_name_ru("Hpt_PulseLaser_Gimbal_Small") == "Импульсный лазер"
           and i18n.module_name_ru("hpt_mining_abrblstr_turret_small") == "Абразивный бластер",
           "i18n.module_name_ru по реальному файлу (в т.ч. symbol с опечаткой Abrblstr из ed.db)")
    finally:
        i18n._MODULE_CACHE = None


def main():
    with tempfile.TemporaryDirectory(prefix="ed_mod_i18n_") as td:
        test_fixture(Path(td))
    test_real_dict()
    print("RESULT: %s (%d провалов)" % ("OK — все тесты зелёные" if not FAILURES else "FAIL",
                                          len(FAILURES)))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())