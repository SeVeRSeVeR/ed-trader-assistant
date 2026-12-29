# -*- coding: utf-8 -*-
"""app/engineering_calc.py — калькулятор «Инженерия-расчёт [ОЦЕНКА]»
(задача N6, вечерний batch 2026-12-29; план _expert_reports/evening-n6-analysis.md
§5.2). ОТДЕЛЬНЫЙ слой поверх базового фита: итоги fit_engine НЕ пересчитываются
и не меняются (вердикт 07 §1.2 binding — базовый фит остаётся стоковым);
калькулятор показывает диапазон «до/после» для ОДНОЙ выбранной модификации,
применённой к ОДНОМУ выбранному модулю фита.

Источники (все локальные; замеры 2026-12-29):
  - data/engineering/engineering_modifications.json — датасет (81 blueprint,
    features — пары [low, high]; IP Frontier Developments, personal_use_only);
  - data/engineering/modifications_taxonomy.json — таксономия применения
    (59 записей type/method; сборщик tools/build/build_engineering_taxonomy.py);
  - knowledge/ed.db (СТРОГО mode=ro) — базы модулей (mass/power/integrity/
    damage/rng/falloff + extra_json), ship_bulkheads, ships.base_armour;
  - формулы применения — coriolis src/app/shipyard/Module.js:240-286 (дамп
    _scratch/night29-07-p2/, master 68c042ca6e); прыжок — вызов функции
    app/jump_range.jump_range_from_fsd/compute_jump_range (формула НЕ копируется,
    решение night-11 D1.4 не затрагивается); броня — app/hull_armor.py.

ОГРАНИЧЕНИЯ МОДУЛЯ: без Qt, без сети, без подпроцессов; ed.db только mode=ro
и закрывается. Quality-ролл: ТОЧЕЧНЫХ значений нет — только диапазон
(EDSY edsy.js:4483-4495; QUALITY_ROLL_NOTE engineering_lookup).

Честные пропуски: фича без базы в каталоге — строка с пометкой, а не выдуманное
число; отсутствующий/битый датасет или таксономия — None + status
(образец мягкого чтения engineering_lookup.dataset_status).
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from app import engineering_lookup, hull_armor, jump_range
from app.paths import project_root

TAXONOMY_RELPATH = ("data", "engineering", "modifications_taxonomy.json")

# Обязательные метки каждого показа (прецедент 1.1.0 — version_info.py:49-56,
# window.py:91-93: «источник формулы/данных + дата сверки + игровая сверка
# не выполнена»; слово «точно» до игровой сверки ЗАПРЕЩЕНО).
ESTIMATE_TAG = "[ОЦЕНКА]"
CALC_SOURCE_LABEL = (
    "Расчёт — оценка по данным справочника EDCD/coriolis-data (снимок "
    "2026-04-24, коммит 0db9234b5b); формулы применения — coriolis "
    "(Module.js:240-286); игровая сверка не выполнена.")
COVERAGE_NOTE = (
    "Покрытие: 81 blueprint coriolis-data; Guardian- и мерц-модификации не "
    "покрыты (область датасета).")
PRICE_NOTE = (
    "CR-стоимость инженерии и grade материалов не рассчитываются — их нет в "
    "источниках (ED-17): показаны каталожная цена и состав материалов.")
ROLL_NOTE = (
    "Quality-ролл случаен внутри [низ, верх] — точечное значение не "
    "показывается, только диапазон.")
# Разрешение противоречия «mass — смешанные единицы» (заголовок датасета) —
# расчётная семантика берётся из таксономии coriolis-data (N6-анализ §2.3).
SEMANTICS_ASSUMPTION = (
    "Семантика фич — по таксономии coriolis-data (type/method применения); "
    "mass — процентная (разрешение противоречия «смешанные единицы» в "
    "заголовке датасета, N6-анализ §2.3).")

# Фичи-сопротивления: масштаб от остатка базы (Module.js:90-94, затем additive).
RESISTANCE_FEATURES = ("kinres", "thermres", "explres", "causres")
# shieldboost/hullboost: композиция (1+base)*(1+mod)-1 (Module.js:267-268).
BOOST_FEATURES = ("shieldboost", "hullboost")

# Колонки ed.db modules -> ключи фич датасета.
COLUMN_FEATURES = {
    "mass": "mass", "power": "power", "integrity": "integrity",
    "damage": "damage", "range": "rng", "falloff": "falloff",
}

# Группа «Weapon» датасета (generic_weapon) -> атакующее оружие каталога.
# ДОПУЩЕНИЕ проекта (замер ed.db category='hardpoint' 2026-12-29): сканеры,
# защита, щит-бустеры и утилиты исключены. Игровая сверка не выполнена.
WEAPON_GRPS = frozenset("""
    abl advmc amr axmc axmce axmr axmre bl c fc ggc gpc gsc mc ml mr mvr
    nl pa pl rfl rg scl sdm sfn tbem tbrfl tbsc tp ul
