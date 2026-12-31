"""app/engineering_lookup.py — загрузчик-справочник инженерных модификаций
(вердикт 07-engineering-consensus §4, ветвь A «СПРАВОЧНИК», БЕЗ пересчёта фита).

Единственный источник значений — локальный датасет
`data/engineering/engineering_modifications.json` (схема §3 вердикта 07;
лицензионная схема (a): personal_use_only, IP Frontier Developments,
красная линия GAPS ED-6 / ED-32 — справочник НЕ включается в публичный dist,
ignore-паттерн `engineering` в tools/build/make_dist.py).

ЖЁСТКИЕ ОГРАНИЧЕНИЯ МОДУЛЯ (вердикт 07 §8, P2 OI-6 п.6(ii)):
  - БЕЗ импорта fit_engine / jump_range — справочник не влияет на расчёт фита;
  - БЕЗ сети и подпроцессов — только чтение локальных файлов (датасет, ed.db
    mode=ro, module_ru.json через app.i18n);
  - БЕЗ Qt — модуль импортируется и тестируется independently (test
    test_engineering_loader_offline.py).

Join категорийный (§4.2, ЕДИНСТВЕННЫЙ разрешённый): blueprint modulename →
нормализация (lower + алиасы) → ed.db modules.name (case-insensitive) →
любой symbol этого типа → lower(symbol) → module_ru.json → RU-имя через
app.i18n.module_name_ru (fallback EN). Прямой строковый join fdname↔symbol
ЗАПРЕЩЁН (три схемы имён взаимонепригодимы, замер P4 2026-12-29).

Значения — сырые пары границ из датасета БЕЗ конвертации; порядок границ НЕ
(min, max) — 155 инверсий из 81 blueprint — норма (§3.1, замер P5).

Отсутствующий/битый датасет — корректный fallback без исключения наружу
(прецедент мягкого чтения app/i18n.py:111): load_dataset() -> None,
dataset_status() сообщает причину, build_rows(None) -> [].
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from pathlib import Path

from app import i18n
from app.paths import project_root

log = logging.getLogger("app.engineering_lookup")

DATASET_RELPATH = ("data", "engineering", "engineering_modifications.json")

# Пометка обязательна в каждом справочном показе (вердикт 07 §1.1(б), §7 п.4).
QUALITY_ROLL_NOTE = ("Итоговая сборка зависит от quality-ролла и не включена "
                     "в расчёт фита.")
# Семантика диапазонов — дословно из вердикта 07 §3.1 (P1 OI-3 + P5 OI-3 п.3).
SEMANTICS_NOTE = ("Значения — сырые [min, max] из coriolis-data (доли; mass — "
                  "смешанные единицы: доли или тонны по разным модификациям; "
                  "знаки — конвенция источника; порядок границ НЕ min/max — "
                  "155 инверсий из 81 blueprint, замер P5 2026-12-29).")

# Алисы категорий coriolis -> канон ed.db (нижний регистр). КАНОНИЧЕСКОЕ
# место словаря — заголовок датасета (meta.module_aliases, §4.2 вердикта);
# этот fallback — минимальный набор по ЗАМЕРУ SQL knowledge/ed.db (read-only,
# 2026-12-29), чтобы join работал и без поля в meta датасета.
_FALLBACK_ALIASES = {
    "afmu": "auto field-maintenance unit",
    # «mainentance» — опечатка ИСТОЧНИКА coriolis (§3.1: в данных НЕ правим);
    # канон ed.db — 'Auto Field-Maintenance Unit'.
    "auto field mainentance unit": "auto field-maintenance unit",
    "dss": "detailed surface scanner",
    "distributor": "power distributor",
    "ecm": "electronic countermeasure",
    "electronic counter measures": "electronic countermeasure",
    "engines": "thrusters",
    "fsd": "frame shift drive",
    "fsdi": "frame shift drive interdictor",
    "hrp": "hull reinforcement package",
    "kws": "kill warrant scanner",
    "scb": "shield cell bank",
    "shields": "shield generator",
    "wake scanner": "frame shift wake scanner",
}

# RU-пояснения ключей characteristics (проектные, НЕ официальный перевод;
# для непроверенных ключей — EN-имя как есть, без выдуманных трактовок).
_FEATURE_RU = {
    "ammo": "боезапас",
    "boot": "время запуска",
    "cargo": "грузоподъёмность",
    "clip": "размер магазина",
    "damage": "урон",
    "explres": "взрывоустойчивость",
    "hullboost": "усиление корпуса",
    "hullreinforcement": "усиление корпуса",
    "integrity": "целостность",
    "kinres": "кинетическая устойчивость",
    "mass": "масса",
    "optmass": "оптимальная масса",
    "pgen": "выработка энергии",
    "power": "энергопотребление",
    "proberadius": "радиус зонда",
    "range": "дальность",
    "reload": "перезарядка",
    "rof": "скорострельность",
    "scantime": "время сканирования",
    "shieldboost": "усиление щита",
    "shieldreinforcement": "усиление щита",
    "shotspeed": "скорость снаряда",
    "thermload": "тепловыделение",
    "thermres": "тепловая устойчивость",
}

# RU-пояснения для конкретных blueprint — ТОЛЬКО факты из
# knowledge/engineers.md (§5.1, §5.3; источники вики с датами там же).
_WIKI_GISTS = {
    "FSD_LongRange": ("по данным вики: +60% и более "
                      "дальности прыжка; G5 — оптимальная масса +45–55%."),
    "Weapon_Overcharged": ("по данным вики: до +70% "
                           "урона."),
    "Weapon_HighCapacity": ("по данным вики: +50–100% "
                            "боезапаса."),
    "ShieldGenerator_Reinforced": ("по данным вики: щит "
                                   "+30%; расхождение источников — см. "
                                   "«Заметку»."),
    "Armour_HeavyDuty": ("по данным вики: броня +30%."),
    "Engine_Dirty": ("по данным вики: скорость +40%."),
}

# Спец-случай §4.2 вердикта: «Armour» (брони корпуса живут в таблице
# ship_bulkheads, RU-имён в module_ru.json нет).
_ARMOUR_NAMES = {"bulkheads", "armour"}
_ARMOUR_NOTE = "усиления корпуса, см. комбо «Тип брони корпуса»"

# Пользовательские заметки — белый список «blueprint fdname -> короткая
# заметка» (вердикт 05, UX-A7). ЕДИНЫЙ источник для обоих модулей
# (engineering_calc использует user_note_for). Сырой issue из
# meta.known_discrepancies — служебный: остаётся только в датасете и в
# тестах интенсивности, пользователю НЕ показывается; blueprint'ы вне
# белого списка заметок не имеют вовсе (колонка «Заметка» -> «—»).
# Формулировка Weapon_Overcharged — дословно из шага C (UX-5): две разные
# модификации с именем «Overcharged» (Multi-cannon со штрафом Clip Size и
# общий вариант) — сохранены обе, это не баг.
_USER_NOTES = {
    "Weapon_Overcharged": (
        "Обратите внимание: в справочнике две разные модификации с именем "
        "«Overcharged» для оружия (с ограничением магазина у Multi-cannon "
        "и общий вариант) — сохранены обе."),
}


def user_note_for(fdname: str) -> str:
    """Короткая заметка для пользователя по blueprint (белый список, UX-A7).
    Вне белого списка -> "" (заметки нет вовсе)."""
    return _USER_NOTES.get(str(fdname or "").strip(), "")


def dataset_path() -> Path:
    return project_root().joinpath(*DATASET_RELPATH)


def _compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _fmt_num(v) -> str:
    """Формат ЧИСЛА в пределах исходного значения (§3.1: показ — форматирование
    внутри исходных чисел, конвертации долей в проценты НЕ делаем)."""
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)):
        return "%g" % v
    return str(v)


def dataset_status(path: str | Path | None = None) -> tuple[bool, str]:
    """(ok, reason) — честная диагностика датасета БЕЗ исключений.

    reason ∈ ("", "file_missing", "invalid_json", "not_a_dict",
    "wrong_structure"). Пустой справочник при отсутствии файла — это НЕ
    «норма»: вызывающий код обязан показать fallback-сообщение (§4.4)."""
    p = Path(path) if path is not None else dataset_path()
    try:
        raw = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False, "file_missing"
    except (OSError, UnicodeDecodeError):
        return False, "invalid_json"
    try:
        data = json.loads(raw)
    except ValueError:
        return False, "invalid_json"
    if not isinstance(data, dict):
        return False, "not_a_dict"
    if not isinstance(data.get("blueprints"), list):
        return False, "wrong_structure"
    return True, ""


def load_dataset(path: str | Path | None = None) -> dict | None:
    """Чтение датасета; при отсутствии/битом файле/неверной структуре — None
    (исключение НЕ пробрасываем — §4.4 вердикта; причина — dataset_status)."""
    ok, _reason = dataset_status(path)
    if not ok:
        return None
    p = Path(path) if path is not None else dataset_path()
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _load_db_index(db_path: str | Path | None = None):
    """(by_name, by_compact): lower(name)/compact(name) -> (канон, symbol).
    knowledge/ed.db строго mode=ro + close (правило сессии); при отсутствии/
    битой БД — пустые индексы (join честно деградирует до EN-категорий)."""
    p = Path(db_path) if db_path is not None else \
        project_root() / "knowledge" / "ed.db"
    by_name: dict[str, tuple[str, str]] = {}
    by_compact: dict[str, tuple[str, str]] = {}
    try:
        con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            rows = con.execute(
                "SELECT name, symbol FROM modules "
                "WHERE name IS NOT NULL AND symbol IS NOT NULL "
                "ORDER BY symbol").fetchall()
        finally:
            con.close()
    except (OSError, sqlite3.Error, ValueError):
        return by_name, by_compact
    for nm, sym in rows:
        nm = str(nm or "").strip()
        sym = str(sym or "").strip()
        if not nm or not sym:
            continue
        by_name.setdefault(nm.lower(), (nm, sym))
        c = _compact(nm)
        if c:
            by_compact.setdefault(c, (nm, sym))
    return by_name, by_compact


def _merged_aliases(meta: dict) -> dict:
    """Алисы из заголовка датасета (meta.module_aliases: dict или список пар)
    ПОВЕРХ fallback-словаря (§4.2: каноническое место — датасет)."""
    aliases = dict(_FALLBACK_ALIASES)
    raw = (meta or {}).get("module_aliases")
    try:
        if isinstance(raw, dict):
            for k, v in raw.items():
                if isinstance(k, str) and isinstance(v, str) and k and v:
                    aliases[k.strip().lower()] = v.strip().lower()
        elif isinstance(raw, list):
            for pair in raw:
                if isinstance(pair, (list, tuple)) and len(pair) == 2 \
                        and isinstance(pair[0], str) \
                        and isinstance(pair[1], str):
                    if pair[0].strip() and pair[1].strip():
                        aliases[pair[0].strip().lower()] = \
                            pair[1].strip().lower()
    except Exception:  # noqa: BLE001 — битый блок алиас не роняет загрузчик
        pass
    return aliases


def _match_category(names, by_name, by_compact, aliases):
    """Категорийный join (§4.2): первый element module_names, совпавший с
    ed.db modules.name (lower/compact, через алиасы). -> (канон, symbol)|None."""
    for raw in names or []:
        s = str(raw or "").strip()
        if not s:
            continue
        for cand in (s, aliases.get(s.lower(), "")):
            if not cand:
                continue
            hit = by_name.get(cand.lower()) or by_compact.get(_compact(cand))
            if hit:
                return hit
    return None


def _grade_sort_key(k):
    try:
        return (0, int(k))
    except (TypeError, ValueError):
        return (1, str(k))


def _pairs_text(features: dict) -> str:
    """Сырые пары borders дословно (§3.1): 'feat: [a, b]; feat2: [c, d]'."""
    parts = []
    for feat, pair in (features or {}).items():
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            parts.append("%s: [%s, %s]" % (feat, _fmt_num(pair[0]),
                                           _fmt_num(pair[1])))
        else:
            parts.append("%s: %s" % (feat, pair))
    return "; ".join(parts)


def build_rows(dataset, db_path: str | Path | None = None) -> list[dict]:
    """Справочные строки (категория модуля, blueprint, grade) — §4.1 вердикта.
    dataset=None/битый -> [] (исключение не бросаем; причину сообщает
    dataset_status). Значения — сырые пары БЕЗ конвертации и БЕЗ сортировки
    границ (155 инверсий — норма, §3.1)."""
    if not isinstance(dataset, dict):
        return []
    blueprints = dataset.get("blueprints")
    if not isinstance(blueprints, list):
        return []
    meta = dataset.get("meta") if isinstance(dataset.get("meta"), dict) else {}
    aliases = _merged_aliases(meta)
    by_name, by_compact = _load_db_index(db_path)
    rows: list[dict] = []
    for bp in blueprints:
        if not isinstance(bp, dict):
            continue
        fdname = str(bp.get("fdname") or "").strip()
        bp_name = str(bp.get("name") or "").strip()
        names = bp.get("module_names")
        if not isinstance(names, list):
            names = []
        grades = bp.get("grades") if isinstance(bp.get("grades"), dict) else {}
        hit = _match_category(names, by_name, by_compact, aliases)
        norm_names = {_compact(str(n or "")) for n in names}
        armour_special = hit is None and bool(norm_names & _ARMOUR_NAMES)
        if hit:
            cat_en, symbol = hit
        else:
            symbol = ""
            cat_en = next((str(n).strip() for n in names if str(n or "").strip()),
                          fdname or "?")
        if armour_special:
            name_ru = "—"
        elif symbol:
            name_ru = i18n.module_name_ru(symbol) or cat_en
        else:
            name_ru = cat_en
        # Ключи characteristics — в порядке первого появления (детерминизм).
        feat_keys: list[str] = []
        for gk in sorted(grades, key=_grade_sort_key):
            gd = grades[gk] if isinstance(grades[gk], dict) else {}
            for feat in (gd.get("features") or {}):
                if feat not in feat_keys:
                    feat_keys.append(feat)
        gist_parts = ["Модификация «%s» для типа модуля «%s»."
                      % (bp_name or fdname or "?", cat_en)]
        if feat_keys:
            keys_ru = ", ".join(
                "%s (%s)" % (k, _FEATURE_RU[k]) if k in _FEATURE_RU else k
                for k in feat_keys)
            gist_parts.append("Затронутые характеристики: %s." % keys_ru)
        wiki = _WIKI_GISTS.get(fdname)
        if wiki:
            gist_parts.append(wiki)
        gist_parts.append(QUALITY_ROLL_NOTE)
        gist_ru = " ".join(gist_parts)
        note_parts = []
        bp_notes = bp.get("notes")
        if isinstance(bp_notes, str) and bp_notes.strip():
            note_parts.append(bp_notes.strip())
        user_note = user_note_for(fdname)
        if user_note:
            note_parts.append(user_note)
        if armour_special:
            note_parts.append(_ARMOUR_NOTE)
        note = " ".join(note_parts)
        sorted_grades = sorted(grades, key=_grade_sort_key)
        values_full_parts = []
        for gk in sorted_grades:
            gd = grades[gk] if isinstance(grades[gk], dict) else {}
            features = gd.get("features") if isinstance(gd.get("features"),
                                                      dict) else {}
            txt = _pairs_text(features)
            if txt:
                values_full_parts.append("G%s: %s" % (gk, txt))
        values_full = "\n".join(values_full_parts)
        for gk in sorted_grades:
            gd = grades[gk] if isinstance(grades[gk], dict) else {}
            features = gd.get("features") if isinstance(gd.get("features"),
                                                      dict) else {}
            txt = _pairs_text(features)
            rows.append({
                "fdname": fdname,
                "effect_name": bp_name,
                "category_en": cat_en,
                "name_ru": name_ru,
                "symbol": symbol,
                "grade": gk,
                "gist_ru": gist_ru,
                "values": txt,
                "values_full": values_full,
                "note": note,
            })
    return rows


def categories_from_rows(rows: list[dict]) -> list[str]:
    """Нормализованные категории для комбо «Группа модулей:» (§4.1)."""
    seen = []
    for r in rows:
        c = r.get("category_en")
        if c and c not in seen:
            seen.append(c)
    return sorted(seen)