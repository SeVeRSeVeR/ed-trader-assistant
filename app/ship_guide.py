"""Справка «Какие корабли подходят под направление заработка и сколько стоят».

Чистый модуль без Qt и без сети. НИКАКОГО выдуманного синтетического балла:
корабль помечается проверяемыми флагами источников и фактической проверкой слотов.

Источники (даты обращения и файлы фиксации в проекте):
1) Вики Elite Dangerous — поля infobox `suggestedships` у страниц Miner / Trader /
   Explorer / Combat (обращение 2026-12-27; зафиксированы в аудите
   `_expert_reports/night-02a-mining-tierlist.md`, таблица ED-15.1):
   - https://elite-dangerous.fandom.com/wiki/Miner
   - https://elite-dangerous.fandom.com/wiki/Trader
   - https://elite-dangerous.fandom.com/wiki/Explorer
   - https://elite-dangerous.fandom.com/wiki/Combat
   Сопоставление имён вики -> точный `ships.id` в ed.db сверено скриптом (в игре/БД
   'Eagle' = Eagle Mk II вики, 'Viper' = Viper Mk III вики; из 11 имён Explorer
   в `ships` есть 10 — 'Nomad' отсутствует, он SLV, а не корабль верфи).
   Краткие описания корпусов в WIKI_NOTES — пересказ колонки описаний таблицы Ships
   страницы вики Miner (лично перечитано главным агентом 2026-12-27 через FetchURL).
2) Проверенный гайд проекта `guide/beginner-guide.html` — раздел 9 («Какой корабль
   для какого заработка + оборудование») и лестницы раздела 10 (проверено 2026-12-27;
   редакция 28.12.2026). ВАЖНО (правило этапа 09): новая редакция гайда — АВТОРСКИЙ
   СИНТЕЗ проекта с указанием источников (механики этапов + слоты/трюм ed.db +
   сверенные вики-рекомендации Miner/Trader/Explorer/Combat), поэтому совпадение
   его лестниц со списками suggestedships вики возможно и НЕ является независимым
   перекрёстным подтверждением — флаг «Вики + гайд» в интерфейсе помечается как
   «назван в обоих списках», а не как «независимое голосование двух источников».
   Берём ТОЛЬКО качественные комментарии ступеней; цены и трюмы в строках программы
   всегда берутся живыми из ed.db, чтобы не дублировать устаревающие числа в тексте.
3) Ранговые ограничения покупки (rank-lock): вики Federal Navy / Imperial Navy /
   Ranks (обращение 2026-12-27, зафиксировано в том же отчёте, строки 175–199) —
   ровно 7 кораблей из нашей таблицы `ships`. Цены берутся из `ships.retail_cost_cr`
   (EDCommons verified), расхождение цены Gunship на вики не переносится.

Слоты и раскладка — наш `fit_engine.build_fit` на реальных слотах корабля из ed.db:
- сравнение «с нуля» (без вычета уже стоящих у игрока модулей — одинаковое условие
  для всех 49 корпусов);
- ключевые позиции шаблона, которые обязаны поместиться (`CRITICAL_KEYS`): если
  они не влезают — честный статус «Не подходит по слотам» (размер Hardpoint-узлов
  корпусом не расширить модулями).
"""
from __future__ import annotations

from app.fit_engine import PRESETS, build_fit

