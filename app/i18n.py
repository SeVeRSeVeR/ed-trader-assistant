"""Русские названия товаров и категорий из проверенного словаря FDEV ID / EDSM.

Источник словаря: data/fdevids/commodity_ru.json — собран по фактическим ключам
из официального игрового Market.json (Name_Localised клиента игры, локаль RU):
поле symbol связано с игровой записью по числовому FDEV id (commodity.csv) или
по однозначному токену имени EDSM; для каждой записи сохранён числовой FDEV id.
Опциональный пользовательский оверлей (новые названия без правки установки):
%LOCALAPPDATA%\\EDTraderAssistant\\data\\fdevids\\commodity_ru_extra.json.

Без сети, stdlib only. Возвращаемые entry — копии словаря с добавленным полем
"symbol".
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from app.paths import project_root, user_data_root

_CACHE: dict | None = None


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
