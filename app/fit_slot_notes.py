"""Краткие сноски инженерии и синтеза для одной позиции модуля фита
(W3-J2, instructions/2027-01-02-fit-tiers/WAVE-3.md §1.2). Чистые функции:
без Qt и без сети; knowledge/ed.db только mode=ro (preEngineered-детали и
ammo по symbol). Пригодность чертежей считается СТРОГО через существующую
engineering_calc.blueprint_matches_module и загрузку данных
engineering_lookup.load_dataset / алиасов engineering_calc._merged_aliases —
собственного парсера чертежей нет.

Подписи experimentalEffects: полный список реальных кодов выведен скриптом
чтения ed.db (02.01.2027) и приведён в EXPERIMENTAL_EFFECT_LABELS. Точная
механика эффектов в игре НЕ сверялась, поэтому подписи — только безопасный
перевод названия кода + сам код в скобках, без выдуманных цифр пробития
щита/длительности; для неизвестных кодов — «встроенный экспериментальный
эффект (<код>)»."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from app import engineering_calc, engineering_lookup, fit_merc_compare, synthesis_calc
from app.paths import project_root

# Frozen-safe корень (app/paths.project_root; паттерн замечания M1 UX-ревью 7.5).
PROJECT_ROOT = project_root()
DEFAULT_DB_PATH = PROJECT_ROOT / "knowledge" / "ed.db"

# Реальные коды experimentalEffects из ed.db (обход extra_json, 02.01.2027).
# Подпись = перевод названия кода БЕЗ утверждений о механике.
EXPERIMENTAL_EFFECT_LABELS = {
    "special_auto_loader": "авто-заряжание (Auto-Loader)",
    "special_drag": "drag-эффект (Special Drag)",
    "special_drag_munitions": "drag-боеприпасы (Drag Munitions)",
    "special_feedback_cascade": "каскад обратной связи (Feedback Cascade)",
    "special_force_shell": "силовая оболочка (Force Shell)",
    "special_fsd_interrupt": "прерывание прыжка FSD (FSD Interrupt)",
    "special_incendiary_rounds": "зажигательные снаряды (Incendiary Rounds)",
    "special_phasing_sequence": "фазовая последовательность (Phasing Sequence)",
    "special_regeneration_sequence": "регенерационная последовательность (Regeneration Sequence)",
    "special_screening_shell": "экранирующая оболочка (Screening Shell)",
    "special_super_penetrator_cooled": "супер-пенетратор, охлаждённый вариант (Super Penetrator, cooled)",
    "special_thermal_cascade": "термический каскад (Thermal Cascade)",
}


def _effect_label(code: str) -> str:
    code = str(code or "").strip()
    if not code:
        return "встроенный экспериментальный эффект: в данных не указан"
    label = EXPERIMENTAL_EFFECT_LABELS.get(code)
    if label:
        return "встроенный экспериментальный эффект: %s (%s)" % (label, code)
    return "встроенный экспериментальный эффект (%s)" % code


def _connect_ro(db_path=None):
    p = Path(db_path) if db_path else DEFAULT_DB_PATH
    try:
        return sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
    except (OSError, sqlite3.Error, ValueError):
        return None


def _db_pre_engineered(symbol: str, db_path=None, name: str | None = None) -> dict | None:
    """preEngineered-словарь модуля из ed.db по symbol (mode=ro). У дублей
    symbol (обычный и несколько преинженерных вариантов) приоритет: строка с
    точным name, затем любая строка с preEngineered (детерминированный
    порядок rowid). None — нет строки/БД недоступна/нет преинж-варианта."""
    if not symbol:
        return None
    con = _connect_ro(db_path)
    if con is None:
        return None
    try:
        rows = []
        if name:
            rows = con.execute(
                "SELECT extra_json FROM modules "
                "WHERE lower(symbol) = lower(?) AND lower(name) = lower(?) "
                "AND extra_json LIKE '%\"preEngineered\"%' ORDER BY rowid LIMIT 1",
                (str(symbol), str(name))).fetchall()
        if not rows:
            rows = con.execute(
                "SELECT extra_json FROM modules WHERE lower(symbol) = lower(?) "
                "AND extra_json LIKE '%\"preEngineered\"%' ORDER BY rowid LIMIT 1",
                (str(symbol),)).fetchall()
    except sqlite3.Error:
        return None
    finally:
        con.close()
    for (ex_j,) in rows:
        try:
            pe = (json.loads(ex_j or "{}") or {}).get("preEngineered")
        except (ValueError, TypeError):
            pe = None
        if isinstance(pe, dict) and pe:
            return pe
    return None


def _module_of(position: dict) -> dict:
    """Модуль позиции фита: position['module'] (каталожный dict) либо
    минимальная заготовка из полей самой позиции."""
    position = position or {}
    module = position.get("module")
    if isinstance(module, dict) and module:
        return module
    return {"name": position.get("name"), "grp": position.get("grp"),
            "symbol": position.get("symbol"),
            "category": position.get("category")}


def slot_engineering_note(position: dict, *, blueprints=None, aliases=None,
                          db_path=None) -> dict:
    """Сноска инженерии для позиции модуля фита.

    position — dict позиции в формате fit_engine.build_fit («positions»):
    нужны kind (опционально, 'fit' по умолчанию; 'bulkhead' открывает
    чертёжи ship_bulkheads), module (каталожный dict: name/grp/symbol) либо
    поля symbol/grp/name самой позиции. blueprints — готовый датасет
    engineering_lookup (dict с 'blueprints'/'meta') или список чертежей;
    aliases — готовая карта алиасов (по умолчанию
    engineering_calc._merged_aliases(meta датасета)).

    Возвращает dict: can_engineer, blueprints_count, blueprint_titles,
    suggested_mod_name (имя ПЕРВОГО подходящего чертежа в порядке списка
    датасета — его удобно поставить в комбобокс модификации подвкладки 5),
    max_grade (максимальный целочисленный грейд из фактических ключей
    grades подходящих чертежей — НЕ хардкод), is_preengineered,
    reengineerable/grade_changeable/grade (из extra_json.preEngineered
    модуля: каталог данных не несёт деталей, поэтому читается ed.db mode=ro
    по symbol; приоритет строки с preEngineered), experimental_effects и
    experimental_effect_labels, short_label."""
    position = position or {}
    module = _module_of(position)
    kind = str(position.get("kind") or "fit")

    if isinstance(blueprints, dict):
        bp_list = blueprints.get("blueprints") or []
        meta = blueprints.get("meta") if isinstance(blueprints.get("meta"), dict) else {}
    elif isinstance(blueprints, list):
        bp_list = blueprints
        meta = {}
    else:
        dataset = engineering_lookup.load_dataset()
        if isinstance(dataset, dict):
            bp_list = dataset.get("blueprints") or []
            meta = dataset.get("meta") if isinstance(dataset.get("meta"), dict) else {}
        else:
            bp_list, meta = [], {}
    if aliases is None:
        aliases = engineering_calc._merged_aliases(meta)

    matched = []
    for bp in bp_list:
        if not isinstance(bp, dict):
            continue
        bulkhead_only = "ship_bulkheads" in (bp.get("eddb_groups") or [])
        if bulkhead_only != (kind == "bulkhead"):
            continue
        if engineering_calc.blueprint_matches_module(bp, module, aliases):
            matched.append(bp)

    titles = [str(bp.get("name") or bp.get("fdname") or "") for bp in matched]
    suggested = titles[0] if titles else None
    max_grade = None
    for bp in matched:
        for gk in (bp.get("grades") or {}):
            try:
                g = int(str(gk).strip())
            except (TypeError, ValueError):
                continue
            if max_grade is None or g > max_grade:
                max_grade = g

    symbol = str(module.get("symbol") or position.get("symbol") or "")
    pe = None
    extra = module.get("extra")
    if isinstance(extra, dict) and isinstance(extra.get("preEngineered"), dict):
        pe = extra["preEngineered"] or None
    if pe is None and symbol:
        pe = _db_pre_engineered(symbol, db_path,
                                name=module.get("name") and str(module["name"]))
    is_pre = pe is not None or bool(module.get("preengineered"))

    result = {
        "can_engineer": bool(matched),
        "blueprints_count": len(matched),
        "blueprint_titles": titles,
        "suggested_mod_name": suggested,
        "max_grade": max_grade,
        "is_preengineered": is_pre,
        "reengineerable": None,
        "grade_changeable": None,
        "grade": None,
        "experimental_effects": [],
        "experimental_effect_labels": [],
    }
    if pe is not None:
        result["reengineerable"] = bool(pe.get("reengineerable"))
        result["grade_changeable"] = bool(pe.get("gradeChangeable"))
        result["grade"] = pe.get("grade")
        effs = [str(e) for e in (pe.get("experimentalEffects") or [])]
        result["experimental_effects"] = effs
        result["experimental_effect_labels"] = [_effect_label(e) for e in effs]

    if is_pre:
        parts = ["Преинженерный (PreEng)"]
        if result["grade"] is not None:
            parts.append("G%s" % result["grade"])
        parts.append("грейд докачиваемый" if result["grade_changeable"]
                     else "базовый профиль встроен, не перекатывается")
        short = ", ".join(parts)
    elif matched:
        short = "Инженерия: да (макс. G%s, чертежей: %d)" % (
            max_grade if max_grade is not None else "?", len(matched))
    else:
        short = "Инженерия: нет (чертежей в данных нет)"
    result["short_label"] = short
    return result


def slot_synthesis_note(position: dict, *, recipes=None, db_path=None) -> dict:
    """Сноска синтеза для позиции модуля фита (на основе
    synthesis_calc.recipe_key_for_module и готового JSON-справочника).

    recipes — результат load_synthesis_recipes (или None — загрузить
    самим). Возвращает dict: has_synthesis, recipe_key, recipe_title,
    target_text («пополнение боеприпасов одного ствола» / «пополнение
    одного модуля» / «общий рецепт»), variants_available (список
    реально доступных вариантов), bonus_summary (краткая строка
    Standard/Premium с пометкой расходного бонуса), short_label,
    ship_wide_boost_available, error.

    Контракт: для энергетического оружия (Beam/Pulse/Burst Laser, Mining
    Laser — ammo=None) has_synthesis=False и short_label «Синтез: не
    предусмотрен для этого модуля» — утверждений о боеприпасах лазера нет.
    Для grp='fsd' на самом модуле has_synthesis=False, но
    ship_wide_boost_available=True с пометкой «на борту доступен общий
    синтез FSD Injection (FSD Boost) — см. вкладку Синтез» (выбранный
    вариант: флаг + пометка, а не примитивная карточка на модуле)."""
    position = position or {}
    module = _module_of(position)
    grp = str(module.get("grp") or position.get("grp") or "").strip().lower()
    symbol = str(module.get("symbol") or position.get("symbol") or "")
    category = module.get("category") or position.get("category")

    data = recipes if isinstance(recipes, dict) and "recipes" in recipes \
        else synthesis_calc.load_synthesis_recipes()
    result = {
        "has_synthesis": False,
        "recipe_key": None,
        "recipe_title": None,
        "target_text": None,
        "variants_available": [],
        "bonus_summary": None,
        "ship_wide_boost_available": False,
        "short_label": None,
        "error": None,
    }
    if not data.get("ok"):
        result["error"] = data.get("error")
        result["short_label"] = "Синтез: справочник недоступен"
        return result
    if grp == "fsd":
        result["ship_wide_boost_available"] = True
        result["short_label"] = ("FSD: на борту доступен общий синтез "
                                 "FSD Injection (FSD Boost) — см. вкладку "
                                 "Синтез")
        return result

    info = {"grp": grp, "symbol": symbol, "category": category}
    extra = module.get("extra")
    if isinstance(extra, dict) and "ammo" in extra:
        info["ammo"] = extra["ammo"]
    key = synthesis_calc.recipe_key_for_module(info, db_path=db_path)
    if not key:
        result["short_label"] = "Синтез: не предусмотрен для этого модуля"
        return result

    recipe = data.get("recipes", {}).get(key) or {}
    scope = synthesis_calc.target_scope(str(recipe.get("target") or ""))
    result["has_synthesis"] = True
    result["recipe_key"] = key
    result["recipe_title"] = recipe.get("title")
    result["target_text"] = {
        "weapon": "пополнение боеприпасов одного ствола",
        "module": "пополнение одного модуля",
        "general": "общий рецепт (борт/SRV)",
    }[scope]
    variants_av = [v for v in synthesis_calc.VARIANT_KEYS
                   if (recipe.get("variants") or {}).get(v) is not None]
    result["variants_available"] = variants_av
    bonuses = recipe.get("bonuses") or {}
    parts = []
    damage_boost = False
    for v in variants_av:
        if v == "Basic":
            continue
        b = str(bonuses.get(v) or "")
        if b and b not in ("None", "N/A"):
            parts.append("%s: %s" % (v, b))
            if "Damage Boost" in b:
                damage_boost = True
    if parts:
        summary = "; ".join(parts)
        if damage_boost:
            summary += " (расходный бонус, в DPS фита не входит)"
        result["bonus_summary"] = summary
    result["short_label"] = "Синтез: %s (%s)" % (
        recipe.get("title") or key, " / ".join(variants_av) if variants_av
        else "Basic")
    return result


def slot_merc_note(position: dict, *, db_path=None) -> dict:
    """Merc-сноска позиции фита (W5-J1): делегат fit_merc_compare.
    merc_slot_note — для не-Merc позиции is_merc=False и note_text=None
    (поведение старых вызовов не меняется)."""
    return fit_merc_compare.merc_slot_note(position, db_path=db_path)


def combined_slot_tooltip_addendum(position: dict) -> list:
    """2–4 короткие строки для тултипа модуля в «1. Состав фита» (ГЧ
    оборачивает через tooltip_utils.normalize_tooltip/set_item_tooltip):
    1-я — инженерия, для Merc-модуля — краткая Merc-строка (дельта +
    CR-альтернатива, W5-J1), затем синтез, при PreEng — строка про
    встроенный профиль и experimentalEffects. Без путей к файлам
    репозитория и без длинных абзацев."""
    eng = slot_engineering_note(position)
    syn = slot_synthesis_note(position)
    lines = [eng.get("short_label") or "Инженерия: данных нет"]
    merc = slot_merc_note(position)
    if merc.get("is_merc") and merc.get("short_label"):
        lines.append(merc["short_label"])
    if syn.get("short_label"):
        lines.append(syn["short_label"])
    if eng.get("is_preengineered"):
        parts = []
        if eng.get("grade") is not None:
            parts.append("встроенный грейд G%s" % eng["grade"])
        parts.extend(eng.get("experimental_effect_labels") or [])
        if parts:
            lines.append("; ".join(parts))
    if len(lines) < 2:
        lines.append("Синтез: данных нет")
    return lines[:4]
