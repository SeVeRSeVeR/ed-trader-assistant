"""Настройки приложения-помощника: %LOCALAPPDATA%\\EDTraderAssistant\\settings.json
(датакласс + load/save; переопределение ED_TRADER_USER_DATA, миграция старого файла,
резервная копия settings.json.bak: save сохраняет валидное старое состояние,
load восстанавливает его при повреждении основного файла — вердикт 05 §7).

БЕЗ Qt. Мост в trade-engine — to_trade_config(s, ship) (контракт отчёта 06a §1.4);
импорт trade_engine — ЛЕНИВЫЙ (внутри функции), чтобы модуль импортировался и
тестировался даже до готовности пакета A.

Временные параметры (t_intra_min/t_jump_min/t_dock_min, jump_range_ly,
sco_multiplier) — [ОЦЕНКА] с default-значениями trade_engine; пользователь может
переопределить их в настройках (app-spec §5.3: «честность выше псевдоточности»).
Основания дефолтов — docstrings trade_engine.TradeConfig и app-spec §5.3.
"""
import json
import logging
import os
import shutil
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from app.paths import project_root, user_data_root

ROOT = project_root()
SETTINGS_PATH = ROOT / "app" / "settings.json"
# Имя-потомок «app» — строки уходят в handler из configure_logging через propagate
# (как у «app.ui», app/window.py:284).
log = logging.getLogger("app.settings")


