"""app/fit_tiers.py — стоковые тиры T0–T2 под пресеты фита (заказ W1-J5,
instructions/2027-01-02-fit-tiers/NIGHT-GOAL-INSTRUCTION.md §4.5, волна 2027-01-02).

Чистый модуль: без Qt и без сети. Данные — только knowledge/ed.db в режиме
чтения (mode=ro) через DataLayer (тот же путь каталога, что у fit_engine:
«сначала профиль, репозиторий-fallback» — путь пользовательского профиля НЕ
хардкодится) и локальные данные coriolis для дальности прыжка
(app/jump_range.py — существующий расчёт проекта, формула FSD не выдумывается).

Модель тиров НЕ подменяет и НЕ переписывает fit_engine.PRESETS: пресет задаёт
состав обязательных целевых позиций (items с default_on=True), а тир меняет
стратегию выбора класса/рейтинга/качества/монтажа модулей внутри ограничений
слотов корабля (готовые правила fit_engine: «модуль <= слота», slot_meta
eligible restricted-слотов FIX-1/FIX-2, исключение плейсхолдеров):
- T0 «бюджетный сток»: минимальный допустимый класс позиции, самый дешёвый
  вариант (нижние рейтинги сервисных слотов). При budget_cr=None жёсткого
  потолка НЕТ — проверка бюджета вступает только при явном budget_cr (никаких
  магических констант «бюджет = N млн для всех кораблей»);
- T1 «рабочий сток»: pref_mod_cls/rating_pref пресета — компромисс цены,
  массы и качества (рабочие рейтинги);
- T2 «максимум стока»: максимальный класс, лучший рейтинг; для оружия —
  наибольший sustained DPS (готовый combat_math._sustained_dps, без
  шахтёрских групп); для добывающих модулей — максимум РЕАЛЬНЫХ полей
  extra_json ed.db (rf.bins, cc.maximum, pc.maximum, pwa.scanrange);
  незаполненные поля не выдумываются.

Энергия: генератор выбирается стратегией тира (T0 — минимальный рейтинг 'E'
с честным повышением до recommended_pp_rating каталога; T1/T2 — рейтинг 'A'
с запасом). Если дефицит остаётся — ступень выдаётся с флагом power_ok=False
и конкретным дефицитом МВт в warnings (дефицит не скрывается). Масса —
compute_power_stats (корпус+броня(0)+ядро+фит): стоковый тир броню НЕ
выбирает, поэтому mass_total_t — без брони и без топлива (как в существующей
модели, пометка в метриках).

Позиции фита — в ТОМ ЖЕ словарном формате, что позиции fit_engine.build_fit
(ключи key/label/kind/grp/fitted/reason/slot_label/slot_name/slot_size/
module/symbol/cls/rating/cost/mass/cargo_t/installed/cost_is_est/
is_filler/why) — совместимы с прямыми вызовами fit_cost.compute_fit_cost,
fit_damage_base.aggregate_damage_base, combat_math.aggregate_dps и плана
закупки (проверяется тестами app/tests/test_fit_tiers.py прямыми вызовами).

allow_special_currency=False (дефолт) — в ступени ставятся ТОЛЬКО модули с
module_access.is_cr_only_eligible=True (Merc Coins/CG/Powerplay/снятые с
продажи/плейсхолдеры исключаются из подбора полностью; символьная проверка —
тестом по данным ed.db). True — Merc-модули разрешены: кредитная сумма и
сумма Merc Coins выводятся раздельно, а budget_cr ограничивает ТОЛЬКО
кредитную часть (никогда «CR + Merc Coins»).

budget_cr (явный, > 0) сравнивается с кредитной суммой модулей фита
(metrics['modules_cr'], база — 'modules_cr'): fits_budget (True/False) и
over_budget_cr (на сколько CR превышен бюджет, 0 — если влезает). При
превышении — честная строка «не влезает в бюджет на N CR» через
fit_cost.format_cr; утверждение «влезает» при превышении NEVER выдаётся.
"""
from __future__ import annotations

import json
import sqlite3

from app import combat_math
from app import fit_cost
from app import fit_damage_base
from app import fit_engine as fe
from app import jump_range
from app import module_access
from app.data_layer import DataLayer

TIERS = ("T0", "T1", "T2")

TIER_TITLES_RU = {
    "T0": "T0 бюджетный сток",
    "T1": "T1 рабочий сток",
    "T2": "T2 максимум стока",
}

