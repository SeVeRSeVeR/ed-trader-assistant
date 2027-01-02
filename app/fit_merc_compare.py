"""Сравнение Merc (преинженерных) модулей фита с CR-альтернативой
(заказ W5-J1, instructions/2027-01-02-fit-tiers/WAVE-5-ADDITIONS.md).

Чистые функции: без Qt и без сети; knowledge/ed.db только mode=ro.
Классификация Merc — СТРОГО через app/module_access.classify_module
(kind == KIND_MERCOIN, merc_coins). Ловушка дублей symbol: у Merc-вариантов
symbol может совпадать с базовым (Int_PowerDistributor_Size6_Class5 —
и «Power Distributor», и «Support Focused»; Int_ModuleReinforcement_
Size5_Class2 — и «Module Reinforcement Package», и «Heavy Duty MRP»),
поэтому CR-альтернатива ищется среди строк того же symbol с kind CR
и положительной ценой cost ( Merc-строки с cost=0 отсеиваются).

DPS считается по той же формуле, что app/combat_math._sustained_dps
(damage*clip / (clip*fireint + reload); без fireint damage уже DPS).
Текст механики Operations — по проверенному анализу
_expert_reports/20270102-fit-night/analysis-merc-coins.md §2."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from app import combat_math, module_access
from app.paths import project_root

# Frozen-safe корень (app/paths.project_root; паттерн замечания M1 UX-ревью 7.5).
PROJECT_ROOT = project_root()
DEFAULT_DB_PATH = PROJECT_ROOT / "knowledge" / "ed.db"

# Текст механики Operations/Merc Coins — только проверенные факты анализа
# (Frontier Forums thread 648012/648267, PTN; solo/форпосты/Fleet Carrier
# НЕ подтверждены и здесь не упоминаются).
OPERATIONS_MECHANICS_TEXT = (
    "Merc Coins — валюта активностей Operations (контент Odyssey): награда "
    "за выполнение операций — Merc Coins (мягкий кап около 1000 в неделю, "
    "сброс по четвергам) и инженерные материалы.\n"
    "Преинженерные модули (Pre-Engineered) продаются в Outfitting за "
    "Merc Coins; каталожные цены в данных проекта — 300–950 за модуль.\n"
    "Часть инженерных чертежей покупается за Merc Coins напрямую "
    "(например, Thermal Plasma Conversion и Scoop Rate Enhanced).\n"
    "Преинженерные модули приходят с Grade 1; у части из них возможно "
    "дальнейшее улучшение у Engineer.\n"
    "Состав Merc-модулей расширяется патчами — список и цены берутся из "
    "последней синхронизации данных (coriolis-data). Справка строится "
    "локально, без сети."
)

_EPS = 1e-9


def _connect_ro(db_path=None):
    p = Path(db_path) if db_path else DEFAULT_DB_PATH
    try:
        return sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
    except (OSError, sqlite3.Error, ValueError):
        return None


def _module_of(position: dict) -> dict:
    """Модуль позиции фита: position['module'] (каталожный dict) либо
    минимальная заготовка из полей самой позиции (как fit_slot_notes)."""
    position = position or {}
    module = position.get("module")
    if isinstance(module, dict) and module:
        return module
    return {"name": position.get("name"), "grp": position.get("grp"),
            "symbol": position.get("symbol"),
            "category": position.get("category")}


def _rows_for_symbol(symbol: str, db_path=None) -> list:
    """Все строки ed.db modules с данным symbol (регистронезависимо) как
    dict-модули с разобранным extra. Пустой список — БД недоступна."""
    if not symbol:
        return []
    con = _connect_ro(db_path)
    if con is None:
        return []
    try:
        rows = con.execute(
            "SELECT rowid, symbol, name, mass, power, integrity, damage, "
            "cost, extra_json FROM modules WHERE lower(symbol) = lower(?) "
            "ORDER BY rowid", (str(symbol),)).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    out = []
    for rid, sym, name, mass, power, integ, dmg, cost, exj in rows:
        try:
            extra = json.loads(exj or "{}")
        except (ValueError, TypeError):
            extra = {}
        out.append({"rowid": rid, "symbol": sym, "name": name,
                    "mass": mass, "power": power, "integrity": integ,
                    "damage": dmg, "cost": cost,
                    "extra": extra if isinstance(extra, dict) else {}})
    return out


def _dps_of(mod: dict):
    """Sustained DPS модуля (формула combat_math._sustained_dps) или None."""
    dps, _reason = combat_math._sustained_dps(mod, mod.get("extra") or {})
    return dps


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def _fmt_cr(v) -> str:
    return "{:,}".format(int(v)).replace(",", " ")


def find_cr_alternative(symbol: str, *, db_path=None, name: str | None = None):
    """CR-альтернатива для symbol: строка ed.db того же symbol с kind CR
    (is_cr_only_eligible) и положительной ценой cost. Merc-строки того же
    symbol (cost=0) отсеиваются классификацией. При переданном name
    приоритет — точному совпадению имени. Возвращает dict
    {name, symbol, cost, mass, power, integrity, damage, dps} или None."""
    rows = _rows_for_symbol(symbol, db_path)
    cands = []
    for r in rows:
        cls = module_access.classify_module(r)
        cost = _num(r.get("cost"))
        if not cls["is_cr_only_eligible"] or cost is None or cost <= 0:
            continue
        cands.append((r, cost))
    if not cands:
        return None
    if name:
        nl = str(name).strip().lower()
        named = [rc for rc in cands
                 if str(rc[0].get("name") or "").strip().lower() == nl]
        if named:
            cands = named
    cands.sort(key=lambda rc: (rc[1], rc[0].get("rowid") or 0))
    r, cost = cands[0]
    return {"name": r.get("name"), "symbol": r.get("symbol"),
            "cost": int(cost), "mass": r.get("mass"), "power": r.get("power"),
            "integrity": r.get("integrity"), "damage": r.get("damage"),
            "dps": _dps_of(r)}


def _pick_merc_row(rows: list, name: str | None):
    """Merc-строка из строк symbol: при заданном name — только точное
    совпадение имени (иначе позиция с базовым именем не считается Merc);
    без имени — первая Merc-строка."""
    mercs = [r for r in rows
             if module_access.classify_module(r)["kind"]
             == module_access.KIND_MERCOIN]
    if not mercs:
        return None
    if name:
        nl = str(name).strip().lower()
        for r in mercs:
            if str(r.get("name") or "").strip().lower() == nl:
                return r
        return None
    return mercs[0]


def _delta_parts(merc: dict, cr: dict) -> dict:
    """Дельта «Merc минус CR» по метрикам (float|None)."""
    deltas = {}
    dm, dc = _dps_of(merc), (cr.get("dps") if cr else None)
    deltas["dps"] = (dm - dc) if (dm is not None and dc is not None) else None
    for key in ("mass", "power", "integrity"):
        a, b = _num(merc.get(key)), _num(cr.get(key)) if cr else None
        deltas[key] = (a - b) if (a is not None and b is not None) else None
    return deltas


def _verdict(deltas: dict):
    """('better'|'worse'|'even'|'mixed'|'unknown', русская подпись).
    Выше — лучше для DPS/прочности, ниже — лучше для массы/энергии."""
    good = []
    for key, higher_better in (("dps", True), ("integrity", True),
                               ("mass", False), ("power", False)):
        d = deltas.get(key)
        if d is None:
            continue
        good.append(d if higher_better else -d)
    if not good:
        return "unknown", "данных для сравнения с CR-альтернативой нет"
    if all(abs(g) <= _EPS for g in good):
        return "even", ("параметры равны CR-альтернативе — отличие во "
                        "встроенном преинж-профиле")
    if all(g >= -_EPS for g in good) and any(g > _EPS for g in good):
        return "better", "по параметрам лучше CR-альтернативы"
    if all(g <= _EPS for g in good) and any(g < -_EPS for g in good):
        return "worse", "по параметрам хуже CR-альтернативы"
    return "mixed", "дельта смешанная — сравните с CR-альтернативой"


_VERDICT_RU = {
    "better": "стоит потратить Merc Coins",
    "worse": "Merc Coins здесь тратить не ради параметров",
    "even": "решает встроенный профиль и цена в Merc Coins",
    "mixed": "сравните дельту с ценой в Merc Coins",
    "unknown": "сравните вручную",
}


def _delta_str(deltas: dict) -> str:
    parts = []
    d = deltas.get("dps")
    if d is not None:
        parts.append("DPS %s%.1f" % ("+" if d > _EPS else "", d)
                     if abs(d) > _EPS else "DPS как у CR")
    for key, label, unit, fmt in (
            ("mass", "масса", " т", "%.1f"),
            ("power", "энергия", " МВт", "%.2f"),
            ("integrity", "прочность", "", "%.0f")):
        v = deltas.get(key)
        if v is None:
            continue
        if abs(v) <= _EPS:
            parts.append("%s как у CR" % label)
        else:
            parts.append("%s %s%s%s" % (label, "+" if v > 0 else "-",
                                        fmt % abs(v), unit))
    return "; ".join(parts) if parts else "данных нет"


def merc_slot_note(position: dict, *, db_path=None) -> dict:
    """Примечание Merc-позиции фита для таблицы тиров/тултипа.

    position — dict позиции в формате fit_engine.build_fit («positions»):
    module (каталожный dict: name/symbol/extra) либо поля symbol/name
    самой позиции. Merc-признак: module_access.classify_module по dict
    позиции, а при его отрицании — по строкам ed.db того же symbol
    (у Merc-вариантов symbol совпадает с базовым).

    Возвращает dict: is_merc, module_name, merc_coins, cr_alt (dict или
    None), merc_dps, deltas {dps, mass, power, integrity}, verdict,
    verdict_ru, note_text, short_label, error. Для не-Merc позиции
    is_merc=False и note_text=None. DOD W5-J1 п.2: если альтернатива
    нашлась — «CR-альтернатива: <имя>, <цена> CR»; если не нашлась —
    явная строка «не найдена в каталоге» (выводится ВСЕГДА)."""
    result = {"is_merc": False, "module_name": None, "merc_coins": None,
              "cr_alt": None, "merc_dps": None,
              "deltas": {"dps": None, "mass": None, "power": None,
                         "integrity": None},
              "verdict": "unknown", "verdict_ru": None, "note_text": None,
              "short_label": None, "error": None}
    position = position or {}
    module = _module_of(position)
    symbol = str(module.get("symbol") or position.get("symbol") or "")
    name = module.get("name") or position.get("name")
    cls = module_access.classify_module(module)
    is_merc = cls["kind"] == module_access.KIND_MERCOIN
    merc_mod = dict(module) if is_merc else None

    if symbol:
        rows = _rows_for_symbol(symbol, db_path)
        if not is_merc:
            db_merc = _pick_merc_row(rows, name and str(name))
            if db_merc is not None:
                is_merc = True
                merc_mod = db_merc
        elif merc_mod is not None:
            db_merc = _pick_merc_row(rows, name and str(name)) \
                or _pick_merc_row(rows, None)
            if db_merc is not None:
                merc_mod = db_merc
    if not is_merc:
        return result

    mcls = module_access.classify_module(merc_mod or {})
    merc_coins = mcls.get("merc_coins")
    if merc_coins is None:
        merc_coins = module_access._pos_num(
            (module.get("merc_coins_price")))
    result["is_merc"] = True
    result["module_name"] = (merc_mod or {}).get("name") or name
    result["merc_coins"] = merc_coins
    result["merc_dps"] = _dps_of(merc_mod or {})

    cr_alt = find_cr_alternative(symbol, db_path=db_path,
                                 name=name and str(name))
    result["cr_alt"] = cr_alt
    deltas = _delta_parts(merc_mod or {}, cr_alt)
    result["deltas"] = deltas
    verdict, verdict_detail = _verdict(deltas)
    result["verdict"] = verdict
    result["verdict_ru"] = _VERDICT_RU.get(verdict, verdict_detail)

    mod_name = result["module_name"] or symbol or "модуль"
    price_part = (", %d Merc Coins" % merc_coins) if merc_coins else ""
    if cr_alt:
        alt_str = "%s, %s CR" % (cr_alt.get("name") or "?",
                                 _fmt_cr(cr_alt["cost"]))
    else:
        alt_str = "в каталоге не найдена (symbol %s)" % (symbol or "?")
    note_text = ("Merc: %s%s; дельта к CR: %s; CR-альтернатива: %s. Итог: %s"
                 % (mod_name, price_part, _delta_str(deltas), alt_str,
                    verdict_detail))
    result["note_text"] = note_text
    short = "Merc: %s%s; CR-альтернатива: %s" % (
        mod_name, price_part.replace(" Merc Coins", " MC"), alt_str)
    if len(short) > 120:
        short = short[:117] + "…"
    result["short_label"] = short
    return result


def merc_help_report(positions, *, db_path=None) -> str:
    """Текст справки-диалога «Merc Coins» БЕЗ сети (DOD W5-J1 п.3):
    механика Operations + таблица сравнения Merc-модулей текущего фита
    с CR-альтернативами (positions — список позиций фита; unequipped
    и не-Merc позиции в таблицу не попадают)."""
    lines = [OPERATIONS_MECHANICS_TEXT, "",
             "Сравнение Merc-модулей текущего фита с CR-альтернативами:"]
    n = 0
    for p in positions or []:
        if not isinstance(p, dict) or not p.get("fitted"):
            continue
        info = merc_slot_note(p, db_path=db_path)
        if not info.get("is_merc"):
            continue
        n += 1
        label = p.get("label") or info.get("module_name") or "модуль"
        lines.append("• %s: %s" % (label, info.get("note_text") or ""))
    if n == 0:
        lines.append("В текущем фите Merc-модулей нет — сравнение "
                     "появится, если поставить преинж-модуль.")
    lines += [
        "",
        "План закупки за CR Merc-модули не включает: они покупаются за "
        "Merc Coins (Operations), а не в Outfitting за кредиты.",
        "CR-альтернативы доступны за обычные кредиты и показываются "
        "ВСЕГДА — даже когда Merc-вариант лучше по параметрам.",
    ]
    return "\n".join(lines)