"""app/fit_tier_steps.py — строки сравнения ступеней фита: «с нуля» и «докупка
к моему кораблю» (заказ W2-J1, волна 2, instructions/2027-01-02-fit-tiers/
WAVE-2.md §1.1).

Чистый модуль: без Qt, без сети. Каталогные цены — только через существующие
app/fit_cost.compute_fit_cost (ed.db mode=ro) и классификацию доступа
app/module_access.classify_module. Модуль НЕ строит тиры сам (принимает готовый
tier_list) и НЕ импортирует fit_tier_engineering.

Контракт:

    build_tier_comparison_rows(current_positions, current_loadout_items,
                               tier_list, *, mode="zero", key_metric_name=None,
                               ship=None, loadout_ship=None, db_path=None) -> dict

Параметры:
- current_positions — позиции текущего корабля игрока в формате позиций
  fit_engine.build_fit (список dict с ключами 'key', 'label', 'symbol',
  'fitted', 'cost', 'module', ...); None/пусто — строка «Ваш корабль сейчас»
  не строится;
- current_loadout_items — мультимножество модулей из события Loadout журнала:
  список строк-символов или словарей {"Item": <symbol>} (тесты передают
  канарейки напрямую; реальный журнал здесь НЕ читается — вызывающая сторона
  передаёт список, например из equipment_engine.read_player_installed_loadout
  ('item_list')); пустой список/None — Loadout считается НЕдоступным
  (topup_available=False, topup_cr=None, это НЕ «0 CR докупки»);
- tier_list — список готовых словарей ступеней (формат fit_tiers.build_stock_tiers:
  'tier', 'title_ru', 'positions' в формате позиций fit_engine, 'metrics' с
  ключевой метрикой цели, возможные 'warnings'/'errors');
- mode — "zero": стоимость модульного комплекта «с нуля» (единая база
  сравнения для строки «Ваш корабль сейчас» и всех ступеней — цена КОРПУСА
  никуда не включается, игрок уже владеет кораблём); "topup": дополнительно
  к каждой ступени — докупка к текущему Loadout игрока (мультимножество по
  symbol: покупать max(0, needed_count - owned_count) экземпляров);
- key_metric_name — ключ метрики в metrics ступеней для дельт (None — метрика
  'target_metric', если она есть);
- ship / loadout_ship — целевой корпус (id/имя) и корпус из журнала Loadout:
  если оба заданы и различаются — явное предупреждение о другом корпусе и
  расчёт только по совпавшим symbol-модулям с оговоркой про слоты;
- db_path — путь к ed.db для compute_fit_cost (None — путь проекта по умолчанию).

Факт о ключе символа позиции (сверено по коду app/fit_engine.py:700-735 и
app/fit_tiers.py:360-386): символ модуля лежит в верхнеуровневом ключе
`position['symbol']` (дублируется в `position['module']['symbol']`); у
неустановленной позиции symbol=None — в докупку и цену она не берётся.

Формат позиций плана закупки (сверено по equipment_engine.plan_shopping —
app/equipment_engine.py:705-714, и подвкладке «2. План закупки» —
app/window.py:16148-16160 _ft_positions_to_buy): список dict
`[{"pos_key", "label", "symbol", "cost"}, ...]` — ОДНА запись на каждую
покупаемую позицию/единицу; повторяющиеся записи одной позиции должны иметь
РАЗЛИЧНЫЕ pos_key (план снимает закрытые записи по pos_key —
app/equipment_engine.py:852-853). collect_topup_shopping_positions возвращает
ровно этот формат (плюс поле 'currency' для разделения CR и Merc Coins);
сетевых поисков станций внутри модуля НЕТ — их делает существующий план
закупки/«Где купить» по явному клику пользователя.
"""
from __future__ import annotations

from collections import Counter

from app import fit_cost, module_access

# Честные подписи (DOD W2-J1 §2-3)
STEP_NOTE_BUYBACK = ("переходы считаются по докупке модулей без зачёта выручки "
                     "от продажи заменяемых старых модулей — без учёта выкупа "
                     "старых модулей при продаже")
TOPUP_ZERO_NOTE = "модульный комплект уже стоит — докупка 0 CR"
TOPUP_UNAVAILABLE_NOTE = ("недоступно — не найден Loadout для этого корабля "
                          "(topup_cr=None, это НЕ «0 CR докупки»)")