WIKI_MINER_IDS = [
    "adder", "anaconda", "anaconda2", "asp", "cobra_mk_iii", "cobramkv",
    "federal_corvette", "imperial_cutter", "keelback", "krait_mkii", "mandalay",
    "panthermkii", "python", "type_9_heavy", "type_11_prospector",
]
WIKI_TRADER_IDS = [
    "hauler", "keelback", "panthermkii", "python", "type_6_transporter",
    "type_7_transport", "type_8_transport", "type_9_heavy", "type_10_defender",
    "imperial_cutter", "cobramkv", "imperial_corsair",
]
WIKI_EXPLORER_IDS = [
    "anaconda", "asp", "explorer_nx", "imperial_corsair", "diamondback_explorer",
    "dolphin", "hauler", "krait_phantom", "mandalay", "orca",
]
WIKI_COMBAT_IDS = [
    "anaconda", "alliance_chieftain", "cobra_mk_iii", "cobramkv", "diamondback",
    "eagle", "federal_corvette", "federal_assault_ship", "fer_de_lance", "kestrel",
    "krait_mkii", "mamba", "python", "python_nx", "type_10_defender", "viper",
    "viper_mk_iv", "vulture",
]

# Наборы источников под каждый шаблон фита (вики-список направления + ступени гайда)
WIKI_IDS_BY_PRESET = {
    "laser_mining": WIKI_MINER_IDS,
    "core_mining": WIKI_MINER_IDS,
    "trade": WIKI_TRADER_IDS,
    "combat_pve": WIKI_COMBAT_IDS,
    "exploration": WIKI_EXPLORER_IDS,
}

# Корабли, прямо названные в разделах 9–10 гайда проекта под этот путь заработка
GUIDE_IDS_BY_PRESET = {
    # §10: «Hauler/Adder → Asp Explorer → Python → Type-11 Prospector»
    "laser_mining": ["hauler", "adder", "asp", "python", "type_11_prospector"],
    # §10: петли «Adder → Type-6 → Type-7/Python → Type-9», галактическая «Python → Anaconda/Cutter/Panther»,
    # §9 старт «Cobra Mk III», «Type-6»
    "trade": ["cobra_mk_iii", "adder", "type_6_transporter", "keelback", "type_7_transport",
              "python", "type_9_heavy", "anaconda", "imperial_cutter", "panthermkii"],
    # В §9–10 нет отдельной числовой лестницы именно core-добычи — флаг гайда не выдумываем
    "core_mining": [],
    # §9: «Vulture / Fer-de-Lance — бой/байнти»
    "combat_pve": ["vulture", "fer_de_lance"],
    # §9: «Diamondback Explorer / Asp Explorer — стандарты экспедиций»
    "exploration": ["diamondback_explorer", "asp"],
}

WIKI_NOTES = {
    "adder": "по вики Miner: ранний доступный корпус для майнинга и deep core (есть слот Hardpoint класса 2)",
    "cobra_mk_iii": "по вики Miner: удачный первый майнинговый корпус — манёвренность и цена, слоты под инструменты кл.2",
    "asp": "по вики Miner: хороший средний шаг под добычу (в том числе ядерную)",
    "keelback": "по вики Miner: несколько лазеров и слоты под важные внутренние модули",
    "krait_mkii": "по вики Miner: комфортно вмещает необходимые инструменты и лимпеты",
    "python": "по вики Miner: удобный средний корпус под весь набор инструментов добычи (пад M)",
    "type_9_heavy": "по вики Miner: огромный грузовой отсек, но медленный и неуклюжий для манёвров среди астероидов",
    "type_11_prospector": "специализированный майнинг-корпус; 4 узла HP ограничены инструментами добычи (офиц. заметки в knowledge/game_mechanics.md)",
}