""".split())

# Алисы имён групп coriolis -> имена модулей каталога (замер ed.db 2026-12-29:
# группа «Expanded Capacity Cargo Rack» ↔ модуль «Cargo Rack», grp cr).
_EXTRA_ALIASES = {"expanded capacity cargo rack": "cargo rack"}

# Порядок групп базовых систем (ключи power_stats.used_core) -> метки UI.
CORE_GRP_LABELS = {
    "pp": "энергоблок", "t": "двигатели", "fsd": "FSD (прыжковый двигатель)",
    "ls": "система жизнеобеспечения", "pd": "распределитель энергии",
    "s": "сенсоры",
}


# ------------------------------------------------------------------ загрузка

def taxonomy_path() -> Path:
    return project_root().joinpath(*TAXONOMY_RELPATH)


def taxonomy_status(path: str | Path | None = None) -> tuple[bool, str]:
    """(ok, reason) — диагностика таксономии БЕЗ исключений (образец
    engineering_lookup.dataset_status). reason ∈ ("", "file_missing",
    "invalid_json", "not_a_dict", "wrong_structure")."""
    p = Path(path) if path is not None else taxonomy_path()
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
    mods = data.get("modifications")
    if not isinstance(mods, dict) or not mods:
        return False, "wrong_structure"
    return True, ""


def load_taxonomy(path: str | Path | None = None) -> dict | None:
    """Таксономия применения: {ключ_фичи: {id,name,type,method,...}} или None
    (исключение НЕ пробрасываем — причину сообщает taxonomy_status)."""
    ok, _reason = taxonomy_status(path)
    if not ok:
        return None
    p = Path(path) if path is not None else taxonomy_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    mods = data.get("modifications")
    return mods if isinstance(mods, dict) else None


def calc_status(dataset: dict | None, taxonomy: dict | None) -> tuple[bool, str]:
    """Готовность калькулятора: reason ∈ ("", "dataset_missing",
    "taxonomy_missing")."""
    if not isinstance(dataset, dict) or not isinstance(dataset.get("blueprints"), list):
        return False, "dataset_missing"
    if not isinstance(taxonomy, dict) or not taxonomy:
        return False, "taxonomy_missing"
    return True, ""


# ------------------------------------------------------------------ формулы

def apply_mod(base, mod, feature: str, entry: dict):
    """Одно значение фичи по семантике таксономии (coriolis Module.js:240-286).

    base — текущее значение модуля (None — базы нет); mod — доля/абсолютное
    значение из grade-записи датасета. Возвращает float или None (честный
    пропуск: базы нет и она обязательна)."""
    if not isinstance(mod, (int, float)) or isinstance(mod, bool):
        return None
    typ = str(entry.get("type") or "")
    method = str(entry.get("method") or "")
    if typ == "percentage":
        if method == "additive":
            if feature in RESISTANCE_FEATURES:
                # Residual-масштаб: new = base + (1-base)*mod (Module.js:90-94).
                if base is None:
                    return None
                return float(base) + (1.0 - float(base)) * float(mod)
            if base is None:
                return float(mod)  # additive без базы стартует с нуля (263-265)
            return float(base) + float(mod)
        if method == "overwrite":
            return float(mod)
        # multiplicative (метод по умолчанию, 275)
        if feature == "rof":
            # Скорострельность — модификатор ИНТЕРВАЛА: mod'=1/(1+mod)-1 (272-273).
            if base is None:
                return None
            return float(base) * (1.0 + (1.0 / (1.0 + float(mod)) - 1.0))
        if feature in BOOST_FEATURES:
            if base is None:
                return None
            return (1.0 + float(base)) * (1.0 + float(mod)) - 1.0
        if base is None:
            return None
        return float(base) * (1.0 + float(mod))
    if typ == "numeric":
        if method == "overwrite":
            # burst/burstrof/fallofffromrange — абсолютные значения (277-280).
            return float(mod)
        if method == "additive":
            return (0.0 if base is None else float(base)) + float(mod)
        if method == "multiplicative":
            if base is None:
                return None
            return float(base) * (1.0 + float(mod))
    return None


def feature_range(base, pair, feature: str, entry: dict):
    """Диапазон [низ, верх] применения: пара датасета — НЕ (min, max), а
    «начало→конец» эффекта (вердикт 07 §3.1); границы применяются независимо,
    порядок границ сохраняется дословно."""
    if not isinstance(pair, (list, tuple)) or len(pair) != 2:
        return None
    lo = apply_mod(base, pair[0], feature, entry)
    hi = apply_mod(base, pair[1], feature, entry)
    if lo is None or hi is None:
        return None
    return (float(lo), float(hi))


# ------------------------------------------------------------------ базы ed.db

def _connect_ro(db_path: str | Path | None):
    p = Path(db_path) if db_path else project_root() / "knowledge" / "ed.db"
    try:
        return sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
    except (OSError, sqlite3.Error, ValueError):
        return None


def db_module_base(symbol, db_path: str | Path | None = None):
    """{'mass','power','integrity','damage','rng','falloff','extra'} по symbol
    (mode=ro; None — строки нет/БД недоступна)."""
    if not symbol:
        return None
    con = _connect_ro(db_path)
    if con is None:
        return None
    try:
        row = con.execute(
            "SELECT mass, power, integrity, damage, rng, falloff, extra_json "
            "FROM modules WHERE lower(symbol) = lower(?) LIMIT 1",
            (str(symbol),)).fetchone()
    except sqlite3.Error:
        row = None
    finally:
        con.close()
    if row is None:
        return None
    try:
        extra = json.loads(row[6]) if row[6] else {}
    except (ValueError, TypeError):
        extra = {}
    out = {}
    for i, key in enumerate(("mass", "power", "integrity", "damage",
                             "rng", "falloff")):
        v = row[i]
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out[key] = float(v)
    out["extra"] = extra if isinstance(extra, dict) else {}
    return out


def db_bulkhead_row(ship_id, bulkhead_id: str,
                    db_path: str | Path | None = None):
    """Строка ship_bulkheads (mass/hullboost/резисты/name) или None."""
    if not ship_id or not bulkhead_id:
        return None
    con = _connect_ro(db_path)
    if con is None:
        return None
    try:
        row = con.execute(
            "SELECT name, mass, hullboost, kinres, thermres, explres, causres "
            "FROM ship_bulkheads WHERE lower(ship_id) = lower(?) "
            "AND lower(id) = lower(?) LIMIT 1",
            (str(ship_id), str(bulkhead_id))).fetchone()
    except sqlite3.Error:
        row = None
    finally:
        con.close()
    if row is None:
        return None
    out = {"name": str(row[0] or "")}
    for i, key in enumerate(("mass", "hullboost", "kinres", "thermres",
                             "explres", "causres")):
        v = row[i + 1]
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out[key] = float(v)
    return out


def apply_db_columns(bases: dict, db_base: dict | None) -> dict:
    """Колонки ed.db modules ПОВЕРХ bases (ед.db — источник расчётных баз;
    каталожная запись содержит те же данные, но может быть уже/полнее)."""
    for feat, col in COLUMN_FEATURES.items():
        v = (db_base or {}).get(col)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            bases[feat] = float(v)
    return bases


def module_feature_bases(module: dict, db_extra: dict | None = None) -> dict:
    """feature -> база (числа): колонки каталога + extra_json (полный — из
    ed.db; каталожный 'extra' — подмножество _EXTRA_KEYS)."""
    bases: dict = {}
    for feat, col in COLUMN_FEATURES.items():
        v = (module or {}).get(col)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            bases[feat] = float(v)
    extra: dict = {}
    if isinstance(db_extra, dict):
        extra.update(db_extra)
    if isinstance((module or {}).get("extra"), dict):
        for k, v in module["extra"].items():
            extra.setdefault(k, v)
    for k, v in extra.items():
        if isinstance(k, str) and isinstance(v, (int, float)) \
                and not isinstance(v, bool):
            bases.setdefault(k, float(v))
    if "cargo" not in bases:
        cv = (module or {}).get("cargo_t")
        if isinstance(cv, (int, float)) and not isinstance(cv, bool):
            bases["cargo"] = float(cv)
    return bases


# ------------------------------------------------------------------ подбор

def _merged_aliases(meta: dict) -> dict:
    aliases = dict(engineering_lookup._FALLBACK_ALIASES)
    aliases.update(_EXTRA_ALIASES)
    for k, v in engineering_lookup._merged_aliases(meta).items():
        aliases.setdefault(k, v)
    return aliases


def _bp_name_keys(bp: dict, aliases: dict) -> set:
    keys = set()
    for raw in (bp or {}).get("module_names") or []:
        s = str(raw or "").strip().lower()
        if not s:
            continue
        keys.add(s)
        keys.add(engineering_lookup._compact(s))
        alias = aliases.get(s)
        if alias:
            keys.add(alias.lower())
            keys.add(engineering_lookup._compact(alias))
    return keys


def blueprint_matches_module(bp: dict, module: dict, aliases: dict) -> bool:
    """Пригодность blueprint к модулю: generic_weapon — по grp оружия; иначе
    совпадение имён групп coriolis с именем модуля каталога (алиасы)."""
    if bp.get("generic_weapon"):
        return str((module or {}).get("grp") or "").strip().lower() in WEAPON_GRPS
    if not (module or {}).get("name"):
        return False
    name = str(module["name"]).strip().lower()
    mkeys = {name, engineering_lookup._compact(name)}
    return bool(mkeys & _bp_name_keys(bp, aliases))


def _discrepancy_notes(meta: dict, fdname: str) -> list:
    """Заметки расхождений точного blueprint (запись '*' — датасетная, в
    калькуляторе не пер-модульная: семантика масс принята по таксономии,
    см. допущение SEMANTICS_ASSUMPTION)."""
    notes = []
    disc = (meta or {}).get("known_discrepancies")
    if isinstance(disc, list):
        for d in disc:
            if isinstance(d, dict) and d.get("blueprint") == fdname \
                    and isinstance(d.get("issue"), str):
                notes.append(d["issue"].strip())
    return notes


def _variant_labels(blueprints: list) -> dict:
    """fdname -> {индекс: « (вариант N/M)»} — дубли fdname (Weapon_Overcharged,
    ED-35) обязаны получить разные метки в комбо (иначе пользователь не отличит
    Multi-cannon-вариант со штрафом Clip от общего)."""
    counts: dict = {}
    for bp in blueprints:
        counts[bp["fdname"]] = counts.get(bp["fdname"], 0) + 1
    seen: dict = {}
    out = {}
    for i, bp in enumerate(blueprints):
        fd = bp["fdname"]
        if counts[fd] > 1:
            seen[fd] = seen.get(fd, 0) + 1
            out[i] = " (вариант %d/%d)" % (seen[fd], counts[fd])
        else:
            out[i] = ""
    return out


def build_selections(dataset: dict | None, taxonomy: dict | None,
                     fit_result: dict | None, bulkhead_sel: dict | None,
                     db_path: str | Path | None = None) -> list:
    """Позиции для комбо «Модуль» + подходящие blueprint'ы на каждую.

    Возвращает список dict: {key, label, kind ('fit'|'core'|'bulkhead'),
    index, module, blueprints: [{fdname, name, uuid, grades, label, notes}]}.
    Пустой фит/пустой каталог — честный список (возможно, пустой)."""
    if not isinstance(dataset, dict) or not isinstance(taxonomy, dict):
        return []
    meta = dataset.get("meta") if isinstance(dataset.get("meta"), dict) else {}
    aliases = _merged_aliases(meta)
    blueprints = []
    for bp in dataset.get("blueprints") or []:
        if not isinstance(bp, dict):
            continue
        fdname = str(bp.get("fdname") or "").strip()
        grades = bp.get("grades") if isinstance(bp.get("grades"), dict) else {}
        if not fdname or not grades:
            continue
        uuid = ""
        for gk in sorted(grades, key=engineering_lookup._grade_sort_key):
            gd = grades[gk]
            if isinstance(gd, dict) and gd.get("uuid"):
                uuid = str(gd["uuid"])
                break
        blueprints.append({
            "fdname": fdname,
            "name": str(bp.get("name") or fdname),
            "uuid": uuid,
            "grades": grades,
            "notes": _discrepancy_notes(meta, fdname),
            "module_names": bp.get("module_names") or [],
            "generic_weapon": bool(bp.get("generic_weapon")),
            "bulkhead_only": "ship_bulkheads" in (bp.get("eddb_groups") or []),
        })
    variants = _variant_labels(blueprints)
    selections = []

    def _add(key, label, kind, index, module, pool):
        matched = []
        for i, bp in enumerate(pool):
            if bp["bulkhead_only"] and kind != "bulkhead":
                continue
            if not bp["bulkhead_only"] and kind == "bulkhead":
                continue
            if bp["bulkhead_only"] or blueprint_matches_module(bp, module, aliases):
                matched.append(i)
        if not matched:
            return
        bps = []
        for i in matched:
            bp = blueprints[i]
            bps.append({"fdname": bp["fdname"], "name": bp["name"],
                        "uuid": bp["uuid"], "grades": bp["grades"],
                        "notes": bp["notes"],
                        "label": "%s — %s%s" % (bp["fdname"], bp["name"],
                                                variants.get(i, ""))})
        selections.append({"key": key, "label": label, "kind": kind,
                           "index": index, "module": module,
                           "blueprints": bps})

    # Позиции фита (установленные модули).
    positions = (fit_result or {}).get("positions") or []
    for i, p in enumerate(positions):
        if not isinstance(p, dict) or not p.get("fitted") or not p.get("module"):
            continue
        module = p["module"]
        _add("pos:%d" % i,
             "%s — %s" % (p.get("label") or "позиция %d" % (i + 1),
                          module.get("name") or "?"),
             "fit", i, module, blueprints)

    # Базовые системы корабля (power_stats.used_core): pp/t/fsd/ls/pd/s.
    ps = (fit_result or {}).get("power_stats") or {}
    used = ps.get("used_core") if isinstance(ps.get("used_core"), dict) else {}
    for grp, rec in used.items():
        if not isinstance(rec, dict) or not rec.get("name"):
            continue
        module = {"name": rec.get("name"), "symbol": rec.get("symbol"),
                  "grp": grp, "category": "standard",
                  "power": rec.get("power")}
        label = "Базовая система: %s" % (CORE_GRP_LABELS.get(grp)
                                          or rec.get("name"))
        _add("core:%s" % grp, label, "core", grp, module, blueprints)

    # Броня корпуса (синтетическая позиция; Armor-* blueprint'ы).
    if isinstance(bulkhead_sel, dict) and bulkhead_sel.get("name"):
        module = {"name": "Bulkheads", "grp": "", "category": "ship"}
        _add("bulkhead", "Броня корпуса: %s" % bulkhead_sel["name"],
             "bulkhead", None, module, blueprints)
    return selections


# ------------------------------------------------------------------ оценка

def evaluate_selection(fit_result: dict | None, bulkhead_sel: dict | None,
                       base_armour, selection: dict | None, bp_index: int,
                       grade: str, dataset: dict | None,
                       taxonomy: dict | None,
                       db_path: str | Path | None = None) -> dict:
    """Диапазоны «до/после» для выбранной модификации (grade) на выбранной
    позиции + агрегаты фита (масса/энергобаланс/прыжок/броня/цена).

    Все возвраты — пары [низ, верх] или None (данных нет); список допущений
    и заметок сопровождает результат. Исключений НАРУЖУ не бросается."""
    result = {"rows": [], "summary": {}, "assumptions": [], "notes": []}
    ok, reason = calc_status(dataset, taxonomy)
    if not ok:
        result["summary"]["unavailable"] = reason
        return result
    if not isinstance(selection, dict):
        result["summary"]["unavailable"] = "no_selection"
        return result
    bps = selection.get("blueprints") or []
    if not (0 <= int(bp_index) < len(bps)):
        result["summary"]["unavailable"] = "no_blueprint"
        return result
    bp = bps[int(bp_index)]
    grades = bp.get("grades") or {}
    grade = str(grade)
    if grade not in grades:
        result["summary"]["unavailable"] = "no_grade"
        return result
    grade_data = grades[grade] if isinstance(grades.get(grade), dict) else {}
    features = grade_data.get("features") if isinstance(
        grade_data.get("features"), dict) else {}
    components = grade_data.get("components") if isinstance(
        grade_data.get("components"), dict) else {}

    fit_result = fit_result if isinstance(fit_result, dict) else {}
    ps = fit_result.get("power_stats") if isinstance(
        fit_result.get("power_stats"), dict) else {}
    kind = selection.get("kind")
    module = selection.get("module") or {}

    # --- база выбранного модуля (ed.db mode=ro + каталожная запись) ---
    symbol = module.get("symbol")
    db_base = db_module_base(symbol, db_path) if kind != "bulkhead" else None
    m_base = None
    p_base = None
    bh_row = None
    if kind == "bulkhead":
        bh_row = db_bulkhead_row(fit_result.get("ship_id"),
                                 (bulkhead_sel or {}).get("id"), db_path)
        m_base = float((bulkhead_sel or {}).get("mass") or 0.0)
        p_base = 0.0  # броня пассивна (питание не потребляет)
        bases = {}
        if isinstance(bh_row, dict):
            bases = {k: float(v) for k, v in bh_row.items()
                     if isinstance(v, (int, float)) and not isinstance(v, bool)}
            if isinstance(bulkhead_sel, dict) and isinstance(
                    bulkhead_sel.get("hullboost"), (int, float)):
                bases["hullboost"] = float(bulkhead_sel["hullboost"])
    else:
        if db_base:
            m_base = db_base.get("mass")
            p_base = db_base.get("power")
        if m_base is None:
            mv = module.get("mass")
            m_base = float(mv) if isinstance(mv, (int, float)) else None
        if p_base is None:
            pv = module.get("power")
            p_base = float(pv) if isinstance(pv, (int, float)) else None
        if kind == "fit":
            positions = fit_result.get("positions") or []
            idx = int(selection.get("index", -1))
            if 0 <= idx < len(positions):
                pm = positions[idx].get("mass")
                if isinstance(pm, (int, float)):
                    m_base = float(pm)
        bases = apply_db_columns(
            module_feature_bases(module, (db_base or {}).get("extra")),
            db_base)

    # --- пер-фичные диапазоны ---
    for feat in features:
        entry = taxonomy.get(feat)
        row = {"feature": feat,
               "feature_ru": engineering_lookup._FEATURE_RU.get(feat, feat),
               "base": bases.get(feat), "low": None, "high": None,
               "method": ("%s/%s" % (entry.get("type"), entry.get("method"))
                          if isinstance(entry, dict) else "—"),
               "note": ""}
        if not isinstance(entry, dict):
            row["note"] = "семантика применения не найдена в таксономии — пропуск"
            result["rows"].append(row)
            continue
        pair = features.get(feat)
        rng = feature_range(bases.get(feat), pair, feat, entry)
        if rng is None:
            why = "нет базы в каталоге" if bases.get(feat) is None else \
                "нечеловеческая пара/значения"
            row["note"] = "%s — пропуск (число не выдумывается)" % why
            result["rows"].append(row)
            continue
        row["low"], row["high"] = rng
        if feat == "rof":
            row["note"] = "инверсия интервала (Module.js:272-273)"
        elif feat in RESISTANCE_FEATURES:
            row["note"] = "масштаб от остатка базы (Module.js:90-94)"
        elif feat in BOOST_FEATURES:
            row["note"] = "композиция (1+база)*(1+mod)-1 (Module.js:267-268)"
        elif str(entry.get("type")) == "numeric":
            row["note"] = "абсолютное значение (numeric)"
        result["rows"].append(row)

    def _row(feat):
        for r in result["rows"]:
            if r["feature"] == feat and r["low"] is not None:
                return r
        return None

    # --- агрегаты фита ---
    summary = result["summary"]
    mass_total = ps.get("mass_total_t")
    mass_total = float(mass_total) if isinstance(mass_total, (int, float)) else None
    summary["mass_total_t"] = mass_total
    if mass_total is not None and m_base is not None:
        mrow = _row("mass")
        if mrow:
            summary["mass_range"] = (round(mass_total - m_base + mrow["low"], 2),
                                     round(mass_total - m_base + mrow["high"], 2))
        else:
            summary["mass_range"] = (mass_total, mass_total)
    # энергобаланс
    balance = ps.get("balance_mw")
    balance = float(balance) if isinstance(balance, (int, float)) else None
    pp_gen = ps.get("pp_gen_mw")
    pp_gen = float(pp_gen) if isinstance(pp_gen, (int, float)) else None
    total_draw = ps.get("total_draw_mw")
    total_draw = float(total_draw) if isinstance(total_draw, (int, float)) else None
    summary["balance_mw"] = balance
    if balance is not None and p_base is not None:
        prow = _row("power")
        pgen_row = _row("pgen")
        # Потребление энергоблока в total_draw базового расчёта НЕ входит
        # (fit_engine: base_draw — без pp); для выбранного PP оно исключается.
        in_draw = not (kind == "core" and selection.get("index") == "pp")
        if in_draw:
            draw_others = (total_draw - p_base) if total_draw is not None \
                else None
        else:
            draw_others = total_draw
        if draw_others is None:
            summary["balance_range"] = None
            result["notes"].append(
                "энергобаланс: нет данных суммарного потребления — диапазон "
                "не строится")
        else:
            # Значения строки — УЖЕ изменённые абсолютные (не дельты).
            p_lo = prow["low"] if prow else p_base
            p_hi = prow["high"] if prow else p_base
            if pp_gen is None:
                summary["balance_range"] = None
                result["notes"].append(
                    "энергобаланс: нет выработки энергоблока — диапазон не "
                    "строится")
            elif pgen_row:
                # pgen меняет ВЫРАБОТКУ: баланс = pgen' - draw; концы
                # диапазона независимо (pgen' и потребление — из строк).
                b_lo = pgen_row["low"] - (draw_others
                                          + (p_hi if in_draw else 0.0))
                b_hi = pgen_row["high"] - (draw_others
                                           + (p_lo if in_draw else 0.0))
                summary["balance_range"] = (round(b_lo, 3), round(b_hi, 3))
            elif in_draw:
                summary["balance_range"] = (
                    round(balance + p_base - p_hi, 3),
                    round(balance + p_base - p_lo, 3))
            else:
                summary["balance_range"] = (balance, balance)
                result["notes"].append(
                    "энергобаланс: потребление энергоблока в базовый расчёт "
                    "потребления не входит — баланс без изменений")
    # прыжок: та же формула app/jump_range с изменённой массой (night-11 D1.4
    # НЕ затрагивается — базовый расчёт прыжка в window не меняется).
    summary["jump_range"] = None
    summary["jump_ly_base"] = None
    jump_ok = False
    try:
        ship_id = str(fit_result.get("ship_id") or "")
        fsd_used = (ps.get("used_core") or {}).get("fsd") or {}
        if ship_id and fsd_used.get("cls") is not None and fsd_used.get("rating") \
                and mass_total is not None and mass_total > 0:
            spec = (int(fsd_used["cls"]), str(fsd_used["rating"]))
            mr = summary.get("mass_range") or (mass_total, mass_total)
            # БАЗА — прыжок при исходной массе фита (как базовый расчёт
            # window); концы диапазона — при массе диапазона «после».
            jr_orig = jump_range.compute_jump_range(
                ship_id, fsd=spec, mass_override_t=float(mass_total))
            summary["jump_ly_base"] = round(jr_orig.jump_range_ly, 2)
            jr_hi = jump_range.compute_jump_range(ship_id, fsd=spec,
                                                  mass_override_t=float(mr[1]))
            jr_lo = jump_range.compute_jump_range(ship_id, fsd=spec,
                                                  mass_override_t=float(mr[0]))
            opt_row = _row("optmass") if kind == "core" and \
                selection.get("index") == "fsd" else None
            if opt_row and isinstance(opt_row.get("base"), (int, float)) \
                    and opt_row["base"] > 0:
                # формула линейна по optmass: jump' = jump * (optmass'/optmass)
                # — допущение зафиксировано в assumptions. row["low"/"high"] —
                # УЖЕ изменённые значения, доля = low/base.
                f_lo = opt_row["low"] / float(opt_row["base"])
                f_hi = opt_row["high"] / float(opt_row["base"])
                summary["jump_range"] = (round(jr_hi.jump_range_ly * f_lo, 2),
                                         round(jr_lo.jump_range_ly * f_hi, 2))
            else:
                summary["jump_range"] = (round(jr_hi.jump_range_ly, 2),
                                         round(jr_lo.jump_range_ly, 2))
            jump_ok = True
    except jump_range.JumpRangeError:
        jump_ok = False
    except Exception:  # noqa: BLE001 — отсутствие данных корабля не роняет расчёт
        jump_ok = False
    if not jump_ok:
        result["notes"].append(
            "прыжок: расчёт недоступен (нет данных корабля/FSD или массы) — "
            "оценка не выводится")
    # броня (только выбранная броня корпуса + Armor-* модификации)
    summary["armor_base"] = None
    summary["armor_range"] = None
    if kind == "bulkhead" and isinstance(bh_row, dict) and \
            isinstance(base_armour, (int, float)):
        hb = float(bh_row.get("hullboost") or
                   (bulkhead_sel or {}).get("hullboost") or 0.0)
        summary["armor_base"] = round(
            hull_armor.bulkhead_armor(float(base_armour), hb), 1)
        hb_row = _row("hullboost")
        if hb_row:
            # apply_mod уже вернул СКОНФЕРИРОВАННОЕ усиление корпуса
            # (композиция (1+база)*(1+mod)-1, Module.js:267-268) — повторная
            # композиция здесь ЗАПРЕЩЕНА (иначе двойной счёт).
            summary["armor_range"] = (
                round(hull_armor.bulkhead_armor(
                    float(base_armour), hb_row["low"]), 1),
                round(hull_armor.bulkhead_armor(
                    float(base_armour), hb_row["high"]), 1))
        elif any(r["feature"] in RESISTANCE_FEATURES and r["low"] is not None
                 for r in result["rows"]):
            result["notes"].append(
                "броня: модификация не меняет усиление корпуса — итоговая "
                "броня без изменений (меняются сопротивления, см. таблицу)")
    # цена/материалы
    cost = fit_result.get("cost_total_cr")
    summary["cost_total_cr"] = int(cost) if isinstance(cost, (int, float)) else None
    summary["materials"] = {str(k): v for k, v in components.items()} \
        if isinstance(components, dict) else {}

    # --- заметки по blueprint ---
    for note in bp.get("notes") or []:
        result["notes"].append(note)
    if bp["fdname"] == "Weapon_Overcharged" and selection.get("kind") == "fit":
        result["notes"].append(
            "Две игровые модификации с общим именем (ED-35): вариант со "
            "штрафом Clip Size — только Multi-cannon; общий вариант — без "
            "штрафа. Проверьте, какая из них применима к вашему оружию.")

    # --- допущения (явные, для каждого показа) ---
    result["assumptions"] = [
        ROLL_NOTE + " " + engineering_lookup.QUALITY_ROLL_NOTE,
        SEMANTICS_ASSUMPTION,
        "Применяется ТОЛЬКО выбранная модификация к выбранной позиции; "
        "остальные позиции фита и базовые системы корабля не меняются.",
        "Масса фита: постоянная часть (корпус, броня, базовые системы, "
        "остальные модули) — без изменений, кроме выбранного модуля.",
        "Энергобаланс: выработка энергоблока и потребление базовых систем — "
        "из базового расчёта фита; модификации других систем в агрегат не "
        "входят.",
        "Прыжок: формула EDCD/coriolis (app/jump_range.py), сухая масса "
        "раскладки без топлива и покупных лимпетов; при изменении оптимальной "
        "массы FSD результат масштабируется линейно.",
        "Броня: формула EDCD/coriolis (app/hull_armor.py, Calculations.js:616); "
        "игровая сверка не выполнена.",
        "Базы значений — локальный каталог модулей; параметр отсутствует — "
        "характеристика честно пропущена (число не выдумывается).",
    ]
    return result