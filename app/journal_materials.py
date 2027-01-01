"""Read-only чтение событий `Materials` и `EngineerProgress` из журнала Elite Dangerous.

Источник — последний файл `Journal.2*.log` (боевые `Journal.202*` и канареечные
фикстуры тестов `Journal.2099*`) в папке журнала: параметр `journal_dir`
или `os.environ.get("ED_JOURNAL_DIR")` (как app/journal_tracker.py:32; при отсутствии
переменной — стандартная папка %USERPROFILE%\\Saved Games\\Frontier Developments\\
Elite Dangerous). Файлы открываются ТОЛЬКО на чтение; в журнал ничего не пишется.

ПРАВИЛО ДЛЯ СОБЫТИЯ `Materials` (сверено по официальному описанию перед реализацией):
событие `Materials` — ПОЛНЫЙ СНИМОК содержимого всех категорий на момент записи.
Источник: официальный Player Journal Manual v18 (Frontier), раздел 3.5 «Materials»:
«When written: at startup, when loading from main menu into game. Parameters: Raw:
array of raw materials (each with name and count)» —
http://hosting.zaonce.net/community/journal/v18/Journal_Manual_v18.pdf
(зеркало с текстом разделов: https://edcodex.info/?m=doc). Принятое правило:
берётся ПОСЛЕДНЕЕ событие `Materials`; каждый присутствующий массив `Raw` /
`Manufactured` / `Encoded` полностью задаёт содержимое этой категории (явный `[]`
означает 0 записей категории; ключ проверяется через `if cat in ev`, отсутствующий
ключ — предупреждение в `warnings`). Для каждой позиции возвращаются счётчики
`raw_count_entries` / `manufactured_count_entries` / `encoded_count_entries` и
`timestamp` снимка.

`EngineerProgress`: берётся ПОСЛЕДНЕЕ событие и его массив `Engineers`
(`Engineer`/`EngineerID`/`Progress`). Числовой грейД репутации в событии отсутствует —
возвращается только строка `Progress` ('Known'/'Invited'/…); поле `grade` всегда None
и НЕ выдумывается. При отсутствии события `engineers=None` и
`has_engineer_progress=False` (флаг разделяет «данных нет» и «инженеров нет»:
флаг False = событие не найдено, engineers=[...] = событие есть, список пуст).

Чтение построчное: строки с `"event"` фильтруются подстрочной проверкой на
`Materials`/`EngineerProgress`, JSON разбирается только у кандидатов в try/except —
битая недописанная последняя строка журнала не роняет парсер.
"""
from __future__ import annotations

import glob
import json
import os
from pathlib import Path

from app import material_catalog

_CATEGORIES = ("Raw", "Manufactured", "Encoded")
_INTERESTING = ('"Materials"', '"EngineerProgress"')


def default_journal_dir() -> Path | None:
    env = os.environ.get("ED_JOURNAL_DIR")
    if env:
        return Path(env).expanduser()
    profile = os.environ.get("USERPROFILE")
    if not profile:
        return None
    return (Path(profile) / "Saved Games" / "Frontier Developments"
            / "Elite Dangerous")


def newest_journal_path(journal_dir=None) -> Path | None:
    """Последний по mtime журнал `Journal.2*.log` в папке журнала (или None).
    Префикс `Journal.2` покрывает боевые имена `Journal.2026.../Journal.2027...`
    и канареечный фикстур-файл тестов `Journal.20990101.000000.log`."""
    d = Path(journal_dir) if journal_dir is not None else default_journal_dir()
    if d is None or not d.is_dir():
        return None
    files = glob.glob(str(d / "Journal.2*.log"))
    if not files:
        return None
    try:
        best = max(files, key=lambda f: (os.path.getmtime(f), os.path.basename(f)))
    except OSError:
        return None
    return Path(best)


