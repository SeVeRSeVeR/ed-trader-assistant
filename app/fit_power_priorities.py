"""Приоритеты питания модулей фита и два баланса мощности (заказ W2-J3, волна 2).

Модель механики игры (проверенные факты, WAVE-2.md §2.1 / репорт night-prep-5):
- в игре 5 групп приоритета: 1 — высший (отключается ПОСЛЕДНИМ), 5 — низший
  (отключается ПЕРВЫМ); при замене модуля, его перестановке или инженерном
  крафте игра сбрасывает приоритет модуля на 1;
- автоматическое отключение происходит при РАСКРЫТИИ/УБОРКЕ стволов
  (deploy/retract hardpoints), а не «при начале боя»;
- приоритеты распределяют мощность генератора (МВт) и НИКАК не влияют на
  ёмкость/заряд конденсатора оружия WEP (это два разных дефицита);
- отключение Life Support переводит пилота на аварийный кислород маски Remlok;
  запас зависит от БУКВЫ рейтинга LS: E≈5 мин, D≈7,5, C≈10, B≈15, A≈25.

Контракт позиции (совместим со стилями fit_engine/fit_cost):
    {"key": str, "label": str, "grp": str (modules.grp из ed.db),
     "kind": "hardpoint"|"internal"|"utility"|"standard",
     "power": float (МВт, из modules.power), "on": bool (опц., по умолчанию True),
     "rating": str (опц., для LS — минуты Remlok), "slot": str (опц.),
     "symbol": str (опц.), "fitted": bool (опц., False — позиция не установлена)}
Дополнительно позиция может нести "module": {"power": ...} (стиль fit_engine) —
power берётся из неё, если ключ "power" не задан.

Боевое оружие: kind == "hardpoint" и grp не из SCANNER_GRPS (в каталоге
сканеры kw/ws/xs/cs имеют category hardpoint, но в фитах — utility-слоты),
либо явный "role": "weapon".

Модуль чистый: без Qt, без сети, без чтения ed.db (данные модулей передаются
в позициях; выработка генератора — параметр pp_gen или power_stats["pp_gen_mw"]).
"""
from __future__ import annotations

_EPS = 1e-6

# Фактические grp из knowledge/ed.db (SELECT DISTINCT grp, name FROM modules,
# 2027-01-02): критическая группа — приоритет модели 1, «никогда не отключаемая»
# в авто-профиле. Двигатели t, распределитель pd, генератор щита sg,
# усилители брони hr/ghrp/mahr, Life Support ls.
CRITICAL_GRPS = frozenset({"t", "pd", "sg", "ls", "hr", "ghrp", "mahr"})
# Топливозаборник — фактический grp 'fs' (НЕ 'fuelscoop'): кандидат на отключение
SHED_FUEL_GRPS = frozenset({"fs"})
# Сканеры: фактические grp из ed.db — ws (Frame Shift Wake Scanner),
# xs (Xeno Scanner), kw (Kill Warrant Scanner), cs (Cargo Scanner),
# ss (Detailed Surface Scanner), pwa (Pulse Wave Analyser)
SCANNER_GRPS = frozenset({"ws", "xs", "kw", "cs", "ss", "pwa"})
FSD_GRP = "fsd"        # Frame Shift Drive — снимается только allow_fsd_shed=True
AFMU_GRP = "am"        # Auto Field-Maintenance Unit — по allow_afmu_shed
SCB_GRP = "scb"        # Shield Cell Bank — защищён по умолчанию (нужен в бою)
LS_GRP = "ls"          # Life Support — никогда в авто-низкий приоритет

# Минуты аварийного кислорода Remlok по букве рейтинга LS (проверено по вики)
LS_RATING_MINUTES = {"E": 5.0, "D": 7.5, "C": 10.0, "B": 15.0, "A": 25.0}