@dataclass
class AppSettings:
    player_system: str = "Sol"
    player_station_id: int | None = None
    ship_name: str = "Adder"
    capital_cr: int = 1_000_000
    # Вместимость трюма с учётом грузовых модулей (т). None = базовый трюм
    # выбранного корабля из ed.db (ShipInfo.cargo_max_t).
    cargo_capacity_t: float | None = None
    # временная модель [ОЦЕНКА] — переопределение (app-spec §5.3; default'ы
    # дублируют trade_engine.TradeConfig — основания там же)
    t_intra_min: float = 3.0
    t_jump_min: float = 4.0
    t_dock_min: float = 3.0
    jump_range_ly: float = 15.0
    # Запас дальности прыжка под груз, % (MaxJumpRange в игре — максимум без
    # учёта полного трюма; эффективная дальность = jump_range_ly*(1 - pct/100)).
    jump_range_reserve_pct: float = 0.0
    time_calibration_info: str = ""
    table_widths: dict = field(default_factory=dict)
    layout_version: int = 0   # 2 — выверенные ширины после UX-аудита (разовая миграция)
    search_ui_mode: str = "region"   # вариант A: 'region' («От текущей точки») | 'system' (в текущей системе)
    # Точка закупки v2-поиска (вердикт 03 §8.2 А): "any" — любая станция
    # охвата (дефолт, молчаливого сужения нет) | "my_station" — моя текущая
    # станция по журналу. Валидация — _validate_values (_BUY_POINT_MODES).
    buy_point_mode: str = "any"
    # Планировщик авто-синка региона (вердикт 03 §3.2): 0 = ВЫКЛЮЧЕНО (дефолт —
    # старые settings.json без поля получают 0), иначе 1..72 ч. Валидация —
    # _validate_values (вне допустимого -> дефолт 0 + warning, не raise).
    region_auto_sync_interval_h: int = 0
    # Догрузка цен EDDN по расписанию (EXEC-P3, major batch 2026-12-29): после
    # КАЖДОЙ успешной синки региона (ok/partial) запускать модуль eddn_prices.
    # Дефолт ВЫКЛ (старые settings.json без поля получают False). Работает
    # только вне offline-режима; busy — пропуск без очереди. Валидация —
    # _validate_values (не-bool -> False + warning, не raise).
    eddn_auto_sync: bool = False
    # Активный маршрут трекера (вердикт 03 §4.8): dict | None. Структура
    # проверяется в _validate_values; битый dict -> None + warning (авто-очистка
    # молча не допускается). None — зарегистрирован в _NULLABLE_FIELDS.
    active_route: dict | None = None
    window_width: int | None = None
    window_height: int | None = None
    sco_multiplier: float = 0.5
    scouting: bool = False
    # фильтры/поиск (M3)
    mode: str = "loops"                 # 'from_station' | 'loops'
    max_hops: int | None = None         # M3: макс. число хоpов (intra v1 — no-op)
    # M2/U6: None = без фильтра возраста — дефолт (данные обновляются ~раз
    # в 12 ч; строки старше порога помечаются, а не скрываются). Число —
    # фильтр включён.
    max_price_age_h: float | None = None
    min_profit_cr: int = 0
    min_margin_pct: float = 0.0
    # U4-2 (этап 08, консенсус §5): персист чекбоксов строгого отбора
    # (window.py:1661-1669). Дефолты = UI-дефолты виджетов. Потребители —
    # cfg.strict_stock / cfg.strict_demand (trade_engine.TradeConfig,
    # chain_engine, quick_check); проброс из settings делает интегратор.
    strict_stock: bool = True
    strict_demand: bool = False
    forbidden_commodities: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)   # пусто = все
    # Фильтр контрактов (фича F8, пакет 2026-12-29): выбранная категория
    # товара (EN-категория из данных каталога) для панели поиска; пусто =
    # «Любая» — фильтр выключен. UI-комбо на вкладке поиска; движок фильтрует
    # через TradeConfig.categories (trade_engine).
    search_categories: list[str] = field(default_factory=list)
    # Чекбокс «Только станции, где садится мой корабль» (фича F8): строгий
    # пал = класс палы корабля в обычном поиске v1. False по умолчанию —
    # прежняя семантика «любая» (неизвестные палы допускаются с предупреждением).
    ship_strict_landing: bool = False
    # Фильтр «Уровень закона» (EXEC-P2, major batch 2026-12-29): "" =
    # «Не важно» (дефолт — фильтр ВЫКЛЮЧЕН, выдача не меняется); иначе
    # токен порога ("criminal"/"low"/"medium"/"high" — data-значения комбо
    # на вкладке поиска, app/risk.SECURITY_FILTER_OPTIONS). Фильтр применяет
    # UI-слой окна (движки НЕ меняются); системы БЕЗ данных о законе (н/д)
    # НЕ исключаются (решение ГЧ 2026-12-29 п.1). Валидация —
    # _validate_values (вне набора -> "" + warning, не raise).
    min_security_level: str = ""
    horizon_radius_ly: float | None = None
    # v2 «От текущей точки» (interstellar-spec §4 Q4): радиус регионального
    # поиска, ly. None = авто 2×jump_range_ly (дефолт 30 ly при дальности 15);
    # целое — фиксированный радиус (спинбокс на вкладке поиска).
    region_radius_ly: int | None = None
    # E3-B (2027-01-02, аудит пресета «радиус+фильтры»): пресеты панели
    # поиска, которые раньше не переживали перезапуск. Дефолты = UI-дефолты
    # виджетов. Валидация — _validate_values (вне набора -> дефолт +
    # warning, не raise).
    # «Только система якоря» (чекбокс region_only_anchor_chk, зеркалится
    # на вкладку «Синхронизация»).
    region_only_anchor: bool = False
    # Охват контрактов (комбо area_mode_combo): 'anchor' | 'system' |
    # 'radius' | 'jumps' (data-значения комбо window.py).
    region_area_mode: str = "anchor"
    # Размер области охвата в прыжках (спин area_jumps_spin, режим 'jumps'),
    # диапазон 1..50.
    region_area_jumps: int = 3
    # Фильтр класса палы станций v1-поиска (комбо pad_combo): "" = «любая»
    # (дефолт — фильтр выключен), иначе "S"/"M"/"L".
    search_pad_size: str = ""
    # E3-B пункт 2 (открытый пункт E3-A): учёт CR-издержек топлива в плане
    # сессии (SessionPlanDialog). Выключено по умолчанию — прежнее поведение
    # (fuel_cost_cr=None). Цена CR/т — ТОЛЬКО явный ввод пользователя
    # (приоритет над оценкой ~50 CR/т); None/<=0 — цена не задана
    # (ноль «по умолчанию» запрещён), в _NULLABLE_FIELDS зарегистрировано.
    session_fuel_cost_enabled: bool = False
    session_fuel_price_cr_per_t: float | None = None
    # Авто-слежение за позицией из журнала игры (каждые 15 с, только локальный
    # файл журнала; поля позиции обновляются при фактическом перелёте/посадке).
    journal_auto_follow: bool = True
    # Поведение закрытия окна (запрос пользователя 2026-12-28): True —
    # крестик сворачивает помощника в системный трей вместо выхода
    # (действует, если трей доступен; иначе обычное закрытие).
    close_to_tray: bool = True
    # Оверлей поверх игры (вердикт 06-overlay-consensus §5 — 10 полей).
    # overlay_enabled: рантайм-сброс в False при старте («чистый старт»,
    # §5.1 — apply_overlay_clean_start; settings.json НЕ перезаписывается).
    # overlay_x/overlay_y: ОБЯЗАТЕЛЬНО зарегистрированы в _NULLABLE_FIELDS.
    # Диапазоны overlay_font_scale_pct (80–150) и overlay_transparency_pct
    # (0–25, жёсткий — вердикт §9) — _validate_values (вне → default +
    # warning, не raise). Старые settings.json без полей получают дефолты
    # через _coerce (миграция не нужна).
    overlay_enabled: bool = False
    overlay_click_through: bool = False
    overlay_show_route: bool = True
    overlay_show_status: bool = True
    overlay_show_cargo: bool = False
    overlay_show_age: bool = False
    overlay_x: int | None = None
    overlay_y: int | None = None
    overlay_font_scale_pct: int = 100
    overlay_transparency_pct: int = 0
    # Этап 07: справочник инженерии, подвкладка «4. Инженерия (справка)»
    # (вердикт 07-engineering-consensus §4.3): чекбокс «Показывать
    # «с инженерией» в таблице [ОЦЕНКА]» — дополнительная колонка значений
    # СПРАВОЧНОЙ таблицы; на расчёт фита НЕ влияет (OI-6). По умолчанию
    # снят. НЕ nullable — в _NULLABLE_FIELDS не входит; валидация типа —
    # _validate_values (не-bool -> False + warning, не raise).
    engineering_show_mods: bool = False
    # Автозапуск вместе с Windows (HKCU\...\CurrentVersion\Run,
    # app/autostart.py). False по умолчанию — включение только чекбоксом
    # на вкладке «Настройки».
    autostart_with_windows: bool = False
    # Режимы экономики (этап 02, вердикт 01 §1.1): 'hybrid' (дефолт — быстрый
    # поиск + онлайн-доверка лучших станций) | 'offline' (только сохранённые
    # данные, 0 сетевых подпроцессов) | 'sync_first' (полный синк региона
    # перед поиском — текущее поведение). Валидация значений — _validate_values
    # (ниже): unknown -> дефолт + warning.
    economy_mode: str = "hybrid"
    # Число станций онлайн-доверки /api/station в гибриде (3–10; рантайм-гард
    # N>=3 по бюджету — в потребителях, арбитраж C вердикта).
    quick_check_count: int = 5
    # TTL повторной онлайн-доверки станции, мин (15/30/60) — «не качать раньше»,
    # не хранение (find_fresh_fast_system(ttl_s=minutes*60)).
    quick_check_ttl_min: int = 30
    # Игровой MarketID станции игрока из журнала (Docked.MarketID,
    # journal_tracker.py:79–103). ОТДЕЛЬНО от player_station_id (другой домен
    # id — подмена запрещена, вердикт §1.1/E5 R3: 3221821952 = Hoffman
    # Installation, а не Chamberlain's Rest=128981216). None = не задан.
    player_market_id: int | None = None
    notify_threshold_cr_per_h: float | None = None   # S4, опц.
    # templates (S3)
    saved_searches: dict = field(default_factory=dict)
    language: str = "ru"
    # Самопроверка обновлений (фича F1, пакет 2026-12-29): публичный URL
    # JSON-меты последнего релиза. ПУСТО (дефолт) = проверка «не настроена» —
    # кнопка «Проверить обновления» на вкладке «Помощь» честно об этом пишет.
    # Ссылка 1drv.ms обрабатывается двухшаговым потоком (app/update_check.py).
    update_check_url: str = ""