def _iter_event_lines(path: Path):
    """Построчно отдаёт распарсенные JSON-кандидаты на Materials/EngineerProgress.
    Битые строки (в т.ч. недописанная последняя) молча пропускаются."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"event"' not in line:
                    continue
                if not any(marker in line for marker in _INTERESTING):
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict):
                    yield ev
    except OSError:
        return


def read_journal_snapshot(journal_dir=None) -> dict:
    """Снимок Materials + последнее событие EngineerProgress из последнего журнала.

    Возвращает: available, unavailable_reason, source_file_name, timestamp,
    counts_by_canonical_name (None при available=False — НЕ нули!), localized_labels,
    by_category, unmatched, warnings, raw/manufactured/encoded_count_entries,
    has_engineer_progress, engineers.
    """
    result = {
        "available": False,
        "unavailable_reason": None,
        "source_file_name": None,
        "timestamp": None,
        "counts_by_canonical_name": None,
        "localized_labels": {},
        "by_category": {cat: [] for cat in _CATEGORIES},
        "unmatched": [],
        "warnings": [],
        "raw_count_entries": 0,
        "manufactured_count_entries": 0,
        "encoded_count_entries": 0,
        "has_engineer_progress": False,
        "engineers": None,
    }

    path = newest_journal_path(journal_dir)
    if path is None:
        result["unavailable_reason"] = (
            "журнал не найден в указанной папке (Journal.2*.log)")
        return result
    result["source_file_name"] = path.name

    last_materials = None
    last_engineer = None
    for ev in _iter_event_lines(path):
        name = ev.get("event")
        if name == "Materials":
            last_materials = ev
        elif name == "EngineerProgress":
            last_engineer = ev

    if last_materials is not None:
        result["timestamp"] = last_materials.get("timestamp")
        counts: dict[str, int] = {}
        localized: dict[str, str] = {}
        by_category = {cat: [] for cat in _CATEGORIES}
        unmatched: list[dict] = []
        entry_counts = {"Raw": 0, "Manufactured": 0, "Encoded": 0}
        for cat in _CATEGORIES:
            if cat not in last_materials:
                result["warnings"].append(
                    f"в событии Materials отсутствует категория {cat} — "
                    "содержимое категории по снимку неизвестно")
                continue
            items = last_materials.get(cat) or []
            entry_counts[cat] = len(items)
            for item in items:
                if not isinstance(item, dict):
                    continue
                token = item.get("Name")
                count = item.get("Count")
                if not isinstance(token, str):
                    continue
                count = count if isinstance(count, int) else 0
                canonical = material_catalog.resolve_material_name(token)
                if canonical is None:
                    unmatched.append({
                        "name": token,
                        "name_localised": item.get("Name_Localised"),
                        "count": count,
                        "category": cat,
                    })
                    continue
                counts[canonical] = count
                localised = item.get("Name_Localised")
                if isinstance(localised, str):
                    localized[canonical] = localised
                by_category[cat].append(canonical)
        if unmatched:
            result["warnings"].append(
                f"{len(unmatched)} позиций снимка Materials не сопоставлены с "
                "реестром материалов — проверьте вручную (см. unmatched)")
        result["counts_by_canonical_name"] = counts
        result["localized_labels"] = localized
        result["by_category"] = by_category
        result["unmatched"] = unmatched
        result["raw_count_entries"] = entry_counts["Raw"]
        result["manufactured_count_entries"] = entry_counts["Manufactured"]
        result["encoded_count_entries"] = entry_counts["Encoded"]
        result["available"] = True
    else:
        result["unavailable_reason"] = (
            "события Materials в доступном журнале не найдены")

    if last_engineer is not None:
        engineers = []
        for item in last_engineer.get("Engineers") or []:
            if not isinstance(item, dict):
                continue
            engineers.append({
                "name": item.get("Engineer"),
                "engineer_id": item.get("EngineerID"),
                "progress": item.get("Progress"),
                "timestamp": last_engineer.get("timestamp"),
                "grade": None,
            })
        result["has_engineer_progress"] = True
        result["engineers"] = engineers

    return result


def compute_material_shortage(needed: dict, snapshot: dict) -> dict:
    """Проверка дефицита: `needed` — канонические английские имена → сколько нужно
    (ключи components/рецептов), `snapshot` — результат read_journal_snapshot.

    Возвращает dict со статусами 'ok' / 'shortage' / 'unknown':
    - unavailable/отсутствующий снимок → 'unknown', have=None, missing=None
      (НЕ «не хватает всего»);
    - непустой `unmatched` в снимке → 'unknown': часть нужного материала может лежать
      под нераспознанным токеном, ложный дефицит запрещён;
    - иначе 'ok' (хватает) или 'shortage' с missing={имя: сколько_не_хватает}.
    """
    if not isinstance(snapshot, dict):
        return {"status": "unknown", "missing": None, "have": None,
                "timestamp": None,
                "label_ru": "неизвестно — снимок Materials недоступен"}
    result: dict = {
        "status": "unknown",
        "missing": None,
        "have": None,
        "timestamp": snapshot.get("timestamp"),
        "label_ru": "неизвестно — снимок Materials недоступен",
    }
    counts = snapshot.get("counts_by_canonical_name")
    if not snapshot.get("available") or counts is None:
        return result

    have = {}
    for name, need in (needed or {}).items():
        have[name] = counts.get(name, 0)

    unmatched = snapshot.get("unmatched") or []
    if unmatched:
        result["status"] = "unknown"
        result["missing"] = None
        result["unmatched_count"] = len(unmatched)
        result["label_ru"] = (
            f"неизвестно — в снимке журнала есть {len(unmatched)} позиций, "
            "не сопоставленных с реестром материалов — часть нужного материала "
            "может лежать именно там, проверьте вручную")
        return result

    missing = {}
    for name, need in (needed or {}).items():
        if have[name] < need:
            missing[name] = need - have[name]
    result["have"] = have
    result["missing"] = missing if missing else None
    if missing:
        result["status"] = "shortage"
        details = ", ".join(f"{n} — не хватает {c} шт." for n, c in missing.items())
        result["label_ru"] = f"не хватает: {details}"
    else:
        result["status"] = "ok"
        result["label_ru"] = "хватает"
    return result