GROUP_LABELS = {
    1: "самый высокий приоритет — отключать последним (не отключать)",
    2: "высокий приоритет",
    3: "стандартный/средний приоритет",
    4: "низкий приоритет",
    5: "самый низкий приоритет — отключать первыми при раскрытии стволов",
}

_WARN_RESET = ("В игре при замене модуля или его инженерной модификации на "
               "станке его приоритет сбрасывается на максимальный (1 в панели "
               "игры) — проверьте приоритеты после крафта или замены")
_WARN_WEP = ("Приоритеты модулей распределяют мощность генератора (МВт), но "
             "НЕ увеличивают ёмкость и заряд конденсатора оружия (WEP). На "
             "непрерывность стрельбы лазеров влияют дистрибьютор, пипсы WEP и "
             "расход энергии оружия")
_JOURNAL_NOTE = ("Значения поля Priority как записаны в файле Loadout игры; "
                 "шкала журнала требует сверки с панелью игры (CLIENT_CHECKS "
                 "C-32), поэтому точная цифра HUD не утверждается")


def _pp_gen_of(power_stats_or_pp_gen) -> float:
    """Выработка генератора, МВт: число либо power_stats["pp_gen_mw"]
    (стиль fit_engine.compute_power_stats)."""
    if isinstance(power_stats_or_pp_gen, dict):
        v = power_stats_or_pp_gen.get("pp_gen_mw")
        if v is None:
            raise ValueError("power_stats без pp_gen_mw — выработка генератора "
                             "неизвестна, план приоритетов не построить")
        return float(v)
    if isinstance(power_stats_or_pp_gen, (int, float)) \
            and not isinstance(power_stats_or_pp_gen, bool):
        return float(power_stats_or_pp_gen)
    raise ValueError("pp_gen должен быть числом (МВт) или dict с pp_gen_mw")


