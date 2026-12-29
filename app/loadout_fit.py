"""Loadout как basis фита — «Мой корабль одним кликом» (06B, P1 №2, семантика (a)).

Маппинг символов установленного Loadout (последнее событие Loadout журнала игры)
-> ed.db (таблицы modules/ships, подключение mode=ro) и раскладка пресета через
fit_engine.build_fit с его `_consume_installed`: позиции пресета, совпавшие с
установленными модулями корабля журнала, помечаются «Уже стоит»; статусы ВЫКЛЮЧЕН
(On=false) и повреждён X% (Health<1.0) из журнала сохраняются (правило FIX-8/D10
вердикта — видимость статусов, арифметику fit_engine не меняем).

Чистый модуль: без Qt, без сети. Чужие файлы не правит: использует
equipment_engine.read_player_installed_loadout и fit_engine.build_fit как есть.

Публичный API для интегратора:
    build_loadout_basis(journal_dir=None, ship_symbol=None, db_path=None,
                        preset_key="laser_mining", fill_cargo=None,
                        include_keys=None) -> dict

Возвращаемый словарь (всегда, включая случаи ошибки):
    ok            — bool; True только когда basis построен;
    message       — человекочитаемое пояснение (при ok=False — честная причина);
    ship_symbol   — id корабля журнала (ships.id ed.db, нижний регистр) или None;
    ship_name     — имя корабля из ed.db (fallback — ShipName журнала) или None;
    preset_key    — ключ использованного пресета;
    basis_rows    — список позиций «Уже стоит»:
                    {"position": подпись позиции пресета, "symbol": символ модуля,
                     "name": имя модуля, "slot_label": слот раскладки,
                     "status": "Уже стоит[ (ВЫКЛЮЧЕН)][ (повреждён X%)]",
                     "on": bool|None, "health": float|None};
    summary       — «X из Y позиций уже стоит» (X = basis_rows,
                    Y = все позиции раскладки) или None при ok=False;
    positions_total — всего позиций раскладки (int) или 0;
    installed_total — количество установленных модулей в Loadout (int) или 0;
    mismatches    — честный список несопоставленного, без выдумок:
                    {"kind": "module"|"ship", "symbol": ..., "name": ...,
                     "reason": ...}; kind="ship" — корабль журнала отличается
                    от выбранного в комбо (ship_symbol); kind="module" —
                    установленный модуль не совпал ни с одной позицией раскладки;
    warnings      — список текстовых предупреждений (напр. стандартные модули).

ship_symbol — корабль, выбранный в комбо UI на момент нажатия кнопки (ships.id).
basis ВСЕГДА строится по кораблю журнала Loadout (семантика (a): кнопка
переключает комбо на корабль журнала); ship_symbol нужен только для честной
сверки «корабль журнала ≠ выбранный» — расхождение уходит в mismatches
(kind="ship") и warnings.

preset_key — текущий пресет вкладки фита (по умолчанию "laser_mining" — дефолт
комбо пресетов); fill_cargo/include_keys передаются в fit_engine.build_fit
(None = поведение пресета/фит-движка по умолчанию).
"""
from __future__ import annotations

import json
import sqlite3
from collections import Counter
from pathlib import Path

from app import equipment_engine, fit_engine
from app.data_layer import DataLayer, DataLayerError

# Честное сообщение для случая «в журнале нет события Loadout» (карточка P1 №2).
NO_LOADOUT_MESSAGE = "Loadout не найден в журнале игры"


def _default_db_path() -> Path:
    """Путь к ed.db по умолчанию (knowledge/ed.db проекта) — для прямого ro-чтения
    таблицы modules (маппинг символов). DataLayer при db_path=None берёт тот же."""
    from app.paths import project_root
    return project_root() / "knowledge" / "ed.db"


def _module_symbol_map(db_path: Path) -> dict:
    """lower(symbol) -> {"name", "category", "grp"} по таблице modules ed.db
    (подключение mode=ro — запись на уровне URI невозможна, паттерн
    equipment_engine.rarity_marks_by_symbol). Приоритет записям БЕЗ
    extra_json.preEngineered (та же дедупликация, что у каталога data_layer FIX-3).
    При недоступной БД — пустой словарь (вызывающий обработает как ok=False)."""
    out: dict = {}
    con = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        for sym, name, category, grp, ex_j in con.execute(
                "SELECT symbol, name, category, grp, extra_json FROM modules "
                "WHERE symbol IS NOT NULL AND name IS NOT NULL"):
            key = str(sym).strip().lower()
            if not key:
                continue
            preeng = False
            if ex_j:
                try:
                    ex = json.loads(ex_j)
                    preeng = isinstance(ex, dict) and bool(ex.get("preEngineered"))
                except (ValueError, TypeError):
                    preeng = False
            rec = {"name": str(name), "category": str(category or ""),
                   "grp": str(grp or "")}
            prev = out.get(key)
            if prev is None or (not preeng and prev.get("_preeng")):
                rec["_preeng"] = preeng
                out[key] = rec
    finally:
        con.close()
    for rec in out.values():
        rec.pop("_preeng", None)
    return out


