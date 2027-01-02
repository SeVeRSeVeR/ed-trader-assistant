"""Генерация ссылок билда Coriolis (`?code=` + `bn=`) — F1-A (волна F1, 2027-01-02).

Публичный API для интегратора UI (волна F4):
    build_coriolis_url(ship, fit_items, *, build_name=None, bulkheads=0,
                       data_dir=None) -> str | None
    build_coriolis_url_verbose(ship, fit_items, ...) -> (url | None, reason | None)
    encode_coriolis_code(ship, fit_items, ...) -> str   (бросает CoriolisLinkError)
    decode_coriolis_code(code, ship, ...) -> dict       (ТОЛЬКО для самотестов)

`ship` — coriolis-id корабля ('adder', 'asp', …; совпадает с id в ed.db ships)
или английское имя ('Adder'). `fit_items` — список установленных модулей:
символы (str) либо словари {"symbol": …, "enabled": bool, "priority": int 0..4}
(подходит напрямую к позициям fit_engine.build_fit: {"symbol": p["symbol"]}).

Формат ссылки (исследован 2027-01-02 по бандлу coriolis.io main.5c3abe34.js —
единственному открытому источнику; github.com/oolot/coriolis недоступен, 404):
    https://coriolis.io/outfit/<shipId>?code=<code>&bn=<buildName>
ВНИМАНИЕ: в самом coriolis `bn` — имя билда (buildName), а НЕ данные; данные
уходят в параметр `code` (Ship.toString, модуль 99316 бандла; сборка URL —
outfitURL, модуль 15748: `"/outfit/"+ship+"?code="+…+"&bn="+…`). Формат кода
v3 (префикс 'B', Ship.toString/buildFrom):
    "B" + bulkhead-уровень(0-4) + коды стандарт-слотов + коды hardpoint-слотов
        + коды internal-слотов + "." + LZ(enabled) + "." + LZ(priorities) + "." + mods
    - слот: '-' (пусто, 1 символ) либо 2-символьный id модуля из coriolis-data;
    - enabled/priorities: строка '1'/'0' (включён) и приоритет 0-4 на слот —
      cargoHatch первым, затем standard, hardpoints, internal; сжаты LZString
      compressToBase64 (порт модуля 32992 бандла — побайтоно совпадает с JS);
    - mods: для билда без инженерии пусто (в JS null → '' при join).
Пример реального URL 2016 года (фрагменты LZ подтверждают порт):
    http://coriolis.io/outfit/asp/05D5…F4.Iw18WQ%3D%3D.Aw18WQ%3D%3D?bn=ASP%20Allrounder
    (compress('1'*25)=='Iw18WQ==', compress('0'*25)=='Aw18WQ==').

ПАРСИНГ ВХОДНЫХ ССЫЛОК ВНЕ ОБЛАСТИ (вердикт R2 06B — только генерация);
decode_coriolis_code существует лишь для golden-самотестов этого модуля.
Формат coriolis НЕ совместим с EDSY (у EDSY свой share-формат) — ссылка ниже
открывается именно в coriolis.io.

Данные: data/coriolis/ships/*.json (слоты/bulkheads корабля) и
data/coriolis/modules/{standard,hardpoints,internal}/*.json (2-символьные id,
symbol, class, rating, mount, grp) — локальный coriolis-data, офлайн-first.
Чистый модуль: без Qt, без сети; чужие файлы не правит.
"""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

CORIOLIS_BASE = "https://coriolis.io"

# Порядок категорий стандарт-слотов корабля в коде (модуль 58605 бандла:
# StandardArray; индекс слота == позиция категории в этой строке).
STANDARD_ARRAY = ("pp", "t", "fsd", "ls", "pd", "s", "ft", "gpp", "gpd")

# Буквы монтажа оружия (mount) в coriolis-data; mount=None — utility-модуль.
_WEAPON_MOUNTS = ("F", "G", "T")