def _mw_of(pos: dict) -> float:
    v = pos.get("power")
    if v is None:
        v = (pos.get("module") or {}).get("power")
    try:
        return float(v or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _is_on(pos: dict) -> bool:
    return bool(pos.get("on", True))


def _grp_of(pos: dict) -> str:
    return str(pos.get("grp") or "").lower()


def _is_weapon(pos: dict, grp: str) -> bool:
    if pos.get("role") == "weapon":
        return True
    return pos.get("kind") == "hardpoint" and grp not in SCANNER_GRPS


def _label_of(pos: dict, idx: int) -> str:
    return str(pos.get("label") or pos.get("symbol") or ("позиция #%d" % idx))


def _ls_minutes_text(rating) -> str:
    key = str(rating or "").strip().upper()
    if key in LS_RATING_MINUTES:
        return "рейтинг %s ≈ %g мин" % (key, LS_RATING_MINUTES[key])
    return "рейтинг %s — время не указано, проверьте в игре" % (key or "?")


def _auto_group(pos: dict, grp: str, weapon: bool, *, allow_fsd_shed: bool,
                allow_afmu_shed: bool, allow_scb_shed: bool) -> int:
    """Схема auto: защищённые = 1, вспомогательные не отключаемые = 3,
    отключаемые в бою = 5."""
    if weapon:
        return 1
    if grp == SCB_GRP:
        return 5 if allow_scb_shed else 1
    if grp in CRITICAL_GRPS:
        return 1
    if grp == FSD_GRP:
        return 5 if allow_fsd_shed else 3
    if grp == AFMU_GRP:
        return 5 if allow_afmu_shed else 3
    if grp in SHED_FUEL_GRPS or grp in SCANNER_GRPS:
        return 5
    return 3


def compute_priority_plan(positions, power_stats_or_pp_gen, *,
                          allow_fsd_shed: bool = False,
                          allow_afmu_shed: bool = False,
                          allow_scb_shed: bool = False,
                          priority_profile: str = "auto",
                          custom_assignments=None,
                          loadout_modules=None) -> dict:
    """План приоритетов питания и два баланса мощности фита.

    Режимы баланса:
    - «стволы убраны (полёт)»: оружие потребляет 0 МВт (потребление оружия
      учитывается при раскрытых стволах — допущение модели по колонке
      modules.power каталога); flight_draw_mw / flight_balance_mw / flight_ok.
      Перегруз в полёте — критическая ошибка баланса (flight_ok=False):
      в игре триггер отключения это раскрытые стволы, поэтому приоритеты
      перегруз мирного режима НЕ маскируют;
    - «стволы раскрыты (бой)»: полное потребление; при нехватке детерминированно
      снимаются группы, начиная с 5 (целые группы по мере перегрузки), пока
      потребление не уложится в pp_gen или не кончатся отключаемые модули:
      combat_draw_mw_full / combat_draw_mw_after_shed / combat_shed_groups /
      combat_balance_mw / combat_ok_after_shed.

    Профили: "auto" — схема «защищённые=1, вспомогательные не отключаемые=3,
    отключаемые в бою=5» (LS никогда не попадает в авто-низкий);
    "all_standard" — все модули в одной стандартной группе 3, без авто-снятия
    (честная нехватка энергии без приоритетов); "custom" — custom_assignments
    {индекс позиции в списке: приоритет 1..5} (привязка ПО ИНДЕКСУ позиции,
    значения вне 1..5 и индексы вне границ — ValueError).

    loadout_modules (опц.): список записей Loadout.Modules игры
    [{"Item":..., "Priority":..., "On":...}] — возвращается блок
    journal_loadout_power с записанными значениями (шкала журнала не
    откалибрована — CLIENT_CHECKS C-32, никаких команд «смените 2 на 5»).

    Сеть/Qt/чтение ed.db не используются."""
    if priority_profile not in ("auto", "all_standard", "custom"):
        raise ValueError("priority_profile=%r не поддержан: допустимы "
                         "'auto', 'all_standard', 'custom'" % (priority_profile,))
    pp_gen = _pp_gen_of(power_stats_or_pp_gen)

    items = []  # активные (установленные) позиции с метаданными
    for idx, pos in enumerate(positions or []):
        if "fitted" in pos and not pos.get("fitted"):
            continue
        grp = _grp_of(pos)
        weapon = _is_weapon(pos, grp)
        if priority_profile == "all_standard":
            group = 3
        elif priority_profile == "custom":
            group = None  # проставляется ниже по custom_assignments
        else:
            group = _auto_group(pos, grp, weapon, allow_fsd_shed=allow_fsd_shed,
                                allow_afmu_shed=allow_afmu_shed,
                                allow_scb_shed=allow_scb_shed)
        items.append({
            "idx": idx, "pos": pos, "grp": grp, "weapon": weapon,
            "label": _label_of(pos, idx), "slot": pos.get("slot"),
            "mw": _mw_of(pos), "on": _is_on(pos), "group": group,
        })

    if priority_profile == "custom":
        if custom_assignments is None:
            custom_assignments = {}
        if not isinstance(custom_assignments, dict):
            raise ValueError("custom_assignments должен быть dict "
                             "{индекс позиции: приоритет 1..5}")
        n = len(items)
        for key, val in custom_assignments.items():
            if not isinstance(key, int) or isinstance(key, bool) \
                    or not (0 <= key < n):
                raise ValueError("custom_assignments: индекс позиции %r вне "
                                 "границ списка фита (0..%d) — привязка "
                                 "идёт по индексу позиции в переданном списке"
                                 % (key, n - 1))
            if not isinstance(val, int) or isinstance(val, bool) \
                    or not (1 <= val <= 5):
                raise ValueError("custom_assignments: позиция %r — значение "
                                 "приоритета %r вне диапазона 1–5 (1 — "
                                 "самый высокий, отключается последним; "
                                 "5 — самый низкий, отключается первым)"
                                 % (key, val))
        for it in items:
            it["group"] = int(custom_assignments.get(it["idx"], 3))

    # --- режим 1: стволы убраны (полёт) — оружие 0 МВт ---
    flight_draw = sum(it["mw"] for it in items if it["on"] and not it["weapon"])
    flight_balance = pp_gen - flight_draw
    flight_ok = flight_balance >= -_EPS

    # --- режим 2: стволы раскрыты (бой) ---
    on_items = [it for it in items if it["on"]]
    combat_full = sum(it["mw"] for it in on_items)
    p1_draw = sum(it["mw"] for it in on_items if it["group"] == 1)
    priority_1_overflow = p1_draw > pp_gen + _EPS

    # детерминированное снятие: целые группы, начиная с 5-й (lowest first)
    shed_groups = []
    remaining = combat_full
    if priority_profile != "all_standard":
        for g in (5, 4):
            if remaining <= pp_gen + _EPS:
                break
            group_items = [it for it in on_items if it["group"] == g]
            if not group_items:
                continue
            mw = sum(it["mw"] for it in group_items)
            shed_groups.append({
                "group": g,
                "mw": round(mw, 3),
                "modules": [it["label"] for it in group_items],
            })
            remaining -= mw
    combat_after = remaining
    combat_ok = combat_full <= pp_gen + _EPS
    combat_ok_after = (not priority_1_overflow) \
        and combat_after <= pp_gen + _EPS
    requires_ingame = (priority_profile != "all_standard"
                       and shed_groups and combat_full > pp_gen + _EPS
                       and combat_ok_after)

    # --- предупреждения (обязательный список, WAVE-2.md §2.1) ---
    warnings = []
    if not flight_ok:
        warnings.append(
            "КРИТИЧЕСКАЯ ошибка баланса: даже при убраных стволах "
            "(оружие 0 МВт) потребление %g МВт превышает выработку генератора "
            "%g МВт — фит не работает в полёте; приоритеты здесь не спасают "
            "(триггер отключения в игре — раскрытые стволы)"
            % (flight_draw, pp_gen))
    if priority_1_overflow:
        warnings.append(
            "Не хватает энергии даже на критическую группу приоритета 1 "
            "(%g МВт > %g МВт генератора) — порядок отключения внутри одной "
            "группы в игре не гарантирован, схема ненадёжна"
            % (p1_draw, pp_gen))
    for it in items:
        if it["grp"] == FSD_GRP and it["group"] >= 4:
            warnings.append(
                "FSD отключается при раскрытых стволах — мгновенный "
                "гиперпрыжок на уход недоступен, пока стволы открыты "
                "(потребуется убрать стволы и дождаться прогрева FSD)")
            break
    for it in items:
        if it["grp"] == AFMU_GRP and it["group"] >= 4:
            warnings.append(
                "AFMU отключается при раскрытых стволах — ремонт на ходу во "
                "время стрельбы станет недоступен")
            break
    if priority_profile == "custom":
        for it in items:
            if it["grp"] == LS_GRP and it["group"] >= 4:
                warnings.append(
                    "ОПАСНО: Life Support отключится при раскрытии стволов — "
                    "кислород маски Remlok ограничен (%s; эталон: E≈5, "
                    "D≈7,5, C≈10, B≈15, A≈25 мин; при разбитой кабине тратится "
                    "тот же запас)"
                    % _ls_minutes_text(it["pos"].get("rating")))
    if requires_ingame:
        warnings.append(
            "Фит сходится по энергии при раскрытых стволах ТОЛЬКО при "
            "настройке приоритетов в игре — см. чек-лист приоритетов")
    warnings.append(_WARN_RESET)
    warnings.append(_WARN_WEP)

    # --- блок журнала Loadout (опциональный, без калибровки шкалы) ---
    journal_block = None
    if loadout_modules is not None:
        by_symbol = {}
        for it in items:
            sym = str(it["pos"].get("symbol") or "").lower()
            if sym:
                by_symbol.setdefault(sym, it["label"])
        modules = []
        for rec in loadout_modules:
            item = str(rec.get("Item") or "")
            modules.append({
                "item": item,
                "priority_journal": rec.get("Priority"),
                "on": rec.get("On"),
                "matched_label": by_symbol.get(item.lower()),
            })
        journal_block = {"note": _JOURNAL_NOTE, "modules": modules}

    assignments = [{
        "index": it["idx"], "label": it["label"], "slot": it["slot"],
        "group": it["group"], "mw": round(it["mw"], 3),
        "role": ("weapon" if it["weapon"] else
                 "critical" if it["group"] == 1 else
                 "sheddable" if it["group"] >= 4 else "auxiliary"),
        "on": it["on"],
    } for it in items]

    return {
        "profile": priority_profile,
        "pp_gen_mw": round(pp_gen, 3),
        "assignments": assignments,
        "flight_draw_mw": round(flight_draw, 3),
        "flight_balance_mw": round(flight_balance, 3),
        "flight_ok": bool(flight_ok),
        "combat_draw_mw_full": round(combat_full, 3),
        "combat_draw_mw_after_shed": round(combat_after, 3),
        "combat_shed_groups": shed_groups,
        "combat_balance_mw": round(pp_gen - combat_after, 3),
        "combat_ok": bool(combat_ok),
        "combat_ok_after_shed": bool(combat_ok_after),
        "priority_1_draw_mw": round(p1_draw, 3),
        "priority_1_overflow": bool(priority_1_overflow),
        "requires_ingame_priorities": bool(requires_ingame),
        "warnings": warnings,
        "journal_loadout_power": journal_block,
    }


def format_priority_checklist(plan: dict) -> list:
    """Человеческий чек-лист приоритетов для ручного ввода игроком.

    ВАЖНО: программа только СЧИТАЕТ план и выводит чек-лист — изменения
    приоритетов вносятся игроком ВРУЧНУЮ в правой панели HUD игры
    (Modules); никакой автозаписи приоритетов в игру программа не обещает
    и не выполняет. Значения Loadout.Priority показываются только как
    «как записано в журнале» (шкала не откалибрована — CLIENT_CHECKS C-32),
    без команд вида «смените 2 на 5»."""
    lines = [
        "Чек-лист приоритетов питания — выставить вручную в правой панели "
        "игры (HUD → Modules). Программа только считает и выводит чек-лист; "
        "изменения вносятся игроком вручную.",
    ]
    by_group = {}
    for a in plan.get("assignments") or []:
        by_group.setdefault(a.get("group"), []).append(a)
    for g in sorted(k for k in by_group if k is not None):
        names = []
        for a in by_group[g]:
            name = a.get("label") or ("позиция #%s" % a.get("index"))
            if a.get("slot"):
                name += " (%s)" % a["slot"]
            names.append(name)
        lines.append("Группа %d — %s: %s"
                     % (g, GROUP_LABELS.get(g, "приоритет"), ", ".join(names)))
    shed = plan.get("combat_shed_groups") or []
    if shed:
        mods = sorted({m for grp in shed for m in grp.get("modules") or []})
        lines.append("В бою модель отключает эти модули первыми (при "
                     "раскрытии стволов): " + ", ".join(mods))
    lines.append(
        "В панели игры цифры групп 1 (высший) – 5 (низший); после крафта или "
        "замены модуля его приоритет сбрасывается на 1 — проверьте "
        "приоритеты после крафта/замены.")
    journal = plan.get("journal_loadout_power")
    if journal and journal.get("modules"):
        parts = []
        for m in journal["modules"]:
            parts.append("%s — Priority %s, On=%s"
                         % (m.get("item"), m.get("priority_journal"),
                            m.get("on")))
        lines.append("Журнал Loadout (как записано в файле Loadout игры): "
                     + "; ".join(parts) + ". " + journal.get("note", ""))
    return lines