PARTIAL_PRICE_NOTE = "по известным ценам [ОЦЕНКА]"
CROSS_HULL_SLOTS_NOTE = (
    "перестановка совпадающих модулей между корпусами допускается только если "
    "они физически ставятся в слоты целевого корабля — часть модулей может не "
    "подойти по слотам")


def _symbol_of(pos: dict) -> str | None:
    """Ключ символа позиции fit_engine: position['symbol'] (fallback
    position['module']['symbol']); None для неустановленной позиции."""
    sym = pos.get("symbol")
    if sym is None and isinstance(pos.get("module"), dict):
        sym = pos["module"].get("symbol")
    sym = str(sym or "").strip().lower()
    return sym or None


def _fitted(positions) -> list[dict]:
    return [p for p in (positions or [])
            if isinstance(p, dict) and p.get("fitted", True)]


def _owned_counter(items) -> Counter:
    """Мультимножество установленных модулей: список строк-символов или
    словарей {"Item": ...} (формат события Loadout журнала) -> Counter
    lower-символов с сохранением повторов."""
    cnt: Counter = Counter()
    for it in items or []:
        if isinstance(it, dict):
            sym = it.get("Item") or it.get("item") or it.get("symbol")
        else:
            sym = it
        sym = str(sym or "").strip().lower()
        if sym:
            cnt[sym] += 1
    return cnt


def _positions_counter(positions) -> Counter:
    cnt: Counter = Counter()
    for p in _fitted(positions):
        s = _symbol_of(p)
        if s:
            cnt[s] += 1
    return cnt


def _classify(pos: dict) -> dict:
    """Зонд module_access.classify_module из позиции фита (тот же набор полей,
    что в fit_cost.compute_fit_cost._probe): позиция + вложенный module-dict
    каталога с extra."""
    mod = pos.get("module") if isinstance(pos.get("module"), dict) else {}
    return module_access.classify_module({
        "symbol": pos.get("symbol") or mod.get("symbol"),
        "name": pos.get("label") or mod.get("name"),
        "rating": pos.get("rating") or mod.get("rating"),
        "cost": pos.get("cost"),
        "extra": pos.get("extra") or mod.get("extra"),
        "entitlement": pos.get("entitlement") or mod.get("entitlement"),
        "ship_restriction": pos.get("ship_restriction")
        or mod.get("ship_restriction"),
        "merc_coins_price": pos.get("merc_coins_price")
        or mod.get("merc_coins_price"),
    })


def _unit_price_cr(pos: dict, db_path) -> int | None:
    """CR-цена одной единицы позиции: готовый position['cost'] (каталог
    fit_engine/fit_tiers — та же ed.db) приоритетнее, иначе каталожный lookup через
    compute_fit_cost; None — цена честно неизвестна (в суммы не берётся)."""
    cost = pos.get("cost")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost > 0:
        return int(cost)
    res = fit_cost.compute_fit_cost(None, [pos], db_path=db_path)
    if res.modules_n == 1 and res.modules_cr and res.modules_cr > 0:
        return int(res.modules_cr)
    return None


def _unit_merc_coins(pos: dict, db_path) -> int | None:
    """Цена одной Merc-единицы в Merc Coins (классификация extra, иначе
    каталог ed.db через compute_fit_cost); None — точная цена неизвестна."""
    info = _classify(pos)
    if info.get("merc_coins") is not None:
        return int(info["merc_coins"])
    res = fit_cost.compute_fit_cost(None, [pos], db_path=db_path)
    if res.merc_coins_total:
        return int(res.merc_coins_total)
    return None


def _zero_cost(positions, db_path) -> dict:
    """Стоимость модульного комплекта «с нуля» (единая база сравнения):
    compute_fit_cost без корпуса — в базу НЕ входит цена корпуса."""
    res = fit_cost.compute_fit_cost(None, positions, db_path=db_path)
    partial = res.modules_unknown_n > 0
    return {
        "cost_cr": int(res.modules_cr),
        "merc_coins_total": res.merc_coins_total,
        "cost_partial": partial,
        "row_warnings": [str(w) for w in (res.warnings or ())],
    }