GUIDE_NOTES = {
    ("laser_mining", "hauler"): "гайд §10 относит к самой ранней ступени (см. фактический трюм нашего фита в колонке справа — он мал)",
    ("laser_mining", "adder"): "гайд §10: первая ступень апгрейда майнинга",
    ("laser_mining", "asp"): "гайд §10: рабочий корабль лазерной добычи (первый полноценный шаг после старта)",
    ("laser_mining", "type_11_prospector"): "гайд §9: специализированный майнинг (и ступень в лестнице §10)",
    ("trade", "adder"): "гайд §9: первая «рабочая лошадка» мелких торговых петель (пад S)",
    ("trade", "cobra_mk_iii"): "гайд §9: старт торговли — универсальный корпус на S-паде",
    ("trade", "type_6_transporter"): "гайд §9: первый настоящий торговый корабль (пад M, крупный для этой ступени трюм)",
    ("trade", "keelback"): "гайд §9: торговля с запасом живучести (пад M)",
    ("trade", "type_7_transport"): "гайд §9: крупный грузовой пароход, но площадки только L-пада — часть станций маршрута ему недоступна",
    ("trade", "python"): "гайд §9: «золотой стандарт» мультироля, сильная торговля на падах M (и ступень в лестнице §10)",
    ("trade", "type_9_heavy"): "гайд §9–10: максимальные торговые петли на L-падах (ограничен списком портов)",
    ("trade", "anaconda"): "гайд §9–10: крупная галактическая торговля / эндшпиль (пад L)",
    ("trade", "imperial_cutter"): "гайд §10: ступень крупной/галактической торговли (пад L + ранговый порог Navy)",
    ("trade", "panthermkii"): "гайд §9–10: сверхбольшой грузовой объём для дальних петель (пад L)",
    ("combat_pve", "vulture"): "гайд §9: бой / охота за головами (bounty hunting)",
    ("combat_pve", "fer_de_lance"): "гайд §9: бой / охота за головами (bounty hunting)",
    ("exploration", "diamondback_explorer"): "гайд §9: стандарт экспедиций",
    ("exploration", "asp"): "гайд §9: стандарт экспедиций",
}

CRITICAL_KEYS = {
    "laser_mining": ("ml1", "rf1"),
    "core_mining": ("scl1", "rf1"),
    "trade": (),
    "combat_pve": ("mc1",),
    "exploration": ("fs1", "ss1"),
}

RANK_LOCKS = {
    "federal_dropship": ("Federal Navy", 3, "Midshipman"),
    "federal_assault_ship": ("Federal Navy", 5, "Chief Petty Officer"),
    "federal_gunship": ("Federal Navy", 7, "Ensign"),
    "federal_corvette": ("Federal Navy", 12, "Rear Admiral"),
    "imperial_courier": ("Imperial Navy", 3, "Master"),
    "imperial_clipper": ("Imperial Navy", 7, "Baron"),
    "imperial_cutter": ("Imperial Navy", 12, "Duke"),
}

SOURCES_INFO = {
    "laser_mining": ("Вики Miner (список рекомендованных кораблей, 27.12.2026): https://elite-dangerous.fandom.com/wiki/Miner",
                     "Гайд проекта §10 — лестница лазерной добычи: guide/beginner-guide.html (проверено 28.12.2026, редакция этапа 09)"),
    "core_mining": ("Вики Miner (общий список кораблей для добычи, 27.12.2026): https://elite-dangerous.fandom.com/wiki/Miner",
                    "Отдельного списка core-кораблей у гайда проекта нет — проверка идёт строго по слоту под сейсмозаряд класса 2"),
    "trade": ("Вики Trader (список рекомендованных кораблей, 27.12.2026): https://elite-dangerous.fandom.com/wiki/Trader",
              "Гайд проекта §9–10 — торговые лестницы петель и галактической торговли: guide/beginner-guide.html"),
    "combat_pve": ("Вики Combat (список кораблей, 27.12.2026): https://elite-dangerous.fandom.com/wiki/Combat",
                   "Гайд проекта §9 — Vulture и Fer-de-Lance названы для боя/байнти: guide/beginner-guide.html"),
    "exploration": ("Вики Explorer (список, 27.12.2026): https://elite-dangerous.fandom.com/wiki/Explorer "
                    "(вики включает также Nomad — SLV, которого нет среди 49 кораблей верфей в таблице ships)",
                    "Гайд проекта §9 — Diamondback Explorer и Asp Explorer названы стандартами экспедиций: guide/beginner-guide.html"),
}