# Поля extra_json ed.db для стратегии T2 «максимум» (сверены mode=ro
# 2027-01-02: rf.bins — бункеры Refinery, cc/pc.maximum — лимит лимпетов
# контроллера, pwa.scanrange — радиус сканирования Pulse Wave Analyser).
_T2_BEST_EXTRA_FIELD = {"rf": "bins", "cc": "maximum", "pc": "maximum",
                        "pwa": "scanrange"}

# Реальные поля extra_json, которые выносятся в метрики добычи (сверены
# mode=ro по ed.db 2027-01-02 — только существующие ключи; неподтверждённые
# не выдумываются).
_MINING_EXTRA_FIELDS = ("bins", "maximum", "time", "scanrange", "scantime",
                        "maxangle", "breachdmg", "breachmin", "breachmax",
                        "chargetime", "clip", "fireint", "reload",
                        "shotspeed", "ammo", "piercing", "distdraw",
                        "proberadius", "rate")

_MINING_GRPS = ("ml", "abl", "scl", "rf", "cc", "pc", "pwa", "ss")

POWER_MODEL_NOTE = ("Потребление рассчитано для ВСЕХ включённых одновременно "
                    "модулей фита и базовых систем; учёт авто-отключения по "
                    "приоритетам в бою добавлен в модуле приоритетов.")

MASS_MODEL_NOTE = ("Масса (mass_total_t) — корпус + базовые модули (выбранный "
                   "генератор) + модули фита, БЕЗ брони и БЕЗ топлива (стоковый "
                   "тир броню не выбирает; сравнение с optmass двигателей — в "
                   "метриках mass_above_opt_t).")

BUDGET_BASIS_NOTE = ("budget_cr сравнивается с кредитной суммой модулей фита "
                     "(metrics.modules_cr); модули за Merc Coins/особым доступом "
                     "в кредитную сумму не входят.")


def _norm_mount(preferred_mount):
    pm = str(preferred_mount or "").strip().upper()
    if pm in ("", "ANY"):
        pm = None
    if pm not in (None, "F", "G", "T"):
        raise ValueError("preferred_mount: допустимы None/'any'/'F'/'G'/'T' "
                         "(получено: %r)" % (preferred_mount,))
    return pm


def _resolve_ship(cat_ships: list, ship_id_or_name: str):
    key = str(ship_id_or_name or "").strip().lower()
    if not key:
        return None
    for s in cat_ships:
        if str(s.get("id") or "").lower() == key or str(s.get("name") or "").lower() == key:
            return s
    return None


def _full_extra_map(dl) -> dict:
    """(symbol.lower(), name.lower(), cls, rating) -> список разобранных
    extra_json СТРОК modules ed.db (mode=ro). Точный ключ нужен потому, что
    каталог DataLayer дедуплицирует строки символа (FIX-3: базовый вариант
    вместо преинженерного/CG): классификация доступа и метрики должны брать
    extra ТОЙ ЖЕ строки, а не union всех вариантов символа."""
    out: dict = {}
    try:
        rows = dl.connection.execute(
            "SELECT symbol, name, class, rating, extra_json FROM modules "
            "WHERE symbol IS NOT NULL AND extra_json IS NOT NULL").fetchall()
    except sqlite3.Error:
        return out
    for sym, name, cls, rating, raw in rows:
        try:
            d = json.loads(raw) if isinstance(raw, str) else raw
        except (ValueError, TypeError):
            continue
        if isinstance(d, dict):
            key = (str(sym).lower(), str(name or "").strip().lower(),
                   str(cls), str(rating or ""))
            out.setdefault(key, []).append(d)
    return out


def _row_extra(m, extra_map: dict) -> dict:
    """Extra строки ed.db, соответствующей каталожной записи (точный ключ
    symbol+name+cls+rating); при отсутствии точного совпадения — fallback:
    union строк того же символа (conservative)."""
    if not isinstance(m, dict):
        return {}
    sym_l = str(m.get("symbol") or "").lower()
    key = (sym_l, str(m.get("name") or "").strip().lower(),
           str(m.get("cls")), str(m.get("rating") or ""))
    rows = extra_map.get(key)
    if rows is None:
        rows = [d for (s, _n, _c, _r), ds in extra_map.items() if s == sym_l
                for d in ds]
    merged: dict = {}
    for d in rows or []:
        for k, v in d.items():
            if k not in merged:
                merged[k] = v
    return merged