def default_settings() -> AppSettings:
    return AppSettings()


# Поля, легально принимающие null в settings.json (CR-4): None — осмысленное
# значение (маппинг семантики: player_station_id/max_hops — «не задано»,
# max_price_age_h — «не фильтровать», horizon/notify — «выключено»).
# Значения — допустимые нет(None)-типы поля.
_NULLABLE_FIELDS = {
    "player_station_id": (int,),
    "cargo_capacity_t": (int, float),
    "window_width": (int,),
    "window_height": (int,),
    "max_hops": (int,),
    "max_price_age_h": (int, float),
    "horizon_radius_ly": (int, float),
    "region_radius_ly": (int,),
    "notify_threshold_cr_per_h": (int, float),
    # ОБЯЗАТЕЛЬНАЯ регистрация (вердикт §1.1, правка A QA-plan-r1 / K-1(a)):
    # без неё _type_ok при default is None отвергает ЛЮБОЕ значение, включая
    # любой int (_NULLABLE_FIELDS.get(key, ()) -> пустой кортеж).
    "player_market_id": (int,),
    # Вердикт 03 §4.8 (ОБЯЗАТЕЛЬНАЯ регистрация): активный маршрут трекера —
    # dict или None; без записи здесь _type_ok отвергает ЛЮБОЕ значение поля
    # с default None (см. граблю выше и ветку dict в _type_ok).
    "active_route": (dict,),
    # Вердикт 06 §5 (ОБЯЗАТЕЛЬНАЯ регистрация): позиция оверлея — int или
    # None (None = позиция по умолчанию, §11); без записи здесь _type_ok
    # при default None отвергает ЛЮБОЕ значение, включая любой int (грабля
    # выше). Range-валидации нет: clamp «интегрируется» оверлей-окном при
    # сохранении/показе (вердикт 06 §11.3).
    "overlay_x": (int,),
    "overlay_y": (int,),
    # E3-B (2027-01-02): цена топлива CR/т — None = «не задана» (оценка);
    # без записи здесь _type_ok при default None отвергает ЛЮБОЕ значение.
    "session_fuel_price_cr_per_t": (int, float),
}