def _status_suffix(detail: dict | None) -> str:
    """Хвост статуса «Уже стоит» по On/Health модуля из Loadout — те же правила,
    что у вкладки фита (window._ft_installed_status_suffix, FIX-8/D10):
    «(ВЫКЛЮЧЕН)» при On=false, «(повреждён X%)» при Health<1.0."""
    if not detail:
        return ""
    parts = []
    if detail.get("on") is False:
        parts.append("ВЫКЛЮЧЕН")
    h = detail.get("health")
    if isinstance(h, (int, float)) and h < 1.0:
        parts.append("повреждён %d%%" % int(round((1.0 - float(h)) * 100)))
    return (" (%s)" % "; ".join(parts)) if parts else ""


def build_loadout_basis(journal_dir=None, ship_symbol=None, db_path=None,
                        preset_key: str = "laser_mining",
                        fill_cargo: bool | None = None,
                        include_keys: set | None = None) -> dict:
    """Basis фита по последнему Loadout журнала игры (карточка P1 №2, семантика (a)).

    Установленные модули становятся basis: позиции пресета, совпавшие с Loadout
    корабля журнала, помечаются «Уже стоит» со статусами ВЫКЛЮЧЕН/повреждён;
    пресет остаётся выбираемым рядом (этот модуль его не меняет и не мутирует).
    Все установленные модули, не совпавшие с раскладкой, уходят в mismatches
    честным списком с причинами (нет в ed.db / отсутствует в пресете / не заняла
    слота раскладка). Ошибки — ok=False с честным сообщением, без исключений.
    """
    empty = {
        "ok": False, "message": "", "ship_symbol": None, "ship_name": None,
        "preset_key": preset_key, "basis_rows": [], "summary": None,
        "positions_total": 0, "installed_total": 0, "mismatches": [],
        "warnings": [],
    }

    # 1. Последнее событие Loadout из журнала (существующий читатель).
    try:
        ld = equipment_engine.read_player_installed_loadout(journal_dir=journal_dir)
    except OSError as exc:
        empty["message"] = "Журнал игры недоступен: %s" % exc
        return empty
    if not ld:
        empty["message"] = NO_LOADOUT_MESSAGE
        return empty
    ship_id = str(ld.get("ship_id") or "").strip().lower()
    if not ship_id:
        empty["message"] = ("событие Loadout журнала без поля Ship — "
                            "корабль игрока определить нельзя")
        return empty
    installed_items = [str(s) for s in (ld.get("item_list") or [])]
    empty["installed_total"] = len(installed_items)

    # 2. Пресет — валидируем до обращения к БД.
    spec = fit_engine.PRESETS.get(preset_key)
    if spec is None:
        empty["message"] = "неизвестный пресет фита: %s" % preset_key
        return empty

    # 3. ed.db: каталог кораблей/модулей (DataLayer, mode=ro) + symbol->имя/группа.
    try:
        dl = DataLayer(db_path=db_path) if db_path is not None else DataLayer()
        cat = dl.get_equipment_catalog()
    except (DataLayerError, OSError, sqlite3.Error) as exc:
        empty["message"] = "ed.db недоступна: %s" % exc
        return empty
    ship = None
    for s in cat.get("ships") or []:
        if str(s.get("id") or "").lower() == ship_id or \
                str(s.get("journal_symbol") or "").lower() == ship_id:
            ship = s
            break
    if ship is None:
        empty["message"] = ("корабль журнала «%s» не найден в ed.db (таблица ships) — "
                            "basis по его Loadout построить нельзя"
                            % (ld.get("ship_label") or ship_id))
        return empty
    empty["ship_symbol"] = str(ship.get("id") or ship_id).lower()
    empty["ship_name"] = str(ship.get("name") or ld.get("ship_label") or ship_id)

    db_path_resolved = Path(db_path) if db_path is not None else _default_db_path()
    try:
        sym_map = _module_symbol_map(db_path_resolved)
    except (OSError, sqlite3.Error) as exc:
        empty["message"] = "таблица modules ed.db недоступна: %s" % exc
        return empty

    # 4. Раскладка пресета по слотам корабля журнала с установленными модулями
    # (fit_engine.build_fit + его _consume_installed: позиции «Уже стоит»).
    try:
        res = fit_engine.build_fit(
            preset_key, ship, cat.get("modules") or [],
            installed_items=installed_items, player_ship_id=ship_id,
            player_ship_label=ld.get("ship_label") or empty["ship_name"],
            fill_cargo=fill_cargo, include_keys=include_keys)
    except (ValueError, KeyError, TypeError) as exc:
        empty["message"] = "раскладка пресета не построена: %s" % exc
        return empty

    # 5. Позиции «Уже стоит» + статусы On/Health (потребление экземпляров —
    # в порядке позиций и по символу, как Counter fit_engine).
    det_pool: dict = {}
    for d in ld.get("items_detail") or []:
        det_pool.setdefault(str(d.get("item") or "").lower(), []).append(d)
    basis_rows = []
    consumed = Counter()
    for p in res.get("positions") or []:
        if p.get("installed") is not True:
            continue
        sym = str(p.get("symbol") or "").lower()
        consumed[sym] += 1
        lst = det_pool.get(sym) or []
        d = lst.pop(0) if lst else None
        status = "Уже стоит" + _status_suffix(d)
        basis_rows.append({
            "position": p.get("label") or "",
            "symbol": sym,
            "name": str((p.get("module") or {}).get("name") or sym),
            "slot_label": p.get("slot_label") or "",
            "status": status,
            "on": (d or {}).get("on"),
            "health": (d or {}).get("health"),
        })
    empty["basis_rows"] = basis_rows
    empty["positions_total"] = len(res.get("positions") or [])
    empty["summary"] = "%d из %d позиций уже стоит" % (
        len(basis_rows), empty["positions_total"])
    empty["preset_key"] = preset_key

    # 6. Mismatches: установленные модули, не совпавшие с раскладкой (честно,
    # мультимножеством — повторные модули засчитываются поштучно).
    leftover = Counter(str(s).lower() for s in installed_items)
    for sym, n in consumed.items():
        leftover[sym] = max(0, leftover[sym] - n)
    spec_items = spec.get("items") or []
    all_grps = {str(sp.get("grp") or "") for sp in spec_items}
    active_grps = set()
    for sp in spec_items:
        included = ((include_keys is None and sp.get("default_on", True))
                    or (include_keys is not None and sp.get("key") in include_keys))
        if included:
            active_grps.add(str(sp.get("grp") or ""))
    # Добивка трюмами (fill_cargo) добавляет позиции группы 'cr' вне spec items —
    # без этой поправки Cargo Rack ошибочно попадал бы в «отсутствует в пресете».
    fc_active = bool(spec.get("fill_cargo_default", False) if fill_cargo is None
                     else fill_cargo)
    if fc_active:
        all_grps.add("cr")
        active_grps.add("cr")
    std_count = 0
    for sym, n in sorted(leftover.items()):
        if n <= 0:
            continue
        rec = sym_map.get(sym)
        if rec is None:
            reason = "нет в локальном каталоге (модуль с таким символом не найден)"
        elif rec.get("category") == "standard":
            # стандартное оснащение корабля (энергия/тяги/FSD и т.п.) — не позиция
            # фита; в mismatches не дублируем, но честно считаем в warnings.
            std_count += n
            continue
        elif rec.get("grp") not in all_grps:
            reason = "отсутствует в пресете «%s»" % spec.get("title")
        elif rec.get("grp") not in active_grps:
            reason = ("позиция пресета группы %s выключена в текущей конфигурации "
                      "(снята галочкой/по умолчанию)" % rec.get("grp"))
        else:
            reason = ("модуль есть в локальном каталоге и в пуле пресета, но "
                      "раскладка не заняла его слот (нет свободного совместимого "
                      "слота под эту позицию)")
        empty["mismatches"].append({
            "kind": "module", "symbol": sym,
            "name": (rec or {}).get("name") or sym,
            "reason": reason + (" ×%d" % n if n > 1 else ""),
        })
    if std_count:
        empty["warnings"].append(
            "В Loadout также есть стандартные модули корабля (категория standard: "
            "энергия, тяги и т.п.) — %d шт.; они не входят в позиции фита и в "
            "сверку «Уже стоит» не попадают." % std_count)

    # 7. Честная сверка: корабль журнала ≠ корабль, выбранный в комбо UI.
    sel = str(ship_symbol or "").strip().lower()
    if sel and sel != ship_id:
        sel_name = None
        for s in cat.get("ships") or []:
            if str(s.get("id") or "").lower() == sel:
                sel_name = str(s.get("name") or sel)
                break
        empty["mismatches"].append({
            "kind": "ship", "symbol": sel, "name": sel_name or sel,
            "reason": ("выбран для фита другой корабль: basis построен по кораблю "
                       "журнала Loadout «%s» — комбо корабля нужно переключить на него"
                       % empty["ship_name"]),
        })
        empty["warnings"].append(
            "Корабль журнала Loadout (%s) отличается от выбранного в комбо (%s)."
            % (empty["ship_name"], sel_name or sel))

    empty["ok"] = True
    empty["message"] = ("basis по последнему Loadout журнала: %s, пресет «%s»"
                        % (empty["ship_name"], spec.get("title")))
    return empty