def _ship_mismatch(m, extra_map: dict, ship_id: str) -> bool:
    """Корпус-специфичный модуль ДРУГОГО корабля (extra.ship не содержит id
    данного корабля) — в фит данного корабля не ставится."""
    v = _row_extra(m, extra_map).get("ship")
    vals: list = []
    if isinstance(v, str) and v.strip():
        vals.append(v.strip().lower())
    elif isinstance(v, list):
        vals += [str(x).strip().lower() for x in v if str(x).strip()]
    return bool(vals) and str(ship_id or "").lower() not in vals


def _access_ok(m: dict, extra_map: dict, allow_special: bool):
    """(допускать_к_подбору, info module_access) с extra ТОЙ ЖЕ строки ed.db:
    при allow_special_currency=False — только is_cr_only_eligible=True."""
    merged = _row_extra(m, extra_map)
    probe = {"symbol": m.get("symbol"), "name": m.get("name"),
             "rating": m.get("rating"), "cost": m.get("cost"),
             "extra": merged}
    info = module_access.classify_module(probe)
    if info["is_placeholder"]:
        return False, info
    if not allow_special and not info["is_cr_only_eligible"]:
        return False, info
    return True, info


def _rating_rank(m: dict) -> int:
    return fe._RATING_ORDER.get(str(m.get("rating") or ""), 9)


def _tier_sort(tier: str, rows: list, spec: dict, pm, extra_map: dict) -> list:
    """Сортировка кандидатов класса позиции под стратегию тира.
    Тай-брейк всегда заканчивается символом — полный детерминизм."""

    def mount_first(m):
        if not pm or spec.get("kind") != "hardpoint":
            return 0
        return 0 if fe._module_mount(m) == pm else 1

    if tier == "T0":
        return sorted(rows, key=lambda m: (
            mount_first(m), int(m.get("cost") or 0), _rating_rank(m),
            str(m.get("symbol") or "")))
    if tier == "T1":
        rp = spec.get("rating_pref")
        pref_mount = str(spec.get("pref_mount") or "")
        return sorted(rows, key=lambda m: (
            mount_first(m),
            0 if rp and str(m.get("rating")) == rp else 1,
            0 if (not pref_mount or fe._module_mount(m) == pref_mount) else 1,
            int(m.get("cost") or 0), _rating_rank(m),
            str(m.get("symbol") or "")))
    # T2 — «максимум стока» по главной метрике цели пресета.
    grp = spec.get("grp")
    best_field = _T2_BEST_EXTRA_FIELD.get(grp)
    if spec.get("kind") == "hardpoint":
        def key(m):
            ex = _row_extra(m, extra_map)
            dps, _reason = combat_math._sustained_dps(m, ex)
            dps_v = float(dps) if isinstance(dps, (int, float)) \
                and not isinstance(dps, bool) else None
            return (mount_first(m),
                    -(dps_v if dps_v is not None else float("-inf")),
                    -int(m.get("cost") or 0), str(m.get("symbol") or ""))
        return sorted(rows, key=key)
    if best_field:
        def key(m):
            ex = _row_extra(m, extra_map)
            v = ex.get(best_field)
            v = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
            return (0 if v is not None else 1, -(v if v is not None else 0.0),
                    -int(m.get("cost") or 0), str(m.get("symbol") or ""))
        return sorted(rows, key=key)
    return sorted(rows, key=lambda m: (
        _rating_rank(m), -int(m.get("cost") or 0), str(m.get("symbol") or "")))


def _pick_tier_module(tier: str, cands: list, spec: dict, slot_size: int,
                      pm, extra_map: dict):
    """Выбор модуля позиции под стратегию тира (правила класса/слота — как
    fit_engine._pick_module: min/max_mod_cls, cap по размеру слота)."""
    is_utility = spec.get("kind") == "utility"
    min_c = 0 if is_utility else int(spec.get("min_mod_cls") or 1)
    max_c = 0 if is_utility else int(spec.get("max_mod_cls") or slot_size)
    cap = min(int(slot_size), max_c)
    pool = [m for m in cands if min_c <= int(m.get("cls") or 0) <= cap]
    if not pool:
        return None
    avail_cls = sorted({int(m["cls"]) for m in pool})
    if tier == "T0":
        target_cls = avail_cls[0]
    elif tier == "T2":
        target_cls = avail_cls[-1]
    else:
        pref_c = spec.get("pref_mod_cls")
        if pref_c is not None:
            le = [c for c in avail_cls if c <= int(pref_c)]
            target_cls = max(le) if le else avail_cls[0]
        else:
            target_cls = avail_cls[-1]
    rows = [m for m in pool if int(m["cls"]) == target_cls]
    if not rows:
        return None
    return _tier_sort(tier, rows, spec, pm, extra_map)[0]


