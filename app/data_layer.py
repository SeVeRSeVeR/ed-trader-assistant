"""app/data_layer.py — чтение knowledge/ed.db (read-only) и data/ (статусы синка).

БЕЗ сетевых вызовов, БЕЗ Qt (контракт night-06a §1.1). Подключение к БД
строго read-only: sqlite3 URI `mode=ro` — запись на уровне URI запрещена,
попытка CREATE/INSERT/UPDATE raising'ит sqlite3.OperationalError.

Источник истины — MD-файлы knowledge/ и сырые датасеты data/; ed.db —
производный кэш (правила docs/db-rules.md). Все возвращаемые датаклассы
несут provenance-поля (source, verified_at / data_date) наружу (app-spec §3).

Валидация market_update_time (контракт 06a §1.1 + разрешение расхождения,
отчёт night-06b):
  1) синтаксическое окно [2015-01-01, now+1д] — как в контракте;
  2) ДОПОЛНИТЕЛЬНО: значение не должно быть старее data_date строки более
     чем MAX_UPDATE_STALENESS_DAYS. Окно из п.1 само по себе НЕ помечает
     битый «Rescue Ship - Li Qing Jao» (2021-03-25 ∈ [2015, now]), но
     golden-кейсы 06a требуют update_time_valid=False для него и
     update_time_valid=True для «Burnell Station» (2025-12-25, ~1 год,
     06a риск-3: «валидная, но старая»). Порог 730 дней разделяет оба
     кейса с большим запасом; [ОЦЕНКА]-эвристика качества данных.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.paths import project_root, user_data_root

ROOT: Path = project_root()


def _default_runtime_path(repo_rel: Path) -> Path:
    """Дефолтный путь при изоляции (вердикт 04 W1-B, инцидент [35]): при
    заданном ED_TRADER_USER_DATA — «сначала профиль, репозиторий-fallback»
    (профильного ed.db/state нет — читается репозиторный канон); без env —
    репозиторий (поведение без изменений). Явно переданные db_path/state_path
    приоритетнее всегда (решение вызывающего кода)."""
    if os.environ.get("ED_TRADER_USER_DATA"):
        profile = user_data_root() / repo_rel
        if profile.exists():
            return profile
    return ROOT / repo_rel

# --- валидация market_update_time ---
UPDATE_TIME_MIN = datetime(2015, 1, 1, tzinfo=timezone.utc)
UPDATE_TIME_MAX_OFFSET = timedelta(days=1)  # верхняя граница: now + 1 день
# [ОЦЕНКА] freshness-эвристика (см. docstring модуля): update старее data_date
# строки более чем на столько дней -> update_time_valid=False.
MAX_UPDATE_STALENESS_DAYS = 730

_REQUIRED_TABLES = (
    "ships",
    "econ_systems",
    "econ_markets",
    "econ_commodities",
    "fdev_commodity",
)


class DataLayerError(RuntimeError):
    """ed.db / data/ недоступны или повреждены. Текст сообщения — для UI
    («выполните синхронизацию», команда: python tools/sync/run_all.py)."""


@dataclass(frozen=True)
class ShipInfo:
    name: str
    pad_size: str            # 'S' | 'M' | 'L'
    cargo_max_t: int
    retail_cost_cr: int
    source: str
    verified_at: str


@dataclass(frozen=True)
class BulkheadInfo:
    """Броня корпуса корабля (ed.db ship_bulkheads; вердикт этапа 01
    instructions/2026-12-29/reports/01-hull-db-consensus.md §4.1/§7.4).

    Значения СЫРЫЕ (зеркало источника EDCD/coriolis-data): масса и hullboost
    применяются потребителями (app/hull_armor.py) с указанием источника в
    UI-метках (вердикт §5) — формулы в БД не зашиваем. `name` — EN-имя из
    источника (name_ru в ed.db не вводится — решение ГЧ OI-5; переводы —
    презентационный слой, db-rules правило 4). Provenance построчный
    (source, verified_at)."""
    ship_id: str
    id: str                # coriolis bulkhead id ('bO'..'bS', 'ba'-'be', '6R'-'6W')
    name: str              # EN-имя (зеркало источника)
    mass: float            # тонны; Lightweight = 0 (реальные данные, НОЛЬ, не NULL)
    hullboost: float       # сырая прибавка к единице: итоговая броня = base_armour × (1 + hullboost)
    cost_cr: int           # у Lightweight Alloy = 0 (реальные данные, НОЛЬ, не NULL)
    source: str            # 'data/coriolis/ships/<key>.json' (относительный путь проекта)
    verified_at: str       # дата синка coriolis-датасета (не дата запуска)


@dataclass(frozen=True)
class StationInfo:
    station_id: int
    system_id64: int          # система станции (CR-5: пары только внутри одной)
    station_name: str
    station_type: str | None
    pads_large: bool | None   # None = нет данных (NULL в БД)
    pads_medium: bool | None
    pads_small: bool | None
    market_update_time: str | None  # сырое значение (может быть битым)
    update_time_valid: bool         # False если значение не в окне / слишком старое
    data_date: str
    source: str
    verified_at: str


@dataclass(frozen=True)
class SystemInfo:
    id64: int
    name: str
    x: float | None    # None = координат нет (в БД 0.0/0.0/0.0 = фикция-заглушка)
    y: float | None
    z: float | None
    security: str | None
    data_date: str
    source: str
    verified_at: str


@dataclass(frozen=True)
class MarketRow:
    system_id64: int
    station_id: int
    station_name: str
    symbol: str
    commodity_name: str
    category: str
    buy_price: int   # 0 = товар НЕ продаётся станцией (семантика Spansh)
    sell_price: int  # цена, по которой станция ПОКУПАЕТ у игрока; 0 = не покупает
    supply: int      # 0 при buy_price>0 = «неизвестно/∞», НЕ «нет товара»
    demand: int      # 0 = «∞» (ограничения нет)
    data_date: str
    source: str
    verified_at: str


def _parse_ts(value: str | None) -> datetime | None:
    """ISO-метка -> aware datetime. Naive-метка (без Z/суффикса) считается UTC
    (CR-10): иначе вычитание aware-now − naive даёт TypeError."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _is_update_time_valid(raw: str | None, data_date_raw: str | None,
                           now: datetime | None = None) -> bool:
    ts = _parse_ts(raw)
    if ts is None:
        return False
    if now is None:
        now = datetime.now(timezone.utc)
    if ts < UPDATE_TIME_MIN or ts > now + UPDATE_TIME_MAX_OFFSET:
        return False
    dd = _parse_ts(data_date_raw)
    if dd is not None and (dd - ts).days > MAX_UPDATE_STALENESS_DAYS:
        return False
    return True


