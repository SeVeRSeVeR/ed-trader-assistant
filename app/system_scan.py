"""Офлайн-обзор текущей системы игрока по журналу игры (заказ W4-J1, волна 4).

Чистый модуль: БЕЗ Qt и БЕЗ сети (тесты патчат socket.socket падающим моком).
Чтение только файлов журнала Journal.202*.log в заданной папке journal_dir
(journal_dir=None — каталог берётся из существующего публичного хелпера
app/journal_tracker.default_journal_dir: переменная окружения ED_JOURNAL_DIR
или стандартный путь Windows; USERPROFILE не хардкодится здесь повторно).
Файлы открываются только на чтение (encoding="utf-8", errors="replace"),
потоково построчно — 20-МБ файл не загружается в список строк; битые строки
json.loads обёрнут в try/except и пропускаются.

Форматные факты (проверены 2027-01-02 read-only по 25 последним реальным
журналам игрока и по свежим файлам того же каталога):
- FSSSignalDiscovered: SystemAddress, SignalName, SignalName_Localised,
  SignalType, timestamp. В событии НЕТ поля расстояния в LS — программа не
  выдумывает и не показывает дистанцию до сигналов (отдельная строка в notes);
  встреченные SignalType: FleetCarrier, Generic, Installation, Megaship,
  NavBeacon, Outpost, ResourceExtraction, StationMegaShip, USS.
- FSSDiscoveryScan: Progress (float, %), BodyCount, NonBodyCount, SystemName,
  SystemAddress, timestamp — сводные счётчики, списка тел внутри нет.
- FSSAllBodiesFound: Count, SystemName, SystemAddress, timestamp.
- FSSBodyScan и SAAScanComplete в последних 25 реальных журналах игрока НЕ
  встречались — их поддержка проверена только канареечными фикстурами теста
  и помечена в notes итога.
- Усиление 7.3 (БЫСТРЫЕ признаки при входе в систему, из уже имеющихся файлов
  игры, без сети и долгого сканирования): событие Location содержит StarSystem,
  SystemAddress, SystemGovernment(_Localised), SystemSecurity(_Localised),
  SystemEconomy(_Localised), SystemSecondEconomy(_Localised), SystemAllegiance,
  SystemFaction, Population, StarPos, а при Docked=true — StationName,
  StationType, DistFromStarLS, MarketID; FSDJump использует те же ключи
  StarSystem/SystemAddress (ключи подтверждены скриптом чтения последнего
  реального журнала 2027-01-02). SupercruiseEntry — StarSystem, SystemAddress,
  timestamp (время входа в систему в суперкрузе). Status.json игрока содержит
  только timestamp/Flags — правительство/экономику берём из Location, не из
  Status. Outfitting.json в каталоге журнала (ключи StarSystem, StationName,
  MarketID, Items) означает, что игрок недавно открывал магазин аутфиттинга;
  модуль использует только факт наличия и имя системы, не Items (полный список
  модулей — отдельная кнопка импорта, см. WAVE-4 §1.1 п.5).

Публичный API:
- create_state(system_address=None, system_name=None) -> dict;
- ingest_event(state, ev) -> None — МУТИРУЕТ переданный словарь состояния на
  месте и возвращает None (единый стиль: последовательное добавление событий);
- read_system_state(journal_dir=None, *, system_address=None, system_name=None,
  max_files=3) -> dict — состояние с ключами files_read/read_note и
  (при недоступности журнала) unavailable_note;
- summarize_system(state, *, known_stations=None, active_missions=None,
  stations_source_note="") -> dict — итоговое представление для панели;
- missions_for_system(active_missions, system_name) -> list — фильтрация
  заданий по системе назначения: ключ записи задания "destination_system"
  (фактический формат app/missions_helper._mission_from_event), сравнение
  регистронезависимое strip().lower().

Сортировка сигналов внутри групп — по алфавиту label (детерминированный
порядок, удобный для чтения игроком), при равном label — по signal_name.

Отличение «данные не переданы» от «ноль»: known_stations=None /
active_missions=None дают known_stations=None и missions=None с честными
текстами, а не «0 станций» / «заданий нет».
"""
from __future__ import annotations

import json
from pathlib import Path

from app.equipment_engine import age_hours_from_iso, format_age_ru
from app.journal_tracker import default_journal_dir