def _build_tier_positions(tier, ship, preset, modules, main_names, extra_map,
                          allow_special, pm):
    """Раскладка позиций тира по слотам корабля (правила слотов — готовые
    правила fit_engine: slot_meta eligible, «модуль <= слота», плейсхолдеры)."""
    slot_meta = ship.get("slot_meta") if isinstance(ship.get("slot_meta"), dict) else {}
    meta_int = slot_meta.get("internal") or []
    meta_hp = slot_meta.get("hardpoints") or []
    opt_sizes = [int(s) for s in ship.get("optional_slots") or []]
    hp_sizes = [int(s) for s in ship.get("hardpoints") or []]
    if len(meta_int) != len(opt_sizes):
        meta_int = []
    if len(meta_hp) != len(hp_sizes):
        meta_hp = []

    def _mk_slots(sizes, meta, kind, prefix):
        order = sorted(range(len(sizes)), key=lambda i: -int(sizes[i]))
        out = []
        for i in order:
            m = meta[i] if i < len(meta) else None
            el = (m or {}).get("eligible")
            out.append({"kind": kind, "size": int(sizes[i]),
                        "label": "%s %d (разм. %d)" % (prefix, len(out) + 1, int(sizes[i])),
                        "used": False,
                        "eligible": set(el) if el else None,
                        "slot_name": str((m or {}).get("name") or "")})
        return out

    internal_slots = _mk_slots(opt_sizes, meta_int, "internal", "Opt")
    hp_slots = _mk_slots(hp_sizes, meta_hp, "hardpoint", "HP")
    utility_slots = [{"kind": "utility", "size": 0,
                      "label": "Utility %d" % (i + 1), "used": False}
                     for i in range(int(ship.get("utilities") or 0))]
    warnings: list = []
    positions: list = []

    def _slot_ok(slot, grp):
        el = slot.get("eligible")
        return (not el) or (grp in el)

    def _candidates(grp):
        base = [m for m in modules
                if m.get("grp") == grp and m.get("name")
                and not fe._is_placeholder(m)
                and not _ship_mismatch(m, extra_map, ship.get("id"))]
        kept = [m for m in base if _access_ok(m, extra_map, allow_special)[0]]
        main_nm = main_names.get(grp)
        cands_main = [m for m in kept if m["name"] == main_nm] or kept
        return cands_main, kept

    def _place(sp, is_filler=False, custom_slot=None):
        kind = sp.get("kind")
        pool = (utility_slots if kind == "utility"
                else hp_slots if kind == "hardpoint" else internal_slots)
        free = [s for s in pool if not s["used"]]
        min_sz = 0 if kind == "utility" else int(sp.get("min_mod_cls") or 1)
        cands_main, cands_all = _candidates(sp.get("grp"))
        restricted_note = ""
        if custom_slot is not None:
            chosen_slot = custom_slot if _slot_ok(custom_slot, sp.get("grp")) else None
            if chosen_slot is None:
                restricted_note = ("Слот %s ограничен для группы %s (набор допустимых "
                                   "групп — из данных корабля)"
                                   % (custom_slot.get("label"), sp.get("grp")))
        else:
            free_elig = [s for s in free if _slot_ok(s, sp.get("grp"))]
            chosen_slot = fe._pick_slot(free_elig, sp.get("pref_slot_size"), min_sz)
            if chosen_slot is None and free and not free_elig:
                restricted_note = ("Все свободные слоты размера >= %s ограничены для "
                                   "группы %s (restricted-слоты корабля)"
                                   % (min_sz, sp.get("grp")))
        chosen_mod = None
        if chosen_slot is not None:
            chosen_mod = _pick_tier_module(tier, cands_main, sp, chosen_slot["size"],
                                           pm, extra_map)
            if chosen_mod is None and cands_all is not cands_main:
                chosen_mod = _pick_tier_module(tier, cands_all, sp, chosen_slot["size"],
                                               pm, extra_map)
        label = sp.get("label")
        if chosen_slot is not None and chosen_mod is not None:
            chosen_slot["used"] = True
            positions.append({
                "key": sp["key"], "label": label, "kind": kind, "grp": sp.get("grp"),
                "fitted": True, "reason": "", "slot_label": chosen_slot["label"],
                "slot_name": chosen_slot.get("slot_name") or "",
                "slot_size": chosen_slot["size"], "module": chosen_mod,
                "symbol": chosen_mod["symbol"], "cls": chosen_mod["cls"],
                "rating": chosen_mod["rating"],
                "cost": int(chosen_mod.get("cost") or 0),
                "mass": float(chosen_mod.get("mass") or 0.0),
                "cargo_t": chosen_mod.get("cargo_t") or 0, "installed": None,
                "cost_is_est": False, "is_filler": is_filler,
                "why": sp.get("why") or "",
            })
        else:
            reason = (restricted_note
                      or ("В локальном каталоге не найден подходящий модуль группы "
                          "«%s» (с учётом фильтров доступа/корабельных ограничений)."
                          % sp.get("grp"))
                      if chosen_slot is not None
                      else "Нет свободного слота %s размера >= %s под позицию"
                      % ("Utility" if kind == "utility"
                         else ("Hardpoint" if kind == "hardpoint" else "внутр."),
                         min_sz))
            positions.append({
                "key": sp["key"], "label": label, "kind": kind, "grp": sp.get("grp"),
                "fitted": False, "reason": reason, "slot_label": "—",
                "slot_size": None, "module": None, "symbol": None, "cls": None,
                "rating": None, "cost": 0, "mass": 0.0, "cargo_t": 0,
                "installed": None, "cost_is_est": True, "is_filler": is_filler,
                "why": sp.get("why") or "",
            })

    for sp in preset["items"]:
        if sp.get("default_on", True):
            _place(sp)

    if preset.get("fill_hardpoints"):
        weapon_specs = [sp for sp in preset["items"]
                        if sp.get("kind") == "hardpoint" and sp.get("default_on", True)]
        w_grps = []
        for sp in weapon_specs:
            if sp.get("grp") not in w_grps:
                w_grps.append(sp.get("grp"))
        w_rating = weapon_specs[0].get("rating_pref") if weapon_specs else None
        wfill_n = 0
        for n, slot in enumerate([s for s in hp_slots if not s["used"]]):
            grp = None
            if w_grps:
                for k in range(len(w_grps)):
                    cand = w_grps[(n + k) % len(w_grps)]
                    if _slot_ok(slot, cand):
                        grp = cand
                        break
            if grp is None:
                continue
            wfill_n += 1
            sp = {"key": "wfill_%d" % wfill_n,
                  "label": "Орудие (добивка хардпоинта)", "kind": "hardpoint",
                  "grp": grp, "min_mod_cls": 1, "max_mod_cls": None,
                  "pref_mod_cls": None, "pref_slot_size": None,
                  "rating_pref": w_rating, "filler": True,
                  "why": "Свободный хардпоинт добит оружием из пула пресета "
                         "(группа %s); класс — по стратегии тира." % grp}
            _place(sp, is_filler=True, custom_slot=slot)

    if preset.get("fill_cargo_default", False):
        cr_counter = [0]
        for slot in sorted([s for s in internal_slots
                            if not s["used"] and not s.get("eligible")],
                           key=lambda s: s["size"]):
            cr_counter[0] += 1
            sp = {"key": "cr_fill_%d" % cr_counter[0],
                  "label": "Грузовой трюм (заполнение слота)", "kind": "internal",
                  "grp": "cr", "min_mod_cls": slot["size"],
                  "max_mod_cls": slot["size"], "pref_mod_cls": slot["size"],
                  "pref_slot_size": slot["size"], "rating_pref": "E",
                  "filler": True,
                  "why": "Оставшийся слот отдан под грузовой трюм по размеру слота."}
            _place(sp, is_filler=True, custom_slot=slot)

    return positions, warnings