def _type_ok(key: str, value, default) -> bool:
    """Соответствует ли значение из settings.json типу поля (CR-3).

    Правила: bool — только bool (bool НЕ считается int); int-поле — int
    (float — только целочисленный); float-поле — int или float; str — str;
    list — список str; dict — dict. None — только для _NULLABLE_FIELDS."""
    if value is None:
        return key in _NULLABLE_FIELDS
    if isinstance(value, bool):
        return isinstance(default, bool)
    if isinstance(value, (int, float)):
        if default is None:
            return isinstance(value, _NULLABLE_FIELDS.get(key, ())) and not (
                isinstance(value, float) and not float(value).is_integer())
        if isinstance(default, bool):
            return False
        if isinstance(value, float):
            return isinstance(default, float) or float(value).is_integer()
        return not isinstance(default, (str, list, dict))
    if isinstance(value, str):
        return isinstance(default, str)
    if isinstance(value, list):
        return (isinstance(default, list)
                and all(isinstance(v, str) for v in value))
    if isinstance(value, dict):
        # Поле с default None (напр. active_route): допустимый нет-тип берём
        # из _NULLABLE_FIELDS — иначе _NULLABLE_FIELDS не спасает от отказа
        # (_type_ok ниже сравнивал бы с None вместо кортежа допустимых типов).
        if default is None:
            return isinstance(value, _NULLABLE_FIELDS.get(key, ()))
        return isinstance(default, dict)
    return False


def _normalize_value(key: str, value, default):
    """Приведение типа принятого значения (CR-4): int -> float для float-полей,
    целочисленный float -> int для int-полей. None проходит как есть."""
    if value is None or isinstance(value, bool):
        return value
    float_field = (isinstance(default, float)
                   or (default is None
                       and key in _NULLABLE_FIELDS
                       and float in _NULLABLE_FIELDS[key]
                       and int not in _NULLABLE_FIELDS[key]))
    if float_field and isinstance(value, int):
        return float(value)
    if isinstance(default, int) and not isinstance(default, bool) \
            and isinstance(value, float):
        return int(value)
    return value


def _coerce(data: dict, defaults: AppSettings, warnings: list[str]) -> AppSettings:
    """Сборка AppSettings из словаря: неизвестные ключи — warning+ignore;
    некорректное значение поля — warning + default поля. Не бросаем.
    Типы проверяются явно (CR-3): setattr dataclass тип не валидирует, и
    «миллион» в capital_cr уехал бы дальше до TypeErrors в расчётах."""
    s = AppSettings()
    known = {f.name for f in fields(AppSettings)}
    for key, value in data.items():
        if key not in known:
            warnings.append("settings.json: неизвестное поле '%s' — игнорируется" % key)
            continue
        default = getattr(defaults, key)
        if not _type_ok(key, value, default):
            warnings.append(
                "settings.json: поле '%s' — некорректный тип значения %r — "
                "взят default %r" % (key, value, default))
            continue
        setattr(s, key, _normalize_value(key, value, default))
    _validate_values(s, warnings)
    return s


