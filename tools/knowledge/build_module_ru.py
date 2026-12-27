"""Генератор RU-словаря названий модулей: data/fdevids/module_ru.json.

Источник — russian_ru.json из репозитория Cybertveu/ed-localization-fix
(тег v1.2.1; RU-локализация, извлечённая из файлов локализации клиента игры
Elite Dangerous; лицензия GPL-3.0). Формат источника: словарь ключей вида
``lower(symbol) + '_name'``; значение — либо чистая RU-строка, либо ссылка
``$Ключ;`` на другую запись того же формата (ссылки разрешаются итеративно,
глубина <= 5, с детектором циклов).

Сопоставление с каталогом модулей (knowledge/ed.db, таблица modules, только
чтение): для каждого уникального ``lower(symbol)`` ищется ключ
``lower(symbol) + '_name'`` в источнике. Символы-плейсхолдеры ``*_missing_*``
(EN «Unrecognised X») в словарь НЕ включаются — для них в UI действует
fallback на английское имя.

Структура выхода (описана здесь же как контракт):
    {"meta": {...}, "modules": {"<lower(symbol)>": "<RU-строка>", ...}}
Ключ словаря ``modules`` — нормализованный symbol нижнего регистра БЕЗ
суффикса ``_name`` (уникален: 958 символов в ed.db -> 958 ключей). Значение —
РЕЗОЛВНУНАЯ (итоговая) RU-строка без ссылок; класс/размер/крепление уже
входят в ключ источника, поэтому дублирования суффиксов в UI нет.

Метаданные (source/source_repo/source_tag/tag_sha/license/verified_at/count/
mapping_kind/coverage) пишутся в ``meta``; coverage считается ФАКТИЧЕСКИ из
ed.db (не хардкод). Вывод детерминированный: sort_keys, ensure_ascii=False,
indent=2, trailing newline; в meta нет временных меток (только дата).

Запуск:
    python tools/knowledge/build_module_ru.py --input <путь к russian_ru.json>
    [--db knowledge/ed.db] [--output data/fdevids/module_ru.json]

Stdlib only. ed.db открывается строго mode=ro и не изменяется.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SOURCE_REPO = "Cybertveu/ed-localization-fix"
SOURCE_TAG = "v1.2.1"
TAG_SHA = "9f786319f4003b23d78fcdfadb22294ac9976365"
SOURCE_LICENSE = "GPL-3.0"
SOURCE_DESC = ("RU (сообщество, извлечено из файлов локализации клиента игры; "
               "не официальный перевод Frontier)")
VERIFIED_AT = "2026-12-28"
MAPPING_KIND = "lower(symbol)+'_name' в russian_ru.json; ссылки $Ключ; разрешены итеративно (глубина <= 5)"

_REF_RE = re.compile(r"^\$([^;]+);$")


def _is_missing(symbol: str) -> bool:
    return "_missing_" in symbol.lower()


def load_source(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit("Ожидался JSON-словарь в %s" % path)
    return data


def resolve(src: dict, key: str) -> str | None:
    """Итеративно разрешает $Ключ; -> итоговую RU-строку. None — не найдено/цикл/пусто."""
    cur = key
    seen: set[str] = set()
    for _ in range(6):
        val = src.get(cur)
        if not isinstance(val, str):
            return None
        val = val.strip()
        m = _REF_RE.match(val)
        if not m:
            return val or None
        nxt = m.group(1).strip().lower()
        if not nxt or nxt in seen:
            return None
        seen.add(nxt)
        cur = nxt
    return None


def fetch_symbols(db_path: Path) -> list[tuple[str, bool]]:
    """[(lower(symbol), purchasable)] — уникальные symbol из ed.db (read-only)."""
    con = sqlite3.connect("file:%s?mode=ro" % db_path.as_posix(), uri=True)
    try:
        rows = con.execute(
            "SELECT DISTINCT lower(symbol), MAX(CASE WHEN cost > 0 THEN 1 ELSE 0 END) "
            "FROM modules GROUP BY lower(symbol)").fetchall()
    finally:
        con.close()
    return [(sym.lower(), bool(purch)) for sym, purch in rows]


def main() -> int:
    ap = argparse.ArgumentParser(description="Генерация data/fdevids/module_ru.json из russian_ru.json")
    ap.add_argument("--input", required=True, help="путь к russian_ru.json (источник локализации)")
    ap.add_argument("--db", default=str(ROOT / "knowledge" / "ed.db"), help="путь к ed.db (read-only)")
    ap.add_argument("--output", default=str(ROOT / "data" / "fdevids" / "module_ru.json"),
                    help="путь итогового JSON")
    args = ap.parse_args()

    src_path = Path(args.input)
    if not src_path.is_file():
        print("FAIL: источник не найден: %s" % src_path)
        return 1
    db_path = Path(args.db)
    if not db_path.is_file():
        print("FAIL: ed.db не найден: %s" % db_path)
        return 1

    src = load_source(src_path)
    modules: dict[str, str] = {}
    total = mapped = purch = purch_mapped = 0
    miss_examples: list[str] = []
    for sym, is_purch in sorted(fetch_symbols(db_path)):
        total += 1
        if is_purch:
            purch += 1
        if _is_missing(sym):
            continue
        ru = resolve(src, sym + "_name")
        if ru:
            modules[sym] = ru
            mapped += 1
            if is_purch:
                purch_mapped += 1
        else:
            miss_examples.append(sym)

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "meta": {
            "source": SOURCE_DESC,
            "source_repo": SOURCE_REPO,
            "source_tag": SOURCE_TAG,
            "tag_sha": TAG_SHA,
            "source_path": "extracted/russian_ru.json",
            "license": SOURCE_LICENSE,
            "verified_at": VERIFIED_AT,
            "count": len(modules),
            "mapping_kind": MAPPING_KIND,
            "coverage": {
                "total_symbols": total,
                "mapped": mapped,
                "purchasable": purch,
                "purchasable_mapped": purch_mapped,
            },
        },
        "modules": modules,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                        encoding="utf-8")

    pct = (100.0 * purch_mapped / purch) if purch else 0.0
    print("OK: %s" % out_path.relative_to(ROOT).as_posix())
    print("  записано: %d из %d symbol (%.1f%%)" % (mapped, total, 100.0 * mapped / total if total else 0.0))
    print("  покупные: %d из %d (%.1f%%)" % (purch_mapped, purch, pct))
    if miss_examples:
        print("  не сопоставлено (%d): %s" % (len(miss_examples), ", ".join(miss_examples)))
    return 0


if __name__ == "__main__":
    sys.exit(main())