def _power_for_tier(tier, ship, positions, core_modules, core_by_symbol):
    """Энергобаланс тира: T0 — минимальный генератор с честным повышением до
    recommended_pp_rating; T1/T2 — рейтинг 'A' (запас). Дефицит не скрывается."""
    pp0 = "E" if tier == "T0" else "A"
    stats = fe.compute_power_stats(ship, positions, core_modules, core_by_symbol,
                                   pp_rating=pp0)
    warnings: list = []
    if not stats["power_ok"]:
        rec = stats.get("recommended_pp_rating")
        if rec and str(rec) != pp0:
            stats2 = fe.compute_power_stats(ship, positions, core_modules,
                                            core_by_symbol, pp_rating=rec)
            if stats2["power_ok"] or stats2["balance_mw"] > stats["balance_mw"]:
                warnings.append("генератор рейтинга %s не сходится по энергии — "
                                "выбран рейтинг %s (минимально достаточный по "
                                "каталогу ed.db)" % (pp0, rec))
                stats = stats2
    if not stats["power_ok"]:
        deficit = round(-float(stats["balance_mw"]), 3)
        warnings.append(
            "энергодефицит ступени: потребление %.3f МВт > генерация %.3f МВт "
            "(дефицит %.3f МВт) — ступень выдаётся с флагом ограничения "
            "power_ok=False; %s"
            % (float(stats["total_draw_mw"]), float(stats["pp_gen_mw"]),
               deficit, POWER_MODEL_NOTE))
    return stats, warnings