class CoriolisLinkError(ValueError):
    """Честная ошибка генерации: неизвестный корабль/модуль, несовместимые данные."""


# ---------------------------------------------------------------------------
# LZString (порт модуля 32992 бандла coriolis main.5c3abe34.js; сверено
# побайтоно с оригинальным JS на 456 векторах + реальные фрагменты URL 2016)
# ---------------------------------------------------------------------------
_LZ_KEY_STR = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/="
_LZ_CHAR_INDEX = {c: i for i, c in enumerate(_LZ_KEY_STR)}


def _lz_compress(uncompressed: str, bits_per_char: int, get_char) -> str:
    if uncompressed is None:
        return ""
    dictionary: dict = {}
    to_create: dict = {}
    w = ""
    enlarge_in = 2
    dict_size = 3
    num_bits = 2
    data: list = []
    state = {"val": 0, "pos": 0}

    def flush_check():
        if state["pos"] == bits_per_char - 1:
            state["pos"] = 0
            data.append(get_char(state["val"]))
            state["val"] = 0
        else:
            state["pos"] += 1

    def write_zero_bits(count: int):
        for _ in range(count):
            state["val"] <<= 1
            flush_check()

    def write_value(value: int, width: int):
        for _ in range(width):
            state["val"] = (state["val"] << 1) | (1 & value)
            flush_check()
            value >>= 1

    def write_literal16(code: int):
        # JS: a=1; r<f: h=h<<1|a, a=0 — единица-флаг + (f-1) нулей, затем 16 бит
        a = 1
        for _ in range(num_bits):
            state["val"] = (state["val"] << 1) | (1 & a)
            flush_check()
            a = 0
        write_value(code, 16)

    def write_literal(char_: str):
        code = ord(char_[0])
        if code < 256:
            write_zero_bits(num_bits)
            write_value(code, 8)
        else:
            write_literal16(code)

    for ch in uncompressed:
        if ch not in dictionary:
            dictionary[ch] = dict_size
            dict_size += 1
            to_create[ch] = True
        wc = w + ch
        if wc in dictionary:
            w = wc
        else:
            if w in to_create:
                write_literal(w)
                enlarge_in -= 1
                if enlarge_in == 0:
                    enlarge_in = 2 ** num_bits
                    num_bits += 1
                del to_create[w]
            else:
                write_value(dictionary[w], num_bits)
            enlarge_in -= 1
            if enlarge_in == 0:
                enlarge_in = 2 ** num_bits
                num_bits += 1
            dictionary[wc] = dict_size
            dict_size += 1
            w = ch
    if w != "":
        if w in to_create:
            write_literal(w)
            enlarge_in -= 1
            if enlarge_in == 0:
                enlarge_in = 2 ** num_bits
                num_bits += 1
            del to_create[w]
        else:
            write_value(dictionary[w], num_bits)
        # JS end-блок: после if/else идёт БЕЗУСЛОВНЫЙ decrement счётчика
        enlarge_in -= 1
        if enlarge_in == 0:
            enlarge_in = 2 ** num_bits
            num_bits += 1
    # маркер конца (значение 2)
    write_value(2, num_bits)
    enlarge_in -= 1
    if enlarge_in == 0:
        enlarge_in = 2 ** num_bits
        num_bits += 1
    # сброс остатка
    while True:
        state["val"] <<= 1
        if state["pos"] == bits_per_char - 1:
            data.append(get_char(state["val"]))
            break
        state["pos"] += 1
    return "".join(data)


def lz_compress_to_base64(s: str) -> str:
    """LZString compressToBase64 (как в бандле coriolis)."""
    if s is None:
        return ""
    n = _lz_compress(s, 6, lambda v: _LZ_KEY_STR[v])
    rem = len(n) % 4
    return n if rem == 0 else n + "=" * (4 - rem)


