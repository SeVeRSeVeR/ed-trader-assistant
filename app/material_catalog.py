"""Реестр материалов Elite Dangerous: мост между токенами журнала и каноническими именами.

Чистый модуль без сети и Qt. Источник истины — скачанный в Фазе 0 файл
`data/fdevids/material.csv` (FDevIDs, колонки id,symbol,rarity,type,category,name;
все поля читаются со `.strip()` — в CSV есть хвостовые пробелы, например
`'Untypical Shield Scans '`). Дополнительно из `data/synthesis/synthesis_recipes.json`
(`provenance.extra_material_info`) подхватываются два материала Thargoid, отсутствующие
в CSV FDevIDs: `Caustic Shard` (grade 2) и `Corrosive Mechanisms` (grade 3) — оба
`category=None` (у Material Trader не обмениваются). Их токены журнала НЕ подтверждены,
поэтому `canonical_name_from_symbol` / `resolve_material_name` для них ничего не угадывают:
неизвестный токен попадёт в `unmatched` читателя журнала, и правило консервативного
дефицита вернёт 'unknown', а не ложный дефицит (проверка токенов — CLIENT_CHECKS.md).

Индексация символов устойчива к регистру и к токенам журнала без разделителей:
строятся две карты — прямая `symbol.strip().lower()` и нормализованная
`re.sub(r"[\\s_\\-]+", "", symbol).lower()` (проверено по всем 137 строкам CSV:
коллизий нормализованного ключа 0; при загрузке уникальность проверяется, и при
коллизии используется только однозначный первичный ключ). Примеры:
`archivedemissiondata` ↔ CSV `ArchivedEmissionData`, `bulkscandata` ↔ `BulkScanData`.

Если CSV отсутствует — функции не падают с traceback, а возвращают `None` для
символов, а `is_available()` даёт `False`, чтобы интерфейс мог честно показать
«реестр материалов отсутствует».
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

from app.paths import project_root

# Frozen-safe корень (app/paths.project_root; паттерн замечания M1 UX-ревью 7.5).
ROOT = project_root()
DEFAULT_CSV_PATH = ROOT / "data" / "fdevids" / "material.csv"
DEFAULT_SYNTH_PATH = ROOT / "data" / "synthesis" / "synthesis_recipes.json"

_NORM_RE = re.compile(r"[\s_\-]+")

_catalog: dict | None = None  # кэш: {"available": bool, ...}, None — ещё не загружен


def _normalize_symbol(symbol: str) -> str:
    """Нормализованный ключ без разделителей и регистра."""
    return _NORM_RE.sub("", symbol).lower()


def _read_csv(csv_path: Path) -> dict:
    """Читает material.csv в индексные структуры. Отсутствующий/битый файл — не ошибка:
    доступный каталог=False, все запросы вернут None."""
    catalog: dict = {
        "available": False,
        "by_symbol": {},       # symbol.strip().lower() -> запись
        "by_normalized": {},   # нормализованный ключ -> запись (только при 0 коллизий)
        "by_name": {},         # name.strip().lower() -> запись
    }
    try:
        with open(csv_path, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
    except OSError:
        return catalog

    by_symbol: dict[str, dict] = {}
    by_name: dict[str, dict] = {}
    norm_candidates: dict[str, list[dict]] = {}
    for row in rows:
        symbol = (row.get("symbol") or "").strip()
        name = (row.get("name") or "").strip()
        if not symbol:
            continue
        rarity_raw = (row.get("rarity") or "").strip()
        try:
            rarity = int(rarity_raw)
        except ValueError:
            rarity = None
        entry = {
            "name": name,
            "symbol": symbol,
            "rarity": rarity,
            "grade": rarity,
            "type": (row.get("type") or "").strip(),
            "category": (row.get("category") or "").strip() or None,
        }
        by_symbol.setdefault(symbol.lower(), entry)
        if name:
            by_name.setdefault(name.lower(), entry)
        norm_candidates.setdefault(_normalize_symbol(symbol), []).append(entry)

    by_normalized: dict[str, dict] = {}
    for entries in norm_candidates.values():
        unique = {e["symbol"].lower(): e for e in entries}
        if len(unique) == 1:
            by_normalized[next(iter(unique))] = entries[0]

    catalog["available"] = True
    catalog["by_symbol"] = by_symbol
    catalog["by_normalized"] = by_normalized
    catalog["by_name"] = by_name
    return catalog


def _read_extra_material_info(synth_path: Path) -> dict:
    """Два материала Thargoid из provenance.extra_material_info справочника синтеза.
    Только справочная информация для info_by_name; токены журнала не выводим."""
    extras: dict[str, dict] = {}
    try:
        with open(synth_path, encoding="utf-8") as fh:
            data = json.load(fh)
        raw_extra = ((data.get("provenance") or {}).get("extra_material_info") or {})
    except (OSError, ValueError):
        return extras
    for name, info in raw_extra.items():
        if not isinstance(info, dict):
            continue
        grade = info.get("grade")
        extras[str(name).strip()] = {
            "name": str(name).strip(),
            "symbol": None,
            "rarity": grade,
            "grade": grade,
            "type": info.get("type"),
            "category": info.get("category"),
            "from_extra_info": True,
        }
    return extras


def _ensure_loaded() -> dict:
    global _catalog
    if _catalog is None:
        _catalog = _read_csv(DEFAULT_CSV_PATH)
        _catalog["extra"] = _read_extra_material_info(DEFAULT_SYNTH_PATH)
    return _catalog


def reload_catalog(csv_path: Path | str | None = None,
                   synth_path: Path | str | None = None) -> bool:
    """Перечитывает кэш (путь по умолчанию — реальные файлы data/). Возвращает
    is_available(). Нужно тестам для сценария «CSV отсутствует»."""
    global _catalog
    cat = _read_csv(Path(csv_path) if csv_path is not None else DEFAULT_CSV_PATH)
    cat["extra"] = (_read_extra_material_info(Path(synth_path))
                    if synth_path is not None else
                    _read_extra_material_info(DEFAULT_SYNTH_PATH))
    _catalog = cat
    return cat["available"]


def is_available() -> bool:
    """True — реестр материалов (CSV) загружен и доступен."""
    return bool(_ensure_loaded().get("available"))


def canonical_name_from_symbol(symbol: str) -> str | None:
    """Токен журнала (Name) → каноническое английское имя из CSV; None если нет."""
    if not symbol:
        return None
    cat = _ensure_loaded()
    if not cat.get("available"):
        return None
    key = symbol.strip().lower()
    entry = cat["by_symbol"].get(key) or cat["by_normalized"].get(_normalize_symbol(key))
    return entry["name"] if entry else None


def resolve_material_name(name_or_symbol: str) -> str | None:
    """Универсальный перевод: сначала symbol.lower() (журнал/символ), затем точное
    совпадение по name.lower() (входы, где уже дано английское имя из components),
    затем нормализованный ключ. None если ничего не сопоставлено."""
    if not name_or_symbol:
        return None
    cat = _ensure_loaded()
    if not cat.get("available"):
        return None
    key = name_or_symbol.strip().lower()
    entry = cat["by_symbol"].get(key)
    if entry:
        return entry["name"]
    entry = cat["by_name"].get(key)
    if entry:
        return entry["name"]
    entry = cat["by_normalized"].get(_normalize_symbol(key))
    return entry["name"] if entry else None


def info_by_name(canonical_name: str) -> dict | None:
    """Справочная запись по каноническому английскому имени (CSV или extra Thargoid):
    name, symbol, rarity/grade, type, category (+from_extra_info=True для Thargoid)."""
    if not canonical_name:
        return None
    cat = _ensure_loaded()
    key = canonical_name.strip().lower()
    if cat.get("available"):
        entry = cat["by_name"].get(key)
        if entry:
            return dict(entry)
    extra = cat.get("extra", {}).get(canonical_name.strip())
    return dict(extra) if extra else None


def lookup_indexes() -> tuple[dict, dict, dict]:
    """Карты индексов для массового перевода списка: (by_symbol_lower,
    by_normalized, by_name_lower). Пустые словари при недоступном каталоге."""
    cat = _ensure_loaded()
    if not cat.get("available"):
        return {}, {}, {}
    return dict(cat["by_symbol"]), dict(cat["by_normalized"]), dict(cat["by_name"])