def _mining_metrics(positions: list, extra_map: dict) -> dict:
    """Реальные характеристики добывающих модулей из extra_json ed.db
    (только найденные поля; незаполненные — с честной причиной)."""
    out = {"modules": [], "missing_fields_notes": []}
    for p in positions:
        if not p.get("fitted") or p.get("grp") not in _MINING_GRPS:
            continue
        ex = _row_extra(p.get("module"), extra_map)
        found = {k: ex[k] for k in _MINING_EXTRA_FIELDS if k in ex}
        missing = [k for k in _MINING_EXTRA_FIELDS if k in
                   {"rf": ("bins",), "cc": ("maximum", "time"),
                    "pc": ("maximum",), "pwa": ("scanrange", "scantime", "maxangle"),
                    "ss": ("proberadius",)}.get(p.get("grp"), ())
                   if k not in ex]
        entry = {"label": p.get("label"), "name": (p.get("module") or {}).get("name"),
                 "grp": p.get("grp"), "cls": p.get("cls"), "rating": p.get("rating"),
                 "extra_fields": found}
        out["modules"].append(entry)
        for k in missing:
            out["missing_fields_notes"].append(
                "%s: поле extra_json.%s в ed.db не заполнено — метрика не "
                "выдумывается" % (entry["name"] or p.get("label"), k))
    out["source_note"] = ("Характеристики — реальные поля extra_json ed.db "
                          "(mode=ro); множитель выхода Prospector (рейтинг) в "
                          "полях ed.db отсутствует — не выдумывается.")
    return out


def _extra_value(extra_map: dict, module, field):
    v = _row_extra(module, extra_map).get(field)
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    return None


def _jump_ly(ship_name, mass_t: float):
    """Дальность прыжка существующим расчётом проекта (jump_range, формула
    FSD не выдумывается). (ly или None, честная причина)."""
    try:
        r = jump_range.compute_jump_range(ship_name, mass_override_t=float(mass_t))
        return round(float(r.jump_range_ly), 2), None
    except Exception as e:  # noqa: BLE001 — честная причина вместо падения тира
        return None, "дальность прыжка не рассчитана: %s: %s" % (type(e).__name__, e)