METHOD_NOTES = {
    "laser_mining": "Смотрите группу «Вики» / «Вики + гайд» — это опубликованные рекомендации источников, а не выдуманный балл. Честная оговорка: гайд проекта — авторский синтез с указанными источниками (вики + расчёт по слотам/трюму ed.db), поэтому «Вики + гайд» означает «назван в обоих списках», а не независимое подтверждение. Внутри групп корабли отсортированы по цене корпуса (лестница апгрейда); колонки «Трюм» и «Ключевое в фите» считаются нашим фит-движком на этом корпусе — это проверяемо независимо от списков.",
    "core_mining": "Главный фильтр — слот Hardpoint размера >=2 под сейсмозаряд класса 2 и слот под Refinery. Слоты Hardpoint модулями не увеличиваются: если корпус без такого слота (Hauler, Sidewinder и др.), статус «Не подходит по слотам».",
    "trade": "Для торговли смотрите трюм от Cargo Rack в раскладке (уже с учётом занятого слота под щит) и размер пада: корпуса только под L-пад не зайдут на часть станций (у многих торговых портов лимит M-пада).",
    "combat_pve": "Рекомендации по бою в целом (вики Combat шире, чем узкий снайпинг/боевая элита — в таблице видны разные корпуса). Сверяйте, сколько орудий нашего PvE-шаблона реально влезло, класс щита и ранговые ограничения Navy.",
    "exploration": "Рекомендации вики Explorer и гайда; смотрите класс влезшего топливного ковша, наличие DSS и запас топлива. Ориентировочная дальность прыжка считается модулем app/jump_range.py (формула EDCD/coriolis, покрыта тестами) и выводится в карточке фита как [ОЦЕНКА]; в этой сводной таблице она не дублируется — сравнивайте по классу FSD/ковша и массе.",
}

GENERAL_CAVEATS = (
    "Оценка источников и комментарии — рекомендации (вики-инфобоксы и гайд проекта с датами), а не абсолютная истина и не «единственный правильный мета-список».",
    "Цены — только из локальной ed.db: корпус = ships.retail_cost_cr (EDCommons, verified, без скидок); модули = сумма каталожных цен размещённых в слоты модулей шаблона (классы модулей на разных корпусах разные).",
    "В цену не включены покупные лимпеты (101 CR и 1 т трюма каждый), топливо, страховка/rebuy и инженерия; если вам нужна только часть комплекта — докупку смотрите после перехода в «Состав фита».",
    "Таблица охватывает ровно 49 кораблей таблицы ships в ed.db. Кораблей, которых в ней нет (например Copperhead или SLV Nomad), в списке нет.",
)


def rank_lock_full(ship_id: str) -> str:
    rk = RANK_LOCKS.get(ship_id)
    if not rk:
        return ""
    return "%s: ранг %d (%s)" % (rk[0], rk[1], rk[2])


def _fmt_cr(v) -> str:
    if not isinstance(v, (int, float)):
        return "—"
    return "{:,}".format(int(round(v))).replace(",", " ")


def _pos_map(fit: dict) -> dict:
    return {p["key"]: p for p in fit.get("positions") or []}


def _is_fit(p) -> bool:
    return bool(p and p.get("fitted"))


def _cls_of(p) -> int:
    return int(p.get("cls") or 0) if _is_fit(p) else 0


def _pos_text(p) -> str:
    return "%s" % p["label"]