# Валидация ЗНАЧЕНИЙ (вердикт §1.1, правка A QA-plan-r1 / K-1(b)): в
# settings.py её НЕ было — _type_ok/_normalize_value проверяют только ТИП.
# Поведение: значение вне набора/диапазона -> дефолт + warning (не raise).
_ECONOMY_MODES = ("hybrid", "offline", "sync_first")
# Кортеж режимов точки закупки v2 (вердикт 03 §8.2 А — новый, рядом с
# _ECONOMY_MODES; ветка в _validate_values по образцу economy_mode).
_BUY_POINT_MODES = ("any", "my_station")
# Пороги фильтра «Уровень закона» (EXEC-P2, major batch 2026-12-29): "" =
# «Не важно» (фильтр выключен) + data-токены комбо (app/risk —
# SECURITY_FILTER_OPTIONS; ветка в _validate_values по образцу
# buy_point_mode).
_MIN_SECURITY_LEVELS = ("", "criminal", "low", "medium", "high")
_QUICK_CHECK_COUNT_RANGE = (3, 10)
_QUICK_CHECK_TTL_MIN_VALUES = (15, 30, 60)
# region_auto_sync_interval_h (вердикт 03 §3.2): 0 (выкл) или 1..72 ч;
# граница 72 ч — «редкий синк минимизирует риск rate-limit» (ED-8).
_REGION_AUTO_SYNC_RANGE_H = (1, 72)
# Оверлей (вердикт 06-overlay-consensus §5): масштаб шрифта 80–150 % (§10)
# и прозрачность 0–25 % (жёсткий диапазон, §9).
_OVERLAY_FONT_SCALE_RANGE = (80, 150)
_OVERLAY_TRANSPARENCY_RANGE = (0, 25)
# E3-B (2027-01-02): охват контрактов (data-значения area_mode_combo),
# диапазон спина «прыжков охвата» и классы пал pad_combo.
_AREA_MODES = ("anchor", "system", "radius", "jumps")
_AREA_JUMPS_RANGE = (1, 50)
_PAD_SIZES = ("", "S", "M", "L")
# Структура active_route (вердикт 03 §4.8).
_ACTIVE_ROUTE_STATUSES = ("active", "done", "unmatched")
_ACTIVE_ROUTE_STR_KEYS = ("started_ts", "symbol", "buy_station", "buy_system",
                          "sell_station", "sell_system")
_ACTIVE_ROUTE_PROGRESS_KEYS = ("bought_t", "spent_cr", "sold_t", "revenue_cr")