# Дешёвый подстрочный фильтр строк журнала до json.loads (DOD §1.1 п.3):
# пять маркеров FSS + маркеры быстрого определения системы (усиление 7.3).
_LINE_MARKERS = (
    '"FSSSignalDiscovered"', '"FSSDiscoveryScan"', '"FSSAllBodiesFound"',
    '"FSSBodyScan"', '"SAAScanComplete"', '"Location"', '"FSDJump"',
    '"SupercruiseEntry"',
)

UNAVAILABLE_NOTE = (
    "Файлы журнала игры в указанной папке не найдены — показаны только "
    "станции/задания из других источников, сигналы журнала недоступны"
)
CANARY_NOTE = (
    "В последних 25 файлах журнала игрока события FSSBodyScan и "
    "SAAScanComplete не встречались; эта часть проверена на канареечных "
    "фикстурах и будет показываться при реальном сканировании планет"
)
DISTANCE_NOTE = (
    "Дистанции до сигналов в световых секундах в событиях FSSSignalDiscovered "
    "журнала нет — программа их не подставляет"
)
STATIONS_DEFAULT_NOTE = (
    "из локального кэша станций — список отражает сохранённые данные, "
    "а не живой поиск"
)
NO_STATIONS_NOTE = "данные списка станций не переданы"
NO_MISSIONS_NOTE = "список принятых заданий не передан/недоступен"
SYSTEM_UNDETERMINED_NOTE = (
    "система игрока по журналу не определена — передавать фильтр по текущей "
    "системе не из чего, агрегированы только события с указанной системой"
)

_NO_SCAN_NOTE = (
    "По доступным записям журнала система не исследована вашим FSS-сканером "
    "(или сканирование было в других файлах журнала) — ниже только те сигналы, "
    "которые уже встречаются в этих файлах журнала"
)

_POI_TYPES = frozenset({"Outpost", "Installation", "Megaship",
                        "StationMegaShip", "NavBeacon", "Generic"})
_USS_CAVEAT = (
    "USS — не гарантированный бой: по типу сигнала нельзя заранее отличить бой "
    "от груза, сигнала бедствия или иного события. Не летите в USS ради "
    "ожидаемого боя без готовности к другому содержимому"
)

# Фиксированный порядок групп для UI: [{"key","title_ru","caveat","items"}].
_SIGNAL_GROUPS = (
    ("mining", "Майнинг: кольца и пояса добычи (ResourceExtraction)",
     "Тип сигнала показывает ресурсные кольца/пояса; конкретное содержимое "
     "и ценность добычи проверяйте по данным добычи/в игре"),
    ("poi", "Станции, объекты и точки интереса",
     "Список из уже встреченных вами в журнале сигналов этой системы — не "
     "обязательно полный список всех объектов системы"),
    ("carriers", "Флотские носители (FleetCarrier)",
     "Наличие носителя на момент сигнала в журнале не гарантирует, что он "
     "всё ещё там сейчас"),
    ("uss", "Сигнальные источники USS (содержимое неизвестно до подлёта)",
     _USS_CAVEAT),
    ("other", "Другие сигналы журнала",
     "Тип сигнала взят из журнала как есть"),
)


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _norm_name(value):
    name = _text(value)
    return name.lower() if name else None


