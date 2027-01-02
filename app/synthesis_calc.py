"""Калькулятор рецептов синтеза (W3-J2, instructions/2027-01-02-fit-tiers/
WAVE-3.md §1.2). Чистый модуль: без Qt и без сети; knowledge/ed.db читается
только mode=ro (проверка боеприпасов и каталог модуля по symbol).

Источник данных — готовый data/synthesis/synthesis_recipes.json (28 рецептов,
вики Synthesis); резервная копия — instructions/2027-01-02-fit-tiers/ref/
synthesis_recipes.json.

Единая политика обработки ошибок (задокументирована): load_synthesis_recipes
НИКОГДА не бросает исключение на отсутствующем/битом JSON — возвращает dict
с ok=False и текстом «справочник синтеза недоступен: проверьте ...
(резервная копия в instructions/2027-01-02-fit-tiers/ref/...)»; UI обязан
показать эту строку, а не падать. synthesis_plan_for при недоступном
справочнике, неизвестном рецепте/варианте или repeats < 1 возбуждает
ValueError с тем же/аналогичным явным текстом.

Сопоставление recipe_key ↔ модуль (recipe_key_for_module) построено по
ФАКТИЧЕСКИМ префиксам symbol и grp из SQL-разбора knowledge/ed.db (02.01.2027,
mode=ro): SELECT grp, substr(symbol,1,16) AS pref, COUNT(*) FROM modules
WHERE category='hardpoint' GROUP BY grp, pref ORDER BY grp.

Таблица recipe_key -> grp (префикс symbol):
  small_calibre_munitions               mc     (Hpt_MultiCannon_*, стандартные)
  configurable_small_calibre_munitions  advmc  (Hpt_MultiCannon_*_Advanced)
  ax_small_calibre_munitions            axmc/axmce (Hpt_ATMultiCannon_*)
  large_calibre_munitions               c (Hpt_Cannon_*) и fc (Hpt_Slugshot_* —
                                        в БД Fragment Cannon именно с этим префиксом)
  high_velocity_munitions               rg (Hpt_Railgun_*)
  plasma_munitions                      pa (Hpt_PlasmaAccelerator_*, включая
                                        *_Advanced; боеприпас у Advanced тот же)
  guardian_gauss_cannon_munitions       ggc (Hpt_Guardian_GaussCannon_*)
  guardian_shard_cannon_munitions       gsc (Hpt_Guardian_ShardCannon_*)
  guardian_plasma_charger_munitions     gpc (Hpt_Guardian_PlasmaLauncher_*) —
                                        target в вики гласит "for a single
                                        module", но это оружие с ammo>0
  ax_remote_flak_munitions              rfl (Hpt_FlakMortar_*)
  flechette_launcher_munitions          tbrfl (Hpt_FlechetteLauncher_*)
  shock_cannon_munitions                tbsc (Hpt_PlasmaShockCannon_*)
  seismic_charge_munitions              scl (Hpt_Mining_SeismChrgWarhd_*)
  sub_surface_displacement_munitions    sdm (Hpt_Mining_SubSurfDispMisle_*,
                                        Hpt_Mining_Subsurfdispmisle_*)
  enzyme_missile_munitions              tbem (Hpt_CausticMissile_*)
  explosives_munitions ("Missile and Mine ammunition") — mr
                                        (Hpt_BasicMissileRack_*, Hpt_Dumbfire-
                                        MissileRack_*, Hpt_DrunkMissileRack_*),
                                        nl (Hpt_MineLauncher_*), tp
                                        (Hpt_AdvancedTorpPylon_* — торпеды в
                                        вики-каталоге отдельного рецепта не
                                        имеют, покрыты общим missiles/mines)
  configurable_explosive_munitions      amr (Hpt_DumbfireMissileRack_*_Advanced)
  ax_explosive_munitions                axmr/axmre (Hpt_ATDumbfireMissile_*)
  Модульные рецепты («for a single module» / пополнение борта):
  am -> afm_refill (Int_Repairer_*), ls -> life_support (Int_LifeSupport_*),
  ch -> chaff, hs -> heat_sink, csl -> caustic_sinks. ВНИМАНИЕ: ch/hs/csl
  лежат в category='hardpoint', но НЕ являются оружием (нет damagedist) и
  получают именно модульные рецепты, а не боеприпасные.

Приоритет: специфичный рецепт (AX/Advanced/Guardian) важнее общего
(explosives_munitions «Missile and Mine»): привязка идёт по явной таблице grp,
поэтому каждый модуль получает РОВНО ОДИН основной рецепт; AX-рacketта
(axmr/axmre) получает ax_explosive_munitions, а НЕ общий explosives_munitions.
Общее правило закреплено тестом test_synthesis_calc.py.

Известные исключения (ammo>0, но рецепта в вики-каталоге нет — осознанно None):
  po (Point Defence), ntp (Guardian Nanite Torpedo Pylon),
  sdm/Hpt_Human_Extraction_* (Extraction Missile).

Энергетическое оружие (bl, pl, ul, ml — ammo=None) НИКОГДА не получает
боеприпасный рецепт: его группы отсутствуют в таблице боеприпасов, и
recipe_key_for_module дополнительно дублирует жёсткую проверку ammo>0 для
рецептов с «for a single weapon» в target."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from app.journal_materials import compute_material_shortage
from app.paths import project_root

# Frozen-safe корень: в сборке PyInstaller onedir данные лежат рядом с exe,
# а __file__ указывает внутрь _internal/ (UX-ревью 7.5, замечание M1).
PROJECT_ROOT = project_root()
RECIPES_RELPATH = Path("data") / "synthesis" / "synthesis_recipes.json"
BACKUP_COPY_REL = "instructions/2027-01-02-fit-tiers/ref/synthesis_recipes.json"
DEFAULT_RECIPES_PATH = PROJECT_ROOT / RECIPES_RELPATH
EXPECTED_RECIPE_COUNT = 28
VARIANT_KEYS = ("Basic", "Standard", "Premium")

# Материалы, токены которых в реестре material.csv не подтверждены
# (provenance.extra_material_info справочника): Caustic Shard, Corrosive
# Mechanisms. Их остаток в снимке журнала может не сопоставиться автоматически.
THARGOID_UNTOKENIZED = ("Caustic Shard", "Corrosive Mechanisms")

# grp модулей -> модульный рецепт пополнения (проверенные grp из ed.db).
MODULE_GRP_RECIPES = {
    "am": "afm_refill",    # Auto Field-Maintenance Unit (Int_Repairer_*)
    "ls": "life_support",  # Life Support (Int_LifeSupport_*)
    "ch": "chaff",         # Chaff Launcher (hardpoint, НЕ оружие)
    "hs": "heat_sink",     # Heat Sink Launcher (hardpoint, НЕ оружие)
    "csl": "caustic_sinks",  # Caustic Sink Launcher (hardpoint, НЕ оружие)
}

# Oружие с боеприпасами, чей target в вики ошибочно/особенно сформулирован
# «for a single module» (grp gpc, ammo>0 в ed.db).
GUARDIAN_WEAPON_RECIPES = {
    "gpc": "guardian_plasma_charger_munitions",
}

# grp оружия -> боеприпасный рецепт (явная таблица по SQL-разбору ed.db).
WEAPON_GRP_RECIPES = {
    "mc": "small_calibre_munitions",
    "advmc": "configurable_small_calibre_munitions",
    "axmc": "ax_small_calibre_munitions",
    "axmce": "ax_small_calibre_munitions",
    "c": "large_calibre_munitions",
    "fc": "large_calibre_munitions",
    "rg": "high_velocity_munitions",
    "pa": "plasma_munitions",
    "ggc": "guardian_gauss_cannon_munitions",
    "gsc": "guardian_shard_cannon_munitions",
    "rfl": "ax_remote_flak_munitions",
    "tbrfl": "flechette_launcher_munitions",
    "tbsc": "shock_cannon_munitions",
    "scl": "seismic_charge_munitions",
    "tbem": "enzyme_missile_munitions",
    "mr": "explosives_munitions",
    "nl": "explosives_munitions",
    "tp": "explosives_munitions",
    "amr": "configurable_explosive_munitions",
    "axmr": "ax_explosive_munitions",
    "axmre": "ax_explosive_munitions",
}

# Префиксы symbol внутри grp sdm: Sub-Surface Displacement Missile получает
# свой рецепт; Hpt_Human_Extraction_* (Extraction Missile) — осознанное
# исключение (None: рецепта в вики-каталоге нет).
SDM_SYMBOL_PREFIX_RECIPES = (
    ("hpt_mining_subsurfdisp", "sub_surface_displacement_munitions"),
)

# Энергетические группы (ammo=None): боеприпасный рецепт запрещён в принципе.
ENERGY_GRPS = frozenset({"bl", "pl", "ul", "ml"})

# Общие рецепты вне конкретного слота оружия (вкладка «Синтез», борт/SRV).
GENERAL_RECIPE_KEYS = (
    "fsd_injection", "limpets", "srv_ammo_restock", "srv_refuel",
    "srv_repair", "life_support",
)
_GENERAL_NOTES = {
    "fsd_injection": ("Судовая карточка: FSD Boost — буст дальности прыжка FSD "
                      "на следующий прыжок; от конкретного модуля в слоте не "
                      "зависит."),
    "limpets": "Лимпет-синтез: количество лимпетов на выходе уточнить в игре.",
    "srv_ammo_restock": "SRV: пополнение боеприпасов SRV-оружия.",
    "srv_refuel": "SRV: заправка SRV.",
    "srv_repair": "SRV: ремонт SRV.",
    "life_support": ("Пополнение кислорода Life Support (модульный рецепт "
                     "группы 'ls')."),
}

_CACHE: dict = {}
_MISSING = object()


def _default_path(path) -> Path:
    return Path(path) if path is not None else DEFAULT_RECIPES_PATH


def load_synthesis_recipes(path=None) -> dict:
    """Загрузка справочника синтеза с базовой проверкой целостности.

    Возвращает dict: {ok, error, recipes (key -> recipe), recipe_list,
    provenance, path}. Кэширует по (path, mtime_ns, size). Исключение НЕ
    бросается никогда: при отсутствии/битом JSON/нарушении структуры —
    ok=False и error с текстом «справочник синтеза недоступен: проверьте ...
    (резервная копия в ...)». Проверки целостности: ровно
    EXPECTED_RECIPE_COUNT (28) рецептов, уникальные key, обязательные поля
    variants и bonuses (словари с ключами Basic/Standard/Premium)."""
    p = _default_path(path)
    cache_key = str(p)
    try:
        st = p.stat()
        stamp = (st.st_mtime_ns, st.st_size)
    except OSError:
        stamp = None
    cached = _CACHE.get(cache_key)
    if stamp is not None and cached is not None and cached[0] == stamp:
        return cached[1]

    err = None
    recipes: dict = {}
    recipe_list: list = []
    provenance: dict = {}

    def _fail(reason: str) -> None:
        nonlocal err
        err = ("справочник синтеза недоступен: проверьте %s (резервная копия "
               "в %s): %s" % (RECIPES_RELPATH.as_posix(), BACKUP_COPY_REL,
                              reason))

    if stamp is None:
        _fail("файл %s не найден" % p)
    else:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            data = None
            _fail("не удалось прочитать/разобрать JSON (%s)" % exc)
        if data is not None:
            if not isinstance(data, dict) or not isinstance(data.get("recipes"), list):
                data = None
                _fail("неверная структура файла (ожидался dict с полем recipes)")
            else:
                prov = data.get("provenance")
                provenance = prov if isinstance(prov, dict) else {}
                problems = []
                seen_keys = set()
                for i, rec in enumerate(data["recipes"]):
                    if not isinstance(rec, dict):
                        problems.append("рецепт #%d — не dict" % i)
                        continue
                    key = str(rec.get("key") or "").strip()
                    if not key:
                        problems.append("рецепт #%d — пустой key" % i)
                        continue
                    if key in seen_keys:
                        problems.append("дублирующийся key %r" % key)
                    seen_keys.add(key)
                    if not isinstance(rec.get("variants"), dict):
                        problems.append("рецепт %r — нет поля variants" % key)
                    if not isinstance(rec.get("bonuses"), dict):
                        problems.append("рецепт %r — нет поля bonuses" % key)
                    recipes[key] = rec
                    recipe_list.append(rec)
                if len(recipe_list) != EXPECTED_RECIPE_COUNT:
                    problems.append("ожидалось %d рецептов, найдено %d"
                                    % (EXPECTED_RECIPE_COUNT, len(recipe_list)))
                if problems:
                    _fail("; ".join(problems))

    payload = {
        "ok": err is None,
        "error": err,
        "recipes": recipes,
        "recipe_list": recipe_list,
        "provenance": provenance,
        "path": cache_key,
    }
    if stamp is not None:
        _CACHE[cache_key] = (stamp, payload)
    return payload


def target_scope(target: str) -> str:
    """Классификация target рецепта: 'weapon' (боеприпасы орудий), 'module'
    (модульный рецепт пополнения) или 'general' (борт/SRV/FSD)."""
    t = str(target or "")
    if "for a single weapon" in t:
        return "weapon"
    if "for a single module" in t:
        return "module"
    return "general"


def _connect_ro(db_path=None):
    p = Path(db_path) if db_path else PROJECT_ROOT / "knowledge" / "ed.db"
    try:
        return sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
    except (OSError, sqlite3.Error, ValueError):
        return None


def _db_module_info(symbol: str, db_path=None) -> dict | None:
    """{grp, category, ammo, name} первой строки modules ed.db по symbol
    (mode=ro); у дублей symbol — первая строка запроса. None — строки нет или
    БД недоступна."""
    if not symbol:
        return None
    con = _connect_ro(db_path)
    if con is None:
        return None
    try:
        row = con.execute(
            "SELECT grp, category, symbol, name, extra_json FROM modules "
            "WHERE lower(symbol) = lower(?) LIMIT 1", (str(symbol),)).fetchone()
    except sqlite3.Error:
        return None
    finally:
        con.close()
    if row is None:
        return None
    ammo = None
    try:
        ammo = (json.loads(row[4] or "{}") or {}).get("ammo")
    except (ValueError, TypeError):
        ammo = None
    return {"grp": row[0], "category": row[1], "symbol": row[2],
            "name": row[3], "ammo": ammo}


def recipe_key_for_module(module_or_symbol_info, db_path=None) -> str | None:
    """Основной рецепт синтеза для модуля — РОВНО ОДИН ключ (или None).

    Принимает dict с полями grp/symbol/category (опционально ammo — если не
    передан, добирается из ed.db mode=ro по symbol) либо строку symbol (тогда
    данные модуля читаются из БД). Порядок решения (детерминированный):
    модульные grp (am/ls/ch/hs/csl) -> gpc (Guardian Plasma Charger) ->
    префиксы symbol sdm -> энергетические группы (всегда None) -> таблица
    боеприпасных grp; для рецептов «for a single weapon» добавлена жёсткая
    проверка ammo>0 (лазеры и прочее энергооружие с ammo=None боеприпасный
    рецепт получить не могут). Приоритет специфичного рецепта над общим
    («Missile and Mine») обеспечен явной таблицей grp: axmr/axmre/amr/advmc/
    axmc/axmce стоят в ней отдельными строками. Подробности и таблица —
    в docstring модуля."""
    if isinstance(module_or_symbol_info, str):
        info = _db_module_info(module_or_symbol_info, db_path)
        if info is None:
            info = {"symbol": module_or_symbol_info}
    else:
        info = dict(module_or_symbol_info or {})
    grp = str(info.get("grp") or "").strip().lower()
    symbol = str(info.get("symbol") or "").strip()

    recipes = (load_synthesis_recipes().get("recipes") or {})

    def _known(key):
        return key if key in recipes else None

    if grp in MODULE_GRP_RECIPES:
        return _known(MODULE_GRP_RECIPES[grp])
    if grp in GUARDIAN_WEAPON_RECIPES:
        return _known(GUARDIAN_WEAPON_RECIPES[grp])
    low_symbol = symbol.lower()
    for pref, key in SDM_SYMBOL_PREFIX_RECIPES:
        if low_symbol.startswith(pref):
            return _known(key)
    if grp in ENERGY_GRPS:
        return None
    key = WEAPON_GRP_RECIPES.get(grp)
    if not key:
        return None
    target = str((recipes.get(key) or {}).get("target") or "")
    if target_scope(target) == "weapon":
        ammo = info.get("ammo", _MISSING)
        if ammo is _MISSING:
            db_info = _db_module_info(symbol, db_path)
            ammo = db_info.get("ammo") if db_info else None
        if not isinstance(ammo, (int, float)) or isinstance(ammo, bool) \
                or ammo <= 0:
            return None
    return _known(key)
def synthesis_plan_for(recipe_key: str, variant: str = "Basic", repeats: int = 1,
                       materials_snapshot=None, catalog_info: dict | None = None) -> dict:
    """План синтеза одного/нескольких одинаковых модулей.

    recipe_key — ключ рецепта справочника; variant — 'Basic'/'Standard'/
    'Premium'; repeats — целое >= 1, число ОДИНАКОВЫХ стволов/модулей игрока,
    которое он пополняет (Wiki-правило «for a single weapon/module»:
    ingredients_per_single — расход на ОДИН ствол/модуль, при repeats > 1
    синтез выполняется отдельно на каждый; ValueError при repeats < 1).
    materials_snapshot — снимок journal_materials (или None); дефицит
    считается СТРОГО через существующую journal_materials.
    compute_material_shortage(ingredients_total, snapshot) (статусы
    'ok'/'shortage'/'unknown'); catalog_info — необязательная карта
    info_by_name реестра материалов (зарезервировано для будущих проверок
    категорий, на текущий расчёт не влияет).

    Возвращает dict: recipe_key, title, variant, available_variant
    (False, если variants[variant] is None — Basic НЕ подменяет
    Standard/Premium, вместо этого variant_note с честным текстом),
    ingredients_per_single, repeats, ingredients_total (имя -> общее
    количество), bonus_text, shortage (None при недоступном варианте),
    notes (обязательные предупреждения: отдельный синтез на каждый ствол;
    Damage Boost не в базовый DPS; FSD Injection — на следующий прыжок;
    Limpets — выход уточнить в игре; материалы без токена журнала)."""
    data = load_synthesis_recipes()
    if not data.get("ok"):
        raise ValueError(data.get("error") or "справочник синтеза недоступен")
    recipe = (data.get("recipes") or {}).get(str(recipe_key))
    if recipe is None:
        raise ValueError("рецепт %r не найден в справочнике синтеза"
                         % (recipe_key,))
    if variant not in VARIANT_KEYS:
        raise ValueError("variant должен быть одним из %s (получено: %r)"
                         % (", ".join(VARIANT_KEYS), variant))
    if not isinstance(repeats, int) or isinstance(repeats, bool) or repeats < 1:
        raise ValueError("repeats должен быть целым >= 1 — число одинаковых "
                         "стволов/модулей для пополнения (получено: %r)"
                         % (repeats,))

    ingredients = (recipe.get("variants") or {}).get(variant)
    available_variant = ingredients is not None
    per_single = [{"name": str(i.get("name") or ""),
                   "count": int(i.get("count") or 0)}
                  for i in (ingredients or []) if isinstance(i, dict)]
    total: dict = {}
    for item in per_single:
        total[item["name"]] = total.get(item["name"], 0) + item["count"] * repeats

    raw_bonus = str((recipe.get("bonuses") or {}).get(variant, "N/A"))
    if raw_bonus == "None":
        bonus_text = "без дополнительного бонуса (только пополнение)"
    elif raw_bonus == "N/A":
        bonus_text = "вариант недоступен"
    else:
        bonus_text = raw_bonus

    shortage = None
    if available_variant:
        # compute_material_shortage падает на None-снимке (обращение к
        # snapshot.get до None-страховки) — передаём пустой dict: он даёт
        # штатный статус 'unknown'/'missing is None' той же общей функции.
        snapshot = materials_snapshot if isinstance(materials_snapshot, dict) else {}
        shortage = compute_material_shortage(total, snapshot)

    notes: list = []
    scope = target_scope(str(recipe.get("target") or ""))
    if scope == "weapon":
        notes.append("Пополняет боеприпасы одного ствола (for a single "
                     "weapon): при нескольких одинаковых стволах синтез "
                     "выполняется отдельно на каждый ствол, и материалы "
                     "тратятся за каждый.")
    elif scope == "module":
        notes.append("Пополняет один модуль (for a single module): при "
                     "нескольких одинаковых модулях синтез выполняется "
                     "отдельно на каждый модуль, материалы тратятся за "
                     "каждый.")
    else:
        notes.append("Общий рецепт (расход борта/SRV): ограничение «for a "
                     "single weapon/module» не применяется.")
    if "Damage Boost" in bonus_text:
        notes.append("Бонус урона синтезированных боеприпасов — временный "
                     "расходный эффект; его точная длительность/число "
                     "выстрелов в справочнике не подтверждены (проверьте в "
                     "игре) — в базовый DPS фита этот бонус НЕ включён.")
    if str(recipe_key) == "fsd_injection":
        notes.append("FSD Injection (в карте галактики называется FSD "
                     "Boost): временное увеличение дальности прыжка "
                     "(+25% / +50% / +100% по варианту); действует на "
                     "следующий гиперпрыжок (подлежит клиентской проверке в "
                     "игре) — в базовую дальность прыжка ступеней фита не "
                     "включено.")
    if str(recipe_key) == "limpets":
        notes.append("В таблице указан расход на синтез (10 Iron, 10 "
                     "Nickel); количество лимпетов на выходе синтеза "
                     "уточните в игре — программа не приравнивает его к 1 "
                     "или 10 без проверки.")
    thargoid_present = [m for m in THARGOID_UNTOKENIZED if m in total]
    if thargoid_present:
        notes.append("Материалы %s — токены журнала не подтверждены в "
                     "реестре материалов: их остаток в снимке журнала может "
                     "не сопоставиться автоматически до уточнения токена в "
                     "игре (тогда дефицит честно 'unknown', а не «не "
                     "хватает всего»)." % ", ".join(thargoid_present))

    result = {
        "recipe_key": str(recipe_key),
        "title": recipe.get("title"),
        "variant": variant,
        "available_variant": bool(available_variant),
        "ingredients_per_single": per_single,
        "repeats": repeats,
        "ingredients_total": total,
        "bonus_text": bonus_text,
        "shortage": shortage,
        "notes": notes,
    }
    if not available_variant:
        avail = [v for v in VARIANT_KEYS
                 if (recipe.get("variants") or {}).get(v) is not None]
        result["variant_note"] = (
            "для этого рецепта вариант %s недоступен — доступен только %s"
            % (variant, ", ".join(avail) if avail else "—"))
    return result


def all_refit_bonuses_summary(path=None) -> list:
    """Компактный список ОБЩИХ рецептов вне слотов оружия (подвкладка
    «Синтез»): FSD Injection (FSD Boost), Limpets, SRV-рецепты и кислород
    Life Support. Каждый элемент: {recipe_key, title, bonuses {B/S/P},
    note}. При недоступном справочнике — пустой список (текст ошибки
    берётся из load_synthesis_recipes)."""
    data = load_synthesis_recipes(path)
    if not data.get("ok"):
        return []
    recipes = data.get("recipes") or {}
    out = []
    for key in GENERAL_RECIPE_KEYS:
        rec = recipes.get(key)
        if not isinstance(rec, dict):
            continue
        bonuses = rec.get("bonuses") or {}
        out.append({
            "recipe_key": key,
            "title": rec.get("title"),
            "bonuses": {v: bonuses.get(v) for v in VARIANT_KEYS},
            "note": _GENERAL_NOTES.get(key, ""),
        })
    return out