def _lz_decompress(length: int, reset_value: int, get_code) -> str | None:
    dictionary: list = [0, 1, 2]
    enlarge_in = 4
    dict_size = 4
    num_bits = 3
    result: list = []
    state = {"val": get_code(0), "position": reset_value, "index": 1}

    def read_bits(nbits: int) -> int:
        bits = 0
        maxpower = 2 ** nbits
        power = 1
        while power != maxpower:
            resb = state["val"] & state["position"]
            state["position"] >>= 1
            if state["position"] == 0:
                state["position"] = reset_value
                state["val"] = get_code(state["index"])
                state["index"] += 1
            bits |= (1 if resb > 0 else 0) * power
            power <<= 1
        return bits

    o = read_bits(2)
    if o == 0:
        c = chr(read_bits(8))
    elif o == 1:
        c = chr(read_bits(16))
    else:
        return ""
    dictionary.append(c)
    w_prev = c
    result.append(c)
    while True:
        if state["index"] > length:
            return ""
        c = read_bits(num_bits)
        if c == 0:
            dictionary.append(chr(read_bits(8)))
            c = dict_size
            dict_size += 1
            enlarge_in -= 1
        elif c == 1:
            dictionary.append(chr(read_bits(16)))
            c = dict_size
            dict_size += 1
            enlarge_in -= 1
        elif c == 2:
            return "".join(result)
        if enlarge_in == 0:
            enlarge_in = 2 ** num_bits
            num_bits += 1
        if c < len(dictionary) and dictionary[c] is not None:
            entry = dictionary[c]
        else:
            if c != dict_size:
                return None
            entry = w_prev + w_prev[0]
        result.append(entry)
        dictionary.append(w_prev + entry[0])
        dict_size += 1
        w_prev = entry
        enlarge_in -= 1
        if enlarge_in == 0:
            enlarge_in = 2 ** num_bits
            num_bits += 1


def lz_decompress_from_base64(s: str) -> str | None:
    """LZString decompressFromBase64; url-safe '-'/'_' заменяются на '/'/'+'
    (как fromUrlSafe в бандле перед декомпрессией)."""
    if s is None:
        return ""
    if s == "":
        return None
    s = s.replace("-", "/").replace("_", "+")
    return _lz_decompress(len(s), 32, lambda i: _LZ_CHAR_INDEX.get(s[i], 0)
                          if i < len(s) else 0)# ---------------------------------------------------------------------------
# Локальные данные coriolis (data/coriolis/): корабли и модули
# ---------------------------------------------------------------------------
_DATA_CACHE: dict = {}


def _default_data_dir() -> Path:
    from app.paths import project_root
    return project_root() / "data" / "coriolis"


def _preeng_score(rec: dict) -> int:
    """0 — обычный модуль, 1 — pre-engineered вариант (при дублях symbol
    в coriolis-data предпочитает обычный: он же стоит в ed.db modules)."""
    text = "%s %s" % (rec.get("name") or "", rec.get("ukName") or "")
    if "preeng" in text.lower() or "preEngineered" in rec:
        return 1
    return 0


