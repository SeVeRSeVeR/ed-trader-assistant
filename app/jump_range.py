"""app/jump_range.py — калькулятор дальности прыжка из данных проекта (ED-22).

Основание: спека v2 «Лучшие контракты от текущей точки», решение Q2
(docs/interstellar-spec.md §4): дальность считается из данных проекта, а не
только пресетами. Формула (EDCD/coriolis Calculations.js; сверено night-10c F1
и независимо night-11 D1.1):

    jumpRange = (min(fuel, fsd.maxfuel) / fsd.fuelmul) ** (1 / fsd.fuelpower)
                * fsd.optmass / mass + sum(jumpboost)

где fuel — топливо, доступное на прыжок = min(reserveFuelCapacity + бак,
fsd.maxfuel) (night-11 D1.3).

Источники данных (data/, read-only датасеты — правила AGENTS.md §9):
  - data/coriolis/ships/<файл>.json — внутренние ключи кораблей: hullMass,
    reserveFuelCapacity, defaults.standard (7 кодов: PP/двигатели/FSD/LS/PD/
    радар/бак; порядок и классы сверены 49/49 — night-11 D1.3);
  - data/coriolis/modules/standard/*.json — массы модулей по (class, rating);
    у баков mass=0, объём — поле 'fuel';
  - data/coriolis/modules/internal/guardian_fsd_booster.json — бустеры
    (jumpboost 4/6/7.75/9.25/10.5 ly по Size1–5, mass 1.3 т каждый);
  - data/ed_commons/ships.json — отображение отображаемого имени корабля
    ('Anaconda Mk II') во внутренний ключ coriolis ('anaconda2').

Резолв корабля (compute_jump_range(ship=...)): внутренний ключ coriolis
('anaconda2', 'cobramkv'), отображаемое имя из ed_commons ('Anaconda Mk II',
'Cobra Mk V') или id ed_commons — три формы принимаются.

Резолв FSD: класс+рейтинг (5, 'E'), symbol ('Int_Hyperdrive_Size5_Class1')
или coriolis-id ('FS', '6P'). ВАЖНО: суффикс 'ClassN' в symbol НЕ равен полю
class (Class1 = рейтинг E, Class5 = рейтинг A — сверено по данным); поиск
идёт ТОЛЬКО по полям class/rating. Код 'NNx' сначала ищется как
(class=int(NN), rating=x) среди обычных FSD (symbol 'Int_Hyperdrive_Size*'),
затем среди SCO ('Int_Hyperdrive_Overcharge_*'), затем как coriolis-id
(напр. '6P' — id SCO-FSD Size8 Class1 у Anaconda Mk II).

Размер слота FSD корабля = класс его дефолтного FSD (слот фиксированного
размера; дефолтные конфигурации согласованы со слотами — сверено 49/49).
ship-slots.json НЕ используется: его ключи — третья схема именования
(EDDB-стиль, 'anacondamkii'/'typex'...), маппинг не достроен (GAPS ED-22(б)).

[ОЦЕНКА] Масса по умолчанию (mass_override_t=None): hullMass + массы 7
стандартных модулей. Internal-модули (в т.ч. cargo racks — у грузowego
трейдера основная масса) НЕ учитываются: маппинг internal-кодов coriolis не
разобран (GAPS ED-22(б)) → масса занижена, дальность НЕРЕАЛЬНО ЗАВЫШЕНА
(систематическое смещение в оптимистичную сторону). Метка — поле
mass_is_estimate=True в результате и warnings. mass_override_t — полная масса
от пользователя (тогда бустеры массу НЕ добавляют — пользователь указал её сам).

Инженерные множители (Increased Range G5 и т.п., knowledge/engineers.md §5.1)
в расчёт НЕ включаются (решение night-11 D1.4: не вводить псевдоточность).

Контракт модуля: без сети/Qt; IO — только чтение data/, knowledge/ed.db
(mode=ro) и игровых файлов журнала через game_session.read_cargo_inventory
(раздел «Laden-вариант + SCO-маркер», 06B волна 2A пункт 5). Ошибки —
JumpRangeError (подкласс ValueError) с понятным текстом.

Laden-вариант дальности (compute_laden_jump_range): масса пустого корабля +
фактический груз из Cargo.json (или максимальный груз ships.cargo_max_t
ed.db, если Cargo.json пуст). SCO — ТОЛЬКО маркер по флагу
ships.native_sco_optimised (ed.db); расчётной модели SCO нет (модель не
подтверждена — R2/N5 карточки 06B). Возраст Cargo.json показывается в
результате (age_hours/age_text); при отсутствии Cargo.json — только пустой
вариант (laden=None).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from app.paths import project_root

DEFAULT_DATA_ROOT = project_root() / "data"

# Порядок defaults.standard корабля (сверено night-11 D1.3, 49/49):
# [PowerPlant, MainEngines, FrameShiftDrive, LifeSupport, PowerDistributor,
#  Radar, FuelTank] -> файл группы модулей в data/coriolis/modules/standard/.
SLOT_GROUPS = (
    ("PowerPlant", "power_plant"),
    ("MainEngines", "thrusters"),
    ("FrameShiftDrive", "frame_shift_drive"),
    ("LifeSupport", "life_support"),
    ("PowerDistributor", "power_distributor"),
    ("Radar", "sensors"),
    ("FuelTank", "fuel_tank"),
)
FSD_GROUP_INDEX = 2   # индекс FSD в defaults.standard
TANK_GROUP_INDEX = 6  # индекс бака в defaults.standard

BOOSTER_SYMBOL_RE = re.compile(r"Int_GuardianFSDBooster_Size(\d)$")
_CODE_RE = re.compile(r"^(\d)([A-Z])$")


class JumpRangeError(ValueError):
    """Неизвестный корабль/FSD/бустер, недопустимая масса или топливо."""


@dataclass(frozen=True)
class JumpRangeResult:
    """Результат расчёта. mass_is_estimate — масса по defaults без internal-
    модулей (дальность завышена, см. docstring модуля)."""
    ship: str                 # внутренний ключ coriolis
    ship_name: str            # отображаемое имя (ed_commons) или ключ
    fsd_symbol: str
    fsd_class: int
    fsd_rating: str
    jump_range_ly: float
    mass_t: float
    mass_is_estimate: bool
    fuel_jump_t: float        # топливо на прыжок = min(запас, maxfuel)
    fuel_available_t: float   # reserveFuelCapacity + бак (до cap maxfuel)
    boosters: tuple[int, ...] = ()          # размеры Size1–5
    booster_boost_ly: float = 0.0
    warnings: tuple[str, ...] = ()
    module_masses_t: dict = field(default_factory=dict)  # слот -> масса


# ------------------------------------------------------------------ загрузка

def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise JumpRangeError("не найден файл данных %s: %s" % (path, e)) from e
    except json.JSONDecodeError as e:
        raise JumpRangeError("битый JSON %s: %s" % (path, e)) from e


def _module_groups(data_root: Path, filename: str) -> list[dict]:
    """Все записи группы модулей из data/coriolis/modules/standard/<filename>
    (файл — объект {ключ_группы: [...]}; ключ один, но читаем defensive)."""
    obj = _load_json(data_root / "coriolis" / "modules" / "standard" / filename)
    entries: list[dict] = []
    if isinstance(obj, dict):
        for value in obj.values():
            if isinstance(value, list):
                entries.extend(v for v in value if isinstance(v, dict))
    return entries


def _ship_files(data_root: Path) -> dict[str, dict]:
    """Внутренний ключ coriolis -> данные корабля (ships/*.json; ship-slots
    пропускается — это не корабль)."""
    ships: dict[str, dict] = {}
    ships_dir = data_root / "coriolis" / "ships"
    if not ships_dir.is_dir():
        raise JumpRangeError("нет каталога кораблей: %s" % ships_dir)
    for path in sorted(ships_dir.glob("*.json")):
        if path.stem == "ship-slots":
            continue
        obj = _load_json(path)
        if not isinstance(obj, dict) or len(obj) != 1:
            continue
        key, data = next(iter(obj.items()))
        if isinstance(data, dict):
            ships[key] = data
    return ships


def _ed_commons_names(data_root: Path) -> tuple[dict[str, str], dict[str, str]]:
    """(id ed_commons -> id, отображаемое имя -> id) из ed_commons/ships.json."""
    path = data_root / "ed_commons" / "ships.json"
    obj = _load_json(path)
    id_to_key: dict[str, str] = {}
    display: dict[str, str] = {}
    if isinstance(obj, list):
        for entry in obj:
            if not isinstance(entry, dict):
                continue
            sid = entry.get("id")
            name = entry.get("name")
            if isinstance(sid, str) and sid:
                id_to_key[sid] = sid
            if isinstance(name, str) and name:
                display[name] = sid if isinstance(sid, str) else ""
    return id_to_key, display


def resolve_ship(ship: str, data_root: Path | None = None) -> tuple[str, dict, str]:
    """(внутренний ключ, данные корабля, отображаемое имя). Принимает ключ
    coriolis, отображаемое имя ed_commons или id ed_commons."""
    root = Path(data_root) if data_root else DEFAULT_DATA_ROOT
    ships = _ship_files(root)
    if not isinstance(ship, str) or not ship:
        raise JumpRangeError("имя корабля должно быть непустой строкой")
    if ship in ships:
        display = _ed_commons_names(root)[1]
        name = next((n for n, sid in display.items() if sid == ship), ship)
        return ship, ships[ship], name
    id_to_key, display = _ed_commons_names(root)
    if ship in display:  # отображаемое имя
        sid = display[ship]
        key = id_to_key.get(sid) or (sid if sid in ships else None)
        if key and key in ships:
            return key, ships[key], ship
    elif ship in id_to_key:  # id ed_commons
        key = id_to_key[ship]
        if key in ships:
            return key, ships[key], next(
                (n for n, s in display.items() if s == ship), ship)
    raise JumpRangeError(
        "корабль '%s' не найден (ожидаются ключ coriolis, имя ed_commons или "
        "id; доступно %d кораблей, например: %s)"
        % (ship, len(ships), ", ".join(sorted(ships)[:5])))


def resolve_fsd(spec, data_root: Path | None = None) -> dict:
    """Запись FSD из data/coriolis/modules/standard/frame_shift_drive.json.

    spec: None -> дефолт не здесь (вызывает compute); (class, rating) tuple;
    symbol; coriolis-id ('FS', '6P'). Приоритет при (class, rating)/коде
    'NNx': сначала обычные Int_Hyperdrive_Size*, затем SCO Overcharge, затем
    точный symbol/id."""
    root = Path(data_root) if data_root else DEFAULT_DATA_ROOT
    entries = _module_groups(root, "frame_shift_drive.json")
    if not entries:
        raise JumpRangeError("реестр FSD пуст (frame_shift_drive.json)")
    if isinstance(spec, tuple) and len(spec) == 2:
        cls, rating = spec
        for prefix in ("Int_Hyperdrive_Size", "Int_Hyperdrive_Overcharge"):
            hit = next((e for e in entries
                        if e.get("class") == cls and e.get("rating") == rating
                        and str(e.get("symbol", "")).startswith(prefix)), None)
            if hit:
                return hit
        raise JumpRangeError("FSD класса %s рейтинг %r не найден" % (cls, rating))
    if isinstance(spec, str) and spec:
        hit = next((e for e in entries if e.get("symbol") == spec), None)
        if hit:
            return hit
        hit = next((e for e in entries if e.get("id") == spec), None)
        if hit:
            return hit
        m = _CODE_RE.match(spec)
        if m:
            return resolve_fsd((int(m.group(1)), m.group(2)), root)
        raise JumpRangeError("FSD '%s' не найден (symbol/id/код вида '5E')" % spec)
    raise JumpRangeError("FSD должен быть tuple (class, rating), symbol, id "
                         "или кодом '5E'; получено %r" % (spec,))


def _find_module(entries: list[dict], cls: int, rating: str,
                 label: str) -> dict | None:
    hit = next((e for e in entries
                if e.get("class") == cls and e.get("rating") == rating), None)
    if hit is None:  # рейтинг может отсутствовать в данных — берём любой этого класса
        hit = next((e for e in entries
                    if e.get("class") == cls and e.get("rating") != "Z"), None)
    if hit is None:
        raise JumpRangeError("модуль %s: код класса %s рейтинг %r не разобран"
                             % (label, cls, rating))
    return hit


def _booster_entries(data_root: Path) -> dict[int, dict]:
    root = Path(data_root) if data_root else DEFAULT_DATA_ROOT
    obj = _load_json(root / "coriolis" / "modules" / "internal"
                     / "guardian_fsd_booster.json")
    out: dict[int, dict] = {}
    if isinstance(obj, dict):
        for value in obj.values():
            if isinstance(value, list):
                for e in value:
                    if isinstance(e, dict):
                        m = BOOSTER_SYMBOL_RE.search(str(e.get("symbol", "")))
                        if m:
                            out[int(m.group(1))] = e
    return out


# ------------------------------------------------------------------ формула

def jump_range_from_fsd(fsd: dict, mass_t: float, fuel_available_t: float,
                        booster_boost_ly: float = 0.0) -> float:
    """Чистая арифметика формулы (без резолва/загрузки данных) — для тестов
    и переиспользования. Поля fsd: maxfuel, fuelmul, fuelpower, optmass."""
    try:
        maxfuel = float(fsd["maxfuel"])
        fuelmul = float(fsd["fuelmul"])
        fuelpower = float(fsd["fuelpower"])
        optmass = float(fsd["optmass"])
    except (KeyError, TypeError, ValueError) as e:
        raise JumpRangeError("в записи FSD нет полей формулы (maxfuel/"
                             "fuelmul/fuelpower/optmass): %s" % e) from e
    if mass_t <= 0:
        raise JumpRangeError("масса корабля должна быть > 0 т (получено %s)" % mass_t)
    if fuelmul <= 0 or fuelpower <= 0 or optmass <= 0:
        raise JumpRangeError("некорректные поля FSD: fuelmul=%s fuelpower=%s "
                             "optmass=%s" % (fuelmul, fuelpower, optmass))
    fuel = min(fuel_available_t, maxfuel)
    if fuel <= 0:
        raise JumpRangeError("топливо на прыжок = 0 (запас %s т, maxfuel %s т)"
                             % (fuel_available_t, maxfuel))
    base = (fuel / fuelmul) ** (1.0 / fuelpower)
    return base * optmass / mass_t + booster_boost_ly


# ------------------------------------------------------------------ расчёт

def compute_jump_range(ship: str, fsd=None, boosters=(), mass_override_t=None,
                       fuel_override_t=None, data_root: Path | None = None,
                       ) -> JumpRangeResult:
    """Дальность прыжка корабля.

    ship — ключ coriolis / имя ed_commons / id ed_commons.
    fsd — None (дефолтная конфигурация корабля), (class, rating), symbol,
          coriolis-id или код '5E'; класс FSD обязан совпадать с классом слота
          корабля (= класс его дефолтного FSD, см. docstring модуля).
    boosters — размеры Guardian FSD Booster Size1–5 (int 1..5); каждый даёт
          +jumpboost ly и +1.3 т массы (при mass_override_t массу НЕ добавляет).
    mass_override_t — полная масса корабля (снимает пометку [оценка]).
    fuel_override_t — топливо, доступное на прыжок (до cap fsd.maxfuel).
    """
    root = Path(data_root) if data_root else DEFAULT_DATA_ROOT
    key, data, display_name = resolve_ship(ship, root)

    props = data.get("properties") or {}
    hull_mass = props.get("hullMass")
    if not isinstance(hull_mass, (int, float)) or hull_mass <= 0:
        raise JumpRangeError("у корабля '%s' нет корректной hullMass" % key)
    reserve = props.get("reserveFuelCapacity")
    reserve = float(reserve) if isinstance(reserve, (int, float)) else 0.0

    defaults = (data.get("defaults") or {}).get("standard")
    if not isinstance(defaults, list) or len(defaults) != len(SLOT_GROUPS):
        raise JumpRangeError("у корабля '%s' нет defaults.standard из %d кодов"
                             % (key, len(SLOT_GROUPS)))

    # FSD: дефолт корабля или явная спецификация. Класс слота ВСЕГДА берётся
    # из дефолтного FSD корабля (слот фиксированного размера; дефолт может
    # быть id-кодом 'FS'/'6P' — у кораблей со SCO-FSD).
    default_fsd_code = defaults[FSD_GROUP_INDEX]
    if fsd is None:
        fsd_entry = resolve_fsd(default_fsd_code, root)
        slot_class = int(fsd_entry["class"])
    else:
        slot_class = int(resolve_fsd(default_fsd_code, root)["class"])
        fsd_entry = resolve_fsd(fsd, root)
        if int(fsd_entry["class"]) != slot_class:
            raise JumpRangeError(
                "FSD '%s' — класс %d, а слот FSD корабля '%s' — класс %d "
                "(слот фиксированного размера)"
                % (fsd_entry.get("symbol"), fsd_entry["class"], key, slot_class))

    # Бустеры
    booster_map = _booster_entries(root) if boosters else {}
    boost_sizes: list[int] = []
    boost_ly = 0.0
    for b in boosters:
        if not isinstance(b, int) or isinstance(b, bool) or b not in booster_map:
            raise JumpRangeError(
                "бустер %r не поддерживается (ожидается размер Guardian FSD "
                "Booster Size1–5: %s)"
                % (b, sorted(booster_map) or "нет данных"))
        boost_sizes.append(b)
        boost_ly += float(booster_map[b].get("jumpboost") or 0.0)

    # Модули defaults: массы и объём бака. Парсятся ВСЕГДА (бак нужен для
    # топлива даже при mass_override_t); масса — только без override.
    warnings: list[str] = []
    module_masses: dict[str, float] = {}
    tank_fuel = 0.0
    mass = float(hull_mass)
    for i, (slot_name, group_file) in enumerate(SLOT_GROUPS):
        code = defaults[i]
        if i == FSD_GROUP_INDEX:
            mod_mass = float(fsd_entry.get("mass") or 0.0)
        elif i == TANK_GROUP_INDEX:
            entries = _module_groups(root, group_file + ".json")
            if isinstance(code, str) and _CODE_RE.match(code):
                e = _find_module(entries, int(code[0]), code[1],
                                 "бак (%s)" % key)
                mod_mass = float(e.get("mass") or 0.0)
                tank_fuel = float(e.get("fuel") or 0.0)
            else:
                warnings.append("код бака '%s' не разобран — объём 0" % code)
                mod_mass = 0.0
        else:
            if not isinstance(code, str) or not _CODE_RE.match(code):
                warnings.append("код %s='%s' не разобран — масса 0"
                                % (slot_name, code))
                continue
            entries = _module_groups(root, group_file + ".json")
            e = _find_module(entries, int(code[0]), code[1],
                             "%s (%s)" % (slot_name, key))
            mod_mass = float(e.get("mass") or 0.0)
        module_masses[slot_name] = mod_mass
        mass += mod_mass
    if mass_override_t is not None:
        if not isinstance(mass_override_t, (int, float)) \
                or isinstance(mass_override_t, bool) or mass_override_t <= 0:
            raise JumpRangeError("mass_override_t должен быть числом > 0 (т)")
        mass = float(mass_override_t)
        is_estimate = False
        warnings.append("масса задана пользователем (%.1f т) — internal-модули "
                        "не оценивались" % mass)
    else:
        for b in boost_sizes:
            mass += float(booster_map[b].get("mass") or 0.0)
        is_estimate = True
        warnings.append("[ОЦЕНКА] масса %.1f т — hull + 7 стандартных модулей; "
                        "internal-модули (cargo racks и т.п.) НЕ учтены → "
                        "дальность завышена" % mass)

    # Топливо на прыжок
    fuel_available = reserve + tank_fuel
    if fuel_override_t is not None:
        if not isinstance(fuel_override_t, (int, float)) \
                or isinstance(fuel_override_t, bool) or fuel_override_t < 0:
            raise JumpRangeError("fuel_override_t должен быть числом >= 0 (т)")
        fuel_available = float(fuel_override_t)
        warnings.append("топливо задано пользователем (%.2f т)" % fuel_override_t)

    jump = jump_range_from_fsd(fsd_entry, mass, fuel_available, boost_ly)
    return JumpRangeResult(
        ship=key, ship_name=display_name,
        fsd_symbol=str(fsd_entry.get("symbol", "?")),
        fsd_class=int(fsd_entry["class"]), fsd_rating=str(fsd_entry.get("rating", "?")),
        jump_range_ly=jump, mass_t=mass, mass_is_estimate=is_estimate,
        fuel_jump_t=min(fuel_available, float(fsd_entry["maxfuel"])),
        fuel_available_t=fuel_available,
        boosters=tuple(boost_sizes), booster_boost_ly=boost_ly,
        warnings=tuple(warnings), module_masses_t=module_masses,
    )


# ------------------------------------------------- laden-вариант + SCO-маркер
# (06B волна 2A, пункт 5). SCO — ТОЛЬКО маркер по флагу ed.db
# ships.native_sco_optimised; расчётной модели SCO нет (модель не подтверждена
# — R2/N5 карточки 06B): дальность SCO НЕ пересчитывается.

DEFAULT_DB_PATH = project_root() / "knowledge" / "ed.db"
SCO_MARKER_TEXT = "FSD SCO-оптимизирован"


@dataclass(frozen=True)
class ShipEdDbInfo:
    """Строка ed.db ships (подключение mode=ro). found=False — нет БД/нет
    строки: честно «данных нет», маркеры не выдумываются."""
    found: bool
    cargo_max_t: int | None
    fuel_tank_t: float | None
    native_sco_optimised: bool | None


@dataclass(frozen=True)
class LadenJumpRange:
    """Пустой и laden-вариант дальности + груз/SCO-метаданные для карточки.

    laden — результат при массе «пустой корабль + груз» или None, если груза
    нет (Cargo.json отсутствует/пуст и cargo_max_t неизвестен) — тогда
    показывается только пустой вариант. cargo_age_hours — возраст файла
    Cargo.json (честность: старый файл -> пометка в warnings)."""
    ship: str
    ship_name: str
    empty: JumpRangeResult
    laden: JumpRangeResult | None
    cargo_t: float | None          # тонны, учтённые в laden-варианте
    cargo_source: str | None       # 'cargo_json' | 'cargo_max' | 'user' | None
    cargo_timestamp: str | None    # timestamp из Cargo.json
    cargo_age_hours: float | None  # возраст Cargo.json, ч (None — нет метки)
    cargo_age_text: str | None     # «возраст Cargo.json: N ч назад» / ...
    sco_optimised: bool | None     # флаг ed.db; None — данных нет
    sco_marker: str | None         # SCO_MARKER_TEXT если True, иначе None
    warnings: tuple[str, ...] = ()


def _ed_commons_journal_symbols(data_root: Path) -> dict[str, str]:
    """отображаемое имя -> journal_symbol (data/ed_commons/ships.json).
    Нужен для сверки с ed.db ships.journal_symbol: написания id расходятся
    (coriolis 'cobra_mk_v' против ed.db 'cobramkv'), journal_symbol едина."""
    obj = _load_json(Path(data_root) / "ed_commons" / "ships.json")
    out: dict[str, str] = {}
    if isinstance(obj, list):
        for e in obj:
            if not isinstance(e, dict):
                continue
            name, jsym = e.get("name"), e.get("journal_symbol")
            if isinstance(name, str) and isinstance(jsym, str):
                out[name] = jsym
    return out


def ship_edb_info(ship: str, db_path=None, data_root: Path | None = None,
                  ) -> ShipEdDbInfo:
    """cargo_max_t / fuel_tank_t / native_sco_optimised корабля из ed.db ships
    (mode=ro; запись в БД невозможна на уровне URI). Матчинг: coriolis-ключ
    по ships.id ИЛИ journal_symbol ed_commons по ships.journal_symbol.
    БД/строки нет -> found=False без исключения (маркеры не показываются)."""
    root = Path(data_root) if data_root else DEFAULT_DATA_ROOT
    db = Path(db_path) if db_path else DEFAULT_DB_PATH
    key, _data, display = resolve_ship(ship, root)
    jsym = _ed_commons_journal_symbols(root).get(display)
    empty = ShipEdDbInfo(False, None, None, None)
    if not db.is_file():
        return empty
    try:
        import sqlite3
        con = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro",
                              uri=True)
    except sqlite3.Error:
        return empty
    try:
        rows = con.execute(
            "SELECT cargo_max_t, fuel_tank_t, native_sco_optimised "
            "FROM ships WHERE lower(id) = lower(?) "
            "OR (lower(journal_symbol) = lower(?)) LIMIT 1",
            (key, jsym or "\x00")).fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        con.close()
    if not rows:
        return empty
    r = rows[0]

    def _num(v):
        return float(v) if isinstance(v, (int, float)) else None

    cargo_max = _num(r[0])
    return ShipEdDbInfo(
        found=True,
        cargo_max_t=int(cargo_max) if cargo_max is not None else None,
        fuel_tank_t=_num(r[1]),
        native_sco_optimised=(bool(r[2]) if r[2] is not None else None),
    )


def compute_laden_jump_range(ship: str, fsd=None, boosters=(),
                             cargo_t=None, journal_dir=None,
                             data_root: Path | None = None,
                             db_path=None, now=None) -> LadenJumpRange:
    """Две дальности прыжка: пустой корабль и полный трюм (06B пункт 5).

    cargo_t — явный груз, т (пользователь задал сам; > 0). Иначе груз берётся
    из Cargo.json (game_session.read_cargo_inventory, возраст файла
    показывается): фактический Count; если Cargo.json есть, но груз пуст —
    максимальный груз ships.cargo_max_t (ed.db, помечается в warnings).
    При отсутствии Cargo.json и без cargo_t — только пустой вариант
    (laden=None). Laden-масса = масса пустого корабля + груз; та же формула
    и тот же FSD, поэтому laden дальность ВСЕГДА <= пустой.

    sco_marker — «FSD SCO-оптимизирован» только по флагу ed.db
    ships.native_sco_optimised (None — данных нет, маркера нет)."""
    root = Path(data_root) if data_root else DEFAULT_DATA_ROOT
    from app.equipment_engine import age_hours_from_iso, format_age_ru
    from app.game_session import read_cargo_inventory

    empty = compute_jump_range(ship, fsd, boosters, data_root=root)
    info = ship_edb_info(ship, db_path=db_path, data_root=root)
    sco = info.native_sco_optimised if info.found else None
    marker = SCO_MARKER_TEXT if sco else None

    warnings: list[str] = list(empty.warnings)
    cargo_timestamp = None
    cargo_age_hours = None
    cargo_age_text = None

    if cargo_t is not None:
        if not isinstance(cargo_t, (int, float)) \
                or isinstance(cargo_t, bool) or cargo_t <= 0:
            raise JumpRangeError("cargo_t должен быть числом > 0 т "
                                 "(получено %r)" % (cargo_t,))
        cargo_source = "user"
        cargo_t = float(cargo_t)
        warnings.append("груз задан пользователем (%.1f т)" % cargo_t)
    else:
        inv = read_cargo_inventory(journal_dir)
        cargo_source = None
        if inv.get("found"):
            cargo_timestamp = inv.get("timestamp")
            cargo_age_hours = age_hours_from_iso(cargo_timestamp, now)
            cargo_age_text = ("возраст Cargo.json: %s назад"
                              % format_age_ru(cargo_age_hours)
                              if cargo_age_hours is not None
                              else "возраст Cargo.json: метка времени отсутствует")
            count = inv.get("count_t")
            if isinstance(count, (int, float)) and count > 0:
                cargo_source = "cargo_json"
                cargo_t = float(count)
            elif info.found and info.cargo_max_t:
                cargo_source = "cargo_max"
                cargo_t = float(info.cargo_max_t)
                warnings.append("[ОЦЕНКА] груз пуст в Cargo.json — laden "
                                "посчитан по МАКСИМАЛЬНОМУ грузу трюма "
                                "(%d т, ed.db ships.cargo_max_t)"
                                % info.cargo_max_t)
        # нет Cargo.json -> cargo_t остаётся None: только пустой вариант

    laden = None
    if cargo_t is not None and cargo_t > 0:
        laden_mass = empty.mass_t + cargo_t
        laden = compute_jump_range(ship, fsd, boosters,
                                   mass_override_t=laden_mass, data_root=root)
        laden_warnings = [w for w in laden.warnings
                          if not w.startswith("масса задана пользователем")]
        note = ("laden-вариант: масса пустого корабля %.1f т + груз %.1f т "
                "= %.1f т%s" % (empty.mass_t, cargo_t, laden_mass,
                                " [ОЦЕНКА] — internal-модули не учтены"
                                if empty.mass_is_estimate else ""))
        if cargo_source == "cargo_json":
            note += " (фактический груз из Cargo.json)"
        elif cargo_source == "cargo_max":
            note += " (максимальный груз, Cargo.json пуст)"
        laden_warnings.append(note)
        if cargo_age_text:
            laden_warnings.append(cargo_age_text)
        laden = replace(laden, mass_is_estimate=laden.mass_is_estimate
                        or empty.mass_is_estimate,
                        warnings=tuple(laden_warnings))

    return LadenJumpRange(
        ship=empty.ship, ship_name=empty.ship_name, empty=empty, laden=laden,
        cargo_t=cargo_t, cargo_source=cargo_source,
        cargo_timestamp=cargo_timestamp, cargo_age_hours=cargo_age_hours,
        cargo_age_text=cargo_age_text, sco_optimised=sco, sco_marker=marker,
        warnings=tuple(warnings),
    )