def _validate_values(s: AppSettings, warnings: list) -> None:
    """Явная валидация значений новых ключей режимов экономики (вызывается
    из _coerce после проверки типов; дефолты валидны по построению)."""
    if s.economy_mode not in _ECONOMY_MODES:
        warnings.append(
            "settings.json: economy_mode=%r вне набора %s — взят default "
            "'hybrid'" % (s.economy_mode, "/".join(_ECONOMY_MODES)))
        s.economy_mode = "hybrid"
    lo, hi = _QUICK_CHECK_COUNT_RANGE
    if not isinstance(s.quick_check_count, int) \
            or isinstance(s.quick_check_count, bool) \
            or not (lo <= s.quick_check_count <= hi):
        warnings.append(
            "settings.json: quick_check_count=%r вне диапазона %d–%d — "
            "взят default 5" % (s.quick_check_count, lo, hi))
        s.quick_check_count = 5
    if s.quick_check_ttl_min not in _QUICK_CHECK_TTL_MIN_VALUES:
        warnings.append(
            "settings.json: quick_check_ttl_min=%r вне набора 15/30/60 — "
            "взят default 30" % (s.quick_check_ttl_min,))
        s.quick_check_ttl_min = 30
    # Точка закупки v2 (вердикт 03 §8.2 А; дословный warning — вердикт).
    if s.buy_point_mode not in _BUY_POINT_MODES:
        warnings.append(
            "settings.json: buy_point_mode=%r вне набора any/my_station — "
            "взят default 'any'" % (s.buy_point_mode,))
        s.buy_point_mode = "any"
    # Планировщик авто-синка региона (вердикт 03 §3.2): 0 (выкл) или 1..72 ч,
    # иначе дефолт 0 + warning (по образцу quick_check_count; не raise).
    lo, hi = _REGION_AUTO_SYNC_RANGE_H
    v = s.region_auto_sync_interval_h
    if not isinstance(v, int) or isinstance(v, bool) \
            or not (v == 0 or lo <= v <= hi):
        warnings.append(
            "settings.json: region_auto_sync_interval_h=%r вне допустимого "
            "(0 или %d–%d) — взят default 0" % (v, lo, hi))
        s.region_auto_sync_interval_h = 0
    # Активный маршрут (вердикт 03 §4.8): битая структура -> None + warning.
    s.active_route = _validate_active_route(s.active_route, warnings)
    # Оверлей (вердикт 06 §5): вне диапазона -> default + warning (по образцу
    # quick_check_count; не raise). Диапазон позиции overlay_x/overlay_y здесь
    # НЕ проверяется — clamp делает окно оверлея при показе/сохранении (§11).
    lo, hi = _OVERLAY_FONT_SCALE_RANGE
    v = s.overlay_font_scale_pct
    if not isinstance(v, int) or isinstance(v, bool) or not (lo <= v <= hi):
        warnings.append(
            "settings.json: overlay_font_scale_pct=%r вне диапазона %d–%d — "
            "взят default 100" % (v, lo, hi))
        s.overlay_font_scale_pct = 100
    lo, hi = _OVERLAY_TRANSPARENCY_RANGE
    v = s.overlay_transparency_pct
    if not isinstance(v, int) or isinstance(v, bool) or not (lo <= v <= hi):
        warnings.append(
            "settings.json: overlay_transparency_pct=%r вне диапазона %d–%d — "
            "взят default 0" % (v, lo, hi))
        s.overlay_transparency_pct = 0
    # Этап 07 §4.3: engineering_show_mods — только bool; не-bool -> False +
    # warning (по образцу region_auto_sync_interval_h; не raise).
    if not isinstance(s.engineering_show_mods, bool):
        warnings.append(
            "settings.json: engineering_show_mods=%r не bool — взят default "
            "False" % (s.engineering_show_mods,))
        s.engineering_show_mods = False
    # Фича F8 (пакет 2026-12-29): ship_strict_landing — только bool;
    # не-bool -> False + warning (по образцу engineering_show_mods; не raise).
    if not isinstance(s.ship_strict_landing, bool):
        warnings.append(
            "settings.json: ship_strict_landing=%r не bool — взят default "
            "False" % (s.ship_strict_landing,))
        s.ship_strict_landing = False
    # EXEC-P3 (major batch 2026-12-29): eddn_auto_sync — только bool;
    # не-bool -> False + warning (по образцу ship_strict_landing; не raise).
    if not isinstance(s.eddn_auto_sync, bool):
        warnings.append(
            "settings.json: eddn_auto_sync=%r не bool — взят default "
            "False" % (s.eddn_auto_sync,))
        s.eddn_auto_sync = False
    # EXEC-P2 (major batch 2026-12-29): min_security_level — только из
    # набора порогов фильтра «Уровень закона»; вне набора -> "" + warning
    # (по образцу buy_point_mode; не raise). Тип уже проверен _type_ok
    # (str-поле): сюда попадают только строки.
    if s.min_security_level not in _MIN_SECURITY_LEVELS:
        warnings.append(
            "settings.json: min_security_level=%r вне набора %s — взят "
            "default ''" % (s.min_security_level,
                            "/".join(repr(v) for v in _MIN_SECURITY_LEVELS)))
        s.min_security_level = ""
    # E3-B (2027-01-02): пресеты поиска и топливо плана сессии — вне
    # набора/диапазона -> дефолт + warning (по образцу buy_point_mode;
    # не raise). Типы уже проверены _type_ok/_NULLABLE_FIELDS.
    if s.region_area_mode not in _AREA_MODES:
        warnings.append(
            "settings.json: region_area_mode=%r вне набора %s — взят "
            "default 'anchor'" % (s.region_area_mode,
                                  "/".join(_AREA_MODES)))
        s.region_area_mode = "anchor"
    lo, hi = _AREA_JUMPS_RANGE
    v = s.region_area_jumps
    if not isinstance(v, int) or isinstance(v, bool) \
            or not (lo <= v <= hi):
        warnings.append(
            "settings.json: region_area_jumps=%r вне диапазона %d–%d — "
            "взят default 3" % (v, lo, hi))
        s.region_area_jumps = 3
    if s.search_pad_size not in _PAD_SIZES:
        warnings.append(
            "settings.json: search_pad_size=%r вне набора %s — взят "
            "default ''" % (s.search_pad_size,
                            "/".join(repr(v) for v in _PAD_SIZES)))
        s.search_pad_size = ""
    if not isinstance(s.region_only_anchor, bool):
        warnings.append(
            "settings.json: region_only_anchor=%r не bool — взят default "
            "False" % (s.region_only_anchor,))
        s.region_only_anchor = False
    if not isinstance(s.session_fuel_cost_enabled, bool):
        warnings.append(
            "settings.json: session_fuel_cost_enabled=%r не bool — взят "
            "default False" % (s.session_fuel_cost_enabled,))
        s.session_fuel_cost_enabled = False
    # Цена топлива: допустимы только None («не задана») и число > 0 —
    # ноль «по умолчанию» запрещён (конвенция E3-A/E3-B); <=0/не-число
    # -> None + warning.
    price = s.session_fuel_price_cr_per_t
    if price is not None and (not isinstance(price, (int, float))
                              or isinstance(price, bool)
                              or float(price) <= 0):
        warnings.append(
            "settings.json: session_fuel_price_cr_per_t=%r — цена должна "
            "быть > 0 или отсутствовать — взят default None" % (price,))
        s.session_fuel_price_cr_per_t = None