def _target_metric(preset_key, ship, positions, cargo_total_t, mass_total_t,
                   stats, extra_map, tier_warnings):
    """Ключевая метрика цели пресета: число + единица + строка для таблицы.
    Только реально существующие данные; при отсутствии — честная причина."""
    if preset_key == "combat_pve":
        dmg = fit_damage_base.aggregate_damage_base(positions)
        tier_warnings.extend(dmg.warnings)
        return {"key": "base_dps", "value": dmg.total_base_dps, "unit": "DPS",
                "label_ru": "Базовый DPS по оружию (T+K+E+A; цикл по данным ed.db)",
                "per_type": dmg.per_type,
                "note": dmg.note}, None
    if preset_key in ("laser_mining", "core_mining"):
        mining = _mining_metrics(positions, extra_map)
        tier_warnings.extend(mining["missing_fields_notes"])
        bins = None
        for p in positions:
            if p.get("fitted") and p.get("grp") == "rf":
                bins = _extra_value(extra_map, p.get("module"), "bins")
                if bins is not None:
                    break
        if bins is None:
            metric = {"key": "refinery_bins", "value": None, "unit": "бункеры",
                      "label_ru": "Бункеры Refinery (extra_json.bins)",
                      "reason": "Refinery в фите не установлен или поле bins в "
                                "ed.db не заполнено — метрика не выдумывается"}
        else:
            metric = {"key": "refinery_bins", "value": int(bins), "unit": "бункеры",
                      "label_ru": "Бункеры Refinery (extra_json.bins ed.db)"}
        metric["mining"] = mining
        return metric, None
    if preset_key == "trade":
        empty_ly, err = _jump_ly(ship.get("name"), mass_total_t)
        if err:
            tier_warnings.append(err)
        laden_ly = None
        if cargo_total_t and cargo_total_t > 0:
            laden_ly, err2 = _jump_ly(ship.get("name"), mass_total_t + float(cargo_total_t))
            if err2:
                tier_warnings.append(err2)
        metric = {"key": "cargo_capacity_t", "value": round(float(cargo_total_t), 1),
                  "unit": "т",
                  "label_ru": "Вместимость трюма (сумма extra_json.cargo трюмов ed.db)"}
        return metric, {"jump_range_empty_ly": empty_ly,
                        "jump_range_laden_ly": laden_ly,
                        "jump_note": ("Дальность — существующий расчёт jump_range "
                                      "(FSD корабля по умолчанию, масса = корпус+ядро+фит"
                                      + ("+груз" if laden_ly is not None else "") + ")")}
    # exploration
    empty_ly, err = _jump_ly(ship.get("name"), mass_total_t)
    if err:
        tier_warnings.append(err)
    fs_rate = None
    for p in positions:
        if p.get("fitted") and p.get("grp") == "fs":
            fs_rate = _extra_value(extra_map, p.get("module"), "rate")
            if fs_rate is not None:
                break
    metric = {"key": "jump_range_ly", "value": empty_ly, "unit": "св.",
              "label_ru": "Дальность прыжка (пустая; расчёт jump_range проекта)"}
    if empty_ly is None:
        metric["reason"] = err or "данных нет"
    aux = {"fuel_scoop_rate": fs_rate,
           "fuel_scoop_note": ("Fuel Scoop rate — extra_json.rate ed.db"
                               if fs_rate is not None
                               else "Fuel Scoop не установлен или поле rate в ed.db "
                                    "не заполнено — метрика не выдумывается")}
    return metric, aux