def _load_data(data_dir=None):
    """(ships, modules) — ленивый кэш на процесс. ships: id -> запись корабля
    (slots/bulkheads/properties); modules: lower(symbol) -> {id, class, rating,
    mount, grp, category}. Файлы-индексы без структуры корабля (например
    ships/ship-slots.json) отбрасываются."""
    key = str(Path(data_dir).resolve()) if data_dir else "\x00default"
    cached = _DATA_CACHE.get(key)
    if cached is not None:
        return cached
    base = Path(data_dir) if data_dir else _default_data_dir()
    ships: dict = {}
    ships_dir = base / "ships"
    if ships_dir.is_dir():
        for f in sorted(ships_dir.glob("*.json")):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(d, dict):
                continue
            for sid, rec in d.items():
                if (isinstance(rec, dict) and "slots" in rec
                        and "bulkheads" in rec and "properties" in rec):
                    ships[str(sid).lower()] = rec
    modules: dict = {}
    modules_dir = base / "modules"
    for cat in ("standard", "hardpoints", "internal"):
        cat_dir = modules_dir / cat
        if not cat_dir.is_dir():
            continue
        for f in sorted(cat_dir.glob("*.json")):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(d, dict):
                continue
            for grp, mods in d.items():
                if not isinstance(mods, list):
                    continue
                for m in mods:
                    if not isinstance(m, dict):
                        continue
                    sym = str(m.get("symbol") or "").strip().lower()
                    mid = str(m.get("id") or "").strip()
                    if not sym or not mid:
                        continue
                    rec = {"id": mid, "class": m.get("class"),
                           "rating": m.get("rating"), "mount": m.get("mount"),
                           "grp": str(m.get("grp") or grp), "category": cat,
                           "name": m.get("name"), "ukName": m.get("ukName")}
                    prev = modules.get(sym)
                    if prev is None or _preeng_score(prev) > _preeng_score(rec):
                        modules[sym] = rec
    result = (ships, modules)
    _DATA_CACHE[key] = result
    return result


def _resolve_ship(ship, ships: dict):
    """coriolis-id + запись корабля по id ('adder') или английскому имени
    ('Adder'). Журнальные символы (ships.journal_symbol ed.db) без ed.db не
    сопоставляются — честная ошибка."""
    raw = ship
    if isinstance(ship, dict):
        raw = ship.get("id") or ship.get("name")
    key = str(raw or "").strip().lower()
    if not key:
        raise CoriolisLinkError("корабль не задан (нужен coriolis-id или имя)")
    if key in ships:
        return key, ships[key]
    for sid, rec in ships.items():
        name = str((rec.get("properties") or {}).get("name") or "")
        if name.lower() == key:
            return sid, rec
    raise CoriolisLinkError(
        "корабль «%s» не найден в data/coriolis/ships — нужен coriolis-id "
        "(напр. 'adder') или английское имя" % raw)


def _normalize_items(fit_items) -> list:
    """Список позиций фита -> [{symbol, enabled, priority}]. Позиции без
    symbol (не установленные) пропускаются; мусорные типы — честная ошибка."""
    if fit_items is None:
        return []
    if isinstance(fit_items, (str, dict)):
        raise CoriolisLinkError(
            "fit_items должен быть списком позиций (str-символ или dict)")
    out = []
    for it in fit_items:
        if it is None:
            continue
        if isinstance(it, str):
            sym = it.strip()
            if not sym:
                continue
            item = {"symbol": sym, "enabled": True, "priority": 0}
        elif isinstance(it, dict):
            sym = str(it.get("symbol") or "").strip()
            if not sym:
                continue
            enabled = it.get("enabled")
            priority = it.get("priority", 0)
            if enabled is None:
                enabled = True
            if not isinstance(enabled, bool):
                raise CoriolisLinkError(
                    "позиция «%s»: enabled должен быть bool" % sym)
            try:
                priority = int(priority)
            except (TypeError, ValueError):
                raise CoriolisLinkError(
                    "позиция «%s»: priority должен быть целым 0..4" % sym)
            if not 0 <= priority <= 4:
                raise CoriolisLinkError(
                    "позиция «%s»: priority %s вне диапазона 0..4" % (sym, priority))
            item = {"symbol": sym, "enabled": enabled, "priority": priority}
        else:
            raise CoriolisLinkError(
                "позиция фита %r: ожидается str-символ или dict" % (it,))
        out.append(item)
    return out