def evaluate_ships_for_preset(preset_key: str, ships: list, catalog_modules: list,
                              core_modules: list | None = None,
                              core_by_symbol: dict | None = None,
                              *, pp_rating: str = "A",
                              player_ship_name: str | None = None) -> list[dict]:
    """Строки справки для всех переданных кораблей под выбранный шаблон метода.

    Сортировка по умолчанию — лестница прогрессии: сначала рекомендованные источником
    и прошедшие по ключевым слотам (по возрастанию цены корпуса), затем просто
    проходящие по слотам вне списков источников, в конце — не прошедшие ключевой слот.
    """
    if preset_key not in PRESETS:
        raise ValueError("неизвестный шаблон для справки кораблей: %s" % preset_key)
    wiki_set = set(WIKI_IDS_BY_PRESET.get(preset_key, []))
    guide_set = set(GUIDE_IDS_BY_PRESET.get(preset_key, []))
    crit_keys = CRITICAL_KEYS.get(preset_key, ())
    out = []
    for ship in ships:
        fit = build_fit(
            preset_key, ship, catalog_modules,
            installed_items=None, player_ship_id=None,
            include_keys=None, fill_cargo=PRESETS[preset_key].get("fill_cargo_default", False),
            pp_rating=pp_rating, core_modules=core_modules, core_by_symbol=core_by_symbol)
        ps = fit.get("power_stats")
        pm = _pos_map(fit)
        positions = fit.get("positions") or []
        unplaced = [p for p in positions if not p.get("fitted")]
        unplaced_keys = {p["key"] for p in unplaced}
        crit_failed_keys = [k for k in crit_keys if k in unplaced_keys]
        crit_failed = bool(crit_failed_keys)
        in_wiki = ship["id"] in wiki_set
        in_guide = ship["id"] in guide_set
        recommended = in_wiki or in_guide
        cargo_t = sum(int(p.get("cargo_t") or 0) for p in positions if p.get("fitted"))
        hull_cost = int(ship.get("retail_cost_cr") or 0)
        mods_cost = int(fit.get("cost_total_cr") or 0)
        bundle_cost = hull_cost + mods_cost

        if crit_failed:
            source_label = "Не подходит по слотам"
        elif in_wiki and in_guide:
            source_label = "Вики + гайд"
        elif in_wiki:
            source_label = "Вики"
        elif in_guide:
            source_label = "Гайд"
        else:
            source_label = "Вне списков (по слотам)"

        group_rank = 2 if crit_failed else (0 if recommended else 1)

        cc_cls = _cls_of(pm.get("cc1"))
        rf_bins = int(pm["rf1"]["module"].get("bins") or 0) if _is_fit(pm.get("rf1")) else 0
        if preset_key == "laser_mining":
            n_ml = sum(1 for k in ("ml1", "ml2") if _is_fit(pm.get(k)))
            key_text = "%d лаз.; сбор кл.%s; RF %d б." % (n_ml, cc_cls or "—", rf_bins)
        elif preset_key == "core_mining":
            key_text = "сейсм %s; сбор кл.%s" % ("OK" if _is_fit(pm.get("scl1")) else "НЕТ", cc_cls or "—")
        elif preset_key == "trade":
            key_text = "трюм %d т; щит %s" % (cargo_t, "да" if _is_fit(pm.get("sg1")) else "нет")
        elif preset_key == "combat_pve":
            n_hp_w = sum(1 for p in positions if p.get("kind") == "hardpoint" and p.get("fitted"))
            key_text = "орудий %d; щит кл.%d" % (n_hp_w, _cls_of(pm.get("sg1")))
        else:
            key_text = "ковш кл.%s; DSS %s" % (_cls_of(pm.get("fs1")) or "—", "да" if _is_fit(pm.get("ss1")) else "нет")

        src_notes = []
        if in_wiki and preset_key in ("laser_mining", "core_mining") and ship["id"] in WIKI_NOTES:
            src_notes.append(WIKI_NOTES[ship["id"]])
        gn = GUIDE_NOTES.get((preset_key, ship["id"]))
        if in_guide and gn:
            src_notes.append(gn)
        if crit_failed:
            missing_named = [pm[k]["label"] for k in crit_failed_keys if k in pm]
            tech_notes = ["НЕ ВЛЕЗАЕТ ключевое: " + "; ".join(missing_named)]
            if preset_key == "core_mining" and not _is_fit(pm.get("scl1")):
                tech_notes.append("слот HP размера 2 у корпуса отсутствует и модулями не добавляется")
        else:
            tech_notes = []
            noncrit_un = len(unplaced) - len(crit_failed_keys)
            if noncrit_un > 0:
                tech_notes.append("не влезло некритичных позиций шаблона: %d (подробности в деталях)" % noncrit_un)
        if ship.get("pad_size") == "L" and preset_key in ("trade", "laser_mining"):
            tech_notes.append("пад L — не примет стыковку на площадках только S/M")
        if ps and not ps["power_ok"]:
            tech_notes.append("при выбранном PP рейтинга %s дефицит энергии %.2f MW (см. выбор рейтинга выше)" % (pp_rating, -ps["balance_mw"]))
        if preset_key == "combat_pve" and "Type-11" in str(ship.get("name") or ""):
            tech_notes.append("Type-11: 4 узла HP только под инструменты добычи — часть пушек туда в игре не встанет")
        rl_full = rank_lock_full(ship["id"])
        if rl_full:
            tech_notes.append("для покупки нужен военный ранг: " + rl_full)

        all_notes = src_notes + tech_notes
        is_player = bool(player_ship_name and str(ship.get("name") or "").strip().lower() == str(player_ship_name).strip().lower())
        out.append({
            "preset_key": preset_key, "ship_id": ship["id"], "ship_name": ship["name"],
            "pad_size": ship.get("pad_size"), "hull_cost_cr": hull_cost,
            "modules_cost_cr": mods_cost, "bundle_cost_cr": bundle_cost,
            "cargo_t": cargo_t, "in_wiki": in_wiki, "in_guide": in_guide,
            "recommended": recommended, "crit_failed": crit_failed, "fit_ok": not crit_failed,
            "group_rank": group_rank, "source_label": source_label,
            "rank_lock": rank_lock_full(ship["id"]), "key_text": key_text,
            "unplaced_count": len(unplaced), "notes_text": ("; ".join(all_notes) if all_notes else "по слотам проходит, источник-специфичных оговорок нет"),
            "source_notes": src_notes, "tech_notes": tech_notes,
            "position_details": [
                {"label": p["label"], "fitted": p["fitted"], "slot_label": p["slot_label"],
                 "module": (str(p["module"]["name"]) + " [%s %s]" % (p.get("cls"), p.get("rating"))) if p.get("module") else None,
                 "cost": p["cost"], "reason": p.get("reason") or ""}
                for p in positions
            ],
            "power_total_mw": ps.get("total_draw_mw") if ps else None,
            "power_gen_mw": ps.get("pp_gen_mw") if ps else None,
            "power_ok": bool(ps["power_ok"]) if ps else None,
            "is_player_ship": is_player,
        })
    out.sort(key=lambda r: (r["group_rank"], r["hull_cost_cr"], r["ship_name"]))
    return out