def _compute_topup(positions, owned_counter: Counter, db_path) -> dict:
    """Докупка к множеству `owned_counter` (Counter lower-символов): для каждой
    установленной позиции ступени, пока есть совпадающий экземпляр в
    множестве, позиция считается «уже есть»; остальные докупаются поштучно.
    CR и Merc Coins НИКОГДА не смешиваются: Merc-позиции — отдельная сумма
    (или None при неизвестной цене хотя бы одной), CG/REMOVED/плейсхолдер —
    не в кредитную докупку, с честными пометками."""
    owned = Counter(owned_counter)
    cr_total = 0
    merc_total = 0
    merc_unknown_n = 0
    unknown_n = 0
    units_n = 0
    items: list[dict] = []
    notes: list[str] = []
    index: dict = {}
    for pos in _fitted(positions):
        sym = _symbol_of(pos)
        if sym is None:
            continue
        if owned.get(sym, 0) > 0:
            owned[sym] -= 1
            continue
        mod = pos.get("module") if isinstance(pos.get("module"), dict) else {}
        label = str(pos.get("label") or mod.get("name") or sym)
        info = _classify(pos)
        kind = info.get("kind")
        price = None
        coins = None
        if info.get("is_placeholder"):
            unknown_n += 1
            continue
        if kind == module_access.KIND_MERCOIN:
            coins = _unit_merc_coins(pos, db_path)
            if coins is None:
                merc_unknown_n += 1
            else:
                merc_total += coins
            key = ("merc", sym, label, coins)
        elif kind in (module_access.KIND_CG, module_access.KIND_REMOVED):
            notes.append("%s — %s: в докупку за CR не входит"
                         % (label, info.get("label_ru") or kind))
            continue
        else:
            price = _unit_price_cr(pos, db_path)
            if price is None:
                unknown_n += 1
                continue
            cr_total += price
            key = ("cr", sym, label, price)
        units_n += 1
        entry = index.get(key)
        if entry is None:
            entry = {"symbol": sym, "label": label, "qty": 0,
                     "currency": "MERCOIN" if key[0] == "merc" else "CR",
                     "unit_price_cr": price, "merc_coins": coins, "keys": []}
            index[key] = entry
            items.append(entry)
        entry["qty"] += 1
        entry["keys"].append(str(pos.get("key") or sym))
    if merc_unknown_n:
        notes.append("точная цена в Merc Coins в каталоге не указана для %s — "
                     "сумма Merc Coins неполная" % fit_cost.plural_positions(merc_unknown_n))
    partial = unknown_n > 0
    if partial:
        notes.append(PARTIAL_PRICE_NOTE + ": %s позиций докупки без каталожной "
                     "цены — в CR-сумму не взяты" % fit_cost.plural_positions(unknown_n))
    note = None
    if merc_unknown_n == 0 and not partial and cr_total == 0 and units_n == 0:
        note = TOPUP_ZERO_NOTE
    elif notes:
        note = "; ".join(notes)
    return {"cr": cr_total, "units_n": units_n, "items": items,
            "merc_coins": None if merc_unknown_n else merc_total,
            "merc_unknown_n": merc_unknown_n, "partial": partial,
            "note": note, "notes": notes}


def _metric_value(metrics: dict, key_metric_name: str | None):
    """Значение ключевой метрики ступени (float/int) или None, если метрики
    нет/она не числовая. key_metric_name=None — метрика 'target_metric'."""
    if not isinstance(metrics, dict):
        return None
    v = metrics.get(key_metric_name) if key_metric_name else \
        metrics.get("target_metric")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return v