def _place_items(ship: dict, modules: dict, items: list):
    """Раскладка модулей по слотам корабля. Оружие и internal-модули
    раскладываются first-fit-DECREASING (крупные классы первыми, при равенстве
    — порядок входа): иначе мелкие модули занимают большие слоты и честный фит
    может не влезть. Стандарт-слоты жёстко привязаны к категории.
    Возвращает (std_recs, hp_recs, int_recs, std_flags, hp_flags, int_flags):
    recs — записи модулей или None (пустой слот), flags — [(enabled, priority)]
    в порядке слотов корабля. Невозможная раскладка — CoriolisLinkError."""
    slots = ship.get("slots") or {}
    std_sizes = slots.get("standard") or []
    hp_sizes = slots.get("hardpoints") or []
    int_slots = slots.get("internal") or []
    std_recs: list = [None] * len(std_sizes)
    hp_recs: list = [None] * len(hp_sizes)
    int_recs: list = [None] * len(int_slots)
    std_flags: list = [(True, 0)] * len(std_sizes)
    hp_flags: list = [(True, 0)] * len(hp_sizes)
    int_flags: list = [(True, 0)] * len(int_slots)

    # 1. валидация символов и раскладка по секциям
    std_items, wep_items, util_items, int_items = [], [], [], []
    for item in items:
        sym = item["symbol"]
        rec = modules.get(sym.lower())
        if rec is None:
            raise CoriolisLinkError(
                "модуль «%s» не найден в data/coriolis/modules (symbol)" % sym)
        cat = rec["category"]
        if cat == "standard":
            std_items.append((item, rec))
        elif cat == "hardpoints":
            if rec.get("mount") in _WEAPON_MOUNTS:
                wep_items.append((item, rec))
            else:
                util_items.append((item, rec))
        else:
            int_items.append((item, rec))

    # 2. стандарт-слоты: категория -> индекс (STANDARD_ARRAY), класс <= макс.
    for item, rec in std_items:
        sym = item["symbol"]
        grp = rec.get("grp") or ""
        if grp not in STANDARD_ARRAY:
            raise CoriolisLinkError(
                "стандарт-модуль «%s»: неизвестная группа «%s»" % (sym, grp))
        idx = STANDARD_ARRAY.index(grp)
        if idx >= len(std_sizes):
            raise CoriolisLinkError(
                "у корабля нет слота категории «%s» под модуль «%s»" % (grp, sym))
        if std_recs[idx] is not None:
            raise CoriolisLinkError(
                "слот категории «%s» уже занят (модуль «%s»)" % (grp, sym))
        cls = rec.get("class")
        if isinstance(cls, int) and isinstance(std_sizes[idx], int) \
                and cls > std_sizes[idx]:
            raise CoriolisLinkError(
                "модуль «%s» класс %s не влезает в слот «%s» (макс. %s)"
                % (sym, cls, grp, std_sizes[idx]))
        std_recs[idx] = rec
        std_flags[idx] = (item["enabled"], item["priority"])

    # 3. оружие: first-fit-decreasing по классу в слоты maxClass > 0
    for item, rec in sorted(wep_items,
                            key=lambda ir: -(ir[1].get("class") or 0)):
        sym = item["symbol"]
        cls = rec.get("class")
        found = None
        for i, mx in enumerate(hp_sizes):
            if (hp_recs[i] is None and isinstance(mx, int) and mx > 0
                    and isinstance(cls, int) and mx >= cls):
                found = i
                break
        if found is None:
            raise CoriolisLinkError(
                "оружию «%s» (класс %s) нет слота на этом корабле" % (sym, cls))
        hp_recs[found] = rec
        hp_flags[found] = (item["enabled"], item["priority"])

    # 4. utility: слоты maxClass == 0
    for item, rec in util_items:
        sym = item["symbol"]
        found = None
        for i, mx in enumerate(hp_sizes):
            if hp_recs[i] is None and mx == 0:
                found = i
                break
        if found is None:
            raise CoriolisLinkError(
                "utility-модулю «%s» нет utility-слота на этом корабле" % sym)
        hp_recs[found] = rec
        hp_flags[found] = (item["enabled"], item["priority"])

    # 5. internal: first-fit-decreasing по классу; сначала специализированные
    #    слоты с eligible (PAS, Military и т.п.), затем обычные
    for item, rec in sorted(int_items,
                            key=lambda ir: -(ir[1].get("class") or 0)):
        sym = item["symbol"]
        grp = rec.get("grp") or ""
        cls = rec.get("class")
        found = None
        for i, sl in enumerate(int_slots):
            if int_recs[i] is not None or not isinstance(sl, dict):
                continue
            elig = sl.get("eligible")
            if not elig or grp not in elig:
                continue
            if isinstance(cls, int) and isinstance(sl.get("class"), int) \
                    and cls > sl["class"]:
                continue
            found = i
            break
        if found is None:
            for i, sl in enumerate(int_slots):
                if int_recs[i] is not None:
                    continue
                if isinstance(sl, dict):
                    if sl.get("eligible"):
                        continue
                    sl_cls = sl.get("class")
                else:
                    sl_cls = sl
                if isinstance(cls, int) and isinstance(sl_cls, int) \
                        and cls > sl_cls:
                    continue
                found = i
                break
        if found is None:
            raise CoriolisLinkError(
                "internal-модулю «%s» (grp «%s», класс %s) нет слота "
                "на этом корабле" % (sym, grp, cls))
        int_recs[found] = rec
        int_flags[found] = (item["enabled"], item["priority"])
    return (std_recs, hp_recs, int_recs, std_flags, hp_flags, int_flags)


