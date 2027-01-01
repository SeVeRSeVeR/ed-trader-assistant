"""Движок наличия кораблей/модулей на станциях и план закупки (без Qt и без сети).

Читает объектные таблицы local_cache.db через app/cache_db (sqlite3) и локальные
файлы игры (Outfitting.json, Shipyard.json, Loadout из хвоста журнала) через
journal_tracker. Сетевых импортов здесь нет и быть не должно (offline-правило
проекта): загрузку из интернета выполняет только подпроцесс
tools/sync/fetch_equipment.py через sync_service.fetch_equipment_data.

Источники и даты проверки — docs/equipment_market_and_fits.md (2026-12-27).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from app import cache_db, journal_tracker, module_access, module_slot_fit

EQUIP_CACHE_TTL_S = 24 * 3600.0
STALE_AGE_DAYS = 30.0  # эвристика текстовой пометки возраста данных станции

GRP_LABELS_RU = {
    "ml": "Добыча: лазер", "rf": "Очиститель руды (Refinery)",
    "cc": "Контроллер сборщиков", "pc": "Геологоразведчик (лимпеты)",
    "ss": "Сканер поверхности DSS", "cr": "Грузовой трюм",
    "sg": "Генератор щита", "scl": "Сейсм. заряды (ядра)",
    "abl": "Абразивный бластер", "sdm": "Подповерхностная ракета",
    "pwa": "Pulse Wave анализатор", "kw": "Сканер взяток (KWS)",
    "sb": "Усилитель щита", "ws": "Сканер вейков",
    "ch": "Глушилка (Chaff)", "po": "Противоракетная защита",
    "hs": "Тепловая граната", "fs": "Топливный ковш",
    "hr": "Усиление корпуса", "am": "Ремкомплект модулей (AFMU)",
    "mc": "Оружие: Multi-Cannon", "bl": "Оружие: Beam Laser",
    "pl": "Оружие: лазер", "pa": "Оружие: плазменный ускоритель",
}

_PAD_RANK = {"S": 1, "M": 2, "L": 3}
# FIX-11 (D15 вердикта аудита 2026-12-28): шкала дополнена «H» (Guardian-рейтинг,
# реально встречается в ed.db — Guardian FSD Booster) и «Z» (явный last-resort
# плейсхолдеров); неизвестный рейтинг сортируется как Z (9). Дублируется в
# fit_engine._RATING_ORDER — объединение в один модуль отложено до 04-B.
_RATING_RANK = {"I": 0, "A": 1, "B": 2, "C": 3, "D": 4, "E": 5,
                "F": 6, "G": 7, "H": 8, "Z": 9}


def _parse_iso(ts):
    if not isinstance(ts, str) or not ts.strip():
        return None
    try:
        dt = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def age_hours_from_iso(ts, now=None) -> float | None:
    dt = _parse_iso(ts)
    if dt is None:
        return None
    now_dt = now or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    return max(0.0, (now_dt - dt).total_seconds() / 3600.0)


def format_age_ru(hours: float | None) -> str:
    if hours is None:
        return "нет даты"
    if hours < 1:
        return "<1 ч"
    if hours < 48:
        return "%d ч" % int(round(hours))
    d = hours / 24.0
    return ("%.1f дн." % d) if d < 10 else ("%d дн." % int(round(d)))


def rarity_marks_by_symbol(db_path) -> dict:
    """FIX-4 (D4 вердикта аудита 2026-12-28): метки редкости модулей из ed.db
    (подключение mode=ro; запись в БД запрещена и невозможна на уровне URI).

    Возвращает {symbol.lower(): [метка, ...]}:
    - «Powerplay» — extra_json.powerplay/pp (в ed.db 19 модулей);
    - «доступ по entitlement: <код>» — fdev_outfitting.entitlement (283 строки;
      ветки ELITE_SPECIFIC_V_POWER_*, ELITE_HORIZONS_V_GUARDIAN_* и др.;
      entitlement 'removed' -> «снят с продажи (данные FDev)»);
    - «только корабль: <имена>» — extra_json.ship (id из ships.name ed.db);
    - «преинженерный/CG» — extra_json.preEngineered.

    При недоступной/старой БД возвращает пустой словарь: метки не показываются,
    поиск наличия не ломается (метки — дополнение, а не условие выдачи).
    Дубли меток (несколько строк ed.db на один symbol) схлопываются без дублей,
    порядок вставки сохраняется (F-EQ-2)."""
    marks: dict = {}
    try:
        import sqlite3 as _sqlite3
        from pathlib import Path as _Path
        db_path = _Path(db_path)
        if not db_path.exists():
            return marks
        con = _sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            cur = con.cursor()
            ship_names = {str(r[0]).lower(): str(r[1]) for r in
                          cur.execute("SELECT id, name FROM ships") if r[0] and r[1]}
            for sym, ex_j in cur.execute("SELECT symbol, extra_json FROM modules "
                                         "WHERE symbol IS NOT NULL AND extra_json IS NOT NULL"):
                try:
                    ex = json.loads(ex_j)
                except (ValueError, TypeError):
                    continue
                if not isinstance(ex, dict):
                    continue
                key = str(sym).lower()
                lst = marks.setdefault(key, [])
                if ex.get("powerplay") or ex.get("pp"):
                    lst.append("Powerplay")
                ship_v = ex.get("ship")
                if isinstance(ship_v, str) and ship_v.strip():
                    ship_v = [ship_v]
                if isinstance(ship_v, list) and ship_v:
                    names = [ship_names.get(str(s).strip().lower(), str(s).strip())
                             for s in ship_v if str(s).strip()]
                    if names:
                        lst.append("только корабль: " + " / ".join(names))
                if ex.get("preEngineered"):
                    lst.append("преинженерный/CG")
                # W1-J2: Merc-модули получают явную метку валюты (preEngineered —
                # словарь с availability/mercCoin; булево preEngineered-legacy не
                # затрагивается — существующие ожидаемые метки не меняются).
                pre_v = ex.get("preEngineered")
                if isinstance(pre_v, dict):
                    _avail = str(pre_v.get("availability") or "").strip().lower()
                    _mc = pre_v.get("mercCoin")
                    if _mc is None:
                        _mc = ex.get("mercCoin")
                    if _avail == "merccoin" or (isinstance(_mc, (int, float))
                                                and not isinstance(_mc, bool) and _mc > 0):
                        lst.append("за Merc Coins")
            for sym, ent in cur.execute(
                    "SELECT symbol, entitlement FROM fdev_outfitting "
                    "WHERE entitlement IS NOT NULL AND entitlement != ''"):
                key = str(sym or "").lower()
                if not key:
                    continue
                ent_s = str(ent).strip()
                mark = ("снят с продажи (данные FDev)" if ent_s.lower() == "removed"
                        else "доступ по entitlement: " + ent_s)
                marks.setdefault(key, []).append(mark)
        finally:
            con.close()
    except Exception:  # noqa: BLE001 — метки редкости не должны ронять UI
        return {}
    # F-EQ-2 (2026-12-28): в ed.db на один symbol может приходиться несколько строк
    # (модулей) — дедуп меток с СОХРАНЕНИЕМ порядка вставки (dict.fromkeys).
    # Модель «метка на вариант vs на символ» не меняется.
    return {k: list(dict.fromkeys(v)) for k, v in marks.items()}


def extra_fields_by_symbol(db_path, keys) -> dict:
    """GAP-2 (D7 вердикта 2026-12-28): поля extra_json модулей из ed.db (mode=ro)
    для карточки живучести — {symbol.lower(): {key: value}} только по запрошенным
    ключам (regen/brokenregen/explres/kinres/thermres у щитов и т.п.). В каталог
    data_layer доставлены не все ключи extra_json; здесь — точечное чтение.
    При недоступной БД — пустой словарь."""
    out: dict = {}
    try:
        import sqlite3 as _sqlite3
        from pathlib import Path as _Path
        db_path = _Path(db_path)
        if not db_path.exists():
            return out
        keys = tuple(str(k) for k in keys or ())
        if not keys:
            return out
        con = _sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            for sym, ex_j in con.execute(
                    "SELECT symbol, extra_json FROM modules "
                    "WHERE symbol IS NOT NULL AND extra_json IS NOT NULL"):
                try:
                    ex = json.loads(ex_j)
                except (ValueError, TypeError):
                    continue
                if not isinstance(ex, dict):
                    continue
                got = {k: ex[k] for k in keys if k in ex}
                if got:
                    out[str(sym).lower()] = got
        finally:
            con.close()
    except Exception:  # noqa: BLE001 — карточка живучести не должна ронять UI
        return {}
    return out


def module_label(m: dict, marks: list | None = None) -> str:
    """Подпись модуля для списков и таблиц: англ. название из БД + класс/рейтинг
    (+ турель/гимбал) + русская КАТЕГОРИЯ группы. Перевод названий модулей здесь
    НЕ подмешивается: RU-имя конкретного модуля берётся отдельно через
    i18n.module_name_ru(symbol) из data/fdevids/module_ru.json (детали фита,
    «Помощь» §18; см. docs/equipment_market_and_fits.md §6).

    FIX-4 (D4): метки редкости (marks или m['rarity_marks']) добавляются в конец
    подписи через « | » — пикер «Где купить», таблица фита и план закупки."""
    name = str(m.get("name") or m.get("item_name") or m.get("symbol") or "—")
    cls = m.get("cls") if m.get("cls") is not None else m.get("item_cls")
    rating = m.get("rating") or m.get("item_rating") or ""
    mount = m.get("mount") or ""
    if not cls:
        spec = "Utility%s" % ((" " + rating) if rating else "")
    else:
        spec = "%s %s" % (cls, rating)
        if mount == "T":
            spec += ", турель"
        elif mount == "G":
            spec += ", гимбал"
    grp = m.get("grp") or ""
    cat_ru = GRP_LABELS_RU.get(grp)
    if not cat_ru:
        name_l = name.strip().lower()
        name_cat = {
            "mining laser": "Добыча: лазер", "refinery": "Очиститель руды (Refinery)",
            "collector limpet controller": "Контроллер сборщиков",
            "prospector limpet controller": "Геологоразведчик (лимпеты)",
            "detailed surface scanner": "Сканер поверхности DSS",
            "cargo rack": "Грузовой трюм", "shield generator": "Генератор щита",
            "abrasion blaster": "Абразивный бластер",
            "seismic charge launcher": "Сейсм. заряды (ядра)",
        }.get(name_l)
        cat_ru = name_cat
    if not cat_ru:
        cat_ru = "Модуль Utility" if not cls else (
            "Внутренний модуль" if m.get("category") == "internal" else "Модуль/оружие")
    base = "%s [%s] — %s" % (name, spec.strip(), cat_ru)
    if marks is None:
        marks = m.get("rarity_marks") or []
    if marks:
        base += " | " + "; ".join(str(x) for x in marks)
    return base


def station_max_pad(st: dict) -> str | None:
    lp, mp, sp = st.get("large_pads"), st.get("medium_pads"), st.get("small_pads")
    if lp is None and mp is None and sp is None:
        return None
    if (lp or 0) > 0:
        return "L"
    if (mp or 0) > 0:
        return "M"
    if (sp or 0) > 0:
        return "S"
    return None


def can_land_pad(ship_pad: str | None, st_max_pad: str | None) -> bool:
    """Станция принимает корабль пад-размера ship_pad, если максимальный пад
    станции НЕ МЕНЬШЕ корабля (например корабль L -> нужен max_pad 'L')."""
    if not ship_pad or not st_max_pad:
        return False
    return _PAD_RANK.get(st_max_pad, 0) >= _PAD_RANK.get(ship_pad, 99)


def _euclid(a, b) -> float:
    return float(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2) ** 0.5)


def estimate_jumps_map(anchor_name: str, anchor_xyz,
                       system_points: dict, jump_range_ly: float) -> dict:
    """[ОЦЕНКА] Число прыжков BFS по системам охвата: ребро есть, если расстояние
    между системами по прямой <= jump_range_ly. Не учитывает пермиты систем и
    маршрутный поиск игры. Возвращает {lower(system_name): int | None}; для
    систем вне компоненты связности ключа может не быть (считать None)."""
    jr = max(0.1, float(jump_range_ly or 15.0))
    nodes = {}
    for key, val in (system_points or {}).items():
        if val is not None and len(val) == 3:
            nodes[str(key).lower()] = (str(key), (float(val[0]), float(val[1]), float(val[2])))
    akey = str(anchor_name or "").strip().lower()
    if anchor_xyz is not None:
        nodes.setdefault(akey, (str(anchor_name).strip(),
                                (float(anchor_xyz[0]), float(anchor_xyz[1]), float(anchor_xyz[2]))))
    if akey not in nodes:
        return {}
    keys = list(nodes.keys())
    adj = {k: [] for k in keys}
    for i, k1 in enumerate(keys):
        p1 = nodes[k1][1]
        for k2 in keys[i + 1:]:
            d = _euclid(p1, nodes[k2][1])
            if d <= jr + 1e-6:
                adj[k1].append(k2)
                adj[k2].append(k1)
    dist = {akey: 0}
    queue = [akey]
    qi = 0
    while qi < len(queue):
        cur = queue[qi]
        qi += 1
        for nxt in adj[cur]:
            if nxt not in dist:
                dist[nxt] = dist[cur] + 1
                queue.append(nxt)
    return dist


def _norm_mount_codes(value, warnings: list):
    """W3-J1: weapon_mount -> множество кодов {'F','G','T'} или None.
    Принимает код/список; полные слова Fixed/Gimbal/Turret — регистронезависимо;
    неизвестные коды игнорируются с записью в warnings (старый код не падает)."""
    if value is None:
        return None
    vals = value if isinstance(value, (list, tuple, set, frozenset)) else [value]
    out = set()
    for x in vals:
        s = str(x or "").strip().upper()
        s = {"FIXED": "F", "GIMBAL": "G", "TURRET": "T"}.get(s, s)
        if s in ("F", "G", "T"):
            out.add(s)
        elif s:
            warnings.append("фильтр weapon_mount: неизвестный код монтажа «%s» "
                            "проигнорирован (допустимы F/G/T)" % s)
    return out or None


def _norm_damage_types(value, warnings: list):
    """W3-J1: required_damage_types -> множество букв {'T','K','E','A'} или
    None; неизвестные буквы игнорируются с записью в warnings."""
    if not value:
        return None
    vals = value if isinstance(value, (list, tuple, set, frozenset)) else [value]
    out = set()
    for x in vals:
        s = str(x or "").strip().upper()
        if s in ("T", "K", "E", "A"):
            out.add(s)
        elif s:
            warnings.append("фильтр required_damage_types: неизвестная буква «%s» "
                            "проигнорирована (допустимы T/K/E/A)" % s)
    return out or None


def filter_availability_rows(rows, *, kind, symbol=None, name=None, cls=None,
                             rating=None, any_variant=False, anchor_name,
                             anchor_xyz=None, radius_ly=20.0, only_system=False,
                             max_jumps=None, max_ls=None, ship_pad=None,
                             jump_range_ly=15.0, catalog_cost_by_symbol=None,
                             catalog_cost_by_ship=None, now=None,
                             rarity_by_symbol=None, catalog_merc_by_symbol=None,
                             slot_context=None, ship_id_for_slot=None, db_path=None,
                             weapon_mount=None, required_damage_types=None,
                             max_price_cr=None, max_merc_coins=None,
                             only_cr=False, max_age_hours=None,
                             exclude_ls_unknown=True, installed_symbols=None):
    """Чистая фильтрация плоских строк equip_fetch_joined -> (список позиций, meta).

    meta['error'] заполняется, если невозможно определить координаты якоря и
    расстояния (при only_system=True координаты не нужны — фильтр строго по
    совпадению system_name). meta['warnings'] — список честных предупреждений
    (W3-J1: например, недоступный каталог модулей при активном фильтре
    монтажа/типа урона).

    W3-J1 (новые необязательные параметры; дефолты НЕ меняют старое поведение):
    - slot_context/ship_id_for_slot/db_path — проверка «модуль помещается в
      слот корабля» через module_slot_fit.check_module_in_ship_slot
      (slot_context=None — проверка не выполняется, поле позиции slot_fit=None);
      результат кладётся в поле позиции slot_fit ОТДЕЛЬНО от статуса площадки
      станции (ship_pad) — это разные проверки;
    - weapon_mount — 'F'/'G'/'T' (фактические коды modules.mount ed.db) или
      список кодов: оставляются только оружие с этим монтажем; модули без
      монтажа (внутренние) при активном фильтре исключаются со счётчиком
      mount_excluded; если монтажа нет ни в строке, ни в каталоге ed.db —
      позиция НЕ отсеивается скрытно, а помечается filter_data_missing=True
      с предупреждением в meta['warnings'];
    - required_damage_types — буквы {'T','K','E','A'} (семантика «И»: доля
      каждого типа в extra.damagedist > 0); неизвестные буквы игнорируются с
      записью в meta['warnings'];
    - max_price_cr — потолок цены в CR; НИКОГДА не сравнивается с Merc
      Coins/arc_price (позиции price_kind='merc_coins' не проверяются);
    - max_merc_coins — потолок в Merc Coins для позиций price_kind=
      'merc_coins' (или с известной merc_coins_price); неизвестная цена Merc
      при включённом потолке исключается со счётчиком price_cap_excluded;
    - only_cr=False по умолчанию (старое поведение общего поиска); True —
      только позиции за обычные CR (module_access.is_cr_only_eligible) без
      Powerplay/removed-отметок; остальные — merc_or_special_excluded;
    - max_age_hours — потолок возраста подтверждения состава станции;
      неизвестный возраст отсекается со счётчиками age_excluded и
      age_unknown_excluded;
    - exclude_ls_unknown=True по умолчанию — ровно текущее поведение max_ls
      при неизвестной дистанции; False — станции с неизвестным LS остаются с
      полем ls_unknown=True (счётчик ls_unknown_kept), известные превышения
      max_ls по-прежнему отсекаются в ls_excluded;
    - installed_symbols — скрыть позиции с этими символами (symbol.lower())
      со счётчиком installed_excluded.

    Все существующие ключи meta (включая счётчики stats) и поля выходных
    позиций сохранены без изменений."""
    catalog_cost_by_symbol = {str(k).lower(): v for k, v in (catalog_cost_by_symbol or {}).items()}
    catalog_cost_by_ship = dict(catalog_cost_by_ship or {})
    # W1-J2: каталожные цены в Merc Coins по symbol (mercCoin ed.db) — для
    # распознавания Merc-позиций и совместимости со старым кэшем arc_price.
    _merc_in = catalog_merc_by_symbol or {}
    catalog_merc_by_symbol = {}
    for k, v in _merc_in.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            catalog_merc_by_symbol[str(k).lower()] = int(v)

    # W3-J1: нормализация новых необязательных фильтров (дефолты = старое
    # поведение). Коды монтажа — фактические значения SELECT DISTINCT mount
    # из ed.db: 'F', 'G', 'T'. Неизвестные коды/буквы не роняют старый код,
    # а игнорируются с записью в meta['warnings'].
    warnings: list = []
    _mount_set = _norm_mount_codes(weapon_mount, warnings)
    _dd_set = _norm_damage_types(required_damage_types, warnings)
    _installed_set = {str(s).strip().lower() for s in (installed_symbols or ())
                      if str(s or "").strip()}
    _merc_unknown_note = False
    # Карта свойств модулей из каталога ed.db (ОДИН пакетный SQL на выдачу;
    # mount/damagedist в строках Spansh-кэша может отсутствовать) — нужна
    # фильтрам монтажа/типа урона и restricted-проверке слота.
    _mod_info: dict = {}
    if kind == "module" and (_mount_set or _dd_set or slot_context is not None):
        try:
            _mod_info = module_slot_fit.module_info_map_by_symbols(
                (str(r.get("item_symbol") or "") for r in rows), db_path=db_path)
        except Exception:  # noqa: BLE001 — каталог не должен ронять фильтр
            _mod_info = {}
    if kind == "module" and (_mount_set or _dd_set) and not _mod_info \
            and module_slot_fit.catalog_available(db_path):
        # каталог на диске есть, но ни один символ выдачи в нём не найден
        warnings.append("каталог модулей не содержит символов выдачи — фильтр "
                        "монтажа/типа урона работал по полям строк")
    elif kind == "module" and (_mount_set or _dd_set) and not _mod_info:
        warnings.append("каталог модулей недоступен — фильтр монтажа/типа урона "
                        "мог пропустить позиции без данных")
    a_norm = str(anchor_name or "").strip().lower()
    if anchor_xyz is None:
        pts = [(r["x"], r["y"], r["z"]) for r in rows
               if str(r.get("system_name") or "").strip().lower() == a_norm
               and r.get("x") is not None and r.get("y") is not None and r.get("z") is not None]
        if pts:
            anchor_xyz = (sum(p[0] for p in pts) / len(pts),
                          sum(p[1] for p in pts) / len(pts),
                          sum(p[2] for p in pts) / len(pts))
    if anchor_xyz is None and not only_system:
        return [], {"error": ("Координаты системы-якоря «%s» неизвестны в локальной базе. "
                              "Запустите синхронизацию наличия или выберите систему из списка.") % anchor_name,
                    "count": 0}

    scope_rows = []
    stats = {"scope_excluded": 0, "bulkhead_skipped": 0, "ls_excluded": 0,
             "unknown_ls_excluded": 0, "pad_excluded": 0, "jumps_excluded": 0,
             "no_coords": 0,
             # W3-J1: счётчики отсева новых фильтров (существующие ключи выше
             # сохранены без изменений — старые тесты не затрагиваются)
             "slot_excluded": 0, "mount_excluded": 0, "damage_type_excluded": 0,
             "price_cap_excluded": 0, "merc_or_special_excluded": 0,
             "age_excluded": 0, "age_unknown_excluded": 0,
             "installed_excluded": 0, "ls_unknown_kept": 0}
    radius_ly = float(radius_ly or 0)
    for r in rows:
        s_low = str(r.get("system_name") or "").strip().lower()
        if only_system:
            if s_low != a_norm:
                stats["scope_excluded"] += 1
                continue
            dist_ly = 0.0
            if r.get("x") is not None and anchor_xyz is not None:
                dist_ly = _euclid((r["x"], r["y"], r["z"]), anchor_xyz)
        else:
            if r.get("x") is None or r.get("y") is None or r.get("z") is None:
                stats["no_coords"] += 1
                continue
            dist_ly = _euclid((r["x"], r["y"], r["z"]), anchor_xyz)
            if dist_ly > radius_ly + 1e-6:
                stats["scope_excluded"] += 1
                continue
        r2 = dict(r)
        r2["_dist_ly"] = dist_ly
        scope_rows.append(r2)

    sys_pts = {}
    for r in scope_rows:
        if r.get("x") is not None and r.get("y") is not None and r.get("z") is not None:
            sys_pts.setdefault(r["system_name"], (r["x"], r["y"], r["z"]))
    jumps_map = (estimate_jumps_map(anchor_name, anchor_xyz, sys_pts, jump_range_ly)
                 if not only_system else {})

    want_sym = str(symbol or "").strip().lower()
    want_name = str(name or "").strip().lower()
    out = []
    for r in scope_rows:
        if kind == "module":
            if r.get("ship_restriction"):
                stats["bulkhead_skipped"] += 1
                continue
            i_sym = str(r.get("item_symbol") or "").lower()
            i_name = str(r.get("item_name") or "").strip().lower()
            if any_variant:
                if not want_name or i_name != want_name:
                    continue
            elif want_sym:
                if i_sym != want_sym:
                    continue
            else:
                if not want_name or i_name != want_name:
                    continue
                if cls is not None and r.get("item_cls") != cls:
                    continue
                if rating and str(r.get("item_rating") or "").upper() != str(rating).upper():
                    continue
        else:
            iname = str(r.get("item_ship_name") or "")
            if not want_name or cache_db.ship_compact_key(iname) != cache_db.ship_compact_key(want_name):
                continue

        ls_v = r.get("distance_ls")
        ls_unknown = False
        if max_ls and max_ls > 0:
            if ls_v is None:
                if exclude_ls_unknown:
                    # дефолт True — ровно старое поведение
                    stats["unknown_ls_excluded"] += 1
                    continue
                # W3-J1: станции с неизвестной дистанцией остаются с пометкой
                ls_unknown = True
                stats["ls_unknown_kept"] += 1
            elif ls_v > max_ls:
                stats["ls_excluded"] += 1
                continue
        if ship_pad and not can_land_pad(ship_pad, station_max_pad(r)):
            stats["pad_excluded"] += 1
            continue
        j = jumps_map.get(str(r.get("system_name") or "").strip().lower()) if not only_system else 0
        if max_jumps and max_jumps > 0:
            if j is None or j > max_jumps:
                stats["jumps_excluded"] += 1
                continue

        # W3-J1: новые необязательные фильтры (после существующих scope/LS/pad/
        # jumps — порядок счётчиков meta['stats'] сохранён для старых ключей).
        sym_low_r = str(r.get("item_symbol") or "").strip().lower()
        filter_data_missing = False
        if _installed_set and sym_low_r in _installed_set:
            stats["installed_excluded"] += 1
            continue
        slot_fit = None
        if kind == "module" and slot_context is not None:
            _mi = _mod_info.get(sym_low_r) or {
                "symbol": r.get("item_symbol"), "name": r.get("item_name"),
                "category": r.get("item_category"), "class": r.get("item_cls"),
                "rating": r.get("item_rating"), "grp": None,
                "mount": r.get("mount"), "extra": {}}
            slot_fit = module_slot_fit.check_module_in_ship_slot(
                _mi, ship_id_for_slot, slot_context, db_path=db_path)
            if not slot_fit.get("fits"):
                stats["slot_excluded"] += 1
                continue
        mount_val = None
        if kind == "module":
            _mi_m = _mod_info.get(sym_low_r)
            if _mi_m is not None:
                # каталог знает модуль: его mount авторитетен (None = монтажа нет)
                mount_val = _mi_m.get("mount")
            else:
                mount_val = r.get("mount") or r.get("item_mount") or None
            if _mount_set:
                if mount_val is None and _mi_m is None and not (r.get("mount") or r.get("item_mount")):
                    # монтажа нет ни в строке, ни в каталоге — НЕ отсеиваем
                    # скрытно, помечаем позицию
                    filter_data_missing = True
                elif mount_val is None:
                    # модуль без монтажа (внутренний) при активном фильтре
                    # монтажа оружия исключается
                    stats["mount_excluded"] += 1
                    continue
                elif str(mount_val).strip().upper() not in _mount_set:
                    stats["mount_excluded"] += 1
                    continue
        if _dd_set and kind == "module":
            _mi_d = _mod_info.get(sym_low_r)
            dd = ((_mi_d or {}).get("extra") or {}).get("damagedist")
            if not isinstance(dd, dict):
                dd = r.get("damagedist") or r.get("item_damagedist")
            if not isinstance(dd, dict):
                if _mi_d is not None:
                    # каталог знает модуль и damagedist у него нет — модуль не
                    # несёт требуемых типов урона (не оружие) под фильтр «И»
                    stats["damage_type_excluded"] += 1
                    continue
                # данных нет ни в строке, ни в каталоге — НЕ отсеиваем скрытно
                filter_data_missing = True
            elif any(float(dd.get(ch) or 0) <= 0 for ch in _dd_set):
                # семантика «И»: доля каждого требуемого типа должна быть > 0
                stats["damage_type_excluded"] += 1
                continue

        sp = r.get("item_price")
        station_price = int(sp) if isinstance(sp, (int, float)) and sp > 0 else None
        # W1-J2: BuyMercCoinsPrice — цена в MERC COINS (схема EDDN outfitting-v3),
        # НЕ ARX. Новое поле записи — item_merc_coins_price; старое arc_price из
        # legacy-кэша распознаётся хелпером совместимости module_access и НИКОГДА
        # не показывается как «ARX».
        arc_v = r.get("item_arc_price")
        merc_v = r.get("item_merc_coins_price")
        merc_row_i = (int(round(merc_v)) if isinstance(merc_v, (int, float))
                      and not isinstance(merc_v, bool) and merc_v > 0 else None)
        if kind == "module":
            cat_price = catalog_cost_by_symbol.get(str(r.get("item_symbol") or "").lower())
            disp_item = {"name": r.get("item_name"), "cls": r.get("item_cls"),
                         "rating": r.get("item_rating"), "category": r.get("item_category")}
            # FIX-4: метки редкости (Powerplay/entitlement/корабельная/preEng) —
            # в подписи позиции и в строке результата (плашка в таблице «Где купить»)
            marks = (rarity_by_symbol or {}).get(str(r.get("item_symbol") or "").lower()) or []
            label = module_label(disp_item, marks=marks)
            disp_name = r.get("item_name") or r.get("item_symbol") or "—"
        else:
            ckey = cache_db.ship_compact_key(r.get("item_ship_name"))
            cat_price = catalog_cost_by_ship.get(ckey)
            label = str(r.get("item_ship_name") or "—")
            disp_name = label
            marks = []
        merc_ref = None
        currency_note = None
        if kind == "module" and station_price is None:
            sym_low = str(r.get("item_symbol") or "").lower()
            cat_merc_v = catalog_merc_by_symbol.get(sym_low)
            if merc_row_i is not None:
                # новая запись: цена станции прямо в Merc Coins
                price, price_kind = None, "merc_coins"
                merc_ref = merc_row_i
            elif isinstance(arc_v, (int, float)) and not isinstance(arc_v, bool) and arc_v > 0:
                # legacy-запись кэша (arc_price из старого разбора BuyMercCoinsPrice)
                legacy = module_access.resolve_legacy_arx_price(
                    arc_v, catalog_merc_coins=cat_merc_v,
                    mod={"symbol": r.get("item_symbol"), "name": r.get("item_name"),
                         "rating": r.get("item_rating"),
                         "merc_coins_price": None})
                if legacy is not None and legacy.get("display") == "merc_coins":
                    price, price_kind = None, "merc_coins"
                    merc_ref = legacy.get("merc_coins")
                else:
                    # нет доказанного источника ARX — ARX НЕ выводим: кредитная
                    # цена каталога с пометкой «валюту перепроверьте»
                    price = cat_price
                    price_kind = "catalog" if cat_price is not None else "unknown"
                    currency_note = (legacy or {}).get("note")
            elif cat_merc_v is not None:
                # каталог знает, что модуль продаётся за Merc Coins
                price, price_kind = None, "merc_coins"
                merc_ref = cat_merc_v
            else:
                price = cat_price
                price_kind = "catalog" if cat_price is not None else "unknown"
        else:
            price = station_price if station_price is not None else cat_price
            price_kind = ("station" if station_price is not None
                          else ("catalog" if cat_price is not None else "unknown"))
            if kind == "module":
                # справочное поле (кредитная цена остаётся кредитной)
                merc_ref = merc_row_i

        # W3-J1: только за обычные CR (классификация module_access) — после
        # вычисления price_kind/merc_ref. Merc/CG/Powerplay/removed позиции
        # идут в merc_or_special_excluded.
        if only_cr and kind == "module":
            _special = price_kind == "merc_coins"
            if not _special:
                _mk_marks = {str(x) for x in marks}
                if "Powerplay" in _mk_marks or any(m.startswith("снят с продажи")
                                                   for m in _mk_marks):
                    _special = True
                else:
                    try:
                        _cls_res = module_access.classify_module({
                            "symbol": r.get("item_symbol"),
                            "name": r.get("item_name"),
                            "rating": r.get("item_rating"),
                            "merc_coins_price": (merc_ref if price_kind == "merc_coins" else None),
                            "extra": (_mod_info.get(sym_low_r) or {}).get("extra"),
                            "ship_restriction": r.get("ship_restriction")})
                        _special = not _cls_res.get("is_cr_only_eligible")
                    except Exception:  # noqa: BLE001 — классификация не роняет фильтр
                        _special = False
            if _special:
                stats["merc_or_special_excluded"] += 1
                continue
        # W3-J1: потолки цены. max_price_cr НИКОГДА не сравнивается с Merc
        # Coins/arc_price; max_merc_coins применяется к Merc-позициям (или
        # позициям с известной merc_coins_price).
        if max_price_cr is not None and kind == "module" and price_kind != "merc_coins":
            if price is not None and price > max_price_cr:
                stats["price_cap_excluded"] += 1
                continue
        if max_merc_coins is not None and kind == "module":
            if price_kind == "merc_coins":
                if merc_ref is None:
                    # цена Merc Coins неизвестна при включённом потолке —
                    # позицию не показываем как «прошедшую по цене»
                    currency_note = "цена Merc Coins неизвестна при включённом потолке"
                    stats["price_cap_excluded"] += 1
                    _merc_unknown_note = True
                    continue
                if merc_ref > max_merc_coins:
                    stats["price_cap_excluded"] += 1
                    continue
            elif merc_ref is not None and merc_ref > max_merc_coins:
                stats["price_cap_excluded"] += 1
                continue

        src_ts = r.get("outfitting_updated_at") if kind == "module" else r.get("shipyard_updated_at")
        age_basis = "подтверждение состава на станции"
        if not src_ts:
            src_ts = r.get("source_synced_at")
            age_basis = "время скачивания в нашу БД (дата источника отсутствует)"
        age_h = age_hours_from_iso(src_ts, now=now)
        # W3-J1: потолок возраста подтверждения состава станции; неизвестный
        # возраст отсекается с отдельным счётчиком age_unknown_excluded.
        if max_age_hours is not None:
            if age_h is None:
                stats["age_excluded"] += 1
                stats["age_unknown_excluded"] += 1
                continue
            if age_h > float(max_age_hours):
                stats["age_excluded"] += 1
                continue
        out.append({
            "kind": kind, "market_id": r.get("market_id"),
            "station_name": r.get("name"), "system_name": r.get("system_name"),
            "body_name": r.get("body_name"), "station_type": r.get("station_type"),
            "distance_ly": round(r["_dist_ly"], 2),
            "distance_ls": ls_v, "jumps": j,
            "item_label": label, "name": disp_name,
            "symbol": r.get("item_symbol"), "cls": r.get("item_cls"),
            "rating": r.get("item_rating"), "rarity_marks": marks,
            "price": price, "station_price": station_price,
            "catalog_price": cat_price, "price_kind": price_kind,
            "merc_coins_price": merc_ref, "currency_note": currency_note,
            "age_h": age_h, "age_text": format_age_ru(age_h), "age_basis": age_basis,
            "source_ts": src_ts,
            "stale": bool(age_h is not None and age_h > STALE_AGE_DAYS * 24.0),
            "large_pads": r.get("large_pads"), "medium_pads": r.get("medium_pads"),
            "small_pads": r.get("small_pads"), "max_pad": station_max_pad(r),
            "is_planetary": r.get("is_planetary"), "data_source": r.get("source"),
            "synced_at": r.get("source_synced_at"),
            # W3-J1: новые поля позиции (существующие ключи выше сохранены)
            "mount": mount_val,
            "mount_label_ru": (module_slot_fit.mount_label_ru(mount_val)
                               if kind == "module" else None),
            "slot_fit": slot_fit,
            "ls_unknown": ls_unknown,
            "filter_data_missing": filter_data_missing,
        })
    out.sort(key=lambda d: (d["distance_ly"], d["jumps"] if d["jumps"] is not None else 999999,
                            d["distance_ls"] if d["distance_ls"] is not None else 1e12,
                            str(d["station_name"] or "").lower()))
    meta = {
        "count": len(out), "stations_count": len({d["market_id"] for d in out}),
        "anchor_name": anchor_name, "anchor_xyz": anchor_xyz,
        "radius_ly": radius_ly, "only_system": bool(only_system),
        "jump_range_ly": jump_range_ly, "error": None,
        **stats,
    }
    meta["warnings"] = warnings
    if _merc_unknown_note:
        meta["warnings"].append(
            "есть позиции за Merc Coins с неизвестной ценой — отсеяны "
            "потолком max_merc_coins (счётчик price_cap_excluded)")
    return out, meta


def search_availability(db_path, kind, **filters):
    rows = cache_db.equip_fetch_joined(Path(db_path), kind)
    return filter_availability_rows(rows, kind=kind, **filters)


def read_player_installed_loadout(journal_dir=None, tail_bytes: int = 2 * 1024 * 1024) -> dict | None:
    """Последнее событие Loadout в хвосте журнала: ship_id (Ship.lower()),
    ship_label (ShipName), timestamp и item_list — список Item модулей с
    сохранением повторов (мультимножество для точного сравнения фита).

    FIX-8 (D10 вердикта 2026-12-28): дополнительно items_detail — тот же
    порядок, что у item_list, но с полями on (флаг On модуля) и health
    (целость 0..1 из журнала; None если поля нет). АРИФМЕТИКУ fit_engine
    это не меняет (арбитраж №2 вердикта) — видимость только."""
    path = journal_tracker.newest_journal_path(journal_dir)
    if path is None:
        return None
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            start = max(0, size - int(tail_bytes))
            fh.seek(start)
            raw = fh.read().decode("utf-8", errors="replace")
        lines = raw.splitlines()[1:] if start > 0 else raw.splitlines()
    except OSError:
        return None
    last = None
    for line in lines:
        if '"Loadout"' not in line:
            continue
        try:
            ev = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(ev, dict) or ev.get("event") != "Loadout":
            continue
        mods = [m for m in (ev.get("Modules") or []) if isinstance(m, dict) and m.get("Item")]
        items = [str(m["Item"]).strip().lower() for m in mods]
        detail = []
        for m in mods:
            on_v = m.get("On")
            health_v = m.get("Health")
            detail.append({
                "item": str(m["Item"]).strip().lower(),
                "on": (bool(on_v) if isinstance(on_v, bool) else None),
                "health": (float(health_v) if isinstance(health_v, (int, float))
                           and not isinstance(health_v, bool) else None),
            })
        last = {
            "ship_id": (str(ev.get("Ship")).strip().lower()
                        if isinstance(ev.get("Ship"), str) else None),
            "ship_label": (str(ev.get("ShipName")).strip()
                           if isinstance(ev.get("ShipName"), str) else ""),
            "timestamp": ev.get("timestamp"),
            "item_list": items,
            "items_detail": detail,
        }
    return last


def build_local_import_stations(journal_dir=None, catalog=None) -> dict:
    """Нормализованные станции из Outfitting.json и Shipyard.json игры.

    Файлы обрабатываются НЕЗАВИСИМО по своему StationName/StarSystem/MarketID —
    они могут быть записаны на разных станциях в разное время (проверено на
    реальных файлах игрока 2026-12-27)."""
    cat = catalog or {}
    mods_by_sym = {str(m["symbol"]).lower(): m for m in cat.get("modules") or []}
    edid_map = cat.get("edid_map") or {}
    ships = cat.get("ships") or []
    systems_xyz = cat.get("systems_xyz") or {}

    summary, issues = [], []
    stations = []
    out_raw = journal_tracker.read_json_file(journal_dir, "Outfitting.json")
    if isinstance(out_raw, dict) and out_raw.get("StationName") and isinstance(out_raw.get("Items"), list):
        try:
            mid = int(out_raw["MarketID"])
        except (KeyError, TypeError, ValueError):
            mid = None
        if mid is None:
            issues.append("Outfitting.json без MarketID — пропущен (безопасный ключ станции неизвестен).")
        else:
            sname = str(out_raw["StationName"])
            sysname = str(out_raw.get("StarSystem") or "")
            xyz = systems_xyz.get(sysname.lower())
            items = []
            for it in out_raw.get("Items") or []:
                if not isinstance(it, dict):
                    continue
                raw_name = str(it.get("Name") or "").strip()
                price = it.get("BuyPrice")
                price_i = int(price) if isinstance(price, (int, float)) and price > 0 else None
                # Проверено на живом Outfitting.json 2026-12-27: бывает BuyPrice=0
                # и BuyMercCoinsPrice=450. По схеме EDDN outfitting-v3.0
                # BuyMercCoinsPrice — цена в MERC COINS (не ARX!): W1-J2 — цена
                # пишется в новое поле merc_coins_price, arc_price больше не
                # используется под эту валюту. Если BuyPrice ненулевой — кредитная
                # цена остаётся кредитной, Merc-цена хранится справочно.
                arc = it.get("BuyMercCoinsPrice")
                merc_i = (int(round(arc)) if isinstance(arc, (int, float))
                          and not isinstance(arc, bool) and arc > 0 else None)
                hit = None
                try:
                    hit = edid_map.get(int(it.get("id")))
                except (TypeError, ValueError):
                    hit = None
                if hit is None and raw_name:
                    hit = mods_by_sym.get(raw_name.lower())
                if hit is not None:
                    items.append({"symbol": hit["symbol"], "name": hit["name"],
                                  "cls": hit["cls"], "rating": hit["rating"],
                                  "price": price_i, "arc_price": None,
                                  "merc_coins_price": merc_i,
                                  "category": hit["category"],
                                  "ship_restriction": None})
                elif raw_name:
                    restr = "корпусная броня" if "_armour_" in raw_name.lower() else None
                    items.append({"symbol": raw_name, "name": raw_name,
                                  "cls": None, "rating": None, "price": price_i,
                                  "arc_price": None, "merc_coins_price": merc_i,
                                  "category": None, "ship_restriction": restr})
            ts = out_raw.get("timestamp")
            stations.append({
                "market_id": mid, "name": sname, "system_name": sysname,
                "x": xyz[0] if xyz else None, "y": xyz[1] if xyz else None,
                "z": xyz[2] if xyz else None,
                "outfitting_updated_at": ts if isinstance(ts, str) else None,
                "has_outfitting": 1, "replace_modules": True, "replace_ships": False,
                "source": "game_files", "modules": items, "ships": [],
            })
            summary.append("Outfitting.json: %s (%s) — %d позиций, файл от %s [источник: файл игры]"
                           % (sname, sysname, len(items), ts or "без даты"))
    else:
        issues.append("Outfitting.json не найден или не содержит Items — откройте магазин модулей (Outfitting) на станции в игре.")

    sy_raw = journal_tracker.read_json_file(journal_dir, "Shipyard.json")
    if isinstance(sy_raw, dict) and sy_raw.get("StationName") and isinstance(sy_raw.get("PriceList"), list):
        try:
            mid = int(sy_raw["MarketID"])
        except (KeyError, TypeError, ValueError):
            mid = None
        if mid is None:
            issues.append("Shipyard.json без MarketID — пропущен.")
        else:
            sname = str(sy_raw["StationName"])
            sysname = str(sy_raw.get("StarSystem") or "")
            xyz = systems_xyz.get(sysname.lower())
            ships_list = []
            for p in sy_raw.get("PriceList") or []:
                if not isinstance(p, dict):
                    continue
                stype = str(p.get("ShipType") or "").strip()
                if not stype:
                    continue
                st_l = stype.lower()
                hit = next((s for s in ships
                            if str(s.get("id") or "").lower() == st_l
                            or str(s.get("journal_symbol") or "").lower() == st_l), None)
                price = p.get("ShipPrice")
                if not isinstance(price, (int, float)):
                    price = p.get("BuyPrice")
                price_i = int(price) if isinstance(price, (int, float)) and price > 0 else None
                ships_list.append({"name": hit["name"] if hit else stype,
                                   "symbol": stype, "price": price_i})
            ts = sy_raw.get("timestamp")
            stations.append({
                "market_id": mid, "name": sname, "system_name": sysname,
                "x": xyz[0] if xyz else None, "y": xyz[1] if xyz else None,
                "z": xyz[2] if xyz else None,
                "shipyard_updated_at": ts if isinstance(ts, str) else None,
                "has_shipyard": 1, "replace_modules": False, "replace_ships": True,
                "source": "game_files", "modules": [], "ships": ships_list,
            })
            summary.append("Shipyard.json: %s (%s) — %d кораблей в продаже, файл от %s [источник: файл игры]"
                           % (sname, sysname, len(ships_list), ts or "без даты"))
    else:
        issues.append("Shipyard.json не найден или не содержит PriceList — откройте верфь (Shipyard) на станции с кораблями.")
    return {"stations": stations, "summary": summary, "issues": issues}


def plan_shopping(positions, db_path, *, anchor_name, anchor_xyz=None,
                  radius_ly=20.0, only_system=False, max_jumps=None, max_ls=None,
                  ship_pad=None, jump_range_ly=15.0, catalog_cost_by_symbol=None,
                  catalog_merc_by_symbol=None):
    """Жадный план закупки позиций (минимум остановок по покрытию — эвристика,
    не точный TSP). positions: [{pos_key, label, symbol, cost}].

    Если у станции нет цены item_price — используется каталожная цена позиции/
    каталога с пометкой price_kind='catalog' (не выдумывается цена станции)."""
    positions = [dict(p) for p in positions or [] if p.get("symbol")]
    catalog_cost_by_symbol = {str(k).lower(): int(v) for k, v in (catalog_cost_by_symbol or {}).items()}
    # W1-J2: символы с каталожным признаком Merc Coins (mercCoin ed.db) —
    # не включаются в кредитный план закупки
    _cat_merc = {str(k).lower() for k, v in (catalog_merc_by_symbol or {}).items()
                 if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0}
    if not positions:
        return {"stops": [], "uncovered": [], "positions_total": 0,
                "positions_covered": 0, "total_cost": 0,
                "meta": {"count": 0, "anchor_name": anchor_name}}

    a_norm = str(anchor_name or "").strip().lower()
    all_rows = cache_db.equip_fetch_joined(Path(db_path), "module")
    needed_syms = {str(p["symbol"]).lower() for p in positions}
    st_info = {}
    sys_pts = {}
    ax = anchor_xyz
    if ax is None:
        ax = cache_db.equip_station_coords_for_name(db_path, anchor_name)
    if ax is None and not only_system:
        return {"stops": [], "uncovered": positions, "positions_total": len(positions),
                "positions_covered": 0, "total_cost": 0,
                "meta": {"error": "Координаты точки отсчёта неизвестны локально — выполните синхронизацию наличия."}}

    radius_ly = float(radius_ly or 0)
    scope_ids = set()
    for r in all_rows:
        mid = r.get("market_id")
        if mid in scope_ids:
            continue
        sname = str(r.get("system_name") or "")
        s_low = sname.strip().lower()
        if only_system:
            if s_low != a_norm:
                continue
            dist = 0.0
        else:
            if r.get("x") is None or r.get("y") is None or r.get("z") is None:
                continue
            dist = _euclid((r["x"], r["y"], r["z"]), ax)
            if dist > radius_ly + 1e-6:
                continue
        ls_v = r.get("distance_ls")
        if max_ls and max_ls > 0:
            if ls_v is None or ls_v > max_ls:
                continue
        if ship_pad and not can_land_pad(ship_pad, station_max_pad(r)):
            continue
        scope_ids.add(mid)
        st_info[mid] = {
            "market_id": mid, "station_name": r.get("name"), "system_name": sname,
            "body_name": r.get("body_name"), "station_type": r.get("station_type"),
            "distance_ly": round(dist, 2), "distance_ls": ls_v,
            "xyz": ((r["x"], r["y"], r["z"]) if r.get("x") is not None else None),
            "max_pad": station_max_pad(r), "data_source": r.get("source"),
            "source_ts": r.get("outfitting_updated_at") or r.get("source_synced_at"),
            "age_basis": ("подтверждение outfitting" if r.get("outfitting_updated_at")
                          else "время скачивания в нашу БД"),
        }
        if r.get("x") is not None and r.get("y") is not None and r.get("z") is not None:
            sys_pts[sname] = (r["x"], r["y"], r["z"])
    jumps_map = {} if only_system else estimate_jumps_map(anchor_name, ax, sys_pts, jump_range_ly)
    for mid in list(st_info.keys()):
        info = st_info[mid]
        j = 0 if only_system else jumps_map.get(info["system_name"].strip().lower())
        info["jumps"] = j
        if max_jumps and max_jumps > 0 and (j is None or j > max_jumps):
            del st_info[mid]
            continue
        info["age_h"] = age_hours_from_iso(info["source_ts"])
        info["age_text"] = format_age_ru(info["age_h"])
        info["stale"] = bool(info["age_h"] is not None and info["age_h"] > STALE_AGE_DAYS * 24.0)

    stock = {}
    price_known_kind = {}
    for r in all_rows:
        mid = r.get("market_id")
        if mid not in st_info:
            continue
        if r.get("ship_restriction"):
            continue
        sym_l = str(r.get("item_symbol") or "").strip().lower()
        if sym_l not in needed_syms:
            continue
        sp = r.get("item_price")
        ap = r.get("item_arc_price")
        mc = r.get("item_merc_coins_price")
        if (not isinstance(sp, (int, float)) or sp <= 0) and (
                (isinstance(ap, (int, float)) and not isinstance(ap, bool) and ap > 0)
                or (isinstance(mc, (int, float)) and not isinstance(mc, bool) and mc > 0)
                or sym_l in _cat_merc):
            # позиция продаётся за спецвалюту (Merc Coins по BuyMercCoinsPrice;
            # legacy arc_price и каталожный признак Merc тоже исключают) —
            # в план закупки за КРЕДИТЫ не включаем
            continue
        price = int(sp) if isinstance(sp, (int, float)) and sp > 0 else None
        stock.setdefault(mid, {})[sym_l] = price

    remaining = list(positions)
    stops = []
    cur_xyz = ax
    while remaining:
        best = None
        for mid, smap in stock.items():
            covered = [p for p in remaining if str(p["symbol"]).lower() in smap]
            if not covered:
                continue
            info = st_info[mid]
            step_d = _euclid(cur_xyz, info["xyz"]) if (cur_xyz is not None and info["xyz"] is not None) else info["distance_ly"]
            score = (-len(covered), step_d, info["station_name"] or "")
            if best is None or score < best[0]:
                best = (score, mid, covered)
        if best is None:
            break
        _, mid, covered = best
        info = st_info[mid]
        smap = stock[mid]
        by_sym = {}
        for p in covered:
            sl = str(p["symbol"]).lower()
            by_sym.setdefault(sl, []).append(p)
        items = []
        stop_cost = 0
        for sl, plist in by_sym.items():
            qty = len(plist)
            unit_p = smap.get(sl)
            pk = "station"
            if unit_p is None:
                unit_p = catalog_cost_by_symbol.get(sl) or next(
                    (int(p.get("cost")) for p in plist if p.get("cost")), None)
                pk = "catalog" if unit_p else "unknown"
            line_cost = (unit_p * qty) if unit_p is not None else 0
            stop_cost += line_cost
            items.append({"label": plist[0]["label"], "symbol": plist[0]["symbol"],
                          "qty": qty, "unit_price": unit_p, "price_kind": pk,
                          "line_cost": line_cost})
        items.sort(key=lambda d: (-d["line_cost"], d["label"]))
        stops.append({**info, "items": items, "stop_cost": stop_cost})
        done_keys = {p["pos_key"] for p in covered}
        remaining = [p for p in remaining if p["pos_key"] not in done_keys]
        cur_xyz = info["xyz"] or cur_xyz

    return {
        "stops": stops, "uncovered": remaining,
        "positions_total": len(positions),
        "positions_covered": len(positions) - len(remaining),
        "total_cost": sum(s["stop_cost"] for s in stops),
        "meta": {"anchor_name": anchor_name, "radius_ly": radius_ly,
                 "only_system": only_system, "stations_in_scope": len(st_info),
                 "method": "жадное покрытие (set-cover): максимум позиций за остановку"},
    }


def shopping_plan_text(plan: dict, title: str = "План закупки фита") -> str:
    lines = ["%s (точка отсчёта: %s)" % (title, plan.get("meta", {}).get("anchor_name") or "—"),
             "Метод: жадный выбор станций — сначала станция, закрывающая максимум нужных позиций "
             "(эвристика минимума остановок, не точный кратчайший маршрут).", ""]
    # W5-J2 DOD п.4: MERCOIN-позиции выводятся ОТДЕЛЬНЫМ блоком и никогда не
    # попадают в сумму CR (stop_cost/total_cost их не содержат с W1-J2).
    merc_lines: list = []
    if not plan.get("stops") and not plan.get("uncovered"):
        lines.append("Позиций для покупки нет (всё уже установлено или снято галочками).")
    for idx, st in enumerate(plan.get("stops") or [], 1):
        dist_s = "%g ly от точки" % st["distance_ly"]
        ls_s = ("%.0f LS от звезды" % st["distance_ls"]) if st.get("distance_ls") is not None else "LS неизвестно"
        lines.append("%d) %s — система %s (%s, %s)" % (idx, st["station_name"], st["system_name"], dist_s, ls_s))
        if st.get("body_name"):
            lines.append("   Тело/планета: %s; тип станции: %s; пады до: %s"
                         % (st["body_name"], st.get("station_type") or "—", st.get("max_pad") or "неизвестно"))
        lines.append("   Данные: %s (%s)%s" % (st.get("age_text") or "—", st.get("age_basis") or "",
                    " — старше 30 суток, возможно устарело" if st.get("stale") else ""))
        for it in st.get("items") or []:
            if it.get("price_kind") == "merc_coins":
                # W1-J2/W5-J2: валюта выводится явно «N Merc Coins», никогда
                # «ARX»; позиция уходит в отдельный Merc-блок, в сумму
                # кредитов (stop_cost/total_cost) НЕ входит
                mtxt = ("%s Merc Coins/шт." % "{:,}".format(it["unit_price"]).replace(",", " ")) \
                    if it.get("unit_price") else "цена в Merc Coins неизвестна"
                merc_lines.append("   • %s (%s) — %d шт. × %s" % (
                    it["label"], st.get("station_name") or "—", it["qty"], mtxt))
                continue
            ptxt = ("%s CR/шт." % "{:,}".format(it["unit_price"]).replace(",", " ")) if it.get("unit_price") else "цена неизвестна"
            if it.get("price_kind") == "catalog":
                ptxt += " (каталожная)"
            lines.append("   • %s — %d шт. × %s = %s CR" % (
                it["label"], it["qty"], ptxt, ("%d" % it["line_cost"]) if it["line_cost"] else "—"))
        lines.append("   Итого по остановке: %s CR" % ("{:,}".format(st["stop_cost"]).replace(",", " ") if st["stop_cost"] else "—"))
        lines.append("")
    # W5-J2 DOD п.4: MERCOIN-позиции (в т.ч. непокрытые topup-записи
    # currency="MERCOIN" из fit_tier_steps.collect_topup_shopping_positions) —
    # отдельный блок; в кредитный «НЕ НАЙДЕНО» и в CR-сумму не попадают.
    cr_uncovered = [p for p in (plan.get("uncovered") or [])
                    if str(p.get("currency") or "CR").strip().upper() != "MERCOIN"]
    for p in plan.get("uncovered") or []:
        if str(p.get("currency") or "CR").strip().upper() == "MERCOIN":
            merc_lines.append("   • %s — покупка за Merc Coins (у инженера/Operations), "
                              "в кредитный план не входит" % p.get("label"))
    if merc_lines:
        lines.append("Модули за Merc Coins (отдельный блок — в сумму CR не входят):")
        lines.extend(merc_lines)
        lines.append("")
    if cr_uncovered:
        lines.append("НЕ НАЙДЕНО в выбранном радиусе/фильтрах (не подменено другим классом/рейтингом):")
        for p in cr_uncovered:
            lines.append("   • %s" % p["label"])
        lines.append("")
    lines.append("Всего остановок: %d; позиций закрыто: %d из %d; расчётная сумма известных цен: %s CR"
                 % (len(plan.get("stops") or []), plan.get("positions_covered", 0),
                    plan.get("positions_total", 0),
                    "{:,}".format(plan.get("total_cost", 0)).replace(",", " ")))
    return "\n".join(lines)