def build_tier_comparison_rows(current_positions, current_loadout_items,
                               tier_list, *, mode="zero", key_metric_name=None,
                               ship=None, loadout_ship=None, db_path=None) -> dict:
    """Строки сравнения ступеней фита. Сигнатура и параметры — в docstring
    модуля (контракт W2-J1). Порядок строк результата: [«Ваш корабль сейчас»
    (если current_positions передан и непуст), ступень T0, T1, T2, далее
    переданные ступени в порядке tier_list].

    Поля каждой строки:
    - row_key/title/tier/is_current/positions — что это за строка;
    - cost_cr — цена модульного комплекта «с нуля» (режим базы сравнения;
      корпус в базу НЕ входит), merc_coins_total — сумма Merc Coins отдельно
      (None, если точная цена неизвестна хотя бы у одной Merc-позиции),
      cost_partial=True при неполных ценах + cost_note «по известным ценам
      [ОЦЕНКА]»;
    - topup_available/topup_cr/topup_merc_coins/topup_items/topup_note —
      докупка к Loadout игрока (режим "topup"; None/[] при недоступном
      Loadout — НЕ «0 CR»): topup_items — [{symbol, label, qty, currency,
      unit_price_cr, merc_coins, keys}] с количеством к покупке и ценой
      единицы; topup_partial — флаг неполных цен докупки;
    - delta_step_cost_cr/delta_step_merc_coins/delta_step_positions_n/
      delta_step_note — цена перехода между СОСЕДНИМИ комплектами (сколько
      докупить из предыдущей строки/ступени в эту, тем же мультимножеством;
      с честной подписью «без учёта выкупа старых модулей при продаже»);
    - metric_value/delta_metric/delta_metric_pct — дельта ключевой метрики и
      процент (предыдущая метрика = 0 → процент None, без падения);
    - warnings — построчные предупреждения.

    Возврат: {"mode", "rows", "topup_available", "key_metric_name", "warnings"}.
    Сетевых вызовов нет."""
    if mode not in ("zero", "topup"):
        raise ValueError('mode должен быть "zero" или "topup", получено: %r'
                         % (mode,))
    tiers = [t for t in (tier_list or []) if isinstance(t, dict)]
    cur_pos = [p for p in (current_positions or []) if isinstance(p, dict)]
    warnings: list[str] = []

    loadout_items = current_loadout_items or []
    loadout_available = bool(_owned_counter(loadout_items))
    if mode == "topup" and not loadout_available:
        warnings.append(TOPUP_UNAVAILABLE_NOTE)

    ship_s = str(ship or "").strip().lower() or None
    load_ship_s = str(loadout_ship or "").strip().lower() or None
    cross_hull = (mode == "topup" and loadout_available
                  and ship_s and load_ship_s and ship_s != load_ship_s)
    if cross_hull:
        warnings.append(
            "последний Loadout журнала относится к кораблю «%s», а расчёт для "
            "«%s» — докупка рассчитана только по совпадающим symbol-модулям: "
            "%s" % (load_ship_s, ship_s, CROSS_HULL_SLOTS_NOTE))

    rows: list[dict] = []
    prev_positions = None
    prev_metric = None

    if cur_pos:
        zc = _zero_cost(cur_pos, db_path)
        rows.append({
            "row_key": "current", "title": "Ваш корабль сейчас", "tier": None,
            "is_current": True, "positions": cur_pos,
            "cost_cr": zc["cost_cr"], "merc_coins_total": zc["merc_coins_total"],
            "cost_partial": zc["cost_partial"],
            "cost_note": PARTIAL_PRICE_NOTE if zc["cost_partial"] else None,
            "topup_available": False, "topup_cr": None,
            "topup_merc_coins": None, "topup_items": [], "topup_note": None,
            "topup_partial": False,
            "delta_step_cost_cr": None, "delta_step_merc_coins": None,
            "delta_step_positions_n": None, "delta_step_note": None,
            "metric_value": None, "delta_metric": None, "delta_metric_pct": None,
            "warnings": list(zc["row_warnings"]),
        })
        prev_positions = cur_pos

    for tier in tiers:
        positions = tier.get("positions") or []
        metrics = tier.get("metrics") if isinstance(tier.get("metrics"), dict) \
            else {}
        zc = _zero_cost(positions, db_path)
        mv = _metric_value(metrics, key_metric_name)
        row = {
            "row_key": str(tier.get("tier")
                           or tier.get("title_ru") or ("row%d" % len(rows))),
            "title": str(tier.get("title_ru") or tier.get("tier") or "—"),
            "tier": tier.get("tier"), "is_current": False,
            "positions": positions, "metrics": metrics,
            "cost_cr": zc["cost_cr"], "merc_coins_total": zc["merc_coins_total"],
            "cost_partial": zc["cost_partial"],
            "cost_note": PARTIAL_PRICE_NOTE if zc["cost_partial"] else None,
            "metric_value": mv,
            "warnings": [str(w) for w in (tier.get("warnings") or [])],
        }
        row["warnings"].extend(zc["row_warnings"])

        if mode == "topup" and loadout_available:
            tu = _compute_topup(positions, _owned_counter(loadout_items),
                                db_path)
            if cross_hull:
                tu_notes = [CROSS_HULL_SLOTS_NOTE] + tu["notes"]
                tu_note = "; ".join(tu_notes)
            else:
                tu_note = tu["note"]
            row.update({"topup_available": True, "topup_cr": tu["cr"],
                        "topup_merc_coins": tu["merc_coins"],
                        "topup_items": tu["items"], "topup_note": tu_note,
                        "topup_partial": tu["partial"]})
        else:
            row.update({"topup_available": False, "topup_cr": None,
                        "topup_merc_coins": None, "topup_items": [],
                        "topup_note": TOPUP_UNAVAILABLE_NOTE
                        if mode == "topup" else None,
                        "topup_partial": False})

        if prev_positions is not None:
            ds = _compute_topup(positions,
                                _positions_counter(prev_positions), db_path)
            row["delta_step_cost_cr"] = ds["cr"]
            row["delta_step_merc_coins"] = ds["merc_coins"]
            row["delta_step_positions_n"] = ds["units_n"]
            if ds["units_n"] == 0:
                row["delta_step_note"] = (
                    "переход к предыдущей ступени: докупка не требуется — "
                    "модули предыдущей ступени покрывают этот комплект. "
                    + STEP_NOTE_BUYBACK)
            else:
                row["delta_step_note"] = (
                    "переход к предыдущей ступени: докупка %s. %s"
                    % (fit_cost.plural_positions(ds["units_n"]),
                       STEP_NOTE_BUYBACK))
        else:
            row["delta_step_cost_cr"] = None
            row["delta_step_merc_coins"] = None
            row["delta_step_positions_n"] = None
            row["delta_step_note"] = None

        if prev_metric is not None and mv is not None:
            row["delta_metric"] = mv - prev_metric
            row["delta_metric_pct"] = (
                round(100.0 * (mv - prev_metric) / prev_metric, 1)
                if prev_metric > 0 else None)
        else:
            row["delta_metric"] = None
            row["delta_metric_pct"] = None

        rows.append(row)
        prev_positions = positions
        prev_metric = mv

    return {"mode": mode, "rows": rows,
            "topup_available": bool(loadout_available and mode == "topup"),
            "key_metric_name": key_metric_name, "warnings": warnings}