def _build_code_and_id(ship, fit_items, bulkheads=0, data_dir=None):
    """(ship_id, code) — ядро генерации; бросает CoriolisLinkError."""
    ships, modules = _load_data(data_dir)
    ship_id, ship_rec = _resolve_ship(ship, ships)
    items = _normalize_items(fit_items)
    if not items:
        raise CoriolisLinkError("пустой фит: нет установленных модулей")
    bh_list = ship_rec.get("bulkheads") or []
    try:
        bh = int(bulkheads)
    except (TypeError, ValueError):
        raise CoriolisLinkError("bulkheads должен быть целым 0..%d"
                                % max(0, len(bh_list) - 1))
    if not 0 <= bh < len(bh_list):
        raise CoriolisLinkError(
            "bulkheads %s вне диапазона 0..%d (уровней брони: %d)"
            % (bulkheads, len(bh_list) - 1, len(bh_list)))
    (std_recs, hp_recs, int_recs,
     std_flags, hp_flags, int_flags) = _place_items(ship_rec, modules, items)

    main = str(bh)
    main += "".join(r["id"] if r else "-" for r in std_recs)
    main += "".join(r["id"] if r else "-" for r in hp_recs)
    main += "".join(r["id"] if r else "-" for r in int_recs)
    # enabled/priorities: cargoHatch первым, затем standard/hardpoints/internal
    en_bits = ["1"] + [("1" if f[0] else "0") for f in std_flags + hp_flags + int_flags]
    pr_bits = ["0"] + [str(f[1]) for f in std_flags + hp_flags + int_flags]
    code = ("B" + main
            + "." + lz_compress_to_base64("".join(en_bits))
            + "." + lz_compress_to_base64("".join(pr_bits))
            + ".")  # modifications: пусто для билда без инженерии (JS null → '')
    return ship_id, code


def _uri_encode(s: str) -> str:
    """Кодирование как encodeURIComponent в JS (unreserved: A-Za-z0-9 -_.!~*'())."""
    return quote(str(s), safe="!*'()")


def encode_coriolis_code(ship, fit_items, *, bulkheads=0, data_dir=None) -> str:
    """Код билда v3 (префикс 'B') без URL. Бросает CoriolisLinkError
    с честным сообщением — без фолбэков-обманок."""
    return _build_code_and_id(ship, fit_items, bulkheads=bulkheads,
                              data_dir=data_dir)[1]