def _validate_active_route(route, warnings: list):
    """Валидация структуры active_route (вердикт 03 §4.8).

    Обязательные ключи: version:int>=1, started_ts:str, symbol:str,
    buy_station:str, buy_system:str, sell_station:str, sell_system:str,
    planned_t:number>0, step:int in (1,2), status:str in
    ("active","done","unmatched"); прогресс bought_t/spent_cr/sold_t/
    revenue_cr — defaults 0. Битый dict -> None + warning (авто-очистка молча
    НЕ допускается). None проходит как есть (поле nullable)."""
    if route is None:
        return None

    def _bad():
        warnings.append(
            "settings.json: active_route — битая структура — сброшен в None")
        return None

    if not isinstance(route, dict):
        return _bad()
    version = route.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        return _bad()
    for key in _ACTIVE_ROUTE_STR_KEYS:
        if not isinstance(route.get(key), str):
            return _bad()
    planned_t = route.get("planned_t")
    if isinstance(planned_t, bool) or not isinstance(planned_t, (int, float)) \
            or planned_t <= 0:
        return _bad()
    step = route.get("step")
    if not isinstance(step, int) or isinstance(step, bool) or step not in (1, 2):
        return _bad()
    if route.get("status") not in _ACTIVE_ROUTE_STATUSES:
        return _bad()
    out = dict(route)
    for key in _ACTIVE_ROUTE_PROGRESS_KEYS:
        value = out.get(key, 0)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return _bad()
        out[key] = value
    return out


def _default_settings_path() -> Path:
    """Путь настроек по умолчанию: %LOCALAPPDATA%\\EDTraderAssistant\\settings.json.

    Пользовательские настройки больше не лежат внутри папки дистрибутива и не
    сбрасываются make_dist.py. При первом обращении старый файл настроек
    (<ROOT>/app/settings.json — и исходников, и каталога exe) копируется в новое
    место, если там ещё нет файла.
    """
    p = user_data_root() / "settings.json"
    legacy = Path(SETTINGS_PATH)
    try:
        if not p.exists() and legacy.exists() and p != legacy:
            p.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(legacy, p)
    except OSError as exc:
        log.warning("settings.json: не удалось выполнить миграцию старых "
                    "настроек в %s: %s", p, exc)
    return p


def _settings_backup_path(p: Path) -> Path:
    """Единое имя резервной копии: <файл>.bak (settings.json.bak).

    Единственный источник имени для save И load (вердикт 05 §7.1)."""
    return p.with_name(p.name + ".bak")


def _read_valid_dict(p: Path):
    """Прочитать dict из JSON-файла или None (битый/отсутствующий/не-dict
    корень — молча отбрасывается). Те же проверки, что и в `_backup_valid_old`."""
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _backup_valid_old(p: Path) -> None:
    """Best-effort: валидное старое содержимое основного файла скопировать
    в .bak перед перезаписью (вердикт 05 §7.2).

    НИКОГДА не роняет сохранение. Битый/не-dict основной файл НЕ затирает
    хороший .bak; после сбоя записи остатков .bak.tmp не остаётся."""
    bak = _settings_backup_path(p)
    try:
        raw = p.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return  # нет старого файла/чтение невозможно/битый НЕ-UTF8 — бэкап не
        # нужен; UnicodeDecodeError — подкласс ValueError (QA-план 05-r1 K-1)
    try:
        data = json.loads(raw)
    except ValueError:
        return  # битый основной файл — .bak НЕ трогаем (ключевое правило)
    if not isinstance(data, dict):
        return  # валидный JSON, но не объект — тоже не бэкапим
    tmp = bak.with_name(bak.name + ".tmp")
    try:
        tmp.write_text(raw, encoding="utf-8")
        os.replace(str(tmp), str(bak))
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        log.warning("settings.json.bak не записан: %s", exc)


def _settings_from_dict(data: dict, defaults: AppSettings,
                        warnings: list[str]) -> AppSettings:
    """Единый внутренний путь применения словаря к AppSettings: _coerce +
    проверка player_system. Общий для основного файла и восстановления из .bak
    (копипасты парсинга нет — вердикт 05 §7.3 п.2)."""
    s = _coerce(data, defaults, warnings)
    if not s.player_system:
        warnings.append("система игрока не задана (player_system пуст) — укажите её в настройках")
    return s


