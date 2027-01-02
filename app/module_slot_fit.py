"""Совместимость «модуль — слот корабля» и карта свойств модулей из ed.db (W3-J1).

Чистый расчёт: без Qt и без сети; база knowledge/ed.db открывается только
mode=ro (правила проекта docs/db-rules.md). Правила restricted-слотов повторяют
правило fit_engine._slot_ok (app/fit_engine.py:647): слот с eligible_json
принимает только модули, чья группа (grp) входит в набор допустимых групп
(ключи словаря eligible_json, напр. {"pas": 1} для PlanetaryApproachSuite).

Фактические значения из ed.db (проверено чтением mode=ro, 2027-01-02):
- ship_slots.slot_category: 'hardpoints', 'internal', 'standard';
- modules.mount: 'F', 'G', 'T' и None (у внутренних модулей/юнитов);
- utility-модули в ed.db имеют category='hardpoint' и class=0 (разметка
  coriolis, например Hpt_ShieldBooster_Size0_*).

«Модуль помещается в слот корабля» — ДРУГАЯ проверка, чем «площадка станции
подходит кораблю» (ship_pad в equipment_engine.filter_availability_rows):
здесь только слот корабля, поля результата не смешиваются.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from app.paths import project_root

# Frozen-safe корень (app/paths.project_root; паттерн замечания M1 UX-ревью 7.5).
DEFAULT_DB_PATH = project_root() / "knowledge" / "ed.db"

# Фактические коды modules.mount из ed.db: 'F', 'G', 'T' (SELECT DISTINCT mount).
MOUNT_LABELS_RU = {"F": "фиксированный", "G": "подвесное наведение", "T": "турельный"}
# Полные слова вместо кодов (на всякий случай — регистронезависимо).
_MOUNT_ALIASES = {"FIXED": "F", "GIMBAL": "G", "TURRET": "T"}

# Категории слота/модуля после нормализации (ship_slots.slot_category:
# 'hardpoints'/'internal'/'standard'; slot_context fit_engine: 'hardpoint'/
# 'internal'/'utility').
_CATEGORY_ALIASES = {"hardpoints": "hardpoint", "hardpoint": "hardpoint",
                     "internal": "internal", "standard": "standard",
                     "core": "standard", "utility": "utility"}

# Для каждого типа модуля — категории слота, в которые он ставится.
_SLOT_CATEGORIES_FOR_KIND = {
    "hardpoint": {"hardpoint"},
    "utility": {"utility"},
    "internal": {"internal"},
    "standard": {"standard"},
}

# Порция символов на один IN-запрос к modules (DOD: не более ~500).
_QUERY_CHUNK = 500


def _resolve_db_path(db_path) -> Path | None:
    p = Path(db_path) if db_path else DEFAULT_DB_PATH
    return p if p.exists() else None


def catalog_available(db_path=None) -> bool:
    """Есть ли файл каталога ed.db по этому пути (по умолчанию DEFAULT_DB_PATH).
    Наличие файла НЕ гарантирует читаемость — чтение всегда mode=ro и с
    безопасным except."""
    return _resolve_db_path(db_path) is not None


def module_info_map_by_symbols(symbols, db_path=None) -> dict:
    """{symbol.lower(): {"symbol","name","grp","category","class","rating",
    "mount","extra"}} — свойства модулей из каталога modules ed.db (mode=ro).

    Символы передаются списком/итерацией (например ~500 символов выдачи);
    запросы батчатся порциями не более _QUERY_CHUNK (500) символов на один
    SELECT ... WHERE lower(symbol) IN (...) — НЕ по запросу на каждую строку.
    На один symbol в ed.db может приходиться несколько строк (варианты);
    сохраняется первая encountered. extra — разобранный extra_json (dict,
    при ошибке разбора {}). При отсутствии БД или любой ошибке чтения — {}.
    """
    syms: list[str] = []
    seen = set()
    for s in symbols or ():
        s_l = str(s or "").strip().lower()
        if s_l and s_l not in seen:
            seen.add(s_l)
            syms.append(s_l)
    if not syms:
        return {}
    db = _resolve_db_path(db_path)
    if db is None:
        return {}
    out: dict = {}
    try:
        con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            for i in range(0, len(syms), _QUERY_CHUNK):
                chunk = syms[i:i + _QUERY_CHUNK]
                marks = ",".join("?" * len(chunk))
                cur = con.execute(
                    "SELECT symbol, name, grp, category, class, rating, mount, extra_json "
                    "FROM modules WHERE lower(symbol) IN (%s)" % marks, chunk)
                for sym, name, grp, cat, cls, rating, mount, ex_j in cur:
                    key = str(sym or "").strip().lower()
                    if not key or key in out:
                        continue
                    try:
                        extra = json.loads(ex_j) if isinstance(ex_j, str) else None
                    except (ValueError, TypeError):
                        extra = None
                    if not isinstance(extra, dict):
                        extra = {}
                    out[key] = {"symbol": sym, "name": name, "grp": grp,
                                "category": cat, "class": cls, "rating": rating,
                                "mount": mount, "extra": extra}
        finally:
            con.close()
    except Exception:  # noqa: BLE001 — каталог недоступен: пустая карта, без падения
        return {}
    return out


def ship_slot_rows(ship_id, db_path=None) -> list:
    """Строки ship_slots корабля (один запрос WHERE lower(ship)=...):
    [{"ship","slot_category","slot_name","slot_class","eligible_json"}].
    При отсутствии БД/ошибке — []."""
    ship_l = str(ship_id or "").strip().lower()
    if not ship_l:
        return []
    db = _resolve_db_path(db_path)
    if db is None:
        return []
    rows = []
    try:
        con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            for ship, cat, sname, scls, el_j in con.execute(
                    "SELECT ship, slot_category, slot_name, slot_class, eligible_json "
                    "FROM ship_slots WHERE lower(ship) = ?", (ship_l,)):
                rows.append({"ship": ship, "slot_category": cat, "slot_name": sname,
                             "slot_class": scls, "eligible_json": el_j})
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        return []
    return rows


def slot_context_from_ship_slot_row(row: dict) -> dict:
    """slot_context из строки ship_slots ed.db (или любого словаря с теми же
    ключами). Состав slot_context (используется check_module_in_ship_slot):
    {"category": нормализованная категория слота ('hardpoint'/'internal'/
    'standard'/'utility' или исходная строка), "slot_name": str|None,
    "max_class": int|None (slot_class), "is_restricted": bool,
    "allowed_categories": list(grp-кодов)|None (ключи eligible_json),
    "is_core_slot": bool (category 'standard')}.
    """
    row = row if isinstance(row, dict) else {}
    cat_raw = str(row.get("slot_category") or "").strip().lower()
    cat = _CATEGORY_ALIASES.get(cat_raw, cat_raw or None)
    allowed = None
    el_j = row.get("eligible_json")
    if isinstance(el_j, str) and el_j.strip():
        try:
            el = json.loads(el_j)
        except (ValueError, TypeError):
            el = None
        if isinstance(el, dict) and el:
            allowed = [str(k) for k in el.keys()]
    scls = row.get("slot_class")
    try:
        scls = int(scls) if scls is not None else None
    except (TypeError, ValueError):
        scls = None
    return {"category": cat, "slot_name": (str(row.get("slot_name")) if row.get("slot_name") else None),
            "max_class": scls, "is_restricted": allowed is not None,
            "allowed_categories": allowed, "is_core_slot": cat == "standard"}


def mount_label_ru(mount_value):
    """Человеческая подпись монтажа: 'F'->«фиксированный», 'G'->«подвесное
    наведение», 'T'->«турельный» (фактические коды SELECT DISTINCT mount из
    ed.db); accepts 'Fixed'/'Gimbal'/'Turret' регистронезависимо. None/пусто/
    неизвестный код -> None (у внутренних модулей монтажа нет)."""
    if mount_value is None:
        return None
    s = str(mount_value).strip().upper()
    if not s:
        return None
    s = _MOUNT_ALIASES.get(s, s)
    return MOUNT_LABELS_RU.get(s)


def _module_kind(module_info: dict) -> str | None:
    """Тип модуля для проверки слота: 'hardpoint' | 'utility' | 'internal' |
    'standard' | None. Utility в ed.db — category='hardpoint' с class=0."""
    if not isinstance(module_info, dict):
        return None
    cat = str(module_info.get("category") or "").strip().lower()
    cls = module_info.get("class")
    if cls is None:
        cls = module_info.get("cls")
    try:
        cls_i = int(cls) if cls is not None else None
    except (TypeError, ValueError):
        cls_i = None
    if cat == "hardpoint":
        return "utility" if cls_i == 0 else "hardpoint"
    return _CATEGORY_ALIASES.get(cat, cat or None)


def check_module_in_ship_slot(module_info, ship_id, slot_context, *,
                              slots_rows=None, db_path=None) -> dict:
    """Подходит ли модуль в конкретный слот корабля.

    Возвращает {"fits": bool, "reason_ru": str, "slot_kind": str|None}.

    module_info: dict свойств модуля (format module_info_map_by_symbols;
    допускаются ключи 'cls'/'item_cls' и отсутствие 'category').
    slot_context — словарь, переданный из фитинга для конкретного слота:
    {"category": 'hardpoint'|'internal'|'utility'|'standard'|...,
     "slot_name": str|None, "max_class": int|None, "is_restricted": bool,
     "allowed_categories": [grp-коды]|None, "is_core_slot": bool}.
    Поля могут быть неполными: недостающие max_class/allowed_categories
    добираются из ship_slots ed.db (slots_rows или запрос по ship_id+db_path
    с сопоставлением slot_name).

    Правила (fit_engine._slot_ok + размер слота):
    - slot_context=None (или не словарь) — fits=True с пометкой «слот не
      задан — проверка совместимости со слотом не выполнялась» (виджет в
      общем режиме показывает площадку станции ship_pad и категорию модуля
      отдельно, не утверждая «подходит в слот»);
    - категория: оружие (hardpoint) — только в оружейный слот; internal —
      только internal; standard (core) — только standard/core; utility
      (class 0) — только utility-слот;
    - restricted-слот (is_restricted/allowed_categories или eligible_json
      строки ship_slots) — grp модуля должен входить в допустимые группы
      (то же правило, что fit_engine._slot_ok);
    - класс: class модуля <= max_class слота; при class < max_class —
      «помещается в слот размером больше класса» (в игре меньший модуль встаёт
      с пустотой — считается «помещается»).

    Ограничение площадки станции (ship_pad) — ДРУГАЯ проверка (подходит ли
    корабль площадке станции продажи) и здесь НЕ смешивается.
    """
    if not isinstance(slot_context, dict):
        return {"fits": True, "slot_kind": None,
                "reason_ru": "слот не задан — проверка совместимости со слотом не выполнялась"}
    ctx = slot_context
    mi = module_info if isinstance(module_info, dict) else {}
    notes = []
    slot_kind = ctx.get("category")
    slot_kind_n = _CATEGORY_ALIASES.get(str(slot_kind or "").strip().lower(),
                                        str(slot_kind or "").strip().lower() or None)
    max_class = ctx.get("max_class")
    allowed = ctx.get("allowed_categories")
    is_restricted = bool(ctx.get("is_restricted"))
    slot_name = ctx.get("slot_name")

    # Недостающие поля restricted/размера — из ship_slots корабля.
    if (max_class is None or not is_restricted) and (slots_rows is not None or ship_id):
        rows = slots_rows if slots_rows is not None else ship_slot_rows(ship_id, db_path=db_path)
        if slot_name:
            row = next((x for x in rows if isinstance(x, dict)
                        and str(x.get("slot_name") or "").strip().lower() == str(slot_name).strip().lower()), None)
        else:
            row = None
        if row is not None:
            if max_class is None:
                try:
                    max_class = int(row.get("slot_class")) if row.get("slot_class") is not None else None
                except (TypeError, ValueError):
                    max_class = None
            if not slot_kind_n and row.get("slot_category"):
                slot_kind_n = _CATEGORY_ALIASES.get(
                    str(row["slot_category"]).strip().lower(),
                    str(row["slot_category"]).strip().lower())
            if not is_restricted and row.get("eligible_json"):
                el_c = slot_context_from_ship_slot_row(row)
                if el_c["allowed_categories"]:
                    allowed = el_c["allowed_categories"]
                    is_restricted = True

    kind = _module_kind(mi)
    cls = mi.get("class")
    if cls is None:
        cls = mi.get("cls")
    try:
        cls_i = int(cls) if cls is not None else None
    except (TypeError, ValueError):
        cls_i = None
    grp = str(mi.get("grp") or "").strip().lower() or None
    mod_name = str(mi.get("name") or mi.get("symbol") or "модуль")

    # 1) Категория модуля vs категория слота.
    if kind is not None and slot_kind_n is not None:
        allowed_slots = _SLOT_CATEGORIES_FOR_KIND.get(kind)
        if allowed_slots is not None and slot_kind_n not in allowed_slots:
            kind_ru = {"hardpoint": "оружейный модуль", "utility": "utility-модуль",
                       "internal": "внутренний модуль", "standard": "core-модуль"}.get(kind, kind)
            return {"fits": False, "slot_kind": slot_kind_n,
                    "reason_ru": "%s нельзя установить в слот категории «%s» (%s) — "
                                 "оружие ставится только в оружейные слоты, внутренние "
                                 "модули — в допустимые внутренние слоты." % (
                                     kind_ru.capitalize(), slot_kind,
                                     slot_name or "без имени")}
    elif kind is not None and slot_kind_n is None:
        notes.append("категория слота неизвестна — проверка категории пропущена")

    # 2) Restricted-слот: допустимые группы из eligible_json (правило fit_engine).
    if is_restricted and allowed:
        if grp not in {str(a).strip().lower() for a in allowed}:
            return {"fits": False, "slot_kind": slot_kind_n,
                    "reason_ru": "Слот %s ограничен: допустимы только группы %s "
                                 "(набор допустимых групп — из данных корабля); "
                                 "модуль «%s» группы «%s» не допускается." % (
                                     slot_name or "корабля",
                                     ", ".join(str(a) for a in allowed),
                                     mod_name, grp or "?")}
        notes.append("restricted-слот: группа модуля %s входит в допустимые" % (grp or "?"))

    # 3) Размер: class модуля <= размера слота.
    if max_class is not None and cls_i is not None:
        if cls_i > int(max_class):
            return {"fits": False, "slot_kind": slot_kind_n,
                    "reason_ru": "Модуль «%s» класса %d не помещается в слот %s размером %d "
                                 "(нужен слот класса >= %d)." % (
                                     mod_name, cls_i, slot_name or "корабля",
                                     int(max_class), cls_i)}
        if cls_i < int(max_class):
            notes.append("помещается в слот размером больше класса (%d < %d)"
                         % (cls_i, int(max_class)))

    reason = "Помещается в слот «%s»." % (slot_name or "?") if not notes else \
        "Помещается в слот «%s»: %s." % (slot_name or "?", "; ".join(notes))
    return {"fits": True, "slot_kind": slot_kind_n, "reason_ru": reason}