def _pads_bool(value: object) -> bool | None:
    """Колонки pads_* в БД — счётчик палов (int) или NULL; наружу — bool/None."""
    if value is None:
        return None
    try:
        return int(value) > 0
    except (TypeError, ValueError):
        return None


class DataLayer:
    """Read-only доступ к ed.db + data/. Кэш в памяти: ed.db статична до
    пересборки build_db.py, перечитывать незачем (контракт 06a §1.1).

    Протокол пересборки при работающем приложении (CR-1): перед запуском
    build_db — release() (закрыть соединение и очистить кэш; на Windows
    os.replace поверх открытого файла падает с PermissionError), после
    завершения — reopen() (пересоздать соединение, кэш пуст). При ошибке
    пересборки старый файл БД цел — reopen() работает на нём, приложение
    продолжает работу. Соединение/кэш защищены threading.Lock (пересборка
    идёт в воркере, запросы UI — из UI-потока)."""

    def __init__(self, db_path: Path | str | None = None,
                 state_path: Path | str | None = None) -> None:
        # Дефолты — изоляция W1-B: «сначала профиль, репозиторий-fallback»
        # (_default_runtime_path); явные пути приоритетнее.
        self.db_path = (Path(db_path) if db_path
                        else _default_runtime_path(
                            Path("knowledge") / "ed.db"))
        self.state_path = (Path(state_path) if state_path
                           else _default_runtime_path(
                               Path("data") / "sync_state.json"))
        self._lock = threading.RLock()
        self._cache: dict = {}
        self._conn: sqlite3.Connection | None = None
        self._open()

    def _uri(self) -> str:
        """file: URI с percent-экранированием (CR-15): символы '#', '%',
        пробелы в пути ломают наивную склейку URI."""
        return Path(self.db_path).resolve().as_uri() + "?mode=ro"

    def _open(self) -> None:
        """(Пере)открыть ro-соединение. Вызывающий владеет self._lock."""
        if not self.db_path.exists():
            raise DataLayerError(
                f"База данных не найдена: {self.db_path}. "
                "Выполните синхронизацию: python tools/sync/run_all.py")
        try:
            # check_same_thread=False: CR-1 протокол вызывает release()/reopen()
            # из воркера sync-потока, хотя соединение создаёт UI-поток; вся
            # работа с соединением идёт под self._lock (RLock)
            self._conn = sqlite3.connect(self._uri(), uri=True,
                                         check_same_thread=False)
            self._check_tables()
        except (sqlite3.Error, DataLayerError) as exc:
            if self._conn is not None:
                # иначе на Windows дескриптор держит файл
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None
            raise

    @property
    def connection(self) -> sqlite3.Connection:
        """Прямое соединение — для диагностики и тестов ro-режима.
        Записью пользоваться НЕЛЬЗЯ (URI mode=ro её запретит)."""
        if self._conn is None:
            raise DataLayerError(
                "Соединение с ed.db закрыто (идёт пересборки или close())")
        return self._conn

    def release(self) -> None:
        """CR-1: закрыть соединение и очистить кэш ПЕРЕД пересборкой ed.db.
        Идемпотентна; после — reopen()."""
        with self._lock:
            if self._conn is not None:
                self._conn.close()
            self._conn = None
            self._cache = {}

    def reopen(self) -> None:
        """CR-1: пересоздать соединение после пересборки (успешной или
        нет — при ошибке старый файл БД цел). Кэш пуст: следующие запросы
        видят новые данные. Бросает DataLayerError при недоступности БД."""
        with self._lock:
            self._cache = {}
            self._open()

    def close(self) -> None:
        """Закрыть соединение (выход приложения). Идемпотентна."""
        self.release()

    # --- internals ---

    def _check_tables(self) -> None:
        existing = {row[0] for row in self._conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        missing = [t for t in _REQUIRED_TABLES if t not in existing]
        if missing:
            raise DataLayerError(
                f"В {self.db_path} нет таблиц: {', '.join(missing)}. "
                "База не собрана или собрана частично — выполните: "
                "python tools/knowledge/build_db.py")

    def _query(self, sql: str) -> list:
        with self._lock:
            if self._conn is None:
                raise DataLayerError(
                    "Соединение с ed.db закрыто (идёт пересборки)")
            if sql not in self._cache:
                try:
                    self._cache[sql] = self._conn.execute(sql).fetchall()
                except sqlite3.Error as exc:
                    # контракт модуля: ошибки БД наружу — DataLayerError
                    raise DataLayerError(
                        f"Ошибка запроса к {self.db_path}: {exc}") from exc
            return self._cache[sql]

    # --- справочники ---

    def get_ships(self) -> list[ShipInfo]:
        return [
            ShipInfo(name=r[0], pad_size=r[1], cargo_max_t=r[2],
                     retail_cost_cr=r[3], source=r[4], verified_at=r[5])
            for r in self._query(
                "SELECT name, pad_size, cargo_max_t, retail_cost_cr, source, "
                "verified_at FROM ships ORDER BY name")
        ]

    def get_ship(self, name: str) -> ShipInfo | None:
        for ship in self.get_ships():
            if ship.name == name:
                return ship
        return None

    def commodity_symbol_for_token(self, token: str | None,
                                   ru_name: str | None = None) -> str | None:
        """Точное сопоставление товара из журнала/Cargo.json в symbol справочника.

        Пробует: symbol или name в fdev_commodity без учёта регистра (Type в
        журнале 'lepidolite' -> 'Lepidolite'); затем словарь официальных русских
        названий data/fdevids/commodity_ru.json (по ключу, по англ. en или по
        русскому ru — для Type_Localised) с переходом в symbol по fdev id."""
        def _norm(s):
            return (s or "").strip().lower()
        for probe in (token, ru_name):
            p = _norm(probe)
            if not p:
                continue
            safe = p.replace("'", "''")
            rows = self._query(
                "SELECT symbol FROM fdev_commodity "
                f"WHERE lower(symbol) = '{safe}' OR lower(name) = '{safe}' LIMIT 1")
            if rows:
                return rows[0][0]
        # Словарь RU/EN (ключ — FDEV/токен CamelCase, поля en/ru/id)
        try:
            import json as _json
            from app.paths import project_root as _proot
            dpath = _proot() / "data" / "fdevids" / "commodity_ru.json"
            if dpath.exists():
                dmap = _json.loads(dpath.read_text(encoding="utf-8"))
                probes = {_norm(x) for x in (token, ru_name) if x}
                for k, entry in dmap.items():
                    if not isinstance(entry, dict):
                        continue
                    cand = {_norm(k), _norm(entry.get("en")), _norm(entry.get("ru"))}
                    if probes & cand:
                        fid = entry.get("id")
                        if isinstance(fid, int):
                            r2 = self._query(
                                f"SELECT symbol FROM fdev_commodity WHERE id = {int(fid)} LIMIT 1")
                            if r2:
                                return r2[0][0]
                        return self.commodity_symbol_for_name(entry.get("en") or "")
        except Exception:  # noqa: BLE001
            pass
        return None

    def get_ship_by_journal_id(self, journal_id: str | None) -> ShipInfo | None:
        """Корабль по внутреннему идентификатору из события Loadout журнала
        (поле Ship — напр. 'hauler' — совпадает с ships.id в нижнем регистре;
        fallback — точное journal_symbol без учёта регистра)."""
        key = (journal_id or "").strip().lower()
        if not key or not all(c.isalnum() or c == "_" for c in key):
            return None
        col = "id"
        rows = self._query(
            f"SELECT name, pad_size, cargo_max_t, retail_cost_cr, source, "
            f"verified_at FROM ships WHERE lower({col}) = '{key}' LIMIT 1")
        if not rows:
            rows = self._query(
                f"SELECT name, pad_size, cargo_max_t, retail_cost_cr, source, "
                f"verified_at FROM ships WHERE lower(journal_symbol) = '{key}' LIMIT 1")
        if not rows:
            return None
        r = rows[0]
        return ShipInfo(name=r[0], pad_size=r[1], cargo_max_t=r[2],
                        retail_cost_cr=r[3], source=r[4], verified_at=r[5])

    def get_ship_bulkheads(self, ship_id: str) -> list[BulkheadInfo]:
        """Каталог бронь корпуса корабля из ed.db (ship_bulkheads; вердикт
        этапа 01 §4.1/§7.4 — helper для UI «Тип брони корпуса»).

        Read-only; порядок — по PK `id` (конвенция coriolis bO..bS). Все 247
        строк кэшируются одним запросом _query, выборка по ship_id — в Python
        (короткий список кораблей). Старая ed.db БЕЗ таблицы ship_bulkheads
        (до пересборки 2026-12-29) — пустой список: UI деградирует до
        стокового поведения (голый корпус), фит не падает."""
        try:
            rows = self._query(
                "SELECT ship_id, id, name, mass, hullboost, cost_cr, source, "
                "verified_at FROM ship_bulkheads ORDER BY ship_id, id")
        except DataLayerError:
            return []
        key = str(ship_id or "").strip().lower()
        return [
            BulkheadInfo(ship_id=r[0], id=r[1], name=r[2],
                         mass=float(r[3] or 0.0), hullboost=float(r[4] or 0.0),
                         cost_cr=int(r[5] or 0), source=r[6], verified_at=r[7])
            for r in rows if str(r[0] or "").strip().lower() == key
        ]

    def get_heat_capacity(self, ship_id: str) -> float | None:
        """ships.heat_capacity корабля (coriolis properties.heatCapacity;
        вердикт этапа 01 §4.2/§7.3, решение ГЧ OI-6).

        СЫРОЕ значение: условная единица — физические единицы и модель нагрева
        НЕ подтверждены; потребитель показывает число дословным текстом §7.3.
        Field-level provenance: значение — из coriolis, строка — из
        EDCommons-канона (ships.source); отдельной source-колонки нет
        (обоснование — DDL-комментарий + decision-log, вердикт §4.2).
        None — корабль не найден или старая ed.db без колонки heat_capacity."""
        try:
            rows = self._query("SELECT id, heat_capacity FROM ships")
        except DataLayerError:
            return None
        key = str(ship_id or "").strip().lower()
        for r in rows:
            if str(r[0] or "").strip().lower() == key:
                return float(r[1]) if r[1] is not None else None
        return None

    def commodity_symbol_for_name(self, name: str) -> str | None:
        """FDEV symbol по ТОЧНОМУ английскому названию товара (fdev_commodity.name).

        Нужно для сигналов хотспотов Spansh (напр. 'Low Temperature Diamonds' ->
        'LowTemperatureDiamond', 'Void Opal' -> 'Opal'): совпадение только по
        name (без учёта регистра), наивная склейка пробелов запрещена. Карта
        строится один раз из закэшированного запроса _query (без SQL-инъекций)."""
        key = "SELECT symbol, name FROM fdev_commodity"
        rows = self._query(key)
        if not hasattr(self, "_symbol_by_cname"):
            self._symbol_by_cname = {}
            for sym, cname in rows:
                if cname and sym and str(cname).lower() not in self._symbol_by_cname:
                    self._symbol_by_cname[str(cname).lower()] = str(sym)
        return self._symbol_by_cname.get((name or "").strip().lower())

    def sell_markets_for_symbol(self, symbol: str) -> list[dict]:
        """Рынки скупки товара (sell_price>0) с координатами систем из локальной
        ed.db — для выбора рынка сбыта кольца добычи офлайн (без сети)."""
        safe = str(symbol or "").replace("'", "''")
        if not safe:
            return []
        rows = self._query(
            "SELECT s.name, s.id64, s.x, s.y, s.z, m.station_name, m.station_id, "
            "c.sell_price, c.demand, c.data_date FROM econ_commodities c "
            "JOIN econ_markets m ON m.system_id64 = c.system_id64 "
            " AND m.station_id = c.station_id "
            "JOIN econ_systems s ON s.id64 = c.system_id64 "
            f"WHERE c.symbol = '{safe}' AND c.sell_price > 0")
        return [{"system_name": r[0], "system_id64": r[1], "x": r[2], "y": r[3],
                 "z": r[4], "station_name": r[5], "station_id": r[6],
                 "sell_price": r[7], "demand": r[8], "data_date": r[9]}
                for r in rows]

    def get_commodity_categories(self) -> list[str]:
        return [r[0] for r in self._query(
            "SELECT DISTINCT category FROM fdev_commodity "
            "ORDER BY category")]

    # --- экономика ---

    def get_systems(self) -> list[SystemInfo]:
        out: list[SystemInfo] = []
        for r in self._query(
                "SELECT id64, name, x, y, z, security, data_date, source, "
                "verified_at FROM econ_systems ORDER BY name"):
            x, y, z = r[2], r[3], r[4]
            # 0.0/0.0/0.0 — фикция-заглушка синка (06a §0): координат нет.
            if x == 0.0 and y == 0.0 and z == 0.0:
                x = y = z = None
            out.append(SystemInfo(id64=r[0], name=r[1], x=x, y=y, z=z,
                                  security=r[5], data_date=r[6],
                                  source=r[7], verified_at=r[8]))
        return out

    def get_stations(self, system_id64: int | None = None) -> list[StationInfo]:
        if system_id64 is None:
            rows = self._query(
                "SELECT station_id, system_id64, station_name, station_type, "
                "pads_large, pads_medium, pads_small, market_update_time, "
                "data_date, source, verified_at FROM econ_markets "
                "ORDER BY station_name")
        else:
            rows = self._query(
                "SELECT station_id, system_id64, station_name, station_type, "
                "pads_large, pads_medium, pads_small, market_update_time, "
                "data_date, source, verified_at FROM econ_markets "
                f"WHERE system_id64 = {int(system_id64)} ORDER BY station_name")
        return [
            StationInfo(
                station_id=r[0], system_id64=r[1], station_name=r[2],
                station_type=r[3],
                pads_large=_pads_bool(r[4]), pads_medium=_pads_bool(r[5]),
                pads_small=_pads_bool(r[6]), market_update_time=r[7],
                update_time_valid=_is_update_time_valid(r[7], r[8]),
                data_date=r[8], source=r[9], verified_at=r[10])
            for r in rows
        ]

    def get_market_rows(self, system_id64: int | None = None,
                        liquid_only: bool = False) -> list[MarketRow]:
        """JOIN econ_commodities × econ_markets (имя станции);
        system_id64=None → все синхронизированные системы. liquid_only=True —
        только строки, где buy_price>0 ИЛИ sell_price>0 (строки без цен
        отсекаются в SQL, экономя чтение/память в объединённой БД)."""
        conds: list[str] = []
        if system_id64 is not None:
            conds.append(f"c.system_id64 = {int(system_id64)}")
        if liquid_only:
            conds.append("(c.buy_price > 0 OR c.sell_price > 0)")
        where = ("WHERE " + " AND ".join(conds)) if conds else ""
        return [
            MarketRow(
                system_id64=r[0], station_id=r[1], station_name=r[2] or "",
                symbol=r[3], commodity_name=r[4], category=r[5],
                buy_price=r[6], sell_price=r[7], demand=r[8], supply=r[9],
                data_date=r[10], source=r[11], verified_at=r[12])
            for r in self._query(
                "SELECT c.system_id64, c.station_id, m.station_name, c.symbol, "
                "c.name, c.category, c.buy_price, c.sell_price, c.demand, "
                "c.supply, c.data_date, c.source, c.verified_at "
                "FROM econ_commodities c "
                "LEFT JOIN econ_markets m "
                "  ON m.station_id = c.station_id "
                " AND m.system_id64 = c.system_id64 "
                f"{where} ORDER BY c.station_id, c.symbol")
        ]

    def get_stations_with_bad_update_time(self) -> list[StationInfo]:
        return [st for st in self.get_stations() if not st.update_time_valid]

    # --- EXEC-P2 follow-up (major batch 2026-12-29): состояния станций/
    # фракций системы для блока «Риск и закон» деталей (read-only, те же
    # таблицы ed.db; интерпретация значений — в потребителе:
    # risk.station_state_notes, NULL/'None' -> без заметки) ---

    def get_station_state(self, system_id64: int, station_name: str):
        """Поле station_state станции (econ_markets.station_state) в системе.

        Возвращает значение КАК ЕСТЬ (NULL -> None; строка 'None' -> 'None':
        её отбрасывает потребитель, а не БД). Станция не найдена / пустое
        имя -> None. Сверка имени без учёта регистра (прецедент: станции
        кэшей и ed.db различаются регистром; _v1_body_extra в окне).
        Ошибки БД — DataLayerError (контракт модуля: наружу)."""
        name = str(station_name or "").strip()
        if not name:
            return None
        # _query принимает ТОЛЬКО текст SQL (кэш по тексту) — одинарные
        # кавычки в имени станции экранируются удвоением
        safe = name.replace("'", "''")
        rows = self._query(
            "SELECT station_state FROM econ_markets "
            f"WHERE system_id64 = {int(system_id64)} "
            f"AND LOWER(station_name) = LOWER('{safe}')")
        return rows[0][0] if rows else None

    def get_faction_states(self, system_id64: int) -> list:
        """Состояния фракций системы (econ_factions): список (name, state)
        в порядке имён. Значения как есть ('None' не фильтруется —
        отбрасывает потребитель risk.station_state_notes).

        Таблица econ_factions НЕ входит в _REQUIRED_TABLES (старые ed.db):
        при её отсутствии _query бросает DataLayerError — вызывающая
        сторона трактует это как «данных нет» (честное молчание)."""
        rows = self._query(
            "SELECT name, state FROM econ_factions "
            f"WHERE system_id64 = {int(system_id64)} ORDER BY name")
        return [(r[0], r[1]) for r in rows]

    # --- meta / sync-состояние ---

    def get_sync_state(self) -> dict:
        """Распарсенный data/sync_state.json; {} при отсутствии/битом файле."""
        try:
            with open(self.state_path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def get_economy_data_date(self) -> str | None:
        """data/economy/latest.txt, напр. '2026-12-26T20:56:29Z'; None если нет."""
        path = ROOT / "data" / "economy" / "latest.txt"
        try:
            text = path.read_text(encoding="utf-8").strip()
            return text or None
        except OSError:
            return None

    def get_system_names(self) -> list[str]:
        """Список систем для экономики — data/economy/systems.json; [] если нет."""
        path = ROOT / "data" / "economy" / "systems.json"
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            return [str(s) for s in data] if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    # --- метаданные restricted-слотов (FIX-1/FIX-2, вердикт аудита 2026-12-28 §3) ---

    def _coriolis_edid_map(self) -> dict:
        """edID -> (coriolis-ключ корабля, путь к файлу) из data/coriolis/ships/*.json.
        Локальные файлы без сети (контракт модуля); результат кэшируется на экземпляре."""
        cache = getattr(self, "_coriolis_edid_cache", None)
        if cache is None:
            import glob
            cache = {}
            for path in sorted(glob.glob(str(ROOT / "data" / "coriolis" / "ships" / "*.json"))):
                try:
                    data = json.loads(Path(path).read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(data, dict):
                    continue
                for key, val in data.items():
                    if isinstance(val, dict) and isinstance(val.get("edID"), int):
                        cache[val["edID"]] = (key, path)
            self._coriolis_edid_cache = cache
        return cache

    @staticmethod
    def _slot_entries(raw, skip_zero: bool = False, skip_pas: bool = False) -> list:
        """Записи coriolis slots.hardpoints/internal -> [{'size','name','eligible'}].
        eligible — список grp-ключей или None (слот без ограничения).
        skip_zero — отбросить записи класса 0 (tiny-хардпоинты = utility-слоты);
        skip_pas — отбросить PlanetaryApproachSuite (в optional_slots_json не входит)."""
        out = []
        for e in raw or []:
            if isinstance(e, dict):
                if skip_pas and str(e.get("name") or "") == "PlanetaryApproachSuite":
                    continue
                size = int(e.get("class") or 0)
                if skip_zero and size <= 0:
                    continue
                elig = e.get("eligible")
                el = sorted(str(k) for k in elig) if isinstance(elig, dict) and elig else None
                out.append({"size": size, "name": str(e.get("name") or ""), "eligible": el})
            else:
                size = int(e)
                if skip_zero and size <= 0:
                    continue
                out.append({"size": size, "name": "", "eligible": None})
        return out

    def _coriolis_ship_entry(self, fdev_id):
        """Запись корабля из data/coriolis/ships/<ключ>.json по ed.db ships.fdev_id
        (маппинг edID <-> fdev_id, сверен 49/49 — F1-r2 C2 вердикта)."""
        if fdev_id is None:
            return None
        cache = getattr(self, "_coriolis_file_cache", None)
        if cache is None:
            cache = {}
            self._coriolis_file_cache = cache
        ent = self._coriolis_edid_map().get(int(fdev_id))
        if not ent:
            return None
        key, path = ent
        if path not in cache:
            try:
                cache[path] = json.loads(Path(path).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                cache[path] = None
        data = cache[path]
        if not isinstance(data, dict):
            return None
        ship_ent = data.get(key)
        return ship_ent if isinstance(ship_ent, dict) else None

    def _ship_slot_meta(self, fdev_id, opt_sizes: list, hp_sizes: list):
        """slot_meta корабля: internal (без PAS) и hardpoints (без класса 0) из
        coriolis-файла, если размеры совпадают 1:1 с ships.optional_slots_json /
        hardpoints_json. Иначе None — фит использует плоские списки размеров
        (поведение без restricted-ограничений, как раньше)."""
        ship_ent = self._coriolis_ship_entry(fdev_id)
        if not ship_ent:
            return None
        slots = ship_ent.get("slots") or {}
        internal = self._slot_entries(slots.get("internal"), skip_pas=True)
        hardpoints = self._slot_entries(slots.get("hardpoints"), skip_zero=True)
        opt_n = [int(s) for s in opt_sizes or []]
        hp_n = [int(s) for s in hp_sizes or []]
        if ([m["size"] for m in internal] != opt_n or [m["size"] for m in hardpoints] != hp_n):
            return None
        return {"internal": internal, "hardpoints": hardpoints}

    def get_equipment_catalog(self) -> dict:
        """Read-only каталог для «Где купить» и «Оснащение (фит)» из ed.db:
        ships (слоты/пад/цена + fuel_tank_t и slot_meta restricted-слотов из
        coriolis-файлов), modules (покупные позиции cost>0 с символом,
        дедуплицированные по LOWER(symbol) с приоритетом записей БЕЗ
        extra_json.preEngineered — FIX-3; плейсхолдеры 'Unrecognised%' отсечены —
        FIX-12; поля живучести damage/rng/falloff/integrity + разобранный
        extra_json — FIX-6), edid_map (FDev id -> запись модуля для сопоставления
        Outfitting.json), systems_xyz (координаты из econ_systems).
        """
        ship_rows = self._query(
            "SELECT id, journal_symbol, name, pad_size, retail_cost_cr, "
            "optional_slots_json, hardpoints_json, utilities, core_slots_json, "
            "hull_mass_t, base_shield_mj, base_armour, speed_ms, pitch_dps, "
            "fdev_id, fuel_tank_t FROM ships")
        ships = []
        for (sid, jsym, name, pad, cost, opt_j, hp_j, util, core_j, hmass, bsh,
             bar, spd, pit, fdev_id, ftank) in ship_rows:
            def _lst(raw):
                try:
                    v = json.loads(raw) if raw else []
                    return [int(x) for x in v] if isinstance(v, list) else []
                except (ValueError, TypeError):
                    return []
            opt_sizes = _lst(opt_j)
            hp_sizes = _lst(hp_j)
            ships.append({
                "id": sid, "journal_symbol": jsym, "name": name,
                "pad_size": pad or "M", "retail_cost_cr": int(cost or 0),
                "optional_slots": opt_sizes, "hardpoints": hp_sizes,
                "utilities": int(util or 0), "core_slots": _lst(core_j),
                "hull_mass_t": float(hmass or 0.0),
                "base_shield_mj": float(bsh or 0.0), "base_armour": float(bar or 0.0),
                "speed_ms": float(spd or 0.0), "pitch_dps": float(pit or 0.0),
                # GAP-4/GAP-8 (данные-часть): ёмкость топливного бака для UI дальности/топлива
                "fuel_tank_t": float(ftank or 0.0),
                # FIX-1/FIX-2: restricted-слоты (military/mining/limpets/fighter/PAS)
                "slot_meta": self._ship_slot_meta(fdev_id, opt_sizes, hp_sizes),
            })
        ships.sort(key=lambda d: (d["name"] or ""))

        mod_rows = self._query(
            "SELECT category, grp, symbol, name, class, rating, mount, cost, "
            "mass, power, edid, extra_json, damage, rng, falloff, integrity "
            "FROM modules WHERE symbol IS NOT NULL "
            "AND name IS NOT NULL AND cost > 0 "
            "AND category IN ('hardpoint', 'internal')")
        # FIX-6 (D7): поля живучести/тепла из extra_json (данные в ed.db есть —
        # вердикт аудита 2026-12-28, предусловие GAP-2/FIX-7).
        # Примечание GAP-4: FSD-поля fuelmul/fuelpower/maxfuel/optmass уже несутся
        # в core_modules/core_by_symbol (grp='fsd', category='standard' — в список
        # покупных modules не входит); ёмкость бака — ships[].fuel_tank_t.
        _EXTRA_KEYS = ("damagedist", "fireint", "thermload", "shieldboost",
                       "hullreinforcement", "shieldreinforcement", "protection",
                       "shieldaddition")

        def _fnum(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                return None

        by_sym = {}
        for (cat, grp, sym, name, cls, rating, mount, cost, mass, power,
             edid, ex_j, damage, rng, falloff, integrity) in mod_rows:
            # FIX-12 (D17): плейсхолдеры каталога ('Unrecognised Weapon', grp 'mh')
            # не должны попадать в «Где купить»
            if grp == "mh" or str(name).strip().lower().startswith("unrecognised"):
                continue
            key = str(sym).lower()
            cargo_t = None
            bins = None
            extra = {}
            preeng = False
            if ex_j:
                try:
                    ex_d = json.loads(ex_j)
                    cv = ex_d.get("cargo")
                    if isinstance(cv, (int, float)):
                        cargo_t = int(cv)
                    bv = ex_d.get("bins")
                    if isinstance(bv, (int, float)):
                        bins = int(bv)
                    preeng = bool(ex_d.get("preEngineered"))
                    for k in _EXTRA_KEYS:
                        if k in ex_d:
                            extra[k] = ex_d[k]
                except (ValueError, TypeError, AttributeError):
                    cargo_t = None
            rec = {
                "category": cat, "grp": grp, "symbol": sym, "name": name,
                "cls": int(cls or 0), "rating": rating or "", "mount": mount or "",
                "cost": int(cost or 0), "mass": float(mass or 0.0),
                "power": float(power or 0.0), "edid": edid, "cargo_t": cargo_t,
                "bins": bins,
                # FIX-6: колонки живучести/урона + разобранные поля extra_json
                "damage": _fnum(damage), "rng": _fnum(rng), "falloff": _fnum(falloff),
                "integrity": (int(integrity) if _fnum(integrity) is not None else None),
                "extra": extra,
                "preengineered": preeng,
            }
            prev = by_sym.get(key)
            # FIX-3 (D3): дедупликация НЕ должна выбирать преинженерный/CG-вариант —
            # приоритет записям БЕЗ extra_json.preEngineered; внутри одного приоритета
            # побеждает более дорогая; '-len(name)' как критерий исключён.
            if prev is None or ((not rec["preengineered"], rec["cost"])
                                > (not prev["preengineered"], prev["cost"])):
                by_sym[key] = rec
        modules = sorted(by_sym.values(),
                         key=lambda m: (m["name"], m["cls"], m["rating"], m["mount"]))
        edid_map = {}
        for m in sorted(modules, key=lambda x: -x["cost"]):
            if m["edid"] is not None and int(m["edid"]) not in edid_map:
                edid_map[int(m["edid"])] = m

        sys_rows = self._query(
            "SELECT name, x, y, z FROM econ_systems WHERE x IS NOT NULL "
            "AND y IS NOT NULL AND z IS NOT NULL")
        systems_xyz = {str(n).lower(): (float(x), float(y), float(z))
                       for n, x, y, z in sys_rows if n}
        std_core_names = {
            "pp": "Power Plant", "t": "Thrusters", "fsd": "Frame Shift Drive",
            "ls": "Life Support", "pd": "Power Distributor", "s": "Sensors",
        }
        core_rows = self._query(
            "SELECT grp, symbol, name, class, rating, cost, mass, power, extra_json "
            "FROM modules WHERE grp IN ('pp','t','fsd','ls','pd','s') "
            "AND symbol IS NOT NULL AND name IS NOT NULL")
        core_by_sym = {}
        core_standard = []
        for grp, sym, name, cls, rating, cost, mass, power, ex_j in core_rows:
            try:
                ex = json.loads(ex_j) if ex_j else {}
            except (ValueError, TypeError):
                ex = {}
            rec = {
                "grp": grp, "symbol": sym, "name": name, "cls": int(cls or 0),
                "rating": rating or "", "cost": int(cost or 0),
                "mass": float(mass or 0.0), "power": float(power or 0.0), "extra": ex,
            }
            key = str(sym).lower()
            if key not in core_by_sym or rec["cost"] > core_by_sym[key]["cost"]:
                core_by_sym[key] = rec
            if (std_core_names.get(grp) == name and not ex.get("ship")
                    and str(rating) in ("A", "B", "C", "D", "E")):
                core_standard.append(rec)

        return {"ships": ships, "modules": modules, "edid_map": edid_map,
                "systems_xyz": systems_xyz, "core_modules": core_standard,
                "core_by_symbol": core_by_sym}