def build_coriolis_url_verbose(ship, fit_items, *, build_name=None,
                               bulkheads=0, data_dir=None):
    """(url | None, reason | None). url — https://coriolis.io/outfit/<id>?code=…
    (&bn=<build_name>, если задано). reason — человекочитаемая причина, почему
    ссылка не построена (при url=None)."""
    try:
        ship_id, code = _build_code_and_id(ship, fit_items,
                                           bulkheads=bulkheads, data_dir=data_dir)
    except CoriolisLinkError as exc:
        return None, str(exc)
    url = CORIOLIS_BASE + "/outfit/" + ship_id + "?code=" + _uri_encode(code)
    if build_name:
        url += "&bn=" + _uri_encode(build_name)
    return url, None


def build_coriolis_url(ship, fit_items, *, build_name=None, bulkheads=0,
                       data_dir=None) -> str | None:
    """Ссылка билда Coriolis или None (пустой фит/неизвестный корабль/
    несовместимые данные). Причина — через build_coriolis_url_verbose."""
    url, _reason = build_coriolis_url_verbose(
        ship, fit_items, build_name=build_name, bulkheads=bulkheads,
        data_dir=data_dir)
    return url


def decode_coriolis_code(code: str, ship, *, data_dir=None) -> dict:
    """Декодирование кода v3 — ТОЛЬКО для самотестов (golden round-trip).
    Отражает Ship.buildFrom бандла для формата 'B'; публичным API разбора
    входящих ссылок не является (парсинг вне области — вердикт R2 06B)."""
    ships, _modules = _load_data(data_dir)
    ship_id, ship_rec = _resolve_ship(ship, ships)
    if not isinstance(code, str) or not code.startswith("B"):
        raise CoriolisLinkError("код билда должен начинаться с 'B' (v3)")
    parts = code.split(".")
    if len(parts) < 3:
        raise CoriolisLinkError(
            "код v3: ожидается не менее 3 частей (слоты.enabled.priorities)")
    body = parts[0][1:]
    if not body:
        raise CoriolisLinkError("код v3: пустая основная часть")
    bh_ch = body[0]
    if not bh_ch.isdigit() or not 0 <= int(bh_ch) <= 4:
        raise CoriolisLinkError("код v3: некорректный уровень брони «%s»" % bh_ch)
    slots = ship_rec.get("slots") or {}
    counts = (len(slots.get("standard") or []),
              len(slots.get("hardpoints") or []),
              len(slots.get("internal") or []))
    pos = 1

    def _parse_slots(count: int, label: str) -> list:
        nonlocal pos
        out = []
        for _ in range(count):
            if pos >= len(body):
                raise CoriolisLinkError(
                    "код v3: оборван на %s-слотах (pos=%d, длина=%d)"
                    % (label, pos, len(body)))
            if body[pos] == "-":
                out.append(None)
                pos += 1
            else:
                if pos + 2 > len(body):
                    raise CoriolisLinkError(
                        "код v3: обрыв id-слота %s на позиции %d" % (label, pos))
                out.append(body[pos:pos + 2])
                pos += 2
        return out

    std = _parse_slots(counts[0], "standard")
    hp = _parse_slots(counts[1], "hardpoints")
    internal = _parse_slots(counts[2], "internal")
    if pos != len(body):
        raise CoriolisLinkError(
            "код v3: лишние символы после слотов (pos=%d, длина=%d)"
            % (pos, len(body)))
    enabled = lz_decompress_from_base64(parts[1]) if parts[1] else None
    priorities = lz_decompress_from_base64(parts[2]) if parts[2] else None
    expected = 1 + sum(counts)
    if enabled is not None and len(enabled) != expected:
        raise CoriolisLinkError(
            "код v3: enabled-строка %d символов, ожидалось %d"
            % (len(enabled), expected))
    if priorities is not None and len(priorities) != expected:
        raise CoriolisLinkError(
            "код v3: priorities-строка %d символов, ожидалось %d"
            % (len(priorities), expected))
    return {"ship": ship_id, "bulkheads": int(bh_ch), "standard": std,
            "hardpoints": hp, "internal": internal, "enabled": enabled,
            "priorities": priorities,
            "modifications": parts[3] if len(parts) > 3 else ""}