def filter_guide_rows(rows: list, *, budget_cr: float | None = None,
                      only_recommended: bool = True) -> list:
    """Фильтр бюджета комплекта (CR) и режима «только рекомендованные источниками»."""
    out = []
    for r in rows:
        if only_recommended and not r.get("recommended"):
            continue
        if budget_cr is not None and budget_cr > 0 and r["bundle_cost_cr"] > budget_cr + 1e-6:
            continue
        out.append(r)
    return out


def guide_details_text(r: dict, pp_rating: str) -> str:
    """Текст окна деталей «Почему подходит / не подходит и что учесть при покупке»."""
    pk = r["preset_key"]
    s_wiki, s_guide = SOURCES_INFO[pk]
    lines = [
        "%s — направление: %s" % (r["ship_name"], PRESETS[pk]["title"]),
        "Отметка в справке: %s" % r["source_label"],
        "Размер посадочного пада корпуса: %s" % r["pad_size"],
        "",
        "1. ИСТОЧНИКИ И РЕКОМЕНДАЦИИ:",
        "  • %s" % s_wiki,
        "  • %s" % s_guide,
    ]
    if r["source_notes"]:
        lines.append("  Комментарии по этому кораблю:")
        for sn in r["source_notes"]:
            lines.append("    – " + sn)
    elif r["in_wiki"] or r["in_guide"]:
        lines.append("  Корабль входит в список источника выше без отдельной детальной заметки.")
    else:
        lines.append("  В списки рекомендаций вики/гайда этот корабль НЕ входит — показан только потому, что по слотам шаблон собирается (и «Только рекомендованные» выключены).")

    lines += ["", "2. ДОСТУП К ПОКУПКЕ (ВАЖНО: ДЕНЬГИ НЕ ВСЕГДА ГЛАВНОЕ):"]
    if r["rank_lock"]:
        lines += [
            "  ВНИМАНИЕ — РАНГОВЫЙ ПОРОГ ПОКУПКИ: " + r["rank_lock"],
            "  По вики Federal Navy / Imperial Navy / Ranks (обращение 27.12.2026): покупка этого корпуса закрыта военным рангом. "
            "Ранги Navy зарабатываются миссиями союзных/военных фракций (очки Navy Auxiliary). Без этого ранга денег на цену корпуса мало — в верфи корпус будет недоступен.",
            "  Источник: https://elite-dangerous.fandom.com/wiki/Federal_Navy / Imperial_Navy / Ranks (зафиксировано в аудите проекта night-02a).",
        ]
    else:
        lines.append("  По нашим данным вики (проверка 27.12.2026) этого корпуса в списке 7 рангово-закрытых Navy-кораблей нет (служебные permit-системы самих станций продажи — отдельный вопрос, не проверяется).")

    lines += ["", "3. ЦЕНЫ И ВМЕСТИМОСТЬ (из локальной БД):",
              "  • Цена корпуса (ships.retail_cost_cr, EDCommons verified, без скидок): %s CR" % _fmt_cr(r["hull_cost_cr"]),
              "  • Стоимость модулей шаблона, реально размещённых на этом корпусе: %s CR" % _fmt_cr(r["modules_cost_cr"]),
              "  • Итого «корабль + модули» (без скидок, лимпетов и страховки): %s CR" % _fmt_cr(r["bundle_cost_cr"]),
              "  • Итоговый трюм от Cargo Rack в этой раскладке: %d т (1 лимпет тоже занимает 1 т трюма)." % r["cargo_t"]]
    if r["power_gen_mw"] is not None:
        lines += ["", "4. ЭНЕРГОБАЛАНС ПРИ ВЫБРАННОМ РЕЙТИНГЕ PP %s (базовые системы — сток E):" % pp_rating,
                  "  Выработка %g MW, потребление = %.2f MW → %s" % (
                      r["power_gen_mw"], r["power_total_mw"] or 0,
                      "хватает" if r.get("power_ok") else "ДЕФИЦИТ энергии (поднимите рейтинг энергоблока сверху)")]

    lines += ["", "5. ПРОВЕРКА СЛОТОВ ЭТОГО ШАБЛОНА НА КОРПУСЕ (факт раскладки движком):"]
    for p in r["position_details"]:
        if p["fitted"]:
            lines.append("  + %s: %s (слот %s, %s CR)" % (p["label"], p["module"], p["slot_label"], _fmt_cr(p["cost"])))
        else:
            lines.append("  × %s — НЕ ВЛЕЗАЕТ: %s" % (p["label"], p["reason"]))
    lines += ["", "Общие ограничения справки:"] + ["  - " + c for c in GENERAL_CAVEATS]
    if pk == "exploration":
        lines.append("  - Ориентировочная дальность прыжка в ly: расчёт есть в проекте (app/jump_range.py, формула EDCD/coriolis, тесты) и выводится в карточке фита («1. Состав фита») как [ОЦЕНКА] по сухой массе раскладки; здесь сравнивайте по классу FSD/ковша и массе при необходимости.")
    return "\n".join(lines)