def load_settings(path: Path | None = None) -> tuple[AppSettings, list[str]]:
    """(настройки, список предупреждений). Битый/отсутствующий файл -> defaults +
    warning, НЕ raise. Первый запуск (файла нет) — warning о настройках по
    умолчанию (при наличии .bak он НЕ читается — вердикт 05 §7.3 п.1).
    Повреждение основного файла — восстановление из settings.json.bak через
    ту же нормализацию `_coerce` (вердикт 05 §7.3 п.2)."""
    p = Path(path) if path is not None else _default_settings_path()
    warnings: list[str] = []
    defaults = default_settings()
    if not p.exists():
        warnings.append("settings.json не найден (%s) — применены настройки по умолчанию" % p)
        return defaults, warnings
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("ожидался JSON-объект")
    except Exception as e:
        bak_data = _read_valid_dict(_settings_backup_path(p))
        if bak_data is not None:
            warnings.append(
                "settings.json повреждён (%s) — применена резервная копия "
                "settings.json.bak (последние сохранённые настройки)" % e)
            return _settings_from_dict(bak_data, defaults, warnings), warnings
        warnings.append("settings.json повреждён (%s) — применены настройки по умолчанию" % e)
        return defaults, warnings
    return _settings_from_dict(data, defaults, warnings), warnings


def apply_overlay_clean_start(s: AppSettings) -> bool:
    """«Чистый старт» оверлея — рантайм-сброс overlay_enabled в False (binding,
    вердикт 06-overlay-consensus §5.1).

    При запуске приложения оверлей скрыт и включается только явным действием
    пользователя в текущем запуске: persisted-значение может быть true в
    settings.json, но вызывающая сторона (main.py после load_settings() либо
    конструктор MainWindow — по вердикту §5.1/§15.1) ДО первого показа
    обязана вызвать этот хук. settings.json при старте НЕ перезаписывается —
    сброс действует только на рантайм-копию (образец конвенции «старые файлы
    получают дефолт», settings.py:57-60). Факт сброса пишется в лог
    (propagate -> logs/app.log). Возвращает True, если сброс выполнялся."""
    if s.overlay_enabled:
        log.info("Чистый старт: overlay_enabled сброшен в False на рантайме "
                 "(settings.json не перезаписан — вердикт 06 §5.1)")
        s.overlay_enabled = False
        return True
    return False


def save_settings(s: AppSettings, path: Path | None = None) -> None:
    """Атомарная запись settings.json: временный файл в той же папке + replace.
    Защищает от частично записанного JSON при одновременной записи из фонового
    тика журнала и кнопок окна (а также от чтения пустого файла в момент записи).
    Перед перезаписью валидное старое состояние копируется в settings.json.bak
    (best-effort — сбой бэкапа сохранение не ломает; вердикт 05 §7.2)."""
    p = Path(path) if path is not None else _default_settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    _backup_valid_old(p)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(asdict(s), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(str(tmp), str(p))


def effective_jump_range_ly(s: AppSettings) -> float:
    """Дальность прыжка с учётом заданного игроком запаса под груз, ly."""
    base = float(s.jump_range_ly)
    pct = max(0.0, min(90.0, float(s.jump_range_reserve_pct or 0.0)))
    return base * (1.0 - pct / 100.0)


def to_trade_config(s: AppSettings, ship):
    """Мост settings -> trade_engine.TradeConfig (контракт 06a §1.4).

    ship — data_layer.ShipInfo (используются name-совместимые поля cargo_max_t,
    pad_size); импорт TradeConfig ленивый, чтобы settings работал без пакета A.
    """
    from app.trade_engine import TradeConfig
    return TradeConfig(
        ship_name=s.ship_name,
        cargo_max_t=(int(round(float(s.cargo_capacity_t)))
                     if s.cargo_capacity_t and float(s.cargo_capacity_t) > 0
                     else ship.cargo_max_t),
        pad_size=ship.pad_size,
        capital_cr=s.capital_cr,
        t_intra_min=s.t_intra_min,
        t_jump_min=s.t_jump_min,
        t_dock_min=s.t_dock_min,
        jump_range_ly=effective_jump_range_ly(s),
        sco_multiplier=s.sco_multiplier,
        scouting=s.scouting,
        max_hops=s.max_hops,
        forbidden_symbols=frozenset(s.forbidden_commodities),
        min_profit_cr=s.min_profit_cr,
        min_margin_pct=s.min_margin_pct,
        max_price_age_h=s.max_price_age_h,
        categories=frozenset(s.categories) if s.categories else None,
        mode=s.mode,
        home_station_id=s.player_station_id,
        horizon_radius_ly=s.horizon_radius_ly,
    )