def _norm_addr(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return str(int(value))
    text = str(value).strip()
    return text or None


def _int_or_none(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _float_or_none(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _fmt_pct(value) -> str:
    number = _float_or_none(value)
    if number is None:
        return "?"
    if number.is_integer():
        return str(int(number))
    return "%.1f" % number


def _should_replace(new_ts, old_ts) -> bool:
    """Обновить запись по хронологии: свежее — да; равенство/отсутствие —
    последнее прочитанное (да); старое новее нового — нет."""
    if old_ts and new_ts and new_ts < old_ts:
        return False
    return True


def create_state(system_address=None, system_name=None) -> dict:
    """Пустое состояние агрегатора текущей системы (см. docstring модуля)."""
    return {
        "system_address": _norm_addr(system_address),
        "system_name": _text(system_name) or None,
        "caller_address_locked": system_address is not None,
        "caller_name_locked": system_name is not None,
        "system_detected": False,
        "last_fss_scan": None,
        "all_bodies_found": False,
        "all_bodies_count": None,
        "all_bodies_timestamp": None,
        "signals_by_name": {},
        "fss_scanned_body_names": [],
        "last_fss_body_timestamp": None,
        "dss_completed_bodies": [],
        "last_location_event": None,
        "last_supercruise_entry": None,
        "outfitting_shop_seen": False,
        "outfitting_system": None,
        "outfitting_station": None,
        "files_read": [],
        "read_note": "",
        "unavailable_note": None,
        "system_undetermined_note": None,
    }


def _ingest_signal(state: dict, ev: dict) -> None:
    name = _text(ev.get("SignalName"))
    if not name:
        return
    ts = _text(ev.get("timestamp")) or None
    prev = state["signals_by_name"].get(name)
    if prev is not None and not _should_replace(ts, prev.get("timestamp")):
        return
    localised = _text(ev.get("SignalName_Localised"))
    state["signals_by_name"][name] = {
        "signal_name": name,
        "label": localised if localised else name,
        "signal_type": _text(ev.get("SignalType")) or None,
        "timestamp": ts,
        "system_address": _norm_addr(ev.get("SystemAddress")),
    }


def _ingest_fss_scan(state: dict, ev: dict) -> None:
    ts = _text(ev.get("timestamp")) or None
    prev = state.get("last_fss_scan")
    if prev is not None and not _should_replace(ts, prev.get("timestamp")):
        return
    state["last_fss_scan"] = {
        "progress": _float_or_none(ev.get("Progress")),
        "body_count": _int_or_none(ev.get("BodyCount")),
        "non_body_count": _int_or_none(ev.get("NonBodyCount")),
        "timestamp": ts,
    }


def _ingest_all_bodies(state: dict, ev: dict) -> None:
    state["all_bodies_found"] = True
    state["all_bodies_count"] = _int_or_none(ev.get("Count"))
    state["all_bodies_timestamp"] = _text(ev.get("timestamp")) or None


def _ingest_body_scan(state: dict, ev: dict) -> None:
    body = _text(ev.get("BodyName"))
    if not body:
        return
    names = state["fss_scanned_body_names"]
    if body not in names:
        names.append(body)
    ts = _text(ev.get("timestamp")) or None
    if _should_replace(ts, state.get("last_fss_body_timestamp")):
        state["last_fss_body_timestamp"] = ts


def _ingest_saascan(state: dict, ev: dict) -> None:
    body = _text(ev.get("BodyName"))
    if not body:
        return
    names = state["dss_completed_bodies"]
    if body not in names:
        names.append(body)


def _track_location(state: dict, ev: dict) -> None:
    """Location/FSDJump — источник БЫСТРЫХ признаков системы (усиление 7.3).

    В режиме определения (вызывающий не задал систему) значения перезаписываются
    ПОСЛЕДНИМ таким событием в порядке чтения; значения, переданные вызывающим,
    не перезаписываются (caller_*_locked).
    """
    name = _text(ev.get("StarSystem")) or _text(ev.get("StarSystem_Localised"))
    addr = _norm_addr(ev.get("SystemAddress"))
    if not state.get("caller_name_locked") and name:
        state["system_name"] = name
        state["system_detected"] = True
    if not state.get("caller_address_locked") and addr:
        state["system_address"] = addr
        state["system_detected"] = True
    state["last_location_event"] = {
        "event": ev.get("event"),
        "timestamp": _text(ev.get("timestamp")) or None,
        "raw": ev,
    }


def ingest_event(state: dict, ev: dict) -> None:
    """Одно событие журнала в состояние; мутирует state на месте, None.

    События с SystemAddress другой системы игнорируются (фильтр по текущей
    системе); события без SystemAddress принимаются при совпадении/неизвестном
    имени системы. Location/FSDJump всегда обрабатываются для определения
    текущей системы (кроме чужих при заданном вызывающим адресе).
    """
    if not isinstance(state, dict) or not isinstance(ev, dict):
        return
    event = ev.get("event")
    ev_addr = _norm_addr(ev.get("SystemAddress"))
    if event in ("Location", "FSDJump"):
        if state.get("caller_address_locked") and state.get("system_address") \
                and ev_addr and ev_addr != state["system_address"]:
            return
        _track_location(state, ev)
        return
    own_addr = state.get("system_address")
    if own_addr and ev_addr and ev_addr != own_addr:
        return  # сигнал/FSS другой системы
    own_name = _norm_name(state.get("system_name"))
    ev_name = _norm_name(ev.get("StarSystem")) or _norm_name(ev.get("SystemName"))
    if own_name and ev_name and ev_name != own_name:
        return
    if event == "FSSSignalDiscovered":
        _ingest_signal(state, ev)
    elif event == "FSSDiscoveryScan":
        _ingest_fss_scan(state, ev)
    elif event == "FSSAllBodiesFound":
        _ingest_all_bodies(state, ev)
    elif event == "FSSBodyScan":
        _ingest_body_scan(state, ev)
    elif event == "SAAScanComplete":
        _ingest_saascan(state, ev)
    elif event == "SupercruiseEntry":
        ts = _text(ev.get("timestamp"))
        if ts:
            state["last_supercruise_entry"] = {
                "timestamp": ts, "system_address": ev_addr,
            }


def _line_needs_parsing(line: str) -> bool:
    for marker in _LINE_MARKERS:
        if marker in line:
            return True
    return False


def _check_outfitting(journal_dir: Path, state: dict) -> None:
    """Быстрый признак 7.3: игрок недавно открывал магазин аутфиттинга."""
    path = journal_dir / "Outfitting.json"
    if not path.is_file():
        return
    state["outfitting_shop_seen"] = True
    try:
        if path.stat().st_size <= 2 * 1024 * 1024:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, dict):
                state["outfitting_system"] = _text(data.get("StarSystem")) or None
                state["outfitting_station"] = _text(data.get("StationName")) or None
    except (OSError, ValueError):
        pass


def _prune_foreign(state: dict) -> None:
    """Не смешивать сигналы разных систем: если система определена по журналу
    (вызывающий адрес не задал), отбросить записи с другим SystemAddress."""
    if state.get("caller_address_locked"):
        return
    own = state.get("system_address")
    if not own:
        return
    for name in list(state["signals_by_name"]):
        rec_addr = state["signals_by_name"][name].get("system_address")
        if rec_addr and rec_addr != own:
            del state["signals_by_name"][name]
    entry = state.get("last_supercruise_entry")
    if isinstance(entry, dict) and entry.get("system_address") \
            and entry["system_address"] != own:
        state["last_supercruise_entry"] = None


def read_system_state(journal_dir=None, *, system_address=None,
                      system_name=None, max_files=3) -> dict:
    """Состояние текущей системы из <=max_files свежих файлов журнала.

    Файлы Journal.202*.log берутся по mtime (не более max_files самых свежих),
    читаются от старых к новым потоково построчно; битые строки пропускаются.
    Система игрока определяется по последнему Location/FSDJump (приоритет —
    SystemAddress), если вызывающий не задал её явно.
    """
    state = create_state(system_address=system_address, system_name=system_name)
    directory = Path(journal_dir) if journal_dir is not None \
        else default_journal_dir()
    if directory is None or not directory.is_dir():
        state["unavailable_note"] = UNAVAILABLE_NOTE
        return state
    try:
        files = sorted(directory.glob("Journal.202*.log"),
                       key=lambda p: (p.stat().st_mtime, p.name))
    except OSError:
        files = []
    if not files:
        state["unavailable_note"] = UNAVAILABLE_NOTE
        return state
    chosen = files[-max_files:] if max_files > 0 else []
    for path in chosen:
        state["files_read"].append(path.name)
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    if not _line_needs_parsing(line):
                        continue
                    try:
                        ev = json.loads(line)
                    except Exception:
                        continue  # битая/недописанная строка журнала
                    ingest_event(state, ev)
        except OSError:
            continue
    _prune_foreign(state)
    _check_outfitting(directory, state)
    if state.get("system_address") is None and not state.get("system_name"):
        state["system_undetermined_note"] = SYSTEM_UNDETERMINED_NOTE
    state["read_note"] = (
        "события собраны из %d последних файлов журнала; показаны сигналы "
        "текущей системы, встреченные в этих файлах" % len(state["files_read"])
    )
    return state


def _classify_signal(signal_type) -> str:
    stype = (signal_type or "").strip()
    if stype == "ResourceExtraction":
        return "mining"
    if stype in _POI_TYPES:
        return "poi"
    if stype == "FleetCarrier":
        return "carriers"
    if stype == "USS":
        return "uss"
    return "other"


def _group_signals(state: dict) -> list:
    buckets = {key: [] for key, _title, _caveat in _SIGNAL_GROUPS}
    for rec in state.get("signals_by_name", {}).values():
        item = {
            "label": rec.get("label"),
            "signal_name": rec.get("signal_name"),
            "signal_type": rec.get("signal_type"),
            "timestamp": rec.get("timestamp"),
            "age_text": format_age_ru(age_hours_from_iso(rec.get("timestamp"))),
        }
        buckets[_classify_signal(rec.get("signal_type"))].append(item)
    groups = []
    for key, title, caveat in _SIGNAL_GROUPS:
        items = sorted(buckets[key], key=lambda it: (
            (it.get("label") or "").lower(),
            (it.get("signal_name") or "").lower(),
        ))
        groups.append({"key": key, "title_ru": title, "caveat": caveat,
                       "items": items})
    return groups


def _fss_summary(state: dict) -> dict:
    scan = state.get("last_fss_scan")
    has_scan = scan is not None
    all_found = bool(state.get("all_bodies_found"))
    all_ts = state.get("all_bodies_timestamp")
    all_count = state.get("all_bodies_count")
    timestamp = None
    if not has_scan and not all_found:
        status_ru = _NO_SCAN_NOTE
    elif all_found:
        status_ru = "FSS: все тела системы обнаружены (по записи Count = %s; " \
                    "время записи %s)" % (
                        all_count if all_count is not None else "?",
                        all_ts or "?")
        scan_ts = (scan or {}).get("timestamp")
        if has_scan and scan_ts and all_ts and scan_ts > all_ts:
            status_ru += ("; примечание: после этой записи был более свежий "
                          "FSSDiscoveryScan (время %s) — возможно, систему "
                          "сканировали заново" % scan_ts)
        timestamp = all_ts
    else:
        status_ru = (
            "Последний FSSDiscoveryScan: Progress = %s%%, тел BodyCount = %s, "
            "сигналов NonBodyCount = %s (время %s)" % (
                _fmt_pct(scan.get("progress")), scan.get("body_count"),
                scan.get("non_body_count"), scan.get("timestamp") or "?"))
        if scan.get("progress") is not None and scan["progress"] >= 100.0:
            status_ru += ("; FSS-сканер отработал на 100%, запись «все тела "
                          "найдены» в файлах не зафиксирована")
        timestamp = scan.get("timestamp")
    return {
        "has_scan": has_scan,
        "progress_pct": (scan or {}).get("progress"),
        "body_count": (scan or {}).get("body_count"),
        "non_body_count": (scan or {}).get("non_body_count"),
        "all_bodies_found": all_found,
        "all_bodies_count": all_count,
        "timestamp": timestamp,
        "status_ru": status_ru,
    }


def _quick_overview(state: dict) -> dict:
    """БЫСТРЫЕ признаки системы при входе (усиление 7.3).

    Каждое поле — честное значение из уже имеющихся файлов игры с пометкой
    источника; отсутствующие данные — None (не выдумываются и не обнуляются).
    Источники: события Location/FSDJump (правительство, безопасность,
    экономика, верность, фракция, население, координаты, пристыкованная
    станция), SupercruiseEntry (время входа в систему), Outfitting.json
    (факт открытия магазина аутфиттинга). Сеть и долгое сканирование не
    используются.
    """
    rows = []

    def add(field, title_ru, value, source):
        if value is not None and value != "":
            rows.append({"field": field, "title_ru": title_ru,
                         "value": value, "source": source})

    loc = state.get("last_location_event") or {}
    raw = loc.get("raw") if isinstance(loc.get("raw"), dict) else {}
    src_loc = "событие журнала %s (последнее в прочитанных файлах)" % (
        loc.get("event") or "?")

    def loc_pick(localised_key, plain_key):
        value = _text(raw.get(localised_key))
        if value:
            return value
        return _text(raw.get(plain_key)) or None

    if raw:
        add("government", "Правительство",
            loc_pick("SystemGovernment_Localised", "SystemGovernment"), src_loc)
        add("security", "Безопасность",
            loc_pick("SystemSecurity_Localised", "SystemSecurity"), src_loc)
        add("economy", "Экономика",
            loc_pick("SystemEconomy_Localised", "SystemEconomy"), src_loc)
        add("second_economy", "Вторая экономика",
            loc_pick("SystemSecondEconomy_Localised", "SystemSecondEconomy"),
            src_loc)
        add("allegiance", "Верность",
            _text(raw.get("SystemAllegiance")) or None, src_loc)
        add("faction", "Фракция", _text(raw.get("SystemFaction")) or None,
            src_loc)
        population = raw.get("Population")
        if isinstance(population, int) and not isinstance(population, bool):
            add("population", "Население", population, src_loc)
        star_pos = raw.get("StarPos")
        if isinstance(star_pos, list) and len(star_pos) == 3 \
                and all(isinstance(x, (int, float))
                        and not isinstance(x, bool) for x in star_pos):
            add("star_pos", "Координаты звезды (StarPos)",
                [float(x) for x in star_pos], src_loc)
        if raw.get("Docked") is True:
            station_src = src_loc + ", Docked=true"
            add("station", "Станция (пристыкованы)",
                _text(raw.get("StationName")) or None, station_src)
            add("station_type", "Тип станции",
                _text(raw.get("StationType")) or None, station_src)
            dist = _float_or_none(raw.get("DistFromStarLS"))
            if dist is not None:
                add("dist_from_star_ls", "Дистанция от звезды, LS", dist,
                    station_src)
    entry = state.get("last_supercruise_entry")
    if isinstance(entry, dict) and entry.get("timestamp"):
        add("supercruise_entry", "Время входа в систему (суперкруз)",
            entry["timestamp"], "событие SupercruiseEntry (последнее)")
    if state.get("outfitting_shop_seen"):
        own = _norm_name(state.get("system_name"))
        other = _norm_name(state.get("outfitting_system"))
        if own and other and own != other:
            add("outfitting", "Магазин аутфиттинга",
                "открыт в системе «%s» (не текущая)"
                % state.get("outfitting_system"),
                "файл Outfitting.json в каталоге журнала")
        else:
            station = state.get("outfitting_station")
            value = "игрок недавно открывал магазин аутфиттинга"
            if station:
                value += " «%s»" % station
            add("outfitting", "Магазин аутфиттинга", value,
                "файл Outfitting.json в каталоге журнала")
    return {
        "fields": rows,
        "note": "быстрые признаки извлечены из уже имеющихся файлов игры — "
                "без сети и без долгого сканирования",
    }


def missions_for_system(active_missions, system_name) -> list:
    """Задания текущей системы по системе назначения (формат записей —
    app/missions_helper: ключ "destination_system"; сравнение
    регистронезависимое strip().lower()). Пустой/None список — []."""
    if not isinstance(active_missions, (list, tuple)) or not active_missions:
        return []
    target = _norm_name(system_name)
    if not target:
        return []
    out = []
    for mission in active_missions:
        if not isinstance(mission, dict):
            continue
        dest = mission.get("destination_system")
        if isinstance(dest, str) and _norm_name(dest) == target:
            out.append(mission)
    return out


def summarize_system(state: dict, *, known_stations=None,
                     active_missions=None, stations_source_note="") -> dict:
    """Итоговое представление обзора системы для панели (виджет 4B).

    Отличение «не передано» от «ноль»: known_stations=None /
    active_missions=None — соответствующие поля None с честным текстом.
    """
    state = state if isinstance(state, dict) else {}
    notes = [DISTANCE_NOTE, CANARY_NOTE]
    for key in ("unavailable_note", "read_note", "system_undetermined_note"):
        if state.get(key):
            notes.append(state[key])

    if known_stations is None:
        stations_out = None
        stations_count = None
        stations_note = NO_STATIONS_NOTE
    else:
        items = [s for s in (known_stations or []) if isinstance(s, dict)]
        own_name = _norm_name(state.get("system_name"))
        if own_name and items and all("StarSystem" in s for s in items):
            items = [s for s in items
                     if _norm_name(s.get("StarSystem")) == own_name]
        stations_out = items
        stations_count = len(items)
        stations_note = stations_source_note or STATIONS_DEFAULT_NOTE

    if active_missions is None:
        missions_out = None
        missions_note = NO_MISSIONS_NOTE
    elif not _norm_name(state.get("system_name")):
        missions_out = []
        missions_note = ("список заданий не отфильтрован: имя системы игрока "
                         "по журналу не определено")
    else:
        missions_out = missions_for_system(active_missions,
                                           state.get("system_name"))
        missions_note = "заданий системы «%s» по системе назначения: %d" % (
            state.get("system_name"), len(missions_out))

    return {
        "system_name": state.get("system_name"),
        "system_address": state.get("system_address"),
        "fss_summary": _fss_summary(state),
        "signals_by_group": _group_signals(state),
        "scanned_bodies": sorted(state.get("fss_scanned_body_names") or [],
                                 key=str.lower),
        "dss_completed_bodies": sorted(state.get("dss_completed_bodies") or [],
                                       key=str.lower),
        "quick_overview": _quick_overview(state),
        "known_stations": stations_out,
        "stations_count": stations_count,
        "stations_source_note": stations_note,
        "missions": missions_out,
        "missions_count": None if missions_out is None else len(missions_out),
        "missions_note": missions_note,
        "files_read": list(state.get("files_read") or []),
        "notes": notes,
    }