def collect_topup_shopping_positions(row) -> list[dict]:
    """Позиции на ПОКУПКУ для существующего плана закупки («2. План закупки»,
    app/window.py:16148-16160; equipment_engine.plan_shopping —
    app/equipment_engine.py:705-714).

    Формат возврата совместим с plan_shopping: [{"pos_key", "label", "symbol",
    "cost", "currency"}] — ОДНА запись на каждую недостающую единицу (qty из
    topup_items размножается поштучно); pos_key каждой записи уникален (план
    снимает закрытые записи по pos_key — app/equipment_engine.py:852-853):
    для повторных единиц оригинального ключа позиции недостаточно, поэтому
    дубли получили суффикс «#2», «#3»... cost — цена единицы в CR (None у
    записей currency="MERCOIN": Merc Coins НИКОГДА не прибавляются к CR —
    для кредитного плана такие записи нужно исключить, либо передать плану
    catalog_merc_by_symbol, и plan_shopping сам исключит Merc-символы).

    Сетевые поиски станций здесь НЕ выполняются — их делает существующий план
    закупки/«Где купить» по явному клику пользователя."""
    out: list[dict] = []
    for item in (row or {}).get("topup_items") or []:
        if not isinstance(item, dict):
            continue
        currency = str(item.get("currency") or "CR")
        keys = [str(k) for k in (item.get("keys") or []) if str(k)]
        qty = int(item.get("qty") or 0)
        for i in range(qty):
            if i < len(keys):
                pos_key = keys[i]
            else:
                base = keys[0] if keys else str(item.get("symbol") or "?")
                pos_key = "%s#%d" % (base, i + 1)
            out.append({"pos_key": pos_key,
                        "label": item.get("label") or item.get("symbol"),
                        "symbol": item.get("symbol"),
                        "cost": item.get("unit_price_cr")
                        if currency == "CR" else None,
                        "currency": currency})
    return out