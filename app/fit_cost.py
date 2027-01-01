"""app/fit_cost.py — арифметика каталожных цен фита + rebuy по уровням страховки
(06B волна 4A, пункт 6; консенсус-карточка № 6 в
instructions/2026-12-28/reports/06-functional-consensus.md).

Данные — только knowledge/ed.db (mode=ro): ships.retail_cost_cr (каталожная цена
корпуса) + modules.cost (каталожные цены модулей). Каталожные цены ≠ станционные
(цены рынков/верфей) — в выдаваемом тексте это помечается ОБЯЗАТЕЛЬНО, как и
«[ОЦЕНКА]» для rebuy (арбитраж 12 вердикта 06B).

Формула rebuy (AN2 п.8 отчёта аналогов _expert_reports/night28-06b-analog-AN2.md,
живой дамп EDSY): «rebuy = доля от (hull + модули) по страховке» — levels
95.0% / 96.3% / 97.5% видны в живом дампе EDSY. Реализация буквального чтения:

    rebuy(Y%) = round(total_fit_cr × Y / 100),  Y ∈ {95.0, 96.3, 97.5}
    total_fit_cr = ship_cost_cr + modules_cost_cr

Все три числа — [ОЦЕНКА]: формула взята из описания дампа EDSY (AN2 п.8), а не
из выгрузки игровых данных; точные доли удержания игры могут отличаться.

Правило выбора строки каталога модуля при lookup по symbol (несколько строк на
symbol — варианты/преинженерия): cost > 0; если позиция дала class/rating —
фильтр по ним; среди остальных побеждает строка с БОЛЬШЕЙ ценой (согласовано с
приоритетом каталога DataLayer.get_equipment_catalog: «внутри одного приоритета
побеждает более дорогая»). Цена position['cost'] из готового фита (fit_engine)
приоритетнее lookup — это та же каталожная цена ed.db, разрешённая движком фита.

Контракт модуля: без Qt и без сети; IO — только чтение ed.db (mode=ro).
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field, replace
from pathlib import Path

from app import module_access
from app.paths import project_root

DEFAULT_DB_PATH = project_root() / "knowledge" / "ed.db"

# Уровни страховки для расчёта rebuy (живой дамп EDSY, AN2 п.8).
INSURANCE_LEVELS_PCT: tuple[float, ...] = (95.0, 96.3, 97.5)


def plural_positions(n: int) -> str:
    """«1 позиция / 2 позиции / 5 позиций» — единое склонение (этап 08, T9;
    используется fit_cost и fit_export одним патчем)."""
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return "%d позиция" % n
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "%d позиции" % n
    return "%d позиций" % n


def format_cr(value) -> str:
    """Целое CR с разделителями пробелов («12 345 678»); None — «—»."""
    if value is None:
        return "—"
    return "{:,}".format(int(value)).replace(",", " ")


@dataclass(frozen=True)
class FitCostResult:
    """Результат расчёта цены фита и rebuy.

    ship_cost_cr / total_fit_cr / rebuy_cr — None, если данные честно отсутствуют
    (корабль не найден в ed.db): выдумывать цены запрещено. modules_unknown_n —
    сколько позиций фита остались без каталожной цены (в суммы не взяты).
    summary — готовый текст сводки с ОБЯЗАТЕЛЬными пометками «[ОЦЕНКА]» и
    «каталожные цены»."""
    ship_id: str | None
    ship_name: str | None
    ship_cost_cr: int | None
    modules_cr: int
    modules_n: int
    modules_unknown_n: int
    total_fit_cr: int | None
    rebuy_cr: dict = field(default_factory=dict)   # уровень % -> CR (int) или None
    warnings: tuple = ()
    summary: str = ""
    # W1-J2 (обратно совместимо: старые поля не переименовывались, их читает
    # fit_compare.py:180 — total_fit_cr остаётся кредитной суммой):
    merc_coins_total: int | None = None       # сумма известных цен Merc Coins;
                                              # None, если нет Merc-позиций или
                                              # точное число хотя бы по одной не
                                              # известно (флаг — merc_coins_unknown_n)
    merc_coins_positions_n: int = 0           # сколько позиций покупаются за Merc Coins
    merc_coins_unknown_n: int = 0             # из них без точной цены в каталоге
    non_cr_positions: tuple = ()              # позиции НЕ за CR: {name, symbol, reason}


def _fmt_level(y: float) -> str:
    s = ("%.1f" % y).rstrip("0").rstrip(".")
    return s if "." in s else s + ".0"


def rebuy_by_insurance(total_fit_cr, levels=INSURANCE_LEVELS_PCT) -> dict:
    """{уровень %: rebuy CR} по формуле AN2 п.8: доля от (hull + модули).

    total_fit_cr — None/отрицательное -> все уровни None (честно «нет данных»)."""
    out: dict = {}
    for y in levels:
        if not isinstance(total_fit_cr, (int, float)) \
                or isinstance(total_fit_cr, bool) or total_fit_cr <= 0:
            out[float(y)] = None
        else:
            out[float(y)] = int(round(float(total_fit_cr) * float(y) / 100.0))
    return out


def _connect_ro(db_path) -> sqlite3.Connection | None:
    p = Path(db_path)
    if not p.is_file():
        return None
    try:
        return sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
    except sqlite3.Error:
        return None


def _ship_retail(con: sqlite3.Connection, ship_id: str):
    """(id, name, retail_cost_cr) по ships.id ИЛИ ships.name (регистронезависимо)."""
    rows = con.execute(
        "SELECT id, name, retail_cost_cr FROM ships "
        "WHERE lower(id) = lower(?) OR lower(name) = lower(?) LIMIT 1",
        (ship_id, ship_id)).fetchall()
    if not rows:
        return None
    sid, name, cost = rows[0]
    return (str(sid) if sid else None,
            str(name) if name else None,
            int(cost) if isinstance(cost, (int, float)) and cost >= 0 else None)


def _module_catalog_prices(con: sqlite3.Connection, symbol: str, cls=None, rating=None):
    """Каталожная информация модуля по symbol (lower) из ed.db modules.

    Возвращает (max_cost, merc_coin, is_cg):
    - max_cost — максимальная кредитная цена среди строк cost > 0 (старое
      правило DataLayer; при заданных cls/rating — фильтр по ним); None, если
      кредитных цен нет (не выдумывается);
    - merc_coin — каталожная цена в Merc Coins (extra_json.preEngineered
      availability='MercCoin' / mercCoin > 0; признак уровня symbol, без
      cls/rating-фильтра — преинженерия обычно отдельный символ), иначе None;
    - is_cg — extra_json указывает CG-награду (в обычной витрине за CR нет).

    Колонка extra_json читается только если она есть в схеме временной БД
    (PRAGMA table_info) — старые fixture-схемы без extra_json работают как прежде."""
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(modules)")}
    except sqlite3.Error:
        cols = set()
    has_extra = "extra_json" in cols
    sql = ("SELECT class, rating, cost" + (", extra_json" if has_extra else "") +
           " FROM modules WHERE symbol IS NOT NULL AND lower(symbol) = lower(?)")
    rows = con.execute(sql, (symbol,)).fetchall()
    max_cost = None
    merc_coin = None
    is_cg = False
    for row in rows:
        cls_v, rating_v, cost_v = row[0], row[1], row[2]
        ex = None
        if has_extra and len(row) > 3:
            raw = row[3]
            if isinstance(raw, dict):
                ex = raw
            elif isinstance(raw, str):
                try:
                    parsed = json.loads(raw)
                    ex = parsed if isinstance(parsed, dict) else None
                except (ValueError, TypeError):
                    ex = None
        info = module_access.classify_module({"symbol": symbol, "cost": cost_v,
                                              "extra": ex or {}})
        if info["kind"] == module_access.KIND_MERCOIN:
            if info["merc_coins"] is not None and (merc_coin is None
                                                   or info["merc_coins"] > merc_coin):
                merc_coin = info["merc_coins"]
        elif info["kind"] == module_access.KIND_CG:
            is_cg = True
        if not isinstance(cost_v, (int, float)) or isinstance(cost_v, bool) \
                or cost_v <= 0:
            continue
        if cls is not None and str(cls_v) != str(cls):
            continue
        if rating is not None and str(rating_v or "") != str(rating or ""):
            continue
        if max_cost is None or int(cost_v) > max_cost:
            max_cost = int(cost_v)
    return max_cost, merc_coin, is_cg


def compute_fit_cost(ship, positions, db_path=None) -> FitCostResult:
    """Цена комплекта фита (каталожные цены ed.db) + rebuy по трём уровням.

    ship — id или имя корабля (ships.id / ships.name, регистронезависимо) либо
    dict с ключами 'id'/'name' и, возможно, готовым 'retail_cost_cr'.
    positions — список позиций фита (формат fit_engine.build_fit: 'symbol',
    'fitted', 'cost', 'cls', 'rating', 'label'); позитация без 'fitted'
    считается входящей в фит; fitted=False — в суммы НЕ берётся (считается
    отдельно в modules_unknown_n и помечается).

    Порядок цены позиции: готовый position['cost'] (каталог fit_engine) ->
    lookup ed.db modules по symbol -> нет цены (честно, в sums не входит)."""
    db = Path(db_path) if db_path else DEFAULT_DB_PATH
    warnings: list[str] = []

    ship_id = ship_name = None
    ship_cost = None
    if isinstance(ship, dict):
        ship_id = str(ship.get("id") or "") or None
        ship_name = str(ship.get("name") or "") or None
        rc = ship.get("retail_cost_cr")
        if isinstance(rc, (int, float)) and not isinstance(rc, bool) and rc >= 0:
            ship_cost = int(rc)
    elif isinstance(ship, str) and ship.strip():
        ship_id = ship.strip()
    # (иначе ship=None — корпус не задан)

    positions = [p for p in (positions or []) if isinstance(p, dict)]
    fitted = [p for p in positions if p.get("fitted", True)]
    unfitted_n = len(positions) - len(fitted)
    if unfitted_n:
        # Этап 08 (T9/U3-9): раскрытое «позиц(ий)» + согласование числа
        warnings.append("%s фита %s (fitted=False) — в цену комплекта %s"
                        % (plural_positions(unfitted_n),
                           "не установлена" if unfitted_n == 1
                           else "не установлены",
                           "не включена" if unfitted_n == 1
                           else "не включены"))

    modules_cr = 0
    modules_n = 0
    modules_unknown_n = 0
    # W1-J2: позиции НЕ за CR (Merc Coins / CG / особый доступ / плейсхолдер /
    # cost=0 без причины) в кредитную сумму modules_cr НЕ входят
    merc_positions_n = 0
    merc_total_known = 0
    merc_unknown_n = 0
    non_cr: list[dict] = []
    con = _connect_ro(db)
    try:
        if con is not None and ship_id and ship_cost is None:
            hit = _ship_retail(con, ship_id)
            if hit is None and ship_name:
                hit = _ship_retail(con, ship_name)
            if hit is not None:
                ship_id = ship_id or hit[0]
                ship_name = ship_name or hit[1]
                ship_cost = hit[2]
            else:
                warnings.append("корабль '%s' не найден в ed.db ships — цена "
                                "корпуса неизвестна (не выдумывается)" % ship_id)
        elif con is None and ship_id:
            warnings.append("ed.db недоступна (%s) — цены из каталога не читаются" % db)

        def _probe(p):
            """Словарь-зонд для module_access.classify_module из позиции фита
            (формат fit_engine.build_fit: позиция + вложенный module-dict
            каталога с extra)."""
            mod = p.get("module") if isinstance(p.get("module"), dict) else {}
            return {
                "symbol": p.get("symbol") or mod.get("symbol"),
                "name": mod.get("name") or p.get("name"),
                "rating": p.get("rating") or mod.get("rating"),
                "cost": p.get("cost"),
                "extra": p.get("extra") or mod.get("extra") or p.get("extra_json"),
                "entitlement": p.get("entitlement") or mod.get("entitlement"),
                "ship_restriction": p.get("ship_restriction") or mod.get("ship_restriction"),
                "merc_coins_price": p.get("merc_coins_price") or mod.get("merc_coins_price"),
            }

        def _catalog(sym, p):
            if con is None or not sym:
                return (None, None, False)
            return _module_catalog_prices(con, str(sym), p.get("cls"), p.get("rating"))

        def _note_merc(val, name, sym):
            nonlocal merc_positions_n, merc_total_known, merc_unknown_n
            merc_positions_n += 1
            if val:
                merc_total_known += int(val)
            else:
                merc_unknown_n += 1
            non_cr.append({"name": name, "symbol": sym, "reason": "за Merc Coins"})

        for p in fitted:
            sym = p.get("symbol")
            mod = p.get("module") if isinstance(p.get("module"), dict) else {}
            name = str(p.get("label") or mod.get("name") or sym or "?")
            info = module_access.classify_module(_probe(p))
            if info["is_placeholder"]:
                # cost=0 плейсхолдера — НЕ валидная покупка: не «учтённая цена»
                modules_unknown_n += 1
                non_cr.append({"name": name, "symbol": sym,
                               "reason": "плейсхолдер каталога"})
                warnings.append("позиция '%s' — плейсхолдер каталога: цена не "
                                "учтена — проверьте доступность позиции" % name)
                continue
            kind = info["kind"]
            if kind == module_access.KIND_MERCOIN:
                mc_val = info["merc_coins"]
                if mc_val is None:
                    _, mc_val, _cg = _catalog(sym, p)
                _note_merc(mc_val, name, sym)
                continue
            if kind == module_access.KIND_CG:
                non_cr.append({"name": name, "symbol": sym,
                               "reason": "награда Community Goal (не за CR)"})
                continue
            if kind == module_access.KIND_REMOVED:
                non_cr.append({"name": name, "symbol": sym,
                               "reason": "снят с продажи (особый доступ)"})
                continue
            cost = p.get("cost")
            cost_num = isinstance(cost, (int, float)) and not isinstance(cost, bool)
            if cost_num and cost > 0:
                # цена уже разрешена движком фита из того же каталога ed.db
                modules_cr += int(cost)
                modules_n += 1
                continue
            if cost_num and cost == 0:
                # cost=0 без особой причины — не бесплатная валидная покупка
                _mc, _mc_val, _cg = _catalog(sym, p)
                if _mc_val:
                    _note_merc(_mc_val, name, sym)
                    continue
                if _cg:
                    non_cr.append({"name": name, "symbol": sym,
                                   "reason": "награда Community Goal (не за CR)"})
                    continue
                modules_unknown_n += 1
                non_cr.append({"name": name, "symbol": sym,
                               "reason": "цена не указана (cost=0)"})
                warnings.append("позиция '%s': цена не учтена — проверьте "
                                "доступность позиции (cost=0 без каталожной "
                                "цены)" % name)
                continue
            if not sym:
                modules_unknown_n += 1
                warnings.append("позиция '%s' без symbol и без цены — цена "
                                "не определена" % (p.get("label") or "?"))
                continue
            mc, mc_val, cg = _catalog(sym, p)
            if mc_val:
                _note_merc(mc_val, name, sym)
                continue
            if cg:
                non_cr.append({"name": name, "symbol": sym,
                               "reason": "награда Community Goal (не за CR)"})
                continue
            if mc is None:
                modules_unknown_n += 1
                warnings.append("каталожная цена модуля '%s' в ed.db modules "
                                "не найдена — в суммы не включена" % sym)
                continue
            modules_cr += mc
            modules_n += 1
    finally:
        if con is not None:
            con.close()

    total = None
    if ship_cost is not None:
        total = int(ship_cost) + int(modules_cr)
    if ship_cost is None and (modules_n or modules_unknown_n):
        warnings.append("полная цена комплекта не посчитана: нет каталожной цены "
                        "корпуса; rebuy по уровням страховки не рассчитан")

    rebuy = rebuy_by_insurance(total)
    merc_total = None
    if merc_positions_n and merc_unknown_n == 0:
        merc_total = int(merc_total_known)
    result = FitCostResult(
        ship_id=ship_id, ship_name=ship_name, ship_cost_cr=ship_cost,
        modules_cr=int(modules_cr), modules_n=modules_n,
        modules_unknown_n=modules_unknown_n, total_fit_cr=total,
        rebuy_cr=rebuy, warnings=tuple(warnings),
        merc_coins_total=merc_total,
        merc_coins_positions_n=int(merc_positions_n),
        merc_coins_unknown_n=int(merc_unknown_n),
        non_cr_positions=tuple(non_cr))
    return replace(result, summary=format_fit_cost_summary(result))


def format_fit_cost_summary(result: FitCostResult) -> str:
    """Текст сводки с ОБЯЗАТЕЛЬными пометками: «[ОЦЕНКА]» и «каталожные цены»
    (арбитраж 12 вердикта 06B). Пустой/безопасный результат — честное сообщение."""
    lines: list[str] = []
    if result.modules_n == 0 and result.modules_unknown_n == 0 \
            and result.ship_cost_cr is None:
        lines.append("Фит пуст или данные каталога недоступны — цена комплекта "
                     "не посчитана (каталожные цены ed.db).")
        return " ".join(lines)
    if result.total_fit_cr is not None:
        lines.append("Цена фита: %s CR (каталожные цены ed.db: корпус + модули; "
                     " НЕ станционные цены)." % format_cr(result.total_fit_cr))
    else:
        lines.append("Полная цена комплекта не посчитана: нет каталожной цены "
                     "корпуса в ed.db ships. Модули: %s CR из %d поз. "
                     "(каталожные цены ed.db); позиций без каталожной цены: %d."
                     % (format_cr(result.modules_cr), result.modules_n,
                        result.modules_unknown_n))
    rebuy_parts = []
    for y, cr in sorted(result.rebuy_cr.items()):
        lvl = _fmt_level(y)
        if cr is None:
            rebuy_parts.append("%s CR — нет данных (страховка %s%%)" % ("—", lvl))
        else:
            rebuy_parts.append("%s CR (страховка %s%%)" % (format_cr(cr), lvl))
    lines.append("Rebuy [ОЦЕНКА]: %s. Формула: доля от (корпус + модули) по "
                 "уровню страховки (дамп EDSY, AN2 п.8); расчётные величины — "
                 "[ОЦЕНКА], каталожные цены." % "; ".join(rebuy_parts))
    # W1-J2: отдельная строка кредитной суммы и раздельный вывод Merc Coins —
    # Y НИКОГДА не прибавляется к X; rebuy считается от кредитной части
    has_special = bool(result.merc_coins_positions_n or result.non_cr_positions)
    if has_special:
        lines.append("Стоимость модулей за кредиты (CR): %s CR."
                     % format_cr(result.modules_cr))
    if result.merc_coins_positions_n:
        if result.merc_coins_total is not None:
            lines.append("Дополнительно за Merc Coins: %s Merc Coins (для %s) — "
                         "не входит в сумму CR."
                         % (format_cr(result.merc_coins_total),
                            plural_positions(result.merc_coins_positions_n)))
        if result.merc_coins_unknown_n:
            lines.append("и ещё %s за Merc Coins (точная цена в Merc Coins в "
                         "каталоге не указана)"
                         % plural_positions(result.merc_coins_unknown_n))
    if result.non_cr_positions:
        detail = "; ".join("%s (%s)" % (d.get("name") or "?", d.get("reason"))
                           for d in result.non_cr_positions)
        lines.append("Не входят в сумму кредитов (покупка не за CR / особый "
                     "доступ): %s — %s"
                     % (plural_positions(len(result.non_cr_positions)), detail))
    if has_special:
        lines.append("rebuy [ОЦЕНКА] посчитан от кредитной части, не учитывает "
                     "стоимость модулей за спецвалюту.")
    if result.warnings:
        lines.extend("Примечание: %s" % w for w in result.warnings)
    return "\n".join(lines)