def build_stock_tiers(ship_id_or_name, *, preset_key, budget_cr=None,
                      preferred_mount=None, allow_special_currency=False,
                      db_path=None) -> dict:
    """Стоковые тиры T0/T1/T2 под пресет фита для корабля (заказ W1-J5).

    Параметры:
    - ship_id_or_name — id или имя корабля из ships ed.db (регистронезависимо);
    - preset_key — ключ fit_engine.PRESETS (laser_mining, core_mining, trade,
      combat_pve, exploration);
    - budget_cr — явный бюджет в CR (> 0) или None: проверка fits_budget
      вступает ТОЛЬКО при явном budget_cr; база сравнения — кредитная сумма
      модулей (metrics.modules_cr, см. BUDGET_BASIS_NOTE);
    - preferred_mount — 'F'/'G'/'T'/'any'/None (монтаж оружия, как в
      fit_engine.build_fit);
    - allow_special_currency — False: только is_cr_only_eligible=True модули
      (Merc/CG/Powerplay/снятые исключены полностью); True: Merc-модули
      разрешены, суммы CR и Merc Coins раздельны;
    - db_path — явный путь каталога ed.db (иначе — путь DataLayer, как у
      fit_engine; профиль пользователя не хардкодится).

    Возвращает словарь: ship (описание), preset_key/preset_title, filters
    (применённые фильтры), tiers [T0, T1, T2] (позиции в формате
    fit_engine.build_fit + metrics + warnings), warnings (общие).
    """
    preset = fe.PRESETS.get(preset_key)
    if preset is None:
        raise ValueError("неизвестный пресет фита: %s (известные ключи: %s)"
                         % (preset_key, ", ".join(fe.PRESETS)))
    pm = _norm_mount(preferred_mount)
    if budget_cr is not None:
        if isinstance(budget_cr, bool) or not isinstance(budget_cr, (int, float)) \
                or budget_cr <= 0:
            raise ValueError("budget_cr: положительное число или None "
                             "(получено: %r)" % (budget_cr,))
    dl = DataLayer(db_path=db_path) if db_path is not None else DataLayer()
    try:
        cat = dl.get_equipment_catalog()
        ship = _resolve_ship(cat.get("ships") or [], ship_id_or_name)
        if ship is None:
            raise ValueError("корабль '%s' не найден в каталоге ships ed.db "
                             "(используйте id или имя из ships)" % (ship_id_or_name,))
        modules = cat.get("modules") or []
        main_names = fe._main_name_by_grp(modules)
        extra_map = _full_extra_map(dl)
        core_modules = cat.get("core_modules") or []
        core_by_symbol = cat.get("core_by_symbol") or {}
        db_path_used = str(dl.db_path)

        tiers_out = []
        for tier in TIERS:
            t_warnings: list = []
            positions, pos_warnings = _build_tier_positions(
                tier, ship, preset, modules, main_names, extra_map,
                bool(allow_special_currency), pm)
            t_warnings.extend(pos_warnings)
            stats, pw_warnings = _power_for_tier(tier, ship, positions,
                                                 core_modules, core_by_symbol)
            t_warnings.extend(pw_warnings)

            cost_res = fit_cost.compute_fit_cost(ship, positions,
                                                 db_path=dl.db_path)
            cargo_total = sum(float(p.get("cargo_t") or 0)
                              for p in positions if p.get("fitted"))
            mass_total = float(stats.get("mass_total_t") or 0.0)
            metric, aux = _target_metric(preset_key, ship, positions,
                                         cargo_total, mass_total, stats,
                                         extra_map, t_warnings)

            pp_used = (stats.get("used_core") or {}).get("pp") or {}
            pp_cat = core_by_symbol.get(str(pp_used.get("symbol") or "").lower()) or {}
            metrics = {
                "modules_cr": int(cost_res.modules_cr),
                "modules_n": int(cost_res.modules_n),
                "total_fit_cr": cost_res.total_fit_cr,
                "ship_cost_cr": cost_res.ship_cost_cr,
                "merc_coins_total": cost_res.merc_coins_total,
                "merc_coins_positions_n": int(cost_res.merc_coins_positions_n),
                "non_cr_positions_n": len(cost_res.non_cr_positions),
                "mass_total_t": mass_total,
                "mass_note": MASS_MODEL_NOTE,
                "balance_mw": stats.get("balance_mw"),
                "power_ok": bool(stats.get("power_ok")),
                "power_plant": {
                    "name": pp_used.get("name"), "cls": pp_used.get("cls"),
                    "rating": pp_used.get("rating"),
                    "cost_cr": (int(pp_cat["cost"]) if pp_cat.get("cost") else None),
                    "mass_t": (float(pp_cat["mass"]) if pp_cat.get("mass") is not None else None),
                },
                "engines_opt_mass_t": stats.get("engines_opt_mass_t"),
                "mass_above_opt_t": stats.get("mass_above_opt_t"),
                "cargo_total_t": round(cargo_total, 1),
                "target_metric": metric,
            }
            if aux:
                metrics.update(aux)
            if preset_key == "combat_pve":
                metrics["pd_info"] = stats.get("pd_info")

            above = stats.get("mass_above_opt_t")
            if isinstance(above, (int, float)) and above > 0:
                t_warnings.append(
                    "масса фита %.2f т превышает optmass двигателей %.2f т на "
                    "%.2f т (сравнены mass_total_t=корпус+ядро+фит и "
                    "extra_json.optmass выбранных двигателей)"
                    % (mass_total,
                       float(stats.get("engines_opt_mass_t") or 0.0),
                       float(above)))

            if budget_cr is not None:
                cr_part = int(cost_res.modules_cr)
                budget_i = int(budget_cr)
                fits = cr_part <= budget_i
                over = max(0, cr_part - budget_i)
                metrics["fits_budget"] = bool(fits)
                metrics["over_budget_cr"] = int(over)
                if not fits:
                    t_warnings.append(
                        "не влезает в бюджет на %s CR (модули: %s CR, бюджет: "
                        "%s CR) — ступень НЕ укладывается в бюджет"
                        % (fit_cost.format_cr(over), fit_cost.format_cr(cr_part),
                           fit_cost.format_cr(budget_i)))

            t_warnings.extend(cost_res.warnings)
            tiers_out.append({
                "tier": tier,
                "title_ru": TIER_TITLES_RU[tier],
                "positions": positions,
                "warnings": t_warnings,
                "metrics": metrics,
            })

        return {
            "ship": {"id": ship.get("id"), "name": ship.get("name"),
                     "retail_cost_cr": ship.get("retail_cost_cr"),
                     "pad_size": ship.get("pad_size"),
                     "hull_mass_t": ship.get("hull_mass_t")},
            "preset_key": preset_key,
            "preset_title": preset.get("title"),
            "filters": {"allow_special_currency": bool(allow_special_currency),
                        "preferred_mount": pm,
                        "budget_cr": (float(budget_cr) if budget_cr is not None else None)},
            "tiers": tiers_out,
            "warnings": [POWER_MODEL_NOTE, MASS_MODEL_NOTE, BUDGET_BASIS_NOTE],
            "db_path": db_path_used,
        }
    finally:
        dl.close()