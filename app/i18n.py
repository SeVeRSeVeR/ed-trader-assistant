"""Русские названия товаров и категорий из проверенного словаря FDEV ID / EDSM.

Источник словаря: data/fdevids/commodity_ru.json — собран по фактическим ключам
из официального игрового Market.json (Name_Localised клиента игры, локаль RU):
поле symbol связано с игровой записью по числовому FDEV id (commodity.csv) или
по однозначному токену имени EDSM; для каждой записи сохранён числовой FDEV id.
Опциональный пользовательский оверлей (новые названия без правки установки):
%LOCALAPPDATA%\\EDTraderAssistant\\data\\fdevids\\commodity_ru_extra.json.

RU-названия модулей берутся из отдельного словаря data/fdevids/module_ru.json
(генератор tools/knowledge/build_module_ru.py; источник — RU-локализация,
извлечённая из файлов локализации клиента игры, сообщество Cybertveu/
ed-localization-fix, GPL-3.0) — см. module_name_ru().

Без сети, stdlib only. Возвращаемые entry — копии словаря с добавленным полем
"symbol".
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from app.paths import project_root, user_data_root

_CACHE: dict | None = None
_MODULE_CACHE: dict | None = None


def _compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _base_path() -> Path:
    return project_root() / "data" / "fdevids" / "commodity_ru.json"


def _extra_path() -> Path:
    return user_data_root() / "data" / "fdevids" / "commodity_ru_extra.json"


def _load(force: bool = False) -> dict:
    global _CACHE
    if _CACHE is not None and not force:
        return _CACHE
    raw: dict = {}
    for p in (_base_path(), _extra_path()):
        try:
            if p.is_file():
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    raw.update(data)
        except (OSError, json.JSONDecodeError):
            continue
    by_sym: dict[str, dict] = {}
    by_cmp: dict[str, dict] = {}
    by_id: dict[int, dict] = {}
    cat_ru: dict[str, str] = {}
    for sym, entry in raw.items():
        if not isinstance(entry, dict) or not entry.get("ru"):
            continue
        e = dict(entry, symbol=sym)
        if sym.lower() not in by_sym:
            by_sym[sym.lower()] = e
        for nm in (entry.get("en"), sym):
            k = _compact(nm or "")
            if k and k not in by_cmp:
                by_cmp[k] = e
        fid = entry.get("id")
        if isinstance(fid, int) and fid > 0:
            by_id.setdefault(fid, e)
        cen = entry.get("category")
        cru = entry.get("category_ru")
        if cen and cru and cen not in cat_ru:
            cat_ru[cen] = cru
    _CACHE = {"by_sym": by_sym, "by_cmp": by_cmp, "by_id": by_id, "cat_ru": cat_ru}
    return _CACHE


def lookup(symbol: str = "", name: str = "") -> dict | None:
    d = _load()
    if symbol:
        hit = d["by_sym"].get(str(symbol).lower()) or d["by_cmp"].get(_compact(symbol))
        if hit:
            return hit
    if name:
        return d["by_sym"].get(str(name).lower()) or d["by_cmp"].get(_compact(name))
    return None


def by_fdev_id(fid: int) -> dict | None:
    return _load()["by_id"].get(fid)


def name_ru(symbol: str = "", name: str = "") -> str | None:
    hit = lookup(symbol, name)
    return str(hit["ru"]) if hit and hit.get("ru") else None


def category_ru(category: str) -> str | None:
    return _load()["cat_ru"].get(category or "")


def _module_path() -> Path:
    return project_root() / "data" / "fdevids" / "module_ru.json"


def _load_modules(force: bool = False) -> dict:
    """Lazy-кэш RU-имён модулей: {lower(symbol): ru-строка}.

    Битый или отсутствующий data/fdevids/module_ru.json не роняет приложение —
    кэш остаётся пустым, module_name_ru() возвращает None (fallback на EN).
    """
    global _MODULE_CACHE
    if _MODULE_CACHE is not None and not force:
        return _MODULE_CACHE
    by_sym: dict[str, str] = {}
    try:
        p = _module_path()
        if p.is_file():
            data = json.loads(p.read_text(encoding="utf-8"))
            mods = data.get("modules") if isinstance(data, dict) else None
            if isinstance(mods, dict):
                for sym, ru in mods.items():
                    if isinstance(ru, str) and ru.strip() and isinstance(sym, str):
                        by_sym[sym.strip().lower()] = ru.strip()
    except (OSError, json.JSONDecodeError, AttributeError):
        by_sym = {}
    _MODULE_CACHE = by_sym
    return by_sym


def module_name_ru(symbol: str = "", name: str = "") -> str | None:
    """RU-название модуля по системному символу (например Hpt_MiningLaser_Fixed_Small).

    Ключ словаря — lower(symbol) БЕЗ суфикса _name; поиск устойчив к регистру
    (Hpt_... vs hpt_... из Journal Loadout) и пробелам. None/пустые аргументы,
    отсутствующая запись и битый JSON -> None (честный fallback на EN, без
    выдуманных строк). `name` — резервный ключ: срабатывает, если переданное
    значение совпадает с одним из ключей словаря (например, symbol в нижнем
    регистре вместо исходного).
    """
    d = _load_modules()
    for key in (symbol, name):
        k = str(key or "").strip().lower()
        if not k:
            continue
        hit = d.get(k)
        if hit:
            return hit
    return None
