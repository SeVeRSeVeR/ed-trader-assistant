"""app/window.py — главное окно приложения-помощника (PySide6).

Восемь вкладок: «Поиск контрактов», «Синхронизация», «Настройки», «Сложные
маршруты», «Добыча», «Где купить», «Оснащение (фит)», «Помощь» (справка по
приложению с оглавлением и поиском).
Тяжёлая работа — ТОЛЬКО в QThreadPool/QRunnable-воркерах (SearchWorker/_SyncWorker
в main.py), UI-поток не блокируется. Сетевых вызовов нет (offline-first): вся
сеть — в подпроцессах tools/sync через SyncBridge.

Состояния вкладки поиска (app-spec §7): loading (спиннер «Читаем локальную
базу данных…»),
error (понятный текст + кнопка «Синхронизировать данные»), empty (предложение
расширить systems.json / выполнить sync). Дисклеймер M5 внизу вкладки поиска.

UI-тексты — на русском. Цветовая маркировка возраста данных (M2, пороги 6/24 ч
из trade_engine; рекомендация economy_update_cadence §4 — записи старше 6 ч
помечать как ненадёжные).
"""
from __future__ import annotations

import logging
import math
import re
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QRunnable, Qt, QTimer, Signal, Slot
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QIntValidator,
                           QKeySequence, QPalette, QShortcut)
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout,
    QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMainWindow, QListWidget, QListWidgetItem, QMenu, QMessageBox,
    QProgressBar, QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSpinBox,
    QStackedWidget, QSystemTrayIcon, QTabWidget, QTableWidget, QTableWidgetItem,
    QTextEdit, QVBoxLayout, QWidget,
)

from app import (age_scale, autostart, cache_db, engineering_calc,
                 engineering_lookup, equipment_engine, fit_engine,
                 game_session, hull_armor, i18n,
                 journal_tracker, jump_range, loadout_fit, market_import,
                 mining_trade_bridge, profile_transfer, quick_check,
                 refresh_service, ship_guide, sync_service, update_check)
from app.version_info import (APP_VERSION, RELEASE_NOTES, read_build_info)
from app.chain_engine import ChainConfig, build_chains
from app.data_layer import DataLayerError
from app.mining_engine import (MiningConfig, evaluate_res_sites, evaluate_sites,
                               mining_offer_details_text)
from app.paths import project_root, user_data_root
from app.route_tracker import (RouteTracker, begin_route, resolve_buy_station,
                               restore_state, save_route_state,
                               take_from_offer)
from app.settings import (AppSettings, apply_overlay_clean_start,
                          effective_jump_range_ly, load_settings,
                          save_settings, to_trade_config)
# Нормализация тултипов (этап 08, UXP-7, вердикт 08 §3.1): модуль волны 1 —
# normalize_tooltip + обёртки для ячеек таблиц и виджетов.
from app.tooltip_utils import set_item_tooltip, set_widget_tooltip
# Оверлей поверх игры (вердикт 06-overlay-consensus §16): СТАТИЧЕСКИЙ
# module-level импорт — видимость в графе модулей PyInstaller (hiddenimports
# не требуются); модуль оверлея НЕ импортирует app/window (цикла нет).
from app.overlay_window import OverlaySnapshot, OverlayWindow
# План 06 N-4: канон fmt_data_date перенесён в app/age_scale.py (канон
# возраста — единый источник); window ре-экспортирует имя — внутренние
# вызовы и test_ui_smoke импортируют его отсюда, поведение без изменений.
from app.age_scale import fmt_data_date  # noqa: F401
# CR-13/ж: пороги свежести — ЕДИНЫЙ источник (trade_engine); хардкод 6 ч в UI
# рассинхронизировался бы при изменении порогов движка.
from app.trade_engine import (CONTRABAND_PROHIBITED, CONTRABAND_UNKNOWN,
                              FRESH_LIMIT_H, STALE_LIMIT_H, TradeConfig,
                              find_area_offers, find_interstellar_offers, find_trades,
                              is_anomalous_margin,
                              rank_interstellar_offers, rank_offers)

# Вердикт 05 §8.1: СТАТИЧЕСКИЙ импорт модуля диагностики (PyInstaller должен
# включить его в сборку). Если модуль ещё не создан в текущем дереве — окно
# не падает: воркер делает ленивый повторный импорт, а при недоступности
# показывает честную ошибку в статусе (§5 п.7).
try:
    from app import diagnostics as _diagnostics_module  # noqa: F401
except ImportError:
    _diagnostics_module = None


# Волна 2 (вердикт 2026-12-29 §7.2-7.3): обязательные метки брони/теплоёмкости.
# Источник формулы — EDCD/coriolis Calculations.js (fetch 2026-12-29); игровая
# сверка не выполнена (CLIENT_CHECKS), поэтому слово «точно» в метках брони
# ДО игровой сверки ЗАПРЕЩЕНО (вердикт N-14).
_ARMOR_SOURCE_LABEL = ("формула EDCD/coriolis Calculations.js, сверка 2026-12-29; "
                       "игровая сверка не выполнена")


def _heat_capacity_lines(value) -> list[str] | None:
    """Текст показа теплоёмкости дословно по вердикту §7.3 (решение ГЧ OI-6):
    «Теплоёмкость (параметр корпуса): N — условная единица из данных Coriolis;
    физические единицы и модель нагрева не подтверждены» + отдельная строка
    источника. «Время до перегрева» НЕ показывается и НЕ рассчитывается
    (формула теплового баланса первоисточником не подтверждена).
    None — значения нет (корабль не найден / нет колонки в ed.db)."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return ["Теплоёмкость (параметр корпуса): %g — условная единица из данных "
            "Coriolis; физические единицы и модель нагрева не подтверждены" % value,
            "данные: EDCD/coriolis-data (локальный каталог)"]


def _bulkhead_armor_total(base_armour, bh_sel: dict) -> float:
    """Итоговая броня при выбранной броне — app/hull_armor.total_armor
    (HRP-параметр по умолчанию 0 — слой HRP в базовую модель не входит,
    вердикт §5.2). Формула: baseArmour × (1 + hullboost), hullboost — сырая
    прибавка к единице из ed.db ship_bulkheads."""
    return hull_armor.total_armor(base_armour, float(bh_sel.get("hullboost") or 0.0), 0.0)


def _is_dark_ui() -> bool:
    return QGuiApplication.palette().color(QPalette.ColorRole.Window).lightness() < 128


def _cell_contrast_colors(kind: str, dark: bool | None = None) -> tuple[QColor, QColor]:
    """Пара (фон, текст) для выделенных ячеек, гарантированно читаемая в теме.

    Устанавливать фон без явного цвета текста нельзя: в тёмной теме Qt рисует
    светлый текст, и белые буквы на пастельной заливке не видны. Все 6 пар
    проверены расчётом контраста WCAG (6.7–10.9 при норме >=4.5)."""
    is_dark = _is_dark_ui() if dark is None else bool(dark)
    table = {
        "ok": (("#1f4d2e", "#c8f7d2") if is_dark else ("#dff3e4", "#123d22")),
        "bad": (("#5c2428", "#ffe3e6") if is_dark else ("#fde2e2", "#5c1418")),
        "warn": (("#4d3d16", "#ffe8a3") if is_dark else ("#fff3cd", "#4d3800")),
    }
    bg_s, fg_s = table.get(kind, table["warn"])
    return QColor(bg_s), QColor(fg_s)


def _muted_style() -> str:
    return "color: #b9c2cc;" if _is_dark_ui() else "color: #4b5560;"


def _ov_num(v) -> str:
    """Короткое форматирование числового поля каталога («—» если нет)."""
    return ("%g" % v) if isinstance(v, (int, float)) and not isinstance(v, bool) else "—"


def _quick_fail_reason(detail: str) -> str:
    """§1.7 плашка 1: <причина> — таймаут / нет сети / ошибка сервера."""
    d = (detail or "").lower()
    if "таймаут" in d or "timeout" in d:
        return "таймаут"
    if any(w in d for w in ("сеть", "network", "dns", "connection",
                            "соединени", "интернет", "internet")):
        return "нет сети"
    return "ошибка сервера"


def _plate_btn_tooltip(text: str) -> str:
    """QA-A N-1: непустые русские тултипы кнопок плашек §1.7."""
    if text.startswith("Расширить радиус до"):
        return ("Увеличить радиус поиска от якоря на 10 световых лет "
                "(не более 100) и выполнить поиск заново.")
    tips = {
        "Повторить онлайн-проверку":
            "Повторить поиск в режиме «Быстрый»: сначала сохранённые данные, "
            "затем онлайн-проверка свежих цен у сервера.",
        "Полная синхронизация региона":
            "Полная синхронизация региона от якоря (занимает продолжительное "
            "время, зато данные самые полные).",
        "Перейти в режим «Только сохранённые данные»":
            "Переключить режим экономики на «Только сохранённые данные (без "
            "сети)» — поиск больше не использует интернет.",
        "Показать сохранённые данные без фильтра возраста":
            "Снять фильтр возраста данных и выполнить поиск заново — старые "
            "сохранённые строки не будут скрыты фильтром.",
    }
    return tips.get(text, "Действие на панели результатов поиска.")


def _fmt_age_hours(max_age_h: float | None) -> str:
    """Возраст для плашек: «<1 ч» / «3.5 ч» / «2.1 дн»; None — «неизвестен».
    НЕ fmt_hours (та приклеивает «назад» — здесь это «возраст ДО X»)."""
    if max_age_h is None:
        return "неизвестен"
    if max_age_h < 1.0:
        return "<1 ч"
    if max_age_h < 48.0:
        return "%.1f ч" % max_age_h
    return "%.1f дн" % (max_age_h / 24.0)


def _accent_style() -> str:
    return "color: #9cc5ff;" if _is_dark_ui() else "color: #1d4ed8;"


# Этап 08 (U5-5, арбитраж 7): ровно ОДНА акцентная кнопка действия на экран
# (список primary — UX5-r2 §2.2; вкладка «Сложные маршруты» исключена —
# кнопки построения там нет, цепочки строятся из контекстного меню контракта).
# Поведение не меняется: только objectName + акцентный fg из палитры.
def _primary_btn_style() -> str:
    return ("QPushButton { color: %s; font-weight: bold; }"
            % _role_colors("accent")[0])


# Этап 08 (U5-8, консенсус §3): единые константы отступов корневых макетов
# страниц и групп (UX5-r1 замерил разнобой spacing 6/4/-1 и root-margins
# 0/9/8; «spacing=-1» в текущем коде не найден — константы применены только
# к явным вызовам). Вложенные отступы карточек/подстраниц (2/4/6) НЕ тронуты.
GROUP_MARGIN = 9
GROUP_SPACING = 6


def _region_clipboard_text(o) -> str:
    """Текст маршрута контракта для вставки/напоминания (оба имени системы и
    станции — можно скопировать по частям в карту галактики в игре)."""
    return "\n".join([
        "Маршрут: %s (%s) -> %s (%s)" % (o.buy_station_name, o.buy_system_name,
                                         o.sell_station_name, o.sell_system_name),
        "Купить: %s" % o.buy_station_name,
        "В системе: %s" % o.buy_system_name,
        "Продать на станции: %s" % o.sell_station_name,
        "В системе: %s" % o.sell_system_name,
        "Товар: %s | объём: %s т" % (o.commodity_name, getattr(o, "volume_t", "")),
    ])


def _chain_clipboard_text(chain) -> str:
    """Текст лучшей цепочки для буфера обмена (шаги, системы, станции, товары)."""
    lines = ["Сложный маршрут (последовательность продаж):"]
    for leg in chain.legs:
        if leg.commodity_name and leg.buy_price:
            lines.append(
                "%s. %s / %s — купить «%s» %s т (%s CR), продать за %s CR"
                % (leg.step, leg.system_name, leg.station_name,
                   leg.commodity_name, ("%g" % leg.volume_t), leg.buy_price,
                   leg.sell_price))
        else:
            lines.append("%s. Вернуться: %s / %s"
                         % (leg.step, leg.system_name, leg.station_name))
    # N5 (волна C): сводка топлива [ОЦЕНКА]; данных корабля нет — «н/д»
    total_fuel = getattr(chain, "total_fuel_t", None)
    if total_fuel is None:
        lines.append("Топливо всего: н/д (данные корабля недоступны).")
    else:
        lines.append("Топливо всего: %.2f т [ОЦЕНКА] (масса internal-модулей "
                     "не учитывается — расход занижен)." % total_fuel)
    return "\n".join(lines)


def _chain_leg_fuel_text(leg) -> str:
    """N5 (волна C): строка топлива леги для панели деталей (двойной клик).
    Честно: intra-легa — перелёта нет; данные корабля недоступны — «н/д»
    (не ноль); иначе [ОЦЕНКА] с оговоркой о массах (GAPS ED-22(б))."""
    fuel_t = getattr(leg, "fuel_t", None)
    if getattr(leg, "distance_ly", None) is None \
            or getattr(leg, "hops", 0) <= 0:
        return "в системе (внутри одной системы) — перелёта нет"
    if fuel_t is None:
        return "н/д (данные корабля недоступны)"
    return ("%.2f\u00A0т [ОЦЕНКА] — инверсия формулы дальности прыжка "
            "(coriolis); масса без internal-модулей, расход занижен"
            % fuel_t)


def _contraband_mark(contraband) -> str:
    """R2-02 (ревью 05, вердикт §1.6 п.2): короткая пометка контрабанды для
    ячеек/тултипов. 'unknown' — список запрещёнок станции ПРОДАЖИ отсутствует
    (отсутствие списка ≠ разрешение); 'prohibited' — товар в списке;
    'ok'/'' — пустая строка."""
    c = str(contraband or "").strip().lower()
    if c == CONTRABAND_UNKNOWN:
        return "контрабанда неизвестна"
    if c == CONTRABAND_PROHIBITED:
        return "контрабанда"
    return ""


def _contraband_note(contraband) -> str:
    """R2-02: развёрнутая строка-пояснение (тултип/детали леги)."""
    c = str(contraband or "").strip().lower()
    if c == CONTRABAND_UNKNOWN:
        return ("Пометка: контрабанда неизвестна — список запрещёнок станции "
                "продажи отсутствует (отсутствие списка ≠ разрешение).")
    if c == CONTRABAND_PROHIBITED:
        return ("Пометка: товар в списке запрещённых станции продажи "
                "(контрабанда).")
    return ""


def _commodity_cell(name: str, category: str, margin_pct: float,
                    symbol: str = "") -> str:
    """Подпись товара в таблице: русское (английское), если перевод есть в
    проверенном словаре (RU-локаль игрока), иначе английское (категория).
    «[!]» — аномальная маржа >=100 % (этап 08, U5-7: глиф «⚠» заменён на
    текстовый маркер — часть систем рисует его тофу «□»)."""
    mark = "[!] " if is_anomalous_margin(margin_pct) else ""
    hit = i18n.lookup(symbol=symbol, name=name)
    if hit:
        return "%s%s (%s)" % (mark, hit["ru"], hit.get("en") or symbol or name)
    return "%s%s (%s)" % (mark, name, category)


def _commodity_tooltip(name: str, symbol: str, category: str) -> str:
    hit = i18n.lookup(symbol=symbol, name=name)
    cat_ru = i18n.category_ru(category) if category else None
    en = (hit or {}).get("en") or symbol or name
    parts = ["Английское название: %s" % en, "Символ: %s" % (symbol or "—")]
    if category:
        parts.append("Категория: %s%s" % (
            category, " / " + cat_ru if cat_ru else ""))
    return "\n".join(parts)


def _commodity_full_line(name: str, category: str, symbol: str) -> str:
    """Строка товара в «Деталях расчёта»: RU + EN + символ + категория RU/EN."""
    hit = i18n.lookup(symbol=symbol, name=name)
    cat_ru = i18n.category_ru(category) if category else None
    if hit:
        base = "Товар: %s (%s, символ %s)" % (hit["ru"],
                                               hit.get("en") or name, symbol)
    else:
        base = "Товар: %s (символ %s)" % (name, symbol or name)
    if category or cat_ru:
        base += " — категория: %s" % (
            ("%s / %s" % (cat_ru, category)) if cat_ru and category
            else (cat_ru or category))
    return base

log = logging.getLogger("app.ui")

# Подписи модулей синхронизации для UI (ключи — как в data/sync_state.json).
MODULE_LABELS = {
    # U16: имена модулей — человеческие; источник — в тултипе строки
    "ed_commons_ships": "Корабли",
    "coriolis_modules": "Модули",
    "fdevids_csv": "Реестры ID",
    "spansh_economy": "Экономика",
    "system_coords": "Координаты",
    "edsm_region": "Регион «от текущей точки»",
    "fast_economy": "Быстрое обновление цен",
    "eddn_prices": "Цены из EDDN",
    "ed_db": "База данных",
}

# Подписи модулей при старте/завершении синка (ключи — аргумент модуля
# sync()/SyncResult.module, НЕ ключи статусов data/sync_state.json).
SYNC_MODULE_NAMES = {
    "ships": "Корабли",
    "modules": "Модули",
    "economy": "Экономика",
    "coords": "Координаты",
    "all": "Всё",
    # N7 (вечерний batch 2026-12-29): модуль точечной догрузки цен EDDN
    "eddn_prices": "Цены из EDDN",
}


def _sync_module_label(module: str) -> str:
    """Человеческое имя модуля синка: сначала по ключу запуска (SYNC_MODULE_NAMES),
    затем по ключу статуса (MODULE_LABELS), иначе — сырой ключ."""
    return SYNC_MODULE_NAMES.get(module) or MODULE_LABELS.get(module, module)


# Примерные оценки длительности операций (запрос пользователя 28.12.2026:
# «писать примерное время ожидания»). Основы: наблюдавшаяся длительность
# прогонов в logs/app.log и pacing sync-скриптов (≥2 с на запрос, ~2 запроса
# на систему). Оценки — грубые ориентиры, а не обещание.
SYNC_ESTIMATES = {
    "ships": "~1 мин",
    "modules": "~1 мин",
    "economy": "~10 сек",
    "coords": "~10 сек",
    "all": "~2–3 мин",
    # N7: до 25 станций × (1 поиск + до 5 извлечений) × pacing 2 с;
    # внутренний soft-deadline скрипта — 600 с
    "eddn_prices": "~2–6 мин",
}


def _region_sync_estimate(radius: float, only_anchor: bool) -> str:
    """Примерная длительность синка региона по радиусу. Плотность систем
    зависит от направления (пузырь/пустота galactic), поэтому — грубые
    полосы; цена системы ~4 с (2 запроса × pacing 2 с, формула fetch_region)."""
    if only_anchor:
        return "~10 сек"
    if radius <= 2:
        return "~10–20 сек"
    if radius <= 5:
        return "~20–40 сек"
    if radius <= 10:
        return "~1–2 мин"
    if radius <= 20:
        return "~2–4 мин"
    if radius <= 50:
        return "~5–10 мин"
    return "~10–20 мин"


def _radius_spin_enabled(area_mode: str, only_anchor: bool) -> bool:
    """ED-36 (пакет фич 2026-12-29, F4; ревью 09 R9-3/N-3): активность спина
    «Радиус» при галочке «Только система якоря».

    Факты кода: only_anchor=True -> fetch_region_data грузит кэш РОВНО одной
    системы якоря (sync_service.region_cache_path: region_<slug>_anchor.json,
    радиус в ключе кэша не участвует, сфера не запрашивается). Охваты:
      «anchor» (Покупка в системе-якоре) + галочка — сделки только внутри
        системы якоря -> радиус НЕ используется -> спин гасим;
      «system» (В текущей системе) — охват и есть система якоря (галочка на
        выдачу не влияет) -> радиус НЕ используется -> спин гасим;
      «radius» (В радиусе R ly) — радиус задаёт охват (поле «Радиус» в
        подсказке охвата) -> спин активен ВСЕГДА;
      «jumps» (В пределах N прыжков) — системы берутся из кэша радиуса R ly
        (подсказка спина прыжков: «увеличьте поле «Радиус»») -> спин активен.
    Без галочки радиус участвует в ключе кэша во всех охватах — спин активен.
    Раньше спин гасился безусловно (ED-36) — в охватах radius/jumps поле
    охвата оставалось без управления."""
    return (not only_anchor) or (str(area_mode or "anchor")
                                 in ("radius", "jumps"))


MODULE_SOURCES = {
    "ed_commons_ships": "EDCommons",
    "coriolis_modules": "coriolis-data",
    "fdevids_csv": "FDevIDs",
    "spansh_economy": "Spansh",
    "system_coords": "EDSM",
    "edsm_region": "EDSM",
    "fast_economy": "Spansh (loops + /api/station; EDSM-фолбэк)",
    "eddn_prices": "edgalaxydata.space (community-архив EDDN)",
    "ed_db": "локальная БД проекта",
    "ships": "Корабли",
    "modules": "Модули",
    "economy": "Экономика",
    "coords": "Координаты",
    "all": "Всё",
}

# Колонки таблицы результатов (порядок фиксирован; сортировка — по CR/ч, M1).
# «Хопов»/«Ly» — U2: абсолютное усилие поездки (в v1 петли внутри системы).
RESULT_COLUMNS = ("Маршрут", "Товар", "Маржа/т, CR", "Маржа, %", "Объём, т",
                  "Прибыль, CR", "CR/час", "Хопов", "Ly", "Возраст данных")

# Ширины колонок (D2/U1/U14): «Маршрут» — приоритет (Stretch), «Товар» и
# числовые — компактные, «Возраст данных» — сжатая; номера строк убраны
# (vertical header скрыт).
COL_WIDTHS = {0: 275, 1: 140, 2: 95, 3: 80, 4: 70, 5: 105, 6: 100, 7: 80,
              8: 48, 9: 115}

# Единый язык возраста (06B волна 3, пункт 4/N4-1a): тултипы «какое время
# какого источника показывает метка» — текст из age_scale (единый модуль),
# формулировки порогов — как AGE_LABELS/trade_engine (6 ч / 24 ч).
AGE_TIP_MARKET = age_scale.age_tooltip(age_scale.SOURCE_MARKET_PRICE)
AGE_TIP_DOWNLOAD = age_scale.age_tooltip(age_scale.SOURCE_DOWNLOAD)
AGE_TIP_REGION = age_scale.age_tooltip(age_scale.SOURCE_REGION_SYNC)
AGE_TIP_FAST = age_scale.age_tooltip(age_scale.SOURCE_FAST_TTL)
# Вердикт 05 §3.2 п.2: строки из локальной базы (ed.db) — время снимка Spansh.
AGE_TIP_DUMP = age_scale.age_tooltip(age_scale.SOURCE_DUMP_DATE)
AGE_THRESHOLD_NOTE = ("Пороги: свежий <6 ч, возможно устарело 6–24 ч, "
                      "устарело >24 ч.")
# Вердикт 03 §8.3 Б (дословно, простым русским — без внутренних кодов):
# честная метка неподтверждённого времени обновления рынка станции.
AGE_UNKNOWN_TIP = (
    "Возраст неизвестен: цена взята из свежего снимка данных, но источник не "
    "подтвердил, когда рынок этой станции обновлялся в последний раз (метка "
    "времени рынка у станции старая или недостоверная). Сама цена может быть "
    "актуальной — проверьте её в игре.")

# ---------------------------------------------------------------------------
# Тексты вердикта 05 (§4 «Быстро обновить цены», §5 «Собрать диагностику…»,
# §4.3 offline-политика) — дословно; явные переносы <br> по стандарту тултипов
# (≤~90 симв./строка), без внутренних кодов.
# ---------------------------------------------------------------------------
# Единый offline-тултип явных сетевых кнопок (вердикт 05 §4.3 п.3).
OFFLINE_NETWORK_TIP = (
    "Режим «Только сохранённые данные (без сети)»: действие недоступно.<br>"
    "Переключите режим экономики в «Настройки» → «Поиск маршрутов "
    "(режим экономики)».")
# Гейт sync_region() в offline (вердикт 05 §4.3 п.1) — тихий честный статус
# + баллун трея, без модалок.
OFFLINE_SYNC_REGION_TEXT = (
    "Режим «Только сохранённые данные (без сети)»: синхронизация региона "
    "недоступна — переключите режим экономики в «Настройки» → «Поиск "
    "маршрутов (режим экономики)».")
# Взаимная блокировка сетевых задач (вердикт 05 §4.2).
NETWORK_BUSY_TEXT = (
    "Дождитесь завершения текущей синхронизации или поиска — одновременно "
    "выполняется только одна сетевая задача.")
FAST_BUSY_TEXT = "Дождитесь завершения быстрого обновления цен…"
# Тултип кнопки «Быстро обновить цены (у якоря)» (вердикт 05 §4.2 дословно;
# явные переносы <br> — строки ≤~90 симв. по стандарту тултипов GOAL.md §4а).
FAST_MANUAL_TIP = (
    "Обновить цены лучших станций вокруг системы-якоря прямо сейчас<br>"
    "(онлайн-запрос к сервисам Spansh, обычно ~30–60 секунд).<br>"
    "Данные подгружаются также автоматически при поиске в режиме<br>"
    "«Быстрый: поиск + онлайн-обновление лучших предложений»; повторная "
    "проверка —<br>"
    "не чаще заданного интервала.<br>"
    "В режиме «Только сохранённые данные (без сети)» кнопка недоступна.")
# Тултип кнопки «Собрать диагностику…» (вердикт 05 §5 п.4 дословно;
# явные переносы <br> — строки ≤~90 симв./строка).
DIAGNOSTICS_TIP = (
    "Собрать диагностический архив для разбора сбоев: последние строки "
    "логов,<br>"
    "файл статусов синхронизации, текущие настройки и короткая сводка о "
    "версии и состоянии базы.<br>"
    "Архив сохраняется только в выбранную папку — сам он никуда не "
    "отправляется;<br>"
    "при обращении в поддержку перешлите этот файл.<br>"
    "Подробнее — вкладка «Помощь».")
# Пояснение в «Детали» строки fast_economy при «нет данных» (вердикт 05
# §4.1 дословно): чекбокса выбора у строки нет — объясняем, чем её заполнить.
FAST_ECONOMY_DETAIL_HINT = (
    "Заполняется автоматически: найдите маршруты в режиме «Быстрый: поиск + "
    "онлайн-обновление лучших предложений» — цены лучших станций у якоря "
    "обновятся онлайн. Между проверками действует интервал «Повторная "
    "онлайн-проверка не раньше» (Настройки → Поиск маршрутов). Обновить "
    "можно и кнопкой «Быстро обновить цены (у якоря)» выше.")
# Полное имя быстрого режима экономики (вердикт 05 §4.1: сокращение
# «режим «Быстрый»» в пользовательских строках заменено на дословное имя).
FAST_MODE_FULL_NAME = "Быстрый: поиск + онлайн-обновление лучших предложений"


def _diag_default_zip_name() -> str:
    """Имя диагностического zip по умолчанию (вердикт 05 §5 п.3):
    'ed-diagnostics-<YYYYMMDD-HHMM>-v<APP_VERSION>.zip' (ЛОКАЛЬНОЕ время);
    символы только [A-Za-z0-9._-]. Локальный хелпер — на случай, когда
    модуль диагностики ещё не собран в дерево (тогда имя берётся из
    diagnostics.default_zip_name())."""
    return "ed-diagnostics-%s-v%s.zip" % (
        datetime.now().strftime("%Y%m%d-%H%M"), APP_VERSION)

# Трекер активного маршрута (вердикт 03 §4.4, тултип пункта контекстного
# меню дословно S4-r1 §3.4): без внутренних кодов.
# N-13 (вердикт 08 §7.2): хвост «Подробнее» у сложного контрола (трекер).
TRACKER_MENU_TIP = (
    "Вести этот маршрут по журналу игры: программа будет отмечать фактически "
    "совершённые покупки и продажи и считать шаги маршрута. Чтение журнала — "
    "без сети. Журнал игры для этого должен вестись и быть доступен. "
    "Подробнее — вкладка «Помощь».")

# Тултипы кнопки переноса профиля (вердикт 03 §6.6 дословно; опечатка
# проекта «сама программа» в тултипе экспорта приведена к «Сама программа»
# по примечанию вердикта §6.6 — смысл не меняется).
PROFILE_EXPORT_TIP = (
    "Сохраняет настройки, сохранённые поиски и региональный кэш в выбранные "
    "вами папку или архив — резервная копия для переноса на другой компьютер. "
    "Сама программа и базовая база данных в архив не входят; в сеть ничего "
    "не отправляется.")
PROFILE_IMPORT_TIP = (
    "Заменяет настройки и кэш этого компьютера пакетом переноса с другого "
    "компьютера. Перед заменой программа проверяет пакет и создаёт резервную "
    "копию текущего профиля. Реестр автозапуска Windows не меняется. Не "
    "импортируйте во время идущей синхронизации — дождитесь её окончания.")
PROFILE_IMPORT_TIP_BUSY = (
    "Сейчас идёт синхронизация — дождитесь её окончания и повторите импорт.")

# Тултипы заголовков колонок (U11/U2/U3).
HEADER_HINTS = {
    2: "Маржа на 1 т: цена продажи минус цена покупки",
    3: "Маржа в процентах: спред к цене покупки",
    # UXP-4 (вердикт 08 §4 п.7, якорь-твин ячейки :_populate_results):
    # внутренний код «v1:» заменён явным режимом поиска (та же формулировка).
    7: "В режиме «В текущей системе» — только петли внутри одной системы "
       "(0 переходов).",
    8: "Дистанция между системами в световых годах; «—» — маршрут внутри одной системы",
    # N4-1a (06B): колонка «Возраст данных» — единый язык возраста;
    # вердикт 05 §3.2 п.3: v1-таблица читает ed.db — время снимка Spansh
    9: "%s %s" % (AGE_TIP_DUMP, AGE_THRESHOLD_NOTE),
}

# Ключи сортировки по колонкам таблицы (None — спец-кейс колонки «Ly»).
SORT_COLUMNS = ("buy_station_name", "commodity_name", "unit_margin_cr",
                "margin_pct", "volume_t", "profit_cr", "cr_per_h", "hops",
                None, "data_age_h")

# Колонки таблицы межзвёздного поиска v2 «От текущей точки» (interstellar-
# spec §4). «Купил по/Продал по» — цены станций из кэша региона (в
# InterstellarOffer их нет — воркер обогащает строку _price_index по кэшу).
REGION_COLUMNS = ("Система", "Станция", "Товар", "Купил по, CR",
                  "Продал по, CR", "Маржа, %", "Объём, т", "Прибыль, CR",
                  "Хопов", "Дистанция, ly", "Время, мин", "CR/час",
                  "Возраст данных", "Покупка: система/станция")

# Ширины пересчитаны под F-TR-1 (волна 1, 06B): добавлена колонка покупки
# (индекс 13 — СУЩЕСТВУЮЩИЕ индексы 0–12 не сдвинуты), ширины 0–12 урезаны так,
# чтобы колонка «Возраст данных» (12) полностью помещалась в окно 1100 px без
# горизонтального скролла (сумма 0–12 = 1079 px), а вся таблица (1254 px) —
# в окно 1366 px. Колонки интерактивные: пользователь может двигать границы.
# Этап 08 (T10/U1-2): колонка 9 «Дистанция, ly» 64→84 — заголовок после
# переименования с «Distance, ly» не элидируется.
REGION_COL_WIDTHS = {0: 104, 1: 112, 2: 108, 3: 82, 4: 82, 5: 70, 6: 58,
                     7: 85, 8: 50, 9: 84, 10: 64, 11: 85, 12: 115, 13: 175}

REGION_HEADER_HINTS = {
    4: "Цена продажи за 1 т на станции продажи (CR); в узкой колонке полное "
       "значение — в тултипе ячейки",
    5: "Маржа в процентах: (цена продажи − цена покупки) / цена покупки × 100 %",
    8: "Число прыжков: в режиме «Покупка в системе-якоре» — от якоря; в режиме "
       "охвата области — на плече покупка → продажа (дистанция / дальность прыжка)",
    9: "Дистанция в световых годах (в режиме охвата области — плечо A→B)",
    10: "Расчётное время перелёта и посадки на станции [ОЦЕНКА], минуты "
        "(модель времени — «Настройки»)",
    12: "Возраст данных рынка: свежий <6 ч, возможно устарело 6–24 ч, "
        "устарело >24 ч. %s" % AGE_TIP_MARKET,
    13: "F-TR-1: где покупается товар — система и станция покупки. Колонки "
        "«Система»/«Станция» — точка ПРОДАЖИ; строки с одинаковой продажей "
        "различаются станцией покупки.",
}

# Колонки таблицы лег «Сложных маршрутов» (complex-routes-spec §3.4).
# N1-4 (06B волна 3): колонка «Минерал» добавлена В КОНЕЦ (индекс 10) —
# существующие индексы 0–9 не сдвинуты (тесты и сортировка не затрагиваются).
MINING_COLUMNS = ("Система", "Планета / кольцо", "От точки, ly", "Запасы",
                  "Хотспотов", "Сбыт, CR/т", "Рынок сбыта",
                  "Цикл, мин", "CR/ч [ОЦЕНКА]", "Дата сканов / цен",
                  "Минерал")
MINING_HEADER_HINTS = {
    2: "Расстояние кольца от выбранной точки отсчёта, световых лет",
    4: "Число хотспотов выбранного минерала в кольце (по базе сканов Spansh)",
    5: "Цена скупки минерала на выбранном рынке сбыта, CR/т (из локальной базы данных)",
    8: "Доходность цикла добычи и продажи, CR/час — модель [ОЦЕНКА]",
    # N4-10 (06B волна 3): две подстроки — скан кольца и цена рынка сбыта,
    # единый язык возраста (age_scale): у источника СКАН — время скачивания,
    # у ЦЕНЫ — время снимка данных Spansh (вердикт 05 §3.2 п.5: цена из ed.db)
    9: ("Скан кольца: %s Цена рынка сбыта: %s"
        % (AGE_TIP_DOWNLOAD, AGE_TIP_DUMP)),
    # N1-4 (06B волна 3): assumed-имя минерала в режиме «Любой минерал»
    10: ("Минерал, под который посчитан сбыт. В режиме «Любой минерал» — "
         "имя выбрано автоматически: лучший CR/ч из сигналов этого кольца."),
}
# Ширины подобраны так, чтобы главный столбец CR/ч (индекс 8) попадал в видимую
# область окна ~1100 px БЕЗ горизонтальной прокрутки (сумма 0..7 = 885 px).
# N4-10/N1-4 (волна 3): «Дата сканов / цен» 140->150 (две подстроки читаемы
# или эллипсис+тултип), «Минерал» — 130; сумма всех = 1280 px (окно 1366).
# Этап 08 (U1-1, консенсус §3): колонка 0 «Система» 100→140 — имена систем
# «Col 285 Sector …» не элидируются без тултипа.
MINING_COL_WIDTHS = {0: 140, 1: 175, 2: 80, 3: 80, 4: 85, 5: 100, 6: 190,
                     7: 75, 8: 115, 9: 150, 10: 130}
# Названия минералов хотспотов — проверены в живых ответах сигналов Spansh
# 2026-12-27 (остальные можно ввести вручную: список редактируемый)
MINING_MINERALS = (
    # Этап 08 (T8/U3-8): аббревиатура минерала — LTD (как в справке :9461);
    # «ЛТА» не устоявшаяся транслитерация
    ("Low Temperature Diamonds (LTD)", "Low Temperature Diamonds"),
    ("Void Opal (войд опалы)", "Void Opal"),
    ("Painite (пейнит)", "Painite"),
    ("Platinum (платина)", "Platinum"),
    ("Alexandrite (александрит)", "Alexandrite"),
    ("Monazite (монацит)", "Monazite"),
    ("Tritium (тритий)", "Tritium"),
)

# N4-2 (волна 3): колонка «Возраст» лега добавлена В КОНЕЦ (индекс 10) —
# существующие индексы 0–9 не сдвинуты (тесты и сортировка не затрагиваются).
# N5 (вечерний batch 2026-12-29, волна C): «Топливо, т» — ТАКЖЕ в конец
# (индекс 11); индексы 0–10 не сдвинуты (тесты и сортировка не затрагиваются).
CHAIN_COLUMNS = ("Шаг", "Система", "Станция", "Товар", "Купил по",
                 "Продал по", "Объём, т", "Прибыль за лег", "Перелёт",
                 "Время, мин", "Возраст", "Топливо, т")

# Этап 08 (U1-3): колонка 0 «Шаг» 60→80 — подпись «⟲ 2 (возврат)» не
# элидируется (сумма с горизонтальным скроллом не сравнивается: скролл есть).
CHAIN_COL_WIDTHS = {0: 80, 1: 150, 2: 160, 3: 150, 4: 100, 5: 100, 6: 80,
                    7: 110, 8: 140, 9: 90, 10: 130, 11: 90}

# N5 (волна C): тултип колонки «Топливо, т» (стандарт этапа 08: строки ≤85
# симв., тело ≤450). Честные оговорки: формула ИНВЕРТИРОВАНА из кода игры
# (дальность coriolis), массы internal-модулей не маппятся (GAPS ED-22(б)) —
# расход занижен; «н/д» — данных корабля нет (не ноль).
CHAIN_FUEL_TIP = (
    "[ОЦЕНКА]: топливо лега — инверсия формулы дальности прыжка "
    "(данные coriolis): fuelmul*(r*масса/optmass)^fuelpower, "
    "r = дистанция/хопы.\n"
    "Масса корабля — оценка: internal-модули не учитываются, "
    "расход занижен.\n"
    "Суперкруз и полёт внутри системы топливо не моделируют.\n"
    "«н/д» — данные корабля недоступны; «—» — лега внутри системы.")

# Статусы синхронизации — человеческий вид (U10); внутренние значения
# (ok/partial/error) остаются в коде и логах. Цвета — theme-aware
# _sync_status_color() (этап 08, U2-1: был инлайн #2e7d32/#b07d00/#b00020
# без учёта темы, dark-контраст 2.10-4.23).
# N7: «empty»/«skipped» порождает только модуль eddn_prices (покрытие архива /
# offline-гейт) — для него статус честный, но НЕ ошибка.
SYNC_STATUS_LABELS = {"ok": "готово", "partial": "частично", "error": "ошибка",
                      "empty": "нет данных", "skipped": "пропущено"}


def sync_status_label(status: str) -> str:
    """'ok' -> 'готово' и т.д.; неизвестный статус — как есть."""
    return SYNC_STATUS_LABELS.get(status, status)


def plural(n: int, one: str, few: str, many: str) -> str:
    """Склонение счётных имён: '1 корабль', '2 корабля', '5 кораблей'."""
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return "%d %s" % (n, one)
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "%d %s" % (n, few)
    return "%d %s" % (n, many)


def stations_prep_phrase(n: int) -> str:
    """«на N станциЯ/ей» — ПРЕДЛОЖНЫЙ падеж после предлога «на» (этап 08,
    T2/U3-2): 1 → «1 станции», 2-4 и 5+ → «N станциях». Именительный
    plural() после «на» был грамматической ошибкой («на 161 станция»)."""
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return "%d станции" % n
    return "%d станциях" % n


def _fmt_cr(value) -> str:
    """CR с разделителями пробелов: 1234567 -> '1 234 567'."""
    try:
        return "{:,}".format(int(round(float(value)))).replace(",", " ")
    except (TypeError, ValueError):
        return str(value)


def _set_left_headers(table: QTableWidget, labels, hints: dict | None = None):
    """Заголовки колонок — по левому краю (D5/U13); тултипы — на заголовках
    (этап 08, UXP-7 контур 2: нормализация через set_item_tooltip)."""
    for col, text in enumerate(labels):
        item = QTableWidgetItem(text)
        item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        if hints and col in hints:
            set_item_tooltip(item, hints[col])
        table.setHorizontalHeaderItem(col, item)


def _sort_key(col: int):
    """Ключ сортировки колонки таблицы результатов (U14)."""
    attr = SORT_COLUMNS[col]
    if attr is None:  # «Ly»: None (нет данных) — в конец списка
        return lambda o: (o.distance_ly is None,
                          o.distance_ly if o.distance_ly is not None else 0.0)
    return lambda o: getattr(o, attr)


# Цвета возрастной маркировки (M2): fresh <6 ч, aged 6–24 ч, stale >24 ч,
# unknown — битый market_update_time станции. Зелёный — ТОЛЬКО за статусами
# свежести/успеха. Палитра theme-aware (R73-2, ревью 07): WCAG-контраст >= 4.5
# к фону Window/Base ОБОИХ тем (светлая — темнее/насыщеннее, тёмная — светлее);
# разрешение по текущей теме при каждом обращении (AGE_COLORS["fresh"]/.get —
# как раньше, вызовы и тесты не меняются).
_AGE_COLORS_LIGHT = {
    "fresh": "#1b5e20",
    "aged": "#7a5200",
    "stale": "#b00020",
    "unknown": "#4b5560",
}
_AGE_COLORS_DARK = {
    "fresh": "#4caf50",
    "aged": "#d9a400",
    "stale": "#f28b82",
    "unknown": "#9aa7b1",
}


class _AgeColors(dict):
    """Палитра возрастной маркировки с разрешением по ТЕКУЩЕЙ теме (_is_dark_ui)."""

    def _table(self):
        return _AGE_COLORS_DARK if _is_dark_ui() else _AGE_COLORS_LIGHT

    def __getitem__(self, key):
        return self._table()[key]

    def get(self, key, default=None):
        return self._table().get(key, default)


AGE_COLORS = _AgeColors()

# Янтарная ТЕКСТОВАЯ метка-подсказка (N4-2 chain_stale_label, F-MI-3
# region_note_label): R73-1 — раньше hardcoded #d9b36c давал контраст 1.72:1
# в светлой теме. Светлая тема — fg warn-пары _cell_contrast_colors("warn")
# (#4d3800), тёмная — прежний #d9b36c (контраст 8.43:1 по замеру ревью);
# оба >= 4.5. Парная цена темы оставлена в CSS-комментарии для визуальной
# сверки тем и субстринг-гейта теста янтарной строки.
def _amber_note_style() -> str:
    dark = _is_dark_ui()
    col = "#d9b36c" if dark else "#4d3800"
    other = "#4d3800" if dark else "#d9b36c"
    return "color: %s; /* другая тема: %s */" % (col, other)


# Этап 08 (консенсус §1, UX2/арбитраж 8): ЕДИНАЯ ролевая палитра поверх
# существующих хелперов (_cell_contrast_colors/_muted_style/_accent_style/
# AGE_COLORS). AGE_COLORS API и значения accent НЕ меняются (тесты R73-2/
# test_ui_equipment хардкодят «#9cc5ff»). Cell-пары — прежние значения из
# _cell_contrast_colors (контраст 8.19-10.94, не пересчитывались).
def _role_colors(role: str, dark: bool | None = None) -> tuple:
    """(fg, cell_bg, cell_fg) для роли success/warn/error/accent/muted/unknown;
    разрешение темы по _is_dark_ui(), если dark=None. fg всех ролей >= 4.5
    на Window И Base обеих тем (прогон _scratch/night28_ux2_contrast.py)."""
    if dark is None:
        dark = _is_dark_ui()
    fg_map = {
        "success": ("#4caf50", "#1b5e20"),
        "warn": ("#d9a400", "#7a5200"),
        "error": ("#f28b82", "#b00020"),
        "accent": ("#9cc5ff", "#1d4ed8"),
        "muted": ("#b9c2cc", "#4b5560"),
        "unknown": ("#9aa7b1", "#4b5560"),
    }
    fg_dark, fg_light = fg_map[role]
    cell_map = {
        "success": (("#1f4d2e", "#c8f7d2"), ("#dff3e4", "#123d22")),
        "warn": (("#4d3d16", "#ffe8a3"), ("#fff3cd", "#4d3800")),
        "error": (("#5c2428", "#ffe3e6"), ("#fde2e2", "#5c1418")),
    }
    cell_dark, cell_light = cell_map.get(role, ((fg_dark, fg_dark),
                                                (fg_light, fg_light)))
    fg = fg_dark if dark else fg_light
    cb, cf = cell_dark if dark else cell_light
    return fg, cb, cf


def _sync_status_color(status: str) -> str:
    """Цвет статуса синхронизации (этап 08, U2-1/U2-10): роли success/warn/
    error из _role_colors; неизвестный статус — muted (был #607080, 3.02 dark)."""
    role = {"ok": "success", "partial": "warn", "error": "error"}.get(status)
    if role is None:
        return _role_colors("muted")[0]
    return _role_colors(role)[0]


# R72-1: кап числа файлов журнала для синхронного разбора «Истории рейсов»
# в UI-потоке (самые свежие по mtime); при M > N — честная пометка в диалоге.
TRIP_HISTORY_MAX_FILES = 20
AGE_LABELS = {
    "fresh": "свежие",
    "aged": "возможно устарело",
    "stale": "устарело",
    "unknown": "возраст неизвестен",
}


def fmt_hours(h: float | None) -> str:
    """'15,3 ч назад' / '<1 ч назад'; None -> '—'."""
    if h is None:
        return "—"
    if h < 1.0:
        return "<1 ч назад"
    if h < 48.0:
        return "%.1f ч назад" % h
    return "%.1f дн назад" % (h / 24.0)


def age_flag_label(age_h: float, flag: str) -> str:
    """Подпись возраста для ячейки таблицы: '<flag>, N ч'."""
    label = AGE_LABELS.get(flag, flag)
    if flag == "unknown":
        return label
    return "%s, %.1f ч" % (label, age_h)


def _chain_flag_from_legs(legs) -> str | None:
    """Вердикт 05 §3.2 п.8: флаг ярлыка «Возраст цепочки» берётся ИЗ ФЛАГОВ
    ЛЕГ (леги несут полный _age_flag движка), а не пересчитывается
    inline-порогами; при ties по age — худший флаг по порядку тяжести
    stale > unknown > aged > fresh (unknown тяжелее aged: свежесть нельзя
    подтвердить). Пустой список лег -> None (вызывающий код считает флаг
    по порогам возраста цепочки)."""
    legs = list(legs or [])
    if not legs:
        return None
    severity = {"fresh": 0, "aged": 1, "unknown": 2, "stale": 3}
    ages = [float(getattr(l, "data_age_h", 0.0) or 0.0) for l in legs]
    max_age = max(ages)
    flag = "fresh"
    for leg, leg_age in zip(legs, ages):
        if leg_age < max_age - 1e-6:
            continue
        leg_flag = str(getattr(leg, "age_flag", "") or "")
        if leg_flag not in severity:
            leg_flag = "unknown"
        if severity[leg_flag] > severity[flag]:
            flag = leg_flag
    return flag


def economy_age_level(age_h: float | None) -> str | None:
    """Уровень баннера возраста канон-экономики (спека interstellar §6.4,
    night-18): None — возраст неизвестен; 'fresh' (< 6 ч) — баннер не
    показывается; 'marker' (6–24 ч) — заметный маркер в статус-баре;
    'warning' (> 24 ч) — явное предупреждение + кнопка синка. Пороги —
    FRESH_LIMIT_H/STALE_LIMIT_H trade_engine (единый источник)."""
    if age_h is None:
        return None
    if age_h < FRESH_LIMIT_H:
        return "fresh"
    if age_h <= STALE_LIMIT_H:
        return "marker"
    return "warning"


def _parse_iso(ts: str | None) -> datetime | None:
    """ISO-метка -> aware datetime; naive-метка (без Z) считается UTC (CR-10) —
    иначе вычитание aware-now − naive бросает TypeError (третьё/tray/status)."""
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


# fmt_data_date — канон перенесён в app/age_scale.py (план 06 N-4);
# имя ре-экспортировано импортом вверху модуля (from app.age_scale import).


def _hops_text(o) -> str:
    """Ячейка «Хопов» (U2): intra-system -> '0 (в системе)'; если дистанция
    известна — число переходов."""
    if o.distance_ly is None:
        return "0 (в системе)"
    return str(o.hops)


def _region_sort_key(col: int):
    """Ключ сортировки колонки таблицы v2 (строка — _RegionRow)."""
    return (
        lambda r: r.offer.sell_system_name.lower(),      # 0 Система
        lambda r: r.offer.sell_station_name.lower(),     # 1 Станция
        lambda r: r.offer.commodity_name.lower(),        # 2 Товар
        lambda r: r.buy_price,                           # 3 Купил по
        lambda r: r.sell_price,                          # 4 Продал по
        lambda r: r.offer.margin_pct,                    # 5 Маржа, %
        lambda r: r.offer.volume_t,                      # 6 Объём
        lambda r: r.offer.profit_cr,                     # 7 Прибыль
        lambda r: r.offer.hops,                          # 8 Хопов
        lambda r: r.offer.distance_ly,                   # 9 Distance, ly
        lambda r: r.offer.time_min,                      # 10 Время, мин
        lambda r: r.offer.cr_per_h,                      # 11 CR/час
        lambda r: r.offer.data_age_h,                    # 12 Возраст
        lambda r: ("%s %s" % (r.offer.buy_system_name,
                              r.offer.buy_station_name)).lower(),  # 13 Покупка
    )[col]


# Этап 08 (консенсус §2, U5-4/U2-5): единые QSS-хелперы текстовых блоков
# диалогов. Палитра — существующие hex «терминальных» блоков (#2b2e33/
# #e8e8e8/#565c63), новых hex не введено. Тёмный стиль оставляем в ОБЕИХ
# темах осознанно (U2-13 отложен в «Предложения» этапа 08); явный color
# устраняет провал 1.45:1 в светлой теме (_open_details без color).
_DIALOG_TEXT_QSS = ("QTextEdit#%s { background-color: #2b2e33; color: #e8e8e8; "
                    "border: 1px solid #565c63; }")
_DIALOG_CLOSE_QSS = ("QPushButton { border: 1px solid #565c63; padding: 4px 18px; }"
                     " QPushButton:focus { border: 1px solid #4caf50; }")


def _styled_text_edit(parent, object_name: str) -> QTextEdit:
    """QTextEdit «код-терминал» с objectName и единым stylesheet
    (заменяет три копии QSS-блоков :572/:4485/:11607)."""
    edit = QTextEdit(parent)
    edit.setObjectName(object_name)
    edit.setStyleSheet(_DIALOG_TEXT_QSS % object_name)
    return edit


def _dialog_close_btn(parent) -> QPushButton:
    """Кнопка «Закрыть» диалога с единым stylesheet (две копии :585/:4501).
    Тултип по умолчанию — UX-29 N4 (UX-1 §2): v1-модалка деталей переопределяет
    его своим текстом, остальные диалоги получают базовый."""
    btn = QPushButton("Закрыть")
    btn.setObjectName("dialogCloseBtn")
    btn.setStyleSheet(_DIALOG_CLOSE_QSS)
    btn.setToolTip("Закрыть это окно.")
    return btn


def _flash_copy_feedback(btn: "QPushButton", interval_ms: int = 2500) -> None:
    """UX-29 N4 (UX-2 Р-2.1): обратная связь копирования В ОКНЕ — кнопка на
    2.5 с показывает «Скопировано ✓». Без трея region_tray_message остаётся
    без получателя (main.py: tray=None) и копирование проходило молча.

    QA-1B (edge, вечерний batch 2026-12-29): повторное нажатие В ПРЕДЕЛАХ
    таймера больше не перезаписывает исходный текст (раньше второй клик
    в пределах 2.5 с сохранял «Скопировано ✓» как «старый» текст — кнопка
    оставалась в ней навсегда). Исходный текст запоминается один раз,
    таймер перезапускается (счёт 2.5 с — от последнего нажатия)."""
    if getattr(btn, "_copy_feedback_old", None) is None:
        btn._copy_feedback_old = btn.text()
    btn.setText("Скопировано ✓")
    timer = getattr(btn, "_copy_feedback_timer", None)
    if timer is not None:
        timer.stop()
    timer = QTimer(btn)
    timer.setSingleShot(True)

    def _restore():
        btn.setText(btn._copy_feedback_old)
        btn._copy_feedback_old = None

    timer.timeout.connect(_restore)
    timer.start(interval_ms)
    btn._copy_feedback_timer = timer


_MARKET_STORE_MOD = None


def _load_market_store():
    """Фича F9 (пакет 2026-12-29): ленивый импорт tools/sync/market_store.py
    (образец app/market_import._load_tools_store — каталог tools/sync в
    sys.path; модуль stdlib-only)."""
    global _MARKET_STORE_MOD
    if _MARKET_STORE_MOD is None:
        import sys as _sys
        sys_dir = str(project_root() / "tools" / "sync")
        if sys_dir not in _sys.path:
            _sys.path.insert(0, sys_dir)
        import market_store
        _MARKET_STORE_MOD = market_store
    return _MARKET_STORE_MOD


def _show_text_dialog(parent, title: str, text: str, copy_route: bool = False,
                      extra_widget=None):
    """Модальный просмотрщик текста (образец _open_details: моноширинный
    шрифт, высота по содержимому с учётом переносов, кнопка «Закрыть»).

    copy_route=True (F2, пакет фич 2026-12-29): слева от «Закрыть» — кнопка
    «Копировать маршрут», копирующая ВЕСЬ текст диалога в буфер обмена
    (панель деталей маршрута: покупка→продажа, товар, объёмы, расстояния,
    остатки рынков). Обратная связь — через _copy_route_text окна (баллун
    трея), если у родителя есть этот метод; иначе — только буфер.

    extra_widget (фича F9, пакет 2026-12-29): необязательный виджет под
    текстом — сейчас это мини-график «История цен товара» из деталей
    контракта v2."""
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    layout = QVBoxLayout(dlg)
    text_edit = _styled_text_edit(dlg, "dialogTextView")
    text_edit.setReadOnly(True)
    text_edit.setFont(QFont("Consolas"))
    text_edit.setPlainText(text)
    text_edit.setMinimumWidth(640)
    text_edit.document().setDocumentMargin(6)
    fm = text_edit.fontMetrics()
    per_line = max(20, int(620 / max(1, fm.averageCharWidth())))
    n_visual = 0
    for ln in text.split("\n"):
        n_visual += max(1, -(-len(ln) // per_line))
    text_edit.setFixedHeight(n_visual * fm.height() + 20)
    layout.addWidget(text_edit)
    if extra_widget is not None:
        layout.addWidget(extra_widget)
    close_btn = _dialog_close_btn(dlg)
    close_btn.clicked.connect(dlg.accept)
    if copy_route:
        copy_btn = QPushButton("Копировать маршрут")
        set_widget_tooltip(
            copy_btn,
            "Скопировать в буфер обмена текст маршрута:\n"
            "покупка и продажа, товар, объём, расстояния и остатки рынков.")

        def _do_copy():
            fn = getattr(parent, "_copy_route_text", None)
            if callable(fn):
                fn(text, "Маршрут скопирован в буфер обмена.")
            else:
                QGuiApplication.clipboard().setText(text)
            _flash_copy_feedback(copy_btn)

        copy_btn.clicked.connect(_do_copy)
        bar = QHBoxLayout()
        bar.addStretch(1)
        bar.addWidget(copy_btn)
        bar.addWidget(close_btn)
        layout.addLayout(bar)
    else:
        layout.addWidget(close_btn, 0, Qt.AlignRight)
    dlg.adjustSize()
    dlg.exec()


def _unknown_pad_station_names(stations, rows) -> list[str]:
    """Станции с неизвестными палами (все pads_* None), у которых есть строки рынка."""
    used = {r.station_id for r in rows}
    return [st.station_name for st in stations
            if st.station_id in used
            and st.pads_large is None and st.pads_medium is None
            and st.pads_small is None]


def _compute_region_offers(cache: dict, cfg: TradeConfig,
                           area_mode: str = "anchor", only_anchor: bool = False,
                           area_jumps: int = 3, on_warning=None):
    """Единый расчёт v2 с возвратом (offers, intra_hidden).

    area_mode != 'anchor' -> find_area_offers, intra_hidden = 0.
    area_mode == 'anchor' -> find_interstellar_offers(include_intra=only_anchor);
    при only_anchor=False дополнительно считает вариант include_intra=True,
    чтобы сообщить игроку точное число скрытых внутрисистемных маршрутов якоря.
    """
    if area_mode != "anchor":
        return find_area_offers(
            cache, cfg, area_mode=area_mode, area_jumps=area_jumps,
            on_warning=on_warning), 0
    offers = find_interstellar_offers(
        cache, cfg, on_warning=on_warning, include_intra=bool(only_anchor))
    intra_hidden = 0
    if not only_anchor:
        try:
            all_intra = find_interstellar_offers(cache, cfg, include_intra=True)
            intra_hidden = max(0, len(all_intra) - len(offers))
        except Exception:  # noqa: BLE001 — оценка скрытых пар не критична
            intra_hidden = 0
    return offers, intra_hidden


def _anchor_home_station_name(cache: dict, home_station_id) -> str | None:
    """Имя станции якоря по id, если cfg.home_station_id сузил закупку в anchor-режиме."""
    if home_station_id is None or not isinstance(cache, dict):
        return None
    anchor_name = (cache.get("anchor") or {}).get("name")
    for sysrec in cache.get("systems") or []:
        if not isinstance(sysrec, dict) or sysrec.get("name") != anchor_name:
            continue
        for st in sysrec.get("stations") or []:
            if isinstance(st, dict) and st.get("id") == home_station_id:
                return str(st.get("name") or "") or None
    return None


def _region_scope_notes(anchor: str, area_mode: str, only_anchor: bool,
                        radius: float, area_jumps: int, intra_hidden: int = 0,
                        home_station_name: str | None = None) -> list[str]:
    """Пояснения к реальному охвату выдачи (отдельная строка search_notes_label)."""
    notes: list[str] = []
    if area_mode == "anchor":
        if only_anchor:
            notes.append(
                "Охват: сделки между разными станциями системы-якоря «%s» "
                "(без прыжков); время — модель петли [ОЦЕНКА]." % anchor)
        else:
            notes.append(
                "Охват «Покупка в системе-якоре»: продажа ищется ТОЛЬКО в "
                "соседних системах, внутри самого «%s» сделки сейчас не "
                "показываются." % anchor)
            if intra_hidden > 0:
                notes.append(
                    "Скрыто этим охватом внутрисистемных маршрутов: %d. "
                    "Включите «Только система якоря» (продажа внутри якоря) или "
                    "выберите «В текущей системе (любые станции, не от якоря)»."
                    % intra_hidden)
        if home_station_name:
            # Вердикт 03 §8.2 Г: при точке закупки «любая станция охвата»
            # молчаливого сужения НЕТ — строка честная (информационная),
            # без утверждения об ограничении выдачи.
            notes.append(
                "Ваша станция из настроек — «%s»: точка закупки «любая "
                "станция охвата», сужения нет — расчёт по всем допущенным "
                "станциям охвата." % home_station_name)
    else:
        am_titles = {
            "system": "в текущей системе «%s» (любые станции)" % anchor,
            "radius": "в радиусе %g ly от «%s» (любые станции области)" % (radius, anchor),
            "jumps": "в пределах %d прыжков от «%s» (внутри загруженного радиуса %g ly)"
                     % (area_jumps, anchor, radius),
        }
        notes.append(
            "Показаны сделки «купить в A → продать в B» %s — не привязаны к "
            "товарам якоря и не возвращаются в него; время — односторонний "
            "рейс без обратного плеча [ОЦЕНКА]. Станция покупки — в последней "
            "колонке «Покупка: система/станция»."
            % am_titles.get(area_mode, ""))
    return notes


# ------------------------------------------------- д3 (вердикт 03 §8): хелперы

def _cache_only_anchor_systems(cache, anchor: str) -> bool:
    """В кэше НЕТ систем кроме якоря (клетки 6/8 матрицы охвата — честная
    подпись вместо «любые станции области»). Пустой/чужой кэш — False."""
    if not isinstance(cache, dict):
        return False
    systems = [s for s in (cache.get("systems") or []) if isinstance(s, dict)]
    if not systems:
        return False
    anchor_l = str(anchor or "").strip().lower()
    return all(str(s.get("name") or "").strip().lower() == anchor_l
               for s in systems)


# Клетки 6/8 матрицы охвата (вердикт 03 §8.1 В, дословно): в кэше НЕТ систем
# кроме якоря — честная подпись вместо неинформативной «любые станции области».
ONLY_ANCHOR_PLATE = (
    "В загруженном кэше есть только система якоря — показаны сделки между её "
    "станциями. Для маршрутов между системами снимите галочку «Только "
    "система якоря», увеличьте радиус и синхронизируйте регион.")


def _cache_station_list(cache) -> list[dict]:
    """Станции источника в схеме, понятной resolve_buy_station:
    {"name", "system", "id"} — региональный кэш и fast-кэш (нормализатор
    quick_check.load_fast_region_cache) имеют одну схему systems/stations."""
    out: list[dict] = []
    for sysrec in (cache or {}).get("systems") or []:
        if not isinstance(sysrec, dict):
            continue
        s_name = sysrec.get("name")
        for st in sysrec.get("stations") or []:
            if isinstance(st, dict) and st.get("name"):
                out.append({"name": st.get("name"), "system": s_name,
                            "id": st.get("id")})
    return out


def _buy_point_resolve_in_cache(cache, anchor: str) -> dict:
    """Резолв точки закупки по кэшу ИСТОЧНИКА (вердикт 03 §8.2 В):
    ключ (имя станции, система) strip/lower; id — ЭТОГО источника (не журнала);
    MarketID журнала — только доп. сверка (возвращается в info).
    Вызывается ТОЛЬКО в воркерах/пересчёте (журнал — локальный файл, сети 0).
    {"status", "station", "system", "n", "home_station_id"}."""
    loc = None
    try:
        loc = journal_tracker.read_current_location()
    except Exception as exc:  # noqa: BLE001 — журнал недоступен -> no_docked
        log.warning("Точка закупки: журнал не прочитан: %s", exc)
    sid, status, info = resolve_buy_station(
        loc, _cache_station_list(cache), anchor)
    return {
        "status": status,
        "station": str(info.get("station") or ""),
        "system": str(info.get("system") or ""),
        "n": len(info.get("matches") or []) if status == "ambiguous" else 0,
        "home_station_id": sid if status == "ok" else None,
    }


def _buy_point_note_and_log(status: str, station: str, system: str,
                            n_matches: int = 0) -> tuple:
    """(плашка search_notes_label, строка log.warning) по статусу резолва
    точки закупки — дословные тексты вердикта 03 §8.2 Д. Статус "any"
    (резолва не было) Плашка и лог не создаются вызывающей стороной."""
    if status == "ok":
        return ("Закупка только на: «%s» (%s)." % (station, system), None)
    if status == "not_found":
        note = ("Точка закупки «моя текущая станция (по журналу)»: станция "
                "«%s» (%s) не найдена в источнике цен — расчёт выполнен по "
                "всем станциям охвата. Станции может не быть в данных (дамп "
                "источника её не содержит) — обновите данные или выберите "
                "«любая станция охвата»." % (station, system))
        lw = ("Точка закупки «%s» (%s): не найдена в источнике — закупка по "
              "всем станциям охвата" % (station, system))
        return note, lw
    if status == "ambiguous":
        note = ("Точка закупки: станция «%s» (%s) найдена в источнике %d раз "
                "— точка закупки не применена, расчёт выполнен по всем "
                "станциям охвата." % (station, system, n_matches))
        lw = ("Точка закупки «%s» (%s): найдена %d раз (коллизия имён) — "
              "закупка по всем станциям охвата" % (station, system, n_matches))
        return note, lw
    # no_docked (и любой неизвестный статус — честный фолбэк без имён)
    note = ("Точка закупки «моя текущая станция (по журналу)»: актуальной "
            "пришвартовки в журнале нет (игрок вне станции или журнал не "
            "найден) — расчёт выполнен по всем станциям охвата.")
    lw = ("Точка закупки: пришвартовки в журнале нет — закупка по всем "
          "станциям охвата")
    return note, lw


def _age_hidden_note(age_val: float, hidden: int) -> str:
    """Строка «скрыто фильтром возраста» (вердикт 03 §8.3 А, дословный текст;
    {M} — точное число со склонением через plural())."""
    return ("Фильтром возраста (до %g ч) скрыто %s. Они есть в данных, но "
            "старше порога. Снимите галочку «фильтровать по возрасту», чтобы "
            "увидеть их с пометкой возраста."
            % (age_val, plural(hidden, "маршрут", "маршрута", "маршрутов")))


# Жадный диапазон кавычек: имена станций могут содержать апостроф
# («Chamberlain's Rest») — нежавный '[^']*' обрезал бы имя и РАЗБИЛ бы
# один шаблон на разные группы ключа.
_WARN_NAME_RE = re.compile(r"'.*'", re.DOTALL)
_WARN_NUM_RE = re.compile(r"\b\d+\b")


def _grouped_warning_lines(warnings) -> list[str]:
    """Группировка предупреждений движка по шаблону сообщения (имена в кавычках
    и числа заменены плейсхолдерами): счётчик + до 5 примеров имён + «…и ещё
    N»; максимум 5 групп (вердикт 03 §8.2 Е — предупреждения не теряются и не
    превращаются в простыню повторов)."""
    if not warnings:
        return []

    def _key(msg: str) -> str:
        k = _WARN_NAME_RE.sub("«…»", msg)
        return _WARN_NUM_RE.sub("…", k)

    groups: dict = {}
    order: list = []
    for w in warnings:
        k = _key(str(w))
        if k not in groups:
            groups[k] = []
            order.append(k)
        groups[k].append(str(w))
    lines: list[str] = []
    for k in order[:5]:
        msgs = groups[k]
        names: list = []
        for m in msgs:
            for seg in _WARN_NAME_RE.findall(m):
                # «Маршрут 'A' → 'B'»: жадный диапазон захватил оба имени —
                # разбираем по « → », кавычки снимаем с краёв.
                for part in seg.split(" → "):
                    nm = part.strip().strip("'")
                    if nm and nm not in names:
                        names.append(nm)
        shown = ", ".join("«%s»" % x for x in names[:5])
        more = "" if len(names) <= 5 else "…и ещё %d" % (len(names) - 5)
        if names:
            lines.append("%s — %d: %s%s" % (k, len(msgs), shown, more))
        else:
            lines.append("%s — %d" % (k, len(msgs)))
    if len(order) > 5:
        lines.append("…и ещё %d групп предупреждений (подробности — в "
                     "logs/app.log)" % (len(order) - 5))
    return lines


def search_done_line(mode: str, source: str, anchor: str, radius: float,
                     area_mode: str, only_anchor: bool, age_filter: str,
                     min_profit: int, min_margin: float, buy_point: str,
                     n: int, reason: str | None = None) -> str:
    """Структурированная строка завершения поиска (вердикт 03 §8.5 — шаблон
    дословно; одна строка log.info на КАЖДЫЙ завершённый поиск, включая N=0
    и ранние return)."""
    line = ("SEARCH_DONE: mode=%s source=%s anchor=%s radius=%g "
            "area_mode=%s only_anchor=%d age_filter=%s min_profit=%d "
            "min_margin=%g buy_point=%s N=%d"
            % (mode, source, anchor, radius, area_mode, int(bool(only_anchor)),
               age_filter, min_profit, min_margin, buy_point, n))
    if reason:
        line += " reason=%s" % reason
    return line


class SearchWorker(QRunnable, QObject):
    """Поиск контрактов в пуле потоков (UI не блокируется).

    pad_filter — доп. фильтр «класс палы станции» (M3): строка 'S'/'M'/'L'
    или None. Реализован как пост-фильтр по станциям (can_land из trade_engine),
    т.к. TradeConfig фильтрует по пале корабля, а не пале станции.

    Третий элемент сигнала — stale_hint (U8): сколько контрактов нашлось бы
    при ВЫКЛЮЧЕННОМ фильтре возраста (0 — если фильтр уже выключен или всё
    равно пусто); нужно, чтобы пустое состояние явно называло причину.
    Четвёртый элемент — age_hidden (вердикт 03 §8.3 А): точный счётчик
    маршрутов, скрытых ЖЁСТКИМ фильтром возраста при НЕпустой выдаче (второй
    проход движка здесь, в воркере — никогда в UI-потоке, без сети); None —
    фильтр выключен, выдача пуста или второй проход не удался (строка не
    показывается).
    """

    finished = Signal(list, str, int, object)  # (offers, error, stale_hint, age_hidden)

    def __init__(self, rows, cfg: TradeConfig, stations, pad_filter: str | None):
        super().__init__()
        QObject.__init__(self)  # PySide6 6.12: база QObject инициализировать явно
        self._rows = rows
        self._cfg = cfg
        self._stations = stations
        self._pad_filter = pad_filter
        self.warnings: list[str] = []
        self.unknown_pad_names = _unknown_pad_station_names(stations, rows)

    def _find(self, cfg: TradeConfig, collect_warnings: bool = False) -> list:
        offers = find_trades(
            self._rows, cfg, self._stations,
            on_warning=(self.warnings.append if collect_warnings else None))
        if self._pad_filter is not None:
            by_id = {st.station_id: st for st in self._stations}
            from app.trade_engine import can_land
            offers = [o for o in offers
                      if by_id.get(o.buy_station_id) is not None
                      and by_id.get(o.sell_station_id) is not None
                      and can_land(self._pad_filter, by_id[o.buy_station_id])
                      and can_land(self._pad_filter, by_id[o.sell_station_id])]
        return offers

    def run(self):
        try:
            offers = self._find(self._cfg, collect_warnings=True)
            for w in self.warnings:
                log.warning("Обычный поиск: %s", w)
            stale_hint = 0
            age_hidden = None
            if self._cfg.max_price_age_h is not None:
                try:
                    from dataclasses import replace
                    alt = replace(self._cfg, max_price_age_h=None)
                    alt_offers = self._find(alt)
                    if not offers:
                        stale_hint = len(alt_offers)
                    else:
                        # вердикт 03 §8.3 А: ТОЧНЫЙ счётчик скрытых фильтром
                        # возраста маршрутов при НЕпустой выдаче (второй
                        # проход — здесь, в воркере; сеть/подпроцессы 0)
                        age_hidden = max(0, len(alt_offers) - len(offers))
                except Exception:  # noqa: BLE001 — подсказка не критична
                    stale_hint = 0
                    age_hidden = None
            self.finished.emit(offers, "", stale_hint, age_hidden)
        except Exception as exc:  # noqa: BLE001 — любая ошибка -> состояние error
            log.exception("SearchWorker: ошибка поиска")
            self.finished.emit([], str(exc), 0, None)


class UpdateCheckWorker(QRunnable, QObject):
    """Самопроверка обновлений (фича F1): сетевой GET JSON-меты в пуле
    потоков — UI не блокируется. Сбой сети/структуры превращается в
    UpdateCheckResult(status=error) внутри app.update_check — воркер
    НИКОГДА не бросает наружу."""

    finished = Signal(object)  # UpdateCheckResult

    def __init__(self, url: str, current_version: str):
        super().__init__()
        QObject.__init__(self)  # PySide6 6.12: база QObject инициализировать явно
        self._url = url
        self._current_version = current_version

    def run(self):
        try:
            res = update_check.check_for_updates(self._url,
                                                 self._current_version)
        except Exception as exc:  # noqa: BLE001 — мягкая деградация, без трейсбека
            res = update_check.UpdateCheckResult(
                status=update_check.STATUS_ERROR,
                message=("Не удалось проверить обновления: %s. Программа "
                         "работает дальше как обычно." % exc))
        self.finished.emit(res)


# ------------------------------------------------------------------ v2 / цепи

@dataclass
class _RegionRow:
    """Строка таблицы v2: offer + цены покупки/продажи из кэша региона
    (InterstellarOffer цен не содержит — обогащение в RegionWorker)."""
    offer: object
    buy_price: int
    sell_price: int


def _price_index(cache: dict) -> dict:
    """(система.lower(), станция.lower(), symbol) -> (buy_price, sell_price)
    из кэша региона; 0 — цена отсутствует в кэше."""
    idx: dict = {}
    for sysrec in cache.get("systems") or []:
        if not isinstance(sysrec, dict):
            continue
        s_key = str(sysrec.get("name") or "").lower()
        for st in sysrec.get("stations") or []:
            if not isinstance(st, dict):
                continue
            st_key = (s_key, str(st.get("name") or "").lower())
            for c in st.get("commodities") or []:
                if not isinstance(c, dict):
                    continue
                sym = str(c.get("symbol") or c.get("name") or "")
                if not sym:
                    continue
                buy = int(c.get("buy_price") or 0)
                sell = int(c.get("sell_price") or 0)
                entry = idx.setdefault((st_key, sym), [0, 0])
                if buy > 0 and entry[0] == 0:
                    entry[0] = buy
                if sell > 0 and entry[1] == 0:
                    entry[1] = sell
    return {k: tuple(v) for k, v in idx.items()}


def _prices_of(idx: dict, row_offer) -> tuple[int, int]:
    """(buy_price, sell_price) для offer по индексам систем/станций/символа."""
    o = row_offer
    buy = idx.get(((o.buy_system_name.lower(), o.buy_station_name.lower()),
                   o.symbol), (0, 0))
    sell = idx.get(((o.sell_system_name.lower(),
                     o.sell_station_name.lower()), o.symbol), (0, 0))
    return buy[0], sell[1]


def _region_cache_fresh(cache: dict | None) -> bool:
    """BD-5 (ревью night-16): TTL 6 ч для in-memory кэша региона — та же
    проверка, что у disk-кэша (sync_service.load_region_cache): generated_at
    в пределах REGION_TTL_S. Битый кэш без метки — не свежий."""
    meta = (cache or {}).get("meta") or {}
    dt = _parse_iso(meta.get("generated_at"))
    if dt is None:
        return False
    age_s = (datetime.now(timezone.utc) - dt).total_seconds()
    return 0 <= age_s < sync_service.REGION_TTL_S


def _resolve_anchor_station_id(cache: dict, system_name: str,
                               station_name: str) -> int | None:
    """id станции кэша региона по именам (система+станция) для ChainConfig.

    Id-пространства ed.db (Spansh) и кэша региона (EDSM) могут не совпадать
    (решение исполнителя A: вариант (б) — id64 в кэше отсутствует), поэтому
    якорь резолвится по ИМЕНАМ.

    BD-6 (ревью night-16): тихая подмена ЧУЖОЙ станции запрещена.
    - Система якоря ЕСТЬ в кэше: станция ищется ТОЛЬКО в ней (не найдена —
      None; одноимённые станции других систем не подставляются).
    - Системы якоря в кэше НЕТ: fallback по всей карте, но совпадение
      принимается только если имя станции УНИКАЛЬНО по всей карте
      (>1 совпадения в разных системах — None: ошибка покажется честно)."""
    want_sys = system_name.lower()
    want_st = station_name.lower()
    systems = [s for s in (cache.get("systems") or [])
               if isinstance(s, dict)]
    anchor_sys = next((s for s in systems
                       if str(s.get("name") or "").lower() == want_sys), None)
    if anchor_sys is not None:
        stations = [s for s in (anchor_sys.get("stations") or [])
                    if isinstance(s, dict)]
        matches = [s for s in stations
                   if str(s.get("name") or "").lower() == want_st]
    else:
        matches = []
        for sysrec in systems:
            matches.extend(s for s in (sysrec.get("stations") or [])
                           if isinstance(s, dict)
                           and str(s.get("name") or "").lower() == want_st)
        if len(matches) != 1:
            return None   # BD-6: неоднозначное имя — не угадываем
    for st in matches:
        sid = st.get("id")
        if isinstance(sid, int):
            return sid
    return None


class RegionWorker(QRunnable, QObject):
    """Межзвёздный поиск v2 в пуле потоков: кэш региона (fetch_region_data —
    TTL 6 ч, подпроцесс при необходимости) -> find_interstellar_offers +
    rank_interstellar_offers. UI не блокируется; сеть только в подпроцессе.

    Сигнал — dict {"status", "offers": list[_RegionRow], "error", "stale_hint",
    "warnings", "cache", "anchor", "radius_ly"}. Ошибки/пусто — как у v1
    (состояния loading/error/empty на стороне окна).
    Вердикт 03 §8.2/§8.3 (этап 04): buy_point_mode — контракт точки закупки
    (резолв ПОСЛЕ загрузки кэша по ключу имя+система, сужение только при
    "my_station" и точном совпадении); age_hidden — точный счётчик скрытых
    фильтром возраста маршрутов при непустой выдаче (второй проход ЗДЕСЬ,
    в воркере — никогда в UI-потоке, сеть/подпроцессы 0)."""

    finished = Signal(object)

    def __init__(self, anchor: str, radius_ly: float, cfg: TradeConfig,
                 only_anchor: bool = False, area_mode: str = "anchor",
                 area_jumps: int = 3, buy_point_mode: str = "any"):
        super().__init__()
        QObject.__init__(self)  # PySide6 6.12: база QObject инициализировать явно
        self.anchor = anchor
        self.radius_ly = radius_ly
        self._cfg = cfg
        self.only_anchor = only_anchor
        self.area_mode = area_mode or "anchor"
        self.area_jumps = int(area_jumps or 3)
        self.buy_point_mode = str(buy_point_mode or "any")

    def _emit(self, **kw):
        base = {"status": "error", "offers": [], "error": "", "stale_hint": 0,
                "warnings": [], "cache": None, "anchor": self.anchor,
                "radius_ly": self.radius_ly, "only_anchor": self.only_anchor,
                "area_mode": self.area_mode, "area_jumps": self.area_jumps,
                "intra_fallback": False, "age_hidden": None,
                "buy_point": None}
        base.update(kw)
        self.finished.emit(base)

    def _buy_point_resolve(self, cache: dict):
        return _buy_point_resolve_in_cache(cache, self.anchor)

    def run(self):
        try:
            kw = {"only_anchor": True} if self.only_anchor else {}
            res = sync_service.fetch_region_data(
                self.anchor, self.radius_ly, **kw)
            if res["status"] == "error" or res.get("cache") is None:
                self._emit(status=res["status"],
                           error=res.get("detail") or "регион не загружен")
                return
            cache = res["cache"]
            # Контракт точки закупки (вердикт 03 §8.2): сужение ТОЛЬКО при
            # "my_station" и резолве по ключу (имя+система) в кэше-ИСТОЧНИКЕ;
            # "any" — home_station_id=None (побочный эффект to_trade_config
            # снят на стороне окна).
            cfg = self._cfg
            bp = None
            if self.buy_point_mode == "my_station":
                bp = self._buy_point_resolve(cache)
                if bp.get("home_station_id") is not None:
                    cfg = replace(cfg, home_station_id=bp["home_station_id"])
            warnings: list = []
            offers, intra_hidden = _compute_region_offers(
                cache, cfg, area_mode=self.area_mode,
                only_anchor=self.only_anchor, area_jumps=self.area_jumps,
                on_warning=warnings.append)
            stale_hint = 0
            age_hidden = None
            if self._cfg.max_price_age_h is not None:
                try:
                    alt = replace(cfg, max_price_age_h=None)
                    if self.area_mode != "anchor":
                        alt_offers = find_area_offers(
                            cache, alt, area_mode=self.area_mode,
                            area_jumps=self.area_jumps)
                    else:
                        alt_offers = find_interstellar_offers(
                            cache, alt, include_intra=self.only_anchor)
                    if not offers:
                        stale_hint = len(alt_offers)
                    else:
                        # вердикт 03 §8.3 А: точный счётчик скрытых фильтром
                        # возраста маршрутов при НЕпустой выдаче (второй
                        # проход в воркере; сеть/подпроцессы 0)
                        age_hidden = max(0, len(alt_offers) - len(offers))
                except Exception:  # noqa: BLE001 — подсказка не критична
                    stale_hint = 0
                    age_hidden = None
            ranked = rank_interstellar_offers(offers)
            idx = _price_index(cache)
            rows = []
            for o in ranked:
                buy_p, sell_p = _prices_of(idx, o)
                rows.append(_RegionRow(o, buy_p, sell_p))
            intra_fallback = False
            # Кэш содержит ТОЛЬКО систему якоря (например после «Только система
            # якоря» или импорта Market.json), а галочка only_anchor снята:
            # межсистемных пар физически нет — не оставляем пустой экран, а
            # считаем сделки между станциями этой системы и явно подписываем это.
            if not offers and not self.only_anchor and self.area_mode == "anchor":
                others = [s for s in (cache.get("systems") or [])
                          if isinstance(s, dict)
                          and str(s.get("name")) != str(self.anchor)]
                if not others:
                    intra = find_interstellar_offers(
                        cache, cfg, on_warning=warnings.append,
                        include_intra=True)
                    if intra:
                        offers = rank_interstellar_offers(intra)
                        rows = []
                        idx = _price_index(cache)
                        for o in offers:
                            buy_p, sell_p = _prices_of(idx, o)
                            rows.append(_RegionRow(o, buy_p, sell_p))
                        intra_fallback = True
                        intra_hidden = 0
            self._emit(status=res["status"], offers=rows,
                       stale_hint=stale_hint, warnings=warnings, cache=cache,
                       intra_fallback=intra_fallback,
                       intra_hidden=intra_hidden, age_hidden=age_hidden,
                       buy_point=bp)
        except Exception as exc:  # noqa: BLE001 — любая ошибка -> состояние error
            log.exception("RegionWorker: ошибка межзвёздного поиска")
            self._emit(error=str(exc))


class FastLocalWorker(QRunnable, QObject):
    """§1.7 фаза 0 (hybrid) / offline-режим: расчёт по УЖЕ загруженному
    кэшу (quick_check.load_fast_region_cache или sync_service.load_region_cache)
    — СЕТИ НЕТ (инвариант 0). Расчётная часть дублирует RegionWorker.run
    (RegionWorker не рефакторим — от него зависят существующие тесты).
    Сигнал — dict формата RegionWorker + {"seq", "fast_local": True}."""

    finished = Signal(object)

    def __init__(self, cache: dict, anchor: str, radius_ly: float,
                 cfg: TradeConfig, only_anchor: bool = False,
                 area_mode: str = "anchor", area_jumps: int = 3,
                 seq: int = 0, buy_point_mode: str = "any"):
        super().__init__()
        QObject.__init__(self)  # PySide6 6.12: база QObject инициализировать явно
        self.cache = cache
        self.anchor = anchor
        self.radius_ly = radius_ly
        self._cfg = cfg
        self.only_anchor = only_anchor
        self.area_mode = area_mode or "anchor"
        self.area_jumps = int(area_jumps or 3)
        self.seq = int(seq)
        self.buy_point_mode = str(buy_point_mode or "any")

    def _emit(self, **kw):
        base = {"status": "ok", "offers": [], "error": "", "stale_hint": 0,
                "warnings": [], "cache": self.cache, "anchor": self.anchor,
                "radius_ly": self.radius_ly, "only_anchor": self.only_anchor,
                "area_mode": self.area_mode, "area_jumps": self.area_jumps,
                "intra_fallback": False, "seq": self.seq,
                "fast_local": True, "age_hidden": None, "buy_point": None}
        base.update(kw)
        self.finished.emit(base)

    def run(self):
        try:
            cache = self.cache
            # Контракт точки закупки (вердикт 03 §8.2): резолв по кэшу-
            # ИСТОЧНИКУ (регион/offline или fast-кэш — одна схема systems).
            cfg = self._cfg
            bp = None
            if self.buy_point_mode == "my_station":
                bp = _buy_point_resolve_in_cache(cache, self.anchor)
                if bp.get("home_station_id") is not None:
                    cfg = replace(cfg, home_station_id=bp["home_station_id"])
            warnings: list = []
            offers, intra_hidden = _compute_region_offers(
                cache, cfg, area_mode=self.area_mode,
                only_anchor=self.only_anchor, area_jumps=self.area_jumps,
                on_warning=warnings.append)
            age_hidden = None
            if self._cfg.max_price_age_h is not None and offers:
                try:
                    alt = replace(cfg, max_price_age_h=None)
                    if self.area_mode != "anchor":
                        alt_offers = find_area_offers(
                            cache, alt, area_mode=self.area_mode,
                            area_jumps=self.area_jumps)
                    else:
                        alt_offers = find_interstellar_offers(
                            cache, alt, include_intra=self.only_anchor)
                    age_hidden = max(0, len(alt_offers) - len(offers))
                except Exception:  # noqa: BLE001 — подсказка не критична
                    age_hidden = None
            ranked = rank_interstellar_offers(offers)
            idx = _price_index(cache)
            rows = []
            for o in ranked:
                buy_p, sell_p = _prices_of(idx, o)
                rows.append(_RegionRow(o, buy_p, sell_p))
            self._emit(status="ok", offers=rows, warnings=warnings,
                       intra_hidden=intra_hidden, age_hidden=age_hidden,
                       buy_point=bp)
        except Exception as exc:  # noqa: BLE001 — любая ошибка -> состояние error
            log.exception("FastLocalWorker: ошибка расчёта по сохранённым данным")
            self._emit(status="error", error=str(exc))


class RegionCacheReadWorker(QRunnable, QObject):
    """R1-P2-1 (ревью 05): ЧТЕНИЕ локального кэша в потоке воркера — UI-поток
    без тяжёлого парсинга (region_sol_30.json ≈ 12 МБ — фриз на UI-потоке).
    kind="offline" — sync_service.load_region_cache_any (кэш региона);
    kind="fast" — quick_check.load_fast_region_cache + общий возраст +
    TTL-шлюз (find_fresh_fast_system). СЕТИ НЕТ (инвариант 0). Сбой чтения —
    cache=None (обработчик показывает пустое состояние), исключение в UI не
    уходит (инвариант 6). Сигнал — dict {"seq", "kind", "cache", "error",
    "age_h", "unknown_n", "fresh"}."""

    finished = Signal(object)

    def __init__(self, kind: str, anchor: str, radius_ly: float,
                 only_anchor: bool = False, max_age_h: float | None = None,
                 ttl_s: float | None = None, seq: int = 0):
        super().__init__()
        QObject.__init__(self)  # PySide6 6.12: база QObject инициализировать явно
        self.kind = kind
        self.anchor = anchor
        self.radius_ly = float(radius_ly or 0.0)
        self.only_anchor = bool(only_anchor)
        self.max_age_h = max_age_h
        self.ttl_s = ttl_s
        self.seq = int(seq)

    def run(self):
        base = {"seq": self.seq, "kind": self.kind, "cache": None,
                "error": "", "age_h": None, "unknown_n": 0, "fresh": None}
        if self.kind == "offline":
            try:
                base["cache"] = sync_service.load_region_cache_any(
                    self.anchor, self.radius_ly,
                    only_anchor=self.only_anchor)
            except Exception as exc:  # noqa: BLE001 — сбой чтения -> пустое
                log.warning("RegionCacheReadWorker: чтение кэша региона "
                            "не удалось: %s", exc)
                base["error"] = str(exc)
        else:  # "fast" — фаза 0 hybrid
            try:
                base["cache"] = quick_check.load_fast_region_cache(
                    self.anchor, max_age_h=self.max_age_h)
            except Exception as exc:  # noqa: BLE001 — сбой чтения -> пустое
                log.warning("RegionCacheReadWorker: чтение fast-кэша "
                            "не удалось: %s", exc)
                base["error"] = str(exc)
            # Возраст считается НЕЗАВИСИМО от результата чтения кэша
            try:
                age_h, unknown_n = quick_check.fast_overall_age_h()
                base["age_h"] = age_h
                base["unknown_n"] = int(unknown_n or 0)
            except Exception:  # noqa: BLE001 — возраст не критичен
                log.exception("RegionCacheReadWorker: возраст fast-данных "
                              "не определён")
            if self.ttl_s is not None:
                try:
                    base["fresh"] = cache_db.find_fresh_fast_system(
                        quick_check.local_db(), self.anchor,
                        float(self.ttl_s))
                except Exception as exc:  # noqa: BLE001 — не смогли -> онлайн
                    log.warning("RegionCacheReadWorker: TTL-шлюз — чтение "
                                "fast-кэша не удалось: %s", exc)
        self.finished.emit(base)


class QuickCheckWorker(QRunnable, QObject):
    """§1.7 фаза 1 (hybrid): online-проверка quick_check.run_quick_check
    (сеть — ТОЛЬКО подпроцесс sync_service.fetch_economy_fast). ЛЮБОЕ
    исключение ловится здесь — голых traceback в UI нет (инвариант 6).
    Сигнал — summary quick_check + {"seq"}."""

    finished = Signal(object)

    def __init__(self, settings, within_ly: float,
                 anchor_system: str | None,
                 requires_large_pad: bool = False, seq: int = 0):
        super().__init__()
        QObject.__init__(self)  # PySide6 6.12: база QObject инициализировать явно
        self._settings = settings
        self._within_ly = float(within_ly)
        self._anchor = anchor_system
        self._requires_large_pad = bool(requires_large_pad)
        self.seq = int(seq)

    def run(self):
        try:
            summary = quick_check.run_quick_check(
                self._settings, self._within_ly,
                requires_large_pad=self._requires_large_pad,
                anchor_system=self._anchor)
            if not isinstance(summary, dict):
                raise ValueError("run_quick_check вернул не dict")
        except Exception as exc:  # noqa: BLE001 — инвариант 6: без traceback в UI
            log.exception("QuickCheckWorker: быстрая проверка упала")
            summary = {"status": "error", "detail": str(exc),
                       "loops_items": [], "loops_n": 0, "stations_ok": 0,
                       "stations_attempted": 0, "verify_requested": 0,
                       "verify_note": None, "errors": [], "persisted": None,
                       "prohibited_map": {}, "duration_s": 0.0}
        summary["seq"] = self.seq
        self.finished.emit(summary)


class FastManualCheckWorker(QRunnable, QObject):
    """Вердикт 05 §4.2: ручное «Быстро обновить цены (у якоря)» — тот же
    существующий путь quick_check.run_quick_check (сеть — ТОЛЬКО подпроцесс
    fetch_economy_fast; таймаут подпроцесса живёт в сервисе). ЛЮБОЕ
    исключение ловится здесь и эмитится как summary status="error" —
    голых traceback в UI нет (инвариант 6)."""

    finished = Signal(object)

    def __init__(self, settings, within_ly: float,
                 anchor_system: str | None):
        super().__init__()
        QObject.__init__(self)  # PySide6 6.12: база QObject инициализировать явно
        self._settings = settings
        self._within_ly = float(within_ly)
        self._anchor = anchor_system

    def run(self):
        try:
            summary = quick_check.run_quick_check(
                self._settings, self._within_ly,
                requires_large_pad=False,
                anchor_system=self._anchor)
            if not isinstance(summary, dict):
                raise ValueError("run_quick_check вернул не dict")
        except Exception as exc:  # noqa: BLE001 — инвариант 6: без traceback в UI
            log.exception("FastManualCheckWorker: быстрое обновление цен упало")
            summary = {"status": "error", "detail": str(exc),
                       "loops_items": [], "loops_n": 0, "stations_ok": 0,
                       "stations_attempted": 0, "verify_requested": 0,
                       "verify_note": None, "errors": [], "persisted": None,
                       "prohibited_map": {}, "duration_s": 0.0}
        self.finished.emit(summary)


class DiagnosticsWorker(QRunnable, QObject):
    """Вердикт 05 §5/§8: сбор диагностического архива — чистая функция
    app.diagnostics.collect_diagnostics (без Qt и без сети; модуль пишет
    параллельный исполнитель по зафиксированной сигнатуре §8.1 вердикта).
    ЛЮБОЕ исключение (включая ImportError модуля) эмитится как результат —
    обработчик finished ВСЕГДА разблокирует кнопку (инвариант 6)."""

    finished = Signal(object)  # {"ok": bool, "path": str, "reason": str}

    def __init__(self, out_zip: Path):
        super().__init__()
        QObject.__init__(self)  # PySide6 6.12: база QObject инициализировать явно
        self._out_zip = Path(out_zip)

    def run(self):
        result = {"ok": False, "path": str(self._out_zip), "reason": ""}
        try:
            # Ленивый импорт: модуль может быть ещё не собран в текущем
            # дереве — UI не падает, честная ошибка в статусе (§5 п.7).
            from app import diagnostics
            root = sync_service.ROOT
            result_detail = diagnostics.collect_diagnostics(
                out_zip=self._out_zip,
                settings_path=user_data_root() / "settings.json",
                sync_state_path=sync_service.STATE_FILE,
                app_log_path=sync_service.APP_LOG,
                sync_log_path=root / "logs" / "sync.log",
                ed_db_path=root / "knowledge" / "ed.db",
                lock_path=root / ".app.lock",
                build_info_path=None)
            if not isinstance(result_detail, dict):
                raise ValueError("collect_diagnostics вернул не dict")
            result["ok"] = True
        except Exception as exc:  # noqa: BLE001 — инвариант 6
            log.exception("Сбор диагностического архива не удался")
            result["reason"] = str(exc)
        self.finished.emit(result)


class SphereCoverageWorker(QRunnable, QObject):
    """Зонд покрытия радиуса (спека interstellar §6.3, night-18): ОДИН
    sphere-запрос EDSM (подпроцесс fetch_region.py --sphere-only; ответ
    кэшируется на 60 с) + офлайн-сверка с ed.db (канон, возраст по data_date)
    и кэшем региона — В пуле потоков: UI-поток не блокируется, сети в UI нет.
    Сигнал — dict {"summary", "anchor", "radius_ly", "error"}; summary —
    sync_service.coverage_summary ({"total","fresh","aged","stale","missing"});
    error != "" — зонд не состоялся (поиск НЕ блокируется)."""

    finished = Signal(object)

    def __init__(self, anchor: str, radius_ly: float, ed_ages: dict):
        super().__init__()
        QObject.__init__(self)  # PySide6 6.12: база QObject инициализировать явно
        self.anchor = anchor
        self.radius_ly = radius_ly
        self._ed_ages = ed_ages

    def run(self):
        try:
            entries = sync_service.sphere_systems(self.anchor, self.radius_ly)
            if entries is None:
                raise RuntimeError("sphere-зонд не вернул список систем")
            # Пустой список систем — кэш не читаем (сверка нечего сравнивать)
            cache = (sync_service.load_region_cache_any(
                self.anchor, self.radius_ly) if entries else None)
            summary = sync_service.coverage_summary(
                entries, ed_ages=self._ed_ages, region_cache=cache)
            self.finished.emit({"summary": summary, "anchor": self.anchor,
                                "radius_ly": self.radius_ly, "error": ""})
        except Exception as exc:  # noqa: BLE001 — сбой зонда не фатален
            log.exception("SphereCoverageWorker: ошибка зонда покрытия")
            self.finished.emit({"summary": None, "anchor": self.anchor,
                                "radius_ly": self.radius_ly, "error": str(exc)})


class ProfileTransferWorker(QRunnable, QObject):
    """Перенос настроек и кэша (вердикт 03 §6): тяжёлые операции — В
    QThreadPool, UI-поток не блокируется; сеть 0 (app/profile_transfer
    работает только с локальными файлами профиля).

    op: "export" | "validate" | "import". Сигнал — dict
    {"op", "ok", ...}: export → {"zip_path", "manifest"}; validate →
    {"info": PackageInfo}; import → {"result": ImportResult}. error —
    текст для пользователя (PackageError — понятное сообщение пакета).

    Подтверждение импорта (§6.3 п.3) живёт в UI-потоке МЕЖДУ validate и
    import (модальные диалоги вне UI-потока недопустимы): worker "import"
    стартует только после QMessageBox.question == Yes, поэтому
    import_profile вызывается с confirm=None (модуль считает вызов
    подтверждённым — контракт EXEC-04-A п.5)."""

    finished = Signal(object)

    def __init__(self, op: str, **kw):
        super().__init__()
        QObject.__init__(self)  # PySide6 6.12: база QObject инициализировать явно
        self.op = op
        self.kw = kw

    def run(self):
        try:
            if self.op == "export":
                manifest = profile_transfer.export_profile(
                    self.kw["profile_root"], self.kw["zip_path"], log_=log)
                self.finished.emit({"op": self.op, "ok": True,
                                    "zip_path": str(self.kw["zip_path"]),
                                    "manifest": manifest})
            elif self.op == "validate":
                info = profile_transfer.validate_package(self.kw["zip_path"])
                self.finished.emit({"op": self.op, "ok": True, "info": info})
            else:  # "import" — подтверждение уже получено в UI-потоке
                result = profile_transfer.import_profile(
                    self.kw["zip_path"], self.kw["profile_root"],
                    confirm=None, log_=log)
                self.finished.emit({"op": self.op, "ok": result.status == "ok",
                                    "result": result})
        except profile_transfer.PackageError as exc:
            self.finished.emit({"op": self.op, "ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001 — сбой воркера не фатален
            log.exception("ProfileTransferWorker: сбой операции %s", self.op)
            self.finished.emit({"op": self.op, "ok": False,
                                "error": "Ошибка переноса: %s" % exc})


class RegionSyncWorker(QRunnable, QObject):
    """Пункт меню трея «Синхронизировать регион…» (решение ГА 2026-12-27):
    sync_service.fetch_region_data в пуле потоков (UI не блокируется, сеть
    только в подпроцессе tools/sync). Сигнал — dict-результат
    fetch_region_data {"status", "cache", "detail", "duration_s"}."""

    finished = Signal(object)

    def __init__(self, anchor: str, radius_ly: float,
                 only_anchor: bool = False, refresh: bool = False,
                 force: bool = False, auto: bool = False):
        super().__init__()
        QObject.__init__(self)  # PySide6 6.12: база QObject инициализировать явно
        self.anchor = anchor
        self.radius_ly = radius_ly
        self.only_anchor = only_anchor
        self.refresh = refresh
        self.force = force
        # auto=True — запуск по планировщику (вердикт 03 §3.4): без стартового
        # баллуна, без модальной ошибки; итог — ровно один баллун трея.
        self.auto = auto

    def run(self):
        try:
            kw = {}
            if self.only_anchor:
                kw["only_anchor"] = True
            if self.refresh:
                kw["refresh"] = True
            if self.force:
                kw["force"] = True
            res = sync_service.fetch_region_data(
                self.anchor, self.radius_ly, **kw)
        except Exception as exc:  # noqa: BLE001 — любая ошибка -> статус error
            log.exception("RegionSyncWorker: ошибка синка региона")
            res = {"status": "error", "cache": None, "duration_s": 0.0,
                   "detail": str(exc)}
        res = dict(res or {})
        # параметры для окна: pending-цепочка (D3) строится после ЛЮБОГО
        # успешного синка региона — кэш берётся из результата
        res.setdefault("anchor", self.anchor)
        res.setdefault("radius_ly", self.radius_ly)
        res.setdefault("only_anchor", self.only_anchor)
        res.setdefault("auto", self.auto)
        self.finished.emit(res)


class DbRebuildWorker(QRunnable, QObject):
    """Фоновая пересборка knowledge/ed.db (build_db.py --skip-fetch) после
    синка/догрузки региона: объединённые region_*.json попадают в econ_*.
    data_layer — протокол CR-1 (release/reopen соединения на Windows)."""

    finished = Signal(object)

    def __init__(self, data_layer=None):
        super().__init__()
        QObject.__init__(self)
        self._data_layer = data_layer

    def run(self):
        try:
            res = sync_service.rebuild_db(data_layer=self._data_layer)
            self.finished.emit({"status": getattr(res, "status", "ok"),
                                "detail": getattr(res, "detail", "")})
        except Exception as exc:  # noqa: BLE001
            log.exception("DbRebuildWorker: ошибка пересборки ed.db")
            self.finished.emit({"status": "error", "detail": str(exc)})


class MiningWorker(QRunnable, QObject):
    """Загрузка сканов колец через sync_service.fetch_mining_data (сеть — только
    в подпроцессе tools/sync/fetch_mining.py; UI не блокируется)."""

    finished = Signal(object)

    def __init__(self, anchor, radius_ly, mineral, ring_type, reserves,
                 refresh=False, only_system=False):
        super().__init__()
        QObject.__init__(self)
        self.anchor = anchor
        self.radius_ly = radius_ly
        self.mineral = mineral
        self.ring_type = ring_type
        self.reserves = reserves
        self.refresh = refresh
        self.only_system = bool(only_system)

    def run(self):
        try:
            res = sync_service.fetch_mining_data(
                self.anchor, radius_ly=self.radius_ly, mineral=self.mineral,
                ring_type=self.ring_type, reserves=self.reserves,
                refresh=self.refresh, only_system=self.only_system)
        except Exception as exc:  # noqa: BLE001
            log.exception("MiningWorker: ошибка загрузки сканов")
            res = {"status": "error", "data": None, "detail": str(exc)}
        self.finished.emit(res)


class EquipWorker(QRunnable, QObject):
    """Запуск sync_service.fetch_equipment_data в QThreadPool (сеть только в
    подпроцессе tools/sync/fetch_equipment.py; UI не блокируется)."""

    finished = Signal(object)

    def __init__(self, anchor, radius_ly, only_system=False, refresh=False):
        super().__init__()
        QObject.__init__(self)
        self.anchor = anchor
        self.radius_ly = radius_ly
        self.only_system = bool(only_system)
        self.refresh = bool(refresh)

    def run(self):
        try:
            res = sync_service.fetch_equipment_data(
                self.anchor, radius_ly=self.radius_ly,
                only_system=self.only_system, refresh=self.refresh)
        except Exception as exc:  # noqa: BLE001
            log.exception("EquipWorker: ошибка загрузки наличия станций")
            res = {"status": "error", "data": None, "detail": str(exc)}
        self.finished.emit(res)


class ChainWorker(QRunnable, QObject):
    """Построение цепочек лег (chain_engine.build_chains) в пуле потоков.

    Якорь = станция покупки выбранного контракта (решение 9 спеки): id
    резолвится в кэше региона по именам (id-пространства источников расходятся).
    Сигнал — dict {"chains": list[ChainOffer], "error", "anchor": (system,
    station), "params": dict параметров диалога}."""

    finished = Signal(object)

    def __init__(self, cache: dict, cfg: ChainConfig, anchor_system: str,
                 anchor_station: str, params: dict):
        super().__init__()
        QObject.__init__(self)
        self._cache = cache
        self._cfg = cfg
        self._anchor_system = anchor_system
        self._anchor_station = anchor_station
        self._params = params

    def _emit(self, chains, error: str):
        self.finished.emit({"chains": chains, "error": error,
                            "anchor": (self._anchor_system,
                                       self._anchor_station),
                            "params": self._params})

    def run(self):
        try:
            anchor_id = _resolve_anchor_station_id(
                self._cache, self._anchor_system, self._anchor_station)
            if anchor_id is None:
                self._emit([], "Якорная станция «%s» (система «%s») не найдена "
                               "в кэше региона: либо система не входит в "
                               "синхронизированный регион, либо название "
                               "станции неоднозначно (одноимённые станции в "
                               "разных системах не подставляются). "
                               "Синхронизируйте регион, покрывающий её."
                               % (self._anchor_station,
                                  self._anchor_system))
                return
            cfg = replace(self._cfg, anchor_station_id=anchor_id)
            chains = build_chains(self._cache, cfg,
                                  datetime.now(timezone.utc))
            self._emit(chains, "")
        except Exception as exc:  # noqa: BLE001
            log.exception("ChainWorker: ошибка построения цепочек")
            self._emit([], str(exc))


class RouteRefreshWorker(QRunnable, QObject):
    """Точечное обновление цен лег маршрута (refresh_service.perform_route_refresh,
    карточка A4/N4-4 этапа 06B).

    Сеть — только в подпроцессе (sync_service.fetch_route_prices); worker
    держит UI-поток свободным. Check-and-discard выполняет сам сервис по
    callable get_mode (снимок режима до запуска). Id якоря для пересчёта
    цепочек резолвится по именам из текущего region-кэша. Сигнал — dict
    результата сервиса (status/plate/chains/cache/detail)."""

    finished = Signal(object)

    def __init__(self, anchor: str, radius_ly: float, legs, cfg,
                 anchor_system: str, anchor_station: str, get_mode):
        super().__init__()
        QObject.__init__(self)
        self._anchor = anchor
        self._radius = float(radius_ly)
        self._legs = legs
        self._cfg = cfg
        self._anchor_system = anchor_system
        self._anchor_station = anchor_station
        self._get_mode = get_mode

    def run(self):
        try:
            mode = str(self._get_mode() or "").strip().lower()
            cfg = self._cfg
            if cfg is not None:
                try:
                    cache = sync_service.load_region_cache_any(
                        self._anchor, self._radius)
                    if isinstance(cache, dict):
                        aid = _resolve_anchor_station_id(
                            cache, self._anchor_system, self._anchor_station)
                        if aid:
                            cfg = replace(cfg, anchor_station_id=aid)
                        else:
                            cfg = None  # якорь не найден — пересчёт отложен
                    else:
                        cfg = None
                except Exception:  # noqa: BLE001 — пересчёт не обязателен
                    cfg = None
            res = refresh_service.perform_route_refresh(
                self._anchor, self._radius, self._legs,
                economy_mode=mode, cfg=cfg, get_mode=self._get_mode)
            self.finished.emit(res)
        except Exception as exc:  # noqa: BLE001
            log.exception("RouteRefreshWorker: ошибка обновления цен")
            self.finished.emit({"status": "error", "plate": None,
                                "markets_ok": 0, "markets_total": 0,
                                "chains": None, "cache": None,
                                "detail": str(exc), "duration_s": 0.0})


class ChainDialog(QDialog):
    """«Построить сложный маршрут» (complex-routes-spec §2 решения 1–10, §3.2).

    Якорь (read-only) — станция покупки выбранного контракта: лега 1 покупает
    в якоре, петля возвращается сюда (решение 9). Параметры цепочки — по
    решениям спеки §2: N лег 2–10 (дефолт 2), завершение (петля —
    дефолт), критерий (CR/час — дефолт), палы/возраст/«лучшим доступным»."""

    def __init__(self, parent, anchor_system: str, anchor_station: str,
                 jump_range_ly: float, region_radius_ly: float,
                 ship_label: str, capital_label: str,
                 template: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle("Построить сложный маршрут")
        layout = QVBoxLayout(self)

        start = QLabel("Начало (якорь): %s — система «%s»\n"
                       "Лега 1 покупает здесь; петля возвращается сюда."
                       % (anchor_station, anchor_system))
        start.setWordWrap(True)
        layout.addWidget(start)

        form = QFormLayout()
        self.n_legs_spin = QSpinBox()
        self.n_legs_spin.setRange(2, 10)          # решение 1: диапазон 2–10
        self.n_legs_spin.setValue(2)              # решение 1: дефолт 2
        self.n_legs_spin.setSuffix(" лег")
        form.addRow("Количество лег", self.n_legs_spin)

        self.closed_btn = QRadioButton("Вернуться в начальную точку")   # решение 2: дефолт
        self.open_btn = QRadioButton("Конечная остановка не важна")
        self.closed_btn.setChecked(True)
        end_row = QHBoxLayout()
        end_row.addWidget(self.closed_btn)
        end_row.addWidget(self.open_btn)
        form.addRow("Завершение", end_row)

        self.criterion_combo = QComboBox()        # решение 4: выбор в программе
        self.criterion_combo.addItem("CR/час", "cr_per_h")   # дефолт
        self.criterion_combo.addItem("Прибыль", "profit")
        self.criterion_combo.addItem("Бюджет времени", "time_budget")
        form.addRow("Критерий «лучшего»", self.criterion_combo)

        self.budget_spin = QSpinBox()
        self.budget_spin.setRange(5, 100_000)
        self.budget_spin.setValue(120)
        self.budget_spin.setSingleStep(10)
        self.budget_spin.setSuffix(" мин")
        self.budget_spin.setEnabled(False)
        form.addRow("Бюджет времени сессии", self.budget_spin)
        self.criterion_combo.currentIndexChanged.connect(
            lambda _i: self.budget_spin.setEnabled(
                self.criterion_combo.currentData() == "time_budget"))

        form.addRow("Корабль/трюм", QLabel(ship_label))
        form.addRow("Капитал", QLabel(capital_label))

        self.pad_combo = QComboBox()
        self.pad_combo.addItem("любая", None)
        self.pad_combo.addItem("Small (S)", "S")
        self.pad_combo.addItem("Medium (M)", "M")
        self.pad_combo.addItem("Large (L)", "L")
        form.addRow("Класс палы станций", self.pad_combo)

        self.age_check = QCheckBox("фильтровать по возрасту")   # как v1 — выкл
        self.age_spin = QSpinBox()
        self.age_spin.setRange(1, 168)
        self.age_spin.setValue(6)
        self.age_spin.setSuffix(" ч")
        age_row = QHBoxLayout()
        age_row.addWidget(self.age_check)
        age_row.addWidget(self.age_spin)
        form.addRow("Макс. возраст данных", age_row)

        self.continue_best_check = QCheckBox(   # решение 7: чекбокс, выкл
            "Продолжать с лучшим доступным при обрыве")
        self.continue_best_check.setChecked(False)
        form.addRow(self.continue_best_check)
        layout.addLayout(form)

        # Оценка ограничения (решение 6 + spec §3.2): N·r vs радиус региона
        self._jump_range_ly = float(jump_range_ly)
        self._region_radius_ly = float(region_radius_ly)
        self.limit_label = QLabel("")
        self.limit_label.setWordWrap(True)
        layout.addWidget(self.limit_label)
        self.n_legs_spin.valueChanged.connect(lambda _v: self._update_limit())
        self._update_limit()

        self._template = template or {}
        if self._template:
            self._apply_template()

        btns = QHBoxLayout()
        btns.addStretch()
        ok = QPushButton("Построить")
        ok.setToolTip("Запустить построение сложного маршрута с указанными параметрами.")
        ok.clicked.connect(self.accept)
        cancel = QPushButton("Отмена")
        cancel.setToolTip("Закрыть диалог, ничего не строя и не сохраняя изменений.")
        cancel.clicked.connect(self.reject)
        btns.addWidget(ok)
        btns.addWidget(cancel)
        layout.addLayout(btns)

    def _update_limit(self):
        n = self.n_legs_spin.value()
        jr = self._jump_range_ly
        covered = n * jr
        radius = self._region_radius_ly
        text = ("%d лег при дальности %.1f ly покрывают ≈ %d ly от начала; "
                "радиус синхронизированного региона: %g ly."
                % (n, jr, round(covered), radius))
        if covered > radius:
            text = ("Внимание: %d лег при дальности %.1f ly покрывают ≈ %d ly "
                    "— больше радиуса региона (%g ly); цепочка ограничена "
                    "синхронизированным регионом.\n" % (n, jr, round(covered),
                                                        radius)) + text
            self.limit_label.setStyleSheet(_amber_note_style())
        else:
            self.limit_label.setStyleSheet(_muted_style())
        self.limit_label.setText(text)

    def _apply_template(self):
        t = self._template
        if t.get("n_legs"):
            self.n_legs_spin.setValue(int(t["n_legs"]))
        # Qt: setChecked(False) у активной radio-кнопки игнорируется —
        # переключаем через setChecked(True) на целевой (группа exclusive)
        if t.get("closed", True):
            self.closed_btn.setChecked(True)
        else:
            self.open_btn.setChecked(True)
        idx = self.criterion_combo.findData(t.get("criterion", "cr_per_h"))
        if idx >= 0:
            self.criterion_combo.setCurrentIndex(idx)
        if t.get("time_budget_min"):
            self.budget_spin.setValue(int(t["time_budget_min"]))
        pad_idx = self.pad_combo.findData(t.get("pad_size"))
        if pad_idx >= 0:
            self.pad_combo.setCurrentIndex(pad_idx)
        self.age_check.setChecked(bool(t.get("age_filter", False)))
        if t.get("age_h"):
            self.age_spin.setValue(int(t["age_h"]))
        self.continue_best_check.setChecked(
            bool(t.get("continue_with_best", False)))

    def chain_params(self) -> dict:
        """Параметры диалога -> dict для ChainConfig/шаблона (JSON-безопасный)."""
        criterion = self.criterion_combo.currentData()
        return {
            "n_legs": self.n_legs_spin.value(),
            "closed": self.closed_btn.isChecked(),
            "criterion": criterion,
            "time_budget_min": (float(self.budget_spin.value())
                                if criterion == "time_budget" else None),
            "pad_size": self.pad_combo.currentData(),
            "age_filter": self.age_check.isChecked(),
            "age_h": float(self.age_spin.value()) if self.age_check.isChecked()
                       else None,
            "continue_with_best": self.continue_best_check.isChecked(),
        }


class SyncDialog(QDialog):
    """Диалог выбора модулей синхронизации (меню трея «Синхронизировать…»
    и вкладка «Синхронизация»): ships / modules / economy (+ coords) +
    N7 «Цены из EDDN» (точечная догрузка price_history, по умолчанию ВЫКЛ)."""

    # Тултип чекбокса EDDN (N7, вечерний batch 2026-12-29): честно — что это
    # ДОПОЛНЕНИЕ к региональной синке и что покрытие архива неравномерное.
    EDDN_TIP = ("Дополняет историю цен свежими сообщениями EDDN из "
                "community-архива (edgalaxydata.space) для станций "
                "синхронизированного региона. Покрытие архива неравномерное: "
                "для тихих станций свежих сообщений может не быть — это не "
                "ошибка. Основная синку региона не заменяет.")

    def __init__(self, parent=None,
                 available=("ships", "modules", "economy", "coords",
                            "eddn_prices")):
        super().__init__(parent)
        self.setWindowTitle("Синхронизация данных")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Выберите модули для синхронизации:"))
        self._checks: dict[str, QCheckBox] = {}
        names = {"ships": "Корабли",
                 "modules": "Модули",
                 "economy": "Экономика",
                 "coords": "Координаты систем",
                 "eddn_prices": "Цены из EDDN (commodity-архив)"}
        for m in available:
            cb = QCheckBox(names.get(m, m))
            cb.setChecked(m == "economy")
            if m == "eddn_prices":
                cb.setToolTip(self.EDDN_TIP)
            self._checks[m] = cb
            layout.addWidget(cb)
        btns = QHBoxLayout()
        ok = QPushButton("Синхронизировать")
        ok.setToolTip("Запустить выбранную синхронизацию через sync-модуль.")
        ok.clicked.connect(self.accept)
        cancel = QPushButton("Отмена")
        cancel.setToolTip("Отменить запуск синхронизации и закрыть диалог.")
        cancel.clicked.connect(self.reject)
        btns.addStretch()
        btns.addWidget(ok)
        btns.addWidget(cancel)
        layout.addLayout(btns)

    def selected(self) -> list[str]:
        return [m for m, cb in self._checks.items() if cb.isChecked()]


def _overlay_clamped_pct(value, lo: int, hi: int, default: int) -> int:
    """Целое percent-значения настройки оверлея в диапазон [lo, hi] (виджет
    SpinBox не должен падать на битом settings.json — валидация диапазонов
    уже была в load_settings, это страховка для рантайм-копии)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(lo, min(hi, value))


class MainWindow(QMainWindow):
    """Главное окно: вкладки «Поиск контрактов», «Синхронизация», «Настройки».

    data — DataLayer (или duck-typed фейк с теми же методами); None = данные
    недоступны (DataLayerError при создании) -> вкладка поиска в состоянии error.
    bridge — SyncBridge из main.py (сигналы sync_started/sync_finished,
    sync(), background_info()); duck-typing допустим (тесты).
    """

    new_offers_found = Signal(list)   # список offer'ов после успешного поиска (S4)
    sync_requested = Signal(str)      # модуль -> запросить синхронизацию через bridge
    region_tray_message = Signal(str, str)  # (заголовок, текст) -> баллун трея

    def __init__(self, data, settings: AppSettings, bridge) -> None:
        super().__init__()
        self._data = data
        self._settings = settings
        # «Чистый старт» оверлея (вердикт 06 §5.1, binding): persisted
        # overlay_enabled может быть true в settings.json, но при старте
        # рантайм-копия сбрасывается в False ДО первого показа (лог — внутри
        # хука); settings.json НЕ перезаписывается. Вызов в конструкторе
        # покрывает все пути создания окна (main.py и тесты).
        apply_overlay_clean_start(self._settings)
        self._bridge = bridge
        self._offers: list = []
        self._initial_done = False
        self._search_running = False
        self._active_workers: list = []
        self._sort_col: int | None = None      # активная колонка сортировки
        self._sort_order = Qt.DescendingOrder
        self._last_age_filter = (False, 0.0)   # (фильтр вкл?, значение spins)
        self._last_stale_hint = 0              # U8: причина пустого результата
        # v2 «От текущей точки» (interstellar-spec §4)
        self._region_running = False
        self._region_sync_running = False   # GA-1 2026-12-27: синк региона из трея
        self._db_rebuild_running = False
        self._db_rebuild_pending = False
        self._region_offers: list = []         # list[_RegionRow]
        self._region_sort_col: int | None = None
        self._region_sort_order = Qt.DescendingOrder
        self._last_region: dict | None = None  # {"anchor","radius","cache"}
        self._last_region_params: tuple | None = None  # (anchor, radius_ly)
        # F-JT-8 (06B волна 1): якоря/радиусы с повреждённым кэшем региона,
        # уже записанные в logs/app.log — не дублировать запись при каждом вызове
        self._corrupt_cache_logged: set = set()
        # Быстрые режимы экономики (этап 02, вердикт §1.5/§1.7)
        self._quick_last: dict | None = None   # {"loops_items","prohibited_map","anchor_coords"}
        self._quick_running = False
        # Вердикт 05 §4.2: ручной прогон «Быстро обновить цены (у якоря)»
        # (взаимная блокировка с другими сетевыми задачами).
        self._fast_manual_running = False
        self._fast_mode_snapshot = None   # режим на момент запуска (check-and-discard)
        self._fast_manual_anchor = ""     # якорь для текста финала
        # Вердикт 05 §5: сбор диагностического архива (единственная
        # OWN-блокировка — повторный клик).
        self._diag_running = False
        # Вердикт 05 §4.3 п.3: явные сетевые кнопки для offline-политики
        # (пары «кнопка, обычный тултип»).
        self._network_btns: list = []
        self._quick_seq = 0            # sequence-guard: устаревший seq -> отброс (R2)
        # FIX-09-1 (night29-09): владелец-ключ индикатора «quick» — seq поиска,
        # с которым запись регистрировалась (window.py фаза 1). Парное
        # _activity_finish("quick") выполняется на ВСЕХ путях финала
        # QuickCheckWorker, включая отброс по seq-guard; запоздавший финал
        # СТАРОГО поиска не гасит индикатор НОВОГО (владелец не совпал).
        self._quick_activity_seq = None
        # Токен-фикс гонки уведомления о долгом поиске (вердикт 03 §5.2):
        # каждый запуск поиска фиксирует токен; финал СТАРОГО поиска (token
        # не совпал с текущим) молчит и НЕ трогает маркер нового поиска.
        self._search_token = 0
        self._region_search_token = 0
        self._quick_token = 0
        self._search_t0 = None         # маркер долгого поиска (time.monotonic)
        self._quick_mode_snapshot = ""  # режим на момент запуска (check-and-discard R2)
        # Быстрый фильтр товара Ctrl+F (вердикт 03 §2): только видимость строк
        self._commodity_filter_text = ""
        self._commodity_filters = []    # [(edit, indicator_label, table)]
        # Трекер активного маршрута (вердикт 03 §4): RouteTracker или None;
        # без явного действия пользователя («Взять маршрут в работу») трекер
        # не создаётся и в таблице ничего не меняет.
        self._route_tracker = None
        # Q5-захват (вердикт 06 §7.2): economics-поля оффера, из которого взят
        # маршрут — для блока B3 оверлея. НЕ персистится: после перезапуска
        # приложения B3 честно молчит о марже (страховка: трекер-факты
        # bought_t/spent_cr/sold_t/revenue_cr в снимке есть всегда).
        self._route_offer_econ: dict | None = None
        # Оверлей поверх игры (вердикт 06 §1): ЕДИНСТВЕННЫЙ экземпляр,
        # создаётся лениво при первом включении (_ensure_overlay); имя
        # атрибута — контракт моста трея (tray.py _toggle_overlay).
        self._overlay = None
        # Перенос настроек и кэша (вердикт 03 §6): флаг идущей операции —
        # кнопки блокируются на время воркера, разблокировка в обоих финалах.
        self._profile_transfer_running = False
        # Контексты последнего поиска: SEARCH_DONE-лог и плашки д3
        self._v1_search_ctx = None
        self._v2_search_ctx = None
        self._buy_point_ctx = None      # резолв точки закупки последнего поиска
        self._quick_age_note = ""      # серая метка «Сохранённые данные, возраст до X ч»
        self._quick_anchor_coords: dict | None = None  # координаты якоря (ed.db)
        self._chain_recalc = False     # §1.8 п.3: метка после автопересчёта цепочек
        self._empty_mode = "v1"                # диспетч кнопки пустого состояния
        # «Сложные маршруты» (complex-routes-spec §2–§3)
        self._chain_running = False
        self._chains: list = []                # list[ChainOffer] (ранжир)
        self._chain_anchor: tuple | None = None  # (system, station)
        self._last_chain_params: dict | None = None
        self._pending_chain: dict | None = None  # params, ждущие синка региона
        # A4 (волна 3): точечное обновление цен маршрута
        self._last_chain_cfg = None            # ChainConfig последнего построения
        self._route_refresh_running = False    # guard двойного запуска
        # «Свежесть экономики» (interstellar-spec §6, night-18)
        self._coverage_running = False       # зонд покрытия радиуса идёт
        self._coverage_for_search = False    # зонд запущен из кнопки поиска
        self._loading_filters = False        # программная установка комбо
        # Этап 08 (U4-1, арбитраж 1): guard двунаправленного зеркалирования
        # «только система якоря» между вкладками поиска и синхронизации —
        # программные установки под флагом, зеркалятся ТОЛЬКО действия
        # пользователя (образец _loading_filters)
        self._anchor_mirroring = False
        self._coverage_debounce = QTimer(self)
        self._coverage_debounce.setSingleShot(True)
        self._coverage_debounce.setInterval(800)
        self._coverage_debounce.timeout.connect(self._on_coverage_debounce)

        self.setWindowTitle("Помощник торговца — Elite Dangerous")
        self.resize(1100, 720)

        tabs = QTabWidget(self)
        self.setCentralWidget(tabs)
        self.tabs = tabs
        # Глобальный баннер возраста канон-экономики (спека §6.4): статус-бар
        self._age_banner = QLabel("")
        # A2 (волна 3): единый язык возраста — источник баннера (канон-экономика)
        self._age_banner.setToolTip(AGE_TIP_DOWNLOAD)
        self.statusBar().addWidget(self._age_banner)
        # Глобальный индикатор длительных операций (статус-бар, виден с ЛЮБОЙ
        # вкладки): синки, регион, наличие, сканы колец, быстрая проверка,
        # обновление цен маршрута, пересборка БД. Запрос пользователя
        # 28.12.2026: прогресс должен быть виден там, где запущена операция.
        self._activities: dict = {}
        self._activity_label = QLabel("", self)
        self._activity_label.setObjectName("activity_status_label")
        self._activity_label.setTextFormat(Qt.TextFormat.PlainText)
        self._activity_label.setStyleSheet(_muted_style())
        # N-8 (вердикт 08 §5 п.3): дословно — «+N» поясняется здесь и в
        # теме №10 «Помощи»; старый хвост с logs/app.log убран.
        self._activity_label.setToolTip(
            "При нескольких одновременных операциях «+N» — сколько других "
            "операций идёт параллельно.")
        self._activity_label.setVisible(False)
        self.statusBar().addWidget(self._activity_label)
        self._build_search_tab()
        self._build_sync_tab()
        self._build_settings_tab()
        self._build_chains_tab()
        self._build_mining_tab()
        self._build_equip_tab()
        self._build_fit_tab()
        self._build_help_tab()
        self._ensure_button_tooltips()
        self._tune_tables_compact()
        # Этап 08 (UXP-7, контур 1, вердикт 08 §3.2): статический
        # нормализующий проход по тултипам ВСЕХ дочерних виджетов — после
        # _ensure_button_tooltips, чтобы автохвосты кнопок тоже нормализовались.
        self._normalize_static_tooltips()

        if bridge is not None:
            bridge.sync_finished.connect(self._on_sync_finished)
            bridge.sync_started.connect(self._on_sync_started)
        self._bg_timer = QTimer(self)
        self._bg_timer.setInterval(60_000)
        self._bg_timer.timeout.connect(self._bg_tick)
        self._bg_timer.start()
        self._update_bg_status()
        self._update_age_banner()

        self._load_filters()
        self._load_settings_tab()
        self._update_economy_mode_label()
        # Контекст планировщика авто-синка региона (вердикт 03 §3.3): окно
        # пушит его в bridge.region_planner из UI-событий; начальный пуш —
        # здесь (после восстановления вкладок).
        self._push_region_planner_context()
        self._last_journal_key = None
        # Кэш позиции из журнала для среза оверлея (вердикт 06 §7 B6):
        # обновляется ТОЛЬКО существующим тиком _poll_journal_location —
        # билдер снимка нового файлового I/O не делает.
        self._journal_loc = None
        self._journal_timer = QTimer(self)
        self._journal_timer.setInterval(15_000)
        self._journal_timer.timeout.connect(self._poll_journal_location)
        self._recalc_timer = QTimer(self)
        self._recalc_timer.setSingleShot(True)
        self._recalc_timer.setInterval(700)
        self._recalc_timer.timeout.connect(self._auto_rerun_filtered)
        self._restore_layout_from_settings()
        from PySide6.QtWidgets import QApplication as _QApp
        if _QApp.instance() is not None:
            _QApp.instance().aboutToQuit.connect(self._save_layout_silent)
            _QApp.instance().aboutToQuit.connect(self._stop_timers_on_quit)
        if getattr(self._settings, "journal_auto_follow", True):
            # Автозаполнение полей позиции из журнала при старте и при каждом
            # фактическом перелёте/посадке в игре (только локальный файл лога).
            self._poll_journal_location()
            self._journal_timer.start()
        # Активный маршрут (вердикт 03 §4.8): честное восстановление при
        # старте — журнал подтверждает → панель; не подтверждает → строка +
        # кнопка сброса (авто-очистка молча запрещена).
        self._restore_active_route()
        self._refresh_game_fuel_label()
        self.tabs.currentChanged.connect(self._on_main_tab_changed)
        if data is None:
            self._set_error("Данные недоступны: выполните синхронизацию "
                            "(кнопка «Синхронизировать данные» или вкладка "
                            "«Синхронизация»).")

    # ------------------------------------------------------------------ search

    def _build_search_tab(self):
        # Внутренняя прокрутка внутри вкладки «Поиск контрактов» — тот же
        # приём, что у вкладки «Настройки»: при высоте окна 760 px контент
        # страницы выше вьюпорта, и без прокрутки многострочные подсказки
        # панели «От текущей точки» вертикально сжимались в обрезанную строку
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        inner = QWidget()
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        root = QVBoxLayout(inner)

        # Явное предупреждение возраста канон-экономики >24 ч (спека §6.4):
        # немодалный баннер + кнопка синка (запуск поиска не блокируется)
        self._econ_warn_bar = QWidget()
        warn_layout = QHBoxLayout(self._econ_warn_bar)
        warn_layout.setContentsMargins(0, 0, 0, 0)
        self._econ_warn_label = QLabel("")
        self._econ_warn_label.setWordWrap(True)
        # Этап 08 (U2-3): error-роль из палитры (был инлайн #b00020 —
        # dark-контраст 2.02 на Window)
        self._econ_warn_label.setStyleSheet(
            "color: %s; font-weight: bold;" % _role_colors("error")[0])
        warn_layout.addWidget(self._econ_warn_label, 1)
        self._econ_warn_btn = QPushButton("Синхронизировать экономику")
        self._econ_warn_btn.setToolTip(
            "Запустить фоновое обновление снимка канонической экономики "
            "(корабли/модули не трогает) с последующей пересборкой локальной "
            "базы. Пока идёт синхронизация, поиск продолжает работать по "
            "текущим данным.")
        self._econ_warn_btn.clicked.connect(lambda: self._start_sync("economy"))
        warn_layout.addWidget(self._econ_warn_btn)
        self._econ_warn_bar.setVisible(False)
        root.addWidget(self._econ_warn_bar)

        filters = QGroupBox("Фильтры")
        grid = QGridLayout(filters)
        self.system_combo = QComboBox()
        self.station_combo = QComboBox()
        self.system_combo.currentIndexChanged.connect(self._on_search_system_changed)
        self.station_combo.currentIndexChanged.connect(self._on_station_combo_changed)
        self.ship_combo = QComboBox()
        self.ship_combo.currentIndexChanged.connect(self._on_search_ship_changed)
        self.search_cargo_spin = QSpinBox()
        self.search_cargo_spin.setRange(1, 20000)
        self.search_cargo_spin.setSuffix(" т")
        self.search_cargo_spin.setValue(30)
        self.search_cargo_spin.setToolTip(
            "Фактическая вместимость трюма (с грузовыми модулями) — все расчёты "
            "объёма сделки, прибыли и CR/ч используют это число. По умолчанию "
            "подтягивается из Настроек (или базовый трюм выбранного корабля "
            "из локального каталога). Ручная правка сохраняется в Настройках "
            "и действует также для сложных маршрутов и добычи.")
        self._loading_cargo = False
        self.search_cargo_spin.valueChanged.connect(self._on_search_cargo_changed)
        self.capital_edit = QLineEdit()
        # CR-16/и: капитал — только цифры (иначе «-500000» дал бы пустую
        # выдачу без объяснения, «1 000 000» — «настройки некорректны»)
        self.capital_edit.setValidator(QIntValidator(0, 2_000_000_000))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("петли A→B→A", "loops")
        self.mode_combo.addItem("от станции", "from_station")
        # U12: шаг 1 ч, 0 знаков после запятой — «6 ч» вместо «6,00 ч»
        self.age_edit = QSpinBox()
        self.age_edit.setRange(0, 168)
        self.age_edit.setSingleStep(1)
        self.age_edit.setSuffix(" ч")
        # U6: чекбокс «фильтровать по возрасту» — ВЫКЛЮЧЕН по умолчанию;
        # строки старше порога не скрываются, а помечаются «возможно
        # устарело» (пороги — общие константы trade_engine).
        self.age_check = QCheckBox("фильтровать по возрасту")
        self.strict_stock_chk = QCheckBox("Только в наличии")
        self.strict_stock_chk.setChecked(True)
        self.strict_stock_chk.setToolTip(
            "Включено: покупаем только товары, чей остаток на складе станции "
            "(stock/supply) больше 0. Отсекает позиции с нулевым остатком и "
            "старыми справочными ценами, которые в игре на рынке не продаются.")
        self.strict_demand_chk = QCheckBox("Строгий спрос")
        self.strict_demand_chk.setChecked(False)
        self.strict_demand_chk.setToolTip(
            "По умолчанию выкл. (demand=0 как «не ограничено» — стандартные "
            "данные ED). Включите, чтобы не считать объём бесконечным при "
            "явном нуле спроса: такие сделки отсекаются, неизвестный спрос "
            "(None) по-прежнему не ограничивает объём. Метка «[!]» в колонке "
            "«Товар» — аномальная маржа ≥100 %, проверьте в игре.")
        # Этап 08 (U4-2, арбитраж 2): персист строгих галочек — запись в
        # настройки при ДЕЙСТВИИ пользователя (программная установка в
        # _load_filters под флагом _loading_filters)
        self.strict_stock_chk.toggled.connect(self._on_strict_filter_toggled)
        self.strict_demand_chk.toggled.connect(self._on_strict_filter_toggled)
        # Фича F8 (пакет фич 2026-12-29): фильтр по категории товара +
        # строгая пала корабля. Категории наполняются ИЗ ДАННЫХ каталога
        # (DataLayer.get_commodity_categories — fdev_commodity, не выдуманы);
        # чекбокс по умолчанию ВЫКЛ (прежняя семантика «любая» палы).
        self.search_category_combo = QComboBox()
        self.search_category_combo.addItem("Любая", None)
        self.search_category_combo.setToolTip(
            "Сужать контракты по категории товара (например, Металлы,\n"
            "Потребительские товары). Список — из каталога товаров\n"
            "программы; «Любая» — без фильтра. При активном фильтре\n"
            "товары с неизвестной категорией в выдачу не попадают.")
        self.search_category_combo.currentIndexChanged.connect(
            self._on_search_category_changed)
        self.strict_landing_chk = QCheckBox(
            "Только станции, где садится мой корабль")
        # N1.3 (вечерний batch 2026-12-29, QA-1B §7.5): асимметрия v1/v2
        # описана честно — в v2 палы проверяются движком ВСЕГДА (решение A3
        # trade_engine.py: станции без данных о палах допускаются с
        # предупреждением), галочка влияет только на обычный поиск.
        self.strict_landing_chk.setToolTip(
            "Обычный поиск: оставлять только станции, куда ваш корабль\n"
            "садится по классу палы; станции без данных о палах\n"
            "исключаются. В режиме «От текущей точки» пала корабля\n"
            "проверяется движком всегда — чекбокс там ни на что не\n"
            "влияет; станции без данных о палах там допускаются с\n"
            "предупреждением (кэш региона не всегда их содержит).")
        self.strict_landing_chk.toggled.connect(self._on_strict_landing_toggled)
        self.min_profit_edit = QSpinBox()
        self.min_profit_edit.setRange(0, 2_000_000_000)
        self.min_profit_edit.setSingleStep(10_000)
        self.min_margin_edit = QDoubleSpinBox()
        self.min_margin_edit.setRange(0.0, 1000.0)
        self.min_margin_edit.setSingleStep(0.5)
        self.min_margin_edit.setSuffix(" %")
        self.pad_combo = QComboBox()
        self.pad_combo.addItem("любая", None)
        self.pad_combo.addItem("Small (S)", "S")
        self.pad_combo.addItem("Medium (M)", "M")
        self.pad_combo.addItem("Large (L)", "L")
        # Вердикт 03 §5.3 (дословно; тултипа у комбо не было — добавлен по §4а)
        # F7 (пакет фич 2026-12-29, ревью 09 R9-3/N-1): текст дословен, явные
        # переносы ≤78 симв. — строка 84 симв. давала ~541 px (ориентир ≤540).
        self.pad_combo.setToolTip(
            "Фильтр по размеру посадочной площадки станции (S/M/L). "
            "«любая» — без фильтра:\n"
            "станции с неизвестными размерами площадок допускаются с "
            "предупреждением.\n"
            "При выборе S/M/L станции с неизвестными палами в выдачу не "
            "попадают.")
        self.search_btn = QPushButton("Найти контракты")
        # Этап 08 (U5-5): primary-кнопка экрана поиска (v1 и v2 — один
        # objectName, видны попарно в разных режимах)
        self.search_btn.setObjectName("primarySearchBtn")
        self.search_btn.setStyleSheet(_primary_btn_style())
        # F7 (пакет фич 2026-12-29): «ed.db» -> пользовательский язык; явные
        # переносы строк ≤78 симв. — строка 85 симв. давала ~568 px (ревью 09
        # R9-3/N-1, ориентир ≤540 px): разбита по границам слов.
        self.search_btn.setToolTip(
            "Обычный поиск по локальной базе данных ВНУТРИ выбранной "
            "«Системы игрока»\n(без сети): режим «петли A→B→A» — маршруты "
            "между разными станциями системы;\nрежим «от станции» — рейсы "
            "покупки именно с указанной «Станции игрока».\n"
            "Все расчёты объёма и прибыли — от вашего трюма и капитала.")
        # Вердикт 03 §2.5: НОВЫЙ поиск по команде пользователя сбрасывает
        # фильтр товара (сброс — В КНОПКАХ-обёртках, не внутри run_search:
        # тихий автопересчёт _auto_rerun_filtered фильтр сохраняет)
        self.search_btn.clicked.connect(self._on_search_btn_clicked)
        # U9: настройки — дефолты; кнопка возвращает поля фильтров к ним
        self.reset_btn = QPushButton("Сбросить к настройкам")
        self.reset_btn.setToolTip(
            "Вернуть поля фильтров вкладки (корабль, трюм, система-якорь, "
            "радиус, лимит прыжков, пала станций и др.) к значениям, сохранённым "
            "во вкладке «Настройки». Сам поиск не запускает.")
        self.reset_btn.clicked.connect(self._reset_filters_to_settings)
        # Этап 08 (U4-2, арбитраж 2): отдельная кнопка сброса СТРОГИХ
        # фильтров (раньше «Сбросить к настройкам» их не трогал, и состояние
        # «всегда пусто» было недостижимо из UI)
        self.reset_filters_btn = QPushButton("Сбросить фильтры")
        self.reset_filters_btn.setToolTip(
            "Снять все активные фильтры выдачи: «Только в наличии»,\n"
            "«Строгий спрос», категорию товара («Любая») и строгую палу\n"
            "корабля — и запустить поиск заново в текущем режиме.\n"
            "«Сбросить к настройкам» возвращает значения полей к\n"
            "вкладке «Настройки».")
        self.reset_filters_btn.clicked.connect(self._reset_strict_filters)

        # Вариант A (UX-ревизия 2026-12-27): одна общая группа полей, действующих
        # в ОБОИХ режимах, + переключатель режима + ОДНА видимая панель режима.
        # Все объекты контролов (ship_combo, system_combo и т.д.) те же — внутренние
        # методы поиска run_search / run_region_search не менялись.
        self.search_pos_now_btn = QPushButton("Определить позицию из игры сейчас")
        self.search_pos_now_btn.setToolTip(
            "Прочитать локальные файлы игры (без сети): журнал (система, станция, "
            "событие Loadout — фактический корабль, трюм CargoCapacity с модулями, "
            "дальность прыжка MaxJumpRange) и Status.json (баланс Balance). "
            "Подставит систему, станцию, якорь, корабль, трюм, дальность прыжка и "
            "капитал сразу в эти поля и в Настройки. А ещё поля позиции сами "
            "обновляются при каждом вашем перелёте/посадке (каждые 15 с).")
        self.search_pos_now_btn.clicked.connect(self._apply_full_game_snapshot)
        self.cargo_sell_btn = QPushButton("Продать груз из трюма (Cargo.json)")
        self.cargo_sell_btn.setToolTip(
            "Оценить сбыт УЖЕ ЛЕЖАЩЕГО в вашем трюме груза по файлу Cargo.json: "
            "объём берётся реальный из Cargo.json (а не весь трюм) и ограничивается "
            "спросом рынка покупки. Цена вашей закупки ищется в журнале (события "
            "MarketBuy) — если она найдена, считается чистая прибыль партии; если "
            "нет — честно считается только выручка с подписью. Охват поиска сбыта "
            "берёт радиус (ly) и лимит прыжков из панели «От текущей точки».")
        self.cargo_sell_btn.clicked.connect(self._on_cargo_sell_btn_clicked)
        self.capital_edit.textChanged.connect(self._schedule_recalc_if_ready)

        common_grp = QGroupBox("Ваш корабль и общие фильтры (действуют в любом режиме)")
        cg = QGridLayout(common_grp)
        cg.setVerticalSpacing(4)
        cg.addWidget(QLabel("Корабль"), 0, 0)
        cg.addWidget(self.ship_combo, 0, 1)
        cg.addWidget(QLabel("Трюм с модулями"), 0, 2)
        cg.addWidget(self.search_cargo_spin, 0, 3)
        cg.addWidget(QLabel("Капитал, CR"), 1, 0)
        cg.addWidget(self.capital_edit, 1, 1)
        cg.addWidget(QLabel("Мин. прибыль, CR"), 1, 2)
        cg.addWidget(self.min_profit_edit, 1, 3)
        cg.addWidget(QLabel("Мин. маржа"), 2, 0)
        cg.addWidget(self.min_margin_edit, 2, 1)
        cg.addWidget(QLabel("Макс. возраст данных"), 2, 2)
        age_hbox = QHBoxLayout()
        age_hbox.setContentsMargins(0, 0, 0, 0)
        age_hbox.addWidget(self.age_edit)
        age_hbox.addWidget(self.age_check)
        age_hbox.addStretch()
        cg.addLayout(age_hbox, 2, 3)
        stock_row = QHBoxLayout()
        stock_row.setContentsMargins(0, 0, 0, 0)
        stock_row.addWidget(self.strict_stock_chk)
        stock_row.addWidget(self.strict_demand_chk)
        stock_row.addStretch()
        cg.addLayout(stock_row, 3, 0, 1, 2)
        cg.addWidget(self.search_pos_now_btn, 3, 2, Qt.AlignmentFlag.AlignLeft)
        cg.addWidget(self.cargo_sell_btn, 3, 3, Qt.AlignmentFlag.AlignLeft)
        # A3 (волна 3, компромисс): указатель на карточку дальностей фита —
        # полноценный расчёт по кораблю в блоке поиска отложен (объём/дебаунс)
        self.search_jump_label = QLabel(
            "Дальности прыжка (пустой корабль и полный трюм, [ОЦЕНКА]) — в "
            "расчёте «Энергия и масса: расчёт» вкладки «Оснащение (фит)».")
        self.search_jump_label.setWordWrap(True)
        self.search_jump_label.setStyleSheet(_muted_style())
        cg.addWidget(self.search_jump_label, 4, 0, 1, 4)
        # Фича F8: ряд «Категория товара + строгая пала» (общие фильтры —
        # действуют в обоих режимах поиска)
        f8_row = QHBoxLayout()
        f8_row.setContentsMargins(0, 0, 0, 0)
        f8_row.addWidget(QLabel("Категория товара"))
        f8_row.addWidget(self.search_category_combo)
        f8_row.addWidget(self.strict_landing_chk)
        f8_row.addStretch()
        cg.addLayout(f8_row, 5, 0, 1, 4)
        root.addWidget(common_grp)

        # Строка переключения активного режима поиска
        mode_bar = QWidget()
        mb = QHBoxLayout(mode_bar)
        mb.setContentsMargins(2, 0, 2, 0)
        mb.addWidget(QLabel("Режим поиска:"))
        self.search_mode_region_rb = QRadioButton("От текущей точки (по региону)")
        self.search_mode_region_rb.setToolTip(
            "Показывает панель межзвёздного поиска «От текущей точки» (регион вокруг "
            "системы-якоря, охваты, радиус и прыжки). Кнопка запуска — «Лучшие контракты отсюда».")
        self.search_mode_v1_rb = QRadioButton("В текущей системе (обычный поиск)")
        self.search_mode_v1_rb.setToolTip(
            "Показывает панель обычного поиска по локальной базе данных внутри выбранной "
            "«Системы игрока» (петли между станциями или рейсы от выбранной станции). "
            "Кнопка запуска — «Найти контракты». Работает офлайн без кэша региона.")
        is_reg = (getattr(self._settings, "search_ui_mode", "region") == "region")
        self.search_mode_region_rb.setChecked(is_reg)
        self.search_mode_v1_rb.setChecked(not is_reg)
        mb.addWidget(self.search_mode_region_rb)
        mb.addWidget(self.search_mode_v1_rb)
        mb.addStretch()
        mb.addWidget(self.reset_filters_btn)
        mb.addWidget(self.reset_btn)
        root.addWidget(mode_bar)
        # F-TR-6 (волна 3): честная метка стартового режима — автопоиск при
        # старте всегда обычный (v1, офлайн), даже если в UI выбран
        # региональный режим (иначе результаты выглядят «не из того» места)
        self.mode_note_label = QLabel("")
        self.mode_note_label.setWordWrap(True)
        self.mode_note_label.setStyleSheet(_muted_style())
        root.addWidget(self.mode_note_label)
        # Этап 08 (U4-2): строка активных сужающих фильтров над таблицами
        # (пустая и скрытая, когда обе строгие галочки выключены)
        self.active_filters_label = QLabel("")
        self.active_filters_label.setWordWrap(True)
        self.active_filters_label.setStyleSheet(_amber_note_style())
        root.addWidget(self.active_filters_label)
        self.search_mode_region_rb.toggled.connect(self._on_search_ui_mode_changed)
        self._update_mode_note()
        self._update_active_filters_label()

        # Панель режима «В текущей системе» — только поля v1 и её кнопка запуска
        filters.setTitle(
            "Фильтры текущей системы (офлайн-поиск по локальной базе данных)")
        grid.setVerticalSpacing(4)
        grid.addWidget(QLabel("Система игрока"), 0, 0)
        grid.addWidget(self.system_combo, 0, 1)
        grid.addWidget(QLabel("Станция игрока"), 0, 2)
        grid.addWidget(self.station_combo, 0, 3)
        grid.addWidget(QLabel("Схема поиска"), 1, 0)
        grid.addWidget(self.mode_combo, 1, 1)
        grid.addWidget(QLabel("Класс палы станций"), 1, 2)
        grid.addWidget(self.pad_combo, 1, 3)
        grid.addWidget(self.search_btn, 0, 4, 2, 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        self.filters_group = filters
        root.addWidget(filters)

        # v2 «От текущей точки» (interstellar-spec §4 Q1/Q4): радиус-поиск
        # от системы-якоря. Кнопка v1 «Найти контракты» не тронута — режим v1
        # остаётся доступным параллельно.
        grp_region = QGroupBox("От текущей точки")
        reg = QGridLayout(grp_region)
        self.region_anchor_combo = QComboBox()
        self.region_anchor_combo.setEditable(True)
        self.region_anchor_combo.setToolTip(
            "Система-якорь: синхронизированная или ввод вручную")
        # Смена якоря -> проверка покрытия радиуса (§6.3, дебаунс 800 мс)
        self.region_anchor_combo.currentTextChanged.connect(
            self._on_anchor_text_changed)
        self.region_radius_spin = QSpinBox()
        self.region_radius_spin.setRange(
            1, int(sync_service.REGION_MAX_RADIUS_LY))   # максимум 100 ly (Q4)
        self.region_radius_spin.setSuffix(" ly")
        self.region_radius_spin.setValue(self._default_region_radius())
        self.region_radius_spin.setToolTip(
            "Радиус поиска от якоря, ly (максимум %.0f — лимит источника)"
            % sync_service.REGION_MAX_RADIUS_LY)
        self.region_radius_spin.valueChanged.connect(self._update_region_hint)
        # NIT (BD-8): радиус из UI переживает перезапуск — spin ->
        # settings.region_radius_ly; программная установка в _load_filters
        # идёт через blockSignals (срабатывает только изменение пользователем)
        self.region_radius_spin.valueChanged.connect(self._persist_region_radius)
        self.region_radius_spin.valueChanged.connect(
            self._update_region_cache_label)
        self.region_radius_hint = QLabel("")
        self.region_radius_hint.setStyleSheet(_muted_style())
        self.region_search_btn = QPushButton("Лучшие контракты отсюда")
        # Этап 08 (U5-5): primary-кнопка(region-режим) — тот же objectName,
        # что у «Найти контракты» (попарная видимость режимов)
        self.region_search_btn.setObjectName("primarySearchBtn")
        self.region_search_btn.setStyleSheet(_primary_btn_style())
        # F7 (пакет фич 2026-12-29, ревью 09 R9-3/N-1): строка 85 симв. давала
        # ~543 px (ориентир ≤540) — явные переносы ≤78 симв. по границам слов.
        self.region_search_btn.setToolTip(
            "Межзвёздный поиск от якоря, ранжир CR/час. Поведение зависит от "
            "режима\n"
            "экономики («Настройки» → «Поиск маршрутов»): «Быстрый» — сразу "
            "по\n"
            "сохранённым данным + онлайн-проверка лучших предложений;\n"
            "«Только сохранённые данные» — без сети; «Сначала полная "
            "синхронизация\n"
            "региона» — загрузить все системы радиуса перед поиском (долго).")
        self.region_search_btn.clicked.connect(
            self._on_region_search_btn_clicked)
        self.region_use_player_btn = QPushButton("Система игрока")
        self.region_use_player_btn.setToolTip(
            "Подставить в якорь «Систему игрока» из вкладки «Настройки» "
            "без ручного ввода")
        self.region_use_player_btn.clicked.connect(
            self._use_player_system_as_anchor)
        _anchor_lbl = QLabel("Система-якорь")
        # Этап 08 (T3/U3-3): тултип-пояснение единого термина
        _anchor_lbl.setToolTip(
            "Система-якорь — точка отсчёта поиска: система игрока из журнала "
            "или выбранная вручную")
        reg.addWidget(_anchor_lbl, 0, 0)
        reg.addWidget(self.region_anchor_combo, 0, 1)
        reg.addWidget(QLabel("Радиус"), 0, 2)
        reg.addWidget(self.region_radius_spin, 0, 3)
        self.region_from_journal_btn = QPushButton("Из игры")
        self.region_from_journal_btn.setToolTip(
            "Прочитать фактическую систему и станцию из журнала игры "
            "(Journal.*.log) и поставить вашу текущую систему в систему-якорь")
        self.region_from_journal_btn.clicked.connect(
            self._journal_button_on_search)
        reg.addWidget(self.region_use_player_btn, 0, 4)
        reg.addWidget(self.region_from_journal_btn, 0, 5)
        self.region_only_anchor_chk = QCheckBox("Только система якоря")
        # Этап 08 (U4-1, арбитраж 1): значение зеркалируется на вкладку
        # «Синхронизация» (имя контрола поиска сохранено по консенсусу)
        # UX-29 N4 (UX-1 §5): строки ≤78 зн. (явные переносы).
        self.region_only_anchor_chk.setToolTip(
            "Синхронизировать и искать строго внутри одной системы-якоря,\n"
            "без соседних систем (сфера не запрашивается). Кэш хранится\n"
            "отдельно — общий регион не затирается. Значение зеркалируется\n"
            "на вкладку «Синхронизация». Поле «Радиус» гаснет в охватах\n"
            "«Покупка в системе-якоре» и «В текущей системе»; в охватах\n"
            "«В радиусе» и «В пределах N прыжков» радиус остаётся активен.")
        self.region_only_anchor_chk.toggled.connect(
            self._on_search_only_anchor_toggled)
        reg_info = QHBoxLayout()
        reg_info.addWidget(self.region_only_anchor_chk)
        reg_info.addWidget(self.region_radius_hint)
        self.region_market_json_btn = QPushButton("Рынок из игры")
        self.region_market_json_btn.setToolTip(
            "Обновить рынок станции, где вы пришвартованы, прямо из файла игры "
            "Market.json (точные цены и реальный остаток Stock на складе, без "
            "интернета). Предварительно откройте экран рынка в игре — тогда файл "
            "гарантированно свежий. Работает для текущей станции из журнала.")
        self.region_market_json_btn.clicked.connect(self._import_market_from_game)
        reg_info.addStretch()
        reg_info.addWidget(self.region_market_json_btn)
        reg_info.addWidget(self.region_search_btn)
        reg.addLayout(reg_info, 1, 0, 1, 6)
        self.game_pos_label = QLabel(self._initial_game_pos_text())
        # Этап 08 (U2-4): accent из палитры (был инлайн #8fb8d8 — light 1.84)
        self.game_pos_label.setStyleSheet(_accent_style())
        self.game_pos_label.setWordWrap(True)
        # Возраст кэша региона per-system (§6.4 п. «г»): «X из N систем свежи»
        self.region_cache_label = QLabel("")
        self.region_cache_label.setWordWrap(True)
        self.region_cache_label.setStyleSheet(_muted_style())
        # A2 (волна 3): метка кэша региона — тултип источника «синхронизация региона»
        self.region_cache_label.setToolTip(AGE_TIP_REGION)
        # Инвариант 1 (§1.1): режим виден компактно в интерфейсе поиска
        self.economy_mode_label = QLabel("")
        self.economy_mode_label.setWordWrap(True)
        self.economy_mode_label.setStyleSheet(_muted_style())
        reg_labels = QVBoxLayout()
        reg_labels.setContentsMargins(0, 0, 0, 0)
        reg_labels.setSpacing(3)
        reg_labels.addWidget(self.region_cache_label)
        reg_labels.addWidget(self.economy_mode_label)
        reg_labels.addWidget(self.game_pos_label)
        self.game_fuel_label = QLabel("")
        self.game_fuel_label.setWordWrap(True)
        # Этап 08 (U2-7): muted из палитры (был инлайн #9aa4ad — light 2.22)
        self.game_fuel_label.setStyleSheet(_muted_style())
        reg_labels.addWidget(self.game_fuel_label)
        # Панель трекера (вердикт 03 §4.5): строка position-меток —
        # route_status_label (wordwrap) + компактная кнопка «Сбросить
        # маршрут». Вся строка скрыта по умолчанию (0 px); видна только при
        # активном маршруте. Высота таблицы 1366×768 не сдвигается.
        self.route_status_label = QLabel("")
        self.route_status_label.setWordWrap(True)
        self.route_status_label.setStyleSheet(_accent_style())
        self.route_reset_btn = QPushButton("Сбросить маршрут")
        self.route_reset_btn.setToolTip(
            "Завершить отслеживание маршрута. Данные журнала и результаты "
            "поиска не удаляются.")
        self.route_reset_btn.clicked.connect(self._tracker_reset_clicked)
        route_panel = QHBoxLayout()
        route_panel.setContentsMargins(0, 0, 0, 0)
        route_panel.setSpacing(6)
        route_panel.addWidget(self.route_status_label, 1)
        route_panel.addWidget(self.route_reset_btn, 0)
        self.route_panel = QWidget()
        self.route_panel.setLayout(route_panel)
        self.route_panel.setVisible(False)
        reg_labels.addWidget(self.route_panel)
        reg.addLayout(reg_labels, 2, 0, 1, 6)
        self.region_max_hops_spin = QSpinBox()
        self.region_max_hops_spin.setRange(0, 100)
        self.region_max_hops_spin.setSpecialValueText("без лимита")
        self.region_max_hops_spin.setSuffix(" пр.")
        self.region_max_hops_spin.setValue(int(self._settings.max_hops or 0))
        self.region_max_hops_spin.setToolTip(
            "Максимальное число прыжков в ОДНУ сторону от системы-якоря до "
            "станции продажи (при текущей дальности прыжка; hops = ceil(d / "
            "jump_range), для системы якоря = 0). «без лимита» — без фильтра. "
            "В петле туда-обратно перелётов примерно вдвое больше. Радиус в ly "
            "ограничивает расстояние по прямой, но НЕ число прыжков: например, "
            "20 ly при прыжке 8 ly — это 3 прыжка.")
        self.region_max_hops_spin.setValue(int(self._settings.max_hops or 0))
        reg.addWidget(QLabel("Макс. прыжков до цели"), 3, 0)
        reg.addWidget(self.region_max_hops_spin, 3, 1)
        self.region_max_hops_spin.valueChanged.connect(self._schedule_recalc_if_ready)
        self.nav_dest_btn = QPushButton("Якорь = цель навигатора из игры")
        self.nav_dest_btn.setToolTip(
            "Читает файл Status.json → Destination: ставит систему-якорь равной "
            "СИСТЕМЕ, куда вы проложили путь в бортовом навигаторе игры. Систему "
            "находит по точному id64 (Destination.System) в базе/кэшах — если "
            "система неизвестна локально, честно покажет id64, ничего не выдумывая.")
        self.nav_dest_btn.clicked.connect(self._anchor_from_nav_dest)
        reg.addWidget(self.nav_dest_btn, 3, 2, 1, 4, Qt.AlignmentFlag.AlignLeft)
        self.area_mode_combo = QComboBox()
        self.area_mode_combo.addItem(
            "Покупка в системе-якоре (от текущей точки)", "anchor")
        self.area_mode_combo.addItem(
            "В текущей системе (любые станции, не от якоря)", "system")
        self.area_mode_combo.addItem(
            "В радиусе R ly (любые станции области)", "radius")
        self.area_mode_combo.addItem(
            "В пределах N прыжков от точки (любые станции)", "jumps")
        # UXP-8 (вердикт 08 §4): 452 → 439 — снят 1 оценочный оборот
        # («классический»), все числа и условия сохранены.
        self.area_mode_combo.setToolTip(
            "Что считать: «Покупка в системе-якоре» — поиск от "
            "текущей точки (берём товары, которые продаются в якоре). Остальные "
            "три категории ищут ВЫГОДНЫЕ СДЕЛКИ МЕЖДУ ЛЮБЫМИ СТАНЦИЯМИ охвата, "
            "не опираясь на покупки именно в якоре: односторонний рейс «купил "
            "в A → продал в B» без выдуманного обратного плеча. Рейс считается "
            "с вашим трюмом, капиталом, фильтрами наличия/возраста и лимитом "
            "«Макс. прыжков до цели» (для него hops = прыжки между A и B).")
        self.area_jumps_spin = QSpinBox()
        self.area_jumps_spin.setRange(1, 50)
        self.area_jumps_spin.setValue(3)
        self.area_jumps_spin.setSuffix(" пр.")
        self.area_jumps_spin.setToolTip(
            "Размер области охвата в прыжках от системы-якоря (считается по "
            "дальности прыжка из настроек/из игры). Работает для режима «В "
            "пределах N прыжков от точки» внутри загруженного кэша радиуса R ly "
            "(если N×дальность прыжка больше R — увеличьте поле «Радиус» и "
            "синхронизируйте регион).")
        self.area_mode_combo.currentIndexChanged.connect(self._on_area_mode_changed)
        reg.addWidget(QLabel("Охват контрактов"), 4, 0)
        reg.addWidget(self.area_mode_combo, 4, 1, 1, 2)
        reg.addWidget(self.area_jumps_spin, 4, 3)
        # Контракт точки закупки (вердикт 03 §8.2 Б, ГЧ п.3): ЕДИНСТВЕННЫЙ
        # QComboBox «Точка закупки:» в новом ряду под «Охват контрактов»;
        # дубль в «Настройках» НЕ делаем (требование единственности)
        self.buy_point_combo = QComboBox()
        self.buy_point_combo.addItem("Любая станция охвата", "any")
        self.buy_point_combo.addItem("Моя текущая станция (из журнала)",
                                     "my_station")
        # Тултип — финальная строка S3-r2 OI-3a (дословно)
        self.buy_point_combo.setToolTip(
            "Где закупаться: «любая станция охвата» — расчёт по всем "
            "допущенным станциям охвата; «моя текущая станция (по журналу)» "
            "— закупка только там, где вы сейчас пришвартованы по данным "
            "журнала игры. Если станция не найдена в данных — программа "
            "честно предупредит и посчитает по всем станциям охвата.")
        self.buy_point_combo.currentIndexChanged.connect(
            self._on_buy_point_changed)
        reg.addWidget(QLabel("Точка закупки:"), 5, 0)
        reg.addWidget(self.buy_point_combo, 5, 1, 1, 2)
        self.area_hint_label = QLabel("")
        self.area_hint_label.setWordWrap(True)
        self.area_hint_label.setStyleSheet(_muted_style())
        reg.addWidget(self.area_hint_label, 6, 0, 1, 6)
        # Пункт 14 (волна 4): «Куда продать товар» — сбыт выбранного товара
        # в охвате панели (общая machinery с «Продать груз из трюма»)
        reg.addWidget(QLabel("Продать товар"), 7, 0)
        self.sell_commodity_combo = QComboBox()
        self.sell_commodity_combo.setToolTip(
            "Товар для сбыта: груз из трюма (Cargo.json — реальные тонны), "
            "рынок текущей станции (Market.json), рынок системы-якоря "
            "(кэш региона), минералы из вкладки «Добыча». Список "
            "обновляется при построении вкладки, после поиска добычи и "
            "импорта «Рынок из игры».")
        reg.addWidget(self.sell_commodity_combo, 7, 1, 1, 2)
        self.sell_volume_spin = QSpinBox()
        self.sell_volume_spin.setRange(1, 100000)
        self.sell_volume_spin.setValue(1)
        self.sell_volume_spin.setSuffix(" т")
        self.sell_volume_spin.setToolTip(
            "Объём товара для сбыта, т. Для груза из Cargo.json подставляется "
            "реальная тонна этого товара; для товара, которого нет в трюме — "
            "оценка «где продать N тонн» (спрос рынка ограничивает строки).")
        reg.addWidget(self.sell_volume_spin, 7, 3)
        self.sell_go_btn = QPushButton("Куда продать товар")
        self.sell_go_btn.setToolTip(
            "Таблица станций сбыта выбранного товара в охвате панели "
            "(радиус/прыжки «От текущей точки»): цена продажи, CR/т, прыжки "
            "от точки, возраст данных. Точка отсчёта — позиция журнала или "
            "якорь поиска. Результат — на странице результатов (как сбыт "
            "груза из трюма). Офлайн-режим: по сохранённым данным, без сети.")
        self.sell_go_btn.clicked.connect(self._on_sell_go_btn_clicked)
        reg.addWidget(self.sell_go_btn, 7, 4, 1, 2,
                     Qt.AlignmentFlag.AlignLeft)
        self.sell_commodity_combo.currentIndexChanged.connect(
            self._on_sell_commodity_changed)
        self._on_area_mode_changed(0)
        reg.setVerticalSpacing(4)
        self.grp_region_group = grp_region
        root.addWidget(grp_region)
        self._apply_search_ui_mode_visibility()
        # Пункт 14 (волна 4): комбо «Продать товар» наполняется из источников
        self._refresh_sell_commodities()

        # Состояния: busy (loading) / error / empty / results.
        self.states = QStackedWidget()
        busy = QWidget()
        busy_layout = QVBoxLayout(busy)
        busy_layout.addStretch()
        self._busy_label = QLabel("Читаем локальную базу данных…")
        self._busy_label.setAlignment(Qt.AlignCenter)
        busy_layout.addWidget(self._busy_label)
        busy_layout.addStretch()
        self._busy_page = busy

        err = QWidget()
        err_layout = QVBoxLayout(err)
        err_layout.addStretch()
        self._error_label = QLabel("Ошибка загрузки данных")
        self._error_label.setAlignment(Qt.AlignCenter)
        self._error_label.setWordWrap(True)
        err_layout.addWidget(self._error_label)
        err_btn = QPushButton("Синхронизировать данные")
        err_btn.setToolTip(
            "Запустить полную синхронизацию справочников и экономики (корабли, "
            "модули, цены), чтобы заполнить локальную базу данных.")
        err_btn.clicked.connect(lambda: self._start_sync("all"))
        err_layout.addWidget(err_btn, 0, Qt.AlignCenter)
        err_layout.addStretch()
        self._error_page = err

        empty = QWidget()
        empty_layout = QVBoxLayout(empty)
        empty_layout.addStretch()
        self._empty_label = QLabel("Контракты не найдены")
        self._empty_label.setAlignment(Qt.AlignCenter)
        self._empty_label.setWordWrap(True)
        empty_layout.addWidget(self._empty_label)
        # U8: пустой результат — причина И действия рядом: синхронизация
        # систем и снятие фильтра возраста (видимость — по ситуации).
        # F-JT-9(в) (волна 3): сетка вместо одной строки — три длинные кнопки
        # не обрезаются в узком окне (2 строки: синк+возраст, мост по центру)
        empty_btns = QGridLayout()
        empty_btns.setContentsMargins(0, 0, 0, 0)
        empty_btns.setColumnStretch(0, 1)
        empty_btns.setColumnStretch(1, 1)
        self._empty_sync_btn = QPushButton("Синхронизировать экономику/системы")
        self._empty_sync_btn.setToolTip(
            "Запустить загрузку актуальных рыночных данных: если пуст был "
            "обычный поиск — обновит канон-экономику; если пуст «От текущей "
            "точки» — повторит загрузку и поиск региона.")
        # Диспетчер по режиму последнего поиска: v1 — синк экономики,
        # v2 «От текущей точки» — повторить региональный поиск.
        self._empty_sync_btn.clicked.connect(self._empty_sync_clicked)
        empty_btns.addWidget(self._empty_sync_btn, 0, 0,
                             Qt.AlignmentFlag.AlignRight)
        self._empty_age_btn = QPushButton("Снять фильтр возраста")
        self._empty_age_btn.setToolTip(
            "Выключить галочку «фильтровать по возрасту» и сразу повторить "
            "поиск — строки старше порога вернутся в выдачу с пометкой возраста.")
        self._empty_age_btn.clicked.connect(self._clear_age_filter_and_search)
        empty_btns.addWidget(self._empty_age_btn, 0, 1,
                             Qt.AlignmentFlag.AlignLeft)
        # F-JT-1 (06B волна 1, вердикт 01 §1.5): мост к region-кэшу в пустом
        # состоянии hybrid. Показываем ТОЛЬКО когда на диске ЕСТЬ региональный
        # кэш того же якоря/радиуса; возраст кэша — в тултипе (ЧЕСТНЫЙ,
        # region_cache.generated_at). АВТОСМЕНА режима ЗАПРЕЩЕНА — переключение
        # в offline-режим происходит только по явному клику игрока.
        self._empty_bridge_btn = QPushButton(
            "Регион синхронизирован — искать в офлайн-режиме")
        self._empty_bridge_btn.setToolTip(
            "На диске есть региональный кэш этого якоря. Кнопка переключит "
            "режим экономики на «Только сохранённые данные (без сети)» и "
            "повторит поиск по нему — только по вашему клику; автоматически "
            "режим экономики не меняется.")
        self._empty_bridge_btn.setVisible(False)
        self._empty_bridge_btn.clicked.connect(self._empty_region_bridge_clicked)
        empty_btns.addWidget(self._empty_bridge_btn, 1, 0, 1, 2,
                             Qt.AlignmentFlag.AlignCenter)
        empty_layout.addLayout(empty_btns)
        empty_layout.addStretch()
        self._empty_page = empty

        self.results_table = QTableWidget(0, len(RESULT_COLUMNS))
        _set_left_headers(self.results_table, RESULT_COLUMNS, HEADER_HINTS)
        hdr = self.results_table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hdr.setStretchLastSection(False)
        hdr.setMinimumSectionSize(48)
        # Все колонки — Interactive (запрос пользователя: ширину можно двигать
        # у каждой колонки, без Stretch, который перекрывает ручную ширину)
        for col, width in COL_WIDTHS.items():
            self.results_table.setColumnWidth(col, width)
        # U14: номера строк убраны
        self.results_table.verticalHeader().setVisible(False)
        self.results_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows)
        self.results_table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers)
        # U7: детали discoverable — двойной клик, Enter, контекстное меню
        self.results_table.doubleClicked.connect(
            lambda index: self._open_details(index.row()))
        self.results_table.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu)
        self.results_table.customContextMenuRequested.connect(
            self._on_results_context_menu)
        self.results_table.installEventFilter(self)
        # U14/D16: стрелка сортировки на активной колонке — текстовая
        # (дефолтная Qt-стрелка у правого края широкой колонки выглядит
        # как отдельный артефакт); дефолт — CR/час desc
        hdr.setSortIndicatorShown(False)
        self._refresh_sort_headers()
        hdr.sectionClicked.connect(self._on_header_clicked)
        # Вердикт 03 §2.6: страница v1 — обёртка QWidget с рядом быстрого
        # фильтра (постоянная высота ~28-30 px); сравнения
        # `page is self._results_page` продолжают работать
        v1_page = QWidget()
        v1_l = QVBoxLayout(v1_page)
        v1_l.setContentsMargins(0, 0, 0, 0)
        v1_l.addWidget(self._build_commodity_filter_row(self.results_table))
        v1_l.addWidget(self.results_table)
        self._results_page = v1_page

        # Страница результатов v2 «От текущей точки» (межзвёздные контракты;
        # колонки — REGION_COLUMNS; сортировка/детали/контекст — по образцу v1).
        self.region_table = QTableWidget(0, len(REGION_COLUMNS))
        _set_left_headers(self.region_table, REGION_COLUMNS, REGION_HEADER_HINTS)
        rhdr = self.region_table.horizontalHeader()
        rhdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        rhdr.setStretchLastSection(False)
        rhdr.setMinimumSectionSize(48)
        for col, width in REGION_COL_WIDTHS.items():
            self.region_table.setColumnWidth(col, width)
        self.region_table.verticalHeader().setVisible(False)
        self.region_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows)
        self.region_table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers)
        self.region_table.doubleClicked.connect(
            lambda index: self._open_region_details(index.row()))
        self.region_table.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu)
        self.region_table.customContextMenuRequested.connect(
            self._on_region_results_context_menu)
        # ГЧ п.10 (вердикт 03 §8.4 В): Enter в region_table — как двойной клик
        self.region_table.installEventFilter(self)
        rhdr.sectionClicked.connect(self._on_region_header_clicked)
        # Страница результатов v2 — обёртка с поясняющей плашкой (фолбэк на
        # внутрисистемные сделки, если в кэше нет систем, кроме якоря)
        _rp = QWidget()
        _rp_l = QVBoxLayout(_rp)
        _rp_l.setContentsMargins(0, 0, 0, 0)
        # §1.7: немодальная плашка быстрых режимов НАД таблицей (контраст —
        # пары bg/fg _cell_contrast_colors; кнопки — реальные действия)
        self.quick_plate = QWidget()
        _qp_l = QHBoxLayout(self.quick_plate)
        _qp_l.setContentsMargins(6, 4, 6, 4)
        self.quick_plate_label = QLabel("")
        self.quick_plate_label.setWordWrap(True)
        _qp_l.addWidget(self.quick_plate_label, 1)
        # R3-2 (ревью 05): сетка вместо горизонтальной полосы — плашка 3 с
        # 4 кнопками НЕ усечается эллипсисом (замер R3: ~2360 px против
        # окна 1100 px); раскладка — в _show_quick_plate (до 2 колонок)
        self.quick_plate_btns = QGridLayout()
        self.quick_plate_btns.setContentsMargins(0, 0, 0, 0)
        _qp_l.addLayout(self.quick_plate_btns)
        self.quick_plate.setVisible(False)
        _rp_l.addWidget(self.quick_plate)
        self.region_note_label = QLabel("")
        self.region_note_label.setWordWrap(True)
        self.region_note_label.setStyleSheet(_amber_note_style())
        self.region_note_label.setVisible(False)
        _rp_l.addWidget(self.region_note_label)
        # N4-3 (волна 3): индикатор покрытия выдачи — сколько систем выдачи
        # текущей строки имеют свежие цены (порог FRESH_LIMIT_H)
        self.region_coverage_label = QLabel("")
        self.region_coverage_label.setWordWrap(True)
        self.region_coverage_label.setStyleSheet(_muted_style())
        self.region_coverage_label.setVisible(False)
        _rp_l.addWidget(self.region_coverage_label)
        # Вердикт 03 §2.6: новый QHBoxLayout с фильтром товара между
        # region_coverage_label и region_table (строка видна ВСЕГДА)
        _rp_l.addWidget(self._build_commodity_filter_row(self.region_table))
        _rp_l.addWidget(self.region_table)
        self._region_results_page = _rp

        self.states.addWidget(busy)
        self.states.addWidget(err)
        self.states.addWidget(empty)
        self.states.addWidget(self._results_page)
        self.states.addWidget(self._region_results_page)
        self.search_notes_label = QLabel("")
        self.search_notes_label.setWordWrap(True)
        self.search_notes_label.setStyleSheet(_muted_style())
        self.search_notes_label.setToolTip(
            "Пояснения к текущей выдаче: учтённые станции без данных о палах, "
            "реальный охват поиска, скрытые внутрисистемные маршруты и "
            "ограничение закупки вашей станцией.")
        self.search_notes_label.setVisible(False)
        root.addWidget(self.search_notes_label, 0)

        root.addWidget(self.states, 1)

        # U7: постоянная подсказка, как открыть детали расчёта
        # (вердикт 03 §2.6: дописана фраза про быстрый фильтр — основной
        # канал описания — «Помощь», тема 6)
        hint = QLabel("Двойной клик или Enter по строке — формула расчёта; "
                      "правый клик — контекстное меню; Ctrl+F — быстрый "
                      "фильтр по товару.")
        hint.setStyleSheet(_muted_style())
        root.addWidget(hint)
        self.disclaimer = QLabel("")
        self.disclaimer.setWordWrap(True)
        self.disclaimer.setStyleSheet(_muted_style())  # читаемый серый на светлом фоне
        # Permit-ветвь B (вердикт 03 §7.3): одинаковый тултип на обе метки
        self.disclaimer.setToolTip(
            "О разрешениях на вход в системы программа не знает: перед рейсом "
            "сверяйтесь с картой галактики игры. Community-справочник (может "
            "устаревать): https://inara.cz/elite/logbook/78774/")
        root.addWidget(self.disclaimer)
        self._update_disclaimer()
        self.search_tab = page
        # Ctrl+F — фокус+выделение в поле быстрого фильтра (вердикт 03 §2.3):
        # WidgetWithChildrenShortcut с родителем = вкладка «Поиск контрактов»
        # — работает при фокусе в любом месте вкладки и НЕ перехватывается
        # на других вкладках (WindowShortcut/ApplicationShortcut отклонены)
        self._filter_shortcut = QShortcut(QKeySequence.StandardKey.Find, page)
        self._filter_shortcut.setContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._filter_shortcut.activated.connect(self._focus_commodity_filter)
        _ti = self.tabs.addTab(page, "Поиск контрактов")
        # N-10 (вердикт 08 §7.2): тултип вкладки дословно.
        self.tabs.setTabToolTip(_ti, "Поиск контрактов и маршрутов: фильтры, "
                                     "регион, текущая позиция.")

    @Slot()
    def _reset_filters_to_settings(self):
        """U9: поля фильтров вкладки поиска — к значениям из настроек."""
        self.pad_combo.setCurrentIndex(0)
        self._load_filters()

    # ------- Вердикт 03 §2.5: сброс быстрого фильтра товара по КОМАНДЕ
    # нового поиска (точки — кнопки-обёртки; тихий автопересчёт
    # _auto_rerun_filtered вызывает run_search напрямую и фильтр сохраняет)

    @Slot()
    def _on_search_btn_clicked(self):
        self._reset_commodity_filter()
        self.run_search()

    @Slot()
    def _on_region_search_btn_clicked(self):
        self._reset_commodity_filter()
        self.run_region_search()

    @Slot()
    def _on_cargo_sell_btn_clicked(self):
        self._reset_commodity_filter()
        self.run_cargo_sell()

    @Slot()
    def _on_sell_go_btn_clicked(self):
        self._reset_commodity_filter()
        self._sell_commodity_clicked()

    @Slot()
    def _clear_age_filter_and_search(self):
        """U8: действие из пустого состояния — снять фильтр возраста, найти."""
        self.age_check.setChecked(False)
        self.run_search()

    # ------------------------- U4-2 (этап 08): персист строгих фильтров

    @Slot(bool)
    def _on_strict_filter_toggled(self, _checked: bool):
        """Этап 08 (U4-2, арбитраж 2): «Только в наличии»/«Строгий спрос»
        сохраняются в настройки при ДЕЙСТВИИ пользователя; программная
        установка в _load_filters идёт под флагом _loading_filters."""
        if getattr(self, "_loading_filters", False):
            return
        s = self._settings
        s.strict_stock = bool(self.strict_stock_chk.isChecked())
        s.strict_demand = bool(self.strict_demand_chk.isChecked())
        try:
            save_settings(s)
        except Exception:  # noqa: BLE001
            log.warning("Не удалось сохранить строгие фильтры", exc_info=True)
        self._update_active_filters_label()

    # ------------------------- фича F8: категория товара + строгая пала

    @Slot(int)
    def _on_search_category_changed(self, _idx):
        """Фича F8: фильтр категории — персист в настройки при ДЕЙСТВИИ
        пользователя (программная установка в _load_filters под флагом
        _loading_filters, по образцу строгих фильтров U4-2)."""
        if getattr(self, "_loading_filters", False):
            return
        data = self.search_category_combo.currentData()
        self._settings.search_categories = [str(data)] if data else []
        try:
            save_settings(self._settings)
        except Exception:  # noqa: BLE001
            log.warning("Не удалось сохранить фильтр категории товара",
                        exc_info=True)
        self._update_active_filters_label()
        self._schedule_recalc_if_ready()

    @Slot(bool)
    def _on_strict_landing_toggled(self, _checked):
        """Фича F8: строгая пала корабля — персист при действии пользователя."""
        if getattr(self, "_loading_filters", False):
            return
        self._settings.ship_strict_landing = bool(_checked)
        try:
            save_settings(self._settings)
        except Exception:  # noqa: BLE001
            log.warning("Не удалось сохранить фильтр строгой палы",
                        exc_info=True)
        self._update_active_filters_label()
        self._schedule_recalc_if_ready()

    def _populate_search_category_combo(self):
        """Фича F8: комбо категорий из данных каталога (не выдуманный
        список); текущий выбор сохраняется (программная установка — под
        blockSignals, handler персиста не срабатывает)."""
        combo = getattr(self, "search_category_combo", None)
        if combo is None:
            return
        current = combo.currentData()
        was = getattr(self, "_loading_filters", False)
        self._loading_filters = True
        combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem("Любая", None)
            cats: list[str] = []
            if self._data is not None:
                try:
                    cats = [str(c) for c in
                            self._data.get_commodity_categories() if c]
                except Exception:  # noqa: BLE001 — нет данных -> только «Любая»
                    cats = []
            for c in sorted(set(cats)):
                ru = i18n.category_ru(c)
                combo.addItem(("%s (%s)" % (ru, c)) if ru and ru != c else c, c)
            idx = combo.findData(current)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            combo.blockSignals(False)
            self._loading_filters = was

    @Slot()
    def _reset_strict_filters(self):
        """Этап 08 (U4-2) + UX-29 N4 (Р-3.2/UX-1 #2): «Сбросить фильтры»
        снимает ВСЕ сужающие фильтры, которые перечисляет строка
        «Активные фильтры»: две строгие галочки, категорию товара (F8 —
        в «Любая») и строгую палу (F8 — выкл), затем перезапускает поиск
        в текущем режиме."""
        self.strict_stock_chk.setChecked(False)
        self.strict_demand_chk.setChecked(False)
        combo = getattr(self, "search_category_combo", None)
        if combo is not None and combo.currentIndex() != 0:
            combo.setCurrentIndex(0)  # «Любая» (data=None)
        if getattr(self, "strict_landing_chk", None) is not None:
            self.strict_landing_chk.setChecked(False)
        if self.search_mode_region_rb.isChecked():
            self.run_region_search()
        else:
            self.run_search()

    def _update_active_filters_label(self):
        """Этап 08 (U4-2): строка активных сужающих фильтров над таблицами;
        когда обе галочки выключены — строка пуста и скрыта."""
        lbl = getattr(self, "active_filters_label", None)
        if lbl is None:
            return
        parts = []
        if self.strict_stock_chk.isChecked():
            parts.append("только в наличии")
        if self.strict_demand_chk.isChecked():
            parts.append("строгий спрос")
        # Фича F8: активный фильтр категории / строгая пала корабля.
        # UX-29 N4 (Р-4/UX-1 #4): категория — русским именем (i18n-цепочка
        # та же, что в комбо: «Металлы (Metals)»), а не сырым кодом.
        cat_sel = (self.search_category_combo.currentData()
                   if hasattr(self, "search_category_combo") else None)
        if cat_sel:
            ru = i18n.category_ru(str(cat_sel))
            name = ("%s (%s)" % (ru, cat_sel)) if ru and ru != str(cat_sel) \
                else str(cat_sel)
            parts.append("категория: %s" % name)
        # UX-29 N4 (UX-2 С3/Р-3.3): в режиме «От текущей точки (по региону)»
        # чекбокс строгой палы ни на что не влияет (движок палы проверяет
        # ВСЕГДА) — в строку активных фильтров он не выводится.
        region_mode = (getattr(self, "search_mode_region_rb", None) is not None
                       and self.search_mode_region_rb.isChecked())
        if (getattr(self, "strict_landing_chk", None) is not None
                and self.strict_landing_chk.isChecked() and not region_mode):
            parts.append("только палы моего корабля")
        if parts:
            lbl.setText("Активные фильтры: %s" % "; ".join(parts))
            lbl.setVisible(True)
        else:
            lbl.setText("")
            lbl.setVisible(False)

    # ------------------------------------------------- v2 «от текущей точки»

    def _default_region_radius(self) -> int:
        """Дефолт радиуса: settings.region_radius_ly, иначе 2×jump_range_ly
        (решение Q4: дефолт 2 прыжка; clamp 1..100 — лимит источника)."""
        s = self._settings
        value = s.region_radius_ly
        if value is None:
            value = int(round(2 * float(s.jump_range_ly)))
        return max(1, min(int(sync_service.REGION_MAX_RADIUS_LY), int(value)))

    def _update_region_hint(self, _=None):
        """Подсказка «≈ N прыжков» при текущем радиусе и дальности прыжка."""
        jr = float(self._settings.jump_range_ly)
        r = float(self.region_radius_spin.value())
        if jr <= 0:
            self.region_radius_hint.setText("")
            return
        hops = math.ceil(r / jr)
        self.region_radius_hint.setText(
            "≈ %s при дальности прыжка %.1f ly"
            % (plural(hops, "прыжок", "прыжка", "прыжков"), jr))

    @Slot(int)
    def _persist_region_radius(self, value: int):
        """NIT (BD-8): радиус региона из UI -> settings.region_radius_ly —
        значение переживает перезапуск. Сюда попадают ТОЛЬКО изменения
        пользователем (программная установка в _load_filters заблокирована
        blockSignals)."""
        self._settings.region_radius_ly = int(value)
        try:
            save_settings(self._settings)
        except OSError as exc:
            log.warning("region_radius_ly: настройки не сохранены: %s", exc)
        # Контекст авто-синка: радиус входит в отсчёт возраста кэша якоря
        self._push_region_planner_context()

    def _effective_cargo_for_current_ship(self) -> int:
        s = self._settings
        if s.cargo_capacity_t is not None and float(s.cargo_capacity_t) > 0:
            return max(1, int(round(float(s.cargo_capacity_t))))
        ship = self.ship_combo.currentData() if hasattr(self, "ship_combo") else None
        base = getattr(ship, "cargo_max_t", None) or 30
        return max(1, int(base))

    def _sync_cargo_spins_from_settings(self):
        """Подтягивает трюм из настроек (или базу корабля) в панели поиска и
        добычи БЕЗ срабатывания обработчиков valueChanged."""
        val = self._effective_cargo_for_current_ship()
        self._loading_cargo = True
        try:
            self.search_cargo_spin.setValue(val)
            if hasattr(self, "mining_cargo_spin"):
                self.mining_cargo_spin.setValue(float(val))
        finally:
            self._loading_cargo = False

    def _save_cargo_capacity(self, value: float):
        self._settings.cargo_capacity_t = float(value) if value and value > 0 else None
        try:
            save_settings(self._settings)
        except OSError as exc:
            log.warning("cargo_capacity_t: настройки не сохранены: %s", exc)
        self._schedule_recalc_if_ready()

    def _on_search_ship_changed(self, _idx):
        if self._loading_filters or self._loading_cargo:
            return
        # Сменили корабль — трюм становится базовым нового корабля, пока
        # пользователь снова не задаст свой объём с модулями.
        self._save_cargo_capacity(0)
        self._sync_cargo_spins_from_settings()

    def _on_search_cargo_changed(self, value: int):
        if self._loading_cargo or value <= 0:
            return
        self._loading_cargo = True
        try:
            if hasattr(self, "mining_cargo_spin"):
                self.mining_cargo_spin.setValue(float(value))
        finally:
            self._loading_cargo = False
        self._save_cargo_capacity(value)
        self._schedule_recalc_if_ready()

    def _on_mining_cargo_changed(self, value: float):
        if self._loading_cargo or value <= 0:
            return
        self._loading_cargo = True
        try:
            self.search_cargo_spin.setValue(int(round(value)))
        finally:
            self._loading_cargo = False
        self._save_cargo_capacity(value)
        self._schedule_recalc_if_ready()

    def _confirm_region_reload(self, anchor: str, radius: float) -> bool:
        """Q4b (interstellar-spec §4, решение 2026-12-27): радиус >
        REGION_CONFIRM_LY — подтверждение с оценкой догрузки, когда кэш не
        свежий. Общая логика для радиус-поиска и синка региона из трея
        (GA-1 2026-12-27).

        BD-4 (ревью night-16): оценка ЛЁГКАЯ — sync_service.region_cache_head
        / region_cache_fresh читают только голову файла (regex по meta),
        UI-поток НЕ парсит гигабайтные/десятки МБ JSON кэша.
        True — можно запускать догрузку/поиск."""
        if radius <= sync_service.REGION_CONFIRM_LY:
            return True
        if sync_service.region_cache_fresh(anchor, radius):
            return True
        n, sec = sync_service.estimate_region_load(anchor, radius)
        answer = QMessageBox.question(
            self, "Догрузка региона",
            "Радиус %g ly превышает порог подтверждения (%.0f ly).\n"
            "Оценка догрузки региона «%s»: ≈ %s за ≈ %.0f мин (~%.1f с "
            "на систему; оценка по предыдущему кэшу или плотности "
            "систем). Кэш сохраняется на 6 ч — повторные поиски пойдут "
            "без сети.\n\nДогрузить регион?"
            % (radius, sync_service.REGION_CONFIRM_LY, anchor,
               plural(n, "система", "системы", "систем"), sec / 60.0,
               sync_service.REGION_SEC_PER_SYSTEM),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    @Slot()
    def run_region_search(self, skip_coverage: bool = False):
        """v2 «Лучшие контракты от текущей точки» (interstellar-spec §4):
        проверка покрытия радиуса (§6.3: зонд-воркер + диалог только при
        stale/missing) -> подтверждение Q4b -> кэш региона (TTL 6 ч,
        подпроцесс fetch_region при необходимости) -> find_interstellar_offers
        + rank_interstellar_offers. Воркеры — QThreadPool; фильтры вкладки
        общие с v1 (возраст/прибыль/маржа/запрещёнки/категории/капитал/корабль).
        skip_coverage=True — зонд уже пройден (кнопка «Всё равно искать»
        в диалоге покрытия из контекста смены якоря)."""
        if self._region_running:
            return
        anchor = self.region_anchor_combo.currentText().strip()
        if not anchor:
            QMessageBox.warning(self, "Поиск от текущей точки",
                                "Укажите систему-якорь: выберите из списка "
                                "или введите название.")
            return
        radius = float(self.region_radius_spin.value())
        only_anchor = self.region_only_anchor_chk.isChecked()
        if not only_anchor and (radius <= 0
                                or radius > sync_service.REGION_MAX_RADIUS_LY):
            QMessageBox.warning(
                self, "Поиск от текущей точки",
                "Радиус должен быть в пределах 1–%.0f ly."
                % sync_service.REGION_MAX_RADIUS_LY)
            return
        if self._data is None:
            self._set_error("Данные недоступны: выполните синхронизацию.")
            return
        ship = self.ship_combo.currentData()
        if ship is None:
            self._set_error("Корабль не выбран — уточните данные (вкладка "
                            "«Синхронизация»).")
            return
        # §1.5: ветвление «режим × экран» — в быстрых режимах поиск НЕ
        # запускает автоматически долгий fetch_region.py (инвариант 2);
        # зонд покрытия и Q4b-модалка для быстрых режимов пропускаются
        # (N-10, §1.5 п.5). sync_first — текущее поведение без изменений.
        mode = self._economy_mode()
        if mode == "offline":
            self._proceed_offline_search()
            return
        if mode == "hybrid":
            self._proceed_hybrid_search()
            return
        # Q4b (решение 2026-12-27): радиус > 60 ly — подтверждение с оценкой
        # догрузки ПЕРЕД сетевым прогоном (только если кэш не свежий; для
        # режима «только якорь» радиус не применяется).
        if not only_anchor and not self._confirm_region_reload(anchor, radius):
            return
        if not skip_coverage and not only_anchor:
            # §6.3: проверка покрытия перед поиском. Пайплайн считается
            # активным (_region_running=True) на время зонда — повторный
            # клик не дублирует запуск.
            self._coverage_for_search = True
            if self._start_coverage_check(anchor):
                self._region_running = True
                self.region_search_btn.setEnabled(False)
                return
            self._coverage_for_search = False
        self._proceed_region_search()

    def _proceed_region_search(self):
        """Запуск RegionWorker после подтверждений (Q4b + покрытие §6.3):
        cfg из текущих полей формы + busy-состояние."""
        anchor = self.region_anchor_combo.currentText().strip()
        radius = float(self.region_radius_spin.value())
        ship = self.ship_combo.currentData()
        if ship is None:
            self._set_error("Корабль не выбран — уточните данные (вкладка "
                            "«Синхронизация»).")
            return
        age_on = self.age_check.isChecked()
        age_val = float(self.age_edit.value())
        self._last_age_filter = (age_on, age_val)
        age_h = age_val if age_on else None
        try:
            cfg = replace(to_trade_config(replace(
                self._settings,
                ship_name=ship.name,
                capital_cr=int(self.capital_edit.text() or 0),
                max_price_age_h=age_h,
                min_profit_cr=self.min_profit_edit.value(),
                min_margin_pct=self.min_margin_edit.value(),
                horizon_radius_ly=radius,
                max_hops=(int(self.region_max_hops_spin.value())
                          if self.region_max_hops_spin.value() > 0 else None),
            ), ship), strict_demand=self.strict_demand_chk.isChecked(),
            strict_stock=self.strict_stock_chk.isChecked(),
            cargo_max_t=int(self.search_cargo_spin.value()))
            # Контракт точки закупки (вердикт 03 §8.2 Г): побочный эффект
            # to_trade_config (home_station_id=player_station_id) СНЯТ;
            # "my_station" сужает только в воркере — после резолва по
            # кэшу-ИСТОЧНИКУ (имя+система), "any" — без сужения в любом режиме.
            cfg = replace(cfg, home_station_id=None)
        except Exception as exc:  # noqa: BLE001
            self._set_error("Настройки поиска некорректны: %s" % exc)
            return
        self._region_running = True
        # Токен-фикс гонки уведомления (вердикт 03 §5.2 п.2): запуск фиксирует
        # токен; финалы старого поиска с чужим токеном молчат.
        self._search_token += 1
        self._region_search_token = self._search_token
        self._search_t0 = time.monotonic()  # для трей-уведомления о долгом поиске
        self.region_search_btn.setEnabled(False)
        self._busy_label.setText(
            "Загружаем регион «%s» (радиус %g ly) и ищем контракты…"
            % (anchor, radius))
        self.states.setCurrentWidget(self._busy_page)
        area_mode = (self.area_mode_combo.currentData() or "anchor")
        only_anchor = self.region_only_anchor_chk.isChecked()
        self._buy_point_ctx = None
        self._v2_search_ctx = {
            "source": "region_cache", "anchor": anchor, "radius": radius,
            "area_mode": area_mode, "only_anchor": only_anchor,
            "age_on": age_on, "age_val": age_val,
            "min_profit": self.min_profit_edit.value(),
            "min_margin": self.min_margin_edit.value(),
            "mode": self._economy_mode()}
        worker = RegionWorker(
            anchor, radius, cfg,
            only_anchor=only_anchor,
            area_mode=area_mode,
            area_jumps=int(self.area_jumps_spin.value()),
            buy_point_mode=self._buy_point_mode_value())
        worker.finished.connect(self._on_region_search_finished)
        self._active_workers.append(worker)
        worker.finished.connect(lambda *a: self._active_workers.remove(worker))
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().start(worker)

    # ------------------------------------ быстрые режимы экономики (§1.5/§1.7)

    def _economy_mode(self) -> str:
        """Режим из settings ('hybrid'|'offline'|'sync_first'); при мусоре в
        памяти — 'hybrid' (settings валидирует значения на загрузке)."""
        return str(getattr(self._settings, "economy_mode", "hybrid")
                   or "hybrid").lower()

    def _economy_mode_title(self) -> str:
        """Русское название режима (§1.1 — дословно из таблицы вердикта)."""
        return {
            "hybrid": "Быстрый: поиск + онлайн-обновление лучших предложений",
            "offline": "Только сохранённые данные (без сети)",
            "sync_first": "Сначала полная синхронизация региона "
                          "(долго, но самые полные данные)",
        }.get(self._economy_mode(), self._economy_mode())

    def _update_economy_mode_label(self):
        """Инвариант 1 (§1.1): режим виден компактно в интерфейсе поиска."""
        if not hasattr(self, "economy_mode_label"):
            return
        self.economy_mode_label.setText(
            "Режим экономики: %s. Изменить: «Настройки» → «Поиск маршрутов»."
            % self._economy_mode_title())

    def _anchor_coords(self, anchor: str) -> dict | None:
        """Координаты системы-якоря (x/y/z) из ed.db — локальные дистанции
        normalize_loops (арбитраж F: пер-хоп `distance` Spansh НЕ
        используется). None — координат нет (фикция-заглушка 0/0/0)."""
        if not anchor or self._data is None:
            return None
        try:
            systems = self._data.get_systems()
        except DataLayerError:
            return None
        for s in systems or []:
            if str(getattr(s, "name", "")).lower() == anchor.lower():
                x, y, z = (getattr(s, "x", None), getattr(s, "y", None),
                           getattr(s, "z", None))
                if x is None or y is None or z is None:
                    return None
                if float(x) == 0.0 and float(y) == 0.0 and float(z) == 0.0:
                    return None  # фикция-заглушка синка (data_layer)
                return {"x": float(x), "y": float(y), "z": float(z)}
        return None

    def _fast_age_note_text(self, max_age_h: float | None,
                            unknown_n: int) -> str:
        """§1.7 фаза 0 — серая метка «Сохранённые данные, возраст до X ч»
        (возраст по ЧЕСТНОМУ price_ts рынка, инвариант 4)."""
        base = "Сохранённые данные, возраст до %s" % _fmt_age_hours(max_age_h)
        if unknown_n:
            base += ("; у %s время рынка неизвестно"
                     % plural(unknown_n, "станция", "станции", "станций"))
        return base

    def _show_quick_plate(self, kind: str, text: str,
                          buttons: list | None = None):
        """§1.7: немодальная плашка НАД таблицей региона; контраст строго
        через пары bg/fg (_cell_contrast_colors); кнопки — реальные действия."""
        if not hasattr(self, "quick_plate"):
            return
        bg, fg = _cell_contrast_colors(kind)
        self.quick_plate.setStyleSheet(
            "background-color: %s;" % bg.name(QColor.HexRgb))
        self.quick_plate_label.setText(text)
        self.quick_plate_label.setStyleSheet(
            "color: %s;" % fg.name(QColor.HexRgb))
        while self.quick_plate_btns.count():
            item = self.quick_plate_btns.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        # R3-2: до 2 колонок (3+ кнопок — два ряда; 1-2 — одна полоса, как
        # раньше). Кнопка — кортеж (text, slot) или (text, slot, tooltip):
        # явный тултип для коротких подписей плашки 3.
        btns = list(buttons or [])
        cols = 2 if len(btns) > 2 else max(1, len(btns))
        for i, spec in enumerate(btns):
            btn_text, slot = spec[0], spec[1]
            tip = spec[2] if len(spec) > 2 else _plate_btn_tooltip(btn_text)
            btn = QPushButton(btn_text)
            # QA-A N-1: непустые русские тултипы динамических кнопок плашек;
            # QA-круг 1 N-1-new (план 08 §1.3): через обёртку нормализатора.
            set_widget_tooltip(btn, tip or _plate_btn_tooltip(btn_text))
            btn.clicked.connect(slot)
            self.quick_plate_btns.addWidget(btn, i // cols, i % cols)
        self.quick_plate.setVisible(True)

    def _hide_quick_plate(self):
        if hasattr(self, "quick_plate"):
            self.quick_plate.setVisible(False)

    def _proceed_offline_search(self):
        """§1.5 offline: 0 сетевых подпроцессов (инвариант 0) — чтение
        ТОЛЬКО с диска (load_region_cache_any, без TTL-прогона fetch_region);
        зонд покрытия НЕ запускается (N-10), Q4b-модалки нет.
        R1-P2-1 (ревью 05): чтение диска — в потоке воркера; UI-поток без
        тяжёлого парсинга (кэш региона — десятки МБ)."""
        anchor = self.region_anchor_combo.currentText().strip()
        radius = float(self.region_radius_spin.value())
        only_anchor = self.region_only_anchor_chk.isChecked()
        cfg = self._v2_cfg_from_form(radius)
        if cfg is None:
            self._set_error("Корабль не выбран — уточните данные (вкладка "
                            "«Синхронизация»).")
            return
        self._quick_seq += 1
        seq = self._quick_seq
        self._quick_mode_snapshot = "offline"
        self._hide_quick_plate()
        # R1-P2-1: флаг поднят СИНХРОННО до старта воркера — кнопка
        # заблокирована сразу, восстановление — в обработчиках (инвариант 6)
        self._region_running = True
        self.region_search_btn.setEnabled(False)  # восстановление ВСЕГДА в обработчике (инвариант 6)
        # Токен-фикс гонки уведомления (вердикт 03 §5.2 п.4): токен фиксируется
        # при запуске; финалы старого поиска с чужим токеном молчат.
        self._search_token += 1
        self._quick_token = self._search_token
        self._search_t0 = time.monotonic()  # для трей-уведомления о долгом поиске
        area_mode = self.area_mode_combo.currentData() or "anchor"
        area_jumps = int(self.area_jumps_spin.value())
        self._buy_point_ctx = None
        self._v2_search_ctx = {
            "source": "region_cache", "anchor": anchor, "radius": radius,
            "area_mode": area_mode, "only_anchor": only_anchor,
            "age_on": self.age_check.isChecked(),
            "age_val": float(self.age_edit.value()),
            "min_profit": self.min_profit_edit.value(),
            "min_margin": self.min_margin_edit.value(),
            "mode": self._economy_mode()}
        self._offline_read_ctx = {"anchor": anchor, "radius": radius,
                                  "only_anchor": only_anchor, "cfg": cfg,
                                  "area_mode": area_mode,
                                  "area_jumps": area_jumps}
        worker = RegionCacheReadWorker("offline", anchor, radius,
                                       only_anchor=only_anchor, seq=seq)
        worker.finished.connect(self._on_offline_cache_read)
        self._active_workers.append(worker)
        worker.finished.connect(lambda *a: self._active_workers.remove(worker))
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().start(worker)

    @Slot(object)
    def _on_offline_cache_read(self, result):
        """R1-P2-1: результат чтения offline-кэша с диска — пустое состояние
        N-12 или расчёт через FastLocalWorker. Sequence-guard (R2)."""
        if int(result.get("seq", 0)) != self._quick_seq:
            return  # устаревший результат — отброс (R2)
        ctx = self._offline_read_ctx
        anchor = ctx["anchor"]
        radius = ctx["radius"]
        only_anchor = ctx["only_anchor"]
        cfg = ctx["cfg"]
        cache = result.get("cache")
        if cache is None:
            # N-12 (§1.7): честное пустое состояние + мост к ручному синку
            self._region_running = False
            self.region_search_btn.setEnabled(True)  # инвариант 6: ВСЕГДА
            self._region_offers = []
            self.region_table.setRowCount(0)
            self._set_search_notes([])
            self._empty_mode = "region_thin"
            if self._region_cache_corrupt(anchor, radius, only_anchor):
                # F-JT-8: битый кэш — статус о повреждении, НЕ «не
                # синхронизирован»
                self._empty_label.setText(
                    "Кэш региона «%s» повреждён — файл кэша не читается.\n"
                    "Перезапустите синхронизацию региона (вкладка "
                    "«Синхронизация»)." % anchor)
            else:
                self._empty_label.setText(
                    "Нет сохранённых данных: режим экономики «Только "
                    "сохранённые данные (без сети)» — регион «%s» ещё не "
                    "синхронизирован.\n"
                    "Нажмите «Синхронизировать регион» (или «Экономика от "
                    "текущей точки») на вкладке «Синхронизация», затем "
                    "повторите поиск." % anchor)
            self._empty_age_btn.setVisible(False)
            self._empty_bridge_btn.setVisible(False)
            self._empty_sync_btn.setText("Синхронизировать регион «%s»" % anchor)
            self.states.setCurrentWidget(self._empty_page)
            # SEARCH_DONE при N=0 (вердикт 03 §8.5): ранний return до
            # логирования — строка пишется здесь; reason=no_cache.
            self._log_search_done(self._v2_search_ctx, 0, reason="no_cache")
            # Офлайн-уведомление ВКЛ (вердикт 03 §5.2 п.8): та же цена строки,
            # что у региона/гибрида — окно могло быть свёрнуто в трей.
            self._notify_long_search_finished("сохранённых данных нет",
                                              token=self._quick_token)
            return
        # F-TR-2 (06B волна 1): offline-поиск сохраняет прочитанный кэш в
        # _last_region — дебаунс-пересчёт фильтров работает по нему (раньше
        # сразу после offline-поиска срабатывала ветка «кэш недоступен» и
        # честная метка возраста ЗАМЕНЯЛась на «пересчёт невозможен»)
        self._last_region = {"anchor": anchor, "radius": radius,
                             "cache": cache}
        self._quick_age_note = self._offline_age_note(anchor, radius,
                                                      only_anchor)
        worker = FastLocalWorker(cache, anchor, radius, cfg,
                                 only_anchor=only_anchor,
                                 area_mode=ctx.get("area_mode") or "anchor",
                                 area_jumps=int(ctx.get("area_jumps") or 3),
                                 seq=self._quick_seq,
                                 buy_point_mode=self._buy_point_mode_value())
        worker.finished.connect(self._on_fast_local_finished)
        self._active_workers.append(worker)
        worker.finished.connect(lambda *a: self._active_workers.remove(worker))
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().start(worker)

    def _offline_age_note(self, anchor: str, radius: float,
                          only_anchor: bool) -> str:
        try:
            age_h = sync_service.region_cache_age_hours(anchor, radius,
                                                        only_anchor)
        except Exception:  # noqa: BLE001 — возраст не критичен
            age_h = None
        if age_h is None:
            return "Показаны сохранённые данные региона (возраст неизвестен)."
        # fmt_hours уже содержит «назад» («30.0 дн назад») — второй «назад»
        # не добавляем (этап 08, T5: «синк» → «синхронизация»)
        return ("Показаны сохранённые данные региона, синхронизация %s."
                % fmt_hours(age_h))

    # Запрос пользователя 2026-12-28: трей-уведомление, когда ДОЛГИЙ поиск
    # (регион/гибрид) завершён — окно может быть свёрнуто в трей. Быстрые
    # поиски (< SEARCH_NOTIFY_MIN_S) уведомление не дают.
    SEARCH_NOTIFY_MIN_S = 5.0

    def _notify_long_search_finished(self, summary: str,
                                     token: int | None = None):
        """Баллун в трей по завершении поиска: _search_t0 ставится в начале
        _proceed_region_search/_proceed_hybrid_search/_proceed_offline_search;
        уведомление только если прошло не меньше SEARCH_NOTIFY_MIN_S секунд.
        Маркер сбрасывается (повторный вызов в том же поиске молчит).
        Токен-фикс гонки (вердикт 03 §5.2 п.5): при несовпадении токена с
        ТЕКУЩИМ поиском — молча выход ДО чтения/сброса маркера нового поиска
        (старый финал не гасит маркер и не шлёт чужой баллун)."""
        if token is not None and int(token) != int(self._search_token):
            return
        t0 = getattr(self, "_search_t0", None)
        self._search_t0 = None
        if t0 is None:
            return
        secs = int(time.monotonic() - t0)
        if secs < self.SEARCH_NOTIFY_MIN_S:
            return
        self.region_tray_message.emit(
            "Поиск завершён", "%s (%d с)." % (summary, secs))

    def _proceed_hybrid_search(self):
        """§1.7 hybrid: фаза 0 — мгновенный рендер сохранённых данных
        (fast_* через нормализатор; busy-страница НЕ используется); фаза 1 —
        метка онлайн-проверки (QuickCheckWorker). Долгий fetch_region.py НЕ
        запускается (инвариант 2); зонд покрытия пропускается (N-10, §1.5
        п.5: модалка поверх обещания фазы 0 недопустима).

        FIX-1 (§1.9, TTL quick_check_ttl_min): TTL-шлюз онлайн-перепроверки —
        если по якорю ЕСТЬ свежие fast-данные (скачанные в пределах TTL,
        cache_db.find_fresh_fast_system по fetched_at) и фаза 0 их отдала,
        повторный поиск работает БЕЗ сетевых вызовов (мгновенная выдача
        кэша); онлайн-слой — накладные расходы только при
        устаревших/отсутствующих данных (§1.9 «спасение» периферии).

        R1-P2-1 (ревью 05): чтение фазы 0 с диска (load_fast_region_cache —
        без LIMIT) выполняется в потоке воркера; UI-поток без тяжёлого
        парсинга."""
        anchor = self.region_anchor_combo.currentText().strip()
        radius = float(self.region_radius_spin.value())
        only_anchor = self.region_only_anchor_chk.isChecked()
        cfg = self._v2_cfg_from_form(radius)
        if cfg is None:
            self._set_error("Корабль не выбран — уточните данные (вкладка "
                            "«Синхронизация»).")
            return
        self._quick_seq += 1
        seq = self._quick_seq
        self._quick_mode_snapshot = self._economy_mode()
        self._quick_anchor_coords = self._anchor_coords(anchor)
        self._region_running = True
        self._search_t0 = time.monotonic()  # для трей-уведомления о долгом поиске
        # Токен-фикс гонки уведомления (вердикт 03 §5.2 п.3): токен фиксируется
        # при запуске; финалы старого поиска с чужим токеном молчат.
        self._search_token += 1
        self._quick_token = self._search_token
        self.region_search_btn.setEnabled(False)  # восстановление ВСЕГДА в обработчиках (инвариант 6)
        self._hide_quick_plate()
        self._quick_last = None
        area_mode = self.area_mode_combo.currentData() or "anchor"
        area_jumps = int(self.area_jumps_spin.value())
        self._buy_point_ctx = None
        self._v2_search_ctx = {
            "source": "fast_cache", "anchor": anchor, "radius": radius,
            "area_mode": area_mode, "only_anchor": only_anchor,
            "age_on": self.age_check.isChecked(),
            "age_val": float(self.age_edit.value()),
            "min_profit": self.min_profit_edit.value(),
            "min_margin": self.min_margin_edit.value(),
            "mode": self._economy_mode()}
        # Фаза 0 — нормализатор fast_* (чтение диска, без сети); R1-P2-1:
        # чтение — в RegionCacheReadWorker, обработчик — _on_hybrid_cache_read
        max_age_h = (float(self.age_edit.value())
                     if self.age_check.isChecked() else None)
        ttl_s = quick_check.fast_ttl_s(self._settings)  # только настройки, без IO
        self._hybrid_read_ctx = {"anchor": anchor, "radius": radius,
                                 "only_anchor": only_anchor, "cfg": cfg,
                                 "area_mode": area_mode,
                                 "area_jumps": area_jumps, "ttl_s": ttl_s,
                                 "token": self._quick_token}
        worker = RegionCacheReadWorker("fast", anchor, radius,
                                       only_anchor=only_anchor,
                                       max_age_h=max_age_h, ttl_s=ttl_s,
                                       seq=seq)
        worker.finished.connect(self._on_hybrid_cache_read)
        self._active_workers.append(worker)
        worker.finished.connect(lambda *a: self._active_workers.remove(worker))
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().start(worker)

    @Slot(object)
    def _on_hybrid_cache_read(self, result):
        """R1-P2-1: результат чтения fast-кэша фазы 0 hybrid — рендер
        сохранённых данных, TTL-шлюз, фаза 1 (QuickCheckWorker).
        Sequence-guard (R2)."""
        if int(result.get("seq", 0)) != self._quick_seq:
            return  # устаревший результат — отброс (R2)
        ctx = self._hybrid_read_ctx
        anchor = ctx["anchor"]
        radius = ctx["radius"]
        only_anchor = ctx["only_anchor"]
        cfg = ctx["cfg"]
        area_mode = ctx["area_mode"]
        area_jumps = ctx["area_jumps"]
        ttl_s = ctx["ttl_s"]
        cache = result.get("cache")
        overall_age_h = result.get("age_h")
        unknown_n = int(result.get("unknown_n") or 0)
        self._quick_age_note = self._fast_age_note_text(overall_age_h,
                                                        unknown_n)
        # FIX-1: TTL-шлюз — свежесть fast-данных по якорю (fetched_at <= TTL)
        fresh = result.get("fresh")
        ttl_skip_online = cache is not None and fresh is not None
        if ttl_skip_online:
            ttl_min = max(1, int(round(ttl_s / 60.0)))
            due_txt = "—"
            fdt = _parse_iso(str(fresh.get("fetched_at") or ""))
            if fdt is not None:
                age_min = max(0.0, (datetime.now(timezone.utc)
                                    - fdt).total_seconds() / 60.0)
                due_txt = "%d мин" % max(0, int(round(ttl_min - age_min)))
            # Вердикт 05 §4.1: сырое имя поля убрано из пользовательского
            # текста — «интервал повторной онлайн-проверки».
            self._quick_age_note += (
                "\nБез сети: онлайн-проверка выполнялась в пределах %d мин "
                "(интервал повторной онлайн-проверки) — следующая доступна "
                "примерно через %s." % (ttl_min, due_txt))
        if cache is not None:
            self._last_region = {"anchor": anchor, "radius": radius,
                                 "cache": cache}
            self._last_region_params = (anchor, radius)
            worker = FastLocalWorker(cache, anchor, radius, cfg,
                                     only_anchor=only_anchor,
                                     area_mode=area_mode,
                                     area_jumps=area_jumps,
                                     seq=self._quick_seq,
                                     buy_point_mode=self._buy_point_mode_value())
            worker.finished.connect(self._on_fast_local_finished)
            self._active_workers.append(worker)
            worker.finished.connect(
                lambda *a: self._active_workers.remove(worker))
            from PySide6.QtCore import QThreadPool
            QThreadPool.globalInstance().start(worker)
        else:
            # N-12 (§1.7/§1.9): ноль сохранённых данных — честное пустое
            # состояние; онлайн-фаза при этом продолжает работу.
            # F-JT-1 (06B): если на диске ЕСТЬ region-кэш этого якоря —
            # кнопка-мост «искать в офлайн-режиме» (автосмена режима
            # ЗАПРЕЩЕНА, только явный клик).
            self._empty_mode = "region_thin"
            self._empty_label.setText(
                "Сохранённых данных нет — синхронизируйте регион или "
                "дождитесь онлайн-проверки (быстрый режим через несколько "
                "секунд запросит свежие цены у сервера).")
            self._empty_age_btn.setVisible(False)
            self._maybe_show_region_bridge(anchor, radius, only_anchor)
            self._empty_sync_btn.setText("Синхронизировать регион «%s»" % anchor)
            self.states.setCurrentWidget(self._empty_page)
        # Фаза 1 — онлайн-проверка: метка вместо busy-страницы (§1.7).
        # FIX-1: в пределах TTL с данными на руках — подпроцесс НЕ
        # запускается (0 сетевых вызовов, §1.9).
        if ttl_skip_online:
            self._quick_running = False
            log.info("Hybrid «%s»: TTL-шлюз — онлайн-пропуск (данные свежи "
                     "<= %g c), поиск по сохранённым данным", anchor, ttl_s)
            self._notify_long_search_finished(
                "Поиск завершён (сохранённые данные)",
                token=ctx.get("token"))
            return
        self._quick_running = True
        self._activity_start("quick",
                             "Быстрая проверка цен «%s»… до 30 сек" % anchor)
        self._quick_activity_seq = self._quick_seq   # FIX-09-1: владелец записи «quick»
        # ВАЖНО: отдельное имя — лямбда-удалитель захватывает ЯЧЕЙКУ переменной,
        # общее имя для двух воркеров склеила бы их (remove чужого объекта)
        qworker = QuickCheckWorker(self._settings, radius, anchor,
                                   seq=self._quick_seq)
        qworker.finished.connect(self._on_quick_check_finished)
        self._active_workers.append(qworker)
        qworker.finished.connect(lambda *a: self._active_workers.remove(qworker))
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().start(qworker)

    @Slot(object)
    def _on_fast_local_finished(self, result):
        """Фаза 0 / offline: расчёт по сохранённым данным (сети нет).
        Sequence-guard: устаревший seq — отброс (R2)."""
        if int(result.get("seq", 0)) != self._quick_seq:
            return
        self._region_running = False
        if not self._quick_running:
            # в hybrid фаза 1 (онлайн) ещё идёт — кнопка остаётся заблокированной (§1.7)
            self.region_search_btn.setEnabled(True)
        self._busy_label.setText("Читаем локальную базу данных…")
        # Контракт точки закупки (вердикт 03 §8.2): резолв выполнен в воркере
        # по кэшу-ИСТОЧНИКУ — окно только применяет плашку и логирует.
        self._buy_point_ctx = self._apply_buy_point_result(
            result.get("buy_point"))
        anchor = result.get("anchor", "")
        radius = float(result.get("radius_ly") or 0.0)
        if result.get("error"):
            # SEARCH_DONE до раннего return (вердикт 03 §8.5) + log.warning
            log.warning("Быстрый поиск «%s» завершился ошибкой: %s",
                        anchor, result["error"])
            self._log_search_done(self._v2_search_ctx, 0, reason="error")
            if self._quick_mode_snapshot == "offline":
                # Офлайн-уведомление ВКЛ (вердикт 03 §5.2 п.8): в гибриде
                # фаза 0 не финал — условие снимка режима защищает.
                self._notify_long_search_finished(
                    "Поиск завершился ошибкой: %s" % result["error"],
                    token=self._quick_token)
            if not self._quick_running:
                self._set_error("Поиск по сохранённым данным завершился "
                                "ошибкой: %s" % result["error"])
            return
        self._last_region_params = (anchor, radius)
        self._region_area_mode = result.get("area_mode") or "anchor"
        # F-TR-3 (06B волна 1): offline/фаза-0 regional-поиск завершён —
        # метка кэша «От текущей точки» обновляется (иначе отстает от выдачи)
        self._update_region_cache_label()
        # Плашку здесь НЕ гасим: если онлайн-фаза уже завершилась (ошибка/
        # thin), её плашка должна остаться над строками фазы 0; скрытие —
        # в начале proceed и в фазах 1/2 обработчика quick-check
        rows = result["offers"]
        self._region_offers = rows
        # Предупреждения движка не теряются (вердикт 03 §8.2 Е): агрегация по
        # шаблону + log.warning на группу; плашка — в search_notes_label ниже.
        warnings = result.get("warnings") or []
        for g in _grouped_warning_lines(warnings):
            log.warning("Быстрый поиск «%s»: %s", anchor, g)
        # SEARCH_DONE (вердикт 03 §8.5): одна строка на поиск, ДО раннего
        # return при N=0; в гибриде единственный SEARCH_DONE — от фазы 0.
        if not rows:
            self._log_search_done(self._v2_search_ctx, 0, reason="no_data")
        else:
            self._log_search_done(self._v2_search_ctx, len(rows))
        if self._quick_mode_snapshot == "offline":
            # Офлайн-уведомление ВКЛ (вердикт 03 §5.2 п.8): по образцу региона
            # — ДО раннего возврата по пустым строкам.
            self._notify_long_search_finished(
                "Контрактов найдено: %d" % len(rows),
                token=self._quick_token)
        if not rows:
            self._show_region_empty({
                "anchor": anchor, "radius_ly": radius,
                "only_anchor": result.get("only_anchor"),
                "area_mode": self._region_area_mode,
                "area_jumps": result.get("area_jumps", 3)})
            return
        self._region_sort_col = None
        self._region_sort_order = Qt.DescendingOrder
        self._populate_region_results(rows)
        note = self._quick_age_note or ""
        if self._quick_running:
            note = (note + "\nПроверяем свежие цены онлайн… (обычно до 30 "
                    "секунд)").strip()
        self.region_note_label.setText(note)
        self.region_note_label.setVisible(bool(note))
        cfg_scope = self._v2_cfg_from_form(float(self.region_radius_spin.value()))
        if cfg_scope is not None:
            cache_src = (result.get("cache")
                         or (self._last_region or {}).get("cache") or {})
            ctx = self._v2_search_ctx or {}
            # Единая сборка плашек (вердикт 03 §8): «Источник:» + охват +
            # точка закупки + сгруппированные предупреждения + age_hidden.
            self._set_search_notes(self._search_notes_lines(
                cache_src, self._region_area_mode,
                bool(result.get("only_anchor")),
                int(result.get("intra_hidden") or 0), cfg_scope,
                source_note=self._source_note_for_cache(cache_src),
                bp=self._buy_point_ctx, warnings=warnings,
                age_hidden=result.get("age_hidden"),
                age_val=(float(ctx.get("age_val") or 0.0)
                         if ctx.get("age_on") else None)))
        else:
            self._set_search_notes([])
        self.states.setCurrentWidget(self._region_results_page)
        log.info("Быстрый поиск (без сети) «%s» r=%g: %d контрактов",
                 anchor, radius, len(rows))

    @Slot(object)
    def _on_quick_check_finished(self, summary):
        """§1.7: финальные плашки + фаза 2 таблицы из loops. Sequence-guard
        и check-and-discard по снимку режима (R2). Разблокировка кнопки —
        ВСЕГДА (инвариант 6); голых traceback в UI нет."""
        stale_seq = int(summary.get("seq", 0))
        if stale_seq != self._quick_seq:
            # Устаревший результат — отброс (R2), НО парное завершение
            # индикатора (FIX-09-1): «quick» гасим, если запись принадлежит
            # этому (устаревшему) поиску — владелец-ключ с seq; индикатор
            # НОВОГО поиска (владелец = новый seq) НЕ трогаем. Владелец None
            # (запись вне штатной регистрации фазы 1) — тоже гасим: штатная
            # регистрация фазы 1 ВСЕГДА ставит владельца, поэтому в боевом
            # потоке эта ветва недостижима при живом индикаторе нового поиска.
            owner = getattr(self, "_quick_activity_seq", None)
            if owner is None or owner == stale_seq:
                self._activity_finish("quick")
                self._quick_activity_seq = None
            return
        # Токен-фикс (вердикт 03 §5.2 п.7): побочные эффекты ПОСЛЕ seq-guard —
        # устаревший quick-check чужого поиска не трогает состояние НОВОГО.
        self._activity_finish("quick")
        self._quick_activity_seq = None
        self._quick_running = False
        self._region_running = False
        self.region_search_btn.setEnabled(True)   # инвариант 6: ВСЕГДА
        if self._economy_mode() != self._quick_mode_snapshot:
            # R2: режим сменился во время прогона — результат не применяется
            self.region_note_label.setText(
                "Идёт синхронизация региона — результат не будет применён "
                "к новому режиму.")
            self.region_note_label.setVisible(True)
            return
        status = str(summary.get("status") or "error")
        detail = str(summary.get("detail") or "")
        loops_items = [l for l in (summary.get("loops_items") or [])
                       if isinstance(l, dict)]
        # Трей-уведомление о долгом поиске (запрос 2026-12-28): до разбора
        # статусов — окно могло быть свёрнуто в трей.
        if status in ("error", "offline"):
            self._notify_long_search_finished(
                "Онлайн-проверка не удалась: %s" % _quick_fail_reason(detail),
                token=self._quick_token)
        else:
            self._notify_long_search_finished(
                "Онлайн-поиск завершён, петель от сервера: %d"
                % len(loops_items), token=self._quick_token)
        radius = float(self.region_radius_spin.value())
        overall_age_h, unknown_n = quick_check.fast_overall_age_h()
        age_txt = _fmt_age_hours(overall_age_h)
        on_results_page = (self.states.currentWidget()
                           is self._region_results_page)
        # Плашка 1 (жёлтая): fallback — сохранённые данные остаются на экране
        if status in ("error", "offline"):
            text = ("Онлайн-проверка не удалась (%s). Показаны сохранённые "
                    "данные — возраст до %s."
                    % (_quick_fail_reason(detail), age_txt))
            if on_results_page and self._region_offers:
                self._show_quick_plate(
                    "warn", text,
                    buttons=[("Повторить онлайн-проверку",
                              self._quick_retry_clicked),
                             ("Полная синхронизация региона",
                              self._quick_full_sync_clicked)])
            else:
                # F-TR-4 (06B волна 1): сохранённых данных НЕТ вовсе —
                # отдельный честный текст. Прежняя формулировка «Показаны
                # сохранённые данные» вводила в заблуждение на пустой
                # странице (данных не показано никаких).
                self._empty_mode = "region_thin"
                self._empty_label.setText(
                    "Онлайн-проверка не удалась (%s), и сохранённых данных "
                    "нет. Синхронизируйте регион, чтобы получить цены."
                    % _quick_fail_reason(detail))
                self._empty_age_btn.setVisible(False)
                self._maybe_show_region_bridge(
                    (self.region_anchor_combo.currentText() or "").strip(),
                    radius, self.region_only_anchor_chk.isChecked())
                self._empty_sync_btn.setText("Синхронизировать регион")
                self.states.setCurrentWidget(self._empty_page)
            return
        # Фаза 2 — пересчёт loops ЛОКАЛЬНО (наша модель; сети нет — §1.2 п.3)
        rendered = False
        out = None
        if loops_items:
            cfg = self._v2_cfg_from_form(radius)
            if cfg is not None:
                out = quick_check.normalize_loops(
                    loops_items, cfg,
                    prohibited_map=summary.get("prohibited_map"),
                    anchor_coords=self._quick_anchor_coords,
                    max_hops=cfg.max_hops)
                rows = [_RegionRow(o, bp, sp) for o, bp, sp in out["rows"]]
                self._quick_last = {
                    "loops_items": loops_items,
                    "prohibited_map": summary.get("prohibited_map") or {},
                    "anchor_coords": self._quick_anchor_coords}
                if rows:
                    self._region_offers = rows
                    self._region_sort_col = None
                    self._region_sort_order = Qt.DescendingOrder
                    self._populate_region_results(rows)
                    rendered = True
                    self.region_note_label.setText(
                        self._quick_loops_note(out))
                    self.region_note_label.setVisible(True)
                    self.states.setCurrentWidget(self._region_results_page)
        if not rendered:
            # Плашка 3 (правка B, QA-plan-r1 §2): thin-выдача — онлайн не дал
            # петель; показаны результаты сохранённых данных + реальные действия
            # F-JT-9(г) (06B волна 1): внутренней константы «max_price_age=
            # 86400» в тексте для игрока нет — порог назван по-человечески
            thin_text = ("В радиусе %g ly онлайн-петель не найдено (возраст "
                         "серверных данных фиксирован: 24 ч — настраивается "
                         "не будет). Показаны результаты сохранённых "
                         "данных." % radius)
            # R3-2 (ревью 05): короткие подписи (плашка 2×2 влезает в ширину
            # окна) + полные тексты действий в тултипах
            radius_target = min(float(sync_service.REGION_MAX_RADIUS_LY),
                                radius + 10.0)
            buttons = [
                ("Радиус +10 ly (до %g)" % radius_target,
                 self._quick_widen_radius_clicked,
                 "Увеличить радиус поиска от якоря на 10 световых лет "
                 "(не более %g) и выполнить поиск заново." % radius_target),
                ("Синхронизировать регион",
                 self._quick_full_sync_clicked,
                 "Полная синхронизация региона от якоря (занимает "
                 "продолжительное время, зато данные самые полные)."),
                ("Только сохранённые данные",
                 self._quick_switch_offline_clicked,
                 "Переключить режим экономики на «Только сохранённые данные "
                 "(без сети)» — поиск больше не использует интернет."),
            ]
            if self.age_check.isChecked():
                # активна ТОЛЬКО при включённом age_check (правка B п.2)
                buttons.append(("Без фильтра возраста",
                                self._quick_show_saved_no_age_clicked,
                                "Снять фильтр возраста данных и выполнить "
                                "поиск заново — старые сохранённые строки не "
                                "будут скрыты фильтром."))
            if on_results_page and self._region_offers:
                self._show_quick_plate("warn", thin_text, buttons=buttons)
            else:
                # F-JT-2 (06B волна 1): данных нет вовсе — НЕ «показаны
                # результаты сохранённых данных» (таблицы на экране нет);
                # честная причина + мост к region-кэшу (F-JT-1)
                self._empty_mode = "region_thin"
                self._empty_label.setText(
                    "В радиусе %g ly онлайн-петель не найдено, и сохранённых "
                    "данных нет. Синхронизируйте регион или попробуйте "
                    "позже." % radius)
                self._empty_age_btn.setVisible(False)
                self._maybe_show_region_bridge(
                    (self.region_anchor_combo.currentText() or "").strip(),
                    radius, self.region_only_anchor_chk.isChecked())
                self._empty_sync_btn.setText("Синхронизировать регион")
                self.states.setCurrentWidget(self._empty_page)
            return
        # Успех: плашка исчезает (§1.7); для partial/рантайм-гарда — плашка 2
        self._hide_quick_plate()
        stations_ok = int(summary.get("stations_ok") or 0)
        attempted = int(summary.get("stations_attempted") or 0)
        requested = int(summary.get("verify_requested") or 0)
        guard_note = str(summary.get("verify_note") or "").strip()
        budget_cut = bool(requested) and attempted < requested
        if status == "partial" or guard_note or budget_cut:
            n_total = attempted or requested or stations_ok
            text = ("Цены обновлены в %d из %d станций. Остальные — из базы "
                    "(возраст до %s)." % (stations_ok, n_total, age_txt))
            if guard_note:
                text += " %s" % guard_note
            elif budget_cut:
                # арбитраж C: рантайм-гард бюджета — честная метка
                text += " Проверено %d из %d систем." % (attempted, requested)
            self._show_quick_plate("ok", text)

    def _quick_loops_note(self, out: dict) -> str:
        """§1.7 фаза 2: сводка петель + «ближайшая петля в X ly от якоря»
        + счётчики контрабанды (§1.6)."""
        lines = []
        for l in (out.get("loops") or [])[:3]:
            lines.append("Петля %s: %s CR, %s CR/час (%s, %.0f мин)"
                         % (l.get("route", "?"),
                            _fmt_cr(l.get("profit_cr") or 0),
                            _fmt_cr(l.get("cr_per_h") or 0),
                            plural(int(l.get("legs") or 0), "лега", "леги",
                                   "лег"),
                            float(l.get("time_min") or 0.0)))
        if out.get("min_anchor_dist") is not None:
            lines.append("Ближайшая петля в %.0f ly от якоря."
                         % float(out["min_anchor_dist"]))
        if out.get("excluded_prohibited"):
            lines.append("Исключено %s с контрабандой на станции продажи "
                         "(allow_prohibited выключен)."
                         % plural(out["excluded_prohibited"], "лега", "леги",
                                  "лег"))
        if out.get("unknown_prohibited"):
            lines.append("У %s список запрещёнок неизвестен — эти леги "
                         "помечены «контрабанда неизвестна» («неизвестно» "
                         "≠ «чисто»)."
                         % plural(out["unknown_prohibited"], "лег", "леги",
                                  "лег"))
        return "\n".join(lines)

    @Slot()
    def _quick_retry_clicked(self):
        """Кнопка плашки 1: повторить онлайн-проверку."""
        self._hide_quick_plate()
        self.run_region_search()

    @Slot()
    def _quick_widen_radius_clicked(self):
        """Кнопка плашки 3: расширить радиус на 10 ly (лимит спинбокса)
        и поискать снова."""
        new_r = min(float(sync_service.REGION_MAX_RADIUS_LY),
                    float(self.region_radius_spin.value()) + 10.0)
        self.region_radius_spin.setValue(int(new_r))
        self._hide_quick_plate()
        self.run_region_search()

    @Slot()
    def _quick_full_sync_clicked(self):
        """Кнопка плашек: полная синхронизация региона — существующий путь
        (инвариант 2: полный синк только по явному клику)."""
        self._hide_quick_plate()
        self.sync_region()

    @Slot()
    def _quick_switch_offline_clicked(self):
        """Кнопка плашки 3: переключить режим экономики на «Только
        сохранённые данные (без сети)» — корабль/трюм/капитал/позиция НЕ
        сбрасываются (§1.1)."""
        self._settings.economy_mode = "offline"
        try:
            save_settings(self._settings)
        except OSError as exc:
            log.warning("Режим экономики не сохранён: %s", exc)
        if hasattr(self, "set_economy_combo"):
            idx = self.set_economy_combo.findData("offline")
            if idx >= 0:
                self.set_economy_combo.blockSignals(True)
                self.set_economy_combo.setCurrentIndex(idx)
                self.set_economy_combo.blockSignals(False)
                self._update_economy_combo_tooltip()
        self._update_economy_mode_label()
        # Вердикт 05 §4.3 п.3: точка смены economy_mode — обновить
        # доступность явных сетевых кнопок.
        self._update_network_buttons_enabled()
        self._hide_quick_plate()
        self.region_note_label.setText(
            "Режим переключён на «Только сохранённые данные (без сети)».")
        self.region_note_label.setVisible(True)

    @Slot()
    def _quick_show_saved_no_age_clicked(self):
        """Плашка 3 (правка B): опциональная кнопка — активна только при
        включённом age_check: снять фильтр возраста и поискать (образец
        _clear_age_filter_and_search)."""
        self.age_check.setChecked(False)
        self._hide_quick_plate()
        self.run_region_search()

    # ------------------------------- F-JT-1: мост к region-кэшу (06B волна 1)

    def _maybe_show_region_bridge(self, anchor: str, radius: float,
                                  only_anchor: bool = False) -> bool:
        """Показать кнопку-мост в пустом состоянии, если на диске ЕСТЬ
        региональный кэш того же якоря/радиуса (любой возраст — данные есть).
        ЧЕСТНЫЙ возраст кэша (region_cache.generated_at) — в тултипе."""
        try:
            head = sync_service.region_cache_head(anchor, radius,
                                                  only_anchor=only_anchor)
        except Exception:  # noqa: BLE001 — проверка не критична
            head = None
        if not head or not head.get("generated_at"):
            self._empty_bridge_btn.setVisible(False)
            return False
        gen_txt = fmt_data_date(head["generated_at"])
        self._empty_bridge_btn.setToolTip(
            "На диске есть региональный кэш «%s» r=%g: собран %s. Кнопка "
            "переключит режим экономики на «Только сохранённые данные (без "
            "сети)» и повторит поиск по нему — только по вашему клику "
            "(автоматически режим не меняется)." % (anchor, radius, gen_txt))
        self._empty_bridge_btn.setVisible(True)
        return True

    @Slot()
    def _empty_region_bridge_clicked(self):
        """F-JT-1: ЯВНЫЙ клик игрока — переключение режима экономики на
        «Только сохранённые данные (без сети)» и повторный поиск по
        region-кэшу. Автосмена режима ЗАПРЕЩЕНА (вердикт 01 §1.5) — режим
        меняется только здесь, по действию пользователя."""
        self._empty_bridge_btn.setVisible(False)
        self._hide_quick_plate()
        self._quick_switch_offline_clicked()
        self.run_region_search()

    # ------------------------------------------------- свежесть (§6, night-18)

    def _use_player_system_as_anchor(self):
        """Кнопка «Система игрока» рядом с якорем: подставляет settings.
        player_system (не обязана быть в списке синхронизированных)."""
        ps = (self._settings.player_system or "").strip()
        if not ps:
            return
        if self.region_anchor_combo.findText(ps) < 0:
            self.region_anchor_combo.addItem(ps)
        self.region_anchor_combo.setCurrentText(ps)

    def _on_anchor_text_changed(self, _text: str):
        """Смена якорной системы (спека §6.3): проверка покрытия радиуса —
        с дебаунсом 800 мс (ввод в редактируемом комбо); диалог только если
        есть что догружать (stale/missing)."""
        if self._loading_filters:
            return
        self._update_region_cache_label()
        # F-JT-9(б) (волна 3): строка возраста региона на вкладке «Синхронизация»
        # зависит от якоря — обновляем сразу, не дожидаясь перезахода на вкладку
        self._update_sync_region_age_line()
        # Контекст авто-синка: отсчёт интервала — от кэша ТЕКУЩЕГО якоря
        self._push_region_planner_context()
        self._coverage_debounce.start()

    def _on_coverage_debounce(self):
        if (self._region_running or self._region_sync_running
                or self._coverage_running):
            return
        anchor = (self.region_anchor_combo.currentText() or "").strip()
        if not anchor:
            return
        self._coverage_for_search = False
        self._start_coverage_check(anchor)

    def _start_coverage_check(self, anchor: str) -> bool:
        """Зонд покрытия радиуса (спека §6.3) — ЧЕРЕЗ ВОРКЕР (сеть в
        подпроцессе, UI-поток не блокируется): один sphere-запрос +
        офлайн-сверка с ed.db (канон, возраст по data_date) и кэшем региона.
        False — зонд не запущен (уже идёт / нет данных)."""
        if self._coverage_running or self._data is None:
            return False
        try:
            systems = self._data.get_systems()
        except DataLayerError:
            systems = []
        ed_ages = {s.name.lower(): s.data_date for s in systems}
        radius = float(self.region_radius_spin.value())
        self._coverage_running = True
        worker = SphereCoverageWorker(anchor, radius, ed_ages)
        worker.finished.connect(self._on_coverage_finished)
        self._active_workers.append(worker)
        worker.finished.connect(lambda *a: self._active_workers.remove(worker))
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().start(worker)
        return True

    @Slot(object)
    def _on_coverage_finished(self, result):
        self._coverage_running = False
        anchor = result.get("anchor", "")
        radius = float(result.get("radius_ly") or 0.0)
        summary = result.get("summary")
        if result.get("error") or summary is None:
            # Зонд не состоялся (сеть/парсинг) — поиск НЕ блокируем
            log.warning("Проверка покрытия региона «%s» не удалась: %s",
                        anchor, result.get("error"))
            if self._coverage_for_search:
                self._coverage_for_search = False
                self._proceed_region_search()
            return
        if summary["stale"] + summary["missing"] == 0:
            # stale/missing отсутствуют — диалог НЕ показываем, ищем сразу
            if self._coverage_for_search:
                self._coverage_for_search = False
                self._proceed_region_search()
            return
        # Есть что догружать — предложение синка (спека §6.3: показывается
        # всегда, если есть stale/missing)
        was_search = self._coverage_for_search
        self._coverage_for_search = False
        if was_search:
            # Пайплайн поиска приостановлен до решения пользователя
            self._region_running = False
            self.region_search_btn.setEnabled(True)
            on_search = self._proceed_region_search
        else:
            on_search = lambda: self.run_region_search(skip_coverage=True)
        self._show_coverage_dialog(anchor, radius, summary, on_search)

    def _coverage_dialog_text(self, anchor: str, radius: float, s: dict) -> str:
        lines = [
            "В радиусе %g ly от «%s»: %s."
            % (radius, anchor,
               plural(s["total"], "система", "системы", "систем")),
            "%s свежих (<%.0f ч), %s устаревших (%.0f–%.0f ч), %s без данных."
            % (plural(s["fresh"], "система", "системы", "систем"),
               FRESH_LIMIT_H,
               plural(s["aged"], "система", "системы", "систем"),
               FRESH_LIMIT_H, STALE_LIMIT_H,
               plural(s["missing"], "система", "системы", "систем")),
        ]
        if s["stale"]:
            lines.append(
                "%s устарело (>%.0f ч) — данные ненадёжны для ранжирования."
                % (plural(s["stale"], "система", "системы", "систем"),
                   STALE_LIMIT_H))
        lines.append(
            "Рекомендуется синхронизация региона: инкрементально — системы "
            "со свежими данными пропускаются.")
        return "\n".join(lines)

    def _show_coverage_dialog(self, anchor: str, radius: float, s: dict,
                              on_search):
        """Диалог покрытия (§6.3): [Синхронизировать регион] — инкрементальный
        sync через существующий мост (sync_region -> RegionSyncWorker);
        [Всё равно искать] — поиск по имеющимся данным."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Покрытие данных региона")
        box.setText(self._coverage_dialog_text(anchor, radius, s))
        sync_btn = box.addButton("Синхронизировать регион",
                                 QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Всё равно искать", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is sync_btn:
            self.sync_region()
        elif clicked is not None:
            on_search()

    def _region_cache_corrupt(self, anchor: str, radius: float,
                              only_anchor: bool = False) -> bool:
        """F-JT-8 (06B волна 1): файл кэша региона ЕСТЬ на диске, но голова
        (meta) не читается — битый JSON/нечитаемый файл. Это НЕ
        «никогда не синхронизирован»: статус отдельный, факт дублируется
        в logs/app.log (один раз на якорь/радиус)."""
        if not anchor:
            return False
        try:
            path = sync_service.region_cache_path(anchor, radius,
                                                  only_anchor=only_anchor)
            if not path.exists():
                return False
            head = sync_service.region_cache_head(anchor, radius,
                                                  only_anchor=only_anchor)
        except Exception:  # noqa: BLE001 — проверка статуса не критична
            return False
        if head is not None:
            return False
        key = (anchor, float(radius), bool(only_anchor))
        if key not in self._corrupt_cache_logged:
            self._corrupt_cache_logged.add(key)
            log.error("Кэш региона повреждён: %s — файл есть на диске, но "
                      "meta не читается (битый JSON?). Перезапустите "
                      "синхронизацию региона.", path)
        return True

    def _append_region_note(self, text: str):
        """F-TR-2 (06B волна 1, N4-6): дописать честную метку к
        region_note_label, НЕ заменяя существующий текст возраста (§1.7)."""
        prev = (self.region_note_label.text() or "").strip()
        self.region_note_label.setText(
            (prev + "\n" + text) if prev else text)
        self.region_note_label.setVisible(True)

    def _update_region_cache_label(self):
        """Возраст кэша региона в блоке «От текущей точки» (спека §6.4
        п. «г»): per-system «X из N систем свежи». Чтение ЛЁГКОЕ для кэша
        вне памяти (region_cache_head — голова файла, BD-4)."""
        anchor = (self.region_anchor_combo.currentText() or "").strip()
        radius = float(self.region_radius_spin.value())
        cache = None
        last = self._last_region
        if (last and last.get("cache") is not None
                and last.get("anchor") == anchor
                and abs(float(last.get("radius") or 0.0) - radius) < 1e-9):
            cache = last["cache"]
        if cache is not None:
            fresh, total = sync_service.region_fresh_systems_count(cache)
            text = "Кэш региона «%s» r=%g: %s свежи" % (
                anchor, radius, "%d из %d систем" % (fresh, total))
            color = ""
        elif self._region_cache_corrupt(anchor, radius):
            # F-JT-8: битый кэш — отдельный статус, НЕ «нет данных»
            text = ("Кэш региона «%s» r=%g: ПОВРЕЖДЁН — перезапустите "
                    "синхронизацию региона" % (anchor, radius))
            color = AGE_COLORS["stale"]
        else:
            head = sync_service.region_cache_head(anchor, radius)
            if head and head.get("generated_at"):
                fresh = sync_service.region_cache_fresh(anchor, radius)
                text = "Кэш региона «%s» r=%g: создан %s — %s" % (
                    anchor, radius, fmt_data_date(head["generated_at"]),
                    "свежий (TTL %.0f ч)" % sync_service.REGION_CACHE_TTL_H
                    if fresh else "устарел — будет догрузка")
            else:
                text = ("Кэш региона «%s» r=%g: нет данных — поиск выполнит "
                        "загрузку" % (anchor, radius))
            color = ""
        self.region_cache_label.setText(text)
        self.region_cache_label.setStyleSheet(
            "color: %s;" % color if color else _muted_style())

    @Slot(object)
    def _on_region_search_finished(self, result):
        self._region_running = False
        self.region_search_btn.setEnabled(True)
        self._busy_label.setText("Читаем локальную базу данных…")
        anchor = result.get("anchor", "")
        radius = result.get("radius_ly", 0.0)
        self._region_area_mode = result.get("area_mode") or "anchor"
        self._last_region_params = (anchor, radius)
        if result.get("cache") is not None:
            self._last_region = {"anchor": anchor, "radius": radius,
                                 "cache": result["cache"]}
        # Контракт точки закупки (вердикт 03 §8.2): резолв выполнен в воркере
        # по кэшу-ИСТОЧНИКУ — окно только применяет плашку и логирует.
        self._buy_point_ctx = self._apply_buy_point_result(
            result.get("buy_point"))
        # F-TR-3 (06B волна 1): после regional-поиска метка кэша актуальна
        # (поиск мог догрузить кэш региона с диска/сети)
        self._update_region_cache_label()
        if result["error"]:
            # SEARCH_DONE до раннего return (вердикт 03 §8.5) + log.warning
            log.warning("Межзвёздный поиск «%s» завершился ошибкой: %s",
                        anchor, result["error"])
            self._log_search_done(self._v2_search_ctx, 0, reason="error")
            # Трей-уведомление о долгом поиске (запрос 2026-12-28)
            self._notify_long_search_finished(
                "Поиск завершился ошибкой: %s" % result["error"],
                token=self._region_search_token)
            self._set_error("Межзвёздный поиск завершился ошибкой: %s"
                            % result["error"])
            return
        if result.get("status") not in (None, "cache_hit"):
            self._schedule_db_rebuild("region_search")
        warnings = result.get("warnings") or []
        for warning in warnings:
            log.warning("Регион «%s»: %s", anchor, warning)
        rows = result["offers"]
        self._region_offers = rows
        # SEARCH_DONE (вердикт 03 §8.5): одна строка на поиск, ДО раннего
        # return при N=0 (включая пустую выдачу с stale_hint/no_data).
        if not rows:
            hint = int(result.get("stale_hint") or 0)
            self._log_search_done(
                self._v2_search_ctx, 0,
                reason=("stale_hint=%d" % hint) if hint else "no_data")
        else:
            self._log_search_done(self._v2_search_ctx, len(rows))
        # Трей-уведомление о долгом поиске (запрос 2026-12-28)
        self._notify_long_search_finished(
            "Контрактов найдено: %d" % len(rows),
            token=self._region_search_token)
        # BD-1 (ревью night-16): цепочки, ждущие синка региона (D3), строятся
        # на свежем кэше ВКЛЮЧАЯ случай пустого результата одиночного поиска —
        # критерии цепочки ≠ критерии одиночного поиска, кэш для цепочек
        # пригоден. Ранний return по пустым rows больше не блокирует построение.
        pending = self._pending_chain
        if pending is not None:
            self._pending_chain = None
        if not rows:
            self._last_stale_hint = result.get("stale_hint", 0)
            self._set_search_notes([])
            self._show_region_empty(result)
            if pending is not None:
                self._start_chain_build(pending)
            return
        self._region_sort_col = None
        self._region_sort_order = Qt.DescendingOrder
        self._populate_region_results(rows)
        if result.get("intra_fallback"):
            self.region_note_label.setText(
                "В выбранном радиусе кэша нет других систем — показаны "
                "внутрисистемные сделки между станциями «%s» (покупка на одной "
                "станции, продажа на другой). Для маршрутов между системами "
                "синхронизируйте регион большего радиуса." % result.get("anchor", ""))
            self.region_note_label.setVisible(True)
        elif self._region_area_mode != "anchor":
            cache_chk = (result.get("cache")
                         or (self._last_region or {}).get("cache") or {})
            if (self._region_area_mode in ("radius", "jumps")
                    and bool(result.get("only_anchor"))
                    and _cache_only_anchor_systems(cache_chk, anchor)):
                # Клетки 6/8 (вердикт 03 §8.1 В): в кэше НЕТ систем кроме
                # якоря — честная подпись вместо «любые станции области».
                self.region_note_label.setText(ONLY_ANCHOR_PLATE)
                self.region_note_label.setVisible(True)
            else:
                am_titles = {
                    "system": "в текущей системе «%s» (любые станции)" % anchor,
                    "radius": "в радиусе %g ly от «%s» (любые станции области)" % (radius, anchor),
                    "jumps": "в пределах %d прыжков от «%s» (внутри загруженного радиуса %g ly)"
                             % (result.get("area_jumps", 3), anchor, radius),
                }
                self.region_note_label.setText(
                    "Показаны сделки «купить в A → продать в B» %s — не привязаны к "
                    "товарам якоря и не возвращаются в него. Колонка хопов — прыжки "
                    "между точкой покупки и продажей; время — односторонний рейс без "
                    "обратного плеча [ОЦЕНКА]." % am_titles.get(self._region_area_mode, ""))
                self.region_note_label.setVisible(True)
        else:
            self.region_note_label.setVisible(False)
            self.region_note_label.setText("")
        cfg_scope = self._v2_cfg_from_form(float(self.region_radius_spin.value()))
        if cfg_scope is not None and not result.get("intra_fallback"):
            cache_src = result.get("cache") or {}
            ctx = self._v2_search_ctx or {}
            # Единая сборка плашек (вердикт 03 §8): «Источник:» + охват +
            # точка закупки + сгруппированные предупреждения + age_hidden.
            self._set_search_notes(self._search_notes_lines(
                cache_src, self._region_area_mode,
                bool(result.get("only_anchor")),
                int(result.get("intra_hidden") or 0), cfg_scope,
                source_note=self._source_note_for_cache(cache_src),
                bp=self._buy_point_ctx, warnings=warnings,
                age_hidden=result.get("age_hidden"),
                age_val=(float(ctx.get("age_val") or 0.0)
                         if ctx.get("age_on") else None)))
        else:
            self._set_search_notes([])
        self.states.setCurrentWidget(self._region_results_page)
        log.info("Межзвёздный поиск «%s» r=%g: %d контрактов (ранжир CR/час)",
                 anchor, radius, len(rows))
        if pending is not None:
            self._start_chain_build(pending)

    def _show_region_empty(self, result):
        """Пустой межзвёздный результат: причина + действие (по образцу v1/U8)."""
        self._empty_mode = "region"
        only_a = bool(result.get("only_anchor"))
        amode = result.get("area_mode") or "anchor"
        if amode != "anchor":
            lines = ["Выгодных сделок между разными станциями для выбранного "
                     "охвата не найдено (якорь «%s», охват: %s; макс. прыжков "
                     "плеча: %s)." % (
                         result.get("anchor", ""),
                         {"system": "текущая система", "radius": "радиус %g ly" % result.get("radius_ly", 0.0),
                          "jumps": "%d пр. от точки (внутри радиуса %g ly)" % (
                              result.get("area_jumps", 3), result.get("radius_ly", 0.0))}.get(amode, amode),
                         ("%d" % self.region_max_hops_spin.value())
                         if self.region_max_hops_spin.value() > 0 else "без лимита")]
            lines.append(
                "Попробуйте увеличить «Радиус» (и синхронизировать регион), "
                "увеличить N прыжков охвата, снять «Только в наличии» или "
                "проверить капитал/трюм: в рейсах между любыми станциями объём "
                "ограничен вашим капиталом (не хватает на 1 т товара — пара отсекается).")
        elif only_a:
            lines = ["Внутрисистемных контрактов между станциями «%s» не "
                     "найдено." % result.get("anchor", "")]
        else:
            lines = ["Межзвёздных контрактов в радиусе %g ly от «%s» не найдено."
                     % (result.get("radius_ly", 0.0), result.get("anchor", ""))]
        age_on, age_val = self._last_age_filter
        if age_on:
            if self._last_stale_hint:
                lines.append(
                    "Возможно, причина — фильтр возраста данных (≤ %g ч): "
                    "без фильтра нашлось бы %s."
                    % (age_val, plural(self._last_stale_hint, "контракт",
                                       "контракта", "контрактов")))
            else:
                lines.append(
                    "Фильтр возраста данных включён (≤ %g ч) — попробуйте "
                    "выключить." % age_val)
        if only_a:
            lines.append(
                "Проверьте фильтры (возраст цен, мин. маржу/прибыль, капитал) "
                "или выключите «Только система якоря» для поиска соседних "
                "систем. Кэш хранится 6 ч.")
        else:
            lines.append("Кэш региона хранится 6 ч; попробуйте другой радиус или "
                         "другую систему-якорь.")
        self._empty_label.setText("\n".join(lines))
        self._empty_age_btn.setVisible(False)
        # F-JT-1: полный regional-поиск уже прочитал этот же кэш и не нашёл
        # сделок — мост в offline-режим бессмысленен (тот же кэш)
        self._empty_bridge_btn.setVisible(False)
        self._empty_sync_btn.setText("Повторить поиск от «%s»"
                                     % result.get("anchor", ""))
        self.states.setCurrentWidget(self._empty_page)

    @Slot()
    def _empty_sync_clicked(self):
        """Кнопка пустого состояния: v1 — синк экономики, v2 — повторный
        региональный поиск; region_thin (быстрые режимы) — синк региона."""
        if self._empty_mode == "region":
            self.run_region_search()
        elif self._empty_mode == "region_thin":
            self.sync_region()
        else:
            self._start_sync("economy")

    def sync_region(self, force_refresh: bool = False) -> bool:
        """Пункт меню трея «Синхронизировать регион…» (решение ГА
        2026-12-27): якорь — текущая система-якорь из блока «От текущей
        точки» (fallback — settings.player_system, затем Sol), радиус —
        текущее значение спинбокса. Подтверждение >REGION_CONFIRM_LY — та же
        логика Q4b, что у радиус-поиска (_confirm_region_reload);
        fetch_region_data — QThreadPool-воркер (UI не блокируется, сеть только
        в подпроцессе). Возвращает False, если запуск не состоялся."""
        # Вердикт 05 §4.3 п.1: режим «Только сохранённые данные (без сети)»
        # = 0 сетевых вызовов ВСЕГДА — гейт в начале метода (покрывает
        # вкладку, трей, _quick_full_sync_clicked, _empty_sync_clicked и
        # путь _confirm_region_reload); тихий честный статус + баллун.
        if self._economy_mode() == "offline":
            log.info("sync_region: пропуск — режим «Только сохранённые "
                     "данные» (без сети)")
            self.sync_status_label.setText(OFFLINE_SYNC_REGION_TEXT)
            self.sync_status_label.setVisible(True)
            self.region_tray_message.emit("Синхронизация региона",
                                          OFFLINE_SYNC_REGION_TEXT)
            return False
        # Вердикт 05 §4.2: взаимная блокировка — одновременно одна сетевая
        # задача (ручное быстрое обновление цен).
        if getattr(self, "_fast_manual_running", False):
            log.info("sync_region: пропуск — идёт быстрое обновление цен")
            self.sync_status_label.setText(FAST_BUSY_TEXT)
            self.sync_status_label.setVisible(True)
            self.region_tray_message.emit("Синхронизация региона",
                                          FAST_BUSY_TEXT)
            return False
        if self._region_sync_running or self._region_running:
            log.info("sync_region: пропуск — синхронизация региона или "
                     "региональный поиск уже идёт")
            self.region_tray_message.emit(
                "Синхронизация региона",
                "Синхронизация или поиск региона уже идёт — дождитесь "
                "завершения.")
            return False
        anchor = (self.region_anchor_combo.currentText() or "").strip()
        if not anchor:
            anchor = (self._settings.player_system or "").strip() or "Sol"
        radius = float(self.region_radius_spin.value())
        only_anchor = self.region_only_anchor_chk.isChecked()
        if not only_anchor and not self._confirm_region_reload(anchor, radius):
            return False
        cache_known = (sync_service.load_region_cache(
            anchor, radius, only_anchor=True) is not None) if only_anchor \
            else sync_service.region_cache_fresh(anchor, radius)
        if force_refresh or not cache_known:
            scope = ("только системы-якоря «%s»" % anchor) if only_anchor \
                else ("региона «%s» (r=%g ly)" % (anchor, radius))
            self.region_tray_message.emit(
                "Синхронизация региона",
                "Запущена загрузка %s из сети%s — о завершении придёт "
                "уведомление." % (scope, " (принудительное обновление)"
                                  if force_refresh else ""))
        # Принудительное обновление: для одной системы — полная перезагрузка
        # (--force; она одна, ~7 с); для региона — без общего TTL cache_hit,
        # но с инкрементальным пропуском свежих систем (--refresh).
        return self._start_region_sync_worker(
            anchor, radius, only_anchor=only_anchor,
            refresh=force_refresh and not only_anchor,
            force=force_refresh and only_anchor)

    def _auto_sync_region(self) -> bool:
        """Запуск синка региона ПЛАНИРОВЩИКОМ (вердикт 03 §3.3-3.4): вызывается
        из SyncBridge.check_background (launch_fn). Busy-проверка + offline —
        0 сетевых подпроцессов; якорь/радиус/галочка — из блока «От текущей
        точки». show()/raise_()/activateWindow() НЕ вызываются (окно может
        быть свёрнуто в трей); итог — ровно один баллун в _on_region_sync_finished."""
        if self._region_sync_running or self._region_running:
            log.info("Авто-синк региона: пропуск — синк или поиск уже идёт")
            return False
        bridge = getattr(self, "_bridge", None)
        if bridge is not None and getattr(bridge, "is_busy", False):
            log.info("Авто-синк региона: пропуск — идёт другая синхронизация")
            return False
        if self._economy_mode() == "offline":
            # Режим обещает 0 сети — авто-синк не выполняется (инвариант 0)
            log.info("Авто-синк региона: пропуск — режим «Только сохранённые "
                     "данные» (без сети)")
            return False
        anchor = (self.region_anchor_combo.currentText() or "").strip()
        if not anchor:
            anchor = (self._settings.player_system or "").strip() or "Sol"
        radius = float(self.region_radius_spin.value())
        only_anchor = self.region_only_anchor_chk.isChecked()
        log.info("Авто-синк региона: запуск «%s» r=%g ly (only_anchor=%s)",
                 anchor, radius, only_anchor)
        return self._start_region_sync_worker(
            anchor, radius, only_anchor=only_anchor,
            refresh=False, force=False, auto=True)

    def _start_region_sync_worker(self, anchor: str, radius: float,
                                  only_anchor: bool = False,
                                  refresh: bool = False,
                                  force: bool = False,
                                  auto: bool = False) -> bool:
        """Общий запуск RegionSyncWorker (единый трекинг busy/кнопок/pending).
        auto=True — запуск планировщиком (итог — один баллун, без модалок)."""
        if self._region_sync_running or self._region_running:
            return False
        self._region_sync_running = True
        if hasattr(self, "sync_region_tab_btn"):
            self.sync_region_tab_btn.setEnabled(False)
        if hasattr(self, "sync_region_refresh_btn"):
            self.sync_region_refresh_btn.setEnabled(False)
        if hasattr(self, "econ_from_pos_btn"):
            self.econ_from_pos_btn.setEnabled(False)
        self._sync_progress_start(
            "Синхронизация региона «%s» (r=%g ly)… оценка %s"
            % (anchor, radius, _region_sync_estimate(radius, only_anchor)))
        worker = RegionSyncWorker(anchor, radius, only_anchor=only_anchor,
                                  refresh=refresh, force=force, auto=auto)
        worker.finished.connect(self._on_region_sync_finished)
        self._active_workers.append(worker)
        worker.finished.connect(lambda *a: self._active_workers.remove(worker))
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().start(worker)
        log.info("Синхронизация региона запущена: «%s» r=%g ly (only_anchor=%s, "
                 "refresh=%s, force=%s)", anchor, radius, only_anchor,
                 refresh, force)
        return True

    @Slot(object)
    def _on_region_sync_finished(self, result):
        """GA-1: статус-обновление в UI по завершении синка региона — строка
        edsm_region на вкладке «Синхронизация» (sync_state mark'ит сам
        fetch_region); ошибка — модальный диалог (пользовательский запуск)."""
        self._region_sync_running = False
        if hasattr(self, "sync_region_tab_btn"):
            self.sync_region_tab_btn.setEnabled(True)
        if hasattr(self, "sync_region_refresh_btn"):
            self.sync_region_refresh_btn.setEnabled(True)
        if hasattr(self, "econ_from_pos_btn"):
            self.econ_from_pos_btn.setEnabled(True)
        status = result.get("status", "error")
        log.info("Синхронизация региона завершена: статус %s (%.0f с)",
                 status, float(result.get("duration_s") or 0.0))
        self._sync_progress_finish(
            "Синхронизация региона «%s» завершена: статус %s"
            % ((result.get("anchor") or ""), status))
        self._refresh_sync_tab()
        # F-TR-3 (06B волна 1): метка кэша в блоке «От текущей точки»
        # обновляется СРАЗУ после синка — иначе она обещает «догрузку»
        # свежему кэшу и противоречит плашке «Регион синхронизирован»
        self._update_region_cache_label()
        anchor = result.get("anchor") or ""
        radius = float(result.get("radius_ly") or 0.0)
        auto = bool(result.get("auto"))
        if status == "error":
            msg = "Регион «%s» (r=%g ly) не загружен: %s" % (
                anchor, radius, (result.get("detail") or "неизвестная ошибка")[:300])
            if auto:
                # Авто-путь (вердикт 03 §3.4): Warning-баллун + log.warning,
                # БЕЗ модалки — окно могло быть свёрнуто в трей (QMessageBox
                # висел бы невидимо и блокировал бы поток событий диалога).
                log.warning("Авто-синк региона: %s", msg)
                self.region_tray_message.emit(
                    "Авто-синхронизация региона", msg)
                return
            self.region_tray_message.emit("Ошибка синхронизации региона", msg)
            QMessageBox.warning(self, "Синхронизация региона", msg)
            return
        self._schedule_db_rebuild("sync_region")
        # EXEC-P3 (major batch 2026-12-29): догрузка цен EDDN после успешной
        # синки региона (настройка eddn_auto_sync). Исключение внутри метода
        # перехватывается — хвост обработчика НЕ роняется.
        self._maybe_trigger_eddn_auto_sync(status)
        if auto:
            # Авто-запуск — ровно ОДИН баллун на событие (вердикт 03 §3.4):
            # обычные cache_hit/ok баллуны пропускаются (дублей нет).
            n_sys = len((result.get("cache") or {}).get("systems") or [])
            self.region_tray_message.emit(
                "Авто-синхронизация региона",
                "Регион обновлён автоматически: регион «%s» r=%g: систем в "
                "кэше — %d." % (anchor, radius, n_sys))
        elif status == "cache_hit":
            cache = result.get("cache") or {}
            gen = _parse_iso((cache.get("meta") or {}).get("generated_at"))
            age_txt = ""
            if gen is not None:
                age_min = max(0.0, (datetime.now(timezone.utc) - gen).total_seconds() / 60.0)
                age_txt = (" (собран %.0f мин назад, срок жизни кэша 6 ч)"
                           % age_min)
            only_a = bool(result.get("only_anchor"))
            target = ("системы-якоря «%s»" % anchor) if only_a \
                else ("региона «%s» r=%g ly" % (anchor, radius))
            self.region_tray_message.emit(
                "Регион уже синхронизирован",
                "Кэш %s свежий%s — новые запросы к серверу "
                "не нужны. Если нужен другой регион, задайте его систему-якорь "
                "и радиус в блоке «От текущей точки»." % (target, age_txt))
        else:
            n_sys = len((result.get("cache") or {}).get("systems") or [])
            self.region_tray_message.emit(
                "Регион синхронизирован",
                "Регион «%s» r=%g ly загружен: систем в кэше — %d (статус: %s). "
                "Можно запускать поиск «От текущей точки»."
                % (anchor, radius, n_sys, status))
        # R2-01 (ревью 05; вердикт 01 §1.5 sync_first + N-11): после успешного
        # прогона fetch_region в sync_first — ЛОКАЛЬНО (без сети) доуполнить
        # скелет fast_* из region-кэша + prune (НЕ чаще раза за прогон).
        # cache_hit — не прогон (данные уже на диске) — пропускается.
        if status in ("ok", "partial") \
                and self._economy_mode() == "sync_first":
            cache = result.get("cache")
            if cache:
                try:
                    sup = quick_check.supplement_fast_from_region_cache(cache)
                    log.info("sync_first: fast_* доуполнены из region-кэша: "
                             "систем %d, рынков %d, цен %d%s",
                             sup.get("systems", 0), sup.get("markets", 0),
                             sup.get("prices", 0),
                             "" if not sup.get("error")
                             else " (error: %s)" % sup["error"])
                except Exception:  # noqa: BLE001 — доуполнение не критично
                    log.exception("sync_first: доуполнение fast_* не удалось")
                try:
                    cache_db.prune_fast_cache(quick_check.local_db())
                except Exception:  # noqa: BLE001 — prune не критичен
                    log.exception("sync_first: prune не выполнен (не критично)")
        # Согласованность с D3: pending-цепочка строится после ЛЮБОГО
        # успешного синка региона (не только поиска) — кэш в результате;
        # свежесть in-memory кэша проверит _start_chain_build (BD-5)
        if self._pending_chain is not None and result.get("cache") is not None:
            anchor = result.get("anchor") or ""
            radius = float(result.get("radius_ly") or 0.0)
            self._last_region = {"anchor": anchor, "radius": radius,
                                 "cache": result["cache"]}
            self._last_region_params = (anchor, radius)
            params = self._pending_chain
            self._pending_chain = None
            self._start_chain_build(params)

    def _maybe_trigger_eddn_auto_sync(self, status: str) -> None:
        """Триггер догрузки цен EDDN (EXEC-P3, major batch 2026-12-29):
        настройка eddn_auto_sync + успешный статус региона (ok/partial;
        cache_hit — не прогон) + НЕ offline + bridge свободен ->
        bridge.sync('eddn_prices', background=True). Busy — ПРОПУСК без
        очереди (повтор на следующей успешной синке региона). Offline-гейт
        самого fetch_eddn (skipped) НЕ дублируется — здесь только дешёвая
        проверка режима (конвенция всех точек запуска сети). Любое
        исключение перехватывается: триггер НЕ роняет хвост
        _on_region_sync_finished."""
        try:
            if status not in ("ok", "partial"):
                return
            if not getattr(self._settings, "eddn_auto_sync", False):
                return
            if self._economy_mode() == "offline":
                log.info("Догрузка EDDN: пропуск — режим «Только сохранённые "
                         "данные» (без сети)")
                return
            bridge = getattr(self, "_bridge", None)
            if bridge is None:
                return
            if getattr(bridge, "is_busy", False):
                log.info("Догрузка EDDN: пропуск — идёт другая "
                         "синхронизация (без очереди)")
                return
            if bridge.sync("eddn_prices", background=True):
                log.info("Догрузка EDDN: запущена после успешной синки "
                         "региона")
            else:
                log.info("Догрузка EDDN: пропуск — синхронизация уже идёт")
        except Exception:  # noqa: BLE001 — триггер не роняет основную синку
            log.exception("Догрузка EDDN: запуск не удался (не критично)")

    def _schedule_db_rebuild(self, reason: str) -> bool:
        """Запуск фоновой пересборки ed.db с региональными кэшами. Для
        Duck-typed фейков без release() (тесты UI) и data=None — пропуск.
        Параллельно идёт максимум одна пересборка; повторные запросы в это
        время сворачиваются в один _db_rebuild_pending."""
        if self._data is None or not hasattr(self._data, "release"):
            return False
        if self._db_rebuild_running:
            self._db_rebuild_pending = True
            return False
        self._db_rebuild_running = True
        self._db_rebuild_pending = False
        self._activity_start("db_rebuild",
                             "Пересборка базы данных… оценка ~15–30 сек")
        worker = DbRebuildWorker(self._data)
        worker.finished.connect(self._on_db_rebuilt)
        self._active_workers.append(worker)
        worker.finished.connect(lambda *a: self._active_workers.remove(worker))
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().start(worker)
        log.info("Пересборка ed.db после региона запущена (%s)", reason)
        return True

    def _on_db_rebuilt(self, result: dict):
        self._activity_finish("db_rebuild")
        self._db_rebuild_running = False
        status = (result or {}).get("status", "error")
        log.info("Пересборка ed.db после региона завершена: %s", status)
        self._refresh_sync_tab()
        if status == "ok" and self._data is not None:
            try:
                names = [s.name for s in self._data.get_systems()]
            except DataLayerError:
                names = []
            # только ДОБАВЛЯЕМ новые системы в списки — выбор пользователя
            # и фильтры не сбрасываются
            for combo in (self.region_anchor_combo,
                          getattr(self, "sync_region_anchor_combo", None)):
                if combo is None:
                    continue
                combo.blockSignals(True)
                for name in names:
                    if combo.findText(name) < 0:
                        combo.addItem(name)
                combo.blockSignals(False)
            self._populate_stations()
            self._refresh_station_combo(self.set_station_combo.currentData())
        elif status != "ok":
            log.warning("ed.db не пересобрана: %s", (result or {}).get("detail"))
            self.region_tray_message.emit(
                "База данных не пересобрана",
                "Синхронизация региона прошла, но объединение в базу данных "
                "дало ошибку (старый файл базы сохранён). "
                "Подробности — logs/app.log.")
        if self._db_rebuild_pending:
            self._db_rebuild_pending = False
            self._schedule_db_rebuild("pending")

    def _on_region_header_clicked(self, col: int):
        """Сортировка таблицы v2 по образцу v1 (U14): клик — сортировка,
        повторный клик той же колонки меняет направление."""
        if col == self._region_sort_col:
            order = (Qt.AscendingOrder if self._region_sort_order == Qt.DescendingOrder
                     else Qt.DescendingOrder)
        else:
            # F-TR-1: колонка 13 «Покупка: система/станция» — текстовая
            order = (Qt.AscendingOrder if col in (0, 1, 2, 13)
                     else Qt.DescendingOrder)
        self._region_sort_col, self._region_sort_order = col, order
        self._region_offers = sorted(
            self._region_offers, key=_region_sort_key(col),
            reverse=(order == Qt.DescendingOrder))
        self._populate_region_results(self._region_offers)

    def _populate_region_results(self, rows, sort_headers: bool = True):
        self.region_table.setRowCount(len(rows))
        for row, r in enumerate(rows):
            o = r.offer
            # R2-02: пометка контрабанды (движки выставляют offer.contraband;
            # быстрый путь несёт её в category — дубль гасим)
            cmark = _contraband_mark(getattr(o, "contraband", ""))
            cell_txt = _commodity_cell(o.commodity_name, o.category,
                                       o.margin_pct, o.symbol)
            if cmark and cmark not in (o.category or ""):
                cell_txt += " — %s" % cmark
            values = (o.sell_system_name, o.sell_station_name,
                      cell_txt,
                      "{:,}".format(r.buy_price).replace(",", " ")
                      if r.buy_price else "—",
                      "{:,}".format(r.sell_price).replace(",", " ")
                      if r.sell_price else "—",
                      "%.1f" % o.margin_pct,
                      str(o.volume_t),
                      "{:,}".format(o.profit_cr).replace(",", " "),
                      str(o.hops),
                      "%.1f" % o.distance_ly,
                      "%.1f" % o.time_min,
                      "{:,.0f}".format(o.cr_per_h).replace(",", " "),
                      age_flag_label(o.data_age_h, o.age_flag),
                      # F-TR-1: станция покупки видна в строке — дубли
                      # выдачи различимы (0–12 индексы не сдвинуты)
                      "%s — %s" % (o.buy_system_name, o.buy_station_name))
            # Тултип «Покупка: система — станция» (вердикт 03 §8.4 Г п.4):
            # станции purchases видны на ЛЮБОЙ видимой колонке строки — при
            # узком окне (1366×768) колонки 0-2 режутся, маршрут не теряется.
            buy_tip = "Покупка: %s — %s" % (o.buy_system_name,
                                            o.buy_station_name)
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                # Этап 08 (UXP-7, контур 2): нормализация тултипов ячеек.
                if col in (0, 1):
                    set_item_tooltip(item, "%s\n%s" % (text, buy_tip))
                elif col == 13:
                    set_item_tooltip(item, text)
                elif col == 2:
                    tip = _commodity_tooltip(o.commodity_name, o.symbol,
                                             o.category)
                    cb_note = _contraband_note(getattr(o, "contraband", ""))
                    if cb_note:
                        tip += "\n%s" % cb_note
                    tip += "\n%s" % buy_tip
                    set_item_tooltip(item, tip)
                elif col == 12:
                    # C-фикс (волна 3): AGE_COLORS красил колонку 11 (CR/час);
                    # цвет возраста — колонка 12 «Возраст данных».
                    # Этап 08 (U2-10): fallback — unknown-роль палитры
                    # (был #000000 — dark 1.37).
                    item.setForeground(QColor(
                        AGE_COLORS.get(o.age_flag, AGE_COLORS["unknown"])))
                    tip = "%s\n%s" % (text, AGE_TIP_MARKET)
                    if getattr(o, "age_flag", "") == "unknown":
                        # §8.3 Б: age_flag="unknown" — время рынка неизвестно,
                        # пояснение дословно (AGE_UNKNOWN_TIP).
                        tip += "\n%s" % AGE_UNKNOWN_TIP
                    set_item_tooltip(item, tip)
                self.region_table.setItem(row, col, item)
        # N4-3 (волна 3): покрытие выдачи — уникальные системы продажи строк,
        # свежие системы (<= FRESH_LIMIT_H) против устаревших.
        cov = getattr(self, "region_coverage_label", None)
        if cov is not None:
            best: dict = {}
            for r in rows:
                name = r.offer.sell_system_name
                age = getattr(r.offer, "data_age_h", None)
                if name and age is not None:
                    if name not in best or age < best[name]:
                        best[name] = age
            if best:
                fresh = sum(1 for a in best.values() if a < FRESH_LIMIT_H)
                total = len(best)
                older = total - fresh
                text = ("Покрытие текущей выдачи: %s из %s %s со свежими "
                        "ценами (<%.0f ч)" % (fresh, total,
                                              plural(total, "система",
                                                     "системы", "систем"),
                                              FRESH_LIMIT_H))
                if older:
                    text += "; %s старее" % plural(
                        older, "система", "системы", "систем")
                cov.setText(text)
                cov.setVisible(True)
            else:
                cov.setText("")
                cov.setVisible(False)
        if sort_headers:
            self._refresh_region_sort_headers()
        # Вердикт 03 §8.4: после каждой перестройки (поиск/сортировка/
        # пересчёт) — снятие устаревшего выделения + ПЕРЕПРИМЕНЕНИЕ фильтра
        # Ctrl+F (setRowHidden синхронно с новой выдачей, §2.5).
        self.region_table.clearSelection()
        self._apply_commodity_filter()

    def _refresh_region_sort_headers(self):
        """Стрелка сортировки таблицы v2 (текстовая, по образцу D16)."""
        col = 10 if self._region_sort_col is None else self._region_sort_col
        order = (Qt.DescendingOrder if self._region_sort_col is None
                 else self._region_sort_order)
        for i, name in enumerate(REGION_COLUMNS):
            arrow = ""
            if i == col:
                arrow = " ▼" if order == Qt.DescendingOrder else " ▲"
            item = QTableWidgetItem(name + arrow)
            item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            if i in REGION_HEADER_HINTS:
                set_item_tooltip(item, REGION_HEADER_HINTS[i])
            self.region_table.setHorizontalHeaderItem(i, item)

    def _open_region_details(self, row: int):
        if row < 0 or row >= len(self._region_offers):
            return
        r = self._region_offers[row]
        extra = self._offer_cache_extra(r.offer)
        extra["t_intra"] = float(self._settings.t_intra_min)
        extra["t_dock"] = float(self._settings.t_dock_min)
        extra["area_mode"] = getattr(self, "_region_area_mode", "anchor")
        extra["status_footer"] = self._status_footer_text(r.offer.sell_station_name)
        # Фича F9: мини-график истории цен товара (внутри модалки деталей v2)
        chart_box = None
        try:
            chart_box = self._make_offer_price_chart(
                [(r.offer.buy_system_name, r.offer.buy_station_name),
                 (r.offer.sell_system_name, r.offer.sell_station_name)],
                r.offer.symbol, r.offer.commodity_name)
        except Exception:  # noqa: BLE001 — детали полезны и без графика
            log.debug("История цен не встроена в детали контракта v2",
                      exc_info=True)
        _show_text_dialog(self, "Детали контракта",
                          self._region_offer_details_text(r, extra),
                          copy_route=True, extra_widget=chart_box)

    def _offer_cache_extra(self, o) -> dict:
        """Из последнего кэша региона достать для деталей реальные остаток/
        спрос и время обновления рынка у обеих станций."""
        out: dict = {}
        try:
            cache = (self._last_region or {}).get("cache") or {}
            systems = cache.get("systems") or []
            for sysname, stname, pkey in (
                    (o.buy_system_name, o.buy_station_name, "buy"),
                    (o.sell_system_name, o.sell_station_name, "sell")):
                sysrec = next((s for s in systems
                               if str(s.get("name")) == str(sysname)), None)
                if not sysrec:
                    continue
                strec = next((s for s in (sysrec.get("stations") or [])
                              if str(s.get("name")) == str(stname)), None)
                if not strec:
                    continue
                out[pkey + "_updated"] = strec.get("market_update_time")
                out[pkey + "_data_date"] = strec.get("data_date")
                out[pkey + "_body"] = strec.get("body_name")
                out[pkey + "_type"] = strec.get("station_type") or strec.get("type")
                coms = strec.get("commodities") or []
                crow = next((c for c in coms
                             if str(c.get("symbol")) == str(o.symbol)), None)
                if crow is not None:
                    out[pkey + "_stock"] = crow.get("supply")
                    out[pkey + "_demand"] = crow.get("demand")
        except Exception:  # noqa: BLE001 — детали полезны и без обогащения
            pass
        return out

    def _import_market_from_game(self):
        """Кнопка «Рынок из игры»: проверить Market.json -> записать в кэш и
        склад -> пересобрать БД и обновить поиск по свежему кэшу."""
        market = market_import.load_market_json()
        if market is None:
            msg = ("Файл Market.json не найден в папке журнала игры. Зайдите на "
                   "станцию в Elite Dangerous и откройте экран рынка — тогда "
                   "клиент создаст или обновит Market.json.")
            self.game_pos_label.setText("Рынок из игры: файл не найден")
            QMessageBox.information(self, "Рынок из игры", msg)
            return
        issue = market_import.freshness_issue(market)
        if issue:
            self.game_pos_label.setText("Рынок из игры: нужен свежий Market.json")
            QMessageBox.information(self, "Рынок из игры — проверка свежести", issue)
            return
        info = market_import.import_into_user_cache(market)
        anchor_name = info["system"]
        was_loading = self._loading_filters
        self._loading_filters = True
        try:
            self.region_anchor_combo.setCurrentText(anchor_name)
            self.sync_region_anchor_combo.setCurrentText(anchor_name)
        finally:
            self._loading_filters = was_loading
        self._settings.player_system = anchor_name
        self._update_region_cache_label()
        self.game_pos_label.setText(
            "Рынок из игры обновлён: %s / %s — активных позиций %d (Market.json, "
            "%s)" % (anchor_name, info["station"], info["n_commodities"],
                     fmt_data_date(info["timestamp"])))
        self._schedule_db_rebuild("game_Market.json")
        # Пункт 14 (волна 4): рынок станции — источник комбо «Продать товар»
        self._refresh_sell_commodities()
        self.region_tray_message.emit(
            "Рынок из игры загружен",
            "Станция «%s» (%s): %d позиций с реальным остатком и спросом из "
            "Market.json — без сетевых запросов." % (
                info["station"], anchor_name, info["n_commodities"]))
        log.info("Импорт Market.json выполнен: %s", info)
        if (not self._region_running and self._data is not None
                and self.ship_combo.currentData() is not None):
            self._proceed_region_search()

    def _on_region_results_context_menu(self, pos):
        """Контекстное меню строки v2: «Детали расчёта…» + «Построить сложный
        маршрут…» (D1 — якорь = станция покупки выбранного контракта) +
        «Взять маршрут в работу» (вердикт 03 §4.4 — строка берётся ТОЖЕ САМИМ
        механизмом: index.row() + тот же список _region_offers)."""
        index = self.region_table.indexAt(pos)
        if not index.isValid() or index.row() >= len(self._region_offers):
            return
        row = index.row()
        menu = QMenu(self)
        act_details = menu.addAction("Детали расчёта…")
        act_copy = menu.addAction("Копировать маршрут (текстом)")
        # UX-29 N4 (UX-2 Р-2.2): состав короткой строки отличается от полного
        # текста модалки «Копировать маршрут» — поясняем в тултипе пункта.
        act_copy.setToolTip(
            "Короткий текст: станция → система, товар, объём (без цен).\n"
            "Полный текст деталей — кнопка «Копировать маршрут»\n"
            "в «Деталях расчёта».")
        act_chain = menu.addAction("Построить сложный маршрут…")
        # Скрытая фильтром строка (только видимость, индексы целы) — пункт
        # трекера не предлагается (вердикт 03 §4.4 + §2.5).
        act_tracker = None
        if not self.region_table.isRowHidden(row):
            act_tracker = menu.addAction(self._tracker_menu_title())
            act_tracker.setToolTip(TRACKER_MENU_TIP)
        chosen = menu.exec(self.region_table.viewport().mapToGlobal(pos))
        if chosen is act_details:
            self._open_region_details(row)
        elif chosen is act_copy:
            o = self._region_offers[row].offer
            # Этап 08 (U4-3): буфер + баллун-подтверждение (раньше — тишина)
            self._copy_route_text(_region_clipboard_text(o),
                                  "Маршрут скопирован в буфер обмена.")
        elif chosen is act_chain:
            o = self._region_offers[row].offer
            self._open_chain_dialog(o.buy_system_name, o.buy_station_name,
                                    o.buy_station_id)
        elif act_tracker is not None and chosen is act_tracker:
            self._tracker_take_from_row("region", row)

    @staticmethod
    def _region_offer_details_text(r, extra: dict | None = None) -> str:
        """Детали контракта v2: смысл маршрута, предупреждения (аномалия/остаток 0),
        подстановка чисел, реальный остаток/спрос из кэша и даты рынков станций."""
        extra = extra or {}
        o = r.offer
        same_sys = (str(o.buy_system_name) == str(o.sell_system_name))
        lines = []
        if is_anomalous_margin(o.margin_pct):
            lines += [
                "Внимание: аномально высокая маржа (≥100 %) — сверьте цены и спрос "
                "на рынке в игре перед крупной закупкой.", ""]
        if extra.get("buy_stock") == 0:
            lines += [
                "Внимание: в данных указан остаток на складе продавца 0 — в игре "
                "этого товара сейчас может не быть в продаже.", ""]
        route_line = ("Маршрут: покупка «%s» (%s) → продажа «%s» (%s)"
                      % (o.buy_station_name, o.buy_system_name,
                         o.sell_station_name, o.sell_system_name))
        lines += [
            route_line,
        ]
        # F-TR-5 (06B волна 1, арбитраж 9): не обещать данных, которых не
        # будет, — строка «Планета/тело» печатается ТОЛЬКО когда поле реально
        # есть в кэше; сверка коллектора body_name — в CLIENT_CHECKS.md
        if extra.get("buy_body"):
            lines.append("  Планета/тело покупки: %s" % extra["buy_body"])
        if extra.get("sell_body"):
            lines.append("  Планета/тело продажи: %s" % extra["sell_body"])
        lines += [
            ("  Вид перелёта: внутри одной системы (без прыжков)"
             if extra.get("area_mode", "anchor") != "anchor" else
             ("  Вид перелёта: внутри одной системы (без прыжков, дистанция %.1f ly)"
              % o.distance_ly)) if same_sys else
            (("  Расстояние перелёта покупка → продажа: %.1f ly" % o.distance_ly)
             if extra.get("area_mode", "anchor") != "anchor" else
             ("  Расстояние до системы продажи от якоря: %.1f ly" % o.distance_ly)),
            _commodity_full_line(o.commodity_name, o.category, o.symbol),
            "",
            "Цены и объём:",
        ]
        if r.buy_price or r.sell_price:
            lines.append("  цены        = купить по %s CR / продать по %s CR" % (
                "{:,}".format(r.buy_price).replace(",", " ") if r.buy_price else "—",
                "{:,}".format(r.sell_price).replace(",", " ") if r.sell_price else "—"))
        lines += [
            "  маржа/т     = цена продажи %s − цена покупки %s = %d\u00A0CR" % (
                "{:,}".format(r.sell_price).replace(",", " ") if r.sell_price else "—",
                "{:,}".format(r.buy_price).replace(",", " ") if r.buy_price else "—",
                o.unit_margin_cr),
            "  маржа, %%   = %.1f\u00A0%% (спред к цене покупки)" % o.margin_pct,
        ]
        if extra.get("buy_stock") is not None or extra.get("sell_demand") is not None:
            lines.append(
                "  на рынках   = остаток у продавца: %s т; спрос у покупателя: %s "
                "(0 в данных модели = не ограничивает объём, если не включены "
                "«Только в наличии» / «Строгий спрос»)" % (
                    extra.get("buy_stock") if extra.get("buy_stock") is not None else "—",
                    extra.get("sell_demand") if extra.get("sell_demand") is not None else "—"))
        lines += [
            "  объём       = минимум из: трюм, капитал/цена, предложение, спрос = "
            "%d\u00A0т" % o.volume_t,
            "  прибыль     = %d × %d = %d\u00A0CR"
            % (o.volume_t, o.unit_margin_cr, o.profit_cr),
        ]
        if extra.get("area_mode", "anchor") != "anchor":
            lines.append(
                "  время       = %.1f\u00A0мин — односторонний рейс «купил A → "
                "продал B» (перелёт плеча + 2×посадка/торговля [ОЦЕНКА], обратное "
                "плечо НЕ прибавляется; параметры — «Настройки»)" % o.time_min)
        elif o.hops == 0:
            if "t_intra" in extra and "t_dock" in extra:
                lines.append(
                    "  время       = %.1f\u00A0мин = 2×перелёт внутри системы (%.1f) "
                    "+ 3×посадка/торговля (%.1f) — модель [ОЦЕНКА]"
                    % (o.time_min, extra["t_intra"], extra["t_dock"]))
            else:
                lines.append(
                    "  время       = %.1f\u00A0мин (перелёт внутри системы и "
                    "посадки, без прыжков; [ОЦЕНКА])" % o.time_min)
        else:
            lines.append(
                "  время       = %.1f\u00A0мин (%s суммарно; [ОЦЕНКА] время "
                "перелёта и посадки — см. «Настройки»)"
                % (o.time_min,
                   plural(o.hops, "хоп", "хопа", "хопов")))
        lines += [
            "  CR/час      = %d\u00A0CR / %.1f\u00A0мин × 60 = %s\u00A0CR/час" % (
                o.profit_cr, o.time_min,
                "{:,.0f}".format(o.cr_per_h).replace(",", " ")),
            "",
            "Источник и свежесть данных:",
            "  источник: %s" % o.source,
        ]
        upd_buy = extra.get("buy_updated") or extra.get("buy_data_date") or o.data_date
        upd_sell = extra.get("sell_updated") or extra.get("sell_data_date")
        if upd_sell:
            lines.append("  рынок покупки обновлён: %s" % fmt_data_date(upd_buy))
            lines.append("  рынок продажи обновлён: %s" % fmt_data_date(upd_sell))
        else:
            lines.append("  рынок продажи обновлён (дата цен): %s" % fmt_data_date(upd_buy))
        lines.append("  возраст пары — берётся СТАРШИЙ из двух рынков: %.1f ч (%s)" % (
            o.data_age_h, AGE_LABELS.get(o.age_flag, o.age_flag)))
        lines.append(
            ("  прыжков на плече покупка → продажа: %d (не от якоря)" % o.hops)
            if extra.get("area_mode", "anchor") != "anchor"
            else ("  переходов между системами: %d" % o.hops))
        if extra.get("status_footer"):
            lines += ["", extra["status_footer"]]
        return "\n".join(lines)

    def _update_disclaimer(self):
        """Дисклеймер M5: данные от <data_date>; цены могут отличаться;
        «вся вселенная» = синхронизированные системы."""
        data_date = None
        n_systems = 0
        if self._data is not None:
            try:
                data_date = self._data.get_economy_data_date()
            except Exception:  # noqa: BLE001
                data_date = None
            try:
                n_systems = len(self._data.get_systems())
            except Exception:  # noqa: BLE001
                n_systems = 0
        # D11/U4: дата по-человечески («26.12.2026 21:41 UTC (N ч назад)»),
        # без сырого ISO с T/Z.
        date_txt = fmt_data_date(data_date) if data_date else "нет данных"
        self.disclaimer.setText(
            # UX-29 N4 (UX-1 §3 №10): плашка о природе «контрактов» — ПЕРВАЯ
            # фраза дисклеймера (ключевая для новичка: само название вкладки
            # «Поиск контрактов» вводит в заблуждение).
            # Фича F8 (пакет 2026-12-29, п. «в»): честная плашка о природе
            # «контрактов» — игровых заданий (миссий) в данных программы нет
            "Контракты программы — торговые маршруты «купить → продать», а не "
            "игровые задания: заданий (bounty/passenger/exploration и т.п.) "
            "в данных программы нет. "
            "Данные от %s. Цены в игре могут отличаться от показанных. "
            "«Вся вселенная» = синхронизированные системы (%s). "
            "Расчёт времени — модель [ОЦЕНКА], настраивается в «Настройках». "
            # M3-пробел + Permit-ветвь B (вердикт 03 §7.2 правка 1): данных о
            # permits/репутации в проекте НЕТ — честно говорим об этом и
            # отправляем сверять доступ в карту галактики игры.
            "Разрешения (permits) и репутация фракций станций не проверяются: "
            "программа не знает ваши полученные разрешения и не имеет "
            "проверенного списка закрытых систем. Перед дальним рейсом "
            "проверяйте доступ в карте галактики игры. Community-справочник: "
            "https://inara.cz/elite/logbook/78774/ (данные сообщества, могут "
            "устаревать; у вас разрешение уже могло быть получено)."
            % (date_txt, plural(n_systems, "система", "системы", "систем")))

    def _load_filters(self):
        """Заполнение комбо из DataLayer (или фейка). Данные могут быть
        недоступны — тогда комбо пустые, состояние error. Программная
        установка комбо — под флагом _loading_filters: зонд покрытия (§6.3)
        НЕ запускается на программную смену якоря."""
        self._loading_filters = True
        self.region_max_hops_spin.blockSignals(True)
        self.region_max_hops_spin.setValue(int(self._settings.max_hops or 0))
        self.region_max_hops_spin.blockSignals(False)
        # Этап 08 (U4-2): восстановление строгих фильтров из настроек —
        # getattr-дефолты (совместимость со settings.py без полей U4-2);
        # программная установка под _loading_filters — settings не перезапись
        self.strict_stock_chk.setChecked(
            bool(getattr(self._settings, "strict_stock", True)))
        self.strict_demand_chk.setChecked(
            bool(getattr(self._settings, "strict_demand", False)))
        # Фича F8: строгая пала + категория товара из настроек (восстановление
        # — программная установка под _loading_filters, handler не срабатывает)
        self.strict_landing_chk.setChecked(
            bool(getattr(self._settings, "ship_strict_landing", False)))
        self._populate_search_category_combo()
        # Контракт точки закупки (вердикт 03 §8.2 Б): восстановление из
        # настроек — программная установка под _loading_filters (handler
        # не срабатывает: ни сохранения, ни пересчёта). До раннего return
        # при отсутствии данных — комбо существует всегда.
        bp_idx = self.buy_point_combo.findData(
            str(getattr(self._settings, "buy_point_mode", "any") or "any"))
        self.buy_point_combo.setCurrentIndex(bp_idx if bp_idx >= 0 else 0)
        if self._data is None:
            self._loading_filters = False
            self._sync_cargo_spins_from_settings()
            self._update_active_filters_label()  # Этап 08 (U4-2)
            return
        try:
            systems = self._data.get_systems()
        except DataLayerError:
            systems = []
        self.system_combo.clear()
        for sys_info in systems:
            self.system_combo.addItem(sys_info.name, sys_info.id64)
        # v2: система-якорь — синхронизированные системы (комбо редактируемое:
        # можно ввести любую систему вручную) + «Система игрока» из настроек
        # всегда в списке (даже если её нет в ed.db) и по умолчанию выбрана
        self.region_anchor_combo.clear()
        self.region_anchor_combo.addItems(
            [sys_info.name for sys_info in systems])
        player_sys = (self._settings.player_system or "").strip()
        if player_sys and self.region_anchor_combo.findText(player_sys) < 0:
            self.region_anchor_combo.insertItem(0, player_sys)
        try:
            ships = self._data.get_ships()
        except DataLayerError:
            ships = []
        self.ship_combo.clear()
        for ship in ships:
            self.ship_combo.addItem(ship.name, ship)
        s = self._settings
        # itemData у ship_combo — объект ShipInfo, поэтому ищем по ТЕКСТУ
        # (itemText = ship.name); findData(s.ship_name) строку с объектом не
        # сравнивал и оставлял индекс 0 (первый корабль вместо корабля настроек)
        idx = self.ship_combo.findText(s.ship_name)
        if idx >= 0:
            self.ship_combo.setCurrentIndex(idx)
        sys_idx = self.system_combo.findText(s.player_system)
        if sys_idx >= 0:
            self.system_combo.setCurrentIndex(sys_idx)
        self._populate_stations()
        # v2: дефолты блока «От текущей точки»: якорь — player_system (или
        # первая синхронизированная; без данных — Sol), радиус — settings/2×jump
        if systems:
            anchor_idx = self.region_anchor_combo.findText(s.player_system)
            self.region_anchor_combo.setCurrentIndex(
                anchor_idx if anchor_idx >= 0 else 0)
        else:
            self.region_anchor_combo.setCurrentText(s.player_system or "Sol")
        # Программная установка (NIT/BD-8): без valueChanged — радиус не
        # «persist-ится» обратно и не перезаписывается при перезаполнении
        self.region_radius_spin.blockSignals(True)
        self.region_radius_spin.setValue(self._default_region_radius())
        self.region_radius_spin.blockSignals(False)
        self._update_region_hint()
        self._sync_cargo_spins_from_settings()
        # Дублирующий блок на вкладке «Синхронизация»: тот же список систем,
        # то же значение якоря и радиуса
        self.sync_region_anchor_combo.clear()
        self.sync_region_anchor_combo.addItems(
            [self.region_anchor_combo.itemText(i)
             for i in range(self.region_anchor_combo.count())])
        self.sync_region_anchor_combo.setCurrentText(
            self.region_anchor_combo.currentText())
        # Этап 08 (U4-1): программная установка дублей — под guard
        # зеркалирования (valueChanged/toggled не должны переносить значение
        # обратно и триггерить persist)
        self._anchor_mirroring = True
        try:
            self.sync_region_radius_spin.setValue(
                self.region_radius_spin.value())
            self.sync_region_only_anchor_chk.setChecked(
                self.region_only_anchor_chk.isChecked())
        finally:
            self._anchor_mirroring = False
        self.capital_edit.setText(str(s.capital_cr))
        mode_idx = self.mode_combo.findData(s.mode)
        if mode_idx >= 0:
            self.mode_combo.setCurrentIndex(mode_idx)
        # U6/CR-4: max_price_age_h=None — легальное значение («без фильтра»):
        # чекбокс «фильтровать по возрасту» ВЫКЛЮЧЕН; спинбокс держит разумное
        # значение 6 ч на случай, если пользователь включит фильтр. Числовое
        # значение настроек — фильтр включён (настройки = дефолты, U9).
        if s.max_price_age_h is None:
            self.age_check.setChecked(False)
            self.age_edit.setValue(6)
        else:
            self.age_check.setChecked(True)
            self.age_edit.setValue(int(round(s.max_price_age_h)))
        self.min_profit_edit.setValue(s.min_profit_cr)
        self.min_margin_edit.setValue(s.min_margin_pct)
        self._loading_filters = False
        self._update_active_filters_label()  # Этап 08 (U4-2)
        self._update_region_cache_label()

    def _populate_stations(self, preferred_station_name: str | None = None):
        """Комбо «Станция игрока» — станции ВЫБРАННОЙ в «Система игрока» системы
        (раньше сюда сваливались станции всех 290+ систем подряд с одинаковыми
        именами, а в петлях выбранная станция вообще игнорировалась).
        Программное заполнение блокирует сигналы, чтобы не переключать схему."""
        combo = self.station_combo
        combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem("любая станция системы", None)
            sys_id = self.system_combo.currentData()
            sys_name = self.system_combo.currentText().strip()
            items: list[tuple[str, object]] = []
            if self._data is not None and sys_id is not None:
                try:
                    for st in self._data.get_stations(sys_id):
                        items.append((st.station_name, st.station_id))
                except DataLayerError as exc:
                    # Вердикт 05 §6.1 место 1: тихий фолбэк заменён логом.
                    log.warning("Станции системы %r не прочитаны "
                                "(DataLayerError) — фолбэк на кэш региона: %s",
                                sys_name, exc)
            if not items and sys_name:
                for rec in sync_service.stations_from_region_caches(sys_name):
                    items.append((rec["name"], rec.get("id")))
            for name, sid in items:
                combo.addItem(name, sid)
            want_idx = 0
            if preferred_station_name:
                want_idx = next((i for i in range(1, combo.count())
                                 if combo.itemText(i).lower()
                                 == preferred_station_name.lower()), 0)
            elif (sys_name and sys_name.lower()
                  == (self._settings.player_system or "").lower()
                  and self._settings.player_station_id is not None):
                found = combo.findData(self._settings.player_station_id)
                if found > 0:
                    want_idx = found
            combo.setCurrentIndex(want_idx)
        finally:
            combo.blockSignals(False)

    def _on_search_system_changed(self, _idx):
        # Смена «Системы игрока» — список станций строго пересобирается по ней;
        # в петлях ищем только внутри этой системы (см. run_search).
        self._populate_stations()

    def _on_station_combo_changed(self, _idx):
        if self._loading_filters:
            return
        if self.station_combo.currentData() is not None:
            # Пользователь явно указал конкретную станцию — ищем ОТ НЕЁ, а не
            # игнорируем её в режиме «петли» (причина жалобы со старой точкой).
            idx = self.mode_combo.findData("from_station")
            if idx >= 0 and self.mode_combo.currentIndex() != idx:
                self.mode_combo.blockSignals(True)
                self.mode_combo.setCurrentIndex(idx)
                self.mode_combo.blockSignals(False)

    def _on_search_ui_mode_changed(self, *_args):
        self._apply_search_ui_mode_visibility()
        # F-TR-6 (волна 3): метка стартового режима следует за radio-кнопкой
        self._update_mode_note()
        # UX-29 N4 (UX-2 С3): строка активных фильтров зависит от режима
        # (строгая пала выводится только в обычном режиме поиска).
        self._update_active_filters_label()
        is_reg = self.search_mode_region_rb.isChecked()
        self._settings.search_ui_mode = "region" if is_reg else "system"
        if not getattr(self, "_loading_filters", False):
            try:
                save_settings(self._settings)
            except OSError as exc:
                log.warning("search_ui_mode: настройки не сохранены: %s", exc)

    def _update_mode_note(self):
        """F-TR-6 (волна 3): пояснение под mode_bar — что автопоиск при
        старте выполнил ОБЫЧНЫЙ поиск, региональный — по кнопке."""
        lbl = getattr(self, "mode_note_label", None)
        if lbl is None:
            return
        if self.search_mode_region_rb.isChecked():
            lbl.setText(
                "Автопоиск при старте выполнил ОБЫЧНЫЙ поиск (текущая "
                "система, офлайн). Региональный поиск — кнопка «Лучшие "
                "контракты отсюда».")
        else:
            lbl.setText("")

    def _apply_search_ui_mode_visibility(self):
        is_reg = self.search_mode_region_rb.isChecked()
        self.filters_group.setVisible(not is_reg)
        self.grp_region_group.setVisible(is_reg)
        # Компоновка должна пересчитать минимальную высоту окна под одну панель
        page = self.search_tab if hasattr(self, "search_tab") else self.tabs.widget(0)
        if page is not None and page.layout() is not None:
            page.layout().activate()

    # ------------------------- быстрый фильтр товара Ctrl+F (вердикт 03 §2)

    def _build_commodity_filter_row(self, table) -> QWidget:
        """Ряд «поле фильтра + индикатор «Показано X из Y»» (строго над
        таблицей; строка ВИДНА ВСЕГДА — постоянная высота, скрытие дало бы
        «прыжок» таблицы, S4-r1 §3.2). Кнопка «Очистить фильтр» НЕ вводится
        (минимализм): очистка = Esc или стирание текста (§2.6)."""
        row = QWidget()
        hbox = QHBoxLayout(row)
        hbox.setContentsMargins(0, 0, 0, 0)
        edit = QLineEdit()
        edit.setPlaceholderText("Фильтр по товару (EN, символ, RU)…")
        # N-1 (вердикт 08 §7.2): нативный «×» при непустом тексте.
        edit.setClearButtonEnabled(True)
        # N-1 + N-13 (вердикт 08 §7.2): хвост про счётчик + хвост «Подробнее».
        edit.setToolTip(
            "Быстрый фильтр видимых строк по названию товара (EN или RU) и "
            "символу товара. Фильтр скрывает только показ строк — расчёт "
            "прибыли, сортировка и выбор маршрута не меняются. Горячие "
            "клавиши: Ctrl+F — фокус в поле, Esc — очистить. "
            "Счётчик «Показано X из Y» появляется справа от поля при вводе "
            "текста. Подробнее — вкладка «Помощь».")
        edit.textChanged.connect(self._on_commodity_filter_changed)
        # Esc В поле фильтра: очистить текст (фильтр снят — видны все строки)
        # и вернуть фокус на таблицу; Esc вне поля — без действия
        # (WidgetShortcut — срабатывает только в самом поле)
        esc = QShortcut(QKeySequence(Qt.Key.Key_Escape), edit)
        esc.setContext(Qt.ShortcutContext.WidgetShortcut)
        esc.activated.connect(
            lambda e=edit, t=table: self._on_commodity_filter_esc(e, t))
        ind = QLabel("")
        ind.setVisible(False)
        ind.setToolTip(
            "Сколько строк таблицы показано с учётом быстрого фильтра. "
            "Полная выдача поиска — всегда выше или равна.")
        hbox.addWidget(edit, 1)
        hbox.addWidget(ind)
        self._commodity_filters.append((edit, ind, table))
        return row

    def _commodity_match(self, o, text: str) -> bool:
        """Предикат фильтра (вердикт 03 §2.4): подстрока регистронезависимо
        по 4 полям — EN-имя, символ, RU-имя (если есть в словаре i18n),
        категория. Пометка контрабанды — НЕ поле товара, не сопоставляется."""
        if not text:
            return True
        fields = [str(getattr(o, "commodity_name", "") or ""),
                  str(getattr(o, "symbol", "") or ""),
                  str(getattr(o, "category", "") or "")]
        try:
            hit = i18n.lookup(symbol=str(getattr(o, "symbol", "") or ""),
                              name=str(getattr(o, "commodity_name", "") or ""))
        except Exception:  # noqa: BLE001 — словарь недоступен: EN/символ/категория
            hit = None
        if hit and hit.get("ru"):
            fields.append(str(hit["ru"]))
        return any(text in f.lower() for f in fields if f)

    def _on_commodity_filter_changed(self, _text: str):
        """Живая фильтрация textChanged (без дебаунса — predicate дёшев:
        таблицы — сотни строк). Текст фильтра ОБЩИЙ для обеих таблиц:
        второе поле синхронизируется (состояние одно)."""
        sender = self.sender()
        text = sender.text() if isinstance(sender, QLineEdit) else ""
        self._commodity_filter_text = text
        for edit, _ind, _table in self._commodity_filters:
            if edit is not sender and edit.text() != text:
                edit.blockSignals(True)
                edit.setText(text)
                edit.blockSignals(False)
        self._apply_commodity_filter()

    def _on_commodity_filter_esc(self, edit: QLineEdit, table):
        """Esc в поле фильтра: очистить текст (фильтр снят — видны все
        строки) и вернуть фокус на таблицу; если поле уже пусто — только
        фокус (вердикт 03 §2.3)."""
        if edit.text():
            edit.setText("")  # textChanged -> фильтр снят + синхронизация
        else:
            self._apply_commodity_filter()
        table.setFocus()

    def _apply_commodity_filter(self):
        """setRowHidden по предикату — ТОЛЬКО видимость строк (§2.2):
        индексы _offers/_region_offers сохраняются, детали/меню/Enter не
        ломаются. Пустой текст — все строки принудительно видимы (страховка
        от протечки состояния). Скрытая выделенная строка — clearSelection."""
        text = (self._commodity_filter_text or "").strip().lower()
        for _edit, ind, table in self._commodity_filters:
            offers = (self._offers if table is self.results_table
                      else self._region_offers)
            rows = table.rowCount()
            if not text:
                for row in range(rows):
                    table.setRowHidden(row, False)
                ind.setText("")
                ind.setVisible(False)
                continue
            visible = 0
            for row in range(rows):
                o = offers[row] if row < len(offers) else None
                if o is not None and table is self.region_table:
                    # _region_offers хранит _RegionRow (offer + цены) —
                    # предикату нужен сам offer
                    o = getattr(o, "offer", o)
                match = self._commodity_match(o, text) if o is not None \
                    else False
                table.setRowHidden(row, not match)
                if match:
                    visible += 1
            ind.setText("Показано %d из %d" % (visible, len(offers)))
            ind.setVisible(True)
            cur = table.currentRow()
            if 0 <= cur < rows and table.isRowHidden(cur):
                table.clearSelection()

    def _reset_commodity_filter(self):
        """СБРОС фильтра (пустое поле + индикатор скрыт + все строки видимы)
        — при КОМАНДЕ пользователя запустить новый поиск (§2.5)."""
        self._commodity_filter_text = ""
        for edit, ind, table in self._commodity_filters:
            if edit.text():
                edit.blockSignals(True)
                edit.setText("")
                edit.blockSignals(False)
            ind.setText("")
            ind.setVisible(False)
            for row in range(table.rowCount()):
                table.setRowHidden(row, False)

    def _focus_commodity_filter(self):
        """Ctrl+F: видимая страница результатов -> фокус+выделение в её поле
        фильтра. Повторный Ctrl+F идемпотентен (только повторно выделяет)."""
        page = self.states.currentWidget() if hasattr(self, "states") else None
        table = None
        if page is self._results_page:
            table = self.results_table
        elif page is self._region_results_page:
            table = self.region_table
        if table is None:
            return
        for edit, _ind, t in self._commodity_filters:
            if t is table:
                edit.setFocus()
                edit.selectAll()
                return

    def _set_search_notes(self, lines):
        """Показать (или скрыть при пустом списке) строку пояснений над таблицей."""
        lbl = getattr(self, "search_notes_label", None)
        if lbl is None:
            return
        clean = [str(x) for x in (lines or []) if x]
        if clean:
            lbl.setText("\n".join(clean))
            lbl.setVisible(True)
        else:
            lbl.setText("")
            lbl.setVisible(False)

    def _region_scope_note_lines(self, cache, amode, only_a, intra_hidden,
                                 cfg) -> list[str]:
        anchor = str((cache.get("anchor") or {}).get("name")
                     or self.region_anchor_combo.currentText().strip())
        # Вердикт 03 §8.2 Г: при "my_station" ограничением занимается плашка
        # точки закупки («Закупка только на: …» / fallback); при "any" —
        # информационная строка о станции из НАСТРОЕК (сужения нет).
        home_name = None
        if amode == "anchor" and self._buy_point_mode_value() != "my_station":
            home_name = _anchor_home_station_name(
                cache, self._settings.player_station_id)
        return _region_scope_notes(
            anchor, amode, only_a,
            float(self.region_radius_spin.value()),
            int(self.area_jumps_spin.value()),
            intra_hidden=intra_hidden, home_station_name=home_name)

    def _buy_point_mode_value(self) -> str:
        """buy_point_mode из настроек (валидация — слой settings; здесь
        оборонительно: мусор -> "any")."""
        mode = str(getattr(self._settings, "buy_point_mode", "any")
                   or "any").lower()
        return mode if mode in ("any", "my_station") else "any"

    def _buy_point_resolve(self, cache, anchor: str):
        """Резолв точки закупки (вердикт 03 §8.2 В-Г): "any" -> None (без
        резолва, home_station_id=None); "my_station" -> _buy_point_resolve_in_cache
        по станциям источника. Сужение только при status=="ok"."""
        if self._buy_point_mode_value() != "my_station":
            return None
        bp = _buy_point_resolve_in_cache(cache, anchor)
        note, lw = _buy_point_note_and_log(
            bp.get("status", "no_docked"), bp.get("station", ""),
            bp.get("system", ""), bp.get("n", 0))
        bp = dict(bp)
        bp["note"] = note
        bp["log_warning"] = lw
        return bp

    def _apply_buy_point_result(self, bp):
        """Обогащение резолва точки закупки из РЕЗУЛЬТАТА воркера плашкой и
        логом (вердикт 03 §8.2 Д-Е): ОДИН log.warning на поиск; плашка — в
        search_notes_label через _search_notes_lines. None при "any"."""
        if not bp:
            return None
        bp = dict(bp)
        note, lw = _buy_point_note_and_log(
            bp.get("status", "no_docked"), bp.get("station", ""),
            bp.get("system", ""), bp.get("n", 0))
        bp["note"] = note
        bp["log_warning"] = lw
        if lw:
            log.warning("%s", lw)
        return bp

    def _search_notes_lines(self, cache, amode, only_a, intra_hidden, cfg,
                            source_note: str | None = None, bp=None,
                            warnings=None, age_hidden=None,
                            age_val: float | None = None) -> list[str]:
        """Единая сборка строк search_notes_label (вердикт 03 §8): 1-я строка
        — «Источник:» (§8.1 Д), затем охват, точка закупки, сгруппированные
        предупреждения движка, age_hidden (§8.3 А)."""
        lines: list[str] = []
        if source_note:
            lines.append(source_note)
        lines.extend(self._region_scope_note_lines(cache, amode, only_a,
                                                   intra_hidden, cfg))
        if bp and bp.get("note"):
            lines.append(bp["note"])
        grouped = _grouped_warning_lines(warnings)
        lines.extend(grouped)
        if age_hidden is not None and age_val and age_hidden > 0:
            lines.append(_age_hidden_note(age_val, age_hidden))
        return lines

    def _source_note_for_cache(self, cache) -> str | None:
        """Честная строка «Источник:» первой строкой search_notes_label
        (вердикт 03 §8.1 Д) — данные ЛОКАЛЬНЫЕ (meta уже загруженного кэша,
        без сети и тяжёлого парсинга). None — кэш неизвестен."""
        if not isinstance(cache, dict):
            return None
        meta = cache.get("meta") or {}
        systems = [s for s in (cache.get("systems") or [])
                   if isinstance(s, dict)]
        n_st = sum(len([st for st in (s.get("stations") or [])
                        if isinstance(st, dict)]) for s in systems)
        n_word = plural(n_st, "станция", "станции", "станций")
        if str(meta.get("source") or "") == "fast":
            return ("Источник: быстрый кэш рынков — %d %s (время рынка станции "
                    "— в колонке «Возраст данных»; id станций — игровой "
                    "MarketID)." % (n_st, n_word))
        gen_raw = str(meta.get("generated_at") or "")
        if gen_raw:
            return ("Источник: сохранённый региональный кэш от %s — %d %s."
                    % (fmt_data_date(gen_raw), n_st, n_word))
        return ("Источник: сохранённый региональный кэш (возраст неизвестен) "
                "— %d %s." % (n_st, n_word))

    def _buy_point_log_value(self) -> str:
        """Значение поля buy_point строки SEARCH_DONE (вердикт 03 §8.5):
        "any" либо "my_station[:станция]" (имя — из резолва последнего поиска)."""
        if self._buy_point_mode_value() != "my_station":
            return "any"
        bp = self._buy_point_ctx or {}
        if bp.get("station"):
            return "my_station:%s" % bp["station"]
        return "my_station"

    def _log_search_done(self, ctx: dict | None, n: int,
                         reason: str | None = None, source: str | None = None,
                         buy_point: str | None = None,
                         anchor: str | None = None,
                         radius: float | None = None) -> None:
        """Одна строка log.info SEARCH_DONE на завершённый поиск (вердикт
        03 §8.5): поля из ctx, записанного при ЗАПУСКЕ поиска — без сети и
        без тяжёлого парсинга в UI-потоке. Вызывается ДО ранних return."""
        ctx = ctx or {}
        mode = str(ctx.get("mode") or self._economy_mode())
        log.info("%s", search_done_line(
            mode,
            source or str(ctx.get("source") or "region_cache"),
            anchor if anchor is not None else str(ctx.get("anchor") or ""),
            radius if radius is not None else float(ctx.get("radius") or 0.0),
            str(ctx.get("area_mode") or "-"),
            bool(ctx.get("only_anchor")),
            ("%g h" % float(ctx.get("age_val") or 0.0))
            if ctx.get("age_on") else "off",
            int(ctx.get("min_profit") or 0),
            float(ctx.get("min_margin") or 0.0),
            buy_point if buy_point is not None else self._buy_point_log_value(),
            n, reason))

    def _recalc_region_view(self, amode: str | None = None) -> bool:
        """Локальный пересчёт видимой выдачи региона по уже загруженному кэшу
        (без сети и диска) под текущий выбор охвата и галочку «Только система
        якоря». Используется при смене охвата и автопересчёте фильтров.
        Вердикт 03 §8: точка закупки резолвится по кэшу-ИСТОЧНИКУ, предупреждения
        движка не теряются (агрегация по типу + лог + плашка)."""
        cache = (self._last_region or {}).get("cache")
        anchor = (self._last_region or {}).get("anchor")
        if not cache or not anchor:
            return False
        amode = amode or self.area_mode_combo.currentData() or "anchor"
        cfg = self._v2_cfg_from_form(float(self.region_radius_spin.value()))
        if cfg is None:
            return False
        only_a = self.region_only_anchor_chk.isChecked()
        area_jumps = int(self.area_jumps_spin.value())
        # Контракт точки закупки (§8.2 Г): сужение только при "my_station"
        # и успешном резолве по ключу (имя+система) в этом кэше.
        bp = self._buy_point_resolve(cache, anchor)
        if bp is not None:
            if bp.get("home_station_id") is not None:
                cfg = replace(cfg, home_station_id=bp["home_station_id"])
            if bp.get("log_warning"):
                log.warning("%s", bp["log_warning"])
            self._buy_point_ctx = bp
        warnings: list = []
        offers, intra_hidden = _compute_region_offers(
            cache, cfg, area_mode=amode, only_anchor=only_a,
            area_jumps=area_jumps, on_warning=warnings.append)
        # Предупреждения движка при тихом пересчёте НЕ теряются
        # (вердикт 03 §8.2 Е): агрегация по типу + log.warning на группу.
        for g in _grouped_warning_lines(warnings):
            log.warning("Пересчёт региона «%s»: %s", anchor, g)
        ranked = rank_interstellar_offers(offers)
        idx = _price_index(cache)
        rows = [_RegionRow(o, *_prices_of(idx, o)) for o in ranked]
        self._region_area_mode = amode
        self._region_offers = rows
        self._region_sort_col = None
        self._region_sort_order = Qt.DescendingOrder
        if rows:
            self._populate_region_results(rows)
            self.states.setCurrentWidget(self._region_results_page)
        else:
            self._show_region_empty({
                "anchor": anchor,
                "radius_ly": float(self.region_radius_spin.value()),
                "only_anchor": only_a, "area_mode": amode,
                "area_jumps": area_jumps})
        scope_lines = self._region_scope_note_lines(
            cache, amode, only_a, intra_hidden, cfg)
        self._set_search_notes(self._search_notes_lines(
            cache, amode, only_a, intra_hidden, cfg,
            source_note=self._source_note_for_cache(cache), bp=bp,
            warnings=warnings))
        if hasattr(self, "region_note_label"):
            if (amode in ("radius", "jumps") and only_a
                    and _cache_only_anchor_systems(cache, anchor)):
                # Клетки 6/8 (§8.1 В): честная подпись intra-only-кэша
                self.region_note_label.setText(ONLY_ANCHOR_PLATE)
                self.region_note_label.setVisible(True)
            elif amode != "anchor" and scope_lines:
                self.region_note_label.setText(scope_lines[0])
                self.region_note_label.setVisible(True)
            else:
                # Текст не затираем (метка возраста читается пересчётом), но
                # старое описание чужого охвата прячем, чтобы не путать игрока.
                self.region_note_label.setVisible(False)
        return True

    def _on_area_mode_changed(self, _idx):
        if not hasattr(self, "area_hint_label"):
            return
        mode = self.area_mode_combo.currentData() or "anchor"
        if hasattr(self, "area_jumps_spin"):
            self.area_jumps_spin.setEnabled(mode == "jumps")
        chk = getattr(self, "region_only_anchor_chk", None)
        only_a = bool(chk.isChecked()) if chk is not None else False
        if hasattr(self, "region_radius_spin"):
            # ED-36 (F4, пакет фич 2026-12-29): активность спина «Радиус»
            # зависит от охвата и галочки — обновляем при смене охвата.
            self.region_radius_spin.setEnabled(
                _radius_spin_enabled(mode, only_a))
        anchor_hint = (
            "Режим «Покупка в системе-якоре» вместе с «Только система якоря»: "
            "покупка на станциях системы-якоря, продажа — на других станциях "
            "ЭТОЙ ЖЕ системы (без прыжков). Время — модель петли [ОЦЕНКА]."
            if only_a else
            "Режим «Покупка в системе-якоре»: покупаем товары в системе-якоре, "
            "везём продавать ТОЛЬКО в соседние системы (продажа внутри самого "
            "якоря скрыта — включите «Только система якоря» для сделок внутри "
            "системы). Время — модель петли [ОЦЕНКА].")
        hints = {
            "anchor": anchor_hint,
            "system": "Не опирается на товары якоря: сделки «купить на одной "
                      "станции системы → продать на другой» внутри системы "
                      "якоря. Прыжков 0, рейс в одну сторону (время — модель "
                      "[ОЦЕНКА] без обратного плеча).",
            "radius": "Не опирается на товары якоря: ищет лучшие пары «покупка A "
                      "→ продажа B» между ЛЮБЫМИ станциями систем в радиусе R ly "
                      "(поле «Радиус»). Рейс в одну сторону без обратного плеча; "
                      "лимит «Макс. прыжков до цели» ограничивает плечо A→B.",
            "jumps": "Не опирается на товары якоря: пары «покупка A → продажа B» "
                     "между станциями систем в пределах N прыжков от якоря (N — "
                     "спин рядом). Учитываются системы внутри загруженного кэша "
                     "радиуса R ly; рейс в одну сторону [ОЦЕНКА].",
        }
        hint = hints.get(mode, "")
        # Вердикт 03 §8.1 В (ГЧ п.5 — «пояснять, не сужать»): клетки 3/4
        # (system при любой галочке) и 6/8 (radius/jumps при only_anchor).
        # Дословные фразы S5-r2 OI-5; клетки 1-5/7 не менять.
        if mode == "system":
            hint += (" В этом охвате галочка «Только система якоря» на выдачу "
                     "не влияет — охват и есть система якоря.")
        elif mode in ("radius", "jumps") and only_a:
            hint += (" Галочка «Только система якоря» в этом охвате не сужает "
                     "выдачу: охват задаёт радиус (или число прыжков). Галочка "
                     "определяет, какой кэш будет загружен при следующем поиске "
                     "или синхронизации.")
        self.area_hint_label.setText(hint)
        # При смене охвата сразу пересчитываем уже показанную выдачу по
        # локальному кэшу — пользователь не остаётся со старым набором строк.
        page = (self.states.currentWidget() if hasattr(self, "states")
                else None)
        empty_region = (page is getattr(self, "_empty_page", None)
                        and getattr(self, "_empty_mode", "") == "region")
        if (mode != getattr(self, "_region_area_mode", None)
                and hasattr(self, "states")
                and not getattr(self, "_region_running", False)
                and not getattr(self, "_loading_filters", False)
                and (page is getattr(self, "_region_results_page", None)
                     or empty_region)):
            self._recalc_region_view(amode=mode)

    def _on_buy_point_changed(self, _idx):
        """Контракт точки закупки (вердикт 03 §8.2 Б): сохранение настройки +
        пересчёт уже показанной выдачи по образцу `_on_area_mode_changed`.
        Программная установка в _load_filters заблокирована _loading_filters;
        дубля контрола в «Настройках» НЕТ (требование единственности)."""
        if getattr(self, "_loading_filters", False):
            return
        mode = str(self.buy_point_combo.currentData() or "any")
        if mode not in ("any", "my_station"):
            mode = "any"
        self._settings.buy_point_mode = mode
        try:
            save_settings(self._settings)
        except OSError as exc:
            log.warning("buy_point_mode: настройки не сохранены: %s", exc)
        log.info("Точка закупки: режим '%s'", mode)
        # Пересчёт показанной выдачи: "my_station" сужает закупку, "any"
        # снимает сужение — пользователь не остаётся со старыми строками
        # и устаревшей плашкой.
        page = (self.states.currentWidget() if hasattr(self, "states")
                else None)
        empty_region = (page is getattr(self, "_empty_page", None)
                        and getattr(self, "_empty_mode", "") == "region")
        if (hasattr(self, "states")
                and not getattr(self, "_region_running", False)
                and (page is getattr(self, "_region_results_page", None)
                     or empty_region)):
            self._recalc_region_view()

    @Slot()
    def run_search(self):
        if self._data is None:
            self._set_error("Данные недоступны: выполните синхронизацию.")
            return
        if self._search_running:
            return
        try:
            rows = self._data.get_market_rows(liquid_only=True)
            all_stations = self._data.get_stations()
        except DataLayerError as exc:
            self._set_error(str(exc))
            return
        # Поиск ограничен выбранной «Системой игрока» (раньше find_trades
        # перебирал внутрисистемные петли сразу по всем системам в БД).
        sys_id = self.system_combo.currentData()
        if sys_id is not None:
            stations = [st for st in all_stations if st.system_id64 == sys_id]
            sids = {st.station_id for st in stations}
            rows = [r for r in rows if r.station_id in sids]
        else:
            stations = all_stations
        ship = self.ship_combo.currentData()
        if ship is None:
            self._set_error("Корабль не выбран — уточните данные (вкладка "
                            "«Синхронизация»).")
            return
        mode = self.mode_combo.currentData()
        home_station_id = self.station_combo.currentData()
        if mode == "from_station" and home_station_id is None:
            QMessageBox.warning(self, "Схема «от станции»",
                                "Выберите станцию игрока — режим «от станции» "
                                "требует её указания.")
            return
        age_on = self.age_check.isChecked()
        age_val = float(self.age_edit.value())
        self._last_age_filter = (age_on, age_val)
        age_h = age_val if age_on else None
        try:
            # Текущие настройки (запрещёнки, категории, временная модель) +
            # значения фильтров с формы — replace, чтобы не потерять поля.
            from dataclasses import replace
            cfg = replace(to_trade_config(replace(
                self._settings,
                player_system=self.system_combo.currentText(),
                player_station_id=home_station_id,
                ship_name=ship.name,
                capital_cr=int(self.capital_edit.text() or 0),
                mode=mode,
                max_price_age_h=age_h,
                min_profit_cr=self.min_profit_edit.value(),
                min_margin_pct=self.min_margin_edit.value(),
            ), ship), strict_demand=self.strict_demand_chk.isChecked(),
            strict_stock=self.strict_stock_chk.isChecked(),
            cargo_max_t=int(self.search_cargo_spin.value()))
            # Фича F8: фильтр категории из UI переопределяет категории
            # настроек (движок фильтрует TradeConfig.categories сам)
            cat_sel = (self.search_category_combo.currentData()
                       if hasattr(self, "search_category_combo") else None)
            if cat_sel:
                cfg = replace(cfg, categories=frozenset([str(cat_sel)]))
        except Exception as exc:  # noqa: BLE001
            self._set_error("Настройки поиска некорректны: %s" % exc)
            return
        self._search_running = True
        self._cargo_detail_map = {}
        self._v1_unknown_pad_names = []
        # Контекст SEARCH_DONE (вердикт 03 §8.5) + строка «Источник:» (§8.1 Д):
        # все поля ЛОКАЛЬНЫЕ — из формы и уже прочитанного списка станций.
        self._v1_search_ctx = {
            "source": "eddb",
            "anchor": self.system_combo.currentText().strip(),
            "radius": 0.0,
            "area_mode": "-",
            "only_anchor": False,
            "age_on": age_on,
            "age_val": age_val,
            "min_profit": self.min_profit_edit.value(),
            "min_margin": self.min_margin_edit.value(),
            "mode": self._economy_mode(),
            "source_note": ("Источник: локальная база данных — %d %s"
                            % (len(stations),
                               plural(len(stations), "станция", "станции",
                                      "станций"))),
        }
        self._set_search_notes([])
        self.search_btn.setEnabled(False)
        self._busy_label.setText("Читаем локальную базу данных…")
        self.states.setCurrentWidget(self._busy_page)
        # Фича F8: строгая пала — при ВКЛ чекбокса передаётся класс палы
        # КОРАБЛЯ (вместо «любая» в pad_combo с допускающей семантикой
        # неизвестных пал); значение запоминается для честного текста примечаний
        pad_filter = self.pad_combo.currentData()
        if (self.strict_landing_chk is not None
                and self.strict_landing_chk.isChecked()):
            pad_filter = ship.pad_size
        self._v1_effective_pad_filter = pad_filter
        worker = SearchWorker(rows, cfg, stations, pad_filter)
        self._v1_unknown_pad_names = list(worker.unknown_pad_names)
        worker.finished.connect(self._on_search_finished)
        # Ссылка держит воркер живым до завершения (иначе GC удалит QObject
        # и сигнал исчезнет — PySide6 ownership).
        self._active_workers.append(worker)
        worker.finished.connect(lambda *a: self._active_workers.remove(worker))
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().start(worker)

    @Slot(list, str, int, object)
    def _on_search_finished(self, offers, error: str, stale_hint: int,
                            age_hidden=None):
        self._search_running = False
        self.search_btn.setEnabled(True)
        ctx = self._v1_search_ctx or {}
        if error:
            # SEARCH_DONE до раннего return (вердикт 03 §8.5) + log.warning
            log.warning("Поиск «%s» завершился ошибкой: %s",
                        ctx.get("anchor", ""), error)
            self._log_search_done(ctx, 0, reason="error", buy_point="any")
            self._set_error("Поиск завершился ошибкой: %s" % error)
            return
        ranked = rank_offers(offers)
        if self._sort_col is not None:
            # пользователь уже сортировал таблицу — применить его колонку
            # к новому результату (иначе стрелка и порядок разойдутся)
            ranked = sorted(ranked, key=_sort_key(self._sort_col),
                            reverse=(self._sort_order == Qt.DescendingOrder))
        self._offers = ranked
        self._last_stale_hint = stale_hint
        # SEARCH_DONE (вердикт 03 §8.5): одна строка на поиск, ДО раннего
        # возврата; v1 — source=eddb, buy_point="any" (контракт точки
        # закупки покрывает только v2-поиски, §8.2 В).
        if not ranked:
            hint = int(stale_hint or 0)
            self._log_search_done(
                ctx, 0,
                reason=("stale_hint=%d" % hint) if hint else "no_data",
                buy_point="any")
        else:
            self._log_search_done(ctx, len(ranked), buy_point="any")
        unknown_pads = list(getattr(self, "_v1_unknown_pad_names", []) or [])
        lines: list = []
        if ctx.get("source_note"):
            lines.append(ctx["source_note"])
        if unknown_pads:
            shown = ", ".join(unknown_pads[:4])
            more = ("" if len(unknown_pads) <= 4
                    else " и ещё %d" % (len(unknown_pads) - 4))
            # Фича F8: для ветвления берётся ЭФФЕКТИВНЫЙ фильтр пал (при ВКЛ
            # чекбоксе строгой палы передаётся пала корабля даже при «любая»
            # в pad_combo) — текст честно отражает, что было на самом деле
            pad_data = getattr(self, "_v1_effective_pad_filter",
                               self.pad_combo.currentData())
            if pad_data is None:
                # Ветка «любая» (вердикт 03 §5.3, дословно): допуск с
                # предупреждением — станции НЕ исключались.
                lines.append(
                    "Учтены станции без данных о посадочных палах (%d): %s%s — "
                    "они не исключались из поиска (допуск без проверки палы); "
                    "возможность посадки вашего корабля проверьте на месте в "
                    "игре." % (len(unknown_pads), shown, more))
            else:
                # Ветка S/M/L (вердикт 03 §5.3, дословно): пост-фильтр пал
                # выбивает станции с неизвестными палами — ЧЕСТНЫЙ текст
                # (прежний «НЕ исключались» при S/M/L был ложью).
                lines.append(
                    "Станции без данных о посадочных палах (%d): %s%s — при "
                    "выбранном классе палы (%s) их соответствие классу "
                    "проверить нельзя, поэтому в выдачу они не попали. "
                    "Выберите «любая», чтобы допускать такие станции с "
                    "предупреждением о проверке палы в игре."
                    % (len(unknown_pads), shown, more,
                       self.pad_combo.currentText()))
        if (age_hidden is not None and ctx.get("age_on")
                and int(age_hidden) > 0):
            # age_hidden (вердикт 03 §8.3 А): счётчик из воркера (второй
            # проход там же), строка — только при включённом фильтре.
            lines.append(_age_hidden_note(float(ctx.get("age_val") or 0.0),
                                          int(age_hidden)))
        self._set_search_notes(lines)
        self._populate_results(ranked)
        self.new_offers_found.emit(ranked)
        log.info("Поиск: %d контрактов (ранжирование по CR/час)", len(ranked))

    def _on_header_clicked(self, col: int):
        """U14/D2: клик по заголовку колонки — сортировка по ней; повторный
        клик той же колонки меняет направление."""
        if col == self._sort_col:
            order = (Qt.AscendingOrder if self._sort_order == Qt.DescendingOrder
                     else Qt.DescendingOrder)
        else:
            order = (Qt.AscendingOrder if col in (0, 1)
                     else Qt.DescendingOrder)
        self._sort_col, self._sort_order = col, order
        self._offers = sorted(self._offers, key=_sort_key(col),
                              reverse=(order == Qt.DescendingOrder))
        self._refresh_sort_headers()
        self._populate_results(self._offers)

    def _refresh_sort_headers(self):
        """D16: текстовая стрелка сортировки на заголовке активной
        колонки; дефолт (колонка ещё не выбрана) — CR/час desc."""
        col = 6 if self._sort_col is None else self._sort_col
        order = (Qt.DescendingOrder if self._sort_col is None
                 else self._sort_order)
        for i, name in enumerate(RESULT_COLUMNS):
            arrow = ""
            if i == col:
                arrow = " ▼" if order == Qt.DescendingOrder else " ▲"
            item = QTableWidgetItem(name + arrow)
            item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            if i in HEADER_HINTS:
                # Этап 08 (UXP-7, контур 2): нормализация тултипа заголовка.
                set_item_tooltip(item, HEADER_HINTS[i])
            self.results_table.setHorizontalHeaderItem(i, item)

    def _populate_results(self, offers):
        self.results_table.setRowCount(len(offers))
        for row, o in enumerate(offers):
            # U1/D12: полный текст маршрута («Daedalus → Abraham Lincoln →
            # Daedalus») без усечения станций + тултип с полным значением;
            # одинаковые по числам сделки РАЗНЫХ станций различимы шириной
            # колонки «Маршрут» (не дедуплицируются — станции легитимны).
            route = "%s → %s" % (o.buy_station_name, o.sell_station_name)
            age_txt = age_flag_label(o.data_age_h, o.age_flag)
            # R2-02: пометка контрабанды (см. _populate_region_results)
            cmark = _contraband_mark(getattr(o, "contraband", ""))
            cell_txt = _commodity_cell(o.commodity_name, o.category,
                                       o.margin_pct, o.symbol)
            if cmark and cmark not in (o.category or ""):
                cell_txt += " — %s" % cmark
            values = (route,
                      cell_txt,
                      "{:,}".format(o.unit_margin_cr).replace(",", " "),
                      "%.1f" % o.margin_pct,
                      str(o.volume_t),
                      "{:,}".format(o.profit_cr).replace(",", " "),
                      "{:,.0f}".format(o.cr_per_h).replace(",", " "),
                      _hops_text(o),
                      "%.1f" % o.distance_ly if o.distance_ly is not None
                      else "—",
                      age_txt)
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                # Этап 08 (UXP-7, контур 2): нормализация тултипов ячеек.
                if col == 0:
                    # D8: маршрут — нейтральный цвет (зелёный оставлен за
                    # статусами свежести); U1: тултип полного значения.
                    set_item_tooltip(item, route)
                elif col == 1:
                    tip = _commodity_tooltip(o.commodity_name, o.symbol,
                                             o.category)
                    cb_note = _contraband_note(getattr(o, "contraband", ""))
                    if cb_note:
                        tip += "\n%s" % cb_note
                    set_item_tooltip(item, tip)
                elif col == 7:
                    # UXP-4 (вердикт 08 §4): внутренний код «v1:» заменён
                    # явным режимом поиска.
                    set_item_tooltip(
                        item,
                        "В режиме «В текущей системе» — только петли внутри "
                        "одной системы (0 переходов).")
                elif col == 9:
                    # Этап 08 (U2-10): fallback — unknown-роль (был #000000)
                    item.setForeground(QColor(
                        AGE_COLORS.get(o.age_flag, AGE_COLORS["unknown"])))
                    if getattr(o, "age_flag", "") == "unknown":
                        # §8.3 Б: age_flag="unknown" — пояснение дословно.
                        set_item_tooltip(item, "%s\n%s" % (text,
                                                           AGE_UNKNOWN_TIP))
                    else:
                        # Вердикт 05 §3.2 п.4: источник строки — локальная база
                        # (ed.db), «Показано время» — снимок Spansh (симметрично
                        # региональной ячейке).
                        set_item_tooltip(item, "%s\n%s" % (text, AGE_TIP_DUMP))
                self.results_table.setItem(row, col, item)
        if offers:
            self._refresh_sort_headers()
            self.states.setCurrentWidget(self._results_page)
        else:
            self._show_empty_state()
        # Вердикт 03 §8.4/§2.5: после перестройки — снятие устаревшего
        # выделения + переприменение фильтра Ctrl+F.
        self.results_table.clearSelection()
        self._apply_commodity_filter()

    def _show_empty_state(self):
        """U8: пустой результат — сколько систем синхронизировано, явная
        причина (если возраст) и действия кнопками под текстом."""
        self._empty_mode = "v1"
        n = 0
        if self._data is not None:
            try:
                n = len(self._data.get_systems())
            except Exception:  # noqa: BLE001
                n = 0
        lines = ["Контракты не найдены.",
                 "Синхронизировано систем: %s." % plural(n, "система",
                                                         "системы", "систем")]
        age_on, age_val = self._last_age_filter
        if age_on:
            if self._last_stale_hint:
                lines.append(
                    "Возможно, причина — фильтр возраста данных (≤ %g ч): "
                    "без фильтра нашлось бы %s — данные старше %g ч не "
                    "скрываются, а помечаются «возможно устарело»."
                    % (age_val,
                       plural(self._last_stale_hint, "контракт", "контракта",
                              "контрактов"), age_val))
            else:
                lines.append(
                    "Фильтр возраста данных включён (≤ %g ч) — попробуйте "
                    "выключить." % age_val)
            lines.append("Если нужных систем нет — синхронизируйте экономику "
                         "и добавьте системы в список синхронизации.")
        self._empty_label.setText("\n".join(lines))
        self._empty_age_btn.setVisible(age_on)
        self._empty_bridge_btn.setVisible(False)  # F-JT-1: мост — только для региональных веток
        self._empty_sync_btn.setText("Синхронизировать экономику/системы")
        self.states.setCurrentWidget(self._empty_page)

    def _set_error(self, message: str):
        self._error_label.setText("Ошибка.\n%s" % message)
        self.states.setCurrentWidget(self._error_page)

    def _on_results_context_menu(self, pos):
        """U7/D1: контекстное меню строки — «Детали расчёта…» +
        «Построить сложный маршрут…» (якорь = станция покупки контракта) +
        «Взять маршрут в работу» (вердикт 03 §4.4 — строка берётся ТОЖЕ САМИМ
        механизмом: index.row() + тот же список _offers)."""
        index = self.results_table.indexAt(pos)
        if not index.isValid() or index.row() >= len(self._offers):
            return
        row = index.row()
        menu = QMenu(self)
        act_details = menu.addAction("Детали расчёта…")
        act_copy = menu.addAction("Копировать маршрут (текстом)")
        # UX-29 N4 (UX-2 Р-2.2): состав короткой строки — в тултипе пункта.
        act_copy.setToolTip(
            "Короткий текст: станция → система, товар, объём (без цен).\n"
            "Полный текст деталей — «Детали расчёта…» →\n"
            "«Копировать маршрут».")
        act_chain = menu.addAction("Построить сложный маршрут…")
        # Скрытая фильтром строка — пункт трекера не предлагается.
        act_tracker = None
        if not self.results_table.isRowHidden(row):
            act_tracker = menu.addAction(self._tracker_menu_title())
            act_tracker.setToolTip(TRACKER_MENU_TIP)
        chosen = menu.exec(self.results_table.viewport().mapToGlobal(pos))
        if chosen is act_details:
            self._open_details(row)
        elif chosen is act_copy:
            o = self._offers[row]
            # Этап 08 (U4-3): буфер + баллун-подтверждение
            self._copy_route_text(_region_clipboard_text(o),
                                  "Маршрут скопирован в буфер обмена.")
        elif chosen is act_chain:
            o = self._offers[row]
            system_name = self._system_name_by_id64(o.buy_system_id64) \
                or self._settings.player_system or "?"
            self._open_chain_dialog(system_name, o.buy_station_name,
                                    o.buy_station_id)
        elif act_tracker is not None and chosen is act_tracker:
            self._tracker_take_from_row("v1", row)

    def _system_name_by_id64(self, id64) -> str | None:
        """Имя синхронизированной системы по id64 (для якоря цепочки v1)."""
        if id64 is None or self._data is None:
            return None
        try:
            systems = self._data.get_systems()
        except DataLayerError:
            return None
        for s in systems:
            if s.id64 == id64:
                return s.name
        return None

    def eventFilter(self, obj, event):
        """U7: Enter на выбранной строке — то же, что двойной клик.
        getattr-оборона: фильтр навешивается в ходе построения вкладок —
        событие может прийти ДО создания второй таблицы."""
        # Вердикт 05 §7.4: строка восстановления настроек снимается при
        # первом взаимодействии пользователя с окном.
        if getattr(self, "_settings_warnings_filter", False):
            et = event.type()
            if et in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress):
                lbl = getattr(self, "_settings_warnings_label", None)
                if lbl is not None:
                    lbl.setText("")
                    lbl.setVisible(False)
                self._settings_warnings_filter = False
                self.removeEventFilter(self)
        if event.type() != QEvent.Type.KeyPress or event.key() not in (
                Qt.Key.Key_Return, Qt.Key.Key_Enter):
            return super().eventFilter(obj, event)
        table = getattr(self, "results_table", None)
        if obj is table:
            row = table.currentRow()
            if 0 <= row < len(self._offers):
                self._open_details(row)
                return True
        # ГЧ п.10 (этап 04): Enter в region_table — детали видимой строки
        # (тот же механизм, что у v1: currentRow + список _region_offers).
        rtable = getattr(self, "region_table", None)
        if obj is rtable:
            row = rtable.currentRow()
            if 0 <= row < len(self._region_offers):
                self._open_region_details(row)
                return True
        return super().eventFilter(obj, event)

    def _open_details(self, row: int):
        if row < 0 or row >= len(self._offers):
            return
        o = self._offers[row]
        dlg = QDialog(self)
        dlg.setWindowTitle("Детали контракта")
        layout = QVBoxLayout(dlg)
        # D3/этап 08 (U2-5/U5-4): единый хелпер — явный color (раньше блок
        # без color давал 1.45:1 в светлой теме) + objectName для QSS
        text = _styled_text_edit(dlg, "offerDetailsEdit")
        text.setReadOnly(True)
        text.setFont(QFont("Consolas"))
        d_extra = self._v1_body_extra(o)
        d_extra["status_footer"] = self._status_footer_text(o.sell_station_name)
        if str(o.source or "").startswith("cargo_sell"):
            key = (o.sell_station_id, o.symbol)
            d_extra["cargo_detail"] = (getattr(self, "_cargo_detail_map", None) or {}).get(key)
        detail_text = self._offer_details_text(o, d_extra)
        text.setPlainText(detail_text)
        text.setMinimumWidth(640)
        # D10/D15/U15: высота — по содержимому С учётом переносов строк
        # (детерминированный расчёт по ширине блока; document().size() до
        # лейаута ненадёжен): последняя строка не обрезается
        text.document().setDocumentMargin(6)
        fm = text.fontMetrics()
        per_line = max(20, int(620 / max(1, fm.averageCharWidth())))
        n_visual = 0
        for ln in text.toPlainText().split("\n"):
            n_visual += max(1, -(-len(ln) // per_line))
        text.setFixedHeight(n_visual * fm.height() + 20)
        layout.addWidget(text)
        # Фича F9: мини-график истории цен товара контракта (склад
        # market_store.db; при отсутствии данных — честная плашка)
        try:
            buy_sys = self._system_name_by_id64(o.buy_system_id64)
            sell_sys = self._system_name_by_id64(o.sell_system_id64)
            layout.addWidget(self._make_offer_price_chart(
                [(buy_sys, o.buy_station_name),
                 (sell_sys, o.sell_station_name)],
                o.symbol, o.commodity_name))
        except Exception:  # noqa: BLE001 — детали полезны и без графика
            log.debug("История цен не встроена в детали контракта",
                      exc_info=True)
        close_btn = _dialog_close_btn(dlg)
        close_btn.setToolTip("Закрыть это окно с подробным расчётом.")
        close_btn.clicked.connect(dlg.accept)
        # N1 (вечерний batch 2026-12-29, QA-1B §7.4): кнопка «Копировать
        # маршрут» в v1-модалке деталей — тот же механизм и тултип, что в
        # _show_text_dialog(copy_route=True) (v2): буфер + баллун трея
        # через _copy_route_text окна, запасная ветка — прямой буфер.
        copy_btn = QPushButton("Копировать маршрут")
        set_widget_tooltip(
            copy_btn,
            "Скопировать в буфер обмена текст маршрута:\n"
            "покупка и продажа, товар, объём, расстояния и остатки рынков.")

        def _do_copy():
            fn = getattr(self, "_copy_route_text", None)
            if callable(fn):
                fn(detail_text, "Маршрут скопирован в буфер обмена.")
            else:
                QGuiApplication.clipboard().setText(detail_text)
            _flash_copy_feedback(copy_btn)

        copy_btn.clicked.connect(_do_copy)
        bar = QHBoxLayout()
        bar.addStretch(1)
        bar.addWidget(copy_btn)
        bar.addWidget(close_btn)
        layout.addLayout(bar)
        dlg.adjustSize()
        dlg.exec()

    # ------------------------- фича F9: история цен (мини-график)

    def _load_price_points(self, system_name, station_name, symbol):
        """Точки истории цен товара из склада рынков market_store.db
        (чтение mode=ro; сети НЕТ). Пустой список — данных нет: виджет
        покажет честную плашку «история накапливается с синхронизаций»."""
        try:
            mstore = _load_market_store()
            db_path = sync_service.region_cache_dir() / "market_store.db"
            rows = mstore.load_history(db_path, system_name or "",
                                       station_name or "", symbol or "",
                                       limit=30)
        except Exception:  # noqa: BLE001 — график не критичен для деталей
            return []
        out = []
        for r in rows:
            ts_raw = str(r.get("ts") or "")
            try:
                dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
            except ValueError:
                continue
            out.append((dt, r.get("buy_price"), r.get("sell_price")))
        return out

    def _make_offer_price_chart(self, stations, symbol, commodity_name):
        """Блок «История цен товара»: переключатель станции покупки/продажи
        + PriceHistoryChart. stations: [(system_name|None, station_name)].
        Виджет строится ВСЕГДА — при отсутствии данных внутри плашка."""
        from app.price_chart import PriceHistoryChart
        box = QWidget()
        vbox = QVBoxLayout(box)
        vbox.setContentsMargins(0, 8, 0, 0)
        title = QLabel("История цен товара «%s» (%s) — по снимкам "
                       "синхронизаций" % (commodity_name, symbol))
        title.setWordWrap(True)
        title.setStyleSheet(_muted_style())
        vbox.addWidget(title)
        row = QHBoxLayout()
        combo = QComboBox()
        # UX-29 N4 (UX-1 §4 №9 / UX-2 Р-4.4): роль станции в метке —
        # иначе покупка и сбыт на ОДНОЙ станции дают два одинаковых пункта.
        roles = ("покупка", "сбыт")
        for i, (sys_name, st_name) in enumerate(stations):
            label = st_name or "—"
            if sys_name:
                label = "%s (%s)" % (st_name, sys_name)
            if len(stations) > 1:
                label = "%s — %s" % (label, roles[i] if i < len(roles)
                                     else "точка %d" % (i + 1))
            combo.addItem(label)
        chart = PriceHistoryChart()

        def _reload(idx):
            if 0 <= idx < len(stations):
                sys_name, st_name = stations[idx]
                chart.set_data(self._load_price_points(sys_name, st_name,
                                                       symbol))

        combo.currentIndexChanged.connect(_reload)
        row.addWidget(combo)
        row.addWidget(chart, 1)
        vbox.addLayout(row)
        _reload(0)
        return box

    def _v1_body_extra(self, o) -> dict:
        """Планета/тело станций покупки и продажи из кэшей регионов (кэш
        индекса станций по mtime, без повторного разбора файлов)."""
        out: dict = {}
        for st_name, sys_id64, key in ((o.buy_station_name, o.buy_system_id64, "buy"),
                                       (o.sell_station_name, o.sell_system_id64, "sell")):
            sys_name = self._system_name_by_id64(sys_id64)
            if not sys_name:
                continue
            try:
                for rec in sync_service.stations_from_region_caches(sys_name):
                    if str(rec.get("name") or "").lower() == str(st_name or "").lower():
                        out[key + "_body"] = rec.get("body_name")
                        break
            except Exception:  # noqa: BLE001
                continue
        return out

    @staticmethod
    def _offer_details_text(o, extra: dict | None = None) -> str:
        """Формула расчёта с подстановкой чисел + источник данных (D9/U10:
        без жаргона «Provenance»/«hop'ов»/sell_B/buy_A)."""
        extra = extra or {}
        if str(o.source or "").startswith("cargo_sell"):
            cd = extra.get("cargo_detail") or {}
            sell_p = cd.get("sell_p")
            buy_paid = cd.get("buy_paid")
            cargo_t = cd.get("cargo_t")
            unit_m = o.unit_margin_cr
            unit_paid_s = ("{:,}".format(int(buy_paid)).replace(",", " ")
                           if buy_paid is not None else "не найдена в журнале")
            sell_s = ("{:,}".format(int(sell_p)).replace(",", " ")
                      if sell_p is not None else "—")
            lines = [
                "РЕЖИМ: продажа груза, который УЖЕ лежит в вашем трюме (Cargo.json)",
                "  станция сбыта: %s (система %s)" % (
                    o.sell_station_name, cd.get("sell_system_name") or o.sell_system_id64),
            ]
            # F-TR-5 (06B волна 1): без обещания данных — строка только при наличии поля
            if extra.get("sell_body"):
                lines.append("  планета/тело продажи: %s" % extra["sell_body"])
            lines += [
                "  товар: %s (символ %s)" % (o.commodity_name, o.symbol),
                "",
            ]
            if cargo_t is not None:
                lines.append("  этого товара в вашем трюме сейчас: %g т (точно из Cargo.json)" % cargo_t)
                if cargo_t > o.volume_t + 1e-6:
                    lines.append("  Внимание: остаток в трюме больше спроса этой "
                                 "станции — сюда выгодно сбытать %g т, останутся "
                                 "ещё %g т — для остатка ищите следующую точку "
                                 "сбыта." % (o.volume_t, cargo_t - o.volume_t))
            lines.append("  объём продажи = минимум(тонны в вашем трюме, спрос рынка) = %g т" % o.volume_t)
            if o.source == "cargo_sell" and buy_paid is not None:
                lines += [
                    "  ваша цена закупки (последнее MarketBuy в журнале): %s CR/т" % unit_paid_s,
                    "  цена скупки на станции: %s CR/т" % sell_s,
                    "  маржа/т = %s − %s = %d\u00A0CR; маржа %.1f\u00A0%%" % (
                        sell_s, unit_paid_s, unit_m, o.margin_pct),
                    "  прибыль партии = объём × маржа/т = %g × %d = %s\u00A0CR" % (
                        o.volume_t, unit_m, "{:,}".format(o.profit_cr).replace(",", " ")),
                ]
            else:
                lines += [
                    "  цена скупки на станции: %s CR/т" % sell_s,
                    "  Внимание: цена вашей закупки в прочитанном журнале НЕ "
                    "найдена — поэтому",
                    "  в колонках «Маржа» и «Прибыль» указана ВЫРУЧКА за продажу этих тонн,",
                    "  а НЕ чистая прибыль (потраченные при закупке деньги не вычтены):",
                    "  выручка = %g т × %s CR = %s\u00A0CR" % (
                        o.volume_t, sell_s, "{:,}".format(o.profit_cr).replace(",", " ")),
                ]
            lines += [
                "  время = %.1f\u00A0мин (перелёт %s + 1 посадка/продажа — модель [ОЦЕНКА], "
                "параметры времени из Настроек)" % (
                    o.time_min, "внутри одной системы" if o.hops == 0 else ("%d прыжков" % o.hops)),
                "  доходность = прибыль/выручка за %.1f мин × 60 = %s CR/ч" % (
                    o.time_min, "{:,.0f}".format(o.cr_per_h).replace(",", " ")),
                "  расстояние до рынка сбыта от вашей системы: %.1f ly" % o.distance_ly,
                "  дата цен сбыта в локальной БД: %s (возраст: %s)" % (
                    fmt_data_date(o.data_date), AGE_LABELS.get(o.age_flag, o.age_flag)),
            ]
            if extra.get("status_footer"):
                lines += ["", extra["status_footer"]]
            return "\n".join(lines)
        dist_txt = ("%.1f ly" % o.distance_ly if o.distance_ly is not None
                    else "— (маршрут внутри одной системы)")
        lines = []
        if is_anomalous_margin(o.margin_pct):
            lines += [
                "Внимание: аномально высокая маржа (≥100 %) — сверьте цены и "
                "реальный спрос на рынке в игре перед закупкой.", ""]
        lines += [
            "Маршрут: %s → %s%s" % (
                o.buy_station_name, o.sell_station_name,
                " → %s (петля A→B→A)" % o.buy_station_name if o.legs == 2 else ""),
        ]
        # F-TR-5 (06B волна 1, арбитраж 9): строка «Планета/тело» — только
        # при реально существующих данных в кэше
        if extra.get("buy_body"):
            lines.append("Планета/тело покупки: %s" % extra["buy_body"])
        if extra.get("sell_body"):
            lines.append("Планета/тело продажи: %s" % extra["sell_body"])
        lines += [
            _commodity_full_line(o.commodity_name, o.category, o.symbol),
            "",
            "Формула расчёта (подстановка чисел):",
            # D14: метки выровнены по ширине — в моноширинном шрифте знаки
            # «=» встают в одну колонку
            # D19/U18: неразрывный пробел между числом и единицей — значение
            # не разрывается переносом строки
            "  маржа/т  = цена продажи на станции B − цена покупки на станции "
            "A = %d\u00A0CR" % o.unit_margin_cr,
            "  маржа, %% = %.1f\u00A0%% (спред к цене покупки)" % o.margin_pct,
            "  объём    = минимум из: трюм, капитал/цена, предложение A, "
            "спрос B = %d\u00A0т" % o.volume_t,
            "  прибыль  = объём × маржа/т = %d × %d = %d\u00A0CR"
            % (o.volume_t, o.unit_margin_cr, o.profit_cr),
            "  время    = %.1f\u00A0мин (%s — перелёт внутри системы и посадки, "
            "без прыжков; [ОЦЕНКА] модель времени см. в «Настройках»)" % (
                o.time_min, "петля A→B→A" if o.legs == 2 else "одна нога туда"),
            "  CR/час   = %d\u00A0CR / %.1f\u00A0мин × 60 = %s\u00A0CR/час"
            % (o.profit_cr, o.time_min,
               "{:,.0f}".format(o.cr_per_h).replace(",", " ")),
            "",
            "Источник данных:",
            "  источник: %s" % o.source,
            "  дата данных: %s" % fmt_data_date(o.data_date),
            "  возраст данных: %.1f ч (%s)" % (o.data_age_h,
                                               AGE_LABELS.get(o.age_flag, o.age_flag)),
            "  переходов: %d; дистанция: %s" % (o.hops, dist_txt),
        ]
        if extra.get("status_footer"):
            lines += ["", extra["status_footer"]]
        return "\n".join(lines)

    # ------------------------------------------------------ сложные маршруты

    def _build_chains_tab(self):
        """4-я вкладка «Сложные маршруты» (complex-routes-spec §3.4): шаблоны,
        состояния loading/error/empty, итоговая панель, таблица лег."""
        page = QWidget()
        root = QVBoxLayout(page)
        # Решение 8: сохраняется только ШАБЛОН (якорь+N+тип+критерий)
        tpl_row = QHBoxLayout()
        tpl_row.addWidget(QLabel("Шаблоны:"))
        self.chain_template_combo = QComboBox()
        self.chain_template_combo.setMinimumWidth(320)
        tpl_row.addWidget(self.chain_template_combo)
        apply_btn = QPushButton("Применить")
        apply_btn.setToolTip("Открыть диалог параметров по шаблону")
        apply_btn.clicked.connect(self._apply_chain_template)
        tpl_row.addWidget(apply_btn)
        delete_btn = QPushButton("Удалить")
        delete_btn.setToolTip("Удалить выбранный в списке сохранённый шаблон маршрута.")
        delete_btn.clicked.connect(self._delete_chain_template)
        tpl_row.addWidget(delete_btn)
        save_btn = QPushButton("Сохранить шаблон")
        save_btn.setToolTip("Сохранить параметры последнего построенного "
                            "маршрута (якорь, число лег, тип, критерий)")
        save_btn.clicked.connect(self._save_chain_template)
        tpl_row.addWidget(save_btn)
        tpl_row.addStretch()
        root.addLayout(tpl_row)

        self.chain_states = QStackedWidget()
        busy = QWidget()
        bl = QVBoxLayout(busy)
        bl.addStretch()
        busy_label = QLabel("Строим цепочку лег…")
        busy_label.setAlignment(Qt.AlignCenter)
        bl.addWidget(busy_label)
        bl.addStretch()
        self._chain_busy_page = busy

        err = QWidget()
        el = QVBoxLayout(err)
        el.addStretch()
        self._chain_error_label = QLabel("Ошибка построения цепочек")
        self._chain_error_label.setAlignment(Qt.AlignCenter)
        self._chain_error_label.setWordWrap(True)
        el.addWidget(self._chain_error_label)
        err_btn = QPushButton("Синхронизировать регион")
        err_btn.setToolTip(
            "Перейти на вкладку «Поиск контрактов» и запустить поиск/загрузку "
            "региона вокруг выбранного якоря — после загрузки кэша сложный "
            "маршрут построится автоматически.")
        err_btn.clicked.connect(self._chain_sync_region_clicked)
        el.addWidget(err_btn, 0, Qt.AlignCenter)
        el.addStretch()
        self._chain_error_page = err

        empty = QWidget()
        empt = QVBoxLayout(empty)
        empt.addStretch()
        self._chain_empty_label = QLabel("Цепочки не найдены")
        self._chain_empty_label.setAlignment(Qt.AlignCenter)
        self._chain_empty_label.setWordWrap(True)
        empt.addWidget(self._chain_empty_label)
        empt.addStretch()
        self._chain_empty_page = empty

        res = QWidget()
        rl = QVBoxLayout(res)
        self.chain_summary = QLabel("")
        self.chain_summary.setWordWrap(True)
        # 06B-GCH-WAVE6 (решение ГЧ по п.17): CR/час сводки — модель времени,
        # может отличаться от региональной строки (расхождение зафиксировано
        # golden-тестом; каноничная модель в игру не вводится до живой сверки)
        # UXP-4 (вердикт 08 §4): токсичный токен пути теста убран —
        # «расхождение отслеживается автопроверкой расчётов программы».
        self.chain_summary.setToolTip(
            "Модель времени цепочки может отличаться от региональной строки: "
            "разные входы (трюм/капитал) и модель плеча; расхождение "
            "отслеживается автопроверкой расчётов программы. "
            "CR/час сводки — [ОЦЕНКА] модели времени.")
        rl.addWidget(self.chain_summary)
        self.chain_age_label = QLabel("")
        self.chain_age_label.setWordWrap(True)
        # A2 (волна 3): единый язык возраста — тултип источника «цены рынка»
        self.chain_age_label.setToolTip(AGE_TIP_MARKET)
        rl.addWidget(self.chain_age_label)
        # A4 (волна 3): точечное обновление цен лег маршрута
        # (refresh_service.perform_route_refresh; сеть — только подпроцесс).
        self.chain_refresh_btn = QPushButton("Освежить цены этого маршрута")
        self.chain_refresh_btn.setEnabled(False)
        self.chain_refresh_btn.setToolTip(
            "Запросить цены рынков лег лучшего маршрута (сети Spansh, до 10 "
            "рынков) и слить их в кэш региона; цепочки пересчитаются по "
            "новым ценам. Кнопка активна после построения маршрута.")
        self.chain_refresh_btn.clicked.connect(self._route_refresh_clicked)
        rl.addWidget(self.chain_refresh_btn, 0, Qt.AlignLeft)
        self.chain_refresh_label = QLabel("")
        self.chain_refresh_label.setWordWrap(True)
        self.chain_refresh_label.setStyleSheet(_muted_style())
        self.chain_refresh_label.setVisible(False)
        rl.addWidget(self.chain_refresh_label)
        # N4-2 (волна 3): янтарная строка — леги посчитаны на устаревших
        # ценах (подсказка-триггер кнопки обновления)
        self.chain_stale_label = QLabel("")
        self.chain_stale_label.setWordWrap(True)
        self.chain_stale_label.setStyleSheet(_amber_note_style())
        self.chain_stale_label.setVisible(False)
        rl.addWidget(self.chain_stale_label)
        self.chain_table = QTableWidget(0, len(CHAIN_COLUMNS))
        _set_left_headers(self.chain_table, CHAIN_COLUMNS, {
            8: "Переходы между системами и дистанция; лега внутри одной "
               "системы — «в системе»",
            7: "Прибыль леги; у убыточного обратного плеча петли минус "
               "показан как есть (убыток не скрывается)",
            10: "Возраст данных лег: сколько времени прошло с обновления цен "
                "рынка лег. %s" % AGE_TIP_MARKET,
            # N5 (волна C): топливо лега — [ОЦЕНКА], формула инвертирована
            11: CHAIN_FUEL_TIP,
        })
        chdr = self.chain_table.horizontalHeader()
        chdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        chdr.setStretchLastSection(False)
        chdr.setMinimumSectionSize(48)
        for col, width in CHAIN_COL_WIDTHS.items():
            self.chain_table.setColumnWidth(col, width)
        self.chain_table.verticalHeader().setVisible(False)
        self.chain_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows)
        self.chain_table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers)
        self.chain_table.doubleClicked.connect(
            lambda index: self._open_chain_leg_details(index.row()))
        rl.addWidget(self.chain_table, 1)
        self.chain_copy_btn = QPushButton("Копировать маршрут (текстом)")
        self.chain_copy_btn.setEnabled(False)
        self.chain_copy_btn.setToolTip(
            "Скопировать в буфер обмена шаги лучшей цепочки: системы, станции, "
            "товары и объёмы")
        self.chain_copy_btn.clicked.connect(self._copy_best_chain)
        rl.addWidget(self.chain_copy_btn, 0, Qt.AlignmentFlag.AlignLeft)
        hint = QLabel("Двойной клик по легу — формула расчёта.")
        hint.setStyleSheet(_muted_style())
        rl.addWidget(hint)
        # Дисклеймеры (spec §3.5): без ссылок на внутренние документы.
        # Permit-ветвь B (вердикт 03 §7.2 правка 2): фраза про permits —
        # дословно; тултип — одинаковый с меткой disclaimer (§7.3).
        self.chain_disclaimer = QLabel(
            "«Гарантированной прибыли» нет — оценка по данным на момент "
            "синхронизации. Разрешения (permits) и репутация фракций станций "
            "не проверяются: программа не знает ваши разрешения; перед "
            "дальними цепочками проверяйте доступ в карте галактики игры "
            "(community-справочник: https://inara.cz/elite/logbook/78774/, "
            "данные сообщества, могут устаревать; у вас разрешение уже могло "
            "быть получено). Цепочка ограничена синхронизированным регионом "
            "(кэш «От текущей точки», TTL 6 ч). Время — модель [ОЦЕНКА].")
        self.chain_disclaimer.setWordWrap(True)
        self.chain_disclaimer.setToolTip(
            "О разрешениях на вход в системы программа не знает: перед рейсом "
            "сверяйтесь с картой галактики игры. Community-справочник (может "
            "устаревать): https://inara.cz/elite/logbook/78774/")
        self.chain_disclaimer.setStyleSheet(_muted_style())
        rl.addWidget(self.chain_disclaimer)
        self._chain_results_page = res

        self.chain_states.addWidget(busy)
        self.chain_states.addWidget(err)
        self.chain_states.addWidget(empty)
        self.chain_states.addWidget(res)
        root.addWidget(self.chain_states, 1)
        # BD-3 (ревью night-16): начальное состояние — НЕЙТРАЛЬНОЕ (empty с
        # подсказкой); busy «Строим цепочку лег…» показывается только во время
        # реального построения (_start_chain_build)
        self._chain_empty_label.setText(
            "Цепочки ещё не строились.\nПравый клик по контракту → «Построить "
            "сложный маршрут…» (вкладка «Поиск контрактов» или результаты "
            "«От текущей точки»).")
        self.chain_states.setCurrentWidget(self._chain_empty_page)
        self._refresh_chain_templates()
        self.chains_tab = page
        _ti = self.tabs.addTab(page, "Сложные маршруты")
        # N-10 (вердикт 08 §7.2): тултип вкладки дословно.
        self.tabs.setTabToolTip(_ti, "Многоступенчатые цепочки: построение "
                                     "маршрутов и обновление цен.")

    def _open_chain_dialog(self, anchor_system: str, anchor_station: str,
                           anchor_id_hint, template: dict | None = None):
        """Диалог «Построить сложный маршрут…» (spec §3.2): якорь — станция
        покупки выбранного контракта (решение 9); при применении шаблона
        якорь берётся из шаблона."""
        ship = None
        try:
            ship = self.ship_combo.currentData()
        except RuntimeError:
            ship = None
        cargo_t = int(self.search_cargo_spin.value())
        ship_label = ("%s (трюм %s т)" % (ship.name, cargo_t)
                      if ship is not None else self._settings.ship_name)
        capital_label = "{:,} CR".format(
            int(self.capital_edit.text() or self._settings.capital_cr)
        ).replace(",", " ")
        if self._last_region:
            region_radius = float(self._last_region["radius"])
        else:
            region_radius = float(self.region_radius_spin.value())
        dlg = ChainDialog(self, anchor_system, anchor_station,
                          float(self._settings.jump_range_ly), region_radius,
                          ship_label, capital_label, template=template)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        params = dlg.chain_params()
        params["anchor_system"] = anchor_system
        params["anchor_station"] = anchor_station
        params["anchor_station_id"] = anchor_id_hint
        params["cargo_max_t"] = int(self.search_cargo_spin.value())
        params["capital_cr"] = int(self.capital_edit.text()
                                   or self._settings.capital_cr)
        self._start_chain_build(params)

    def _chain_ship_identity(self, s) -> tuple:
        """N5 (волна C): (ship_name, mass_empty_t) для цепочек.
        ship_name — корабль из комбо поиска (ShipInfo.name) либо из
        настроек; mass_empty_t — масса фита (fit_engine
        .power_stats.mass_total_t), ТОЛЬКО если фит на вкладке «Оснащение»
        построен для того же корабля (иначе — None: движок возьмёт оценку
        coriolis). Исключений не бросает: нет данных — (имя или None, None)."""
        ship_name = None
        try:
            sh = self.ship_combo.currentData()
            if sh is not None:
                ship_name = str(getattr(sh, "name", "") or "").strip() or None
        except RuntimeError:
            ship_name = None
        if not ship_name:
            ship_name = str(getattr(s, "ship_name", "") or "").strip() or None
        mass_empty_t = None
        fit = getattr(self, "_fit_result", None)
        if ship_name and isinstance(fit, dict) \
                and str(fit.get("ship_name") or "") == ship_name:
            mt = (fit.get("power_stats") or {}).get("mass_total_t")
            if isinstance(mt, (int, float)) and not isinstance(mt, bool) \
                    and mt > 0:
                mass_empty_t = float(mt)
        return ship_name, mass_empty_t

    def _start_chain_build(self, params: dict):
        """Воркер ChainWorker (QThreadPool) поверх кэша региона. Кэша нет —
        D3: предложение синка региона; после успешного регионального поиска
        цепочки строятся автоматически (_pending_chain)."""
        if self._chain_running:
            return
        cache = None
        if self._last_region:
            cand = self._last_region.get("cache") or {}
            # §1.8 п.2 (E2-r2 §5): fast_* — НЕ источник chain_engine в этапе
            # 02 (кэш быстрого поиска не должен протекать в цепочки);
            # регион-кэш — легитимный источник цепочек в ЛЮБОМ режиме
            if str((cand.get("meta") or {}).get("source") or "") != "fast":
                cache = self._last_region.get("cache")
                # BD-5 (ревью night-16): in-memory кэш — с TTL-проверкой (6 ч,
                # как disk): устаревший кэш цепочкам НЕ передаётся
                if cache is not None and not _region_cache_fresh(cache):
                    log.info("Кэш региона в памяти устарел (TTL 6 ч) — не "
                             "используется для цепочек")
                    cache = None
        # BD-4: disk-fallback — сначала ЛЁГКАЯ проверка головы (если кэш за
        # радиусом TTL, полный парсинг его всё равно отклонил бы)
        if cache is None and self._last_region_params \
                and sync_service.region_cache_fresh(*self._last_region_params):
            cache = sync_service.load_region_cache(*self._last_region_params)
        self.tabs.setCurrentWidget(self.chains_tab)
        if cache is None:
            self._pending_chain = params
            self._chain_error_label.setText(
                "Нет данных региона: кэш «От текущей точки» отсутствует или "
                "устарел (хранится 6 ч).\nСинхронизируйте регион — цепочки "
                "построятся автоматически после загрузки.")
            self.chain_states.setCurrentWidget(self._chain_error_page)
            return
        s = self._settings
        # N5 (волна C): динамическая дальность прыжка по кораблю вместо
        # константы настроек. Фолбэк — effective_jump_range_ly с честной
        # пометкой (данные корабля недоступны). Масса фита (fit_engine
        # .power_stats.mass_total_t) — если фит построен для ТОГО ЖЕ корабля.
        ship_name, mass_empty_t = self._chain_ship_identity(s)
        jump_range_ly = effective_jump_range_ly(s)
        range_note = None
        if ship_name:
            try:
                jr = jump_range.compute_jump_range(
                    ship_name, mass_override_t=mass_empty_t)
                jump_range_ly = float(jr.jump_range_ly)
                if mass_empty_t is not None:
                    range_note = (
                        "Дальность прыжка: %.1f ly по кораблю «%s» "
                        "(масса фита %.1f т)." % (jump_range_ly, ship_name,
                                                 mass_empty_t))
                else:
                    range_note = (
                        "Дальность прыжка: %.1f ly по кораблю «%s» "
                        "[ОЦЕНКА — internal-модули не учтены]."
                        % (jump_range_ly, ship_name))
            except Exception:  # noqa: BLE001 — честный фолбэк на настройку
                range_note = (
                    "Дальность прыжка: %.1f ly по настройке — данные "
                    "корабля «%s» недоступны [ОЦЕНКА]."
                    % (jump_range_ly, ship_name))
        params["range_note"] = range_note
        cfg = ChainConfig(
            anchor_station_id=0,   # плейсхолдер: воркер резолвит id по имени
            n_legs=int(params["n_legs"]),
            closed=bool(params["closed"]),
            criterion=params["criterion"],
            time_budget_min=params.get("time_budget_min"),
            cargo_max_t=float(params.get("cargo_max_t") or 30),
            capital_cr=float(params.get("capital_cr") or s.capital_cr),
            pad_size=params.get("pad_size"),
            max_price_age_h=params.get("age_h"),
            forbidden_symbols=frozenset(s.forbidden_commodities),
            continue_with_best=bool(params.get("continue_with_best")),
            min_profit_cr=float(s.min_profit_cr),
            strict_demand=self.strict_demand_chk.isChecked(),
            strict_stock=self.strict_stock_chk.isChecked(),
            jump_range_ly=jump_range_ly,
            ship=ship_name,
            mass_empty_t=mass_empty_t,
            t_jump_min=float(s.t_jump_min),
            t_intra_min=float(s.t_intra_min),
            t_dock_min=float(s.t_dock_min),
            top_n=10,
        )
        # A4 (волна 3): конфиг сохраняется для обновления цен маршрута
        # (anchor_station_id резолвит RouteRefreshWorker по именам)
        self._last_chain_cfg = cfg
        self._chain_running = True
        self.chain_states.setCurrentWidget(self._chain_busy_page)
        worker = ChainWorker(cache, cfg, params["anchor_system"],
                             params["anchor_station"], params)
        worker.finished.connect(self._on_chain_finished)
        self._active_workers.append(worker)
        worker.finished.connect(lambda *a: self._active_workers.remove(worker))
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().start(worker)

    @Slot()
    def _chain_sync_region_clicked(self):
        """Кнопка error-состояния цепочек: синк региона на вкладке поиска."""
        self.tabs.setCurrentWidget(self.search_tab)
        self.run_region_search()

    def _copy_best_chain(self):
        if not self._chains:
            return
        # Этап 08 (U4-3): буфер + баллун-подтверждение
        self._copy_route_text(_chain_clipboard_text(self._chains[0]),
                              "Маршрут скопирован в буфер обмена.")

    def _copy_route_text(self, text: str, message: str):
        """Этап 08 (U4-3, арбитраж 10): копирование в буфер + баллун трея
        через существующий сигнал region_tray_message (tray.py не менялся) —
        у кнопок/меню копирования была тишина без обратной связи."""
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(text)
        self.region_tray_message.emit("Скопировано", message)

    # -------------------------------------------------- A4: обновление цен

    def _update_chain_refresh_btn(self):
        """Кнопка «Освежить цены этого маршрута» активна только при
        построенной цепочке; режим offline — disabled с честным тултипом."""
        btn = getattr(self, "chain_refresh_btn", None)
        if btn is None:
            return
        offline = self._economy_mode() == "offline"
        has = bool(self._chains) and not self._route_refresh_running
        btn.setEnabled(has and not offline)
        if offline:
            btn.setToolTip("Режим без сети: обновление невозможно.")
        elif not has:
            btn.setToolTip(
                "Кнопка становится активной после построения маршрута "
                "(правый клик по контракту → «Построить сложный маршрут…»"
                " или автостроение после синхронизации региона).")
        else:
            btn.setToolTip(
                "Запросить цены рынков лег лучшего маршрута (сети Spansh, до "
                "%d рынков, пауза ≥2 с между запросами) и слить их в кэш "
                "региона; цепочки пересчитаются по новым ценам."
                % refresh_service.MAX_ROUTE_MARKETS)

    @Slot()
    def _route_refresh_clicked(self):
        if self._route_refresh_running:
            return
        if not self._chains or not self._last_chain_params:
            return
        if self._economy_mode() == "offline":
            return
        anchor_sys, anchor_station = (self._chain_anchor or ("?", "?"))
        region_params = self._last_region_params
        anchor = (region_params[0] if region_params else "") or anchor_sys
        radius = float(region_params[1]) if region_params else 0.0
        if not anchor or not radius:
            self.chain_refresh_label.setText(
                "Параметры региона неизвестны — сначала выполните поиск «От "
                "текущей точки», затем постройте маршрут.")
            self.chain_refresh_label.setVisible(True)
            return
        self._route_refresh_running = True
        self.chain_refresh_btn.setEnabled(False)
        self.chain_refresh_label.setText("Обновляем цены лег маршрута…")
        self.chain_refresh_label.setVisible(True)
        self._activity_start("route_refresh",
                             "Обновление цен маршрута… оценка ~30–60 сек")
        worker = RouteRefreshWorker(anchor, radius, self._chains[0].legs,
                                    self._last_chain_cfg, anchor_sys,
                                    anchor_station, self._economy_mode)
        worker.finished.connect(self._on_route_refresh_finished)
        self._active_workers.append(worker)
        worker.finished.connect(
            lambda *a: self._active_workers.remove(worker))
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().start(worker)

    @Slot(object)
    def _on_route_refresh_finished(self, res):
        self._activity_finish("route_refresh")
        self._route_refresh_running = False
        try:
            status = str(res.get("status") or "")
            detail = str(res.get("detail") or "")
            if status in ("ok", "partial"):
                plate = res.get("plate") or ""
                if plate:
                    self.chain_refresh_label.setText(plate)
                else:
                    self.chain_refresh_label.setText(
                        "Обновление выполнено: %s из %s рынков."
                        % (res.get("markets_ok"), res.get("markets_total")))
                self.chain_refresh_label.setVisible(True)
                if detail:
                    log.info("Обновление цен маршрута: %s (%s)", status,
                             detail[:300])
                cache = res.get("cache")
                if cache and self._last_region_params:
                    anchor, radius = self._last_region_params
                    self._last_region = {"anchor": anchor, "radius": radius,
                                         "cache": cache}
                    self._update_region_cache_label()
                chains = res.get("chains")
                if chains:
                    self._chains = chains
                    self._populate_chains()
                else:
                    self._update_chain_refresh_btn()
            elif status == "discarded":
                self.chain_refresh_label.setText(
                    "Режим экономики сменился во время обновления — "
                    "результат отброшен (кэш не записан).%s"
                    % ((" %s" % detail) if detail else ""))
                self.chain_refresh_label.setVisible(True)
            else:
                # offline / no_markets / error — честный текст без перехода
                self.chain_refresh_label.setText(
                    "Обновление не выполнено: %s" % (detail or status))
                self.chain_refresh_label.setVisible(True)
        finally:
            self._update_chain_refresh_btn()

    @Slot(object)
    def _on_chain_finished(self, result):
        self._chain_running = False
        recalc = getattr(self, "_chain_recalc", False)
        self._chain_recalc = False
        self.chain_copy_btn.setEnabled(False)
        if result["error"]:
            self._chain_error_label.setText("Ошибка построения цепочек:\n%s"
                                            % result["error"])
            self.chain_states.setCurrentWidget(self._chain_error_page)
            self._update_chain_refresh_btn()
            return
        chains = result["chains"]
        self._chain_anchor = result["anchor"]
        self._last_chain_params = result["params"]
        anchor_system, anchor_station = result["anchor"]
        if not chains:
            self._chain_empty_label.setText(
                "Цепочки от «%s» (система «%s») не найдены: нет выгодных лег "
                "в пределах дальности прыжка.\nПопробуйте больше лег, "
                "больший радиус региона или другой контракт."
                % (anchor_station, anchor_system))
            self.chain_states.setCurrentWidget(self._chain_empty_page)
            self._update_chain_refresh_btn()
            return
        self._chains = chains
        self.chain_copy_btn.setEnabled(True)
        # A4: плашка старого обновления не относится к новой цепочке
        self.chain_refresh_label.setText("")
        self.chain_refresh_label.setVisible(False)
        self._update_chain_refresh_btn()
        self._populate_chains()
        if recalc:
            # §1.8 п.3 (арбитраж E): честная метка автопересчёта цепочек
            self.chain_age_label.setText(
                self.chain_age_label.text()
                + " (пересчитано по новым параметрам без сети)")
        self.chain_states.setCurrentWidget(self._chain_results_page)
        log.info("Сложные маршруты от «%s»: %d цепочек", anchor_station,
                 len(chains))

    def _populate_chains(self):
        """Итоговая панель + таблица лег (spec §3.4): первая строка — станция
        старта; убыток обратного плеча и обрывы видны явно."""
        best = self._chains[0]
        anchor_system, anchor_station = (self._chain_anchor or ("?", "?"))
        params = self._last_chain_params or {}
        is_closed = bool(params.get("closed", True))
        # Лучший одиночный контракт для сравнения CR/час (v1 + v2 результаты)
        singles = [o.cr_per_h for o in self._offers]
        singles += [r.offer.cr_per_h for r in self._region_offers]
        best_single = max(singles) if singles else None
        lines = [
            "Суммарная прибыль: %s CR" % _fmt_cr(best.total_profit_cr),
            "Общее время: %.0f мин" % best.total_time_min,
            "CR/час цепочки: %s [ОЦЕНКА]; лучший одиночный контракт: %s"
            % (_fmt_cr(best.cr_per_h),
               _fmt_cr(best_single) if best_single is not None else "—"),
            "Всего прыжков: %d; систем: %d"
            % (best.jumps_total, best.systems_count),
        ]
        # N5 (волна C): пометка источника дальности прыжка (динамическая по
        # кораблю либо честный фолбэк на настройку) и сводка топлива [ОЦЕНКА]
        range_note = params.get("range_note")
        if range_note:
            lines.append(str(range_note))
        total_fuel = getattr(best, "total_fuel_t", None)
        if total_fuel is None:
            lines.append("Топливо всего: н/д — данные корабля недоступны "
                         "(оценка топлива невозможна).")
        else:
            lines.append("Топливо всего: %.2f т [ОЦЕНКА] — инверсия "
                         "формулы дальности прыжка; массы internal-модулей "
                         "не учитываются (расход занижен)." % total_fuel)
        if is_closed:
            lines.append("Петля: последняя лега возвращает в «%s»%s."
                         % (anchor_station,
                            " (финиш в системе-якоре)" if best.finished_at_anchor
                            else ""))
        else:
            lines.append("Открытая цепочка: конечная остановка выбрана "
                         "прибылью, не обратным плечом.")
        if best.truncated:
            lines.append("Цепочка оборвана: %s."
                         % (best.truncation_note or "продолжений нет"))
        noted = ["лег %d: %s" % (l.step, l.note) for l in best.legs if l.note]
        if noted:
            lines.append("Пометки лег: %s." % "; ".join(noted))
        # F-JT-6 (06B волна 1, ФАКТ ГЧ): цепочки не флагировали аномальную
        # маржу (≥100 %), хотя путь контрактов флагует. Маржа лега вычислима
        # из ChainLeg.buy_price/sell_price в UI — движок НЕ трогаем; порог —
        # тот же is_anomalous_margin (trade_engine), что у контрактов/v2.
        anomalous_legs = []
        for l in best.legs:
            if l.buy_price and l.sell_price and l.buy_price > 0:
                m_pct = ((l.sell_price - l.buy_price)
                         / l.buy_price * 100.0)
                if is_anomalous_margin(m_pct):
                    anomalous_legs.append((l, m_pct))
        if anomalous_legs:
            # Этап 08: U5-7 (⚠→текст) СЛИТ с T1/U3-1 (убрано дублирующее
            # «лега» перед %s — оно уже в join-шаблоне): было «лега лега 2».
            lines.append(
                "Внимание: аномальная маржа (≥100 %%): %s — сверьте цены и "
                "спрос на рынке в игре перед закупкой."
                % "; ".join("лега %d («%s», %.0f %%)" % (l.step,
                           l.system_name, m) for l, m in anomalous_legs))
        self.chain_summary.setText("\n".join(lines))
        # «Возраст цепочки» = худший (макс.) возраст лег, AGE_COLORS (M2).
        # Вердикт 05 §3.2 п.8: флаг ярлыка берётся ИЗ ФЛАГОВ ЛЕГ (леги несут
        # полный _age_flag движка), а не пересчитывается inline-порогами;
        # при ties по age — худший флаг по порядку тяжести
        # stale > unknown > aged > fresh; unknown — без числа.
        age = best.chain_age_h
        flag = _chain_flag_from_legs(getattr(best, "legs", None) or [])
        if flag is None:
            if age < FRESH_LIMIT_H:
                flag = "fresh"
            elif age <= STALE_LIMIT_H:
                flag = "aged"
            else:
                flag = "stale"
        self.chain_age_label.setText("Возраст цепочки: %s"
                                     % age_flag_label(age, flag))
        # Этап 08 (U2-10): fallback unknown-роли вместо #607080 (dark 3.02)
        self.chain_age_label.setStyleSheet(
            "color: %s;" % AGE_COLORS.get(flag, AGE_COLORS["unknown"]))
        # Таблица лег: строка старта + леги
        dash = "—"
        rows = [("Старт", anchor_system, anchor_station, dash, dash, dash,
                 dash, dash, dash, dash, dash, dash)]
        for idx, leg in enumerate(best.legs):
            is_return = (is_closed and idx == len(best.legs) - 1
                         and leg.station_name == anchor_station
                         and leg.system_name == anchor_system)
            step = str(leg.step) + (" (возврат)" if is_return else "")
            if leg.note:
                step += " ★"
            transfer = ("в системе" if leg.distance_ly is None
                        else "%s / %.1f ly" % (
                            plural(leg.hops, "хоп", "хопа", "хопов"),
                            leg.distance_ly))
            # R2-02: пометка контрабанды в колонке товара (leg.contraband —
            # выставляется chain_engine; «неизвестно» ≠ «чисто»)
            cmark = _contraband_mark(getattr(leg, "contraband", ""))
            commodity_txt = leg.commodity_name or dash
            if commodity_txt != dash and cmark:
                commodity_txt += " — %s" % cmark
            # N4-2 (волна 3): возраст данных лег — колонка «Возраст» (10)
            leg_age = age_flag_label(getattr(leg, "data_age_h", 0.0),
                                     getattr(leg, "age_flag", "unknown"))
            # N5 (волна C): колонка «Топливо, т» (11) — честно: intra-легa
            # «—» (перелёта нет), данные корабля недоступны — «н/д» (не ноль)
            leg_fuel = getattr(leg, "fuel_t", None)
            if leg.distance_ly is None or leg.hops <= 0:
                fuel_txt = dash
            elif leg_fuel is None:
                fuel_txt = "н/д"
            else:
                fuel_txt = "%.2f" % leg_fuel
            rows.append((step, leg.system_name, leg.station_name,
                         commodity_txt,
                         "{:,} CR".format(leg.buy_price).replace(",", " ")
                         if leg.buy_price else dash,
                         "{:,} CR".format(leg.sell_price).replace(",", " ")
                         if leg.sell_price else dash,
                         "{:g}".format(leg.volume_t),
                         _fmt_cr(leg.profit_cr),
                         transfer,
                         "%.1f" % leg.time_min,
                         leg_age,
                         fuel_txt))
        self.chain_table.setRowCount(len(rows))
        # F-JT-6 (06B волна 1): янтарная подсветка лега с аномальной маржой
        # (≥100 %) — пара warn из _cell_contrast_colors (контраст WCAG
        # 6.7–10.9 в обеих темах); маркер «[!] » в колонке «Шаг»
        # (этап 08, U5-7: был глиф «⚠ » — тофу на части систем)
        warn_bg, warn_fg = _cell_contrast_colors("warn")
        for row, values in enumerate(rows):
            anom_pct = None
            if row > 0:
                leg_r = best.legs[row - 1]
                if (leg_r.buy_price and leg_r.sell_price
                        and leg_r.buy_price > 0):
                    m_pct = ((leg_r.sell_price - leg_r.buy_price)
                             / leg_r.buy_price * 100.0)
                    if is_anomalous_margin(m_pct):
                        anom_pct = m_pct
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                # Этап 08 (UXP-7, контур 2): нормализация тултипов ячеек.
                if col in (1, 2, 3):
                    set_item_tooltip(item, text)
                if row > 0:
                    leg = best.legs[row - 1]
                    if col == 0 and leg.note:
                        set_item_tooltip(item, leg.note)
                    if anom_pct is not None:
                        item.setBackground(warn_bg)
                        item.setForeground(warn_fg)
                        if col == 0:
                            item.setText("[!] " + text)
                            tip = ("Аномальная маржа лега: %.0f %% (≥100 %%) — "
                                   "сверьте цены и спрос на рынке в игре "
                                   "перед закупкой" % anom_pct)
                            cur_tip = item.toolTip()
                            # Составной тултип нормализуется ЦЕЛИКОМ после
                            # склейки (§3.1: идемпотентность).
                            set_item_tooltip(
                                item,
                                (cur_tip + "\n" + tip) if cur_tip else tip)
                    if col == 3:
                        # R2-02: пояснение пометки контрабанды в тултипе
                        cb_note = _contraband_note(
                            getattr(leg, "contraband", ""))
                        if cb_note:
                            set_item_tooltip(item, text + "\n" + cb_note)
                    if col == 7 and leg.profit_cr < 0:
                        # Убыточное обратное плечо — видно как есть (решение 3)
                        item.setForeground(QColor(AGE_COLORS["stale"]))
                    if col == 10:
                        # N4-2 (волна 3): возраст лега — цвет AGE_COLORS +
                        # тултип источника «цены рынка» (единый язык A2).
                        # Этап 08 (U2-11): в warn-строке (аномальная маржа)
                        # fg НЕ перекрывать — warn_fg на #4d3d16 давал 4.41
                        # в dark (< 4.5); возраст читаем и текстом ячейки.
                        # Fallback неизвестного age_flag — unknown-роль
                        # (был #607080, dark 3.02).
                        if anom_pct is None:
                            item.setForeground(QColor(
                                AGE_COLORS.get(getattr(leg, "age_flag", ""),
                                               AGE_COLORS["unknown"])))
                        set_item_tooltip(item, "%s\n%s" % (text,
                                                           AGE_TIP_MARKET))
                self.chain_table.setItem(row, col, item)
        # N4-2 (волна 3): янтарная строка — леги на устаревших ценах;
        # подсказка-триггер кнопки «Освежить цены этого маршрута» (A4)
        stale_legs = [l for l in best.legs
                      if getattr(l, "age_flag", "fresh") in ("aged", "stale")]
        if stale_legs:
            worst = max(float(getattr(l, "data_age_h", 0.0) or 0.0)
                        for l in stale_legs)
            steps = ", ".join(str(l.step) for l in stale_legs[:3])
            if len(stale_legs) == 1:
                head = "Лега %s посчитана" % steps
            else:
                head = "Леги %s посчитаны" % steps
            more = ""
            if len(stale_legs) > 3:
                more = " и ещё %s" % plural(len(stale_legs) - 3,
                                            "лега", "леги", "легов")
            self.chain_stale_label.setText(
                "%s%s на ценах возрастом до %.0f ч — прибыль может "
                "отличаться. Точечное обновление: «Освежить цены этого "
                "маршрута»." % (head, more, worst))
            self.chain_stale_label.setVisible(True)
        else:
            self.chain_stale_label.setText("")
            self.chain_stale_label.setVisible(False)

    def _open_chain_leg_details(self, row: int):
        """Двойной клик по легу: детали с подстановкой чисел (образец
        _offer_details_text). Строка 0 — станция старта, без сделки."""
        if not self._chains or row < 1 or row > len(self._chains[0].legs):
            if row == 0 and self._chain_anchor:
                anchor_system, anchor_station = self._chain_anchor
                _show_text_dialog(
                    self, "Начало маршрута",
                    "Старт цепочки: «%s» (система «%s»).\nЛега 1 покупает "
                    "здесь; петля возвращается сюда." % (anchor_station,
                                                         anchor_system))
            return
        leg = self._chains[0].legs[row - 1]
        anchor_system, anchor_station = (self._chain_anchor or ("?", "?"))
        _show_text_dialog(self, "Детали леги",
                          self._chain_leg_details_text(
                              leg, row, anchor_system, anchor_station))

    @staticmethod
    def _chain_leg_details_text(leg, row: int, anchor_system: str,
                                anchor_station: str) -> str:
        """Формула леги цепочки с подстановкой чисел. Покупка лег k — станция
        предыдущего лега (для лег 1 — якорь); станция продажи — в самой леге."""
        lines = [
            "Лега %d: покупка «%s» → продажа «%s» (система «%s»)"
            % (leg.step, leg.commodity_name or "—", leg.station_name,
               leg.system_name),
            "Старт цепочки: «%s» (система «%s»)" % (anchor_station,
                                                    anchor_system),
            "",
            "Расчёт леги (подстановка чисел):",
            "  покупка = %s\u00A0CR, продажа = %s\u00A0CR"
            % ("{:,}".format(leg.buy_price).replace(",", " ")
               if leg.buy_price else "—",
               "{:,}".format(leg.sell_price).replace(",", " ")
               if leg.sell_price else "—"),
            "  маржа/т = %d\u00A0CR" % leg.unit_margin_cr,
            "  объём   = минимум из: трюм, капитал/цена, предложение, "
            "спрос = %g\u00A0т" % leg.volume_t,
            "  прибыль = объём × маржа/т = %s\u00A0CR"
            % _fmt_cr(leg.profit_cr),
            "  перелёт = %s" % ("в системе (внутри одной системы)"
                                if leg.distance_ly is None
                                else "%s, %.1f ly"
                                % (plural(leg.hops, "хоп", "хопа", "хопов"),
                                   leg.distance_ly)),
            "  время   = %.1f\u00A0мин [ОЦЕНКА] (время перелёта и посадки — "
            "см. «Настройки»)" % leg.time_min,
            # N5 (волна C): топливо лега — инверсия формулы дальности
            "  топливо = %s" % _chain_leg_fuel_text(leg),
            "",
            "Источник данных:",
            "  возраст данных: %.1f ч (%s)"
            % (leg.data_age_h, AGE_LABELS.get(leg.age_flag, leg.age_flag)),
            "  источник: %s" % leg.source,
        ]
        if leg.note:
            lines.append("  пометка: %s" % leg.note)
        # R2-02: пометка контрабанды (leg.contraband — chain_engine)
        cb_note = _contraband_note(getattr(leg, "contraband", ""))
        if cb_note:
            lines.append("  %s" % cb_note)
        if leg.step > 1:
            lines.append("  покупка предыдущей лег: станция шага %d таблицы"
                         % (leg.step - 1))
        return "\n".join(lines)

    # --------------------------------------------------------------- шаблоны

    def _refresh_chain_templates(self):
        combo = self.chain_template_combo
        combo.clear()
        for name in self._settings.saved_searches:
            combo.addItem(str(name))

    @Slot()
    def _save_chain_template(self):
        """Решение 8: сохраняется только шаблон (якорь+N+тип+критерий) в
        settings.saved_searches; результат цепочки живёт в сессии."""
        params = self._last_chain_params
        if not params:
            QMessageBox.information(
                self, "Шаблоны",
                "Сначала постройте маршрут: правый клик по контракту → "
                "«Построить сложный маршрут…» (вкладка «Поиск контрактов» "
                "или результаты «От текущей точки»).")
            return
        criterion_labels = {"cr_per_h": "CR/час", "profit": "прибыль",
                            "time_budget": "бюджет времени"}
        base = "%s — %s, %s, %s" % (
            params.get("anchor_station", "?"),
            plural(int(params["n_legs"]), "лега", "леги", "лег"),
            "петля" if params.get("closed", True) else "открытая",
            criterion_labels.get(params.get("criterion"), "?"))
        name, i = base, 2
        while name in self._settings.saved_searches:
            name = "%s (#%d)" % (base, i)
            i += 1
        tpl = {
            "anchor_system": params.get("anchor_system"),
            "anchor_station": params.get("anchor_station"),
            "n_legs": int(params["n_legs"]),
            "closed": bool(params.get("closed", True)),
            "criterion": params.get("criterion"),
            "time_budget_min": params.get("time_budget_min"),
            "pad_size": params.get("pad_size"),
            "age_filter": bool(params.get("age_h")),
            "age_h": params.get("age_h"),
            "continue_with_best": bool(params.get("continue_with_best")),
            "saved_at": datetime.now(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"),
        }
        self._settings.saved_searches[name] = tpl
        try:
            save_settings(self._settings)
        except OSError as exc:
            QMessageBox.warning(self, "Шаблоны",
                                "Не удалось сохранить шаблон: %s" % exc)
            return
        self._refresh_chain_templates()
        self.chain_template_combo.setCurrentText(name)
        log.info("Шаблон цепочки сохранён: %s", name)

    @Slot()
    def _apply_chain_template(self):
        name = self.chain_template_combo.currentText()
        tpl = self._settings.saved_searches.get(name)
        if not isinstance(tpl, dict):
            QMessageBox.information(self, "Шаблоны",
                                    "Выберите шаблон из списка.")
            return
        self._open_chain_dialog(
            tpl.get("anchor_system") or self._settings.player_system or "?",
            tpl.get("anchor_station") or "?",
            tpl.get("anchor_station_id"), template=tpl)

    @Slot()
    def _delete_chain_template(self):
        name = self.chain_template_combo.currentText()
        if name not in self._settings.saved_searches:
            return
        del self._settings.saved_searches[name]
        try:
            save_settings(self._settings)
        except OSError as exc:
            QMessageBox.warning(self, "Шаблоны",
                                "Не удалось сохранить изменения: %s" % exc)
            return
        self._refresh_chain_templates()
        log.info("Шаблон цепочки удалён: %s", name)

    # ------------------------------------------------------------------- sync

    def _build_sync_tab(self):
        page = QWidget()
        root = QVBoxLayout(page)
        # Прогресс синхронизаций (запрос пользователя 2026-12-28): консольные
        # окна подпроцессов подавлены (sync_service._spawn_kwargs) — прогресс
        # и статусы видны только в окне приложения. В покое скрыты.
        self.sync_progress_bar = QProgressBar(page)
        self.sync_progress_bar.setObjectName("sync_progress_bar")
        self.sync_progress_bar.setRange(0, 0)  # индикатор без процентов
        self.sync_progress_bar.setTextVisible(False)
        self.sync_progress_bar.setFixedHeight(6)
        self.sync_progress_bar.setVisible(False)
        root.addWidget(self.sync_progress_bar)
        self.sync_status_label = QLabel("", page)
        self.sync_status_label.setObjectName("sync_status_label")
        self.sync_status_label.setWordWrap(True)
        self.sync_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.sync_status_label.setVisible(False)
        root.addWidget(self.sync_status_label)
        self.sync_table = QTableWidget(0, 4)
        _set_left_headers(self.sync_table,
                          ("Модуль", "Статус", "Последняя синхронизация",
                           "Детали"),
                          # A2 (волна 3): единый язык возраста — точный
                          # источник в тултипе ячейки-age
                          {2: "Время с последнего обновления модуля. Точный "
                              "источник — в тултипе ячейки. %s"
                              % AGE_THRESHOLD_NOTE})
        hdr = self.sync_table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        # D1/U13: «Модуль» ~200 px, «Последняя синхронизация» ~180 px,
        # «Детали» — stretch; заголовки по левому краю (D5).
        self.sync_table.setColumnWidth(0, 200)
        self.sync_table.setColumnWidth(1, 105)
        self.sync_table.setColumnWidth(2, 180)
        self.sync_table.setColumnWidth(3, 560)
        self.sync_table.verticalHeader().setVisible(False)
        hdr.setStretchLastSection(False)
        hdr.setMinimumSectionSize(48)
        self.sync_table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers)
        # D5/U13: высота таблицы — по содержимому (без пустоты), кнопки —
        # панелью сразу под таблицей.
        root.addWidget(self.sync_table)
        btns = QHBoxLayout()
        # Отдельную кнопку «Синхронизировать экономику (Sol)» убрали с панели по
        # решению пользователя 2026-12-27: приложение работает от текущей системы,
        # кнопка Sol сбивала с толку. Модуль economy остаётся доступен внутри
        # «Синхронизировать всё», в меню трея и по кнопке баннера возраста; для
        # текущего региона используйте «Экономика от текущей точки» ниже.
        for module, title in (("ships", "Синхронизировать корабли"),
                              ("modules", "Синхронизировать модули"),
                              ("all", "Синхронизировать всё")):
            if module == "all":
                # UXP-2 (вердикт 08 §4): VLine-разделитель перед кнопкой «всё»
                # — массовая синхронизация визуально отделена от точечных.
                btns.addSpacing(24)
                _sep = QFrame()
                _sep.setFrameShape(QFrame.Shape.VLine)
                _sep.setFrameShadow(QFrame.Shadow.Sunken)
                btns.addWidget(_sep)
                btns.addSpacing(24)
            b = QPushButton(title)
            if module == "economy":
                b.setToolTip(
                    "Базовый модуль экономики синхронизирует системы из списка "
                    "модуля (data/economy/systems.json — сейчас только Sol). "
                    "После успешного синка ваша «Система игрока» (если она не "
                    "Sol) дополнительно обновляется режимом «только якорь».")
            if module == "all":
                # UXP-2: подтверждение — ТОЛЬКО в обёртке клика (не в
                # _start_sync: прямой вызов теста stage05 не должен висеть
                # на модалке в offscreen).
                b.clicked.connect(lambda _=False: self._confirm_and_start_sync())
            else:
                b.clicked.connect(lambda _=False, m=module: self._start_sync(m))
            btns.addWidget(b)
            # Вердикт 05 §4.3 п.3: явная сетевая кнопка — под offline-гейт
            self._network_btns.append((b, b.toolTip()))
        btns.addStretch()
        # Вердикт 05 §4.2/§5: правый ряд — порядок
        # «Быстро обновить цены (у якоря)» → «Собрать диагностику…»
        # → «Обновить статусы».
        self.fast_manual_btn = QPushButton("Быстро обновить цены (у якоря)")
        self.fast_manual_btn.setToolTip(FAST_MANUAL_TIP)
        self.fast_manual_btn.clicked.connect(self._fast_manual_clicked)
        btns.addWidget(self.fast_manual_btn)
        self._network_btns.append((self.fast_manual_btn, FAST_MANUAL_TIP))
        self.diag_btn = QPushButton("Собрать диагностику…")
        self.diag_btn.setToolTip(DIAGNOSTICS_TIP)
        self.diag_btn.clicked.connect(self._diagnostics_clicked)
        btns.addWidget(self.diag_btn)
        refresh = QPushButton("Обновить статусы")
        refresh.setToolTip(
            "Перечитать файл статусов синхронизаций и время последних загрузок "
            "с диска и обновить таблицу на этой вкладке (без сети).")
        refresh.clicked.connect(self._refresh_sync_tab)
        btns.addWidget(refresh)
        root.addLayout(btns)

        grp_region = QGroupBox("Регион «от текущей точки» (системы и станции)")
        grp_region.setToolTip(
            "Синхронизация цен и станций областей вокруг любой системы-якоря "
            "(кэш региона в локальной БД local_cache.db для поиска «От текущей "
            "точки», охватов по области и сложных маршрутов)")
        form_reg = QFormLayout(grp_region)
        row_reg = QHBoxLayout()
        self.sync_region_anchor_combo = QComboBox()
        self.sync_region_anchor_combo.setEditable(True)
        # Этап 08 (U5-9): однострочные поля синка — не на всю ширину
        self.sync_region_anchor_combo.setMaximumWidth(480)
        self.sync_region_anchor_combo.setToolTip(
            "Система-якорь: выберите из списка (первый пункт — «Система "
            "игрока») или впишите вручную")
        self.sync_region_radius_spin = QSpinBox()
        self.sync_region_radius_spin.setRange(
            1, sync_service.REGION_MAX_RADIUS_LY)
        self.sync_region_radius_spin.setSuffix(" ly")
        self.sync_region_radius_spin.setMaximumWidth(240)
        self.sync_region_radius_spin.setToolTip(
            "Радиус области вокруг якоря в световых годах (1–100)")
        self.sync_region_tab_btn = QPushButton("Синхронизировать регион")
        # Этап 08 (U5-5): primary-кнопка экрана синхронизации
        self.sync_region_tab_btn.setObjectName("primarySyncBtn")
        self.sync_region_tab_btn.setStyleSheet(_primary_btn_style())
        self.sync_region_tab_btn.setToolTip(
            "Загрузить станции и цены систем вокруг выбранного якоря (сеть "
            "только в модуле синхронизации; результат — в уведомлениях трея "
            "и в строке «Регион «от текущей точки»» выше)")
        self.sync_region_tab_btn.clicked.connect(
            self._sync_region_from_sync_tab)
        self.sync_region_refresh_btn = QPushButton("Обновить принудительно")
        self.sync_region_refresh_btn.setToolTip(
            "Для галочки «Только система якоря» — перезагрузить цены этой системы "
            "прямо сейчас, игнорируя 6-часовой срок жизни кэша. Для обычного "
            "радиуса — не брать старый файл кэша целиком, а догрузить только "
            "новые и устаревшие системы (инкрементально, через общий склад рынков).")
        self.sync_region_refresh_btn.clicked.connect(
            self._force_sync_region_from_sync_tab)
        _sync_anchor_lbl = QLabel("Система-якорь")
        # Этап 08 (T3/U3-3): тултип-пояснение единого термина
        _sync_anchor_lbl.setToolTip(
            "Система-якорь — точка отсчёта поиска: система игрока из журнала "
            "или выбранная вручную")
        row_reg.addWidget(_sync_anchor_lbl)
        row_reg.addWidget(self.sync_region_anchor_combo, 1)
        row_reg.addWidget(QLabel("Радиус"))
        row_reg.addWidget(self.sync_region_radius_spin)
        row_reg.addWidget(self.sync_region_tab_btn)
        row_reg.addWidget(self.sync_region_refresh_btn)
        form_reg.addRow(row_reg)
        # Этап 08 (U4-1, арбитраж 1, вариант (a)): имя контрола синка —
        # «Синхронизировать только система-якорь» (раньше ДВЕ галочки с
        # одинаковым именем «Только система якоря» на разных вкладках);
        # значение зеркалируется на вкладку поиска. «Синк:» в имя НЕ введено
        # (консенсус §4, T5).
        self.sync_region_only_anchor_chk = QCheckBox(
            "Синхронизировать только система-якорь")
        # UX-29 N4 (UX-1 §5): строки ≤78 зн. (явные переносы).
        self.sync_region_only_anchor_chk.setToolTip(
            "Загрузить станции и цены только выбранной системы-якоря,\n"
            "без соседних систем (радиус не влияет; кэш отдельный).\n"
            "Значение зеркалируется на вкладку «Поиск контрактов».")
        self.sync_region_only_anchor_chk.toggled.connect(
            self._on_sync_only_anchor_toggled)
        # Этап 08 (U4-1): зеркалирование радиуса между вкладками (только
        # пользовательские изменения — программная установка в _load_filters
        # идёт под blockSignals/флагом _anchor_mirroring)
        self.region_radius_spin.valueChanged.connect(
            self._mirror_radius_to_sync)
        self.sync_region_radius_spin.valueChanged.connect(
            self._mirror_radius_to_search)
        form_reg.addRow(self.sync_region_only_anchor_chk)
        self.sync_region_tab_hint = QLabel(
            "Загружает станции и цены областей в локальный кэш региона (хранится "
            "в БД local_cache.db — питает поиск «От текущей точки», охваты по "
            "области и «Сложные маршруты»). После успешной синхронизации регион "
            "автоматически пересобирает базу данных и добавляет новые "
            "станции в таблицу выше — поэтому отдельной кнопки «только Sol» "
            "здесь больше не нужно.")
        self.sync_region_tab_hint.setWordWrap(True)
        self.sync_region_tab_hint.setStyleSheet(_muted_style())
        form_reg.addRow(self.sync_region_tab_hint)
        self.econ_from_pos_btn = QPushButton(
            "Экономика от текущей точки (по позиции из игры)")
        self.econ_from_pos_btn.setMinimumWidth(320)
        # Этап 08 (U5-9/U5-11(б)): кнопка не растягивается на всю строку
        self.econ_from_pos_btn.setMaximumWidth(520)
        # UXP-8 (вердикт 08 §4): 467 → 359 дословно.
        self.econ_from_pos_btn.setToolTip(
            "Синхронизировать цены и станции вокруг ВАШЕГО текущего "
            "положения (система — из журнала игры, иначе из поля "
            "системы-якоря). Радиус и режим «Только система якоря» — из "
            "полей этого блока выше. Свежие системы переиспользуются из "
            "общего склада. После синка локальная база пересобирается "
            "автоматически — данные доступны в обоих режимах поиска. Дамп "
            "Sol не качается.")
        self.econ_from_pos_btn.clicked.connect(
            self.sync_region_from_current_position)
        form_reg.addRow(self.econ_from_pos_btn)
        # Вердикт 05 §4.3 п.3: региональные кнопки — под offline-гейт
        self._network_btns.append((self.sync_region_tab_btn,
                                   self.sync_region_tab_btn.toolTip()))
        self._network_btns.append((self.sync_region_refresh_btn,
                                   self.sync_region_refresh_btn.toolTip()))
        self._network_btns.append((self.econ_from_pos_btn,
                                   self.econ_from_pos_btn.toolTip()))
        root.addWidget(grp_region)

        self.economy_age_label = QLabel("")
        self.economy_age_label.setWordWrap(True)
        root.addWidget(self.economy_age_label)
        # §1.5 п.3: серая строка быстрого режима — economy_age_label от fast_*
        # НЕ пересчитывается (это отдельный слой)
        self.fast_economy_label = QLabel("")
        self.fast_economy_label.setWordWrap(True)
        self.fast_economy_label.setStyleSheet(_muted_style())
        self.fast_economy_label.setToolTip(
            "Станции, которые быстрый режим экономики («Быстрый: поиск + "
            "онлайн-обновление лучших предложений») недавно проверял онлайн. "
            "Данные хранятся в таблицах fast_markets/fast_prices "
            "(local_cache.db) и питают гибридный поиск; возраст — по времени "
            "рынка станции в источнике (price_ts), а не по времени скачивания.")
        root.addWidget(self.fast_economy_label)
        self.canon_economy_age_label = QLabel("")
        self.canon_economy_age_label.setWordWrap(True)
        self.canon_economy_age_label.setStyleSheet(_muted_style())
        self.canon_economy_age_label.setToolTip(
            "Пояснение разницы: кнопка «Экономика от текущей точки» синхронизирует региональный "
            "кэш (цены станций вокруг вашей системы) и обновляет возраст в верхнем лейбле. Она НЕ "
            "скачивает заново базовый снимок Spansh Sol, от которого считается канонный возраст.")
        root.addWidget(self.canon_economy_age_label)
        self.bg_status_label = QLabel("")
        self.bg_status_label.setWordWrap(True)
        self.bg_status_label.setStyleSheet(_muted_style())
        root.addWidget(self.bg_status_label)
        root.addStretch(1)
        self._refresh_sync_tab()
        # Вердикт 05 §4.3 п.3: начальное состояние явных сетевых кнопок
        # (offline — disabled с честным тултипом).
        self._update_network_buttons_enabled()
        self.sync_tab = page
        _ti = self.tabs.addTab(page, "Синхронизация")
        # N-10 (вердикт 08 §7.2): тултип вкладки дословно.
        self.tabs.setTabToolTip(_ti, "Скачивание и обновление данных "
                                     "программы: корабли, модули, реестры, "
                                     "экономика.")

    def _sync_region_fields_from_sync_tab(self):
        anchor = self.sync_region_anchor_combo.currentText().strip()
        self.region_anchor_combo.setCurrentText(anchor)
        # Этап 08 (U4-1): перенос под guard-флагом — зеркалирование toggled/
        # valueChanged уже держит значения равными; guard защищает от
        # рекурсии и от перезаписи настроек при программной синхронизации.
        self._anchor_mirroring = True
        try:
            self.region_radius_spin.setValue(
                self.sync_region_radius_spin.value())
            self.region_only_anchor_chk.setChecked(
                self.sync_region_only_anchor_chk.isChecked())
        finally:
            self._anchor_mirroring = False

    @Slot(bool)
    def _on_search_only_anchor_toggled(self, checked: bool):
        """Этап 08 (U4-1, арбитраж 1): действие пользователя на вкладке
        поиска — спинбокс радиуса + зеркало на вкладку «Синхронизация»
        (программные установки под _anchor_mirroring зеркало НЕ запускают).
        ED-36 (F4, пакет фич 2026-12-29): спин «Радиус» гасится ТОЛЬКО в
        охватах, где радиус не используется (anchor/system при галочке);
        в radius/jumps спин активен — охват задаёт радиус (_radius_spin_enabled)."""
        amode = "anchor"
        if hasattr(self, "area_mode_combo"):
            amode = self.area_mode_combo.currentData() or "anchor"
        self.region_radius_spin.setEnabled(
            _radius_spin_enabled(amode, checked))
        if self._anchor_mirroring:
            return
        self._anchor_mirroring = True
        try:
            self.sync_region_only_anchor_chk.setChecked(checked)
        finally:
            self._anchor_mirroring = False
        if hasattr(self, "area_hint_label"):
            amode = self.area_mode_combo.currentData() or "anchor"
            self._on_area_mode_changed(self.area_mode_combo.currentIndex())
            page = (self.states.currentWidget() if hasattr(self, "states")
                    else None)
            empty_region = (page is getattr(self, "_empty_page", None)
                            and getattr(self, "_empty_mode", "") == "region")
            if (amode == getattr(self, "_region_area_mode", None)
                    and not getattr(self, "_region_running", False)
                    and not getattr(self, "_loading_filters", False)
                    and (page is getattr(self, "_region_results_page", None)
                         or empty_region)):
                self._recalc_region_view(amode=amode)
        # Контекст авто-синка: only_anchor определяет ТИП кэша и путь отсчёта
        self._push_region_planner_context()
        self._update_region_auto_sync_label()

    @Slot(bool)
    def _on_sync_only_anchor_toggled(self, checked: bool):
        """Этап 08 (U4-1): симметричный обработчик вкладки «Синхронизация»."""
        self.sync_region_radius_spin.setEnabled(not checked)
        if self._anchor_mirroring:
            return
        self._anchor_mirroring = True
        try:
            self.region_only_anchor_chk.setChecked(checked)
        finally:
            self._anchor_mirroring = False

    @Slot(int)
    def _mirror_radius_to_sync(self, value: int):
        """Этап 08 (U4-1): радиус поиска → спинбокс радиуса синка."""
        if self._anchor_mirroring:
            return
        self._anchor_mirroring = True
        try:
            self.sync_region_radius_spin.setValue(value)
        finally:
            self._anchor_mirroring = False

    @Slot(int)
    def _mirror_radius_to_search(self, value: int):
        """Этап 08 (U4-1): радиус синка → спинбокс радиуса поиска."""
        if self._anchor_mirroring:
            return
        self._anchor_mirroring = True
        try:
            self.region_radius_spin.setValue(value)
        finally:
            self._anchor_mirroring = False

    def _sync_region_from_sync_tab(self):
        """Кнопка на вкладке «Синхронизация»: переносит якорь/радиус в общий
        блок «От текущей точки» и вызывает общий путь sync_region()."""
        self._sync_region_fields_from_sync_tab()
        self.sync_region()

    def _force_sync_region_from_sync_tab(self):
        """«Обновить принудительно»: обход 6-часового TTL (для one-system —
        принудительная перезагрузка; для радиуса — инкрементный догруз)."""
        self._sync_region_fields_from_sync_tab()
        self.sync_region(force_refresh=True)

    # ------------------- вердикт 05 §4.2/§4.3: быстрое обновление цен

    @Slot()
    def _fast_manual_clicked(self):
        """Вердикт 05 §4.2: «Быстро обновить цены (у якоря)» — запуск через
        существующий quick_check.run_quick_check (QThreadPool-воркер, сеть
        только в подпроцессе; таймаут подпроцесса — в сервисе). Якорь/радиус
        — из полей региона этой вкладки (зеркала вкладок синхронны)."""
        if getattr(self, "_fast_manual_running", False):
            return
        if self._economy_mode() == "offline":
            # Кнопка в offline disabled; гейт — defense in depth (§4.3 п.5).
            # Строка статуса — PlainText, переносы <br> не нужны.
            self.sync_status_label.setText(
                OFFLINE_NETWORK_TIP.replace("<br>", " "))
            self.sync_status_label.setVisible(True)
            return
        bridge = getattr(self, "_bridge", None)
        if (self._quick_running or self._region_sync_running
                or self._region_running or self._route_refresh_running
                or getattr(bridge, "is_busy", False)):
            log.info("Быстрое обновление цен: пропуск — занята другая "
                     "сетевая задача")
            self.sync_status_label.setText(NETWORK_BUSY_TEXT)
            self.sync_status_label.setVisible(True)
            return
        anchor = (self.sync_region_anchor_combo.currentText() or "").strip()
        if not anchor:
            anchor = (self._settings.player_system or "").strip() or "Sol"
        within_ly = float(self.sync_region_radius_spin.value())
        self._fast_manual_running = True
        self._fast_mode_snapshot = self._economy_mode()
        self._fast_manual_anchor = anchor
        self.fast_manual_btn.setEnabled(False)
        # Региональные кнопки на время прогона гасятся (образец
        # _start_region_sync_worker); финал разблокирует ВСЕГДА.
        for attr in ("sync_region_tab_btn", "sync_region_refresh_btn",
                     "econ_from_pos_btn"):
            b = getattr(self, attr, None)
            if b is not None:
                b.setEnabled(False)
        self._sync_progress_start(
            "Быстрое обновление цен «%s»…" % anchor)
        worker = FastManualCheckWorker(self._settings, within_ly, anchor)
        worker.finished.connect(self._on_fast_manual_finished)
        self._active_workers.append(worker)
        worker.finished.connect(lambda *a: self._active_workers.remove(worker))
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().start(worker)
        log.info("Быстрое обновление цен: запуск «%s» r=%g ly", anchor,
                 within_ly)

    def _on_fast_manual_finished(self, summary):
        """Вердикт 05 §4.2: финал ВСЕГДА в одном обработчике —
        _fast_manual_running=False, разблокировка кнопки И региональных
        кнопок без условий (инвариант 6), строка итога, _refresh_sync_tab
        и баллун трея. Формулировка «завершено/проверка», НЕ «обновлено»
        (правило P1 вердикта 05 §3.1)."""
        summary = summary if isinstance(summary, dict) else {}
        self._fast_manual_running = False
        self.fast_manual_btn.setEnabled(True)   # инвариант 6: ВСЕГДА
        self._update_network_buttons_enabled()  # offline/регион — обратно
        anchor = self._fast_manual_anchor or "—"
        # Смена режима во время прогона: результат не применяется (образец
        # sequence-guard'а гибридного поиска).
        if self._economy_mode() != getattr(self, "_fast_mode_snapshot", None):
            self._sync_progress_finish(
                "Режим сменился — результат быстрого обновления не применён")
            return
        status = str(summary.get("status") or "error")
        if status in ("error", "offline"):
            detail = str(summary.get("detail") or "").strip()
            # Одна строка без traceback (образец _quick_fail_reason);
            # полный текст — в лог.
            reason = (detail.splitlines()[0][:200] if detail
                      else _quick_fail_reason(""))
            text = "Быстрое обновление цен не выполнено: %s" % reason
            log.warning("Быстрое обновление цен: %s (detail: %s)",
                        reason, detail[:300])
        else:
            stations_n = int(summary.get("stations_ok") or 0)
            text = ("Быстрое обновление цен завершено: %s от «%s»"
                    % (plural(stations_n, "станция", "станции", "станций"),
                       anchor))
            log.info("%s (статус %s)", text, status)
        self._sync_progress_finish(text)
        self._refresh_sync_tab()
        self.region_tray_message.emit("Быстрое обновление цен", text)

    # ------------------- вердикт 05 §5: «Собрать диагностику…»

    @Slot()
    def _diagnostics_clicked(self):
        """Вердикт 05 §5: выбор файла через QFileDialog.getSaveFileName
        (ОТМЕНА — no-op, состояние НЕ меняется), сбор — в QThreadPool-
        воркере (UI-поток логи не копирует). Offline-гейт НЕ нужен: сбор
        локальный, сетевых вызовов в модуле диагностики нет."""
        if getattr(self, "_diag_running", False):
            return
        default_name = _diag_default_zip_name()
        mod = _diagnostics_module
        if mod is None:
            try:
                from app import diagnostics as mod  # ленивый повтор (§8.1)
            except ImportError:
                mod = None
        if mod is not None and hasattr(mod, "default_zip_name"):
            try:
                default_name = str(mod.default_zip_name()) or default_name
            except Exception:  # noqa: BLE001 — имя не критично к сборке
                pass
        path, _flt = QFileDialog.getSaveFileName(
            self, "Сохранить диагностический архив…",
            str(Path.home() / default_name),
            "Архив (*.zip)")
        if not path:
            return  # отмена — no-op (прецедент экспорта профиля)
        self._diag_running = True
        self.diag_btn.setEnabled(False)
        self.sync_status_label.setText("Собираю диагностический архив…")
        self.sync_status_label.setVisible(True)
        self._activity_start("diagnostics", "Сбор диагностического архива…")
        from PySide6.QtCore import QThreadPool
        w = DiagnosticsWorker(Path(path))
        w.finished.connect(self._on_diagnostics_finished)
        self._active_workers.append(w)
        w.finished.connect(lambda *a: self._active_workers.remove(w))
        QThreadPool.globalInstance().start(w)

    def _on_diagnostics_finished(self, result):
        """Финал УСПЕХА и ЛЮБОЙ ошибки (единый обработчик — «вечной
        блокировки» нет): разблокировка ВСЕГДА, путь показывается ТЕКСТОМ,
        баллун трея; БЕЗ модалок и QDesktopServices (§5 пп.6-7)."""
        result = result if isinstance(result, dict) else {}
        self._diag_running = False
        self.diag_btn.setEnabled(True)   # инвариант 6: ВСЕГДА
        self._activity_finish("diagnostics")
        if result.get("ok"):
            path = str(result.get("path") or "")
            text = ("Архив сохранён: %s — перешлите этот файл при обращении"
                    % path)
            log.info("Диагностический архив сохранён: %s", path)
        else:
            reason = str(result.get("reason") or "").strip()
            text = "Не удалось собрать диагностический архив: %s" % (
                reason.splitlines()[0][:200] if reason
                else "неизвестная ошибка")
            log.warning("Сбор диагностического архива не удался: %s", reason)
        self.sync_status_label.setText(text)
        self.sync_status_label.setVisible(True)
        self.region_tray_message.emit("Диагностический архив", text)

    # ------------------- вердикт 05 §4.3 п.3: offline-политика кнопок

    def _update_network_buttons_enabled(self):
        """Централизованный метод состояния явных сетевых кнопок
        (вердикт 05 §4.3 п.3): в offline — disabled + единый честный
        тултип; не-offline — обычные тултипы и доступность (региональные
        кнопки и быстрая обновляются только на время своих прогонов)."""
        offline = self._economy_mode() == "offline"
        fast_busy = bool(getattr(self, "_fast_manual_running", False))
        region_busy = bool(getattr(self, "_region_sync_running", False)
                           or getattr(self, "_region_running", False))
        region_ids = {id(getattr(self, a, None)) for a in
                      ("sync_region_tab_btn", "sync_region_refresh_btn",
                       "econ_from_pos_btn")}
        for btn, tip in getattr(self, "_network_btns", []):
            if btn is None:
                continue
            if offline:
                btn.setEnabled(False)
                btn.setToolTip(OFFLINE_NETWORK_TIP)
                continue
            if tip:
                # Пустой сохранённый тултип НЕ затираем: у кнопок без
                # явного тултипа его позднее проставляет
                # _ensure_button_tooltips (контроль UX «ни одна кнопка без
                # подсказки»).
                btn.setToolTip(tip)
            if btn is getattr(self, "fast_manual_btn", None):
                btn.setEnabled(not fast_busy)
            elif id(btn) in region_ids:
                btn.setEnabled(not (region_busy or fast_busy))
            else:
                btn.setEnabled(True)

    def sync_region_from_current_position(self) -> bool:
        """Кнопка «Экономика от текущей точки»: якорь — фактическая последняя
        система игрока из журнала (fallback — поле якоря/настроек), радиус и
        режим — из блока региона на вкладке «Синхронизация». Идёт общий путь
        sync_region (кэш/склад/скачивание + авто-пересборка ed.db в фоне)."""
        loc = journal_tracker.read_current_location()
        anchor = str((loc or {}).get("system") or "").strip()
        src = "журнал игры"
        if not anchor:
            anchor = (self.sync_region_anchor_combo.currentText() or "").strip()
            if not anchor:
                anchor = (self._settings.player_system or "").strip() or "Sol"
            src = "настройки/поле якоря (журнал игры не найден)"
        self.sync_region_anchor_combo.setCurrentText(anchor)
        self._sync_region_fields_from_sync_tab()
        log.info("Экономика от текущей точки: якорь «%s» (источник — %s), "
                 "r=%g ly, only_anchor=%s", anchor, src,
                 self.region_radius_spin.value(),
                 self.region_only_anchor_chk.isChecked())
        return self.sync_region(force_refresh=False)

    def _confirm_and_start_sync(self):
        """UXP-2 (вердикт 08 §4): подтверждение «Синхронизировать всё» —
        модалка ТОЛЬКО здесь (в обёртке клика), не в _start_sync. Текст и
        заголовок дословно из вердикта; кнопка по умолчанию — отказная
        (защита от случайного Enter, r2-A OI-2); образцом служит
        подтверждение догрузки региона (_confirm_region_reload).
        Точечные синки (корабли/модули) диалог НЕ получают."""
        answer = QMessageBox.question(
            self, "Синхронизировать всё?",
            "Синхронизировать все данные сразу: корабли, модули (каталог), "
            "реестры ID, экономику и координаты — и пересобрать локальную "
            "базу? Это длительная сетевая операция. Кнопки слева запускают "
            "один вид данных по отдельности.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self._start_sync("all")

    def _start_sync(self, module: str):
        log.info("Запрошена синхронизация: %s", module)
        # Вердикт 05 §4.3 п.2: offline = 0 сети ВСЕГДА — явные кнопки
        # «Синхронизировать корабли/модули/всё», кнопка баннера и кнопки
        # ошибок проходят через этот метод (defense in depth к disabled).
        if self._economy_mode() == "offline":
            text = ("Режим «Только сохранённые данные (без сети)»: "
                    "синхронизация «%s» недоступна — переключите режим "
                    "экономики в «Настройки» → «Поиск маршрутов (режим "
                    "экономики)»." % _sync_module_label(module))
            self.sync_status_label.setText(text)
            self.sync_status_label.setVisible(True)
            self.region_tray_message.emit("Синхронизация", text)
            return
        # Вердикт 05 §4.2: единый текст занятости при быстром обновлении.
        if getattr(self, "_fast_manual_running", False):
            self.sync_status_label.setText(FAST_BUSY_TEXT)
            self.sync_status_label.setVisible(True)
            return
        if self._bridge is not None and hasattr(self._bridge, "sync"):
            self._bridge.sync(module)
        else:
            self.sync_requested.emit(module)

    @Slot(object)
    def _on_sync_finished(self, result):
        self._refresh_sync_tab()
        label = MODULE_LABELS.get(result.module, result.module)
        self._sync_progress_finish(
            "Синхронизация «%s» завершена: статус %s"
            % (_sync_module_label(result.module), result.status))
        # CR-9/г: модальный диалог — ТОЛЬКО для ошибок синка, запущенного
        # пользователем. Фоновый эконом-синк (~12 ч) — только лог (уведомление
        # уже даёт трей-баллун, tray.py); успех пользовательского синка — лог.
        background = bool(getattr(self._bridge, "last_sync_background", False))
        if background:
            log.info("Фоновая синхронизация '%s' завершена: статус %s "
                     "(%.0f с) — уведомление через трей",
                     label, result.status, result.duration_s)
            return
        if result.status == "error":
            # R3-1/R3-5 (ревью 05): detail из результата — прямо в диалог
            # (обрезан, чтобы не раздувать модалку); полный текст — в логе.
            msg = "Модуль «%s»: статус error (rc=%d)." % (label, result.rc)
            detail_txt = str(getattr(result, "detail", "") or "").strip()
            if detail_txt:
                msg += "\n%s" % detail_txt[:300]
            msg += "\nПодробности — logs/app.log."
            QMessageBox.warning(self, "Ошибка синхронизации", msg)
        else:
            log.info("Синхронизация '%s' завершена: статус %s (%.0f с)",
                     label, result.status, result.duration_s)
        # После базовой экономики (список модулей = Sol) обновляем и фактическую
        # «Систему игрока», если она не Sol — чтобы свежие цены её станций тоже
        # попадали в склад/кэш/ed.db. Только для настоящего DataLayer (в тестах
        # с фейками авто-добор не запускается) и если регион сейчас свободен.
        ps = (self._settings.player_system or "").strip()
        if (getattr(result, "module", "") == "economy"
                and result.status in ("ok", "partial")
                and ps and ps.lower() != "sol"
                and self._data is not None
                and hasattr(self._data, "release")
                and not self._region_sync_running and not self._region_running):
            log.info("Авто-добор экономики системы игрока «%s» (режим только "
                     "система якоря)", ps)
            self._start_region_sync_worker(ps, float(
                self.region_radius_spin.value()), only_anchor=True)

    # --- Прогресс длительных операций (запросы пользователя 2026-12-28) ---
    # Консольные окна подпроцессов подавлены в sync_service._spawn_kwargs;
    # прогресс виден глобально — индикатор в статус-баре (с любой вкладки)
    # + детальная строка на вкладке «Синхронизация» для синков. Трей-
    # уведомления (tray.py) не изменены.

    @Slot(str)
    def _on_sync_started(self, module: str):
        """bridge.sync_started: показать прогресс — имя модуля + индикатор
        + примерная оценка ожидания."""
        text = "Синхронизация «%s»…" % _sync_module_label(module)
        est = SYNC_ESTIMATES.get(module)
        if est:
            text += " оценка %s" % est
        self._sync_progress_start(text)

    # --- Реестр длительных операций + глобальный индикатор (статус-бар) ---
    # Запрос пользователя 28.12.2026: прогресс виден там, где запущена
    # операция (статус-бар — с любой вкладки); строка вкладки «Синхронизация»
    # — детальный дубль для синков. Ключи: sync/quick/equip/mining/
    # route_refresh/db_rebuild. Параллельные операции — индикатор показывает
    # первую + счётчик «+N».

    def _ensure_activity_timer(self) -> QTimer:
        t = getattr(self, "_activity_timer", None)
        if t is None:
            t = QTimer(self)
            t.setObjectName("activity_timer")
            t.setInterval(1000)
            t.timeout.connect(self._activity_tick)
            self._activity_timer = t
        return t

    def _activity_start(self, key: str, text: str):
        """Зарегистрировать длительную операцию (повторный ключ не сбрасывает
        часы) и показать её в статус-баре."""
        act = self._activities
        if key not in act:
            act[key] = {"text": text, "t0": time.monotonic()}
            self._ensure_activity_timer().start()
        self._render_activity()

    def _activity_finish(self, key: str):
        self._activities.pop(key, None)
        if not self._activities:
            t = getattr(self, "_activity_timer", None)
            if t is not None:
                t.stop()
        self._render_activity()

    def _activity_tick(self):
        self._render_activity()
        if getattr(self, "_sync_t0", None) is not None:
            self._sync_elapsed_tick()

    def _render_activity(self):
        lbl = getattr(self, "_activity_label", None)
        if lbl is None:
            return
        act = getattr(self, "_activities", None) or {}
        if not act:
            lbl.setText("")
            lbl.setVisible(False)
            return
        _key, a = next(iter(act.items()))
        secs = max(0, int(time.monotonic() - a["t0"]))
        more = "" if len(act) == 1 else " +%d" % (len(act) - 1)
        lbl.setText("%s (%d с)%s" % (a["text"], secs, more))
        lbl.setVisible(True)

    def show_settings_warnings(self, warnings):
        """Вердикт 05 §7.4: UX-трек восстановления настроек из
        settings.json.bak — НЕ-модальная строка в statusBar (QMessageBox на
        старте ЗАПРЕЩЁН). Одна сводная строка снимается при первом
        взаимодействии с окном; warns дублируются в лог (строки логирования
        в main.py остаются как есть)."""
        warns = [str(w) for w in (warnings or []) if str(w).strip()]
        if not warns:
            return
        for w in warns:
            log.warning("settings: %s", w)
        # Сводная строка — только для случая восстановления из .bak: при
        # прочих warns (например «файл не найден») текст вводил бы в
        # заблуждение.
        if not any("резерв" in w for w in warns):
            return
        if not hasattr(self, "_settings_warnings_label"):
            lbl = QLabel("", self)
            lbl.setObjectName("settings_warnings_label")
            lbl.setTextFormat(Qt.TextFormat.PlainText)
            lbl.setStyleSheet(_muted_style())
            self.statusBar().addWidget(lbl)
            self._settings_warnings_label = lbl
        self._settings_warnings_label.setText(
            "Настройки восстановлены из резервной копии — всё работает как "
            "обычно")
        self._settings_warnings_label.setVisible(True)
        if not getattr(self, "_settings_warnings_filter", False):
            # Фильтр снимает строку при первом взаимодействии — логика в
            # СУЩЕСТВУЮЩИМ MainWindow.eventFilter (Enter/детали таблиц).
            self.installEventFilter(self)
            self._settings_warnings_filter = True

    def _sync_progress_start(self, text: str):
        """Показать полосу прогресса и строку статуса вкладки «Синхронизация»
        + глобальный индикатор в статус-баре."""
        self._sync_t0 = time.monotonic()
        self._sync_status_text = text
        self.sync_progress_bar.setVisible(True)
        self.sync_status_label.setText(text)
        self.sync_status_label.setVisible(True)
        self._activity_start("sync", text)

    def _sync_elapsed_tick(self):
        """Раз в секунду — дописывать прошедшее время к строке статуса."""
        base = getattr(self, "_sync_status_text", "")
        t0 = getattr(self, "_sync_t0", None)
        if t0 is None:
            self.sync_status_label.setText(base)
            return
        self.sync_status_label.setText(
            "%s (%d с)" % (base, int(time.monotonic() - t0)))

    def _sync_progress_finish(self, text: str):
        """Итоговый статус: индикатор скрыт, строка заморожена с общим
        временем. Строка вкладки остаётся до следующего синка."""
        t0 = getattr(self, "_sync_t0", None)
        self._sync_t0 = None
        self.sync_progress_bar.setVisible(False)
        if t0 is not None:
            text = "%s (%d с)" % (text, int(time.monotonic() - t0))
        self.sync_status_label.setText(text)
        self.sync_status_label.setVisible(True)
        self._activity_finish("sync")

    def _update_sync_region_age_line(self):
        """Строка возраста региона на вкладке «Синхронизация» (вынесена из
        _refresh_sync_tab по F-JT-9(б), волна 3): обновляется также при смене
        якорной системы на вкладке поиска, иначе строка отставала."""
        lbl = getattr(self, "economy_age_label", None)
        if lbl is None:
            return
        ra_anchor = (self.region_anchor_combo.currentText().strip()
                     or self._settings.player_system or "").strip()
        ra_rad = float(self.region_radius_spin.value())
        ra_only = self.region_only_anchor_chk.isChecked()
        try:
            reg_age = (sync_service.region_cache_age_hours(ra_anchor, ra_rad, ra_only)
                       if ra_anchor else None)
        except Exception:  # noqa: BLE001
            reg_age = None
        if reg_age is not None:
            if reg_age < sync_service.REGION_TTL_S / 3600.0:
                color = _role_colors("success")[0]
                note = "свежие (хранятся 6 ч)"
            else:
                color = _role_colors("warn")[0]
                note = ("старше 6 ч — нажмите синхронизацию региона "
                        "или «Обновить принудительно»")
            # F-JT-9(а) (волна 3): fmt_hours уже содержит «назад» — дубль убран
            lbl.setText(
                "Возраст данных экономики вашего региона «%s»: снимок обновлён %s — %s."
                % (ra_anchor, fmt_hours(reg_age), note))
            lbl.setStyleSheet("color: %s;" % color)
        elif ra_anchor and self._region_cache_corrupt(ra_anchor, ra_rad, ra_only):
            # F-JT-8 (06B волна 1): битый кэш — статус о повреждении,
            # НЕ «ещё не синхронизирован»
            lbl.setText(
                "Возраст данных экономики вашего региона «%s»: кэш региона "
                "повреждён — перезапустите синхронизацию." % ra_anchor)
            lbl.setStyleSheet("color: %s;" % AGE_COLORS["stale"])
        else:
            # Этап 08 (U4-6): развести слова — таблица синка показывает КЭШ
            # СИСТЕМ («готово» = системы загружены), а эта строка — ЦЕНЫ
            # РЕГИОНА (возраст кэша цен). Раньше обе строки одновременно
            # говорили «регион … готово» и «регион … ещё не синхронизирован».
            lbl.setText(
                "Возраст данных экономики вашего региона: цены региона «%s» ещё "
                "не загружались — нажмите «Экономика от текущей точки» (или "
                "«Синхронизировать регион»)." % (ra_anchor or "—"))
            lbl.setStyleSheet(_muted_style())

    def _refresh_sync_tab(self):
        try:
            state = sync_service.get_status()
        except Exception:  # noqa: BLE001
            state = {}
        rows = []
        for key in ("ed_commons_ships", "coriolis_modules", "fdevids_csv",
                    "spansh_economy", "system_coords", "edsm_region",
                    "fast_economy", "eddn_prices", "ed_db"):
            entry = state.get(key) or {}
            label = MODULE_LABELS.get(key, key)
            status = entry.get("status", "нет данных")
            last = entry.get("last_sync")
            age_h = None
            dt = _parse_iso(last)
            if dt is not None:
                age_h = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds()
                            / 3600.0)
            # U10/U13: «Детали» — человеческий список («49 кораблей»,
            # «96 модулей», «1 система»), без сырого ISO и «систем ok».
            detail_parts = []
            if key == "spansh_economy":
                if entry.get("data_date"):
                    detail_parts.append("данные от %s"
                                        % fmt_data_date(entry["data_date"]))
                if entry.get("systems_ok") is not None:
                    detail_parts.append(plural(entry["systems_ok"], "система",
                                               "системы", "систем"))
                failed = entry.get("systems_failed") or []
                if failed:
                    detail_parts.append(plural(len(failed), "система",
                                               "системы", "систем")
                                        + " с ошибкой")
            elif key == "ed_commons_ships" and entry.get("ships") is not None:
                detail_parts.append(plural(entry["ships"], "корабль",
                                           "корабля", "кораблей"))
            elif key == "coriolis_modules" and entry.get("modules") is not None:
                detail_parts.append(plural(entry["modules"], "модуль",
                                           "модуля", "модулей"))
            elif key == "fdevids_csv" and entry.get("rows") is not None:
                detail_parts.append(plural(entry["rows"], "запись", "записи",
                                           "записей"))
            elif key == "system_coords" and entry.get("systems_ok") is not None:
                detail_parts.append(plural(entry["systems_ok"], "система",
                                           "системы", "систем"))
            elif key == "edsm_region":
                # GA-1 2026-12-27: якорь/радиус последнего прогона fetch_region.
                # Этап 08 (U4-6): «кэш систем: N систем (радиус R)» — явное
                # слово «кэш систем», чтобы не противоречить строке возраста
                # ЦЕН региона ниже («цены ещё не загружались»).
                if entry.get("anchor"):
                    detail_parts.append("от «%s»" % entry["anchor"])
                if entry.get("systems_ok") is not None:
                    rad_s = (" (радиус %g ly)" % float(entry["radius_ly"])
                             if entry.get("radius_ly") is not None else "")
                    detail_parts.append(
                        "кэш систем: %s%s"
                        % (plural(entry["systems_ok"], "система", "системы",
                                  "систем"), rad_s))
                if entry.get("systems_fresh_skipped"):
                    detail_parts.append(
                        "пропущено свежих: %d" % entry["systems_fresh_skipped"])
            elif key == "fast_economy":
                # Быстрый режим экономики (этап 02, §1.5 п.3): якорь/радиус/
                # число станций последнего онлайн-прогона
                if entry.get("anchor"):
                    detail_parts.append("от «%s»" % entry["anchor"])
                if entry.get("within_ly") is not None:
                    detail_parts.append("радиус %g ly"
                                        % float(entry["within_ly"]))
                if entry.get("stations_ok") is not None:
                    detail_parts.append(plural(int(entry["stations_ok"]),
                                               "станция", "станции", "станций"))
                if not detail_parts:
                    # Вердикт 05 §4.1: при «нет данных/никогда» «Детали» не
                    # пустые — человеческое пояснение, чем строка заполняется.
                    detail_parts.append(FAST_ECONOMY_DETAIL_HINT)
            elif key == "eddn_prices":
                # N7: догрузка цен EDDN — сколько записей/станций дала
                # последняя догрузка; «пустой» исход честный (покрытие
                # архива неравномерное — это не ошибка)
                if entry.get("rows_appended") is not None:
                    detail_parts.append(
                        "добавлено %s"
                        % plural(int(entry["rows_appended"]),
                                 "запись цен", "записи цен", "записей цен"))
                if entry.get("stations_ok") is not None:
                    detail_parts.append(
                        "станций с данными: %s"
                        % plural(int(entry["stations_ok"]),
                                 "станция", "станции", "станций"))
                if entry.get("status") == "empty":
                    detail_parts.append(
                        "свежих сообщений EDDN по выбранным станциям нет — "
                        "покрытие архива неравномерное")
            elif key == "ed_db" and entry.get("rows"):
                detail_parts.append(plural(len(entry["rows"]), "таблица",
                                           "таблицы", "таблиц"))
            # Причина ошибки — в «Детали» (инцидент 28.12.2026: статус
            # «ошибка» без объяснения — причина была только в логах).
            # Полный текст — в logs/sync.log.
            err_full = ""
            if status == "error" and entry.get("error"):
                detail_parts.insert(0, str(entry["error"])[:300])
                err_full = str(entry["error"])
            rows.append((key, label, status,
                         fmt_hours(age_h) if last else "никогда",
                         "; ".join(detail_parts), err_full))
        self._update_disclaimer()
        self.sync_table.setRowCount(len(rows))
        for r, (key, label, status, age_txt, detail, err_full) in enumerate(rows):
            # U10: статусы — «готово / частично / ошибка» (внутренние
            # ok/partial/error остаются в кодах и логах)
            for col, text in enumerate((label, sync_status_label(status),
                                        age_txt, detail)):
                item = QTableWidgetItem(text)
                # D1/U13: тултип на обрезанные значения; U16: источник
                # модуля — в тултипе имени (имя без внутреннего жаргона).
                # N-11 (вердикт 08 §7.2): (а) тултип «Детали» получает
                # ПОЛНЫЙ текст ошибки (обрезка [:300] остаётся только в
                # ячейке) + хвост про диагностику; (б) тултип колонки
                # «Статус» (col-1) убран — мёртвый дубль слова статуса;
                # col-2 «Последняя синхронизация» НЕ трогается.
                if col == 0:
                    set_item_tooltip(
                        item, "Источник: %s" % MODULE_SOURCES.get(key, key))
                elif col == 3:
                    if err_full:
                        set_item_tooltip(
                            item,
                            "%s\nПолный текст — в «Собрать диагностику…»."
                            % err_full)
                    else:
                        set_item_tooltip(item, text)
                if col == 1:
                    item.setForeground(QColor(_sync_status_color(status)))
                if col == 2:
                    # A2 (волна 3): тултип возраста по источнику модуля
                    age_tip = {"edsm_region": AGE_TIP_REGION,
                               "fast_economy": AGE_TIP_FAST}.get(
                        key, AGE_TIP_DOWNLOAD)
                    set_item_tooltip(
                        item, "%s\n%s" % (age_tip, AGE_THRESHOLD_NOTE))
                self.sync_table.setItem(r, col, item)
        # D5: высота таблицы — по содержимому (строки статусов без пустоты)
        row_h = max(self.sync_table.verticalHeader().defaultSectionSize(),
                    self.sync_table.fontMetrics().height() + 8)
        hdr_h = self.sync_table.horizontalHeader().sizeHint().height() or row_h
        self.sync_table.setFixedHeight(hdr_h + row_h * len(rows) + 4)
        # Верхний лейбл — возраст ВАШЕГО региона от текущей точки (его и обновляет
        # кнопка «Экономика от текущей точки»). Раньше здесь показывался возраст
        # канон-снимка Spansh Sol (8+ ч), и после синка региона казалось, что ничего
        # не обновилось. Канон вынесен в отдельную серую строку ниже.
        # F-JT-9(б) (волна 3): строка вынесена в метод — обновляется и при
        # смене якорной системы на вкладке поиска.
        self._update_sync_region_age_line()
        # §1.5 п.3: строка fast_economy — «Недавно обновлённые рынки (быстрый
        # режим): N станций, последняя проверка X мин назад»
        if hasattr(self, "fast_economy_label"):
            fe = None
            try:
                fe = quick_check.fast_economy_state()
            except Exception:  # noqa: BLE001 — состояние не критично
                fe = None
            if fe:
                fe_dt = _parse_iso(str(fe.get("ts") or fe.get("last_sync") or ""))
                stations_n = int(fe.get("stations_ok") or 0)
                if fe_dt is not None:
                    age_min = max(0.0, (datetime.now(timezone.utc)
                                        - fe_dt).total_seconds() / 60.0)
                    age_txt = ("%d мин назад" % int(age_min)
                               if age_min < 90 else fmt_hours(age_min / 60.0))
                else:
                    age_txt = "время неизвестно"
                self.fast_economy_label.setText(
                    "Недавно обновлённые рынки (быстрый режим): %s от «%s», "
                    "последняя проверка %s."
                    % (plural(stations_n, "станция", "станции", "станций"),
                       fe.get("anchor") or "—", age_txt))
            else:
                # Вердикт 05 §4.1: дословное имя режима вместо сокращения.
                self.fast_economy_label.setText(
                    "Недавно обновлённые рынки (быстрый режим): ещё не "
                    "использовались — строка появится после первого поиска в "
                    "режиме «%s»." % FAST_MODE_FULL_NAME)
        # Нижняя серая строка — отдельно канон-снимок Spansh Sol (для отчёта/общего фона)
        try:
            age_h = sync_service.economy_age_hours(state)
        except Exception:  # noqa: BLE001
            age_h = None
        if age_h is not None:
            # F-JT-9(а) (волна 3): fmt_hours уже содержит «назад» — дубль убран
            self.canon_economy_age_label.setText(
                "Отдельно базовый снимок Spansh (Sol и список systems.json): цены внутри снимка от %s "
                "(%s) — это НЕ ваш региональный кэш; его обновляют «Синхронизировать всё» и фоновый "
                "синк канон-экономики, а синк региона на него не влияет."
                % (state.get("spansh_economy", {}).get("data_date", "—"),
                   fmt_hours(max(0.0, age_h))))
        else:
            self.canon_economy_age_label.setText(
                "Базовый снимок Spansh (Sol): даты цен в данных нет (на поиск региона не влияет).")
        self._update_bg_status()
        self._update_age_banner()

    def _update_bg_status(self):
        """Статус фонового потока экономики (BackgroundEconomySync.due())."""
        if self._bridge is None or not hasattr(self._bridge, "background_info"):
            self.bg_status_label.setText("")
            return
        try:
            info = self._bridge.background_info()
        except Exception as exc:  # noqa: BLE001
            self.bg_status_label.setText("Фоновая синхронизация: ошибка "
                                         "проверки (%s)." % exc)
            return
        # UX-29 N4 (UX-2 С5/Р-5.1): в offline-режиме фоновый таймер
        # заблокирован гейтом main.py ВСЕГДА — «следующая через <12 ч»
        # было бы нечестной обещацией. Говорим правду о приостановке.
        if self._economy_mode() == "offline":
            self.bg_status_label.setText(
                "Фоновая синхронизация экономики приостановлена: режим "
                "«%s» (интернет не используется)."
                % self._economy_mode_title())
            return
        # D6/U4: без ссылок на внутренние документы; пользовательская суть
        due_txt = "требуется: скоро начнётся (интервал ~12 ч)" if info["due"] \
            else "не требуется: следующая через <12 ч"
        running = " — синхронизация выполняется сейчас" \
            if info.get("running") else ""
        self.bg_status_label.setText(
            "Фоновая синхронизация экономики %s%s." % (due_txt, running))

    def _update_age_banner(self):
        """Глобальный баннер возраста канон-экономики (спека §6.4):
        статус-бар — маркер >6 ч («экономика обновлялась N ч назад»);
        >24 ч — явное предупреждение (баннер на вкладке поиска) + кнопка
        [Синхронизировать экономику] через существующий мост (_start_sync).
        Немодально — запуск поиска не блокируется."""
        try:
            age_h = sync_service.economy_age_hours()
        except Exception:  # noqa: BLE001
            age_h = None
        level = economy_age_level(age_h)
        if level in (None, "fresh"):
            self._age_banner.setText("")
            self._econ_warn_bar.setVisible(False)
            return
        word = "возможно устарело" if level == "marker" else "устарело"
        # Вердикт 05 §3.1 П2: явный источник — время снимка цен Spansh
        # (fmt_data_date), уровень и пороги economy_age_level НЕ меняются.
        try:
            _state = sync_service.get_status()
        except Exception:  # noqa: BLE001 — баннер не должен падать
            _state = {}
        _data_date = (_state.get("spansh_economy") or {}).get("data_date")
        self._age_banner.setText(
            "Экономика: %s — снимок цен от %s (%s)"
            % (word, fmt_data_date(_data_date) if _data_date else "—",
               fmt_hours(age_h)))
        bold = "; font-weight: bold" if level == "warning" else ""
        # Уровни economy_age_level — fresh/marker/warning, а ключи палитры
        # AGE_COLORS — fresh/aged/stale/unknown: прежде обращение AGE_COLORS[level]
        # давало KeyError 'marker'/'warning' на возрасте базы >6 ч (падение окна).
        palette_key = {"marker": "aged", "warning": "stale"}.get(level, level)
        self._age_banner.setStyleSheet("color: %s%s" % (
            AGE_COLORS.get(palette_key, AGE_COLORS["unknown"]), bold))
        if level == "warning":
            # N-4 (вердикт 08 §7.2): дословно; возраст в часах — только в
            # глобальном баннере статус-бара, привязка «в строке состояния
            # внизу» обязательна (r2-B).
            self._econ_warn_label.setText(
                "Экономика устарела (>24 ч): расчёт прибыли по старым "
                "ценам. Возраст снимка — в строке состояния внизу.")
            self._econ_warn_bar.setVisible(True)
        else:
            self._econ_warn_bar.setVisible(False)

    @Slot()
    def _bg_tick(self):
        """QTimer ~раз в минуту: только обновление статуса фонового потока.
        Решение о запуске принимает main.py (QTimer -> SyncBridge.
        check_background), чтобы учёт состояний BackgroundEconomySync жил в
        месте (контракт 06a §1.3: планировщик — sync_service, потоки — UI)."""
        self._update_bg_status()
        self._update_age_banner()
        # Индикация авто-синка региона (вердикт 03 §3.5): тот же минутный
        # такт; только setText — работает при свёрнутом окне.
        self._update_region_auto_sync_label()
        # Доступность импорта переноса профиля (вердикт 03 §6.3): тот же
        # минутный такт; busy-проверка — только чтение состояний окна.
        self._update_profile_import_enabled()

    # -------------------------------------------------------------- settings

    def _build_settings_tab(self):
        # Внутренняя прокрутка внутри самого settings_tab: QTabWidget в Qt берёт
        # минимальную высоту по ВСЕМ вкладкам — из-за длинной формы настроек (744 px)
        # окно не могло сжаться ниже ~796 px. Внешний page и ссылка settings_tab
        # остаются прежними (все тесты/переключатели работают без изменений), а при
        # нехватке высоты окна настройки прокручиваются внутри.
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        inner = QWidget()
        root = QVBoxLayout(inner)
        root.setSpacing(GROUP_SPACING)  # Этап 08 (U5-8)
        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        # D13: поля сгруппированы секциями с подзаголовками
        grp_player = QGroupBox("Игрок")
        form_player = QFormLayout(grp_player)
        self.set_system_edit = QLineEdit()
        self.set_system_edit.textEdited.connect(
            lambda _t: self._refresh_station_combo(None))
        # U5: станция игрока — дропдаун станций синхронизированной системы
        # (раньше — ручной ввод внутреннего ID, которого у игрока нет)
        self.set_station_combo = QComboBox()
        self.set_station_hint = QLabel("")
        self.set_station_hint.setWordWrap(True)
        self.set_station_hint.setStyleSheet(_muted_style())
        form_player.addRow("Система игрока", self.set_system_edit)
        form_player.addRow("Станция игрока", self.set_station_combo)
        form_player.addRow(self.set_station_hint)
        self.journal_auto_chk = QCheckBox(
            "Следить за положением из журнала игры (каждые 15 с)")
        self.journal_auto_chk.setChecked(
            bool(getattr(self._settings, "journal_auto_follow", True)))
        self.journal_auto_chk.setToolTip(
            "Автоматически читает Journal.*.log из папки Saved Games\\Frontier "
            "Developments\\Elite Dangerous (только чтение файла, без сети). "
            "При прыжке/посадке в игре обновляет «Систему игрока» и якорь "
            "«От текущей точки». По умолчанию выключено.")
        self.journal_auto_chk.toggled.connect(self._toggle_journal_auto)
        self.journal_refresh_btn = QPushButton("Определить позицию из игры сейчас")
        self.journal_refresh_btn.setToolTip(
            "Прочитать последние события журнала игры и подставить систему и "
            "станцию, в которых вы находитесь сейчас")
        self.journal_refresh_btn.clicked.connect(
            lambda: self._read_and_apply_journal(manual=True, save=True))
        self.journal_status_label = QLabel("")
        self.journal_status_label.setWordWrap(True)
        self.journal_status_label.setStyleSheet(_muted_style())
        form_player.addRow(self.journal_auto_chk)
        jr_row = QHBoxLayout()
        jr_row.addWidget(self.journal_refresh_btn)
        # Пункт 15 (волна 4): «Карточка корабля» — свой реальный корабль в одном месте
        self.set_ship_card_btn = QPushButton("Карточка корабля")
        self.set_ship_card_btn.setToolTip(
            "Диалог «Карточка корабля»: масса без/с грузом, дальность прыжка "
            "без груза/с грузом, трюм, живучесть [ОЦЕНКА] + список "
            "установленных модулей (RU+EN) из Loadout журнала игры. "
            "Только чтение журнала и локального каталога — без сети.")
        self.set_ship_card_btn.clicked.connect(self._show_ship_card)
        jr_row.addWidget(self.set_ship_card_btn)
        jr_row.addStretch()
        form_player.addRow(jr_row)
        form_player.addRow(self.journal_status_label)
        root.addWidget(grp_player)

        grp_ship = QGroupBox("Корабль и капитал")
        form_ship = QFormLayout(grp_ship)
        self.set_ship_combo = QComboBox()
        self.set_ship_combo.setEditable(True)
        # F7 (пакет фич 2026-12-29): «ed.db» -> пользовательский язык; длина
        # ≤85 симв. сохранена (короткий тултип остаётся одной строкой).
        self.set_ship_combo.setToolTip(
            "Выберите корабль из списка (локальный каталог кораблей) или "
            "введите название вручную")
        self.set_capital_edit = QLineEdit()
        self.set_capital_edit.setValidator(QIntValidator(0, 2_000_000_000))  # CR-16/и
        self.set_cargo_spin = QSpinBox()
        self.set_cargo_spin.setRange(0, 20000)
        self.set_cargo_spin.setSpecialValueText("максимальный трюм корабля")
        self.set_cargo_spin.setSuffix(" т")
        self.set_ship_combo.currentTextChanged.connect(self._update_cargo_base_tooltip)
        self.set_cargo_spin.setToolTip(
            "Размер трюма с учётом установленных грузовых модулей. «максимальный "
            "трюм корабля» (0) — брать МАКСИМАЛЬНЫЙ cargo_max_t выбранного корабля "
            "из локального каталога (вместимость СО ВСЕМИ грузовыми стойками, "
            "не «базовый» размер). Заданное число подтягивается на вкладках "
            "«Поиск контрактов» "
            "и «Добыча» (где его тоже можно скорректировать), и все расчёты "
            "прибыли, объёма закупки и CR/ч опираются на него.")
        self._update_cargo_base_tooltip(self.set_ship_combo.currentText())
        form_ship.addRow("Корабль", self.set_ship_combo)
        form_ship.addRow("Капитал, CR", self.set_capital_edit)
        form_ship.addRow("Трюм с модулями", self.set_cargo_spin)
        root.addWidget(grp_ship)

        # Быстрые режимы экономики (этап 02, вердикт §1.1): названия пунктов
        # и тултипы — ДОСЛОВНО из таблицы вердикта
        grp_economy = QGroupBox("Поиск маршрутов (режим экономики)")
        form_economy = QFormLayout(grp_economy)
        self.set_economy_combo = QComboBox()
        # N-13 (вердикт 08 §7.2): хвост «Подробнее» у сложного контрола
        # (БЕЗ номеров тем — хрупко).
        self.set_economy_combo.setToolTip(
            "Режим экономики поиска «От текущей точки». Смена режима НЕ "
            "сбрасывает корабль, трюм, капитал и позицию игрока. "
            "Подробнее — вкладка «Помощь».")
        self.set_economy_combo.addItem(
            "Быстрый: поиск + онлайн-обновление лучших предложений",
            "hybrid")
        self.set_economy_combo.addItem(
            "Только сохранённые данные (без сети)", "offline")
        self.set_economy_combo.addItem(
            "Сначала полная синхронизация региона (долго, но самые полные "
            "данные)", "sync_first")
        self._economy_tips = (
            "Поиск отвечает сразу по сохранённым данным, затем за ~10–40 "
            "секунд проверяет свежие цены в лучших станциях (сервисы Spansh) "
            "и обновляет их в базе. Если сети нет или серверы не ответили — "
            "будут показаны сохранённые данные с пометкой возраста. Полная "
            "синхронизация региона не требуется.",
            "Поиск работает только по уже синхронизированным данным — "
            "интернет не используется вовсе. Возраст данных показывается в "
            "результатах и на вкладке «Синхронизация». Чтобы обновить цены, "
            "нажмите «Синхронизировать регион» на вкладке «Синхронизация».",
            "Текущее поведение: перед поиском приложение загружает цены "
            "ВСЕХ систем в радиусе. При радиусе 30 световых лет это "
            "занимает примерно 15–25 минут; данные сохраняются в базу на "
            "6 часов.",
        )
        # PySide6 6.12 не экспортирует QComboBox::setItemToolTip (Qt 6.8+ C++)
        # — тултип комбо показывает описание ТЕКУЩЕГО пункта (тексты дословно
        # из вердикта §1.1), обновляется при смене пункта
        self.set_economy_combo.currentIndexChanged.connect(
            self._on_economy_mode_changed)
        self.set_economy_combo.currentIndexChanged.connect(
            self._update_economy_combo_tooltip)
        self._update_economy_combo_tooltip()
        # Этап 08 (U4-4, арбитраж 10): «Режим поиска» в настройках означал
        # ДРУГОЕ, чем на вкладке поиска (v1/v2) — единый термин «режим
        # экономики» (заголовок группы :5997 и проза по всему приложению).
        # Сверено с вердиктом этапа 02 (01-economy-modes-consensus, строка
        # таблицы economy_mode): там термин «Режим экономики поиска» —
        # переименование не противоречит дословности.
        form_economy.addRow("Режим экономики", self.set_economy_combo)
        self.set_quick_count_spin = QSpinBox()
        self.set_quick_count_spin.setRange(3, 10)
        # Этап 08 (T14/U3-14): порядок слов и падеж (было «быстро режима…
        # во временной бюджет»)
        self.set_quick_count_spin.setToolTip(
            "Сколько станций в быстром режиме дополнительно проверяет онлайн "
            "на свежие цены (3–10). Если проверка не укладывается в бюджет "
            "времени, берётся минимальное число станций и в результатах "
            "честно помечается «проверено N из K систем».")
        form_economy.addRow("Станций онлайн-проверки", self.set_quick_count_spin)
        self.set_quick_ttl_combo = QComboBox()
        for _m in (15, 30, 60):
            self.set_quick_ttl_combo.addItem("%d мин" % _m, _m)
        self.set_quick_ttl_combo.setToolTip(
            "Через сколько минут можно проверять станцию онлайн заново "
            "(15/30/60). Повторные поиски раньше этого времени работают по "
            "сохранённым данным без сети.")
        form_economy.addRow("Повторная онлайн-проверка не раньше",
                            self.set_quick_ttl_combo)
        # Авто-синхронизация региона (вердикт 03 §3.5): ЕДИНСТВенный контрол
        # интервала; тик — SyncBridge.check_background, запуск — окно
        # (_auto_sync_region). Дефолт «Выключено» (0).
        self.set_region_auto_sync_combo = QComboBox()
        self.set_region_auto_sync_combo.addItem("Выключено", 0)
        for _h in (2, 4, 6, 12):
            self.set_region_auto_sync_combo.addItem("Каждые %d ч" % _h, _h)
        # N-13 (вердикт 08 §7.2): хвост «Подробнее» у сложного контрола.
        self.set_region_auto_sync_combo.setToolTip(
            "Программа сама будет обновлять данные региона каждые N часов — "
            "вокруг системы-якоря и с радиусом из блока «От текущей точки». "
            "Если кэш новее срока его жизни (6 ч), синк пропускается. В "
            "режиме «Только сохранённые данные» авто-синк не выполняется. "
            "Компьютерная задача планировщика Windows не используется — "
            "работает, пока программа запущена (в том числе свёрнутой в "
            "трей). Подробнее — вкладка «Помощь».")
        self.set_region_auto_sync_combo.currentIndexChanged.connect(
            self._on_region_auto_sync_changed)
        form_economy.addRow("Авто-синхронизация региона",
                            self.set_region_auto_sync_combo)
        # UXP-3 (вердикт 08 §4): модель сохранения интервала — сразу.
        self._autosync_saves_note = QLabel(
            "Интервал сохраняется сразу при выборе; поля группы выше — "
            "кнопкой «Сохранить».")
        self._autosync_saves_note.setWordWrap(True)
        self._autosync_saves_note.setStyleSheet(_muted_style())
        form_economy.addRow(self._autosync_saves_note)
        # EXEC-P3 (major batch 2026-12-29): догрузка цен EDDN по расписанию —
        # после каждой успешной синки региона (триггер в
        # _on_region_sync_finished). Дефолт ВЫКЛ; сохранение НЕМЕДЛЕННОЕ
        # (образец _on_region_auto_sync_changed).
        self.set_eddn_auto_sync_chk = QCheckBox(
            "Догружать цены EDDN по расписанию")
        self.set_eddn_auto_sync_chk.setToolTip(
            "После каждой успешной синхронизации региона догружаются в "
            "историю цен свежие сообщения EDDN из стороннего "
            "community-архива (edgalaxydata.space) — до 25 станций за "
            "прогон. Срабатывает после любой успешной синки региона: по "
            "расписанию или после ручной. В режиме «Только сохранённые "
            "данные» не выполняется. Покрытие неравномерное: если свежих "
            "сообщений нет — это НЕ ошибка. Основную синку региона EDDN не "
            "заменяет.")
        self.set_eddn_auto_sync_chk.toggled.connect(
            self._on_eddn_auto_changed)
        form_economy.addRow(self.set_eddn_auto_sync_chk)
        self.region_auto_sync_next_label = QLabel("")
        self.region_auto_sync_next_label.setWordWrap(True)
        self.region_auto_sync_next_label.setStyleSheet(_muted_style())
        self.region_auto_sync_next_label.setToolTip(
            "Когда программа сможет обновить регион автоматически (интервал "
            "отсчитывается от даты сборки кэша текущего якоря). Обновляется "
            "каждую минуту вместе с фоновой индикацией.")
        form_economy.addRow(self.region_auto_sync_next_label)
        self.player_market_label = QLabel("")
        self.player_market_label.setWordWrap(True)
        self.player_market_label.setStyleSheet(_muted_style())
        self.player_market_label.setToolTip(
            "MarketID станции игрока из журнала игры (Journal.*.log, поле "
            "MarketID) — вокруг неё быстрый режим проверяет свежие цены "
            "онлайн. ОТДЕЛЬНО от «Станция игрока» (другой домен id; тихая "
            "подмена запрещена). Не задан — онлайн-проверка честно сообщит "
            "об этом и покажет сохранённые данные.")
        pm_row = QHBoxLayout()
        self.player_market_btn = QPushButton("Прочитать из журнала игры")
        self.player_market_btn.setToolTip(
            "Прочитать MarketID текущей станции из последнего журнала игры "
            "(нужно быть пришвартованным в игре). Сохраняет в настройки.")
        self.player_market_btn.clicked.connect(self._read_player_market_id)
        pm_row.addWidget(self.player_market_btn)
        pm_row.addStretch()
        form_economy.addRow("MarketID станции игрока",
                            self.player_market_label)
        form_economy.addRow(pm_row)
        root.addWidget(grp_economy)

        grp_time = QGroupBox("Временные модели [ОЦЕНКА]")
        form_time = QFormLayout(grp_time)
        # U10: подписи человеческие, без внутренних имён t_intra/t_dock
        self.set_t_intra = QDoubleSpinBox()
        self.set_t_intra.setRange(0.0, 600.0)
        self.set_t_intra.setSingleStep(0.5)
        self.set_t_intra.setSuffix(" мин")
        self.set_t_dock = QDoubleSpinBox()
        self.set_t_dock.setRange(0.0, 600.0)
        self.set_t_dock.setSingleStep(0.5)
        self.set_t_dock.setSuffix(" мин")
        form_time.addRow("Время на перелёт между станциями [оценка]",
                         self.set_t_intra)
        form_time.addRow("Время на посадку и торговлю [оценка]",
                         self.set_t_dock)
        self.set_t_jump = QDoubleSpinBox()
        self.set_t_jump.setRange(0.0, 300.0)
        self.set_t_jump.setSingleStep(0.5)
        self.set_t_jump.setSuffix(" мин")
        self.set_t_jump.setToolTip("Время одного межсистемного прыжка с последующим "
                                   "подлётом до станции [оценка] — используется для "
                                   "расчёта времени перелёта между системами и CR/ч.")
        form_time.addRow("Время прыжка с суперкрузом [оценка]", self.set_t_jump)
        self.set_jump_reserve = QDoubleSpinBox()
        self.set_jump_reserve.setRange(0.0, 50.0)
        self.set_jump_reserve.setSingleStep(1.0)
        self.set_jump_reserve.setSuffix(" %")
        self.set_jump_reserve.setToolTip(
            "Запас дальности прыжка под полный груз, %. Дальность MaxJumpRange из "
            "файла игры — максимум карточки; с гружёным трюмом реальный прыжок короче. "
            "При расчётах числа прыжков берётся дальность = jump_range × (1 − запас/100). "
            "0 % — без поправки.")
        form_time.addRow("Запас дальности прыжка под груз", self.set_jump_reserve)
        self.calib_time_btn = QPushButton("Мои фактические времена из журнала")
        self.calib_time_btn.setToolTip(
            "Анализирует события текущего файла журнала игры (без сети) и считает "
            "МЕДИАНЫ реальных интервалов: пребывание на станции (Docked→Undocked), "
            "перелёт между станциями без прыжков (Undocked→Docked), подлёт после "
            "прыжка (FSDJump→Docked). Отсекает длинные простои (>25–30 мин). Параметр "
            "меняется только если найдено ≥3 замеров; значения сразу подставляются "
            "и сохраняются с пересчётом поиска.")
        self.calib_time_btn.clicked.connect(self._calibrate_times_from_journal)
        ct_row = QHBoxLayout()
        ct_row.addWidget(self.calib_time_btn)
        ct_row.addStretch()
        form_time.addRow(ct_row)
        self.session_profit_btn = QPushButton("Фактический заработок этой сессии")
        self.session_profit_btn.setToolTip(
            "Считает реальный финансовый результат текущей игровой сессии по "
            "новейшему журналу (события MarketSell: цена продажи минус реальная "
            "средняя цена вашей закупки AvgPricePaid; и награды MissionCompleted), "
            "реальный CR/ч за сессию и сравнивает его с прогнозом последних "
            "результатов в окне. Только чтение файла — настройки не меняет.")
        self.session_profit_btn.clicked.connect(self._show_session_profit)
        sp_row = QHBoxLayout()
        sp_row.addWidget(self.session_profit_btn)
        # Пункт 10 (волна 6): «История рейсов из журнала» (game_session.list_trip_history)
        self.trip_history_btn = QPushButton("История рейсов из журнала")
        self.trip_history_btn.setToolTip(
            "История рейсов по ВСЕМ файлам Journal.*.log каталога журнала игры "
            "(те же пути, что и у соседних кнопок): сессия = один файл; строки — "
            "по товару (дата, система/станция, объём, выручка, прибыль по "
            "AvgPricePaid, CR/ч [ОЦЕНКА] — модель времени). Обрезанные/старые/"
            "битые журналы — честные пометки, без падения. Только разбор уже "
            "читаемых событий рынка — без сети, новое хранилище не растёт.")
        self.trip_history_btn.clicked.connect(self._trip_history_clicked)
        sp_row.addWidget(self.trip_history_btn)
        sp_row.addStretch()
        form_time.addRow(sp_row)
        # N-3 (вердикт 08 §7.2): метка «Временные параметры…» перенесена в
        # layout группы «Временные модели [ОЦЕНКА]» (после её кнопок) —
        # осиротевшая метка внизу вкладки относилась именно к этой группе.
        note = QLabel("Временные параметры — оценки; изменение пересчитывает "
                      "CR/час.")
        note.setWordWrap(True)
        note.setStyleSheet(_muted_style())
        form_time.addRow(note)
        root.addWidget(grp_time)

        grp_notify = QGroupBox("Уведомления")
        form_notify = QFormLayout(grp_notify)
        self.set_notify = QLineEdit()
        self.set_notify.setPlaceholderText("пусто = уведомления выключены")
        form_notify.addRow("Порог уведомления, CR/час", self.set_notify)
        root.addWidget(grp_notify)

        grp_forbidden = QGroupBox("Запрещённые товары")
        form_forbidden = QFormLayout(grp_forbidden)
        # M3-пробел: запрещённые товары есть в TradeConfig.forbidden_symbols и
        # settings.json, но UI-контрола не было — добавляем (данные не парсятся).
        self.set_forbidden_edit = QLineEdit()
        self.set_forbidden_edit.setPlaceholderText(
            "символы через запятую, напр. Silver, Gold")
        form_forbidden.addRow(self.set_forbidden_edit)
        root.addWidget(grp_forbidden)

        # Запрос пользователя 2026-12-28: поведение окна при закрытии и
        # автозапуск с Windows (по умолчанию автозапуск ВЫКЛЮЧЕН).
        grp_app = QGroupBox("Программа")
        form_app = QVBoxLayout(grp_app)
        self.set_close_to_tray_chk = QCheckBox(
            "Сворачивать в трей при закрытии (вместо выхода)")
        self.set_close_to_tray_chk.setChecked(
            bool(getattr(self._settings, "close_to_tray", True)))
        self.set_close_to_tray_chk.setToolTip(
            "Крестик закрывает не приложение, а сворачивает помощника в "
            "системный трей: двойной клик по значку или «Поиск контрактов» "
            "в его меню вернут окно. Выход — «Выход» в меню трея. Действует, "
            "только если системный трей доступен (иначе окно закрывается "
            "как обычно).")
        self.set_close_to_tray_chk.toggled.connect(self._toggle_close_to_tray)
        form_app.addWidget(self.set_close_to_tray_chk)
        self.set_autostart_chk = QCheckBox(
            "Запускать приложение вместе с Windows")
        self.set_autostart_chk.setChecked(
            bool(getattr(self._settings, "autostart_with_windows", False)))
        # UXP-4 (вердикт 08 §4): путь реестра (токен 275 px) снят.
        self.set_autostart_chk.setToolTip(
            "Добавляет запуск помощника в автозагрузку Windows. "
            "По умолчанию выключено.")
        if not autostart.is_available():
            self.set_autostart_chk.setEnabled(False)
            self.set_autostart_chk.setToolTip(
                "Автозапуск вместе с Windows доступен только в Windows.")
        self.set_autostart_chk.toggled.connect(self._toggle_autostart)
        form_app.addWidget(self.set_autostart_chk)
        # UXP-3 (вердикт 08 §4): группа «Программа» сохраняется СРАЗУ.
        self._program_saves_note = QLabel(
            "Переключатели этой группы сохраняются СРАЗУ при щелчке — "
            "кнопка «Сохранить» не нужна.")
        self._program_saves_note.setWordWrap(True)
        self._program_saves_note.setStyleSheet(_muted_style())
        form_app.addWidget(self._program_saves_note)
        root.addWidget(grp_app)

        # Оверлей поверх игры (вердикт 06 §15.3): группа СРАЗУ после
        # «Программы» и перед «Переносом настроек и кэша». Вкладка внутри
        # QScrollArea (setWidgetResizable) — минимальная высота окна не
        # раздувается. Образец чекбокса — set_close_to_tray_chk выше.
        grp_overlay = QGroupBox("Оверлей поверх игры")
        form_overlay = QVBoxLayout(grp_overlay)
        self.set_overlay_enabled_chk = QCheckBox(
            "Показывать оверлей поверх игры")
        self.set_overlay_enabled_chk.setChecked(
            bool(getattr(self._settings, "overlay_enabled", False)))
        # N-13 (вердикт 08 §7.2): хвост «Подробнее» у сложного контрола.
        # F7 (пакет фич 2026-12-29, ревью 09 R9-3/N-1): строка 85 симв. давала
        # ~541 px (ориентир ≤540) — явные переносы ≤78 симв.; хвост на месте.
        self.set_overlay_enabled_chk.setToolTip(
            "Оверлей отображается поверх оконных режимов игры (Windowed — "
            "«оконный»,\n"
            "Borderless — «оконный режим без рамок»).\n"
            "Если игра запущена в полноэкранном монопольном режиме "
            "(Fullscreen),\nокно оверлея может не отображаться поверх игры. "
            "Для гарантированной\nвидимости переключите режим отображения "
            "игры на Borderless или\nWindowed: в Elite Dangerous это "
            "Options → Graphics → Display.\n"
            "Подробнее — вкладка «Помощь».")
        self.set_overlay_enabled_chk.toggled.connect(
            self._toggle_overlay_enabled)
        form_overlay.addWidget(self.set_overlay_enabled_chk)
        self.set_overlay_click_through_chk = QCheckBox(
            "Пропускать клики мыши сквозь оверлей")
        self.set_overlay_click_through_chk.setChecked(
            bool(getattr(self._settings, "overlay_click_through", False)))
        self.set_overlay_click_through_chk.setToolTip(
            "При включении мышь проходит сквозь окно: двигать и закрывать "
            "оверлей мышью нельзя — вернуть можно пунктом в меню значка в "
            "трее или снятием галочки здесь")
        # Disabled, пока оверлей выключен (вердикт 06 §5/§12.1).
        self.set_overlay_click_through_chk.setEnabled(
            bool(getattr(self._settings, "overlay_enabled", False)))
        self.set_overlay_click_through_chk.toggled.connect(
            self._toggle_overlay_click_through)
        form_overlay.addWidget(self.set_overlay_click_through_chk)
        # Переключатели блоков данных B0–B7 (вердикт 06 §7; дефолты cargo/age —
        # ВЫКЛ, binding ГЧ 1).
        self.set_overlay_show_route_chk = QCheckBox(
            "Показывать на оверлее маршрут и план")
        self.set_overlay_show_route_chk.setChecked(
            bool(getattr(self._settings, "overlay_show_route", True)))
        self.set_overlay_show_route_chk.setToolTip(
            "Заголовок, текущий шаг, товар и станции покупки/продажи, плановая "
            "маржа или фактический прогресс маршрута.")
        self.set_overlay_show_route_chk.toggled.connect(
            self._overlay_block_toggled)
        form_overlay.addWidget(self.set_overlay_show_route_chk)
        self.set_overlay_show_status_chk = QCheckBox(
            "Показывать на оверлее статус игры и позицию")
        self.set_overlay_show_status_chk.setChecked(
            bool(getattr(self._settings, "overlay_show_status", True)))
        self.set_overlay_show_status_chk.setToolTip(
            "Баланс и топливо из Status.json (со снимком времени) и позиция "
            "из журнала игры с возрастом последнего события.")
        self.set_overlay_show_status_chk.toggled.connect(
            self._overlay_block_toggled)
        form_overlay.addWidget(self.set_overlay_show_status_chk)
        self.set_overlay_show_cargo_chk = QCheckBox(
            "Показывать на оверлее трюм")
        self.set_overlay_show_cargo_chk.setChecked(
            bool(getattr(self._settings, "overlay_show_cargo", False)))
        self.set_overlay_show_cargo_chk.setToolTip(
            "Строка «Трюм: занято X из Y т». По умолчанию выключено: данные "
            "Cargo.json у игры бывают отсутствовать.")
        self.set_overlay_show_cargo_chk.toggled.connect(
            self._overlay_block_toggled)
        form_overlay.addWidget(self.set_overlay_show_cargo_chk)
        self.set_overlay_show_age_chk = QCheckBox(
            "Показывать на оверлее возраст цен")
        self.set_overlay_show_age_chk.setChecked(
            bool(getattr(self._settings, "overlay_show_age", False)))
        self.set_overlay_show_age_chk.setToolTip(
            "Отдельная строка «Цены: свежие / возможно устарело / устарели "
            "— снимок цен от …». По умолчанию выключено: возраст цен уже "
            "показан внутри строк оверлея.")
        self.set_overlay_show_age_chk.toggled.connect(
            self._overlay_block_toggled)
        form_overlay.addWidget(self.set_overlay_show_age_chk)
        # Прозрачность (вердикт 06 §9.1): жёсткий диапазон 0–25 %, шаг UI 5 %,
        # суффикс « %». Значение, не кратное 5, допустимо (контраст ≥ 4.5 при
        # любом целом 0–25).
        transp_row = QHBoxLayout()
        transp_row.addWidget(QLabel("Прозрачность оверлея"))
        self.set_overlay_transparency_spin = QSpinBox()
        self.set_overlay_transparency_spin.setRange(0, 25)
        self.set_overlay_transparency_spin.setSingleStep(5)
        self.set_overlay_transparency_spin.setSuffix(" %")
        self.set_overlay_transparency_spin.setValue(
            _overlay_clamped_pct(
                getattr(self._settings, "overlay_transparency_pct", 0),
                0, 25, 0))
        self.set_overlay_transparency_spin.setToolTip(
            "Прозрачность подложки оверлея: 0 % — максимальный контраст "
            "(рекомендуется), максимум 25 % — текст остаётся читаемым.")
        self.set_overlay_transparency_spin.valueChanged.connect(
            self._overlay_spin_changed)
        transp_row.addWidget(self.set_overlay_transparency_spin)
        transp_row.addStretch(1)
        form_overlay.addLayout(transp_row)
        # Масштаб шрифта (вердикт 06 §10.2): 80–150 %; тултип обязателен.
        font_row = QHBoxLayout()
        font_row.addWidget(QLabel("Шрифт оверлея"))
        self.set_overlay_font_spin = QSpinBox()
        self.set_overlay_font_spin.setRange(80, 150)
        self.set_overlay_font_spin.setSingleStep(5)
        self.set_overlay_font_spin.setSuffix(" %")
        self.set_overlay_font_spin.setValue(
            _overlay_clamped_pct(
                getattr(self._settings, "overlay_font_scale_pct", 100),
                80, 150, 100))
        self.set_overlay_font_spin.setToolTip(
            "80–99 % уменьшает только отступы; шрифт не меньше основного "
            "окна. 100–150 % увеличивает шрифт.")
        self.set_overlay_font_spin.valueChanged.connect(
            self._overlay_spin_changed)
        font_row.addWidget(self.set_overlay_font_spin)
        font_row.addStretch(1)
        form_overlay.addLayout(font_row)
        # UXP-3 (вердикт 08 §4): блок «Оверлей поверх игры» сохраняется СРАЗУ.
        self._overlay_saves_note = QLabel(
            "Переключатели этого блока сохраняются СРАЗУ при щелчке — "
            "кнопка «Сохранить» не нужна.")
        self._overlay_saves_note.setWordWrap(True)
        self._overlay_saves_note.setStyleSheet(_muted_style())
        form_overlay.addWidget(self._overlay_saves_note)
        root.addWidget(grp_overlay)

        # Перенос настроек и кэша (вердикт 03 §6.6): новая группа СРАЗУ после
        # «Программы» и ПЕРЕД кнопкой «Сохранить». Вкладка внутри QScrollArea
        # (setWidgetResizable) — минимальная высота окна не раздувается.
        grp_transfer = QGroupBox("Перенос настроек и кэша (резервная копия)")
        form_transfer = QVBoxLayout(grp_transfer)
        transfer_note = QLabel(
            "Программа никуда сама ничего не отправляет и не грузит из сети: "
            "папку или файл переноса вы выбираете сами. Перед импортом текущий "
            "профиль сохраняется в резервную копию.")
        transfer_note.setWordWrap(True)
        transfer_note.setStyleSheet(_muted_style())
        form_transfer.addWidget(transfer_note)
        transfer_row = QHBoxLayout()
        self.profile_export_btn = QPushButton("Экспорт настроек и кэша…")
        self.profile_export_btn.setToolTip(PROFILE_EXPORT_TIP)
        self.profile_export_btn.clicked.connect(
            self._on_profile_export_clicked)
        self.profile_import_btn = QPushButton("Импорт настроек и кэша…")
        self.profile_import_btn.setToolTip(PROFILE_IMPORT_TIP)
        self.profile_import_btn.clicked.connect(
            self._on_profile_import_clicked)
        transfer_row.addWidget(self.profile_export_btn)
        transfer_row.addWidget(self.profile_import_btn)
        transfer_row.addStretch(1)
        form_transfer.addLayout(transfer_row)
        # Статус-метка группы (образец settings_status): «Экспорт готов: <путь>»,
        # «Импорт выполнен. Проверьте позицию и корабль.» и т.п. (§6.6).
        self.profile_transfer_status = QLabel("")
        self.profile_transfer_status.setWordWrap(True)
        self.profile_transfer_status.setStyleSheet(_muted_style())
        form_transfer.addWidget(self.profile_transfer_status)
        root.addWidget(grp_transfer)

        # U9: «Мин. прибыль» — только на вкладке поиска (здесь дубля нет)
        self.save_btn = QPushButton("Сохранить")
        # UXP-3 (вердикт 08 §4): слитый тултип — две модели сохранения,
        # без внутреннего пути %LOCALAPPDATA%... (токен 303 px)
        self.save_btn.setToolTip(
            "Сохранить все поля формы вкладки «Настройки» в файл настроек "
            "программы, подтянуть новый трюм/капитал/корабль в панели поиска "
            "и добычи и перезапустить обычный поиск. Поля формы сохраняются "
            "этой кнопкой; переключатели групп «Программа» и «Оверлей» и "
            "интервал авто-синхронизации региона сохраняются сразу при "
            "изменении. Где лежит файл настроек — тема «Перенос настроек и "
            "кэша» на вкладке «Помощь».")
        self.save_btn.clicked.connect(self._save_settings)
        self.settings_status = QLabel("")
        # UXP-3: save_btn и статус-метка — ИЗ QScrollArea в нижний ряд
        # вкладки (всегда видны без прокрутки).
        outer.addWidget(self.save_btn, 0, Qt.AlignLeft)
        outer.addWidget(self.settings_status)
        root.addStretch(1)
        # Этап 08 (U5-9): однострочные поля настроек не растягиваются на
        # всю ширину вкладки (UX5-r1: чересчур широкие QLineEdit/комбо)
        for _w in (self.set_system_edit, self.set_station_combo,
                   self.set_ship_combo, self.set_capital_edit,
                   self.set_economy_combo, self.set_quick_count_spin,
                   self.set_quick_ttl_combo, self.set_notify,
                   self.set_forbidden_edit):
            _w.setMaximumWidth(560)
        self.settings_tab = page
        _ti = self.tabs.addTab(page, "Настройки")
        # N-10 (вердикт 08 §7.2): тултип вкладки дословно.
        self.tabs.setTabToolTip(_ti, "Настройки программы: поиск, "
                                     "уведомления, трей, оверлей, перенос "
                                     "профиля.")

    def _on_economy_mode_changed(self, _index: int = -1):
        """Смена режима экономики: обновляются ТОЛЬКО economy-поля settings +
        сохранение (§1.1: корабль/трюм/капитал/позицию НЕ трогаем)."""
        if getattr(self, "_loading_filters", False):
            return
        s = self._settings
        s.economy_mode = str(self.set_economy_combo.currentData() or "hybrid")
        s.quick_check_count = int(self.set_quick_count_spin.value())
        s.quick_check_ttl_min = int(self.set_quick_ttl_combo.currentData()
                                    or 30)
        try:
            save_settings(s)
        except OSError as exc:
            self.settings_status.setText(
                "Не удалось сохранить режим экономики: %s" % exc)
            return
        self._update_economy_mode_label()
        # A4 (волна 3): offline блокирует обновление цен маршрута
        self._update_chain_refresh_btn()
        # Вердикт 05 §4.3 п.3: явные сетевые кнопки — под offline-гейт
        self._update_network_buttons_enabled()
        # UX-29 N4 (UX-2 С5): статус фонового синка зависит от режима.
        self._update_bg_status()
        self.settings_status.setText(
            "Режим экономики сохранён: %s." % self._economy_mode_title())
        log.info("Режим экономики: %s", s.economy_mode)
        # Контекст авто-синка региона: offline запрещает авто-синк (0 сети)
        self._push_region_planner_context()
        self._update_region_auto_sync_label()

    def _push_region_planner_context(self):
        """Пуш контекста в планировщик авто-синка региона (вердикт 03 §3.3):
        якорь/радиус/only_anchor из блока «От текущей точки», economy_mode из
        настроек. Планировщик живёт в SyncBridge (main.py) — в тестах bridge
        может отсутствовать: getattr-оборона, пуш без побочных эффектов."""
        planner = getattr(getattr(self, "_bridge", None), "region_planner",
                          None)
        if planner is None or not hasattr(planner, "configure"):
            return
        anchor = ""
        if hasattr(self, "region_anchor_combo"):
            anchor = (self.region_anchor_combo.currentText() or "").strip()
        if not anchor:
            anchor = (self._settings.player_system or "").strip() or "Sol"
        radius = 0.0
        if hasattr(self, "region_radius_spin"):
            radius = float(self.region_radius_spin.value())
        only_a = (self.region_only_anchor_chk.isChecked()
                  if hasattr(self, "region_only_anchor_chk") else False)
        planner.configure(
            interval_h=int(getattr(self._settings,
                                   "region_auto_sync_interval_h", 0) or 0),
            anchor=anchor, radius_ly=radius, only_anchor=only_a,
            economy_mode=self._economy_mode())

    def _update_region_auto_sync_label(self):
        """Индикация авто-синка (вердикт 03 §3.5): выключено / пропущено
        (занято) / после первой синхронизации / «примерно через N ч».
        Вызывается из _bg_tick (раз в минуту) и при смене настроек."""
        lbl = getattr(self, "region_auto_sync_next_label", None)
        if lbl is None:
            return
        planner = getattr(getattr(self, "_bridge", None), "region_planner",
                          None)
        interval = int(getattr(self._settings,
                               "region_auto_sync_interval_h", 0) or 0)
        if planner is None or interval <= 0:
            # N-2 (вердикт 08 §7.2): интервал 0 и не-offline — метка
            # СКРЫТА (комбо «Авто-синхронизация региона» выше уже показывает
            # «Выключено»); offline — текст остаётся (пояснение полезное).
            if self._economy_mode() == "offline":
                lbl.setText("Авто-синхронизация региона: выключено "
                            "(режим «Только сохранённые данные» — без сети).")
                lbl.setVisible(True)
            elif interval <= 0:
                lbl.setVisible(False)
            else:
                lbl.setText("Авто-синхронизация региона: выключено.")
                lbl.setVisible(True)
            return
        if self._economy_mode() == "offline":
            lbl.setText("Авто-синхронизация региона: выключено "
                        "(режим «Только сохранённые данные» — без сети).")
            lbl.setVisible(True)
            return
        busy = bool(getattr(self, "_region_running", False)
                    or getattr(self, "_region_sync_running", False)
                    or getattr(getattr(self, "_bridge", None), "is_busy",
                               False))
        if busy:
            lbl.setText("Авто-синхронизация региона: срок наступил, но идёт "
                        "другая операция — пропущено, ждём следующего тика.")
            lbl.setVisible(True)
            return
        try:
            eta = planner.next_eta_h()
        except Exception:  # noqa: BLE001 — индикатор не критичен
            eta = None
        if eta is None:
            lbl.setText("Авто-синхронизация региона: первый запуск — после "
                        "первой синхронизации региона (кэша ещё нет).")
        else:
            lbl.setText("Следующий возможный запуск авто-синхронизации: "
                        "примерно через %g ч." % eta)
        lbl.setVisible(True)

    def _on_region_auto_sync_changed(self, _index: int = -1):
        """Смена интервала авто-синка региона (вердикт 03 §3.5): запись в
        настройки + сохранение + пуш контекста планировщику. Программная
        установка в _load_settings_tab заблокирована blockSignals."""
        if getattr(self, "_loading_filters", False):
            return
        interval = int(self.set_region_auto_sync_combo.currentData() or 0)
        self._settings.region_auto_sync_interval_h = interval
        try:
            save_settings(self._settings)
        except OSError as exc:
            self.settings_status.setText(
                "Не удалось сохранить интервал авто-синка: %s" % exc)
            log.warning("region_auto_sync_interval_h: не сохранён: %s", exc)
            return
        self.settings_status.setText(
            "Авто-синхронизация региона: %s"
            % ("выключена" if interval <= 0 else "каждые %d ч" % interval))
        log.info("Авто-синхронизация региона: интервал %d ч", interval)
        self._push_region_planner_context()
        self._update_region_auto_sync_label()

    def _on_eddn_auto_changed(self, checked: bool):
        """Смена настройки «Догружать цены EDDN по расписанию» (EXEC-P3,
        major batch 2026-12-29): запись в настройки + НЕМЕДЛЕННОЕ сохранение
        (образец _on_region_auto_sync_changed). Программная установка в
        _load_settings_tab заблокирована blockSignals."""
        if getattr(self, "_loading_filters", False):
            return
        self._settings.eddn_auto_sync = bool(checked)
        try:
            save_settings(self._settings)
        except OSError as exc:
            self.settings_status.setText(
                "Не удалось сохранить настройку догрузки EDDN: %s" % exc)
            log.warning("eddn_auto_sync: не сохранён: %s", exc)
            return
        self.settings_status.setText(
            "Догрузка цен EDDN по расписанию: %s"
            % ("включена" if checked else "выключена"))
        log.info("Догрузка цен EDDN по расписанию: %s",
                 "включена" if checked else "выключена")

    def _update_economy_combo_tooltip(self, _index: int = -1):
        """Тултип комбо режима = описание ТЕКУЩЕГО пункта (PySide6 6.12 не
        экспортирует per-item тултипы QComboBox)."""
        if not hasattr(self, "set_economy_combo"):
            return
        tips = getattr(self, "_economy_tips", ())
        idx = self.set_economy_combo.currentIndex()
        if 0 <= idx < len(tips):
            # N-13 (вердикт 08 §7.2): хвост «Подробнее — вкладка «Помощь».»
            # — у динамического описания ТЕКУЩЕГО пункта (статический
            # тултип :8637 этот метод перетирает при инициализации).
            set_widget_tooltip(
                self.set_economy_combo,
                "%s Подробнее — вкладка «Помощь»." % tips[idx])

    def _read_player_market_id(self):
        """Кнопка «Прочитать из журнала игры»: MarketID станции игрока ->
        settings + сохранение (журнал уже читается локально, сети нет)."""
        try:
            loc = journal_tracker.read_current_location()
        except Exception as exc:  # noqa: BLE001 — журнал недоступен
            loc = None
            log.warning("Журнал игры: не удалось прочитать положение: %s", exc)
        if not loc or loc.get("market_id") is None:
            self.player_market_label.setText(
                "MarketID в журнале игры не найден — сядьте на станцию в "
                "игре и повторите.")
            return
        self._settings.player_market_id = int(loc["market_id"])
        try:
            save_settings(self._settings)
        except OSError as exc:
            log.warning("player_market_id не сохранён: %s", exc)
        self._update_player_market_label()

    def _update_player_market_label(self):
        if not hasattr(self, "player_market_label"):
            return
        mid = getattr(self._settings, "player_market_id", None)
        if mid is None:
            self.player_market_label.setText(
                "не задан — быстрый режим онлайн-проверку не выполнит "
                "(нажмите «Прочитать из журнала игры» после посадки на "
                "станцию).")
        else:
            self.player_market_label.setText("MarketID: %d" % int(mid))

    def _update_cargo_base_tooltip(self, _text: str):
        if not hasattr(self, "set_cargo_spin"):
            return
        # UXP-4 (вердикт 08 §4): формулировка дословно — без snake_case-поля
        # cargo_max_t и имени ed.db («предел из локального каталога»).
        base_txt = "неизвестен (корабль не найден в локальном каталоге)"
        for i in range(self.ship_combo.count()):
            if self.ship_combo.itemText(i) == self.set_ship_combo.currentText():
                sh = self.ship_combo.itemData(i)
                if sh is not None and getattr(sh, "cargo_max_t", None):
                    base_txt = "%s т" % sh.cargo_max_t
                break
        set_widget_tooltip(self.set_cargo_spin,
            "МАКСИМАЛЬНЫЙ трюм выбранного корабля (со ВСЕМИ грузовыми стойками — "
            "предел из локального каталога): %s. Укажите итоговый объём с "
            "грузовыми модулями — он подтянется в поиск контрактов и добычу; "
            "«максимальный трюм корабля» (0) — использовать это значение из "
            "каталога." % base_txt)

    def _refresh_station_combo(self, select_id):
        """U5: дропдаун «Станция игрока» — станции системы игрока из econ_markets
        в ed.db, а если системы там нет — из JSON-кэшей регионов. select_id —
        какую станцию выбрать (None — «не задана»). Ни там ни там нет —
        дропдаун пуст + пояснение."""
        combo = self.set_station_combo
        combo.clear()
        self.set_station_hint.setText("")
        sys_name = self.set_system_edit.text().strip()
        systems = []
        if self._data is not None:
            try:
                systems = self._data.get_systems()
            except DataLayerError:
                systems = []
        sys_id = None
        if sys_name:
            sys_id = next((s.id64 for s in systems
                           if s.name.lower() == sys_name.lower()), None)
        if sys_id is None:
            cached_stations = sync_service.stations_from_region_caches(sys_name)
            if cached_stations:
                combo.addItem("не задана", None)
                for st in cached_stations:
                    combo.addItem(st["name"], st["id"])
                self.set_station_hint.setText(
                    "Станции загружены из кэша региона (%d шт.). Для поиска "
                    "«от текущей точки» данные уже есть." % len(cached_stations))
                idx = combo.findData(select_id)
                combo.setCurrentIndex(idx if idx >= 0 else 0)
                return
            if self._data is None:
                self.set_station_hint.setText(
                    "Данные недоступны — выполните синхронизацию "
                    "(вкладка «Синхронизация»).")
                return
            self.set_station_hint.setText(
                "Укажите систему игрока." if not sys_name else
                "Система «%s» не синхронизирована — список станций "
                "недоступен (ни в локальной базе данных, ни в кэшах региона). "
                "Синхронизируйте регион с этим якорем." % sys_name)
            return
        try:
            stations = self._data.get_stations(sys_id)
        except DataLayerError:
            stations = []
        combo.addItem("не задана", None)
        for st in stations:
            combo.addItem(st.station_name, st.station_id)
        if not stations:
            self.set_station_hint.setText(
                "В базе нет станций для системы «%s»." % sys_name)
            return
        idx = combo.findData(select_id)
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        if select_id is not None and idx < 0:
            self.set_station_hint.setText(
                "Прежняя станция не найдена в этой системе — выберите из "
                "списка.")

    def _initial_game_pos_text(self) -> str:
        """Информационная строка при старте (только чтение журнала — не меняет
        поля поиска): «В игре (журнал): система — станция» или пояснение."""
        try:
            loc = journal_tracker.read_current_location()
        except Exception:  # noqa: BLE001 — отсутствие журнала не мешает старту
            loc = None
        if not loc:
            return ("Позиция игры (Journal.*.log): журнал не найден — можно "
                    "заполнить кнопкой «Из игры» после входа в игру.")
        st = loc.get("station")
        return "Позиция игры (журнал): %s%s" % (
            loc.get("system"), (" — " + st) if st else " (вне станции)")

    def _apply_game_location(self, loc: dict, manual: bool = False) -> None:
        """Применить прочитанное из журнала положение к настройкам в памяти,
        дропдаунам игрока и якорю региона (без всплывающего зонда покрытия).

        F-JT-7 (волна 3, вердикт N5-r1 «подтверждение записи либо отдельное
        поле»): авто-слежение БОЛЬШЕ НЕ переписывает молча файл настроек на
        диске — save_settings из авто-пути (_poll_journal_location) убран,
        шаблон/home player_system на диске сохраняется. Положение сессии в
        памяти следует за игрой (заявленная функция галочки авто-слежения:
        «обновляет Систему игрока и якорь»), а смена системы ВИДНА: метки
        позиции + системное сообщение трея. Ручное чтение («Из игры») пишет
        и сохраняет как раньше."""
        sys_name = (loc.get("system") or "").strip()
        st_name = (loc.get("station") or "").strip()
        if not sys_name:
            return
        prev_system = str(getattr(self._settings, "player_system", "")
                          or "").strip()
        self._settings.player_system = sys_name
        self.set_system_edit.blockSignals(True)
        self.set_system_edit.setText(sys_name)
        self.set_system_edit.blockSignals(False)
        self._refresh_station_combo(None)
        idx = -1
        if st_name:
            for i in range(self.set_station_combo.count()):
                if self.set_station_combo.itemText(i).lower() == st_name.lower():
                    idx = i
                    break
        self.set_station_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._settings.player_station_id = self.set_station_combo.currentData()
        # MarketID станции из журнала — источник player_market_id для
        # онлайн-проверки быстрого режима (§1.1)
        loc_mid = loc.get("market_id")
        if loc_mid is not None:
            try:
                self._settings.player_market_id = int(loc_mid)
                self._update_player_market_label()
            except (TypeError, ValueError) as exc:
                # Вердикт 05 §6.1 место 2: безопасный парсинг — log.debug,
                # поведение не меняется.
                log.debug("Журнал: MarketID станции не разобран (%r): %s",
                          loc_mid, exc)
        was_loading = self._loading_filters
        self._loading_filters = True
        try:
            self.region_anchor_combo.setCurrentText(sys_name)
            self.sync_region_anchor_combo.setCurrentText(sys_name)
            # Синхронизируем и верхнюю сетку «Система игрока / Станция игрока»,
            # чтобы v1-поиск «Найти контракты» шёл с ТЕКУЩЕЙ станции игры, а не
            # со старой (по имени станции внутри системы — id берётся из ed.db).
            sys_combo_idx = self.system_combo.findText(sys_name)
            if sys_combo_idx < 0:
                self.system_combo.blockSignals(True)
                self.system_combo.addItem(sys_name, None)
                sys_combo_idx = self.system_combo.count() - 1
                self.system_combo.blockSignals(False)
            self.system_combo.blockSignals(True)
            self.system_combo.setCurrentIndex(sys_combo_idx)
            self.system_combo.blockSignals(False)
            self._populate_stations(preferred_station_name=st_name or None)
            self._settings.player_station_id = self.station_combo.currentData()
        finally:
            self._loading_filters = was_loading
        self._update_region_cache_label()
        where = ("причал — %s" % st_name) if st_name else "вне станции (в космосе)"
        txt = "Из журнала игры: %s (%s); событие %s %s" % (
            sys_name, where, loc.get("event") or "?",
            loc.get("timestamp") or "")
        self.journal_status_label.setText(txt)
        self.game_pos_label.setText("Позиция игры (журнал): %s%s" % (
            sys_name, (" — " + st_name) if st_name else " (вне станции)"))
        # F-JT-7 (волна 3): авто-смена системы видна, а не молчалива — файл
        # настроек при этом НЕ переписан (save_settings авто-пути убран)
        if not manual and prev_system \
                and prev_system.lower() != sys_name.lower():
            self.region_tray_message.emit(
                "Позиция игры",
                "Авто-слежение: позиция «%s» (была «%s»). Положение сессии "
                "обновлено, файл настроек не переписан." % (sys_name,
                                                             prev_system))
        log.info("Позиция игрока из журнала: %s / %s (%s)%s",
                 sys_name, st_name or "—", loc.get("journal_file", ""),
                 "" if manual else " (авто-путь: файл настроек не пишется)")

    def _journal_button_on_search(self):
        self._read_and_apply_journal(manual=True, save=True)

    def _apply_full_game_snapshot(self):
        """Кнопка «Определить позицию из игры сейчас» на вкладке поиска:
        подтягивает из локальных файлов игры позицию (система/станция/якорь),
        корабль (Ship -> ships.id), фактический трюм с модулями (CargoCapacity),
        дальность прыжка (MaxJumpRange) и капитал (Balance из Status.json).
        Показывает отчёт, что именно и с какой датой снимка подставлено."""
        snap = journal_tracker.read_game_snapshot()
        loc = (snap or {}).get("location")
        if not loc:
            msg = ("Не удалось прочитать позицию из журнала игры "
                   "(Journal.*.log). Убедитесь, что игра запускалась и путь "
                   "Saved Games\\Frontier Developments\\Elite Dangerous доступен.")
            self.journal_status_label.setText(msg)
            QMessageBox.information(self, "Позиция из игры", msg)
            return
        self._read_and_apply_journal(manual=True, save=False)
        s = self._settings
        applied = ["Позиция: %s%s (система, станция и якорь поиска)" % (
            loc.get("system"),
            (" — станция %s" % loc.get("station")) if loc.get("station")
            else " (вне станции)")]
        ship_info = snap.get("ship") or {}
        ship_id = ship_info.get("ship_id")
        if ship_id and self._data is not None and hasattr(
                self._data, "get_ship_by_journal_id"):
            try:
                sh = self._data.get_ship_by_journal_id(ship_id)
            except DataLayerError:
                sh = None
            if sh is not None:
                s.ship_name = sh.name
                idx = self.ship_combo.findText(sh.name)
                if idx >= 0:
                    self.ship_combo.setCurrentIndex(idx)
                self.set_ship_combo.blockSignals(True)
                self.set_ship_combo.setCurrentText(sh.name)
                self.set_ship_combo.blockSignals(False)
                applied.append("Корабль: %s (из события Loadout, код «%s»)" % (sh.name, ship_id))
        cap_t = ship_info.get("cargo_capacity_t")
        if cap_t and cap_t > 0:
            s.cargo_capacity_t = float(cap_t)
            self._sync_cargo_spins_from_settings()
            applied.append("Трюм с модулями: %g т (CargoCapacity из Loadout — "
                           "подставлен в поиск, добычу и настройки)" % cap_t)
        jr = ship_info.get("max_jump_range_ly")
        if jr and jr > 0:
            s.jump_range_ly = round(float(jr), 2)
            self._update_region_hint()
            applied.append("Дальность прыжка: %.2f ly (MaxJumpRange из Loadout)" % s.jump_range_ly)
        st_info = snap.get("status") or {}
        if st_info.get("balance_cr") is not None:
            s.capital_cr = int(st_info["balance_cr"])
            self.capital_edit.setText(str(s.capital_cr))
            self.set_capital_edit.setText(str(s.capital_cr))
            applied.append("Капитал: %s CR (Balance из Status.json, снимок %s)" % (
                "{:,}".format(s.capital_cr).replace(",", " "),
                st_info.get("timestamp") or "—"))
        if st_info.get("legal_state"):
            applied.append("Юридический статус в игре: %s (из Status.json)" % st_info["legal_state"])
        cargo_info = snap.get("cargo") or {}
        if cargo_info.get("count_t") is not None:
            applied.append("Сейчас груза в трюме: %g т (Cargo.json; свободное место "
                           "в расчётах берётся полным трюмом)" % cargo_info["count_t"])
        applied.append("Данные Loadout на событие журнала: %s" % (ship_info.get("timestamp") or "—"))
        applied.append("Вы можете вручную поправить любое из этих чисел на панели "
                       "фильтров перед запуском поиска.")
        try:
            save_settings(s)
        except OSError as exc:
            log.warning("Не удалось сохранить снимок игры в настройки: %s", exc)
        self.journal_status_label.setText("\n".join(applied))
        self.game_pos_label.setText("Из игры: %s%s; трюм %s т; капитал %s CR" % (
            loc.get("system"),
            (" — " + loc.get("station")) if loc.get("station") else "",
            ("%g" % s.cargo_capacity_t) if s.cargo_capacity_t else str(self.search_cargo_spin.value()),
            "{:,}".format(s.capital_cr).replace(",", " ")))
        QMessageBox.information(self, "Позиция и параметры из игры", "\n\n".join(applied))

    def _read_and_apply_journal(self, manual: bool = True,
                                save: bool = False) -> bool:
        loc = journal_tracker.read_current_location()
        if not loc:
            msg = ("Журнал игры Journal.*.log не найден или в нём нет событий "
                   "положения. Запустите Elite Dangerous — файл появляется в "
                   "Saved Games\\Frontier Developments\\Elite Dangerous.")
            self.journal_status_label.setText(msg)
            if manual:
                self.region_tray_message.emit("Позиция из игры", msg)
            return False
        self._last_journal_key = (loc.get("system"), loc.get("station"))
        # F-JT-7 (волна 3): ручное чтение перезаписывает настройку системы;
        # авто-тир (_poll_journal_location) — нет
        self._apply_game_location(loc, manual=manual)
        if save:
            try:
                save_settings(self._settings)
            except OSError as exc:
                log.warning("Не удалось сохранить настройки с позицией из "
                            "журнала: %s", exc)
        return True

    def _poll_journal_location(self):
        """Тик авто-слежения: применяем позицию только при ИЗМЕНЕНИИ системы
        или станции (не дёргаем поля и не сохраняем на каждом тике).

        Позиционная часть — под галочкой «Следить за положением из журнала»
        (journal_auto_follow): таймер может работать и ради тиков трекера
        (вердикт 03 §4.6 — ЕДИНЫЙ существующий таймер), но выключенное
        авто-слежение позиции НЕ включается молча."""
        if getattr(self._settings, "journal_auto_follow", True):
            loc = journal_tracker.read_current_location()
            if loc:
                # Кэш позиции для среза оверлея (вердикт 06 §7 B6): билдер
                # снимка нового файлового I/O не делает.
                self._journal_loc = loc
                key = (loc.get("system"), loc.get("station"))
                if key != self._last_journal_key:
                    self._last_journal_key = key
                    # F-JT-7 (волна 3): авто-путь НЕ пишет файл настроек —
                    # шаблон player_system на диске сохраняется (положение —
                    # сессия); запись на диск — только по явному действию
                    # игрока
                    self._apply_game_location(loc)
        # Статус игры (топливо, баланс, LegalState, цель навигатора) читаем из
        # крошечного Status.json каждый тик — индикатор всегда актуален.
        self._status_extras = game_session.read_player_status_extras()
        self._refresh_game_fuel_label()
        # Тик трекера (вердикт 03 §4.6): тот же существующий таймер 15 с,
        # только НОВЫЕ байты журнала; без активного маршрута — no-op.
        self._route_tracker_tick()
        # Срез оверлея (вердикт 06 §7.4): ТОЛЬКО если оверлей включён и видим
        # (внутри _push_overlay_snapshot); новый таймер НЕ заводится.
        self._push_overlay_snapshot()

    def _toggle_journal_auto(self, checked: bool):
        self._settings.journal_auto_follow = bool(checked)
        timer = getattr(self, "_journal_timer", None)
        if timer is not None:
            if checked:
                self._poll_journal_location()
                timer.start()
            elif self._route_tracker is None:
                # Снятие галочки останавливает авто-слежение позиции; при
                # активном маршруте ТОТ ЖЕ таймер продолжает тикать для
                # трекера (вердикт 03 §4.6 — новый таймер не заводится).
                timer.stop()
        try:
            save_settings(self._settings)
        except OSError as exc:
            # Вердикт 05 §6.1 место 3: МАСКИРОВКА сбоя настройки убрана —
            # сбой виден в логе (поведение не меняется).
            log.warning("Настройки не сохранены (авто-слежение): %s", exc)

    # ------------------------------------ трекер активного маршрута (вердикт 03 §4)

    def _tracker_menu_title(self) -> str:
        """Заголовок пункта меню трекера (§4.4): при уже взятом маршруте —
        «Заменить активный маршрут…» (с подтверждением), иначе —
        «Взять маршрут в работу»."""
        if self._route_tracker is not None and self._route_tracker.to_dict():
            return "Заменить активный маршрут…"
        return "Взять маршрут в работу"

    def _tracker_take_from_row(self, table_kind: str, row: int):
        """Взятие/замена маршрута из строки таблицы (§4.4/§8.4 Д): строка
        берётся ТОЖЕ САМИМ механизмом, что и существующие пункты меню —
        index.row() + тот же список (_region_offers / _offers); своей
        индексации метод НЕ вводит. Замена — только через подтверждение
        QMessageBox.question (в тестах мокается)."""
        if table_kind == "region":
            if row < 0 or row >= len(self._region_offers):
                return
            offer = self._region_offers[row].offer
            buy_sys = getattr(offer, "buy_system_name", None)
            sell_sys = getattr(offer, "sell_system_name", None)
        else:
            if row < 0 or row >= len(self._offers):
                return
            offer = self._offers[row]
            # У v1 TradeOffer нет имён систем — передаём систему формы
            # (app/route_tracker.take_from_offer: без имён — честный отказ).
            buy_sys = self._system_name_by_id64(
                getattr(offer, "buy_system_id64", None))
            sell_sys = self._system_name_by_id64(
                getattr(offer, "sell_system_id64", None))
        missing = []
        if not getattr(offer, "symbol", None):
            missing.append("символ товара")
        if not getattr(offer, "buy_station_name", None):
            missing.append("станция покупки")
        if not getattr(offer, "sell_station_name", None):
            missing.append("станция продажи")
        if not buy_sys:
            missing.append("система покупки")
        if not sell_sys:
            missing.append("система продажи")
        if missing:
            QMessageBox.warning(
                self, "Взять маршрут в работу",
                "Маршрут не взят: в данных строки нет: %s. Выполните поиск "
                "заново — таблица результатов должна быть заполнена."
                % ", ".join(missing))
            return
        planned_t = int(self.search_cargo_spin.value())
        current = (self._route_tracker.to_dict()
                   if self._route_tracker is not None else None)
        confirmed = False
        if isinstance(current, dict):
            answer = QMessageBox.question(
                self, "Заменить активный маршрут…",
                "Уже есть взятый в работу маршрут. Заменить его на выбранный? "
                "Текущий маршрут будет сброшен; данные журнала и результаты "
                "поиска не удаляются.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            confirmed = (answer == QMessageBox.StandardButton.Yes)
            if not confirmed:
                return  # «No» в подтверждении — замена НЕ начинается
        state = begin_route(offer, planned_t, current=current,
                            confirmed=confirmed, buy_system=buy_sys,
                            sell_system=sell_sys)
        if state is None:
            # Модуль отказал честно (уже залогировано) — сообщение пользователю.
            QMessageBox.warning(
                self, "Взять маршрут в работу",
                "Маршрут не взят: данные контракта неполные или замена не "
                "подтверждена. Подробности — в логе программы.")
            return
        self._route_tracker = RouteTracker(state)
        self._route_tracker.seed()  # позиция — ОДНИМ полным вызовом (§4.6)
        # Q5-захват (вердикт 06 §7.2, addition-only): economics-поля оффера
        # для блока B3 оверлея; НЕ персистится (после перезапуска B3 честно
        # молчит о марже). Поля читаются оборончиво: duck-typed офферы в
        # тестах их могут не нести.
        self._route_offer_econ = {
            "unit_margin_cr": getattr(offer, "unit_margin_cr", None),
            "margin_pct": getattr(offer, "margin_pct", None),
            "profit_cr": getattr(offer, "profit_cr", None),
            "time_min": getattr(offer, "time_min", None),
            "cr_per_h": getattr(offer, "cr_per_h", None),
            "data_date": getattr(offer, "data_date", None),
            "source": getattr(offer, "source", None),
            "age_flag": getattr(offer, "age_flag", None),
            # План 06 K-C: возраст ДАННЫХ оффера (TradeOffer.data_age_h,
            # app/trade_engine.py:160) — «N назад» оверлея берёт ИЗ ОФФЕРА.
            "data_age_h": getattr(offer, "data_age_h", None),
        }
        if confirmed:
            log.info("Трекер маршрута: активный маршрут заменён — купить «%s» "
                     "на «%s» (%s) → продать на «%s» (%s), план %g т",
                     state["symbol"], state["buy_station"],
                     state["buy_system"], state["sell_station"],
                     state["sell_system"], float(state["planned_t"]))
        else:
            log.info("Трекер маршрута: маршрут взят в работу — купить «%s» на "
                     "«%s» (%s) → продать на «%s» (%s), план %g т",
                     state["symbol"], state["buy_station"],
                     state["buy_system"], state["sell_station"],
                     state["sell_system"], float(state["planned_t"]))
        self._persist_route_state()
        self._update_route_panel()
        self._ensure_journal_timer_for_tracker()
        # План 06 N-8: свежая B3-экономика доходит до оверлея НЕМЕДЛЕННО,
        # не дожидаясь следующего тика журнала (до 15 с задержки). Условие
        # «overlay не None и isVisible()» и «никогда не бросает» — внутри
        # _push_overlay_snapshot (образец _route_tracker_tick, §7.4).
        self._push_overlay_snapshot()

    def _persist_route_state(self):
        """Сохранение состояния маршрута в settings.active_route (§4.8):
        flush НЕ чаще одного раза на тик (вызывает _route_tracker_tick по
        dirty-флагу) + по явным действиям + финальный flush при выходе."""
        tr = self._route_tracker
        if tr is None:
            return
        self._settings.active_route = tr.to_dict()
        try:
            save_settings(self._settings)
        except OSError as exc:
            log.warning("Трекер маршрута: состояние не сохранено: %s", exc)

    def _route_tracker_tick(self):
        """Тик существующего _journal_timer для трекера (§4.6/§4.8): poll() —
        только НОВЫЕ байты журнала; ошибки разбора не роняют окно; flush
        состояния при dirty — не чаще раза на тик."""
        tr = self._route_tracker
        if tr is None:
            return
        try:
            tr.poll()
        except Exception as exc:  # noqa: BLE001 — битые строки/чтение не роняют окно
            log.warning("Трекер маршрута: сбой тика журнала: %s", exc)
            return
        self._update_route_panel()
        if tr.dirty:
            self._persist_route_state()
            tr.clear_dirty()

    def _update_route_panel(self):
        """Видимость и текст панели «Активный маршрут» (§4.5): скрыта в покое
        (0 px), видна только при активном маршруте; при статусе «выполнен»
        кнопка — «Завершить и сбросить»."""
        tr = self._route_tracker
        state = tr.to_dict() if tr is not None else None
        if not state:
            self.route_panel.setVisible(False)
            self.route_status_label.setText("")
            return
        done = state.get("status") == "done"
        self.route_reset_btn.setText(
            "Завершить и сбросить" if done else "Сбросить маршрут")
        self.route_status_label.setText(tr.status_text())
        self.route_panel.setVisible(True)

    def _tracker_reset_clicked(self):
        """Явный сброс (§4.5): clear + log.info (в модуле); автосбросов нет.
        Кнопка работает и для строки «маршрут не подтверждён журналом»."""
        tr = self._route_tracker
        self._route_tracker = None
        # Очистка Q5-захвата при сбросе маршрута (вердикт 06 §7.2): после
        # сброса B3 оверлея снова молчит о марже (страховка — трекер-факты).
        self._route_offer_econ = None
        if tr is not None:
            tr.reset()
        if getattr(self._settings, "active_route", None) is not None:
            self._settings.active_route = None
            try:
                save_settings(self._settings)
            except OSError as exc:
                log.warning("Трекер маршрута: сброс не сохранён: %s", exc)
        self._update_route_panel()
        # Срез оверлея (вердикт 06 §7.4): только если оверлей видим.
        self._push_overlay_snapshot()

    def _ensure_journal_timer_for_tracker(self):
        """Трекер переиспользует СУЩЕСТВУЮЩИЙ _journal_timer (15 с, §4.6) —
        новый таймер НЕ заводится; если трекинг журнала выключен галочкой,
        таймер запускается (позиционная часть _poll_journal_location при
        этом остаётся под галочкой journal_auto_follow)."""
        t = getattr(self, "_journal_timer", None)
        if t is not None and not t.isActive():
            t.start()

    def _restore_active_route(self):
        """Восстановление при старте (§4.8): честно — журнал >= started_ts →
        «маршрут восстановлен»; журнал старше/состояние битое → строка
        «маршрут не подтверждён журналом» + кнопка сброса (авто-очистка
        молча ЗАПРЕЩЕНА). Поле читается оборончиво (getattr)."""
        state = getattr(self._settings, "active_route", None)
        tracker, note = restore_state(state)
        if tracker is not None:
            self._route_tracker = tracker
            self._update_route_panel()
            self._ensure_journal_timer_for_tracker()
            log.info("Трекер маршрута: маршрут восстановлен после "
                     "перезапуска — событий после перезапуска ещё не было")
        elif note:
            # Маршрута нет (битое состояние/журнал старше) — панель с честной
            # строкой и кнопкой сброса; settings НЕ чистим молча.
            self.route_status_label.setText(note)
            self.route_reset_btn.setText("Сбросить маршрут")
            self.route_panel.setVisible(True)

    # ------------------------------- оверлей поверх игры (вердикт 06, OX-3)

    def _ensure_overlay(self):
        """Единственный экземпляр оверлея (вердикт 06 §1): создаётся лениво
        при первом включении; повторные вызовы (включении/выключения, трей,
        чекбокс) возвращают ТОТ ЖЕ объект. Имя атрибута _overlay — контракт
        моста трея (tray.py _toggle_overlay)."""
        if self._overlay is None:
            overlay = OverlayWindow()
            overlay.apply_settings(self._settings)
            # visibility_changed — ЕДИНЫЙ источник истины о видимости
            # (вердикт 06 §6): чекбокс синхронизируется только этим сигналом.
            overlay.visibility_changed.connect(self._sync_overlay_checkbox)
            self._overlay = overlay
        return self._overlay

    def show_overlay(self):
        """Публичная обёртка показа — пункт меню трея и чекбокс «Настройки»
        (контракт OX-2): ЕДИНЫЙ путь видимости. apply_settings применяет
        актуальные настройки (позиция/прозрачность/блок-переключатели);
        show_overlay оверлея НЕ активирует окно (вердикт 06 §3); после показа
        — свежий срез данных (§7.4)."""
        overlay = self._ensure_overlay()
        overlay.apply_settings(self._settings)
        # План 06 N-7: пуш снимка В КЭШ ДО show_overlay() — первый показ
        # рендерит актуальные данные и честную высоту (adjustSize скрытого
        # окна запрещён, §10.2; устаревшая высота 340x170 — дефект UXO-5);
        # один adjustSize+clamp на видимом окне делает сам оверлей.
        self._prime_overlay_snapshot()
        overlay.show_overlay()
        self._push_overlay_snapshot()

    def hide_overlay(self):
        """Публичная обёртка скрытия (контракт OX-2): оверлей НИКОГДА не
        close'ится — только hide_overlay (вердикт 06 §4.1). Оверлей ещё не
        создавался — скрывать нечего (no-op)."""
        overlay = self._overlay
        if overlay is None:
            return
        overlay.hide_overlay()

    def _sync_overlay_checkbox(self, visible: bool):
        """Программная синхронизация чекбокса БЕЗ повторного toggled-сигнала
        (вердикт 06 §6; образец blockSignals-отката _toggle_autostart).
        НЕ вызывается из обработчиков-инициаторов (они и есть источник)."""
        checkbox = getattr(self, "set_overlay_enabled_chk", None)
        if checkbox is None:
            return
        checkbox.blockSignals(True)
        try:
            checkbox.setChecked(bool(visible))
        finally:
            checkbox.blockSignals(False)

    def _toggle_overlay_enabled(self, checked: bool):
        """Обработчик-инициатор чекбокса «Показывать оверлей поверх игры»
        (вердикт 06 §6): зовут ТЕ ЖЕ show_overlay()/hide_overlay(), что трей
        и кнопка оверлея; их emit visibility_changed гасит чекбокс через
        blockSignals — петли нет по построению."""
        self._settings.overlay_enabled = bool(checked)
        try:
            save_settings(self._settings)
        except OSError as exc:
            self.settings_status.setText("Не удалось сохранить: %s" % exc)
            return
        # Чекбокс click-through disabled, пока оверлей выключен (§5/§12.1).
        self.set_overlay_click_through_chk.setEnabled(bool(checked))
        if checked:
            self.show_overlay()
        else:
            self.hide_overlay()
        self.settings_status.setText("Настройки сохранены.")

    def _toggle_overlay_click_through(self, checked: bool):
        """«Пропускать клики мыши сквозь оверлей» (вердикт 06 §12): только
        атрибут WA_TransparentForMouseEvents — без пересоздания окна."""
        self._settings.overlay_click_through = bool(checked)
        try:
            save_settings(self._settings)
        except OSError as exc:
            self.settings_status.setText("Не удалось сохранить: %s" % exc)
            return
        overlay = self._overlay
        if overlay is not None:
            overlay.set_click_through(bool(checked))
        self.settings_status.setText("Настройки сохранены.")

    def _overlay_block_toggled(self, _checked: bool):
        """Переключатели блоков B0–B7 (§7): запись в настройки + применение
        к созданному оверлею (скрытому — тихое обновление, без show)."""
        s = self._settings
        s.overlay_show_route = self.set_overlay_show_route_chk.isChecked()
        s.overlay_show_status = self.set_overlay_show_status_chk.isChecked()
        s.overlay_show_cargo = self.set_overlay_show_cargo_chk.isChecked()
        s.overlay_show_age = self.set_overlay_show_age_chk.isChecked()
        self._save_overlay_view()

    def _overlay_spin_changed(self, _value: int):
        """Прозрачность (0–25 %, §9) и масштаб шрифта (80–150 %, §10.2):
        запись в настройки + применение к оверлею."""
        s = self._settings
        s.overlay_transparency_pct = self.set_overlay_transparency_spin.value()
        s.overlay_font_scale_pct = self.set_overlay_font_spin.value()
        self._save_overlay_view()

    def _save_overlay_view(self):
        try:
            save_settings(self._settings)
        except OSError as exc:
            self.settings_status.setText("Не удалось сохранить: %s" % exc)
            return
        overlay = self._overlay
        if overlay is not None:
            overlay.apply_settings(self._settings)

    def _build_overlay_snapshot(self, now=None) -> OverlaySnapshot:
        """ЧИСТЫЙ билдер среза данных оверлея (вердикт 06 §7.3–7.4): читает
        только уже посчитанные атрибуты окна (_route_tracker,
        _route_offer_econ, _status_extras, кэш _journal_loc существующего
        тика, _settings). Сети НЕТ; файлового I/O сверх существующего тика
        только чтение Cargo.json для блока B4 (дефолт ВЫКЛ) — через
        разрешённый read-only слой game_session, и лишь когда пуш реально
        вызван (оверлей видим). now — для тестов."""
        def _num(value):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return None
            return float(value)

        def _int(value):
            v = _num(value)
            return int(v) if v is not None else None

        def _str(value):
            return value if isinstance(value, str) and value.strip() else None

        now = now if isinstance(now, datetime) else datetime.now(timezone.utc)
        tr = self._route_tracker
        state = tr.to_dict() if tr is not None else None
        econ = self._route_offer_econ \
            if isinstance(self._route_offer_econ, dict) else {}

        # Позиция и последнее событие журнала (B6): приоритет — трекер
        # (источник панели окна), затем кэш _journal_loc существующего тика.
        position = tr.position if tr is not None else None
        if not isinstance(position, dict):
            position = None
        last_event = tr.last_event if tr is not None else None
        if not isinstance(last_event, dict):
            last_event = None
        loc = getattr(self, "_journal_loc", None)
        if not isinstance(loc, dict):
            loc = None
        if position is None and loc is not None:
            position = loc
        if last_event is None and loc is not None:
            last_event = loc

        extras = getattr(self, "_status_extras", None)
        if not isinstance(extras, dict):
            extras = {}

        route_lines = ()
        if tr is not None and state:
            text = tr.status_text()
            if text:
                route_lines = tuple(text.splitlines())

        # B4: занято — Cargo.json Count (вердикт 06 §7); честно None при
        # отсутствии файла/поля (found=False).
        cargo_used_t = None
        try:
            inv = game_session.read_cargo_inventory()
            if isinstance(inv, dict) and inv.get("found"):
                cargo_used_t = _num(inv.get("count_t"))
        except Exception as exc:  # noqa: BLE001 — деградация честная
            log.debug("Оверлей: Cargo.json не прочитан: %s", exc)

        return OverlaySnapshot(
            built_at=now,
            route_active=bool(tr is not None and state),
            route_step=_int(state.get("step")) if state else None,
            route_status=_str(state.get("status")) if state else None,
            route_lines=route_lines,
            commodity_name=(_str(state.get("commodity_name"))
                            or _str(state.get("symbol"))) if state else None,
            buy_station=_str(state.get("buy_station")) if state else None,
            buy_system=_str(state.get("buy_system")) if state else None,
            sell_station=_str(state.get("sell_station")) if state else None,
            sell_system=_str(state.get("sell_system")) if state else None,
            planned_t=_num(state.get("planned_t")) if state else None,
            # B3 плановая экономика — Q5-захват (§7.2); None — блок честно
            # молчит о марже (страховка: трекер-факты ниже есть всегда).
            plan_profit_cr=_int(econ.get("profit_cr")),
            plan_margin_pct=_num(econ.get("margin_pct")),
            plan_time_min=_num(econ.get("time_min")),
            econ_source=_str(econ.get("source")),
            econ_data_date=_str(econ.get("data_date")),
            # План 06 K-C (addition-only): флаг и возраст данных оффера —
            # приоритет оверлея B3/B7 над пересчётом по data_date (§8 п.6).
            econ_age_flag=_str(econ.get("age_flag")),
            econ_data_age_h=_num(econ.get("data_age_h")),
            # B3 факт (RouteTracker.state — доступен ВСЕГДА при route_active).
            bought_t=_num(state.get("bought_t")) if state else None,
            spent_cr=_int(state.get("spent_cr")) if state else None,
            sold_t=_num(state.get("sold_t")) if state else None,
            revenue_cr=_int(state.get("revenue_cr")) if state else None,
            # B4 трюм: вместимость — _effective_cargo_for_current_ship (§7).
            cargo_capacity_t=_num(self._effective_cargo_for_current_ship()),
            cargo_used_t=cargo_used_t,
            # B5 статус — уже прочитанный тиком Status.json срез.
            balance_cr=_int(extras.get("balance_cr")),
            fuel_main_t=_num(extras.get("fuel_main_t")),
            fuel_reserve_t=_num(extras.get("fuel_reserve_t")),
            status_ts=_str(extras.get("timestamp")),
            # B6 позиция из журнала.
            position_system=_str(position.get("system")) if position else None,
            position_station=_str(position.get("station")) if position else None,
            last_event=_str(last_event.get("event")) if last_event else None,
            last_event_ts=_str(last_event.get("timestamp")) if last_event else None,
        )

    def _prime_overlay_snapshot(self):
        """Кэш среза данных в оверлей ДО show (план 06 N-7): первый показ
        рендерит актуальный контент и честную высоту — adjustSize скрытого
        окна запрещён (§10.2), поэтому до показа оверлей хранит кэш
        (refresh_from_snapshot скрытого окна — тихое обновление кэша).
        Никогда не бросает (образец _push_overlay_snapshot)."""
        overlay = getattr(self, "_overlay", None)
        if overlay is None:
            return
        try:
            overlay.refresh_from_snapshot(self._build_overlay_snapshot())
        except Exception as exc:  # noqa: BLE001 — оверлей не роняет окно
            log.warning("Оверлей: сбой кэша снимка перед показом: %s", exc)

    def _push_overlay_snapshot(self):
        """Пуш среза данных в ВИДИМЫЙ оверлей (вердикт 06 §7.4). Точки
        вызова: конец _poll_journal_location, успех _tracker_take_from_row,
        _tracker_reset_clicked, show_overlay. Условие: оверлей создан и
        isVisible() (иначе no-op — скрытый оверлей не тратит CPU). Обновление
        НЕ вызывает show/activateWindow/raise_ (контракт refresh_from_snapshot,
        §3). Никогда не бросает (образец _route_tracker_tick)."""
        overlay = getattr(self, "_overlay", None)
        if overlay is None:
            return
        try:
            if not overlay.isVisible():
                return
            overlay.refresh_from_snapshot(self._build_overlay_snapshot())
        except Exception as exc:  # noqa: BLE001 — оверлей не роняет окно
            log.warning("Оверлей: сбой пуша снимка данных: %s", exc)

    def _toggle_close_to_tray(self, checked: bool):
        """Запрос пользователя 2026-12-28: сворачивание в трей при закрытии."""
        self._settings.close_to_tray = bool(checked)
        try:
            save_settings(self._settings)
        except OSError as exc:
            self.settings_status.setText("Не удалось сохранить: %s" % exc)
            return
        self.settings_status.setText("Настройки сохранены.")

    def _toggle_autostart(self, checked: bool):
        """Запрос пользователя 2026-12-28: автозапуск с Windows (по умолчанию
        выключен). Запись в HKCU\\...\\Run — app/autostart.py; при отказе
        реестра — откат чекбокса и предупреждение."""
        self._settings.autostart_with_windows = bool(checked)
        try:
            save_settings(self._settings)
        except OSError as exc:
            self.settings_status.setText("Не удалось сохранить: %s" % exc)
            return
        try:
            if checked:
                autostart.enable()
            else:
                autostart.disable()
        except OSError as exc:
            self.set_autostart_chk.blockSignals(True)
            self.set_autostart_chk.setChecked(not checked)
            self.set_autostart_chk.blockSignals(False)
            self._settings.autostart_with_windows = not checked
            QMessageBox.warning(
                self, "Автозапуск",
                "Не удалось изменить автозапуск Windows: %s" % exc)
            return
        self.settings_status.setText(
            "Автозапуск %s." % ("включён" if checked else "выключен"))

    # ------------------------------- перенос настроек и кэша (вердикт 03 §6)

    def _profile_busy(self) -> bool:
        """Идёт ли сейчас синхронизация/пересборка (§6.3 преамбула: импорт
        недоступен, пока занята любая sync-операция)."""
        return bool(self._region_running or self._region_sync_running
                    or self._db_rebuild_running
                    or getattr(self._bridge, "is_busy", False))

    def _update_profile_import_enabled(self):
        """Активность кнопки «Импорт настроек и кэша…» + тултип недоступного
        состояния (§6.3: «Дождитесь окончания синхронизации»)."""
        if not hasattr(self, "profile_import_btn"):
            return
        busy = self._profile_busy()
        self.profile_import_btn.setEnabled(not busy)
        self.profile_import_btn.setToolTip(
            PROFILE_IMPORT_TIP_BUSY if busy else PROFILE_IMPORT_TIP)

    def _on_profile_export_clicked(self):
        """Экспорт (§6.1): диалог getSaveFileName с фильтром «Архив (*.zip)»
        и дефолтным именем EDTraderExport_<timestamp>.zip; пустой путь =
        отмена → no-op (статус-метка группы НЕ меняется). Тяжёлая работа —
        воркер QThreadPool; индикатор _activity_start/_activity_finish в
        обоих финалах; 0 вызовов autostart и 0 записей в реестр."""
        if getattr(self, "_profile_transfer_running", False):
            return
        path, _flt = QFileDialog.getSaveFileName(
            self, "Сохранить настройки и кэш…",
            str(Path.home() / profile_transfer.default_export_filename()),
            "Архив (*.zip)")
        if not path:
            return  # отмена — no-op
        self._profile_transfer_running = True
        self.profile_export_btn.setEnabled(False)
        self.profile_import_btn.setEnabled(False)
        self._activity_start("profile_transfer",
                             "Экспорт настроек и кэша…")
        self.profile_transfer_status.setText(
            "Экспортирую настройки и кэш в %s…" % path)
        from PySide6.QtCore import QThreadPool
        w = ProfileTransferWorker("export", profile_root=user_data_root(),
                                  zip_path=Path(path))
        w.finished.connect(self._on_profile_transfer_finished)
        self._active_workers.append(w)
        w.finished.connect(lambda *a: self._active_workers.remove(w))
        QThreadPool.globalInstance().start(w)

    def _on_profile_import_clicked(self):
        """Импорт (§6.1/§6.3): busy-проверка → getOpenFileName с фильтром
        «Архив (*.zip);Все файлы (*)»; пустой путь = отмена → no-op;
        не-zip → «Выберите архив экспорта». Проверка пакета — воркер
        QThreadPool; предпросмотр и подтверждение — UI-поток (модалки
        QMessageBox мокаются в тестах). ЖЕЛЕЗНОЕ правило (§6.5): ни экспорт,
        ни импорт НЕ вызывают autostart.enable()/disable() и не трогают
        реестр автозапуска этого ПК — он не меняется."""
        if getattr(self, "_profile_transfer_running", False):
            return
        if self._profile_busy():
            self.profile_transfer_status.setText(PROFILE_IMPORT_TIP_BUSY)
            return
        path, _flt = QFileDialog.getOpenFileName(
            self, "Выберите файл переноса…", "",
            "Архив (*.zip);Все файлы (*)")
        if not path:
            return  # отмена — no-op
        if not str(path).lower().endswith(".zip"):
            self.profile_transfer_status.setText("Выберите архив экспорта.")
            QMessageBox.warning(
                self, "Импорт настроек и кэша",
                "Выберите архив экспорта: выбранный файл не является "
                "ZIP-архивом.")
            return
        self._profile_transfer_running = True
        self.profile_export_btn.setEnabled(False)
        self.profile_import_btn.setEnabled(False)
        self._activity_start("profile_transfer",
                             "Проверка пакета переноса…")
        self.profile_transfer_status.setText("Проверяю пакет %s…" % path)
        from PySide6.QtCore import QThreadPool
        w = ProfileTransferWorker("validate", zip_path=Path(path))
        w.finished.connect(self._on_profile_transfer_finished)
        self._active_workers.append(w)
        w.finished.connect(lambda *a: self._active_workers.remove(w))
        QThreadPool.globalInstance().start(w)

    def _on_profile_transfer_finished(self, payload):
        """Оба финала переноса (успех/ошибка): разблокировка кнопок +
        _activity_finish — индикатор не висит (инструкция §1а.1)."""
        op = payload.get("op")
        self._profile_transfer_running = False
        self._activity_finish("profile_transfer")
        self.profile_export_btn.setEnabled(True)
        self._update_profile_import_enabled()
        if op == "export":
            if payload.get("ok"):
                self.profile_transfer_status.setText(
                    "Экспорт готов: %s" % payload.get("zip_path"))
                log.info("Перенос: экспорт готов — %s",
                         payload.get("zip_path"))
            else:
                err = payload.get("error") or "неизвестная ошибка"
                self.profile_transfer_status.setText(
                    "Экспорт не выполнен: %s" % err)
                log.warning("Перенос: экспорт не выполнен — %s", err)
                QMessageBox.warning(self, "Экспорт настроек и кэша",
                                    "Экспорт не выполнен: %s" % err)
        elif op == "validate":
            if not payload.get("ok"):
                err = payload.get("error") or "пакет не прошёл проверку"
                self.profile_transfer_status.setText(
                    "Импорт отклонён: %s" % err)
                log.warning("Перенос: импорт отклонён — %s", err)
                QMessageBox.warning(
                    self, "Импорт настроек и кэша",
                    "Пакет не прошёл проверку — профиль этого компьютера не "
                    "изменён.\n\n%s" % err)
                return
            info = payload.get("info")
            if not self._confirm_transfer_import(info):
                self.profile_transfer_status.setText(
                    "Импорт отменён — профиль не изменён.")
                return
            self._start_profile_import(info)
        elif op == "import":
            result = payload.get("result")
            if payload.get("ok") and result is not None \
                    and result.status == "ok":
                self._apply_profile_import(result)
            elif result is not None and result.status == "cancelled":
                self.profile_transfer_status.setText(
                    "Импорт отменён — профиль не изменён.")
            else:
                err = payload.get("error") or (
                    getattr(result, "error", None) or "неизвестная ошибка")
                self.profile_transfer_status.setText(
                    "Импорт не выполнен: %s" % err)
                log.error("Перенос: импорт не выполнен — %s", err)
                QMessageBox.warning(
                    self, "Импорт настроек и кэша",
                    "Импорт не выполнен — профиль приведён к полностью "
                    "старому состоянию (откат из резервной копии).\n\n%s"
                    % err)

    def _confirm_transfer_import(self, info) -> bool:
        """Предпросмотр (§6.3 п.2) + модальное подтверждение (§6.3 п.3).
        Возврат: True — импорт начинается; False («No» или закрытие) —
        импорт НЕ начинается (профиль не тронут). В тестах QMessageBox
        мокается (инструкция §1а.1)."""
        lines = [
            "Пакет: %s" % info.zip_path,
            "Создан: %s (UTC)" % (info.created_at or "—"),
            "Версия программы в пакете: %s" % (info.app_version or "—"),
            "",
            "Будет перенесено:",
        ]
        for f in info.files:
            lines.append("  • %s (%.1f МБ)" % (
                f.get("path"), (f.get("size_bytes") or 0) / 1048576.0))
        lines.append("Суммарный размер: %.1f МБ"
                     % (info.total_bytes / 1048576.0))
        lines += [
            "",
            "Внимание: импорт заменит систему игрока, станцию, корабль и трюм "
            "этого компьютера — пакет мог содержать позицию с другого "
            "компьютера. После импорта проверьте положение корабля и трюм.",
        ]
        if info.has_active_route:
            lines.append("Активный маршрут не переносится: он привязан к "
                         "игровой сессии исходного компьютера.")
        QMessageBox.information(
            self, "Перенос настроек и кэша — предпросмотр", "\n".join(lines))
        answer = QMessageBox.question(
            self, "Импорт настроек и кэша",
            "Заменить настройки и кэш этого компьютера пакетом? Перед "
            "заменой программа создаст резервную копию текущего профиля.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def _start_profile_import(self, info):
        """Импорт-воркер стартует ТОЛЬКО после подтверждения (§6.3 п.3).
        confirm=None в модуле: подтверждение уже получено в UI-потоке."""
        self._profile_transfer_running = True
        self.profile_export_btn.setEnabled(False)
        self.profile_import_btn.setEnabled(False)
        self._activity_start("profile_transfer",
                             "Импорт настроек и кэша…")
        self.profile_transfer_status.setText(
            "Импортирую пакет %s…" % info.zip_path)
        from PySide6.QtCore import QThreadPool
        w = ProfileTransferWorker("import", profile_root=user_data_root(),
                                  zip_path=Path(info.zip_path))
        w.finished.connect(self._on_profile_transfer_finished)
        self._active_workers.append(w)
        w.finished.connect(lambda *a: self._active_workers.remove(w))
        QThreadPool.globalInstance().start(w)

    def _apply_profile_import(self, result):
        """После успешного импорта (§6.3 п.6, §6.4, §6.5): перечитать
        настройки → заменить объект в окне → перезаполнить контролы под
        _loading_filters; сбросить in-memory кэш региона; привести чекбокс
        автозапуска к реальному реестру ЭТОГО ПК (autostart.is_enabled() в
        try/except — 0 ЗАПИСЕЙ в реестр); сбросить трекер (модуль уже сбросил
        active_route в None — §6.4)."""
        s, warnings = load_settings()
        self._settings = s
        self._loading_filters = True
        try:
            self._load_filters()
            # _load_filters снимает флаг в своём конце — возводим обратно для
            # перезаполнения вкладки «Настройки» (программная установка не
            # должна сработать как ручная правка пользователя).
            self._loading_filters = True
            self._load_settings_tab()
        finally:
            self._loading_filters = False
        self._last_region = None
        self._update_region_cache_label()
        self._update_economy_mode_label()
        # Вердикт 05 §4.3 п.3: импорт профиля мог сменить economy_mode —
        # состояние явных сетевых кнопок пересчитать.
        self._update_network_buttons_enabled()
        self._refresh_sync_tab()
        self._update_bg_status()
        self._push_region_planner_context()
        # §6.5: чекбокс автозапуска — фактическое состояние реестра этого ПК.
        # Только ЧТЕНИЕ (is_enabled); запись в реестр запрещена импортом.
        try:
            enabled = bool(autostart.is_enabled())
        except Exception:  # noqa: BLE001 — реестр недоступен: не ломаем окно
            enabled = None
        if enabled is not None:
            self._settings.autostart_with_windows = enabled
            self.set_autostart_chk.blockSignals(True)
            self.set_autostart_chk.setChecked(enabled)
            self.set_autostart_chk.blockSignals(False)
        # §6.4: активный маршрут сброшен модулем — панель трекера сброса.
        self._route_tracker = None
        self._update_route_panel()
        status = "Импорт выполнен. Проверьте позицию и корабль."
        if enabled is not None:
            status += " Автозапуск на этом ПК управляется локально в Настройках."
        self.profile_transfer_status.setText(status)
        if warnings:
            log.warning("Перенос: настройки импортированы с предупреждениями: %s",
                        warnings)
        log.info("Перенос: импорт выполнен — резервная копия: %s",
                 result.backup_dir)

    # ------------------------------------ «Где купить» и «Оснащение (фит)»

    def _equip_catalog(self) -> dict:
        empty = {"ships": [], "modules": [], "edid_map": {}, "systems_xyz": {}}
        cached = getattr(self, "_equip_cat_cache", None)
        if cached is not None and cached.get("modules") is not None:
            return cached
        if self._data is None or not hasattr(self._data, "get_equipment_catalog"):
            return empty
        try:
            cat = self._data.get_equipment_catalog()
            if isinstance(cat, dict) and cat.get("ships") is not None:
                self._attach_rarity_marks(cat)
                self._equip_cat_cache = cat
                return cat
        except Exception as exc:  # noqa: BLE001 — FakeDataLayer/старая БД не роняют окно
            log.warning("Каталог кораблей/модулей недоступен: %s", exc)
        return empty

    def _eq_rarity_marks(self) -> dict:
        """FIX-4 (D4 вердикта 2026-12-28): метки редкости модулей {symbol.lower():
        [метки]} из ed.db (powerplay/pp, entitlement fdev_outfitting, extra.ship,
        preEngineered). Пустой словарь при недоступной БД — поиск не ломается."""
        cached = getattr(self, "_eq_rarity_cache", None)
        if cached is not None:
            return cached
        db_path = getattr(self._data, "db_path", None) if self._data is not None else None
        marks = {}
        if db_path is not None:
            try:
                marks = equipment_engine.rarity_marks_by_symbol(db_path)
            except Exception as exc:  # noqa: BLE001
                log.warning("Метки редкости модулей не загружены: %s", exc)
        self._eq_rarity_cache = marks
        return marks

    def _attach_rarity_marks(self, cat: dict):
        """Обогатить записи модулей каталога метками редкости (in-memory; ed.db
        только читается). Вызывается один раз на кэш каталога."""
        if cat.get("_rarity_attached"):
            return
        marks = self._eq_rarity_marks()
        if marks:
            for m in cat.get("modules") or []:
                mk = marks.get(str(m.get("symbol") or "").lower())
                if mk:
                    m["rarity_marks"] = mk
        cat["_rarity_attached"] = True

    def _equip_cost_maps(self) -> tuple[dict, dict]:
        cat = self._equip_catalog()
        cm_mod = {str(m["symbol"]).lower(): int(m["cost"]) for m in cat.get("modules") or []}
        cm_ship = {cache_db.ship_compact_key(s["name"]): int(s.get("retail_cost_cr") or 0)
                   for s in cat.get("ships") or [] if s.get("name")}
        return cm_mod, cm_ship

    def _eq_make_table(self, headers: list[str], widths: list[int]) -> QTableWidget:
        tbl = QTableWidget()
        tbl.setColumnCount(len(headers))
        tbl.setHorizontalHeaderLabels(headers)
        tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        tbl.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        tbl.setAlternatingRowColors(True)
        tbl.setSortingEnabled(False)
        hdr = tbl.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hdr.setStretchLastSection(False)
        hdr.setSectionsMovable(False)
        for c, w in enumerate(widths):
            tbl.setColumnWidth(c, w)
        tbl.verticalHeader().setVisible(False)
        return tbl

    @staticmethod
    def _fmt_cr(v) -> str:
        if not isinstance(v, (int, float)) or v is None:
            return "—"
        return "{:,}".format(int(round(v))).replace(",", " ") + " CR"

    def _eq_fill_anchor_combo(self, combo: QComboBox):
        if combo is None:
            return
        cur = combo.currentText().strip()
        names = []
        if self._data is not None:
            try:
                names = [s.name for s in self._data.get_systems()]
            except Exception:  # noqa: BLE001
                names = []
        ps = (self._settings.player_system or "").strip()
        for extra in (ps, cur):
            if extra and extra not in names:
                names.append(extra)
        default = cur or ps or (names[0] if names else "")
        combo.blockSignals(True)
        combo.clear()
        combo.addItems(names)
        if default:
            combo.setCurrentText(default)
        combo.blockSignals(False)

    def _refresh_eq_anchor_items(self):
        self._eq_fill_anchor_combo(getattr(self, "eq_anchor_combo", None))
        self._eq_refresh_pad_label()

    def _refresh_ft_anchor_items(self):
        self._eq_fill_anchor_combo(getattr(self, "ft_anchor_combo", None))

    def _eq_user_pad(self) -> str | None:
        want = (self._settings.ship_name or "").strip().lower()
        for s in self._equip_catalog().get("ships") or []:
            if str(s.get("name") or "").strip().lower() == want:
                return s.get("pad_size")
        return None

    def _eq_refresh_pad_label(self):
        chk = getattr(self, "eq_pad_chk", None)
        if chk is None:
            return
        pad = self._eq_user_pad()
        chk.setText("Пад под корабль настроек (%s)" % ("нужен пад " + pad if pad else "пад неизвестен"))

    def _eq_anchor_from_journal(self):
        loc = journal_tracker.read_current_location()
        sname = str((loc or {}).get("system") or "").strip()
        if not sname:
            self.eq_status_label.setText("Журнал игры не найден или не содержит положения — введите систему вручную.")
            return
        self.eq_anchor_combo.setCurrentText(sname)
        self.eq_status_label.setText("Точка отсчёта взята из журнала игры: %s (сеть не использовалась)." % sname)

    def _eq_anchor_from_settings(self):
        ps = (self._settings.player_system or "").strip() or "Sol"
        self.eq_anchor_combo.setCurrentText(ps)
        self.eq_status_label.setText("Точка отсчёта взята из настроек: %s." % ps)

    def _ft_anchor_from_journal(self):
        loc = journal_tracker.read_current_location()
        sname = str((loc or {}).get("system") or "").strip()
        if not sname:
            self.ft_plan_status_label.setText("Журнал игры не найден — введите систему отсчёта покупок вручную.")
            return
        self.ft_anchor_combo.setCurrentText(sname)
        self.ft_plan_status_label.setText("Точка покупок взята из журнала игры: %s." % sname)

    def _ft_default_anchor_from_journal(self):
        """F-JT-3 (волна 3): дефолтная точка отсчёта плана закупки — позиция
        из журнала игры (если есть). Нет журнала — остаётся настройка
        player_system, подсказка честная (поиск идёт по этой системе)."""
        try:
            loc = journal_tracker.read_current_location()
        except Exception:  # noqa: BLE001 — журнал недоступен не роняет вкладку
            loc = None
        sname = str((loc or {}).get("system") or "").strip()
        if sname:
            self.ft_anchor_combo.setCurrentText(sname)
            self.ft_plan_status_label.setText(
                self.ft_plan_status_label.text()
                + "\nТочка покупок: позиция из журнала «%s»." % sname)
        else:
            preset = str(getattr(self._settings, "player_system", "") or "").strip()
            self.ft_plan_status_label.setText(
                self.ft_plan_status_label.text()
                + ("\nЖурнал не найден — точка отсчёта из настроек «%s», "
                   "поиск идёт по этой системе." % preset if preset
                   else "\nЖурнал не найден и настройка системы пуста — "
                        "укажите систему отсчёта покупок."))

    def _ft_loadout_basis_clicked(self):
        """Пункт 2 (волна 4, P1 №2, семантика (a)): «Мой корабль: подтянуть
        Loadout» — basis фита из установленного Loadout журнала игры
        (app/loadout_fit.py). Пресет НЕ меняется; комбо корабля переключается
        на корабль журнала; ok=False — честное сообщение, UI не трогаем."""
        pk = self.ft_preset_combo.currentData() or "laser_mining"
        include_keys = {k for k, cb in self.ft_item_checks.items()
                        if cb.isChecked()}
        fill_cargo = self.ft_fill_cargo_chk.isChecked()
        ship_sym = self.ft_ship_combo.currentData()
        try:
            res = loadout_fit.build_loadout_basis(
                ship_symbol=ship_sym, preset_key=pk,
                fill_cargo=fill_cargo, include_keys=include_keys)
        except Exception as exc:  # noqa: BLE001 — сбой не роняет вкладку
            log.exception("loadout_fit.build_loadout_basis: ошибка")
            QMessageBox.information(
                self, "Мой корабль: подтянуть Loadout",
                "Не удалось построить basis по Loadout журнала: %s" % exc)
            return
        if not res.get("ok"):
            QMessageBox.information(
                self, "Мой корабль: подтянуть Loadout",
                res.get("message") or loadout_fit.NO_LOADOUT_MESSAGE)
            return
        lines = [res.get("summary") or "", res.get("message") or ""]
        # Комбо корабля — на корабль журнала (таблица пересоберётся сама)
        jship = str(res.get("ship_symbol") or "").strip().lower()
        idx = self.ft_ship_combo.findData(jship)
        if idx >= 0:
            if self.ft_ship_combo.currentIndex() != idx:
                self.ft_ship_combo.setCurrentIndex(idx)
            lines.append("Комбо «Корабль» переключено на корабль журнала: %s."
                         % (res.get("ship_name") or jship))
        else:
            lines.append("Корабль журнала (%s) не найден в комбо «Корабль» — "
                         "выберите его вручную; таблица не пересобиралась."
                         % jship)
        ship_mismatch = [m for m in res.get("mismatches") or []
                         if m.get("kind") == "ship"]
        for m in ship_mismatch:
            lines.append("Сверка кораблей: %s" % m.get("reason"))
        mod_mism = [m for m in res.get("mismatches") or []
                    if m.get("kind") != "ship"]
        if mod_mism:
            lines.append("Установленные модули вне раскладки пресета (%d):"
                         % len(mod_mism))
            for m in mod_mism[:8]:
                lines.append("  • %s (%s): %s" % (m.get("name") or m.get("symbol"),
                                                 m.get("symbol") or "—",
                                                 m.get("reason") or ""))
            if len(mod_mism) > 8:
                lines.append("  • …и ещё %d" % (len(mod_mism) - 8))
        for w in res.get("warnings") or []:
            lines.append(str(w))
        lines = [x for x in lines if x]
        self.ft_loadout_label.setText("\n".join(lines))
        self.ft_loadout_label.setVisible(bool(lines))
        log.info("Loadout-basis: %s", res.get("summary"))

    def _refresh_eq_db_label(self):
        lbl = getattr(self, "eq_db_label", None)
        if lbl is None:
            return
        try:
            st = cache_db.equip_stats(sync_service.local_cache_db_path())
            lbl.setText(
                "Локальная БД наличия (local_cache.db): станций с услугами — %d в %d системах; "
                "записей модулей — %d, записей кораблей — %d. Хранится отдельно от базы данных программы и переживает её сборки."
                % (st["stations"], st["systems"], st["module_rows"], st["ship_rows"]))
        except Exception as exc:  # noqa: BLE001
            lbl.setText("Локальная БД наличия (local_cache.db) недоступна: %s" % exc)

    def _on_eq_kind_changed(self, *_args):
        is_mod = self.eq_kind_combo.currentData() != "ship"
        for w in (self.eq_module_lbl, self.eq_module_combo, self.eq_any_variant_chk):
            w.setVisible(is_mod)
        for w in (self.eq_ship_lbl, self.eq_ship_combo):
            w.setVisible(not is_mod)

    def _eq_selected_module(self) -> dict | None:
        cb = self.eq_module_combo
        txt = cb.currentText()
        idx = cb.findText(txt, Qt.MatchFlag.MatchExactly)
        if idx >= 0 and isinstance(cb.itemData(idx), dict):
            return cb.itemData(idx)
        if 0 <= cb.currentIndex() < cb.count() and cb.itemText(cb.currentIndex()) == txt \
                and isinstance(cb.itemData(cb.currentIndex()), dict):
            return cb.itemData(cb.currentIndex())
        return None

    def _build_equip_tab(self):
        self._eq_results = []
        self._eq_sort_col = 4
        self._eq_sort_order = Qt.Order.AscendingOrder if hasattr(Qt, "Order") else Qt.AscendingOrder
        self._eq_running = False
        self._equip_worker_origin = "equip"
        self._equip_cat_cache = None

        page = QWidget()
        root = QVBoxLayout(page)
        # Этап 08 (U5-8): единые константы отступов
        root.setContentsMargins(GROUP_MARGIN, GROUP_MARGIN, GROUP_MARGIN,
                                GROUP_MARGIN)
        root.setSpacing(GROUP_SPACING)

        grp = QGroupBox("Наличие кораблей (верфь) и модулей (оснащение) — вкладка «Где купить»")
        g = QVBoxLayout(grp)
        g.setSpacing(GROUP_SPACING)

        r1 = QHBoxLayout()
        r1.addWidget(QLabel("Искать:"))
        self.eq_kind_combo = QComboBox()
        self.eq_kind_combo.addItem("Модуль (Outfitting)", "module")
        self.eq_kind_combo.addItem("Корабль (Shipyard)", "ship")
        self.eq_kind_combo.setToolTip("Что ищем: конкретный модуль на рынке оснащения станции или корабль в верфи.")
        r1.addWidget(self.eq_kind_combo)
        self.eq_module_lbl = QLabel("Модуль:")
        r1.addWidget(self.eq_module_lbl)
        self.eq_module_combo = QComboBox()
        self.eq_module_combo.setEditable(True)
        self.eq_module_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.eq_module_combo.setMinimumWidth(300)
        self.eq_module_combo.setToolTip(
            "Выберите модуль из списка: формат «EN название [класс рейтинг] — русская категория». "
            "Поиск идёт по точному системному коду модуля (symbol), поэтому турель не подменится "
            "фиксированной версией. Ручной текст вне списка не ищется. Поиск подсказки — по части названия. "
            "Модули с ограничением покупки помечены в подписи: «Powerplay», «доступ по entitlement: …», "
            "«только корабль: …», «преинженерный/CG» (ограничения берутся из "
            "локального каталога).")
        cat = self._equip_catalog()
        for m in cat.get("modules") or []:
            self.eq_module_combo.addItem(equipment_engine.module_label(m), m)
        if self.eq_module_combo.completer() is not None:
            self.eq_module_combo.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        default_ml = self.eq_module_combo.findText(
            "Mining Laser [1 D] — Добыча: лазер", Qt.MatchFlag.MatchExactly)
        ml_idx = -1
        for i in range(self.eq_module_combo.count()):
            d = self.eq_module_combo.itemData(i)
            if isinstance(d, dict) and d.get("name") == "Mining Laser" and d.get("cls") == 1 and d.get("mount") == "F":
                ml_idx = i
                break
        if ml_idx >= 0:
            self.eq_module_combo.setCurrentIndex(ml_idx)
        self.eq_module_combo.setToolTip(self.eq_module_combo.toolTip())
        r1.addWidget(self.eq_module_combo, 1)
        self.eq_any_variant_chk = QCheckBox("Любой класс/рейтинг этого названия")
        self.eq_any_variant_chk.setToolTip(
            "По умолчанию выключено: ищется ТОЛЬКО точный выбранный модуль (его класс, рейтинг, крепление). "
            "Включите — и программа покажет станции, где продаётся такое название модуля любого класса и рейтинга.")
        r1.addWidget(self.eq_any_variant_chk)
        self.eq_ship_lbl = QLabel("Корабль:")
        r1.addWidget(self.eq_ship_lbl)
        self.eq_ship_combo = QComboBox()
        self.eq_ship_combo.setMinimumWidth(210)
        self.eq_ship_combo.setToolTip(
            "Модель корабля для поиска в верфях (Shipyard). Совпадение строгое: «Python» не найдёт «Python Mk II» "
            "и наоборот. ARX/пакетные эксклюзивы, если их нет в верфях за CR, просто не найдутся.")
        for s in cat.get("ships") or []:
            self.eq_ship_combo.addItem(s["name"], s)
        r1.addWidget(self.eq_ship_combo, 1)
        g.addLayout(r1)

        r2 = QHBoxLayout()
        # Этап 08 (T3/U3-3): единое имя сущности на всех вкладках —
        # «Система-якорь» (было «Система-точка:» — третий вариант лейбла)
        _eq_anchor_lbl = QLabel("Система-якорь:")
        _eq_anchor_lbl.setToolTip(
            "Система-якорь — точка отсчёта поиска: система игрока из журнала "
            "или выбранная вручную")
        r2.addWidget(_eq_anchor_lbl)
        self.eq_anchor_combo = QComboBox()
        self.eq_anchor_combo.setEditable(True)
        self.eq_anchor_combo.setToolTip(
            "Система-якорь — точка отсчёта расстояний до станций. Выберите из "
            "списка, нажмите «Из игры» для фактической системы или «Из "
            "настроек». Координаты системы для сферы берутся из локальной БД.")
        r2.addWidget(self.eq_anchor_combo, 1)
        self.eq_from_journal_btn = QPushButton("Из игры")
        self.eq_from_journal_btn.setToolTip("Подставить систему вашего фактического положения из журнала игры (без сети).")
        self.eq_from_journal_btn.clicked.connect(self._eq_anchor_from_journal)
        r2.addWidget(self.eq_from_journal_btn)
        self.eq_from_settings_btn = QPushButton("Из настроек")
        self.eq_from_settings_btn.setToolTip("Подставить систему игрока из вкладки «Настройки».")
        self.eq_from_settings_btn.clicked.connect(self._eq_anchor_from_settings)
        r2.addWidget(self.eq_from_settings_btn)
        self.eq_only_system_chk = QCheckBox("Только система якоря")
        self.eq_only_system_chk.setToolTip(
            "Искать станции СТРОГО внутри системы-якоря (поле «Радиус» при "
            "этом отключается). Полезно для быстрой проверки «что продаётся "
            "прямо здесь».")
        r2.addWidget(self.eq_only_system_chk)
        r2.addWidget(QLabel("Радиус:"))
        self.eq_radius_spin = QSpinBox()
        self.eq_radius_spin.setRange(1, 300)
        self.eq_radius_spin.setValue(20)
        self.eq_radius_spin.setSuffix(" ly")
        self.eq_radius_spin.setToolTip(
            "Радиус сферы вокруг системы-якоря, световых лет. Синхронизация "
            "сохраняет ВСЕ станции с услугами этого охвата в local_cache.db, "
            "поэтому следующий поиск по уже скачанному региону идёт без сети.")
        self.eq_only_system_chk.toggled.connect(
            lambda checked: self.eq_radius_spin.setEnabled(not checked))
        r2.addWidget(self.eq_radius_spin)
        g.addLayout(r2)

        r3 = QHBoxLayout()
        r3.addWidget(QLabel("Макс. прыжков:"))
        self.eq_max_jumps_spin = QSpinBox()
        self.eq_max_jumps_spin.setRange(0, 30)
        self.eq_max_jumps_spin.setSpecialValueText("без лимита")
        self.eq_max_jumps_spin.setSuffix(" пр.")
        self.eq_max_jumps_spin.setToolTip(
            "0 = без ограничения. Иначе отсекает станции дальше N прыжков. Число прыжков — [ОЦЕНКА]: "
            "минимум перелётов между системами охвата при эффективной дальности прыжка из настроек "
            "(с учётом резерва на трюм). Пермиты систем в этом расчёте не проверяются.")
        r3.addWidget(self.eq_max_jumps_spin)
        r3.addWidget(QLabel("Макс. от звезды:"))
        self.eq_max_ls_spin = QSpinBox()
        self.eq_max_ls_spin.setRange(0, 500000)
        self.eq_max_ls_spin.setSingleStep(500)
        self.eq_max_ls_spin.setSpecialValueText("без лимита LS")
        self.eq_max_ls_spin.setSuffix(" LS")
        self.eq_max_ls_spin.setToolTip(
            "Максимальное удаление станции от точки выхода из гиперпрыжка, световых секунд. 0 = без ограничения. "
            "Станции, у которых удаление LS неизвестно, при включённом фильтре не показываются (счётчик в статусе).")
        r3.addWidget(self.eq_max_ls_spin)
        self.eq_pad_chk = QCheckBox("Пад под корабль настроек")
        self.eq_pad_chk.setToolTip(
            "Показывать только станции, где максимальная посадочная площадка НЕ МЕНЬШЕ пада корабля, "
            "выбранного в настройках. Размер пада берётся из локального каталога кораблей, пады станции — из данных Spansh.")
        r3.addWidget(self.eq_pad_chk)
        r3.addStretch(1)
        g.addLayout(r3)

        r4 = QHBoxLayout()
        self.eq_db_btn = QPushButton("Найти в БД (без сети)")
        # Этап 08 (U5-5): primary-кнопка экрана «Где купить»
        self.eq_db_btn.setObjectName("primaryEquipBtn")
        self.eq_db_btn.setStyleSheet(_primary_btn_style())
        self.eq_db_btn.setToolTip(
            "Мгновенный поиск ТОЛЬКО по уже сохранённым в local_cache.db данным — сеть и подпроцессы не вызываются. "
            "Если база региона ещё пуста, кнопка честно предложит выполнить синхронизацию.")
        self.eq_db_btn.clicked.connect(self.run_equip_db_search)
        r4.addWidget(self.eq_db_btn)
        self.eq_sync_btn = QPushButton("Синхронизировать регион и найти")
        # UXP-4 (вердикт 08 §4): дословно — без пути .py и snake_case-полей.
        self.eq_sync_btn.setToolTip(
            "Запускает отдельный процесс синхронизации: скачивает с Spansh "
            "станции с модульными и корабельными верфями в выбранном радиусе, "
            "сохраняет в локальный кэш (с датами обновления источника) и сразу "
            "выполняет поиск. Если свежий охват (<24 ч) уже в кэше — сеть не "
            "вызывается.")
        self.eq_sync_btn.clicked.connect(lambda: self.sync_equipment_and_search(False))
        r4.addWidget(self.eq_sync_btn)
        # Этап 08 (T11/U3-11): единое имя действия с вкладкой «Синхронизация»
        self.eq_force_btn = QPushButton("Обновить принудительно")
        self.eq_force_btn.setToolTip(
            "Обходит свежий охват <24 ч и файловый кэш скрипта: заново запрашивает Spansh прямо сейчас. "
            "Учтите: сами даты обновления магазина зависят от того, когда игроки посещали станцию — свежесть "
            "даты источника видна в колонке «Возраст данных».")
        self.eq_force_btn.clicked.connect(lambda: self.sync_equipment_and_search(True))
        r4.addWidget(self.eq_force_btn)
        self.eq_import_game_btn = QPushButton("Импорт из файлов игры")
        self.eq_import_game_btn.setToolTip(
            "БЕЗ сети читает Outfitting.json и Shipyard.json из папки журнала игры и записывает их в local_cache.db "
            "с НАСТОЯЩИМИ ценами покупки (BuyPrice/ShipPrice) и точным временем снимка файла. Это самый точный способ "
            "зафиксировать магазин текущей станции: откройте Outfitting или верфь в игре, затем нажмите эту кнопку. "
            "Два файла могут быть от разных станций — они записываются независимо, каждый на свою станцию.")
        self.eq_import_game_btn.clicked.connect(self.import_equipment_from_game)
        r4.addWidget(self.eq_import_game_btn)
        r4.addStretch(1)
        g.addLayout(r4)
        root.addWidget(grp)

        self.eq_db_label = QLabel("")
        self.eq_db_label.setWordWrap(True)
        self.eq_db_label.setStyleSheet(_muted_style())
        root.addWidget(self.eq_db_label)
        self.eq_status_label = QLabel("Выберите модуль/корабль и точку отсчёта. Для первого поиска в новом регионе "
                                      "нажмите «Синхронизировать регион и найти» — дальше поиск идёт из локальной БД.")
        self.eq_status_label.setWordWrap(True)
        self.eq_status_label.setStyleSheet(_accent_style())
        root.addWidget(self.eq_status_label)

        # Этап 08 (U1-1): колонка 2 «Система» 125→150 (элидирование без тултипа)
        self.eq_table = self._eq_make_table(
            ["Модуль / корабль", "Станция", "Система", "Тело / планета", "ly от точки",
             "Прыжки (оц.)", "LS от звезды", "Цена", "Тип цены", "Пад", "Возраст данных", "Источник"],
            [260, 165, 150, 120, 85, 85, 90, 115, 95, 55, 125, 95])
        self.eq_table.setToolTip(
            "Двойной клик по строке — полные детали цены, дат и источника. Ширина колонок тянется мышью "
            "и запоминается. Клик по заголовку сортирует таблицу.")
        self.eq_table.horizontalHeader().sectionClicked.connect(self._on_eq_header_clicked)
        self.eq_table.cellDoubleClicked.connect(lambda row, _c: self._open_eq_details(row))
        root.addWidget(self.eq_table, 1)

        rb = QHBoxLayout()
        # N-5 (вердикт 08 §7.2): единое имя с «Детали выбранной строки»;
        # добычное «Детали выбранного места» НЕ трогается.
        self.eq_details_btn = QPushButton("Детали выбранной строки")
        self.eq_details_btn.setToolTip("Открыть подробную карточку станции, цены, площадок и дат обновления выбранной строки.")
        self.eq_details_btn.clicked.connect(lambda: self._open_eq_details(None))
        rb.addWidget(self.eq_details_btn)
        self.eq_copy_btn = QPushButton("Копировать систему для карты галактики")
        self.eq_copy_btn.setToolTip(
            "Копирует в буфер обмена ТОЛЬКО название системы выбранной строки — удобно вставить (Ctrl+V) "
            "в строку поиска карты галактики в игре. Название станции смотрите рядом в таблице/деталях.")
        self.eq_copy_btn.clicked.connect(self._copy_eq_selected)
        rb.addWidget(self.eq_copy_btn)
        hint = QLabel("Честная оговорка: наличие и время в базе — отчёты игроков через Spansh/файлы вашей игры; "
                      "пермиты на вход в системы программа не проверяет.")
        hint.setStyleSheet(_muted_style())
        hint.setWordWrap(True)
        rb.addWidget(hint, 1)
        root.addLayout(rb)

        self.eq_ship_combo.currentIndexChanged.connect(self._on_eq_ship_picked)
        self.eq_kind_combo.currentIndexChanged.connect(self._on_eq_kind_changed)
        self._on_eq_kind_changed()
        self._refresh_eq_anchor_items()
        self._refresh_eq_db_label()
        self.equip_tab = page
        _ti = self.tabs.addTab(page, "Где купить")
        # N-10 (вердикт 08 §7.2): тултип вкладки дословно.
        self.tabs.setTabToolTip(_ti, "Где найти корабль или модуль: станции "
                                     "и верфи.")

    def _on_eq_ship_picked(self, _idx):
        pass

    def run_equip_db_search(self, *_args):
        kind = self.eq_kind_combo.currentData() or "module"
        anchor = self.eq_anchor_combo.currentText().strip()
        if not anchor:
            self.eq_status_label.setText("Укажите систему-точку отсчёта.")
            return []
        cat = self._equip_catalog()
        cm_mod, cm_ship = self._equip_cost_maps()
        only_sys = self.eq_only_system_chk.isChecked()
        radius = float(self.eq_radius_spin.value())
        max_j = self.eq_max_jumps_spin.value() or None
        max_ls = float(self.eq_max_ls_spin.value() or 0) or None
        pad_note = ""
        ship_pad = None
        if self.eq_pad_chk.isChecked():
            ship_pad = self._eq_user_pad()
            if ship_pad is None:
                pad_note = " (фильтр пада НЕ применён: размер пада корабля настроек не найден)"
        common = dict(anchor_name=anchor, anchor_xyz=cat.get("systems_xyz", {}).get(anchor.lower()),
                      radius_ly=radius, only_system=only_sys, max_jumps=max_j,
                      max_ls=max_ls, ship_pad=ship_pad,
                      jump_range_ly=effective_jump_range_ly(self._settings))
        db_path = sync_service.local_cache_db_path()
        if kind == "module":
            md = self._eq_selected_module()
            if md is None:
                self._eq_results = []
                self.eq_table.setRowCount(0)
                self.eq_status_label.setText(
                    "Выберите модуль именно из выпадающего списка — нужен его точный системный код. "
                    "Начните вводить английское название и кликните по подсказке.")
                return []
            any_var = self.eq_any_variant_chk.isChecked()
            res, meta = equipment_engine.search_availability(
                db_path, "module", symbol=None if any_var else md.get("symbol"),
                name=md.get("name"), any_variant=any_var, catalog_cost_by_symbol=cm_mod,
                rarity_by_symbol=self._eq_rarity_marks(), **common)
            what = md.get("name") + (" (любой класс/рейтинг)" if any_var else " (%s %s)" % (md.get("cls"), md.get("rating")))
        else:
            sd = self.eq_ship_combo.currentData()
            if not isinstance(sd, dict):
                self.eq_status_label.setText("Выберите модель корабля из списка.")
                return []
            res, meta = equipment_engine.search_availability(
                db_path, "ship", name=sd.get("name"), catalog_cost_by_ship=cm_ship, **common)
            what = sd.get("name")

        if meta.get("error"):
            self._eq_results = []
            self.eq_table.setRowCount(0)
            self.eq_status_label.setText(str(meta["error"]))
            return []
        self._eq_results = list(res)
        self._sort_eq_results()
        self._populate_eq_table()
        scope_txt = "только система «%s»" % anchor if only_sys else "радиус %g ly от «%s»" % (radius, anchor)
        # F-EQ-1 (волна 3): склонение счётных имён (plural — единый хелпер).
        # Этап 08 (T2/U3-2): после предлога «на» — ПРЕДЛОЖНЫЙ падеж
        # (stations_prep_phrase), порядок «найдено на N станциях: M позиций»
        # — грамматически корректный.
        msg = "«%s» — найдено на %s: %s (%s)%s." % (
            what, stations_prep_phrase(meta["stations_count"]),
            plural(meta["count"], "позиция", "позиции", "позиций"),
            scope_txt, pad_note)
        cut_parts = []
        if meta.get("ls_excluded"):
            cut_parts.append("дальше лимита LS: %d" % meta["ls_excluded"])
        if meta.get("unknown_ls_excluded"):
            cut_parts.append("без данных LS при лимите LS: %d" % meta["unknown_ls_excluded"])
        if meta.get("pad_excluded"):
            cut_parts.append("не подходит пад: %d" % meta["pad_excluded"])
        if meta.get("jumps_excluded"):
            cut_parts.append("дальше лимита прыжков: %d" % meta["jumps_excluded"])
        if cut_parts:
            msg += " Отфильтровано: " + ", ".join(cut_parts) + "."
        if max_j and not only_sys:
            msg += " Прыжки — [ОЦЕНКА] при эфф. дальности %.1f ly (по прямым, пермиты не проверяются)." % effective_jump_range_ly(self._settings)
        if meta["count"] == 0:
            st = cache_db.equip_stats(db_path)
            if st["stations"] == 0:
                msg += " В локальной БД наличия пока НЕТ станций — нажмите «Синхронизировать регион и найти» или «Импорт из файлов игры»."
            else:
                msg += (" В локальной БД есть %d станций, но под фильтры ничего не попало — проверьте охват "
                        "(возможно, регион ещё не синхронизировали), расширьте радиус, ослабьте фильтры "
                        "LS/прыжков/рейтинга или включите галочку «Любой класс/рейтинг этого названия» "
                        "сверху." % st["stations"])
        self.eq_status_label.setText(msg)
        self._refresh_eq_db_label()
        return self._eq_results

    def _sort_eq_results(self):
        col = self._eq_sort_col
        num_map = {4: "distance_ly", 5: "jumps", 6: "distance_ls", 7: "price", 10: "age_h"}
        str_map = {0: "item_label", 1: "station_name", 2: "system_name", 3: "body_name",
                   8: "price_kind", 9: "max_pad", 11: "data_source"}
        rev = self._eq_sort_order == Qt.DescendingOrder
        if col in num_map:
            k = num_map[col]
            self._eq_results.sort(key=lambda r: (r.get(k) is None, float(r.get(k) or 0)), reverse=rev)
        else:
            k = str_map.get(col, "item_label")
            self._eq_results.sort(key=lambda r: str(r.get(k) or "").lower(), reverse=rev)

    def _on_eq_header_clicked(self, col: int):
        if col == self._eq_sort_col:
            self._eq_sort_order = (Qt.DescendingOrder if self._eq_sort_order == Qt.AscendingOrder
                                   else Qt.AscendingOrder)
        else:
            self._eq_sort_col = col
            self._eq_sort_order = Qt.AscendingOrder
        self._sort_eq_results()
        self._populate_eq_table()

    def _populate_eq_table(self):
        t = self.eq_table
        t.setRowCount(len(self._eq_results))
        for i, r in enumerate(self._eq_results):
            if r.get("price_kind") == "arx" and r.get("price") is not None:
                price_txt = "{:,}".format(int(r["price"])).replace(",", " ") + " ARX"
            else:
                price_txt = self._fmt_cr(r.get("price")) if r.get("price") is not None else "—"
            pk_txt = {"station": "станция", "catalog": "каталог*", "unknown": "неизв.", "arx": "за ARX"}.get(r.get("price_kind"), "—")
            ls_txt = "%.0f" % r["distance_ls"] if r.get("distance_ls") is not None else "—"
            age_txt = r.get("age_text") or "нет даты"
            if r.get("stale"):
                age_txt += " [>30 дн.]"
            vals = [r.get("item_label") or "—", r.get("station_name") or "—",
                    r.get("system_name") or "—", r.get("body_name") or "—",
                    "%g" % r.get("distance_ly", 0),
                    str(r["jumps"]) if r.get("jumps") is not None else "—",
                    ls_txt, price_txt, pk_txt, r.get("max_pad") or "?",
                    age_txt, "Файл игры" if r.get("data_source") == "game_files" else "Spansh"]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                # Этап 08 (UXP-7, контур 2): нормализация тултипов ячеек.
                if c == 0:
                    it.setData(Qt.ItemDataRole.UserRole, i)
                    if r.get("rarity_marks"):
                        # FIX-4: плашка ограничения покупки — контрастная пара warn
                        set_item_tooltip(
                            it, str(r.get("item_label"))
                            + "\nОграничение покупки: " + "; ".join(r["rarity_marks"])
                            + ("\nСимвол: %s" % r.get("symbol") if r.get("symbol") else ""))
                        bg_c, fg_c = _cell_contrast_colors("warn")
                        it.setBackground(bg_c)
                        it.setForeground(fg_c)
                    else:
                        set_item_tooltip(
                            it, str(r.get("item_label")) + ("\nСимвол: %s" % r.get("symbol") if r.get("symbol") else ""))
                elif c == 7:
                    if r.get("price_kind") == "catalog":
                        set_item_tooltip(
                            it, "Цена на станции в данных отсутствует — показана КАТАЛОЖНАЯ цена из каталога модулей (*). "
                                "Реальная цена покупки в игре может отличаться.")
                    elif r.get("price_kind") == "arx":
                        set_item_tooltip(
                            it, "В Outfitting.json у позиции BuyPrice=0 и указана цена BuyMercCoinsPrice (ARX): "
                                "модуль продаётся за ARX, а НЕ за кредиты! Каталожные кредиты НЕ подставлены; "
                                "в расчёт бюджета плана закупки за кредиты позиция не включается.")
                    elif r.get("price_kind") == "station":
                        set_item_tooltip(
                            it, "Цена покупки игроком на этой станции из отчёта станции (Spansh или BuyPrice/ShipPrice файла игры).")
                elif c == 10:
                    # A2 (волна 3): к существующему тултипу — единая формулировка источника
                    set_item_tooltip(
                        it, "Основа возраста: %s\nВремя: %s\nСкачано в нашу БД: %s\n%s"
                        % (r.get("age_basis"), r.get("source_ts"), r.get("synced_at"),
                           AGE_TIP_DOWNLOAD))
                elif c in (1, 2, 3):
                    # Этап 08 (U1-1): Станция/Система/Тело — полный текст в
                    # тултипе (в узких колонках элидируются без него)
                    set_item_tooltip(it, str(val))
                elif c in (5, 6):
                    set_item_tooltip(
                        it, "Прыжки — [ОЦЕНКА] BFS по прямым расстояниям между системами охвата; LS — удаление от точки выхода.")
                if r.get("stale") and c == 10:
                    bg_c, fg_c = _cell_contrast_colors("warn")
                    it.setBackground(bg_c)
                    it.setForeground(fg_c)
                t.setItem(i, c, it)

    def _eq_item_for_row(self, row: int | None):
        if row is None:
            row = self.eq_table.currentRow()
            if row < 0 and self._eq_results:
                row = 0
        if row is None or row < 0 or row >= len(self._eq_results):
            return None
        it0 = self.eq_table.item(row, 0)
        idx = it0.data(Qt.ItemDataRole.UserRole) if it0 is not None else row
        if isinstance(idx, int) and 0 <= idx < len(self._eq_results):
            return self._eq_results[idx]
        return self._eq_results[row]

    def _eq_details_text(self, r: dict) -> str:
        price_l = {"station": "цена станции (подтверждённая отчётом/файлом)",
                   "catalog": "КАТАЛОЖНАЯ цена (цены станции в данных нет!)",
                   "unknown": "неизвестна",
                   "arx": "ЦЕНА В ARX (BuyPrice=0, предмет продаётся за BuyMercCoinsPrice — в кредитный бюджет не входит)"}.get(r.get("price_kind"), str(r.get("price_kind")))
        lines = [
            "Позиция: %s" % r.get("item_label"),
        ]
        if r.get("rarity_marks"):
            lines.append("Ограничение покупки: %s (метки редкости из каталога: Powerplay/entitlement/корабельная привязка/preEngineered)"
                         % "; ".join(r["rarity_marks"]))
        lines += [
            "Цена в таблице: %s (%s)" % (self._fmt_cr(r.get("price")), price_l),
            "Цена в данных станции: %s | каталожная из БД: %s" % (self._fmt_cr(r.get("station_price")), self._fmt_cr(r.get("catalog_price"))),
            "",
            "Станция: %s" % r.get("station_name"),
            "Система: %s" % r.get("system_name"),
            "Тело / планета: %s" % (r.get("body_name") or "не указано в данных"),
            "Тип станции: %s" % (r.get("station_type") or "не указан"),
            "Площадки: L=%s, M=%s, S=%s (макс. пад: %s)" % (r.get("large_pads"), r.get("medium_pads"), r.get("small_pads"), r.get("max_pad") or "неизвестно"),
            "",
            "Расстояние до системы от точки отсчёта: %.2f ly" % float(r.get("distance_ly") or 0),
            "Оценка прыжков [ОЦЕНКА]: %s (по прямым между системами охвата, пермиты не учтены)" % (str(r["jumps"]) if r.get("jumps") is not None else "недостижима в пределах сферы/дальности"),
            "Удаление станции от звезды прибытия: %s LS" % ("%.0f" % r["distance_ls"] if r.get("distance_ls") is not None else "неизвестно"),
            "",
            "Возраст показанного срока: %s (%.1f ч)" % (r.get("age_text"), r.get("age_h") or 0.0),
            "Основа срока: %s" % r.get("age_basis"),
            "Метка времени источника (сырая): %s" % (r.get("source_ts") or "—"),
            "Когда скачано в нашу локальную БД: %s" % (r.get("synced_at") or "—"),
            "Источник записи: %s" % ("локальные файлы игры (Outfitting.json / Shipyard.json)" if r.get("data_source") == "game_files" else "Spansh (отчёты игроков EDDN/EDMC)"),
        ]
        if r.get("stale"):
            lines.append("ПОМЕТКА: данные старше 30 суток (эвристика) — состав и цену стоит перепроверить в игре.")
        lines += [
            "",
            "Важно: наличие на станциях — краудсорс (отчёты игроков, когда они там бывали) или снимок файла игры. "
            "При визите в игру сверяйте с реальным экраном магазина. Нужен ли пермит для входа в систему — "
            "программа по этим данным не проверяет (GAPS ED-26).",
        ]
        return "\n".join(lines)

    def _open_eq_details(self, row=None):
        r = self._eq_item_for_row(row)
        if r is None:
            self.eq_status_label.setText("Выберите строку таблицы — деталей пока нет.")
            return
        _show_text_dialog(self, "Детали наличия — %s" % r.get("station_name"), self._eq_details_text(r))

    def _copy_eq_selected(self):
        r = self._eq_item_for_row(None)
        if r is None:
            self.eq_status_label.setText("Выберите строку таблицы для копирования системы.")
            return
        QGuiApplication.clipboard().setText(str(r.get("system_name") or ""))
        self.eq_status_label.setText("Скопирована система «%s» в буфер обмена (вставьте в карту галактики). Станция покупки: %s."
                                    % (r.get("system_name"), r.get("station_name")))

    def sync_equipment_and_search(self, refresh: bool = False):
        if self._eq_running:
            self.eq_status_label.setText("Синхронизация наличия уже выполняется — дождитесь завершения.")
            return
        anchor = self.eq_anchor_combo.currentText().strip()
        if not anchor:
            self.eq_status_label.setText("Укажите систему-точку отсчёта для синхронизации.")
            return
        radius = float(self.eq_radius_spin.value())
        only_sys = self.eq_only_system_chk.isChecked()
        self._eq_running = True
        self._equip_worker_origin = "equip"
        for b in (self.eq_sync_btn, self.eq_force_btn, self.eq_db_btn):
            b.setEnabled(False)
        self._activity_start(
            "equip",
            "Синхронизация наличия станций от «%s»… оценка ~1–2 мин" % anchor)
        self.eq_status_label.setText(
            "Синхронизация наличия станций от «%s» (%s)%s через sync-подпроцесс… Если в local_cache.db есть "
            "свежий охват (<24 ч), сеть не вызывается." % (anchor, "только эта система" if only_sys else "радиус %g ly" % radius,
                                                        " [принудительно]" if refresh else ""))
        from PySide6.QtCore import QThreadPool
        w = EquipWorker(anchor, radius, only_system=only_sys, refresh=refresh)
        w.finished.connect(self._on_equip_sync_finished)
        self._active_workers.append(w)
        w.finished.connect(lambda *a: self._active_workers.remove(w))
        QThreadPool.globalInstance().start(w)

    def _on_equip_sync_finished(self, result):
        self._activity_finish("equip")
        self._eq_running = False
        for b in (getattr(self, "eq_sync_btn", None), getattr(self, "eq_force_btn", None), getattr(self, "eq_db_btn", None),
                  getattr(self, "ft_sync_plan_btn", None), getattr(self, "ft_db_plan_btn", None)):
            if b is not None:
                b.setEnabled(True)
        origin = getattr(self, "_equip_worker_origin", "equip")
        status = (result or {}).get("status", "error")
        detail = (result or {}).get("detail") or ""
        if status == "error" or not (result or {}).get("data"):
            msg = "Ошибка синхронизации наличия станций: %s" % (detail[-500:] or "неизвестная ошибка")
            if origin == "fit":
                self.ft_plan_status_label.setText(msg)
            else:
                self.eq_status_label.setText(msg)
            return False
        meta = (result["data"].get("meta") or {})
        sync_line = ("охват прочитан из свежей БД (<24 ч, без сети)" if status == "cache_hit"
                     else "скачано и сохранено в БД станций: %s, записей модулей: %s" % (
                         meta.get("stations_saved"), meta.get("modules_saved")))
        self._refresh_eq_db_label()
        if origin == "fit":
            plan = self.build_fit_shopping_plan()
            if plan is not None:
                self.ft_plan_status_label.setText(
                    self.ft_plan_status_label.text() + " [Синхронизация: %s, время снимка охвата %s.]"
                    % (sync_line, meta.get("generated_at") or "—"))
            return plan is not None
        self.run_equip_db_search()
        self.eq_status_label.setText(self.eq_status_label.text() + " [Охват: %s; снимок от %s.]"
                                     % (sync_line, meta.get("generated_at") or "—"))
        return True

    def import_equipment_from_game(self, *_args):
        try:
            res = sync_service.import_local_equipment_files(self._equip_catalog())
        except Exception as exc:  # noqa: BLE001
            self.eq_status_label.setText("Ошибка импорта файлов игры: %s" % exc)
            return None
        self._refresh_eq_db_label()
        lines = ["Импорт из файлов игры (без сети): записано станций %d, обновлено модульных строк %d, кораблей %d."
                 % (res["counts"]["stations"], res["counts"]["modules"], res["counts"]["ships"])]
        lines.extend(res.get("summary") or [])
        lines.extend("Внимание: " + s for s in (res.get("issues") or []))
        lines.append("Возраст в колонке «Возраст данных» считается от даты снимка самого файла (Outfitting.json / Shipyard.json) — "
                     "старый файл НЕ выдаётся за свежую проверку. Чтобы увидеть импортированные товары: выберите систему этой станции "
                     "в «Система-точка», отметьте «Только система якоря» и нажмите «Найти в БД (без сети)».")
        self.eq_status_label.setText("\n".join(lines))
        return res

    # ------------------------------------ вкладка «Оснащение (фит)»

    def _ft_selected_ship(self) -> dict | None:
        want = self.ft_ship_combo.currentData()
        for s in self._equip_catalog().get("ships") or []:
            if s["id"] == want:
                return s
        return None

    # --- Волна 2 (вердикт 2026-12-29 §7.1-7.4, §8): броня корпуса (bulkheads) ---

    def _ft_refresh_bulkhead_combo(self, ship: dict | None) -> None:
        """Заполнить комбо «Тип брони корпуса» каталогом выбранного корабля
        (EN-имена из ed.db ship_bulkheads; самодельные переводы запрещены —
        решение ГЧ OI-5, вердикт §8). Сигнеры заблокированы: выбор восстанавливается
        по id брони, если она есть у нового корабля, иначе сбрасывается на
        «не выбрана» (стоковое поведение — вердикт §7.4). Пересборка фита
        вызывается отдельным сигналом пользователя, рекурсии нет."""
        combo = getattr(self, "ft_bulkhead_combo", None)
        if combo is None:
            return
        prev_data = combo.currentData() if combo.currentIndex() > 0 else None
        prev_id = str(prev_data.get("id") or "") if isinstance(prev_data, dict) else ""
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("не выбрана (голый корпус)", None)
        ship_id = str((ship or {}).get("id") or "")
        if ship_id and self._data is not None:
            try:
                for bh in self._data.get_ship_bulkheads(ship_id) or []:
                    combo.addItem(str(bh.name),
                                  {"ship_id": bh.ship_id, "id": bh.id,
                                   "name": bh.name, "mass": float(bh.mass),
                                   "hullboost": float(bh.hullboost)})
            except Exception:  # noqa: BLE001 — старая ed.db без ship_bulkheads: не роняем фит
                pass
        target = 0
        if prev_id:
            for i in range(1, combo.count()):
                d = combo.itemData(i)
                if isinstance(d, dict) and d.get("id") == prev_id:
                    target = i
                    break
        combo.setCurrentIndex(target)
        combo.blockSignals(False)

    def _ft_selected_bulkhead(self) -> dict | None:
        """Выбранная в комбо броня для корабля текущего фита; None — «не
        выбрана» (стоковое поведение: голый корпус, прибавка массы 0.0 —
        решение ГЧ, вердикт §7.4)."""
        combo = getattr(self, "ft_bulkhead_combo", None)
        if combo is None:
            return None
        data = combo.currentData() if combo.currentIndex() > 0 else None
        return data if isinstance(data, dict) else None

    def _ft_bulkhead_for_ship(self, ship_id) -> dict | None:
        """Выбранная броня ТОЛЬКО если она совпадает с кораблём: комбо
        заполняется под корабль комбо «Корабль», поэтому для другого корабля
        (например, «Карточка корабля» показывает другой борт) броня не
        применяется — стоковое поведение (голый корпус)."""
        sel = self._ft_selected_bulkhead()
        if sel is None:
            return None
        return sel if str(sel.get("ship_id") or "").strip().lower() \
            == str(ship_id or "").strip().lower() else None

    def _ft_heat_capacity(self, ship_id) -> float | None:
        """ships.heat_capacity корабля из ed.db (вердикт §7.3, решение ГЧ OI-6);
        None — нет данных (старая ed.db без колонки / корабль не найден)."""
        if not ship_id or self._data is None:
            return None
        try:
            return self._data.get_heat_capacity(str(ship_id))
        except Exception:  # noqa: BLE001 — старая ed.db без колонки heat_capacity
            return None

    def _ft_update_bulkhead_info_label(self) -> None:
        """Плашка под комбо «Тип брони корпуса»: итоговая броня (при выборе) +
        теплоёмкость корабля (всегда, если есть данные). Метки — вердикт
        §7.2-7.3: источник формулы + «игровая сверка не выполнена»; слово
        «точно» запрещено до CLIENT_CHECKS (N-14)."""
        lbl = getattr(self, "ft_bulkhead_info_label", None)
        if lbl is None:
            return
        ship = self._ft_selected_ship() or {}
        bh = self._ft_selected_bulkhead()
        lines: list[str] = []
        if bh is not None:
            armor = _bulkhead_armor_total(ship.get("base_armour"), bh)
            lines.append("Броня: %s — итоговая броня: %g (%s). Масса брони: +%g т "
                         "(добавлена к массе фита)."
                         % (bh.get("name"), armor, _ARMOR_SOURCE_LABEL,
                            float(bh.get("mass") or 0.0)))
        else:
            lines.append("Голый корпус (стоковое поведение): броня — базовое значение "
                         "из каталога кораблей, масса брони +0 т. Выберите тип брони, "
                         "чтобы учесть её в массе и броне фита.")
        heat_lines = _heat_capacity_lines(self._ft_heat_capacity(ship.get("id")))
        if heat_lines:
            lines.extend(heat_lines)
        lbl.setText("\n".join(lines))

    def _on_ft_preset_ui_changed(self, *_args):
        pk = self.ft_preset_combo.currentData() or "laser_mining"
        spec = fit_engine.PRESETS.get(pk, fit_engine.PRESETS["laser_mining"])
        self.ft_fill_cargo_chk.blockSignals(True)
        self.ft_fill_cargo_chk.setChecked(bool(spec.get("fill_cargo_default", False)))
        self.ft_fill_cargo_chk.blockSignals(False)
        self._ft_populate_preset_checks()
        self.ft_rebuild_fit()
        if getattr(self, "ft_subtabs", None) is not None and self.ft_subtabs.currentIndex() == 2:
            self._refresh_ship_guide()

    def _ft_populate_preset_checks(self):
        lay = self.ft_checks_layout
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self.ft_item_checks = {}
        pk = self.ft_preset_combo.currentData() or "laser_mining"
        spec = fit_engine.PRESETS.get(pk, fit_engine.PRESETS["laser_mining"])
        self.ft_basis_label.setText(spec.get("basis") or "")
        for i, sp in enumerate(spec.get("items") or []):
            short_txt = sp["label"].split(" (")[0]
            cb = QCheckBox(short_txt)
            cb.setChecked(bool(sp.get("default_on", True)))
            cb.setToolTip("%s\n%s" % (sp["label"], sp.get("why") or ""))
            self.ft_item_checks[sp["key"]] = cb
            lay.addWidget(cb, i // 3, i % 3)
        self._ft_populate_pad_tooltip()

    def _build_fit_tab(self):
        self._fit_result = None
        self._fit_plan = None
        self._ft_plan_text = ""
        self._ft_route = None
        # Этап 08 (U5-1, P0; арбитраж 3, вариант A): внутренняя прокрутка
        # страницы фита по прецеденту _build_search_tab — при высоте окна
        # 720-760 px ряд кнопок sr3 сжимался в полоску 2-3 px и становился
        # функционально недоступным.
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        inner = QWidget()
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        root = QVBoxLayout(inner)
        # Этап 08 (U5-8): единые константы отступов
        root.setContentsMargins(GROUP_MARGIN, GROUP_MARGIN, GROUP_MARGIN,
                                GROUP_MARGIN)
        root.setSpacing(GROUP_SPACING)

        grp = QGroupBox("Подбор оснащения под механику фарма/боя — по реальным слотам корабля из каталога")
        g = QVBoxLayout(grp)
        g.setSpacing(GROUP_SPACING)  # Этап 08 (U5-8)
        r1 = QHBoxLayout()
        r1.addWidget(QLabel("Механика:"))
        self.ft_preset_combo = QComboBox()
        for k, title in fit_engine.preset_choices_meta():
            self.ft_preset_combo.addItem(title, k)
        self.ft_preset_combo.setToolTip("Готовый базовый шаблон модулей под задачу. Это стартовая рекомендация, а не единственная «мета».")
        self.ft_preset_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.ft_preset_combo.setMinimumContentsLength(24)
        self.ft_preset_combo.setMinimumWidth(240)
        r1.addWidget(self.ft_preset_combo, 1)
        r1.addWidget(QLabel("Корабль:"))
        self.ft_ship_combo = QComboBox()
        self.ft_ship_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.ft_ship_combo.setMinimumContentsLength(12)
        self.ft_ship_combo.setMinimumWidth(160)
        self.ft_ship_combo.setToolTip("Корабль, чьи слоты берутся из локального каталога (оружейные, специальные и вспомогательные).")
        cat = self._equip_catalog()
        for s in cat.get("ships") or []:
            self.ft_ship_combo.addItem(s["name"], s["id"])
        def_ship_idx = -1
        for i in range(self.ft_ship_combo.count()):
            if self.ft_ship_combo.itemText(i).lower() == (self._settings.ship_name or "").lower():
                def_ship_idx = i
                break
        if def_ship_idx < 0:
            for i in range(self.ft_ship_combo.count()):
                if self.ft_ship_combo.itemData(i) == "python":
                    def_ship_idx = i
                    break
        if def_ship_idx >= 0:
            self.ft_ship_combo.setCurrentIndex(def_ship_idx)
        r1.addWidget(self.ft_ship_combo)
        self.ft_fill_cargo_chk = QCheckBox("Дозаполнять слоты трюмами")
        self.ft_fill_cargo_chk.setChecked(True)
        self.ft_fill_cargo_chk.setToolTip("Каждый оставшийся свободный внутренний слот отдавать под Cargo Rack его размера (для трюмного объёма и лимпетов).")
        r1.addWidget(self.ft_fill_cargo_chk)
        g.addLayout(r1)

        # Волна 2 (вердикт 2026-12-29 §7.4/§8): выбор брони корпуса — МИНИМАЛЬНО
        # инвазивно (отдельный ряд под «Механика/Корабль»): значения — EN-имена
        # из ed.db ship_bulkheads + русская подпись поля; самодельные переводы
        # запрещены (решение ГЧ OI-5). Дефолт «не выбрана» — стоковое поведение:
        # голый корпус (броня = base_armour, прибавка массы 0.0).
        bh_row = QHBoxLayout()
        bh_row.addWidget(QLabel("Тип брони корпуса:"))
        self.ft_bulkhead_combo = QComboBox()
        self.ft_bulkhead_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.ft_bulkhead_combo.setMinimumContentsLength(20)
        self.ft_bulkhead_combo.setToolTip(
            "Броня корпуса (bulkhead) выбранного корабля: EN-названия из локального "
            "каталога (данные справочника EDCD/coriolis). "
            "«Не выбрана» — стоковое поведение: голый корпус (броня = базовое значение "
            "корпуса, прибавка массы 0 т). При выбранной броне её масса добавляется к "
            "массе фита (единая точка прибавки), итоговая броня считается по формуле "
            "EDCD/coriolis Calculations.js, сверка 2026-12-29; игровая сверка не "
            "выполнена.")
        self.ft_bulkhead_combo.currentIndexChanged.connect(lambda *_a: self.ft_rebuild_fit())
        bh_row.addWidget(self.ft_bulkhead_combo, 1)
        bh_row.addStretch(1)
        g.addLayout(bh_row)
        self.ft_bulkhead_info_label = QLabel("")
        self.ft_bulkhead_info_label.setWordWrap(True)
        self.ft_bulkhead_info_label.setStyleSheet(_muted_style())
        g.addWidget(self.ft_bulkhead_info_label)

        self.ft_basis_label = QLabel("")
        self.ft_basis_label.setWordWrap(True)
        self.ft_basis_label.setStyleSheet(_muted_style())
        g.addWidget(self.ft_basis_label)

        box_items = QGroupBox("Позиции шаблона (можно снять ненужную и нажать «Пересобрать»)")
        self.ft_checks_layout = QGridLayout(box_items)
        self.ft_checks_layout.setHorizontalSpacing(12)
        self.ft_checks_layout.setVerticalSpacing(2)
        g.addWidget(box_items)
        root.addWidget(grp)

        self._ft_populate_preset_checks()

        self.ft_summary_label = QLabel("")
        self.ft_summary_label.setWordWrap(True)
        root.addWidget(self.ft_summary_label)
        # Пункт 6 (волна 4): строка сводки «Цена фита / Rebuy» (app/fit_cost.py)
        self.ft_cost_label = QLabel("")
        self.ft_cost_label.setWordWrap(True)
        self.ft_cost_label.setStyleSheet(_muted_style())
        self.ft_cost_label.setToolTip(
            "Цена фита: каталожные цены локальной базы (корпус + размещённые модули), а НЕ "
            "цены станции покупки. Rebuy (повторная покупка) [ОЦЕНКА]: стоимость "
            "страховки по уровням 95.0% (Стандарт) / 96.3% (Beta тестер) / 97.5% "
            "(Alpha тестер) — терминология уровней по дампу локализации EDSY "
            "(lang-ru.json, Crowdin, обращение 28.12.2026); формула — доля от "
            "(корпус + модули), расчёт может отличаться от игры.")
        self.ft_cost_label.setVisible(False)
        root.addWidget(self.ft_cost_label)
        self.ft_comp_label = QLabel("")
        self.ft_comp_label.setWordWrap(True)
        self.ft_comp_label.setStyleSheet(_accent_style())
        root.addWidget(self.ft_comp_label)

        self.ft_power_label = QLabel("")
        self.ft_power_label.setWordWrap(True)
        self.ft_power_label.setToolTip(
            "Расчёт энергобаланса и массы по каталогу модулей локальной базы. Нажмите кнопку справа, чтобы увидеть "
            "потребление по модулям, базовые системы, характеристики распределителя (в игре запас "
            "конденсатора отображается как «MW», физически ≈ МВт·с / МДж) и все допущения.")
        root.addWidget(self.ft_power_label)
        pp_bar = QHBoxLayout()
        pp_bar.addWidget(QLabel("Рейтинг энергоблока:"))
        self.ft_pp_rating_combo = QComboBox()
        for r in ("A", "B", "C", "D", "E"):
            self.ft_pp_rating_combo.addItem(r, r)
        self.ft_pp_rating_combo.setCurrentIndex(0)
        self.ft_pp_rating_combo.setToolTip(
            "Какой рейтинг (букву) Power Plant выбранного размера слота энергоблока проверяем: выработка "
            "MW берётся из каталога модулей (pgen стандартного Power Plant). С завода корабль обычно идёт "
            "с рейтингом E, а для добычи/боя часто ставят A (выдаёт больше MW, легче по массе). Расчёт "
            "мгновенный и без сети.")
        self.ft_pp_rating_combo.currentIndexChanged.connect(self._on_ft_pp_rating_changed)
        pp_bar.addWidget(self.ft_pp_rating_combo)
        self.ft_power_details_btn = QPushButton("Энергия и масса: расчёт")
        # F7 (пакет фич 2026-12-29, ревью 09 R9-3/N-1): строка 84 симв. давала
        # ~541 px (ориентир ≤540) — явные переносы ≤78 симв. по границам слов.
        self.ft_power_details_btn.setToolTip(
            "Подробная расшифровка: выработка энергоблока, потребление каждой "
            "группы\nмодулей, базовые системы, минимально достаточный рейтинг "
            "энергоблока\nпри дефиците, масса против оптимальной массы "
            "двигателей, параметры\nраспределителя энергии (SYS/WEP/ENG) и "
            "полный список допущений.")
        self.ft_power_details_btn.clicked.connect(self.show_fit_power_details)
        pp_bar.addWidget(self.ft_power_details_btn)
        self.ft_surv_btn = QPushButton("Живучесть: оценка")
        # UXP-4 (вердикт 08 §4): код «GAP-2 вердикта 2026-12-28» снят;
        # остальной текст без изменений.
        self.ft_surv_btn.setToolTip(
            "Оценочная карточка живучести фита [ОЦЕНКА]: "
            "броня (база корпуса + усиления корпуса, аддитивно; при выбранной броне "
            "корпуса — итоговая по формуле EDCD/coriolis Calculations.js с пометкой "
            "«игровая сверка не выполнена»), щит (реген/резисты/бустер из "
            "локального каталога; ёмкость — только оценка), вооружение (DPS с нормализацией по fireint и ролью "
            "типа урона). Только данные каталога — без синтетических коэффициентов.")
        self.ft_surv_btn.clicked.connect(self.show_fit_survivability)
        pp_bar.addWidget(self.ft_surv_btn)
        # Пункт 19 (волна 6): сырой DPS по оружию фита (app/combat_math.py)
        self.ft_dps_btn = QPushButton("Сырой DPS: агрегация")
        self.ft_dps_btn.setToolTip(
            "Сырая агрегация DPS по оружию текущего фита — по типам урона T/K/E "
            "(каталожные damagedist/fireint/reload из локального каталога). "
            "БЕЗ модели проникновения брони/резистов противника — полная "
            "боевая модель не строится. Майнинг-лазеры (группа 'ml') "
            "ИСКЛЮЧЕНЫ: их "
            "damage относится к добыче, а не к бою. Оружие без damagedist в "
            "локальном каталоге — честное предупреждение; пустой агрегат — "
            "честный текст. Только локальный каталог — без сети.")
        self.ft_dps_btn.clicked.connect(self._ft_dps_clicked)
        pp_bar.addWidget(self.ft_dps_btn)
        pnote = QLabel("Считается для ВСЕХ включённых одновременно модулей (пиковый случай), без тепла/нагрева.")
        pnote.setStyleSheet(_muted_style())
        pnote.setWordWrap(True)
        pp_bar.addWidget(pnote, 1)
        root.addLayout(pp_bar)

        sgrp = QGroupBox("Где докупить позиции фита — поиск в local_cache.db и план за минимум остановок")
        s = QVBoxLayout(sgrp)
        s.setSpacing(GROUP_SPACING)  # Этап 08 (U5-8)
        sr1 = QHBoxLayout()
        sr1.addWidget(QLabel("От системы:"))
        self.ft_anchor_combo = QComboBox()
        self.ft_anchor_combo.setEditable(True)
        self.ft_anchor_combo.setToolTip("Система-точка отсчёта для поиска станций, продающих модули фита.")
        sr1.addWidget(self.ft_anchor_combo, 1)
        self.ft_anchor_journal_btn = QPushButton("Из игры")
        self.ft_anchor_journal_btn.setToolTip("Подставить в точку отсчёта фактическую систему игрока из журнала игры.")
        self.ft_anchor_journal_btn.clicked.connect(self._ft_anchor_from_journal)
        sr1.addWidget(self.ft_anchor_journal_btn)
        self.ft_only_system_chk = QCheckBox("Только система якоря")
        self.ft_only_system_chk.setToolTip("Искать магазины строго внутри системы точки отсчёта (без соседних систем).")
        sr1.addWidget(self.ft_only_system_chk)
        sr1.addWidget(QLabel("Радиус:"))
        self.ft_radius_spin = QSpinBox()
        self.ft_radius_spin.setRange(1, 300)
        self.ft_radius_spin.setValue(20)
        self.ft_radius_spin.setSuffix(" ly")
        self.ft_radius_spin.setToolTip("Радиус поиска магазинов вокруг системы-точки, световых лет.")
        self.ft_only_system_chk.toggled.connect(lambda c: self.ft_radius_spin.setEnabled(not c))
        sr1.addWidget(self.ft_radius_spin)
        s.addLayout(sr1)

        sr2 = QHBoxLayout()
        self.ft_skip_installed_chk = QCheckBox("Не искать уже стоящее на корабле")
        self.ft_skip_installed_chk.setChecked(True)
        self.ft_skip_installed_chk.setToolTip("Исключить из списка покупок позиции, которые уже установлены на вашем текущем корабле (по Loadout журнала).")
        sr2.addWidget(self.ft_skip_installed_chk)
        sr2.addWidget(QLabel("Макс. прыжков:"))
        self.ft_max_jumps_spin = QSpinBox()
        self.ft_max_jumps_spin.setRange(0, 30)
        self.ft_max_jumps_spin.setSpecialValueText("без лимита")
        self.ft_max_jumps_spin.setToolTip("0 = без ограничения. Иначе только станции не дальше N прыжков [ОЦЕНКА].")
        sr2.addWidget(self.ft_max_jumps_spin)
        sr2.addWidget(QLabel("Макс. LS:"))
        self.ft_max_ls_spin = QSpinBox()
        self.ft_max_ls_spin.setRange(0, 500000)
        self.ft_max_ls_spin.setSingleStep(500)
        self.ft_max_ls_spin.setSpecialValueText("без лимита LS")
        self.ft_max_ls_spin.setSuffix(" LS")
        self.ft_max_ls_spin.setToolTip("0 = без ограничения по удалению станции от звезды. Иначе магазины дальше N световых секунд не показываются.")
        sr2.addWidget(self.ft_max_ls_spin)
        self.ft_pad_chk = QCheckBox("Пад подходит кораблю фита")
        self.ft_pad_chk.setToolTip("Учитывать посадочный пад корабля, для которого собран фит.")
        sr2.addWidget(self.ft_pad_chk)
        sr2.addStretch(1)
        s.addLayout(sr2)

        sr3 = QHBoxLayout()
        self.ft_db_plan_btn = QPushButton("Найти в БД (без сети)")
        # Этап 08 (U5-5): primary-кнопка экрана фита (ряд sr3)
        self.ft_db_plan_btn.setObjectName("primaryFitPlanBtn")
        self.ft_db_plan_btn.setStyleSheet(_primary_btn_style())
        self.ft_db_plan_btn.setToolTip("Построить план закупки только по уже сохранённым в local_cache.db станциям — без сети.")
        self.ft_db_plan_btn.clicked.connect(self.build_fit_shopping_plan)
        sr3.addWidget(self.ft_db_plan_btn)
        self.ft_sync_plan_btn = QPushButton("Синхронизировать и план")
        self.ft_sync_plan_btn.setToolTip("Синхронизировать регион и построить план: загрузить/обновить станции Spansh в охвате точки покупок через sync-подпроцесс в local_cache.db и построить план закупки.")
        self.ft_sync_plan_btn.clicked.connect(lambda: self.sync_fit_shopping_and_plan(False))
        sr3.addWidget(self.ft_sync_plan_btn)
        self.ft_plan_text_btn = QPushButton("План текстом")
        self.ft_plan_text_btn.setToolTip("Открыть весь план закупки красиво отформатированным текстом (удобно читать в процессе покупок).")
        self.ft_plan_text_btn.clicked.connect(self.show_fit_plan_text)
        sr3.addWidget(self.ft_plan_text_btn)
        self.ft_copy_plan_btn = QPushButton("Копировать план")
        self.ft_copy_plan_btn.setToolTip("Скопировать весь текстовый план закупки в буфер обмена.")
        self.ft_copy_plan_btn.clicked.connect(self.copy_fit_plan)
        sr3.addWidget(self.ft_copy_plan_btn)
        # Пункт 7 (волна 4): «Маршрут поездок» (app/route_order.py)
        self.ft_route_btn = QPushButton("Маршрут поездок")
        self.ft_route_btn.setToolTip(
            "Порядок объезда остановок плана закупки от текущей точки (эвристика "
            "«ближайший сосед», НЕ оптимум): колонка «Порядок» в таблице плана + "
            "текст маршрута с плечами «прыжков от предыдущей остановки» [ОЦЕНКА], "
            "обратным плечом к якорю и проверкой дальности прыжка корабля. "
            "Якорь — позиция из журнала игры (fallback — комбо «Точка отсчёта»). "
            "Только локальные данные — без сети.")
        self.ft_route_btn.clicked.connect(self._ft_route_clicked)
        sr3.addWidget(self.ft_route_btn)
        # Пункт 8 (волна 4): «Экспорт плана…» (app/fit_export.py)
        self.ft_export_plan_btn = QPushButton("Экспорт плана…")
        self.ft_export_plan_btn.setToolTip(
            "Сохранить план закупки текстом (.txt) в папку exports пользовательского "
            "каталога программы; если посчитан «Маршрут поездок» — строки маршрута "
            "добавляются в файл. Пустой план не экспортируется — честное сообщение.")
        self.ft_export_plan_btn.clicked.connect(self._export_plan_clicked)
        sr3.addWidget(self.ft_export_plan_btn)
        sr3.addStretch(1)
        # Этап 08 (U5-1, арбитраж 3): страховка ряда кнопок плана закупки —
        # минимум 24 px и фиксированная вертикальная политика (при скролле
        # страницы ряд не схлопывается в полоску).
        for _b in (self.ft_db_plan_btn, self.ft_sync_plan_btn,
                   self.ft_plan_text_btn, self.ft_copy_plan_btn,
                   self.ft_route_btn, self.ft_export_plan_btn):
            _b.setMinimumHeight(24)
            _sp = _b.sizePolicy()
            _sp.setVerticalPolicy(QSizePolicy.Policy.Fixed)
            _b.setSizePolicy(_sp)
        s.addLayout(sr3)
        self.ft_subtabs = QTabWidget()
        p1 = QWidget()
        v1 = QVBoxLayout(p1)
        v1.setContentsMargins(2, 2, 2, 2)
        # Пункт 2 (волна 4, P1 №2): «Мой корабль: подтянуть Loadout» — basis
        # фита из установленного Loadout журнала (app/loadout_fit.py)
        lo_row = QHBoxLayout()
        self.ft_loadout_btn = QPushButton("Мой корабль: подтянуть Loadout")
        self.ft_loadout_btn.setToolTip(
            "Поставить basis фита из установленного на ваш корабль модулей "
            "(последнее событие Loadout журнала игры): позиции пресета, "
            "совпавшие с установленными, получают статус «Уже стоит» "
            "(со статусами ВЫКЛЮЧЕН/повреждён); комбо «Корабль» "
            "переключается на корабль журнала; пресет НЕ меняется. "
            "Несовпавшие модули и расхождение корабля — честный список "
            "под кнопкой. Только чтение журнала — без сети.")
        self.ft_loadout_btn.clicked.connect(self._ft_loadout_basis_clicked)
        lo_row.addWidget(self.ft_loadout_btn)
        # Пункт 15 (волна 4): «Карточка корабля» — дубль кнопки из «Настройки» → «Игрок»
        self.ft_ship_card_btn = QPushButton("Карточка корабля")
        self.ft_ship_card_btn.setToolTip(
            "Диалог «Карточка корабля»: масса без/с грузом, дальность прыжка "
            "без груза/с грузом, трюм, живучесть [ОЦЕНКА] + список "
            "установленных модулей (RU+EN) из Loadout журнала игры. "
            "Только чтение журнала и локального каталога — без сети.")
        self.ft_ship_card_btn.clicked.connect(self._show_ship_card)
        lo_row.addWidget(self.ft_ship_card_btn)
        # Пункт 8 (волна 4): «Экспорт фита…» (app/fit_export.py)
        self.ft_export_fit_btn = QPushButton("Экспорт фита…")
        self.ft_export_fit_btn.setToolTip(
            "Сохранить текущий состав фита текстом (.txt) в папку exports "
            "пользовательского каталога программы. Пустой/непостроенный фит не "
            "экспортируется — честное сообщение.")
        self.ft_export_fit_btn.clicked.connect(self._export_fit_clicked)
        lo_row.addWidget(self.ft_export_fit_btn)
        # Пункт 16 (волна 6): «Сравнить сборки» (app/fit_compare.py)
        self.ft_compare_btn = QPushButton("Сравнить сборки")
        self.ft_compare_btn.setToolTip(
            "Сравнение ДВУХ сборок бок-о-бок (пресет+корабль A vs B): дельта-"
            "таблица мощность/баланс, сухая масса, трюм, прыжок [ОЦЕНКА], "
            "каталожная цена, живучесть [ОЦЕНКА] + строка «что выигрывает B». "
            "ВНИМАНИЕ: прыжок — оценка от базового FSD пресета (явный FSD из "
            "фита сравнение не поддерживает); цены каталожные (локальная "
            "база), не "
            "станционные; это не метамодель и не симуляция. Только локальные "
            "данные — без сети.")
        self.ft_compare_btn.clicked.connect(self._ft_compare_clicked)
        lo_row.addWidget(self.ft_compare_btn)
        lo_row.addStretch()
        v1.addLayout(lo_row)
        self.ft_loadout_label = QLabel("")
        self.ft_loadout_label.setWordWrap(True)
        self.ft_loadout_label.setStyleSheet(_muted_style())
        self.ft_loadout_label.setVisible(False)
        v1.addWidget(self.ft_loadout_label)
        # F-EQ-3 (волна 3): «Статус» 150→190 — суффиксы «(ВЫКЛЮЧЕН)» /
        # «(повреждён X%)» не обрезаются (тултип ячейки уже полный)
        # Этап 08 (U1-1): колонка 0 «Позиция шаблона» 230→270 (имена позиций
        # «Геологоразведчик (1A — …)» элидировались без тултипа).
        self.ft_table = self._eq_make_table(
            ["Позиция шаблона", "Модуль (EN, класс, рейтинг)", "Слот корабля", "Статус",
             "Стоимость", "Масса, т", "Пояснение / причина"],
            [270, 260, 115, 190, 115, 75, 320])
        # Этап 08 (U5-6, консенсус §3): тултипы заголовков fit-таблицы
        # (было 0/7) через _set_left_headers по образцу region/chain-таблиц.
        _set_left_headers(self.ft_table, (
            "Позиция шаблона", "Модуль (EN, класс, рейтинг)", "Слот корабля",
            "Статус", "Стоимость", "Масса, т", "Пояснение / причина"), {
            0: "Позиция шаблона фита: модуль и слот. Двойной клик — полное "
               "пояснение позиции и ограничения раскладки",
            1: "EN-имя модуля из каталога, класс и рейтинг. Русское имя модуля — "
               "в деталях позиции (двойной клик)",
            2: "Слот корабля, в который ставится модуль (каталог). «Порядок "
               "Opt N» — сортировка слотов по убыванию размера, не игровые "
               "номера Slot01",
            3: "Статус позиции: установлена / ВЫКЛЮЧЕН / повреждён (с %); "
               "галочка в блоке выше — позиция входит в фит",
            4: "Каталожная цена (без станционных скидок); покупные "
               "лимпеты в стоимость не входят",
            5: "Масса модуля, тонны (каталог)",
            6: "Почему позиция/слот именно такой: ограничения, restricted-"
               "слоты, инженерия и питание в бою не моделируются",
        })
        self.ft_table.setToolTip("Двойной клик — полное пояснение позиции и ограничения раскладки. Ширина колонок тянется мышью.")
        self.ft_table.cellDoubleClicked.connect(lambda row, _c: self._open_ft_position_details(row))
        v1.addWidget(self.ft_table)
        # N-6 (вердикт 08 §7.2): hint-метка под таблицей (образец :3184/:6763).
        self._ft_table_hint_label = QLabel(
            "Двойной клик по позиции — полное пояснение и ограничения "
            "раскладки; ширина колонок тянется мышью и запоминается.")
        self._ft_table_hint_label.setWordWrap(True)
        self._ft_table_hint_label.setStyleSheet(_muted_style())
        v1.addWidget(self._ft_table_hint_label)
        _si = self.ft_subtabs.addTab(p1, "1. Состав фита")
        # N-10 (вердикт 08 §7.2): тултип подвкладки (образец — формулировки
        # 8 вкладок; guard теста ≤80 симв.).
        self.ft_subtabs.setTabToolTip(
            _si, "Модули корабля по шаблону: статус, масса, стоимость и "
                 "пояснения позиций.")

        p2 = QWidget()
        v2 = QVBoxLayout(p2)
        v2.setContentsMargins(4, 4, 4, 4)
        v2.addWidget(sgrp)
        self.ft_plan_status_label = QLabel("Сначала посмотрите состав фита, затем постройте план закупки — программа "
                                           "подберёт станции, закрывающие максимум нужных модулей сразу.")
        self.ft_plan_status_label.setWordWrap(True)
        self.ft_plan_status_label.setStyleSheet(_accent_style())
        v2.addWidget(self.ft_plan_status_label)
        # F-JT-3 (волна 3): точка отсчёта плана закупки по умолчанию — позиция
        # из журнала игры; нет журнала — настройки (честная подсказка)
        self._ft_default_anchor_from_journal()
        self.ft_plan_table = self._eq_make_table(
            ["#", "Станция покупки", "Система", "Что купить здесь (× кол-во)", "Сумма остановки",
             "ly от точки", "LS", "Данные", "Порядок"],
            [35, 175, 125, 360, 125, 80, 70, 125, 70])
        self.ft_plan_table.setToolTip("Двойной клик — полный состав закупки на этой станции с ценами каждой позиции.")
        self.ft_plan_table.cellDoubleClicked.connect(lambda row, _c: self._open_ft_stop_details(row))
        v2.addWidget(self.ft_plan_table)
        _si = self.ft_subtabs.addTab(p2, "2. План закупки")
        # N-10 (вердикт 08 §7.2): тултип подвкладки.
        self.ft_subtabs.setTabToolTip(
            _si, "Покупка модулей фита: станции, цены и порядок остановок.")

        p3 = QWidget()
        v3 = QVBoxLayout(p3)
        v3.setContentsMargins(6, 6, 6, 6)
        v3.setSpacing(5)
        self._guide_all_rows = []
        self._guide_filtered_rows = []
        self._guide_cache_key = None
        self._guide_sort_col = None
        self._guide_sort_reverse = False
        self.ft_guide_label = QLabel(ship_guide.METHOD_NOTES.get("laser_mining", ""))
        self.ft_guide_label.setWordWrap(True)
        # UXP-8 (вердикт 08 §4): 642 → 371 дословно; внутренние пути
        # guide/beginner-guide.html, «§9-10», «этап 09» убраны.
        self.ft_guide_label.setToolTip(
            "Как читать пометки корабля: «Вики» — корабль рекомендован в "
            "списках профиля вики (Miner/Trader/Explorer/Combat, проверено "
            "27.12.2026). «Гайд» — назван в гайде проекта. «Вики + гайд» — "
            "назван в обоих; это НЕ независимое подтверждение: гайд проекта "
            "составлен с опорой на ту же вики. Цены и вместимость — из "
            "локального каталога; слоты проверяет наш расчёт, а не список "
            "вики.")
        v3.addWidget(self.ft_guide_label)
        gf_row = QHBoxLayout()
        self.ft_guide_only_rec_chk = QCheckBox("Только рекомендованные источниками")
        self.ft_guide_only_rec_chk.setChecked(True)
        self.ft_guide_only_rec_chk.setToolTip(
            "Включено по умолчанию: показаны только корабли из списков вики и/или лестниц гайда проекта — чистый "
            "справочник рекомендаций, а не все формально подходящие корпуса. Снимите галочку — увидите все 49 кораблей "
            "локального каталога, включая варианты «вне списков источников, но по слотам влезает» и в самом конце "
            "те, которым не хватает ключевого слота.")
        gf_row.addWidget(self.ft_guide_only_rec_chk)
        gf_row.addWidget(QLabel("Комплект (корабль+модули) до:"))
        self.ft_guide_budget_spin = QDoubleSpinBox()
        self.ft_guide_budget_spin.setRange(0.0, 50000.0)
        self.ft_guide_budget_spin.setDecimals(1)
        self.ft_guide_budget_spin.setSingleStep(5.0)
        self.ft_guide_budget_spin.setSpecialValueText("без ограничения")
        self.ft_guide_budget_spin.setSuffix(" млн CR")
        self.ft_guide_budget_spin.setToolTip(
            "Верхний предел бюджета на покупку корпуса И модулей размещённого фита вместе (в миллионах кредитов). "
            "0 / «без ограничения» — без фильтра по деньгам. Учтите, что покупка корпуса может дополнительно требовать "
            "военного ранга Navy — смотрите колонку «Ранг Navy».")
        gf_row.addWidget(self.ft_guide_budget_spin)
        gf_row.addStretch(1)
        v3.addLayout(gf_row)

        gb_row = QHBoxLayout()
        self.ft_guide_use_btn = QPushButton("Построить фит на этом корабле")
        self.ft_guide_use_btn.setToolTip(
            "Подставить выбранный корпус в поле «Корабль» этой вкладки, пересчитать фит под текущее направление "
            "(механику) и переключить вас на подвкладку «1. Состав фита». Если это ваш текущий корабль в игре — "
            "программа сразу сверит позиции с вашим Loadout и вычтет уже стоящее из стоимости покупки.")
        self.ft_guide_use_btn.clicked.connect(self.apply_guide_ship_to_fit)
        gb_row.addWidget(self.ft_guide_use_btn)
        self.ft_guide_buy_btn = QPushButton("Найти верфи с этим корпусом")
        self.ft_guide_buy_btn.setToolTip(
            "Переключиться на вкладку «Где купить», поставить там режим «Корабль» и выбрать эту модель корабля, "
            "затем сразу выполнить поиск по уже загруженной в local_cache.db базе станций (без сети). Если радиус "
            "вашей точки ещё не загружен — на той вкладке будет предложена синхронизация наличия.")
        self.ft_guide_buy_btn.clicked.connect(self.open_guide_ship_in_equip)
        gb_row.addWidget(self.ft_guide_buy_btn)
        self.ft_guide_details_btn = QPushButton("Почему / детали покупки")
        self.ft_guide_details_btn.setToolTip(
            "Показать полную карточку выбранного корпуса: точные ссылки и даты источников (вики/гайд), комментарии "
            "источников, предупреждение о требуемом ранге Navy, цену корпуса и модулей, проверку энергоблока и "
            "полную раскладку «что влезло / что нет и почему».")
        self.ft_guide_details_btn.clicked.connect(lambda: self.show_guide_details(None))
        gb_row.addWidget(self.ft_guide_details_btn)
        gb_row.addStretch(1)
        v3.addLayout(gb_row)

        self.ft_guide_status_label = QLabel("")
        self.ft_guide_status_label.setWordWrap(True)
        self.ft_guide_status_label.setStyleSheet(_muted_style())
        v3.addWidget(self.ft_guide_status_label)
        self.ft_guide_table = self._eq_make_table(
            ["Корабль", "Источник / слоты", "Цена корпуса, CR", "Корабль+модули*, CR", "Пад",
             "Трюм фита, т", "Ранг Navy для покупки", "Ключевое в фите", "Комментарий источника и слотов"],
            [140, 140, 115, 135, 45, 85, 185, 165, 360])
        self.ft_guide_table.setToolTip(
            "Клик по заголовку сортирует по колонке; исходный порядок — лестница цены корпуса внутри рекомендованных "
            "источниками. Двойной клик — детали рекомендаций, источников, ранга и слотов. Ширина колонок запоминается.")
        self.ft_guide_table.horizontalHeader().sectionClicked.connect(self._on_guide_header_clicked)
        self.ft_guide_table.cellDoubleClicked.connect(lambda row, _c: self.show_guide_details(row))
        v3.addWidget(self.ft_guide_table, 1)
        _si = self.ft_subtabs.addTab(p3, "3. Корабли под метод")
        # N-10 (вердикт 08 §7.2): тултип подвкладки.
        self.ft_subtabs.setTabToolTip(
            _si, "Какие корабли подходят под выбранный метод и сколько они "
                 "стоят.")
        # Этап 07 (вердикт 07-engineering-consensus §4.1-4.4): подвкладка
        # «4. Инженерия (справка)» — СПРАВОЧНЫЙ просмотр инженерных
        # модификаций. БЕЗ пересчёта фита: итоги (масса, трюм, цена, прыжок,
        # энергобаланс, живучесть) не меняются (OI-6). Датасет отсутствует/
        # битый — честный fallback-текст плашки, исключение не пробрасываем.
        p4 = QWidget()
        v4 = QVBoxLayout(p4)
        v4.setContentsMargins(6, 6, 6, 6)
        v4.setSpacing(5)
        self.ft_eng_source_label = QLabel("")
        self.ft_eng_source_label.setWordWrap(True)
        self.ft_eng_source_label.setStyleSheet(_muted_style())
        self.ft_eng_source_label.setToolTip(
            "Справочные данные инженерных модификаций: источник и дата "
            "снимка — строкой сверху. На итоги фита не влияет.")
        v4.addWidget(self.ft_eng_source_label)
        fe_row = QHBoxLayout()
        self.ft_eng_search_edit = QLineEdit()
        self.ft_eng_search_edit.setPlaceholderText("Поиск по названию…")
        self.ft_eng_search_edit.setClearButtonEnabled(True)
        self.ft_eng_search_edit.setToolTip(
            "Фильтр справочной таблицы по имени эффекта/модификации и типу "
            "модуля. На расчёт фита не влияет — это только просмотр.")
        self.ft_eng_search_edit.textChanged.connect(
            lambda *_a: self._apply_eng_filter())
        fe_row.addWidget(self.ft_eng_search_edit, 1)
        fe_row.addWidget(QLabel("Группа модулей:"))
        self.ft_eng_group_combo = QComboBox()
        self.ft_eng_group_combo.setToolTip(
            "Фильтр справочной таблицы по нормализованной категории модулей "
            "(по именам модулей из локального каталога; «Все группы» — без "
            "фильтра). На расчёт фита не влияет.")
        self.ft_eng_group_combo.currentIndexChanged.connect(
            lambda *_a: self._apply_eng_filter())
        fe_row.addWidget(self.ft_eng_group_combo)
        # Чекбокс §4.3: дополнительная колонка значений справочной таблицы;
        # состояние — AppSettings.engineering_show_mods (по умолчанию снят).
        self.ft_eng_apply_chk = QCheckBox(
            "Показывать «с инженерией» в таблице [ОЦЕНКА]")
        self.ft_eng_apply_chk.setChecked(
            bool(getattr(self._settings, "engineering_show_mods", False)))
        self.ft_eng_apply_chk.setToolTip(
            "Добавляет к справочной таблице дополнительную колонку «С "
            "инженерией (значения по grade)» с сырыми диапазонами датасета. "
            "НИЧЕГО в расчётах фита не меняет: это второй срез справочной "
            "таблицы, а не пересчёт фита.")
        self.ft_eng_apply_chk.toggled.connect(self._on_ft_eng_apply_toggled)
        fe_row.addWidget(self.ft_eng_apply_chk)
        v4.addLayout(fe_row)
        # Колонки и ширины — дословно из вердикта 07 §4.1 (P4 r2).
        self.ft_eng_table = self._eq_make_table(
            ["Модуль (EN)", "Название RU", "Эффект (EN)", "Суть (RU)",
             "Значения", "Заметка"],
            [220, 200, 180, 340, 200, 300])
        # N-13 (вердикт 08 §7.2): хвост «Подробнее» у сложного контрола
        # (инженерная подвкладка).
        self.ft_eng_table.setToolTip(
            "Справочник инженерных модификаций: сырые значения по ступеням "
            "Improvement (G1–G5). Клик по заголовку сортирует по колонке. "
            "На итоги фита не влияет. Подробнее — вкладка «Помощь».")
        self.ft_eng_table.horizontalHeader().sectionClicked.connect(
            self._on_eng_header_clicked)
        v4.addWidget(self.ft_eng_table, 1)
        # Пометки обязательны в каждом справочном показе (§3.1, §7 п.4):
        # семантика диапазонов + quality-ролл.
        self.ft_eng_note_label = QLabel(
            engineering_lookup.SEMANTICS_NOTE + " "
            + engineering_lookup.QUALITY_ROLL_NOTE)
        self.ft_eng_note_label.setWordWrap(True)
        self.ft_eng_note_label.setStyleSheet(_muted_style())
        v4.addWidget(self.ft_eng_note_label)
        self._eng_all_rows = []
        self._eng_filtered_rows = []
        self._eng_sort_col = None
        self._eng_sort_reverse = False
        self._refresh_eng_table()
        _si = self.ft_subtabs.addTab(p4, "4. Инженерия (справка)")
        # N-10 (вердикт 08 §7.2): тултип подвкладки.
        self.ft_subtabs.setTabToolTip(
            _si, "Справочник инженерных модификаций: эффекты и значения по "
                 "ступеням.")
        # N6 (вечерний batch 2026-12-29): подвкладка «5. Инженерия-расчёт
        # [ОЦЕНКА]» — ОТДЕЛЬНЫЙ слой «оценка по данным справочника» поверх
        # базового фита (app/engineering_calc.py). Итоги fit_engine НЕ
        # пересчитываются (вердикт 07 §1.2 binding): экраны фита и базовый
        # расчёт остаются стоковыми; здесь — диапазоны «до/после» для ОДНОЙ
        # выбранной модификации. Датасет/таксономия отсутствуют — честный
        # fallback (прецедент подвкладки 4).
        p5 = QWidget()
        v5 = QVBoxLayout(p5)
        v5.setContentsMargins(6, 6, 6, 6)
        v5.setSpacing(5)
        self.ft_eng_calc_source_label = QLabel("")
        self.ft_eng_calc_source_label.setWordWrap(True)
        self.ft_eng_calc_source_label.setStyleSheet(_muted_style())
        set_widget_tooltip(
            self.ft_eng_calc_source_label,
            "Источник данных и формул расчёта «до/после». На итоги фита на "
            "соседних подвкладках не влияет.")
        v5.addWidget(self.ft_eng_calc_source_label)
        ec_row = QHBoxLayout()
        ec_row.addWidget(QLabel("Модуль:"))
        self.ft_eng_calc_module_combo = QComboBox()
        self.ft_eng_calc_module_combo.setMinimumContentsLength(24)
        set_widget_tooltip(
            self.ft_eng_calc_module_combo,
            "Позиция текущего фита: установленный модуль, базовая система "
            "корабля или выбранная броня корпуса. Список — с подходящими "
            "инженерными модификациями.")
        self.ft_eng_calc_module_combo.currentIndexChanged.connect(
            self._on_eng_calc_module_changed)
        ec_row.addWidget(self.ft_eng_calc_module_combo, 1)
        ec_row.addWidget(QLabel("Модификация:"))
        self.ft_eng_calc_mod_combo = QComboBox()
        self.ft_eng_calc_mod_combo.setMinimumContentsLength(20)
        set_widget_tooltip(
            self.ft_eng_calc_mod_combo,
            "Модификация для выбранного модуля (имя и суть из справочника). "
            "Дубли имён помечены «вариант N/M» — это разные игровые "
            "модификации.")
        self.ft_eng_calc_mod_combo.currentIndexChanged.connect(
            self._on_eng_calc_mod_changed)
        ec_row.addWidget(self.ft_eng_calc_mod_combo, 1)
        ec_row.addWidget(QLabel("Ступень:"))
        self.ft_eng_calc_grade_combo = QComboBox()
        set_widget_tooltip(
            self.ft_eng_calc_grade_combo,
            "Ступень Improvement (G1–G5). Значения — диапазон: quality-ролл "
            "в игре случаен, точечное число не показывается.")
        self.ft_eng_calc_grade_combo.currentIndexChanged.connect(
            self._on_eng_calc_grade_changed)
        ec_row.addWidget(self.ft_eng_calc_grade_combo)
        v5.addLayout(ec_row)
        self.ft_eng_calc_table = self._eq_make_table(
            ["Характеристика", "База (каталог)", "С инженерией [ОЦЕНКА]",
             "Метод применения", "Пояснение"],
            [190, 110, 170, 180, 300])
        _set_left_headers(self.ft_eng_calc_table, (
            "Характеристика", "База (каталог)", "С инженерией [ОЦЕНКА]",
            "Метод применения", "Пояснение"), {
            0: "Характеристика модуля, которую затрагивает модификация "
               "(EN-ключ источника + RU-пояснение проекта)",
            1: "Текущее значение модуля из локального каталога; «—» — базы "
               "нет (число не выдумывается)",
            2: "Диапазон [низ, верх] после применения: quality-ролл случаен, "
               "точечного значения нет",
            3: "Семантика coriolis-data: процент/число × мультипликативно/"
               "аддитивно/перезапись (формулы Module.js:240-286)",
            4: "Особенности применения или честный пропуск (базы нет)",
        })
        self.ft_eng_calc_table.setToolTip(
            "Оценка «до/после» для ОДНОЙ выбранной модификации. Итоги фита "
            "на соседних подвкладках не меняются. Подробнее — вкладка "
            "«Помощь».")
        v5.addWidget(self.ft_eng_calc_table, 1)
        self.ft_eng_calc_summary_label = QLabel("")
        self.ft_eng_calc_summary_label.setWordWrap(True)
        self.ft_eng_calc_summary_label.setStyleSheet(_muted_style())
        v5.addWidget(self.ft_eng_calc_summary_label)
        self.ft_eng_calc_notes_label = QLabel("")
        self.ft_eng_calc_notes_label.setWordWrap(True)
        self.ft_eng_calc_notes_label.setStyleSheet(_muted_style())
        v5.addWidget(self.ft_eng_calc_notes_label)
        self._eng_calc_selections = []
        self._eng_calc_dataset = None
        self._eng_calc_taxonomy = None
        self._refresh_eng_calc()
        _si = self.ft_subtabs.addTab(p5, "5. Инженерия-расчёт [ОЦЕНКА]")
        # N-10 (вердикт 08 §7.2): тултип подвкладки ≤ 80 симв.
        self.ft_subtabs.setTabToolTip(
            _si, "Оценка «до/после» для одной инженерной модификации "
                 "в текущем фите.")
        self.ft_subtabs.currentChanged.connect(self._on_fit_subtab_changed)

        self.ft_guide_only_rec_chk.toggled.connect(lambda *_a: self._apply_guide_filter())
        self.ft_guide_budget_spin.valueChanged.connect(lambda *_a: self._apply_guide_filter())
        root.addWidget(self.ft_subtabs, 1)

        self.ft_rebuild_btn = QPushButton("Пересобрать")
        self.ft_rebuild_btn.setToolTip("Пересобрать фит: пересчитать раскладку модулей по слотам выбранного корабля с учётом отмеченных галочками позиций. Сеть не используется.")
        self.ft_rebuild_btn.clicked.connect(self.ft_rebuild_fit)
        r1.addWidget(self.ft_rebuild_btn)
        self.ft_details_btn = QPushButton("Ограничения")
        self.ft_details_btn.setToolTip("Показать полное обоснование шаблона, оговорки модели слотов, сравнение с Loadout и пояснения позиций.")
        self.ft_details_btn.clicked.connect(self.show_fit_notes)
        r1.addWidget(self.ft_details_btn)

        self.ft_preset_combo.currentIndexChanged.connect(self._on_ft_preset_ui_changed)
        self.ft_ship_combo.currentIndexChanged.connect(lambda *_a: self.ft_rebuild_fit())
        self.ft_fill_cargo_chk.toggled.connect(lambda *_a: self.ft_rebuild_fit())
        self._refresh_ft_anchor_items()
        self.ft_rebuild_fit()
        self.fit_tab = page
        _ti = self.tabs.addTab(page, "Оснащение (фит)")
        # N-10 (вердикт 08 §7.2): тултип вкладки дословно.
        self.tabs.setTabToolTip(_ti, "Сборка корабля: модули, броня, план "
                                     "закупки, инженерия (справка).")

    def ft_rebuild_fit(self, *_args):
        ship = self._ft_selected_ship()
        if ship is None:
            self._fit_result = None
            self.ft_table.setRowCount(0)
            self.ft_summary_label.setText("Каталог кораблей недоступен — фит построить нельзя.")
            self._update_fit_cost_line(None)
            self._ft_refresh_bulkhead_combo(None)
            self._ft_update_bulkhead_info_label()
            self._refresh_eng_calc()
            return None
        # Волна 2 (вердикт §7.4): каталог бронь для выбранного корабля — до
        # чтения выбора; сигналы комбо заблокированы внутри (рекурсии нет).
        self._ft_refresh_bulkhead_combo(ship)
        pk = self.ft_preset_combo.currentData() or "laser_mining"
        include_keys = {k for k, cb in self.ft_item_checks.items() if cb.isChecked()}
        ld = None
        try:
            ld = equipment_engine.read_player_installed_loadout()
        except Exception:  # noqa: BLE001
            ld = None
        player_ship_label = ld.get("ship_label") if ld else ""
        if ld and ld.get("ship_id"):
            for s in self._equip_catalog().get("ships") or []:
                if s["id"] == ld["ship_id"] and not player_ship_label:
                    player_ship_label = s["name"]
                    break
        pp_combo = getattr(self, "ft_pp_rating_combo", None)
        res = fit_engine.build_fit(
            pk, ship, self._equip_catalog().get("modules") or [],
            installed_items=(ld.get("item_list") if ld else None),
            player_ship_id=(ld.get("ship_id") if ld else None),
            player_ship_label=player_ship_label,
            include_keys=include_keys, fill_cargo=self.ft_fill_cargo_chk.isChecked(),
            pp_rating=((pp_combo.currentData() or "A") if pp_combo is not None else "A"),
            core_modules=self._equip_catalog().get("core_modules"),
            core_by_symbol=self._equip_catalog().get("core_by_symbol"))
        # Волна 2 (вердикт §7.1): масса выбранной брони корпуса — ЕДИНАЯ точка
        # прибавки fit_engine.compute_power_stats(bulkhead_mass_t=...); сырое
        # значение из ed.db ship_bulkheads. «Не выбрана» (None) — стоковое
        # поведение без изменений: голый корпус, прибавка массы 0.0. Дальше всё
        # работает через существующую цепочку: mass_total_t → _fit_jump_info →
        # compute_jump_range(mass_override_t=...) (правками jump_range.py не нужно).
        bh_sel = self._ft_selected_bulkhead()
        if bh_sel is not None and res.get("power_stats") is not None:
            res["power_stats"] = fit_engine.compute_power_stats(
                ship, res["positions"],
                self._equip_catalog().get("core_modules"),
                self._equip_catalog().get("core_by_symbol"),
                pp_rating=((pp_combo.currentData() or "A") if pp_combo is not None else "A"),
                installed_items=(ld.get("item_list") if ld else None),
                comparison_active=res["comparison_active"],
                bulkhead_mass_t=float(bh_sel.get("mass") or 0.0))
        # FIX-15 (D20 вердикта, арбитраж №1): рейтинг энергоблока, УСТАНОВЛЕННОГО
        # на корабле (из symbol Loadout) — расчёт при этом остаётся по выбранному
        # в комбо рейтингу (дефолт «A» сохранён намеренно).
        self._ft_installed_pp = self._ft_installed_pp_rating(ld)
        self._fit_result = res
        self._fit_plan = None
        # FIX-8 (D10 вердикта): On/Health установленных модулей из Loadout.
        # Потребление экземпляров повторяет порядок fit_engine (позиции по порядку,
        # счётчик по symbol) — видимость статуса, арифметику не меняет (арбитраж №2).
        det_pool: dict = {}
        for d in (ld or {}).get("items_detail") or []:
            det_pool.setdefault(str(d.get("item") or "").lower(), []).append(d)
        t = self.ft_table
        t.setRowCount(len(res["positions"]))
        for i, p in enumerate(res["positions"]):
            if p["fitted"]:
                mod_txt = equipment_engine.module_label(p["module"])
                if p["installed"] is False:
                    status = "Нужно купить"
                elif p["installed"] is True:
                    status = "Уже стоит" + self._ft_installed_status_suffix(p, det_pool)
                else:
                    status = "В комплекте"
                cost_txt = self._fmt_cr(p["cost"])
                reason_txt = p.get("why") or ""
            else:
                mod_txt = "— (не помещается в слоты)"
                status = "НЕ ВЛЕЗАЕТ"
                cost_txt = "~" + self._fmt_cr(p["cost"]) if p.get("cost") else "—"
                reason_txt = (p.get("reason") or "") + ". " + (p.get("why") or "")
            vals = [p["label"], mod_txt, p["slot_label"], status, cost_txt, "%g" % p["mass"], reason_txt]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                # Этап 08 (UXP-7, контур 2): нормализация тултипов ячеек.
                if c == 0:
                    it.setData(Qt.ItemDataRole.UserRole, i)
                    # Этап 08 (U1-1): полный текст позиции в тултипе
                    set_item_tooltip(it, str(val))
                elif c in (2, 4, 5):
                    # Этап 08 (U1-1/U5-6): слот/стоимость/масса — тултип
                    set_item_tooltip(it, str(val))
                if not p["fitted"]:
                    bg_c, fg_c = _cell_contrast_colors("bad")
                    it.setBackground(bg_c)
                    it.setForeground(fg_c)
                elif p["installed"] is True and c == 3:
                    bg_c, fg_c = _cell_contrast_colors("ok")
                    it.setBackground(bg_c)
                    it.setForeground(fg_c)
                if c in (1, 3, 6):
                    set_item_tooltip(
                        it, (str(val) + "\n" if c == 3 else "")
                        + str(p.get("why") or ""))
                t.setItem(i, c, it)
        warn_s = (" ВНИМАНИЕ: не поместилось позиций — %d (см. красные строки)." % res["unplaced_count"]
                  if res["unplaced_count"] else "")
        # FIX-20 (D12 вердикта): заметка про лимпеты в трюме — для пресетов с
        # LC-контроллерами (ёмкость хранения LC в ed.db нет — GAP-9, сегодня минимум).
        limpet_s = ""
        if any(p.get("fitted") and p.get("grp") in ("cc", "pc") for p in res["positions"]):
            limpet_s = (" Покупные лимпеты занимают трюм: 1 лимпет = 1 т; ёмкость хранения "
                        "LC-контроллеров — см. игру (в каталоге нет).")
        self.ft_summary_label.setText(
            "«%s» → корабль %s: позиций %d. Масса модулей: %g т; трюм от Cargo Rack в раскладке: %d т. "
            "Каталожная цена размещённого комплекта: %s. Ориентир бюджета на покупку (недостающего): %s."
            % (res["preset_title"], res["ship_name"], len(res["positions"]), res["mass_fit_modules_t"],
               res["cargo_added_t"], self._fmt_cr(res["cost_total_cr"]), self._fmt_cr(res["cost_to_buy_cr"]))
            + limpet_s + warn_s)
        self._update_fit_cost_line(res)
        self.ft_comp_label.setText(res["comparison_note"])
        self._render_fit_power_label(res)
        self._ft_update_bulkhead_info_label()
        self._ft_populate_pad_tooltip()
        # N6: экран «Инженерия-расчёт» — ОТДЕЛЬНАЯ оценка поверх нового фита
        # (итоги фита выше не меняются; вердикт 07 §1.2 binding).
        self._refresh_eng_calc()
        return res

    def _ft_populate_pad_tooltip(self):
        if getattr(self, "ft_pad_chk", None) is not None:
            # QA-круг 1 N-1-new (план 08 §1.3): динамический тултип — через
            # обёртку нормализатора (§2 стандарта тултипов).
            set_widget_tooltip(
                self.ft_pad_chk,
                "Учитывать посадочный пад корабля ФИТА (%s) — станция покупки должна принимать корабль такого размера."
                % ((self._ft_selected_ship() or {}).get("pad_size") or "?"))

    def _update_fit_cost_line(self, res):
        """Пункт 6 (волна 4): строка сводки «Цена фита … Rebuy (повторная
        покупка) [ОЦЕНКА] … (страховка Y%)» через app/fit_cost.py (каталожные
        цены ed.db). Модуль не готов или ошибка расчёта — честная строка;
        на сам фит и его пересборку строка цены не влияет."""
        lbl = self.ft_cost_label
        if res is None:
            lbl.setVisible(False)
            return
        try:
            from app import fit_cost
        except ImportError:
            lbl.setText("Цена фита / Rebuy: модуль app/fit_cost.py ещё не готов — "
                        "появится после интеграции волной 4A.")
            lbl.setVisible(True)
            return
        try:
            ship = self._ship_by_id(res.get("ship_id")) or res.get("ship_id")
            r = fit_cost.compute_fit_cost(ship, res.get("positions") or [])
            lbl.setText(r.summary or "")
            lbl.setVisible(bool(r.summary))
        except Exception as exc:  # noqa: BLE001
            lbl.setText("Цена фита / Rebuy: ошибка расчёта — %s" % exc)
            lbl.setVisible(True)

    def _ft_route_clicked(self):
        """Пункт 7 (волна 4): «Маршрут поездок» — порядок объезда остановок
        плана закупки (app/route_order.py, nearest-neighbour от якоря позиции
        журнала): колонка «Порядок» таблицы плана + текст плеч. Эвристика
        порядка, НЕ оптимум."""
        plan = getattr(self, "_fit_plan", None)
        if not plan or not plan.get("stops"):
            self._ft_route = None
            self.ft_plan_status_label.setText(
                "Маршрут поездок: план закупки ещё не построен — сначала постройте "
                "план («Найти в БД (без сети)» / «Синхронизировать и план»), затем можно "
                "считать порядок объезда остановок.")
            return
        try:
            from app import route_order
        except ImportError:
            self.ft_plan_status_label.setText(
                "Маршрут поездок: модуль app/route_order.py ещё не готов — "
                "появится после интеграции волной 4A.")
            return
        try:
            loc = journal_tracker.read_current_location()
        except Exception:  # noqa: BLE001 — журнал недоступен — fallback комбо
            loc = None
        anchor_name = str((loc or {}).get("system") or "").strip()
        anchor_src = "позиция журнала"
        if not anchor_name:
            anchor_name = self.ft_anchor_combo.currentText().strip()
            anchor_src = "комбо «Точка отсчёта» (журнал не найден)"
        if not anchor_name:
            self.ft_plan_status_label.setText(
                "Маршрут поездок: нет точки отсчёта — позиция журнала пуста и "
                "комбо «Точка отсчёта» пусто; укажите систему отсчёта.")
            return
        anchor_xyz = (self._equip_catalog().get("systems_xyz") or {}).get(anchor_name.lower())
        ship_id = str((getattr(self, "_fit_result", None) or {}).get("ship_id") or "")
        jr = None
        jr_calc = False  # Волна 2 (вердикт §7.1): расчёт по голому корпусу или fallback настроек
        if ship_id:
            try:
                jr = route_order.compute_ship_jump_range(ship_id)
                jr_calc = True
            except Exception:  # noqa: BLE001 — корабль не распознан — настройки
                jr = None
        if not jr or jr <= 0:
            jr = effective_jump_range_ly(self._settings)
        try:
            order = route_order.order_route(plan["stops"], anchor_name, anchor_xyz, jr)
        except ValueError as exc:
            self.ft_plan_status_label.setText("Маршрут поездок: %s" % exc)
            return
        self._ft_route = order
        self._populate_ft_order_column(order)
        # Волна 2 (вердикт §7.1): дальность в расчёте плеч — ЧИСТАЯ оценка по
        # голому корпусу (route_order.compute_ship_jump_range → jump_range без
        # mass_override_t): оговорка обязательна; код route_order.py не правится.
        bare_note = " — оценка по голому корпусу, броня не учтена" if jr_calc else ""
        self.ft_plan_status_label.setText(
            "Маршрут поездок: порядок объезда %d остановок посчитан (якорь «%s» — %s; "
            "дальность прыжка %.1f ly%s). Порядок — эвристика «ближайший сосед», НЕ "
            "оптимум; полные строки плеч открыты в окне."
            % (len(order.order), anchor_name, anchor_src, jr, bare_note))
        route_txt = route_order.route_text(order)
        if jr_calc:
            route_txt += ("\n\nДальность прыжка в расчёте плеч — оценка по голому "
                          "корпусу, броня не учтена (масса брони из комбо «Тип брони "
                          "корпуса» в этот расчёт не входит).")
        _show_text_dialog(self, "Маршрут поездок (план закупки)", route_txt)

    def _populate_ft_order_column(self, order):
        """Пункт 7 (волна 4): заполнить колонку «Порядок» таблицы плана
        order_index посчитанного маршрута (сопоставление остановок по market_id;
        остановка без координат/ключа — колонка пуста, честно)."""
        t = self.ft_plan_table
        stops = (getattr(self, "_fit_plan", None) or {}).get("stops") or []
        idx_by_mid: dict = {}
        for st in order.order or []:
            mid = st.get("market_id")
            if mid is not None:
                idx_by_mid.setdefault(mid, st.get("order_index"))
        for r in range(t.rowCount()):
            it0 = t.item(r, 0)
            i = it0.data(Qt.ItemDataRole.UserRole) if it0 is not None else None
            if not isinstance(i, int) or not (0 <= i < len(stops)):
                continue
            oi = idx_by_mid.get(stops[i].get("market_id"))
            txt = "" if oi is None else str(oi)
            cell = t.item(r, 8)
            if cell is None:
                cell = QTableWidgetItem(txt)
                t.setItem(r, 8, cell)
            else:
                cell.setText(txt)
            cell.setToolTip(
                ("Порядок объезда из «Маршрут поездок»: %s-я остановка маршрута. "
                 "Эвристика порядка, НЕ оптимум." % oi) if oi is not None
                else "Порядок объезда: остановка не получила номер маршрута "
                     "(нет market_id/координат) — честно пусто.")

    def _export_fit_clicked(self):
        """Пункт 8 (волна 4): «Экспорт фита…» — текст текущего фита
        (app/fit_export.py) в папку exports пользовательского каталога."""
        res = getattr(self, "_fit_result", None)
        if res is None:
            res = self.ft_rebuild_fit()
        if res is None:
            QMessageBox.warning(
                self, "Экспорт фита",
                "Фит не построен — экспортировать нечего. Выберите корабль и пресет "
                "и нажмите «Пересобрать».")
            return
        try:
            from app import fit_export
        except ImportError:
            QMessageBox.warning(
                self, "Экспорт фита",
                "Модуль app/fit_export.py ещё не готов — появится после интеграции "
                "волной 4A.")
            return
        try:
            content = fit_export.build_fit_text(res)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Экспорт фита",
                                "Ошибка подготовки текста фита — %s" % exc)
            return
        ship_tag = str(res.get("ship_id") or "ship")
        pk = self.ft_preset_combo.currentData() or "laser_mining"
        path, msg = fit_export.export_text(content, "fit_%s_%s" % (ship_tag, pk))
        if path:
            self.region_tray_message.emit("Экспорт фита", msg)
        else:
            QMessageBox.warning(self, "Экспорт фита", msg)

    def _export_plan_clicked(self):
        """Пункт 8 (волна 4): «Экспорт плана…» — текст плана закупки
        (app/fit_export.py); если посчитан «Маршрут поездок» — строки маршрута
        добавляются в файл. Пустой план не экспортируется — честно."""
        plan = getattr(self, "_fit_plan", None)
        if not plan or not plan.get("stops"):
            self.ft_plan_status_label.setText(
                "Экспорт плана: план закупки ещё не построен — экспортировать нечего. "
                "Сначала постройте план («Найти в БД (без сети)» / «Синхронизировать и план»).")
            return
        try:
            from app import fit_export
        except ImportError:
            self.ft_plan_status_label.setText(
                "Экспорт плана: модуль app/fit_export.py ещё не готов — появится "
                "после интеграции волной 4A.")
            return
        try:
            content = fit_export.build_shopping_plan_text(plan)
            rt = getattr(self, "_ft_route", None)
            if rt is not None:
                from app import route_order
                content += "\n\n" + route_order.route_text(rt)
        except Exception as exc:  # noqa: BLE001
            self.ft_plan_status_label.setText(
                "Экспорт плана: ошибка подготовки текста — %s" % exc)
            return
        anchor = self.ft_anchor_combo.currentText().strip() or "plan"
        anchor_tag = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in anchor)
        path, msg = fit_export.export_text(content, "plan_%s" % anchor_tag)
        if path:
            self.region_tray_message.emit("Экспорт плана", msg)
        else:
            QMessageBox.warning(self, "Экспорт плана", msg)

    def _trip_history_clicked(self):
        """Пункт 10 (волна 6): «История рейсов из журнала» — сессии/рейсы по
        файлам Journal.*.log каталога журнала (те же пути, что у соседних
        кнопок; game_session.list_trip_history). Пустой журнал — честное
        сообщение format_trip_history_text. CR/ч — модель, как есть (model_note).
        R72-1: кап числа файлов — не более TRIP_HISTORY_MAX_FILES самых
        свежих по mtime (полный обход каталога за годы накопленных журналов
        блокировал UI-поток: замер ревью 43 МБ/200 файлов → 3.74 с); при
        M > N — честная пометка «показаны N последних файлов журнала из M»."""
        try:
            db_path = None
            try:
                from app.paths import project_root
                _p = project_root() / "knowledge" / "ed.db"
                db_path = _p if _p.is_file() else None
            except Exception:  # noqa: BLE001 — нет ed.db — имена товара из журнала
                db_path = None
            rows = game_session.list_trip_history(
                db_path=db_path, limit=TRIP_HISTORY_MAX_FILES)
            text = game_session.format_trip_history_text(rows)
            total = None
            try:
                jdir = journal_tracker.default_journal_dir()
                if jdir is not None:
                    total = len(list(jdir.glob("Journal.*.log")))
            except OSError:
                total = None
            if total is not None and total > TRIP_HISTORY_MAX_FILES:
                text += ("\n\nПоказаны %d последних файлов журнала из %d "
                         "(кап чтения UI-потока: самые свежие по времени "
                         "изменения; остальные файлы не разбирались)."
                         % (TRIP_HISTORY_MAX_FILES, total))
        except Exception as exc:  # noqa: BLE001 — сбой чтения не роняет блок
            QMessageBox.information(
                self, "История рейсов из журнала",
                "Не удалось прочитать историю рейсов: %s" % exc)
            return
        _show_text_dialog(
            self, "История рейсов из журнала (сессия = файл Journal.*.log)", text)

    def _ft_compare_clicked(self):
        """Пункт 16 (волна 6): «Сравнить сборки» — диалог с ДВУМЯ селекторами
        (пресет+корабль A vs B) и дельта-таблица (app/fit_compare.compare_fits).
        Прыжок — оценка от базового FSD пресета (spec НЕ поддерживает явный
        FSD из фита); цены каталожные; расчётные величины — [ОЦЕНКА]."""
        try:
            from app import fit_compare
        except ImportError:
            QMessageBox.warning(
                self, "Сравнить сборки",
                "Модуль app/fit_compare.py ещё не готов — появится после "
                "интеграции волной 5B.")
            return
        ships = self._equip_catalog().get("ships") or []
        if not ships:
            QMessageBox.warning(
                self, "Сравнить сборки",
                "Каталог кораблей недоступен — сравнивать нечего. "
                "Выполните синхронизацию/пересборку каталога.")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Сравнить сборки (дельта B − A)")
        dlg.resize(780, 540)
        lay = QVBoxLayout(dlg)
        sel_lay = QGridLayout()
        combo_a_preset = QComboBox()
        combo_b_preset = QComboBox()
        combo_a_ship = QComboBox()
        combo_b_ship = QComboBox()
        for combo in (combo_a_preset, combo_b_preset):
            for k, title in fit_engine.preset_choices_meta():
                combo.addItem(title, k)
        for combo in (combo_a_ship, combo_b_ship):
            for s in ships:
                combo.addItem(str(s.get("name") or s.get("id") or "?"),
                              s.get("id"))
        cur_pk = self.ft_preset_combo.currentData()
        for combo in (combo_a_preset, combo_b_preset):
            idx = combo.findData(cur_pk)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
        cur_ship = self.ft_ship_combo.currentData()
        ia = combo_a_ship.findData(cur_ship)
        combo_a_ship.setCurrentIndex(ia if ia >= 0 else 0)
        ib = combo_b_ship.findData(cur_ship)
        if ib < 0:
            ib = 1 if combo_b_ship.count() > 1 else 0
        combo_b_ship.setCurrentIndex(ib)
        # Две строки на сборку (A/B) — диалог читается и на окне 1100 px
        # (одна строка из четырёх виджетов давала минимум ~1312 px)
        sel_lay.addWidget(QLabel("Сборка A — пресет:"), 0, 0)
        sel_lay.addWidget(combo_a_preset, 0, 1)
        sel_lay.addWidget(QLabel("Сборка A — корабль:"), 1, 0)
        sel_lay.addWidget(combo_a_ship, 1, 1)
        sel_lay.addWidget(QLabel("Сборка B — пресет:"), 2, 0)
        sel_lay.addWidget(combo_b_preset, 2, 1)
        sel_lay.addWidget(QLabel("Сборка B — корабль:"), 3, 0)
        sel_lay.addWidget(combo_b_ship, 3, 1)
        lay.addLayout(sel_lay)
        result = QTextEdit()
        result.setReadOnly(True)
        status = QLabel("")
        status.setWordWrap(True)
        status.setStyleSheet(_muted_style())
        status.setText("Выберите пресеты и корабли A/B и нажмите «Сравнить». "
                       "Прыжок — оценка от базового FSD пресета.")

        def _run():
            spec_a = {"preset": combo_a_preset.currentData(),
                      "ship": combo_a_ship.currentData()}
            spec_b = {"preset": combo_b_preset.currentData(),
                      "ship": combo_b_ship.currentData()}
            try:
                cmp_ = fit_compare.compare_fits(spec_a, spec_b)
            except ValueError as exc:
                result.setPlainText("")
                status.setText("Сравнение не выполнено: %s" % exc)
                return
            except Exception as exc:  # noqa: BLE001
                result.setPlainText("")
                status.setText("Сравнение: ошибка расчёта — %s" % exc)
                return
            result.setPlainText(fit_compare.format_comparison_text(cmp_))
            # Волна 2 (вердикт §7.1): fit_compare строит фиты стоковым расчётом
            # (без массы брони) — оговорка честная; fit_compare.py — вне правок
            # исполнителя волны 2 (матрица файлов вердикта §11).
            status.setText("Готово: дельта B − A; расчётные величины — [ОЦЕНКА]; "
                           "прыжок — оценка от базового FSD пресета; цены "
                           "каталожные (не станционные); массы — по голому корпусу "
                           "(броня из комбо «Тип брони корпуса» в сравнение не входит).")

        btn = QPushButton("Сравнить")
        btn.setToolTip("Посчитать дельта-таблицу двух выбранных сборок "
                       "(по локальному каталогу, без сети).")
        btn.clicked.connect(_run)
        lay.addWidget(btn)
        lay.addWidget(status)
        lay.addWidget(result, 1)
        # Ссылки для тестов (offscreen-проверка без модального exec)
        dlg._cmp_run_btn = btn
        dlg._cmp_status = status
        dlg._cmp_result = result
        dlg._cmp_combo_a_preset = combo_a_preset
        dlg._cmp_combo_b_preset = combo_b_preset
        self._ft_compare_dlg = dlg
        dlg.show()

    def _ft_dps_clicked(self):
        """Пункт 19 (волна 6): «Сырой DPS: агрегация» — сырая агрегация DPS по
        оружию текущего фита (app/combat_math.aggregate_dps), БЕЗ модели
        проникновения брони/резистов. Майнинг-лазеры (grp 'ml') исключены —
        пометка в тултипе кнопки. Пустой агрегат — честный текст."""
        res = getattr(self, "_fit_result", None)
        if res is None:
            res = self.ft_rebuild_fit()
        if res is None:
            QMessageBox.warning(
                self, "Сырой DPS",
                "Фит не построен — агрегировать DPS не из чего. Выберите "
                "корабль/пресет и нажмите «Пересобрать».")
            return
        try:
            from app import combat_math
        except ImportError:
            QMessageBox.warning(
                self, "Сырой DPS",
                "Модуль app/combat_math.py ещё не готов — появится после "
                "интеграции волной 5B.")
            return
        positions = [p for p in (res.get("positions") or [])
                     if isinstance(p, dict) and p.get("grp") != "ml"]
        try:
            summary = combat_math.aggregate_dps(positions)
            text = combat_math.format_dps_text(summary)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Сырой DPS",
                                "Ошибка агрегации DPS — %s" % exc)
            return
        _show_text_dialog(
            self, "Сырой DPS по оружию фита (без модели брони/резистов)", text)

    def _ft_short_pos_label(self, p: dict) -> str:
        m = p.get("module") or {}
        extra = " (турель)" if m.get("mount") == "T" else (" (гимбал)" if m.get("mount") == "G" else "")
        base = "%s [%s %s]%s" % (m.get("name") or p.get("label"), p.get("cls"), p.get("rating"), extra)
        # FIX-4: метки редкости (Powerplay/entitlement/корабельная/preEng) — в план закупки
        marks = m.get("rarity_marks")
        if marks:
            base += " | " + "; ".join(str(x) for x in marks)
        return base

    def _ft_positions_to_buy(self) -> list:
        fit = self._fit_result or self.ft_rebuild_fit()
        if not fit:
            return []
        out = []
        for p in fit["positions"]:
            if not p["fitted"] or not p.get("module") or not p.get("symbol"):
                continue
            if self.ft_skip_installed_chk.isChecked() and p["installed"] is True:
                continue
            out.append({"pos_key": p["key"], "label": self._ft_short_pos_label(p),
                        "symbol": p["symbol"], "cost": p["cost"]})
        return out

    def build_fit_shopping_plan(self, *_args):
        if self._fit_result is None:
            self.ft_rebuild_fit()
        fit = self._fit_result
        if fit is None:
            return None
        anchor = self.ft_anchor_combo.currentText().strip()
        if not anchor:
            self.ft_plan_status_label.setText("Укажите систему «От системы» для поиска магазинов фита.")
            return None
        pos_list = self._ft_positions_to_buy()
        cm_mod, _ = self._equip_cost_maps()
        cat = self._equip_catalog()
        only_sys = self.ft_only_system_chk.isChecked()
        radius = float(self.ft_radius_spin.value())
        ship_pad = fit.get("pad_size") if self.ft_pad_chk.isChecked() else None
        plan = equipment_engine.plan_shopping(
            pos_list, sync_service.local_cache_db_path(), anchor_name=anchor,
            anchor_xyz=cat.get("systems_xyz", {}).get(anchor.lower()),
            radius_ly=radius, only_system=only_sys,
            max_jumps=self.ft_max_jumps_spin.value() or None,
            max_ls=float(self.ft_max_ls_spin.value() or 0) or None,
            ship_pad=ship_pad, jump_range_ly=effective_jump_range_ly(self._settings),
            catalog_cost_by_symbol=cm_mod)
        if plan.get("meta", {}).get("error"):
            self._fit_plan = None
            self._ft_plan_text = ""
            self._ft_route = None
            self.ft_plan_table.setRowCount(0)
            self.ft_plan_status_label.setText(str(plan["meta"]["error"]))
            return None
        self._fit_plan = plan
        self._ft_route = None
        self._ft_plan_text = equipment_engine.shopping_plan_text(
            plan, title="План закупки: «%s» для корабля %s" % (fit["preset_title"], fit["ship_name"]))
        t = self.ft_plan_table
        t.setRowCount(len(plan["stops"]))
        for i, st in enumerate(plan["stops"]):
            items_short = "; ".join("%s ×%d" % (it["label"], it["qty"]) for it in st.get("items") or [])
            age_txt = st.get("age_text") or "нет даты"
            if st.get("stale"):
                age_txt += " [>30 дн.]"
            ls_txt = "%.0f" % st["distance_ls"] if st.get("distance_ls") is not None else "—"
            # Пункт 7 (волна 4): колонка «Порядок» — порядок объезда из
            # «Маршрут поездок» (заполняется _populate_ft_order_column)
            vals = [str(i + 1), st["station_name"], st["system_name"], items_short,
                    self._fmt_cr(st["stop_cost"]), "%g" % st["distance_ly"], ls_txt, age_txt, ""]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                if c == 0:
                    it.setData(Qt.ItemDataRole.UserRole, i)
                if c == 3:
                    it.setToolTip("\n".join("%s ×%d — %s CR" % (
                        x["label"], x["qty"],
                        self._fmt_cr(x["unit_price"]) + ("/шт. (каталожная)" if x["price_kind"] == "catalog" else "/шт.")
                        if x.get("unit_price") else "—") for x in st.get("items") or []))
                if c == 7:
                    # A2 (волна 3): единый язык возраста — тултип источника
                    it.setToolTip("%s\n%s" % (age_txt, AGE_TIP_DOWNLOAD))
                if c == 7 and st.get("stale"):
                    bg_c, fg_c = _cell_contrast_colors("warn")
                    it.setBackground(bg_c)
                    it.setForeground(fg_c)
                t.setItem(i, c, it)
        msg = ("План готов: остановок %d; закрыто позиций %d из %d; сумма по известным ценам %s."
               % (len(plan["stops"]), plan["positions_covered"], plan["positions_total"], self._fmt_cr(plan["total_cost"])))
        if plan["uncovered"]:
            miss_names = [self._ft_short_missing_name(u) for u in plan["uncovered"]]
            shown = ", ".join(miss_names[:5]) + (" и ещё %d" % (len(miss_names) - 5) if len(miss_names) > 5 else "")
            msg += (" НЕ НАЙДЕНО в этом охвате/фильтрах (%d поз.): %s — расширьте радиус, ослабьте фильтры "
                    "прыжков/LS/пада, включите галочку «Любой класс/рейтинг этого названия» на вкладке "
                    "«Где купить» или выполните синхронизацию." % (len(miss_names), shown))
        if not pos_list:
            msg = "Все отмеченные позиции уже стоят на вашем корабле (или все галочки позиций сняты) — покупать ничего не нужно."
        elif plan.get("meta", {}).get("stations_in_scope") == 0:
            msg += " В local_cache.db сейчас НЕТ станций в этом охвате — нажмите «Синхронизировать и план» (или импортируйте станцию из файлов игры на вкладке «Где купить»)."
        self.ft_plan_status_label.setText(msg)
        return plan

    def _ft_short_missing_name(self, p: dict) -> str:
        return str(p.get("label") or p.get("symbol") or "—")

    def _open_ft_position_details(self, row: int):
        if not self._fit_result or row < 0 or row >= len(self._fit_result["positions"]):
            return
        p = self._fit_result["positions"][row]
        m = p.get("module") or {}
        lines = ["Позиция шаблона: %s" % p["label"], "Назначение (почему в шаблоне): %s" % p.get("why"), ""]
        if p["fitted"]:
            sym = p.get("symbol") or m.get("symbol") or ""
            ru = i18n.module_name_ru(sym)
            mount = m.get("mount") or ""
            spec = "%s %s" % (p["cls"], p["rating"] or "")
            if mount == "T":
                spec += ", турель"
            elif mount == "G":
                spec += ", гимбал"
            en = m.get("name") or m.get("item_name") or sym or "—"
            lines += (["Модуль (RU): %s [%s]" % (ru, spec.strip())] if ru
                      else ["Модуль (RU): в локальном словаре не найден (ниже английское название)"])
            lines += ["Модуль (EN): %s" % en,
                      "Системный символ: %s" % p["symbol"],
                      "Класс/рейтинг: %s / %s" % (p["cls"], p["rating"]),
                      "Слот размещения: %s (размер слота %d)" % (p["slot_label"], p["slot_size"]),
                      "Цена каталожная: %s | масса: %g т" % (self._fmt_cr(p["cost"]), p["mass"]),
                      "Грузоподъёмность этого модуля (если трюм): %d т" % (p.get("cargo_t") or 0),
                      "У игрока на корабле: %s" % ("да, подтверждено Loadout" if p["installed"] is True else ("нет / не найдено в Loadout" if p["installed"] is False else "сверка не проводилась"))]
        else:
            lines += ["Статус: НЕ ПОМЕСТИЛОСЬ на выбранный корабль", "Причина: %s" % p["reason"],
                      "Оценка цены такого модуля наименьшего класса: %s" % self._fmt_cr(p["cost"])]
        lines += ["", "Ограничения модели раскладки:"] + self._fit_result["notes"]
        _show_text_dialog(self, "Позиция фита — %s" % p["label"], "\n".join(lines))

    # ---------------- подвкладка «3. Корабли под метод»

    def _on_fit_subtab_changed(self, index: int):
        if index == 2:
            self._refresh_ship_guide()
        elif index == 3:
            # Этап 07: справочник инженерии перечитывается при входе на
            # подвкладку (датасет мог появиться между запусками окна).
            self._refresh_eng_table()
        elif index == 4:
            # N6: экран «Инженерия-расчёт» перечитывается при входе на
            # подвкладку (фит/датасет/таксономия могли измениться).
            self._refresh_eng_calc()

    # === Этап 07: подвкладка «4. Инженерия (справка)» (вердикт 07 §4) ===
    # СПРАВОЧНЫЙ просмотр: итоги фита (ft_summary_label, энергобаланс,
    # живучесть, прыжок) НЕ пересчитываются и не меняются (OI-6).

    _ENG_PLATE_FALLBACK = (
        "Справочник инженерии недоступен: файл данных не найден или "
        "повреждён. Инженерные модификации в расчётах фита не моделируются — "
        "подробнее: «Помощь», тема «Инженерия…». Остальные экраны фита не "
        "меняются.")

    def _refresh_eng_table(self):
        """Плашка-источник + строки справочной таблицы (§4.4). Датасет
        отсутствует/битый — честный fallback; исключение НЕ пробрасываем."""
        if not hasattr(self, "ft_eng_table"):
            return
        try:
            dataset = engineering_lookup.load_dataset()
        except Exception:  # noqa: BLE001 — мягкое чтение (прецедент i18n)
            dataset = None
        if dataset is None:
            self.ft_eng_source_label.setText(self._ENG_PLATE_FALLBACK)
            self.ft_eng_apply_chk.setVisible(False)
            self._eng_all_rows = []
        else:
            meta = dataset.get("meta")
            meta = meta if isinstance(meta, dict) else {}
            date = str(meta.get("dataset_date") or "—")
            sha = str(meta.get("commit_sha") or "")
            short_sha = sha[:7] if sha else "—"
            # Дословный шаблон плашки — вердикт 07 §4.4.
            self.ft_eng_source_label.setText(
                "Данные инженерии: источник от %s, коммит %s (coriolis-data "
                "blueprints; данные — IP Frontier Developments, личное "
                "справочное извлечение). Значения справочные [ОЦЕНКА], "
                "односторонний справочник; на итоги фита не влияют."
                % (date, short_sha))
            self.ft_eng_apply_chk.setVisible(True)
            try:
                self._eng_all_rows = engineering_lookup.build_rows(dataset)
            except Exception:  # noqa: BLE001 — битый датасет не роняет окно
                self._eng_all_rows = []
        # Комбо «Группа модулей:» (нормализованные категории, §4.1).
        combo = self.ft_eng_group_combo
        cur = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("Все группы", None)
        for cat in engineering_lookup.categories_from_rows(self._eng_all_rows):
            combo.addItem(cat, cat)
        idx = combo.findData(cur)
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        combo.blockSignals(False)
        self._apply_eng_filter()

    def _apply_eng_filter(self):
        """Фильтры справочной таблицы: поиск по имени + комбо групп (§4.1)."""
        if not hasattr(self, "ft_eng_table"):
            return
        q = (self.ft_eng_search_edit.text() or "").strip().lower()
        grp = self.ft_eng_group_combo.currentData()
        rows = []
        for r in self._eng_all_rows:
            if grp and r.get("category_en") != grp:
                continue
            if q:
                hay = " ".join((str(r.get(k) or "") for k in
                                ("category_en", "name_ru", "fdname",
                                 "effect_name", "gist_ru"))).lower()
                if q not in hay:
                    continue
            rows.append(r)
        self._eng_filtered_rows = rows
        self._sort_eng_filtered()
        self._populate_eng_table()

    def _on_eng_header_clicked(self, col: int):
        if col == self._eng_sort_col:
            self._eng_sort_reverse = not self._eng_sort_reverse
        else:
            self._eng_sort_col = col
            self._eng_sort_reverse = False
        self._sort_eng_filtered()
        self._populate_eng_table()

    def _sort_eng_filtered(self):
        keys = ("category_en", "name_ru", "fdname", "gist_ru", "values",
                "note", "values_full")
        col = self._eng_sort_col
        if col is None or col >= len(keys):
            return
        key = keys[col]
        self._eng_filtered_rows.sort(
            key=lambda r: str(r.get(key) or ""),
            reverse=self._eng_sort_reverse)

    def _populate_eng_table(self):
        if not hasattr(self, "ft_eng_table"):
            return
        t = self.ft_eng_table
        # isHidden() (а не isVisible()): чекбокс скрывается при отсутствии
        # датасета setVisible(False); в тестах окно может быть не показано.
        show_mods = bool(self.ft_eng_apply_chk.isChecked()
                         and not self.ft_eng_apply_chk.isHidden()
                         and self._eng_all_rows)
        headers = ["Модуль (EN)", "Название RU", "Эффект (EN)", "Суть (RU)",
                   "Значения", "Заметка"]
        if show_mods:
            headers = headers + ["С инженерией (значения по grade)"]
        if t.columnCount() != len(headers):
            t.setColumnCount(len(headers))
            t.setHorizontalHeaderLabels(headers)
            if show_mods:
                t.setColumnWidth(6, 280)
        rows = self._eng_filtered_rows
        t.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = [r.get("category_en") or "—", r.get("name_ru") or "—",
                    r.get("fdname") or "—", r.get("gist_ru") or "—",
                    r.get("values") or "—", r.get("note") or "—"]
            if show_mods:
                vals.append(r.get("values_full") or "—")
            for c, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                # Этап 08 (UXP-7, контур 2): таблица наполняется при
                # инициализации — тултипы ячеек нормализуются (§6(a) вердикта:
                # ячейки ВСЕХ таблиц проходят проверку длин).
                set_item_tooltip(it, str(val))
                if c == 2 and r.get("effect_name"):
                    set_item_tooltip(
                        it, "%s — %s" % (r.get("fdname") or "",
                                         r.get("effect_name")))
                t.setItem(i, c, it)

    def _on_ft_eng_apply_toggled(self, checked: bool):
        """Чекбокс §4.3: состояние в AppSettings.engineering_show_mods; на
        расчёт фита НЕ влияет — только колонка справочной таблицы."""
        self._settings.engineering_show_mods = bool(checked)
        try:
            save_settings(self._settings)
        except OSError as exc:
            log.warning("engineering_show_mods: не удалось сохранить: %s", exc)
        self._populate_eng_table()

    # === N6: подвкладка «5. Инженерия-расчёт [ОЦЕНКА]» ===
    # ОТДЕЛЬНЫЙ слой «оценка по данным справочника» (app/engineering_calc.py)
    # поверх базового фита: итоги fit_engine НЕ пересчитываются (вердикт
    # 07 §1.2 binding) — экраны фита остаются стоковыми. Показ — ДИАПАЗОНЫ
    # (quality-ролл случаен); отсутствие данных — честный пропуск/fallback.

    _ENG_CALC_FALLBACK_DATASET = (
        "Инженерия-расчёт недоступен: файл инженерных данных не найден или "
        "повреждён. Остальные экраны фита не меняются — базовый расчёт "
        "инженерные модификации не моделирует; подробнее: «Помощь», тема "
        "«Инженерия…».")
    _ENG_CALC_FALLBACK_TAXONOMY = (
        "Инженерия-расчёт недоступен: файл семантики применения модификаций "
        "не найден или повреждён. Остальные экраны фита не меняются; "
        "справочный просмотр — подвкладка «4. Инженерия (справка)».")

    def _refresh_eng_calc(self, *_args):
        """Плашка-источник + комбо модулей + заполнение экрана расчёта.
        Датасет/таксономия отсутствуют или битые — честный fallback
        (мягкое чтение, исключение НЕ пробрасываем)."""
        if not hasattr(self, "ft_eng_calc_table"):
            return
        try:
            dataset = engineering_lookup.load_dataset()
        except Exception:  # noqa: BLE001 — мягкое чтение (прецедент i18n)
            dataset = None
        try:
            taxonomy = engineering_calc.load_taxonomy()
        except Exception:  # noqa: BLE001 — мягкое чтение таксономии
            taxonomy = None
        self._eng_calc_dataset = dataset
        self._eng_calc_taxonomy = taxonomy
        combos = (self.ft_eng_calc_module_combo, self.ft_eng_calc_mod_combo,
                  self.ft_eng_calc_grade_combo)
        ok, reason = engineering_calc.calc_status(dataset, taxonomy)
        if not ok:
            self.ft_eng_calc_source_label.setText(
                self._ENG_CALC_FALLBACK_DATASET
                if reason == "dataset_missing"
                else self._ENG_CALC_FALLBACK_TAXONOMY)
            for combo in combos:
                combo.blockSignals(True)
                combo.clear()
                combo.setEnabled(False)
                combo.blockSignals(False)
            self._eng_calc_selections = []
            self.ft_eng_calc_table.setRowCount(0)
            self.ft_eng_calc_summary_label.setText("")
            self.ft_eng_calc_notes_label.setText("")
            return
        for combo in combos:
            combo.setEnabled(True)
        meta = dataset.get("meta") if isinstance(dataset.get("meta"), dict) else {}
        date = str(meta.get("dataset_date") or "—")
        sha = str(meta.get("commit_sha") or "")
        short_sha = sha[:7] if sha else "—"
        self.ft_eng_calc_source_label.setText(
            "Данные: снимок датасета от %s, коммит %s (coriolis-data; данные "
            "— IP Frontier Developments, личное использование). %s"
            % (date, short_sha, engineering_calc.CALC_SOURCE_LABEL))
        fit = getattr(self, "_fit_result", None)
        try:
            bh = self._ft_selected_bulkhead()
        except Exception:  # noqa: BLE001 — комбо брони может быть не готово
            bh = None
        try:
            self._eng_calc_selections = engineering_calc.build_selections(
                dataset, taxonomy, fit, bh)
        except Exception:  # noqa: BLE001 — битый датасет не роняет окно
            self._eng_calc_selections = []
        combo = self.ft_eng_calc_module_combo
        cur = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        if not self._eng_calc_selections:
            combo.addItem("— (в текущем фите нет позиций с подходящими "
                          "модификациями)", None)
        else:
            for s in self._eng_calc_selections:
                combo.addItem(s["label"], s["key"])
        idx = -1 if cur is None else combo.findData(cur)
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        combo.blockSignals(False)
        self._populate_eng_calc()

    def _on_eng_calc_module_changed(self, *_args):
        self._populate_eng_calc()

    def _on_eng_calc_mod_changed(self, *_args):
        self._populate_eng_calc()

    def _on_eng_calc_grade_changed(self, *_args):
        self._populate_eng_calc()

    def _current_eng_calc_selection(self):
        key = self.ft_eng_calc_module_combo.currentData()
        return next((s for s in self._eng_calc_selections
                     if s.get("key") == key), None)

    def _populate_eng_calc(self):
        """Таблица «до/после» + итоги + допущения для текущего выбора
        (модуль × модификация × ступень). Исключений наружу НЕ бросается:
        выбора нет — честное сообщение."""
        if not hasattr(self, "ft_eng_calc_table"):
            return
        t = self.ft_eng_calc_table
        sel = self._current_eng_calc_selection()
        # Комбо «Модификация» (выбор сохраняется по fdname при смене модуля).
        mod_combo = self.ft_eng_calc_mod_combo
        prev_fd = None
        if mod_combo.currentData() is not None:
            bps_old = (sel or {}).get("blueprints") or []
            i_cur = int(mod_combo.currentData())
            if 0 <= i_cur < len(bps_old):
                prev_fd = bps_old[i_cur].get("fdname")
        mod_combo.blockSignals(True)
        mod_combo.clear()
        if sel:
            for i, bp in enumerate(sel["blueprints"]):
                mod_combo.addItem(bp["label"], i)
        else:
            mod_combo.addItem("—", None)
        target = 0
        if sel and prev_fd:
            for i in range(mod_combo.count()):
                if sel["blueprints"][i].get("fdname") == prev_fd:
                    target = i
                    break
        mod_combo.setCurrentIndex(target)
        mod_combo.blockSignals(False)
        # Комбо «Ступень» (по умолчанию — высшая ступень выбранной модификации).
        grade_combo = self.ft_eng_calc_grade_combo
        bp_index = mod_combo.currentData()
        grades = {}
        if sel and isinstance(bp_index, int) \
                and 0 <= bp_index < len(sel["blueprints"]):
            grades = sel["blueprints"][bp_index].get("grades") or {}
        prev_grade = grade_combo.currentData()
        grade_combo.blockSignals(True)
        grade_combo.clear()
        for gk in sorted(grades, key=engineering_lookup._grade_sort_key):
            grade_combo.addItem("G%s" % gk, gk)
        idx = -1 if prev_grade is None else grade_combo.findData(prev_grade)
        if idx < 0 and grade_combo.count():
            idx = grade_combo.count() - 1
        grade_combo.setCurrentIndex(idx if idx >= 0 else 0)
        grade_combo.blockSignals(False)
        # Расчёт «до/после».
        if sel is None or not isinstance(bp_index, int) \
                or grade_combo.currentData() is None \
                or not isinstance(self._eng_calc_dataset, dict) \
                or not isinstance(self._eng_calc_taxonomy, dict):
            t.setRowCount(0)
            self.ft_eng_calc_summary_label.setText(
                "— Выберите модуль, модификацию и ступень (в текущем фите "
                "нет позиций с подходящими модификациями).")
            self.ft_eng_calc_notes_label.setText("")
            return
        ship = self._ft_selected_ship() or {}
        base_armour = ship.get("base_armour")
        base_armour = float(base_armour) if isinstance(
            base_armour, (int, float)) else None
        try:
            bh = self._ft_selected_bulkhead()
        except Exception:  # noqa: BLE001
            bh = None
        try:
            res = engineering_calc.evaluate_selection(
                getattr(self, "_fit_result", None), bh, base_armour, sel,
                bp_index, str(grade_combo.currentData()),
                self._eng_calc_dataset, self._eng_calc_taxonomy)
        except Exception as exc:  # noqa: BLE001 — сбой расчёта не роняет окно
            t.setRowCount(0)
            self.ft_eng_calc_summary_label.setText(
                "Инженерия-расчёт: ошибка расчёта — %s" % exc)
            self.ft_eng_calc_notes_label.setText("")
            return
        rows = res.get("rows") or []
        t.setRowCount(len(rows))
        for i, row in enumerate(rows):
            base_txt = "—" if row.get("base") is None \
                else "%g" % row["base"]
            if row.get("low") is None:
                rng_txt = "пропуск"
            else:
                rng_txt = "[%g, %g]" % (row["low"], row["high"])
            vals = [row.get("feature_ru") or row.get("feature") or "—",
                    base_txt, rng_txt, row.get("method") or "—",
                    row.get("note") or ""]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                set_item_tooltip(it, str(val))
                t.setItem(i, c, it)
        self.ft_eng_calc_summary_label.setText(
            self._eng_calc_summary_text(res.get("summary") or {}))
        notes_parts = [engineering_calc.COVERAGE_NOTE,
                       engineering_calc.PRICE_NOTE]
        notes_parts.extend(str(a) for a in res.get("assumptions") or [])
        notes_parts.extend(str(n) for n in res.get("notes") or [])
        self.ft_eng_calc_notes_label.setText(
            "\n".join("— " + n for n in notes_parts if n))

    def _eng_calc_summary_text(self, s: dict) -> str:
        """Блок итогов «до/после» (масса/энергобаланс/прыжок/броня/цена);
        отсутствующие величины — честные строки, числа не выдумываются."""
        tag = engineering_calc.ESTIMATE_TAG
        lines = []
        mass_total = s.get("mass_total_t")
        mass_range = s.get("mass_range")
        if isinstance(mass_total, (int, float)):
            if isinstance(mass_range, (list, tuple)) and len(mass_range) == 2:
                lines.append("Масса фита: %g т (база) → [%g, %g] т с выбранной "
                             "модификацией %s."
                             % (mass_total, mass_range[0], mass_range[1], tag))
            else:
                lines.append("Масса фита: %g т (база) — диапазон не построен "
                             "(данных нет)." % mass_total)
        balance = s.get("balance_mw")
        balance_range = s.get("balance_range")
        if isinstance(balance, (int, float)):
            if isinstance(balance_range, (list, tuple)) and len(balance_range) == 2:
                lines.append("Энергобаланс: %g МВт (база) → [%g, %g] МВт %s."
                             % (balance, balance_range[0], balance_range[1],
                                tag))
            else:
                lines.append("Энергобаланс: %g МВт (база) — диапазон не "
                             "построен (данных нет)." % balance)
        jump_base = s.get("jump_ly_base")
        jump_range = s.get("jump_range")
        if isinstance(jump_base, (int, float)):
            if isinstance(jump_range, (list, tuple)) and len(jump_range) == 2:
                lines.append("Прыжок: %g ly (база) → [%g, %g] ly %s — формула "
                             "EDCD/coriolis, сухая масса раскладки (без "
                             "топлива и покупных лимпетов)."
                             % (jump_base, jump_range[0], jump_range[1], tag))
            else:
                lines.append("Прыжок: %g ly (база) — диапазон не построен "
                             "(данных нет)." % jump_base)
        armor_base = s.get("armor_base")
        armor_range = s.get("armor_range")
        if isinstance(armor_base, (int, float)):
            if isinstance(armor_range, (list, tuple)) and len(armor_range) == 2:
                lines.append("Броня: %g (база) → [%g, %g] %s — формула "
                             "EDCD/coriolis (Calculations.js:616); игровая "
                             "сверка не выполнена."
                             % (armor_base, armor_range[0], armor_range[1],
                                tag))
            else:
                lines.append("Броня: %g (база) — модификация не меняет "
                             "усиление корпуса (см. таблицу)." % armor_base)
        cost = s.get("cost_total_cr")
        if isinstance(cost, int):
            materials = s.get("materials") or {}
            mat_txt = ", ".join("%s ×%s" % (k, v)
                                for k, v in materials.items()) or "—"
            lines.append("Цена: каталожная %s CR (инженерия стоимость покупки "
                         "не меняет). Материалы: %s."
                         % (self._fmt_cr(cost), mat_txt))
        if not lines:
            return "— Итоги не построены (нет фита или данных)."
        return "\n".join(lines)

    def _on_ft_pp_rating_changed(self, *_args):
        self._guide_cache_key = None
        self.ft_rebuild_fit()
        if getattr(self, "ft_subtabs", None) is not None and self.ft_subtabs.currentIndex() == 2:
            self._refresh_ship_guide()

    def _guide_pp_rating(self) -> str:
        pp_combo = getattr(self, "ft_pp_rating_combo", None)
        return str((pp_combo.currentData() or "A") if pp_combo is not None else "A")

    def _refresh_ship_guide(self, force: bool = False):
        if not hasattr(self, "ft_guide_table"):
            return
        cat = self._equip_catalog()
        pk = self.ft_preset_combo.currentData() or "laser_mining"
        pp = self._guide_pp_rating()
        key = (pk, pp)
        if force or key != self._guide_cache_key or not self._guide_all_rows:
            self._guide_all_rows = ship_guide.evaluate_ships_for_preset(
                pk, cat.get("ships") or [], cat.get("modules") or [],
                cat.get("core_modules"), cat.get("core_by_symbol"),
                pp_rating=pp, player_ship_name=self._settings.ship_name)
            self._guide_cache_key = key
            self._guide_sort_col = None
            self._guide_sort_reverse = False
        self.ft_guide_label.setText(ship_guide.METHOD_NOTES.get(pk, ""))
        self._apply_guide_filter()

    def _apply_guide_filter(self, *_args):
        if not hasattr(self, "ft_guide_table"):
            return
        budget_mln = float(self.ft_guide_budget_spin.value() or 0.0)
        only_rec = self.ft_guide_only_rec_chk.isChecked()
        self._guide_filtered_rows = ship_guide.filter_guide_rows(
            self._guide_all_rows,
            budget_cr=(budget_mln * 1_000_000.0 if budget_mln > 0 else None),
            only_recommended=only_rec)
        if self._guide_sort_col is not None:
            self._sort_guide_filtered()
        self._populate_guide_table()
        mode_txt = "только рекомендованные источниками" if only_rec else "все корпуса БД"
        bud_txt = ("бюджет комплекта до %g млн CR" % budget_mln) if budget_mln > 0 else "без лимита бюджета"
        self.ft_guide_status_label.setText(
            "Показано %d из %d корпусов таблицы ships (%s; %s). Энергобаланс проверен для PP рейтинга %s "
            "(базовые системы сток E). Янтарная плашка в «Ранг Navy» — без военного ранга корпус не продадут, "
            "даже если хватает денег." % (len(self._guide_filtered_rows), len(self._guide_all_rows),
                                          mode_txt, bud_txt, self._guide_pp_rating()))

    def _sort_guide_filtered(self):
        col = self._guide_sort_col
        num_map = {2: "hull_cost_cr", 3: "bundle_cost_cr", 5: "cargo_t"}
        str_map = {0: "ship_name", 1: "source_label", 4: "pad_size", 6: "rank_lock", 7: "key_text", 8: "notes_text"}
        rev = bool(self._guide_sort_reverse)
        if col in num_map:
            k = num_map[col]
            self._guide_filtered_rows.sort(key=lambda r: float(r.get(k) or 0), reverse=rev)
        else:
            k = str_map.get(col, "ship_name")
            self._guide_filtered_rows.sort(key=lambda r: str(r.get(k) or "").lower(), reverse=rev)

    def _on_guide_header_clicked(self, col: int):
        if col == self._guide_sort_col:
            self._guide_sort_reverse = not self._guide_sort_reverse
        else:
            self._guide_sort_col = col
            self._guide_sort_reverse = False
        self._sort_guide_filtered()
        self._populate_guide_table()

    def _populate_guide_table(self):
        t = self.ft_guide_table
        rows = self._guide_filtered_rows
        t.setRowCount(len(rows))
        for i, r in enumerate(rows):
            nm = r["ship_name"] + (" (ваш)" if r.get("is_player_ship") else "")
            vals = [nm, r["source_label"], self._fmt_cr(r["hull_cost_cr"]),
                    self._fmt_cr(r["bundle_cost_cr"]), r.get("pad_size") or "?",
                    str(r.get("cargo_t") or 0), r.get("rank_lock") or "—",
                    r.get("key_text") or "—", r.get("notes_text") or "—"]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                if c == 0:
                    it.setData(Qt.ItemDataRole.UserRole, i)
                    it.setToolTip("Клик «Построить фит на этом корабле» подставит этот корпус в расчёт фита. Полная карточка — двойной клик.")
                elif c == 1:
                    it.setToolTip("Вики — корабль в списках рекомендованных кораблей профиля вики (проверено 27.12.2026). "
                                  "Гайд — назван в гайде проекта. «Вне списков (по слотам)» — в "
                                  "рекомендациях источников нет, но фит-движок смог разместить ключевые позиции. Красная плашка — нет ключевого слота.")
                    if r.get("crit_failed"):
                        bg_c, fg_c = _cell_contrast_colors("bad")
                        it.setBackground(bg_c)
                        it.setForeground(fg_c)
                    elif r.get("source_label") == "Вики + гайд":
                        bg_c, fg_c = _cell_contrast_colors("ok")
                        it.setBackground(bg_c)
                        it.setForeground(fg_c)
                elif c == 2:
                    it.setToolTip("Базовая цена корпуса из локального каталога кораблей (данные EDCommons, без скидок). Скидки и страховка не учтены.")
                elif c == 3:
                    it.setToolTip("Оценка «корабль + размещённые в слоты модули шаблона» (корпус %s + модули %s CR). Без покупных лимпетов, "
                                  "скидок и страховки. На разных корпусах влезают модули разных классов, поэтому сумма модулей разная."
                                  % (self._fmt_cr(r["hull_cost_cr"]), self._fmt_cr(r["modules_cost_cr"])))
                elif c == 6 and r.get("rank_lock"):
                    it.setToolTip("ВНИМАНИЕ — ранговый порог покупки (вики Navy, 27.12.2026): " + r["rank_lock"] +
                                  ". Одних кредитов мало: без ранга Navy корпус в верфи будет закрыт для покупки.")
                    bg_c, fg_c = _cell_contrast_colors("warn")
                    it.setBackground(bg_c)
                    it.setForeground(fg_c)
                elif c in (7, 8):
                    it.setToolTip(str(val))
                t.setItem(i, c, it)

    def _guide_current_row_dict(self, row=None):
        rows = getattr(self, "_guide_filtered_rows", [])
        if not rows:
            return None
        if row is None:
            row = self.ft_guide_table.currentRow()
            if row < 0 or row >= len(rows):
                row = 0
        if row < 0 or row >= self.ft_guide_table.rowCount():
            return None
        it0 = self.ft_guide_table.item(row, 0)
        idx = it0.data(Qt.ItemDataRole.UserRole) if it0 is not None else row
        if isinstance(idx, int) and 0 <= idx < len(rows):
            return rows[idx]
        return None

    def apply_guide_ship_to_fit(self):
        r = self._guide_current_row_dict()
        if r is None:
            self.ft_guide_status_label.setText("Выберите корабль в таблице справки (или снимите фильтры бюджета/рекомендованных).")
            return False
        target_idx = -1
        for i in range(self.ft_ship_combo.count()):
            if self.ft_ship_combo.itemData(i) == r["ship_id"]:
                target_idx = i
                break
        if target_idx < 0:
            self.ft_guide_status_label.setText("Корабль не найден в списке выбора корабля фита.")
            return False
        self.ft_ship_combo.setCurrentIndex(target_idx)
        self.ft_rebuild_fit()
        self.ft_subtabs.setCurrentIndex(0)
        return True

    def open_guide_ship_in_equip(self):
        r = self._guide_current_row_dict()
        if r is None:
            self.ft_guide_status_label.setText("Выберите строку корабля в таблице справки.")
            return False
        self.tabs.setCurrentWidget(self.equip_tab)
        km_idx = self.eq_kind_combo.findData("ship")
        if km_idx >= 0:
            self.eq_kind_combo.setCurrentIndex(km_idx)
        for i in range(self.eq_ship_combo.count()):
            d = self.eq_ship_combo.itemData(i)
            if isinstance(d, dict) and str(d.get("name")).strip().lower() == str(r["ship_name"]).strip().lower():
                self.eq_ship_combo.setCurrentIndex(i)
                break
        self.run_equip_db_search()
        return True

    def show_guide_details(self, row=None):
        r = self._guide_current_row_dict(row)
        if r is None:
            self.ft_guide_status_label.setText("Нет выбранной строки для показа деталей.")
            return
        _show_text_dialog(self, "Справка корабля — %s" % r["ship_name"],
                          ship_guide.guide_details_text(r, self._guide_pp_rating()))

    _PP_CLASS_RATING = {1: "E", 2: "D", 3: "C", 4: "B", 5: "A"}

    def _ft_installed_pp_rating(self, ld) -> str | None:
        """FIX-15 (D20 вердикта, арбитраж №1): рейтинг УСТАНОВЛЕННОГО энергоблока
        из symbol Loadout: int_powerplant_size2_class1 -> «2E» (Class1=рейтинг E,
        Class5=рейтинг A — игровая лестница E–A сверена по данным jump_range.py,
        см. F2-r2 §3.2 вердикта). Нет PP в Loadout — None."""
        import re as _re
        for sym in (ld or {}).get("item_list") or []:
            m = _re.match(r"^int_powerplant_size(\d+)_class(\d+)", str(sym).lower())
            if m:
                rating = self._PP_CLASS_RATING.get(int(m.group(2)))
                if rating:
                    return "%s%s" % (m.group(1), rating)
        return None

    def _ft_installed_status_suffix(self, p: dict, det_pool: dict) -> str:
        """FIX-8 (D10 вердикта, арбитраж №2): хвост статуса «Уже стоит» по
        On/Health модуля из Loadout: «(ВЫКЛЮЧЕН)» при On=false, «(повреждён X%)»
        при Health<1.0. Потребление экземпляров — в порядке позиций и по symbol
        (как Counter в fit_engine). АРИФМЕТИКУ не меняет — только видимость."""
        k = str(p.get("symbol") or "").lower()
        lst = det_pool.get(k) or []
        if not lst:
            return ""
        d = lst.pop(0)
        parts = []
        if d.get("on") is False:
            parts.append("ВЫКЛЮЧЕН")
        h = d.get("health")
        if isinstance(h, (int, float)) and h < 1.0:
            parts.append("повреждён %d%%" % int(round((1.0 - float(h)) * 100)))
        return (" (%s)" % "; ".join(parts)) if parts else ""

    def _fit_jump_info(self, res: dict) -> str | None:
        """GAP-4/GAP-8 (арбитраж №5): ориентировочная дальность прыжка по FSD
        раскладки — app/jump_range.py (формула EDCD/coriolis, тесты). Масса —
        сухая масса раскладки (power_stats.mass_total_t);internal-модули фита в
        неё входят, топливо/покупные лимпеты — нет. Корабль/FSD не резолвятся
        (нет coriolis-записи) — строка опускается молча (None)."""
        ps = (res or {}).get("power_stats")
        if not ps:
            return None
        ship_id = str(res.get("ship_id") or "")
        if not ship_id:
            return None
        fsd_spec = None
        used = (ps.get("used_core") or {}).get("fsd") or {}
        if used.get("cls") is not None and used.get("rating"):
            fsd_spec = (int(used["cls"]), str(used["rating"]))
        mass = ps.get("mass_total_t")
        mass_kw = float(mass) if isinstance(mass, (int, float)) and mass > 0 else None
        try:
            jr = jump_range.compute_jump_range(ship_id, fsd=fsd_spec,
                                               mass_override_t=mass_kw)
        except jump_range.JumpRangeError:
            return None
        except Exception:  # noqa: BLE001 — отсутствие данных не роняет карточку
            return None
        tank = None
        for s in self._equip_catalog().get("ships") or []:
            if s.get("id") == ship_id:
                tank = s.get("fuel_tank_t")
                break
        parts = ["Дальность прыжка [ОЦЕНКА]: %.1f ly (FSD %s%d; сухая масса раскладки %.1f т — "
                 "без топлива и покупных лимпетов, дальность слегка завышена)."
                 % (jr.jump_range_ly, "SCO-" if "Overcharge" in jr.fsd_symbol else "",
                    jr.fsd_class, jr.mass_t)]
        if isinstance(tank, (int, float)) and tank > 0 and jr.fuel_jump_t > 0:
            series = int(jr.fuel_available_t // jr.fuel_jump_t)
            parts.append("Топливо: бак %g т (данные каталога); на прыжок %.2f т; "
                         "серия без дозаправок ~%d прыжков [ОЦЕНКА]."
                         % (tank, jr.fuel_jump_t, max(series, 1)))
        # A3 (волна 3): дальность с ПОЛНЫМ трюмом — та же формула, масса
        # раскладки + груз из Cargo.json; возраст файла и SCO-маркер по ed.db.
        laden = self._fit_laden_jump_text(ship_id, fsd_spec, mass_kw)
        if laden:
            parts.append(laden)
        return " ".join(parts)

    def _fit_laden_jump_text(self, ship_id: str, fsd_spec, mass_kw) -> str | None:
        """Строка «С полным трюмом» для карточки энергии/массы фита (A3).

        Cargo.json отсутствует/пуст — строка опускается (честно: полного
        трюма посчитать нечем). Старый файл (> STALE_LIMIT_H) — пометка
        «[оценка по старому Cargo.json]». SCO-маркер — флаг ed.db ships
        (ship_edb_info; нет БД/строки — маркер не выдумывается)."""
        try:
            inv = game_session.read_cargo_inventory()
        except Exception:  # noqa: BLE001 — журнал недоступен не роняет карточку
            inv = None
        cargo_t = None
        if isinstance(inv, dict) and inv.get("found"):
            ct = inv.get("count_t")
            if not isinstance(ct, (int, float)) or ct <= 0:
                ct = sum(float(it.get("count_t") or 0.0)
                         for it in inv.get("items") or []
                         if isinstance(it, dict))
            if isinstance(ct, (int, float)) and ct > 0:
                cargo_t = float(ct)
        sco_note = ""
        try:
            info = jump_range.ship_edb_info(ship_id)
            if info.found and info.native_sco_optimised:
                sco_note = " %s." % jump_range.SCO_MARKER_TEXT
        except Exception:  # noqa: BLE001
            sco_note = ""
        if cargo_t is None or mass_kw is None:
            return sco_note.strip() or None
        try:
            jrl = jump_range.compute_jump_range(
                ship_id, fsd=fsd_spec, mass_override_t=mass_kw + cargo_t)
        except Exception:  # noqa: BLE001 — нет данных корабля — строки нет
            return None
        ts = inv.get("timestamp") if isinstance(inv, dict) else None
        age_h = equipment_engine.age_hours_from_iso(ts)
        age_txt = equipment_engine.format_age_ru(age_h)
        stale = age_h is not None and age_h > STALE_LIMIT_H
        stale_note = " [оценка по старому Cargo.json]" if stale else ""
        return ("С полным трюмом (%.0f т, Cargo.json): %.1f ly; возраст "
                "Cargo.json: %s.%s%s"
                % (cargo_t, jrl.jump_range_ly, age_txt, stale_note, sco_note))

    def _render_fit_power_label(self, res):
        lbl = getattr(self, "ft_power_label", None)
        if lbl is None:
            return
        res = res or {}
        ps = res.get("power_stats")
        if not ps:
            lbl.setStyleSheet(_muted_style())
            lbl.setText("Энергоблок и масса: данные каталога ядра не загружены.")
            return
        # FIX-13 (D18 вердикта): дефицит — худший случай, не «игровой» приговор
        verdict = ("ЗАПАС энергии" if ps["power_ok"] else
                   "ДЕФИЦИТ энергии — все модули разом не включатся (худший случай: "
                   "в реальном полёте отключение идёт по приоритету — см. «Энергия и масса: расчёт»)")
        line1 = ("Энергия: энергоблок %d%s = %g MW; потребление базы %.2f MW + модули фита %.2f MW = "
                 "%.2f MW. %s (баланс %+.2f MW)." % (
                     ps["pp_class"], ps["pp_rating"], ps["pp_gen_mw"],
                     ps["base_draw_mw"], ps["fit_draw_mw"], ps["total_draw_mw"], verdict, ps["balance_mw"]))
        line2_parts = []
        if not ps["power_ok"]:
            if ps.get("recommended_pp_rating"):
                line2_parts.append("Хватит стандартного PP класса %d рейтинга %s (переключите выше или снимите часть нагрузки)." % (ps["pp_class"], ps["recommended_pp_rating"]))
            else:
                line2_parts.append("Не хватает даже стандартного рейтинга A этого размера — снижайте число энергоёмких модулей.")
        # FIX-15 (D20, арбитраж №1): рейтинг УСТАНОВЛЕННОГО энергоблока (расчёт —
        # по выбранному в комбо; дефолт «A» сохранён намеренно — цель апгрейда).
        inst_pp = getattr(self, "_ft_installed_pp", None)
        if inst_pp:
            line2_parts.append("Энергоблок на корабле установлен: %s (расчёт — по выбранному в комбо "
                               "рейтингу %s; дефолт «A» оставлен намеренно — моделирование цели апгрейда)."
                               % (inst_pp, ps["pp_rating"]))
        if ps.get("engines_opt_mass_t") is not None and ps.get("mass_above_opt_t") is not None:
            d_opt = ps["mass_above_opt_t"]
            mtxt = ("масса в пределах оптимума двигателей (запас %.1f т)" % abs(d_opt)
                    if d_opt <= 0 else "ВЫШЕ оптимальной массы двигателей на %.1f т — управляемость ниже идеальной" % d_opt)
            # FIX-5 (D6 вердикта, вариант А F3-r2 §3.1): вердикт optmass — по СУХОЙ
            # массе; строка «с грузом раскладки» и оговорка (загрузку игрока НЕ
            # выдумываем — cargo_added берётся из Cargo Rack раскладки).
            cargo = float(res.get("cargo_added_t") or 0)
            dry = float(ps["mass_total_t"])
            line2_parts.append("Масса с модулями — СУХАЯ (без топлива), %.1f т (оптимум двигателей %g т) — %s. "
                               "С грузом раскладки: %.1f + %g = %.1f т — с полным трюмом оценка может измениться."
                               % (dry, ps["engines_opt_mass_t"], mtxt, dry, cargo, dry + cargo))
        else:
            cargo = float(res.get("cargo_added_t") or 0)
            dry = float(ps["mass_total_t"])
            line2_parts.append("Масса с модулями — СУХАЯ (без топлива): %.1f т. С грузом раскладки: %.1f + %g = %.1f т."
                               % (dry, dry, cargo, dry + cargo))
        lines = [line1]
        # Волна 2 (вердикт §7.2): итоговая броня при выбранной броне — через
        # app/hull_armor.py + ОБЯЗАТЕЛЬНАЯ метка источника; слово «точно»
        # запрещено до игровой сверки (CLIENT_CHECKS, вердикт N-14).
        bh_sel = self._ft_selected_bulkhead()
        if bh_sel is not None:
            ship_bh = self._ft_selected_ship() or {}
            armor = _bulkhead_armor_total(ship_bh.get("base_armour"), bh_sel)
            lines.append("Броня: %s — итоговая броня: %g (%s). Масса брони: +%g т — "
                         "входит в сухую массу и дальность прыжка."
                         % (bh_sel.get("name"), armor, _ARMOR_SOURCE_LABEL,
                            float(bh_sel.get("mass") or 0.0)))
        lines.append(" ".join(line2_parts))
        jump_txt = self._fit_jump_info(res)
        if jump_txt:
            lines.append(jump_txt)
        bg_c, fg_c = _cell_contrast_colors("ok" if ps["power_ok"] else "bad")
        lbl.setStyleSheet("background-color: %s; color: %s; padding: 5px; border-radius: 4px; font-weight: 600;"
                          % (bg_c.name(), fg_c.name()))
        lbl.setText("\n".join(lines))

    def show_fit_power_details(self):
        if not self._fit_result:
            self.ft_rebuild_fit()
        fit = self._fit_result or {}
        ps = fit.get("power_stats")
        if not ps:
            self.ft_plan_status_label.setText("Расчёт мощности недоступен — не загружен каталог базовых модулей.")
            return
        lines = [
            "Расчёт энергоснабжения и массы — корабль %s (%s)" % (fit.get("ship_name"), fit.get("preset_title")),
            "Источник: локальная база программы (каталог модулей и кораблей), без сети.", "",
            "1. БАЛАНС МОЩНОСТИ (MW):",
            "  • Выработка стандартного энергоблока класса %d рейтинга %s: %g MW (поле pgen каталога)." % (
                ps["pp_class"], ps["pp_rating"], ps["pp_gen_mw"]),
        ]
        # FIX-15 (D20, арбитраж №1): рейтинг УСТАНОВЛЕННОГО энергоблока из Loadout
        inst_pp = getattr(self, "_ft_installed_pp", None)
        if inst_pp:
            lines.append("  • Энергоблок на корабле установлен: %s (symbol из Loadout: Class1=рейтинг E ... "
                         "Class5=рейтинг A); расчёт ведётся по выбранному в комбо рейтингу %s — дефолт «A» "
                         "оставлен намеренно (моделирование цели апгрейда)." % (inst_pp, ps["pp_rating"]))
        lines += [
            "  • Потребление базовых систем (двигатели, ФСД, жизнеобеспечение, распределитель, сенсоры): %.2f MW" % ps["base_draw_mw"],
            "  • Потребление модулей фита (щит, лазеры, рефинерия, контроллеры лимпетов, сканеры и др.): %.2f MW" % ps["fit_draw_mw"],
            "  • ИТОГО при всех включённых одновременно модулях: %.2f MW" % ps["total_draw_mw"],
            "  • Итог: %s (баланс %+.2f MW)" % ("ДОСТАТОЧНО" if ps["power_ok"] else "ДЕФИЦИТ", ps["balance_mw"]),
            "  • Какие базовые системы учтены: %s." % ps["base_source"],
        ]
        if not ps["power_ok"]:
            lines.append("  • Минимальный достаточный рейтинг стандартного PP класса %d: %s" % (
                ps["pp_class"], ps["recommended_pp_rating"] or "ни один (даже A не хватает — снижайте нагрузку или меняйте корабль)"))
        lines += ["", "  Использованные базовые модули в расчёте:"]
        role_ru = {"pp": "Энергоблок (выбран для расчёта)", "t": "Двигатели", "fsd": "FSD",
                   "ls": "Жизнеобеспечение", "pd": "Распределитель энергии", "s": "Сенсоры"}
        for g in ("pp", "t", "fsd", "ls", "pd", "s"):
            u = (ps.get("used_core") or {}).get(g)
            if u:
                lines.append("    – %s: %s [%s %s], power=%s MW (символ %s)" % (
                    role_ru[g], u.get("name"), u.get("cls"), u.get("rating"),
                    u.get("power") if u.get("power") is not None else "0/—", u.get("symbol")))
        lines += ["", "  Главные потребители среди модулей фита:"]
        if ps.get("top_consumers"):
            for name, mw in ps["top_consumers"]:
                lines.append("    • %s — %.2f MW" % (name, mw))
        else:
            lines.append("    • активных потребителей с power>0 в фите не выбрано")

        pd = ps.get("pd_info")
        lines += ["", "2. РАСПРЕДЕЛИТЕЛЬ ЭНЕРГИИ (из каталога):"]
        if pd:
            def _ov(v):
                return ("%g" % v) if isinstance(v, (int, float)) else "—"
            lines += [
                "  Класс/рейтинг: %s %s" % (pd.get("cls"), pd.get("rating")),
                "  WEP (оружие): перезарядка %s MW/s, запас конденсатора %s MJ" % (_ov(pd.get("weprate")), _ov(pd.get("wepcap"))),
                "  ENG (двигатели/форсаж): перезарядка %s MW/s, запас %s MJ" % (_ov(pd.get("engrate")), _ov(pd.get("engcap"))),
                "  SYS (системы/щиты): перезарядка %s MW/s, запас %s MJ" % (_ov(pd.get("sysrate")), _ov(pd.get("syscap"))),
                "  Примечание: в игре запас конденсатора отображается как «MW», "
                "физически — МВт·с (МДж); числа выше не изменены (по данным "
                "вики Power Distributor Notes).",
            ]
        else:
            lines.append("  Нет данных о распределителе в каталоге.")

        # Волна 2 (вердикт §7.1): выбранная броня корпуса — масса добавлена
        # РОВНО один раз (compute_power_stats bulkhead_mass_t); «не выбрана» —
        # стоковый расчёт по голому корпусу.
        bh_sel = self._ft_selected_bulkhead()
        lines += ["", "3. МАССА И ДВИГАТЕЛИ:",
                  "  • Сухая масса корпуса (hull_mass_t): %.1f т" % ps["mass_hull_t"]]
        if bh_sel is not None:
            lines.append("  • Броня корпуса (bulkhead): +%g т (%s; сырое значение "
                         "из каталога брони)"
                         % (float(bh_sel.get("mass") or 0.0), bh_sel.get("name")))
        lines += ["  • Базовые модули (масса выбранного PP учтена по его рейтингу): %.1f т" % ps["mass_core_t"],
                  "  • Модули фита: %.1f т" % ps["mass_fit_t"],
                  "  • Итого без топлива в баках и лимпетов: %.2f т" % ps["mass_total_t"]]
        if bh_sel is not None:
            ship_bh = self._ft_selected_ship() or {}
            armor = _bulkhead_armor_total(ship_bh.get("base_armour"), bh_sel)
            lines.append("  • Итоговая броня: %g — %s" % (armor, _ARMOR_SOURCE_LABEL))
        if ps.get("engines_opt_mass_t") is not None:
            lines.append("  • Оптимальная масса двигателей (optmass каталога): %g т — сравнение: %s (%+.1f т)"
                         % (ps["engines_opt_mass_t"], "в пределах оптимума" if (ps["mass_above_opt_t"] or 0) <= 0 else "выше оптимума",
                            ps.get("mass_above_opt_t") or 0.0))
        # FIX-5 (D6 вердикта): строка «с грузом раскладки» в расшифровке массы
        cargo = float(fit.get("cargo_added_t") or 0)
        dry = float(ps["mass_total_t"])
        # UXP-5 (вердикт 08 §4): «вердикт optmass» → «оценка оптимальной массы».
        lines.append("  • С грузом раскладки: %.1f + %g = %.1f т — оценка оптимальной массы выше "
                     "считается по СУХОЙ массе; с полным трюмом он может измениться "
                     "(загрузку игрока программа не выдумывает)."
                     % (dry, cargo, dry + cargo))
        # Волна 2 (вердикт §7.3, решение ГЧ OI-6): теплоёмкость — дословный текст
        # показа + строка источника; «время до перегрева» НЕ показывается и НЕ
        # рассчитывается (формула теплового баланса первоисточником не подтверждена).
        section_no = 4
        heat_lines = _heat_capacity_lines(self._ft_heat_capacity(fit.get("ship_id")))
        if heat_lines:
            lines += ["", "%d. ТЕПЛОЁМКОСТЬ КОРАБЛЯ (данные каталога):" % section_no]
            lines += ["  • " + h for h in heat_lines]
            section_no += 1
        # GAP-4/GAP-8 (арбитраж №5): дальность прыжка и серия — тем же расчётом
        jump_txt = self._fit_jump_info(fit)
        if jump_txt:
            lines += ["", "%d. ДАЛЬНОСТЬ ПРЫЖКА И ТОПЛИВО [ОЦЕНКА] (app/jump_range.py, формула EDCD/coriolis):" % section_no,
                      "  • " + jump_txt]
            section_no += 1
        lines += ["", "%d. ДОПУЩЕНИЯ И ЧТО НЕ МОДЕЛИРУЕТСЯ:" % section_no]
        lines += ["  - " + a for a in ps["assumptions"]]
        # Волна 2 (вердикт §7.1): оговорка про массу бронепластин — данные есть в
        # ed.db (ship_bulkheads); выбор — комбо «Тип брони корпуса» вкладки фита
        # (bh_sel уже прочитан в разделе «3. МАССА И ДВИГАТЕЛИ» выше).
        if bh_sel is not None:
            lines.append("  - Масса сменных бронепластин (bulkheads) учтена: +%g т (%s) — "
                         "добавлена РОВНО один раз в итоговую массу расчёта; итоговая броня — "
                         "по формуле EDCD/coriolis Calculations.js, сверка 2026-12-29; "
                         "игровая сверка не выполнена."
                         % (float(bh_sel.get("mass") or 0.0), bh_sel.get("name")))
        else:
            # UXP-5 (вердикт 08 §4): «вердикт optmass» → «оценка оптимальной массы».
            lines.append("  - Масса сменных бронепластин (bulkheads) НЕ учитывается: выбран "
                         "голый корпус (комбо «Тип брони корпуса» — «не выбрана»). Данные "
                         "брони есть в локальном каталоге; для тяжёлых кораблей "
                         "замена брони заметно меняет массу и оценку оптимальной массы "
                         "(пример: Python Lightweight→Military +53 т).")
        _show_text_dialog(self, "Расчёт энергии и массы — %s" % (fit.get("ship_name") or ""), "\n".join(lines))

    def show_fit_survivability(self):
        """GAP-2 (D7 вердикта, арбитраж №7): карточка живучести «ОЦЕНКА» — только
        данные каталога ed.db, БЕЗ синтетических коэффициентов:
        - броня: при выбранной броне корпуса (комбо «Тип брони корпуса»,
          ed.db ship_bulkheads) — итоговая броня по формуле EDCD/coriolis
          (app/hull_armor.py) с обязательными метками (вердикт §7.2);
          «не выбрана» — стоковая аддитивная модель base_armour + Σ
          hullreinforcement (голый корпус, волна 2 вердикта §7.4);
        - щит: regen/резисты из extra_json генератора + shieldboost бустера;
          MJ-ёмкость — только RANGE-оценка с явной пометкой (формула модификатора
          массы [спорно] — вердикт §6.3);
        - оружие: DPS с нормализацией по fireint + роль T/K/E из damagedist +
          оговорка «несопоставимо между типами»."""
        if not self._fit_result:
            self.ft_rebuild_fit()
        res = self._fit_result
        if not res:
            self.ft_plan_status_label.setText("Фит не построен — карточка живучести недоступна.")
            return
        ship = self._ship_by_id(res.get("ship_id"))
        lines = self._survivability_text(res, ship)
        _show_text_dialog(self, "Живучесть [ОЦЕНКА] — %s" % (res.get("ship_name") or ""), "\n".join(lines))

    def _ship_by_id(self, ship_id):
        for s in self._equip_catalog().get("ships") or []:
            if s.get("id") == ship_id:
                return s
        return {}

    def _survivability_text(self, res, ship) -> list:
        """Текст карточки живучести [ОЦЕНКА] — вынесено из show_fit_survivability
        (пункт 15 «Карточка корабля» переиспользует его без дублирования)."""
        ship = ship or {}
        # UXP-5 (вердикт 08 §4): внутренние коды GAP-2/арбитраж сняты; фраза
        # «синтетические коэффициенты» сохранена (тест test_ui_equipment.py).
        lines = ["Живучесть фита «%s» — корабль %s" % (res["preset_title"], res["ship_name"]),
                 "[ОЦЕНКА] только по данным локального каталога (синтетические "
                 "коэффициенты не используются). Значения не заменяют игровую "
                 "сводку корабля.", ""]
        fitted = [p for p in res["positions"] if p.get("fitted") and p.get("module")]

        # 1. Броня
        # Волна 2 (вердикт §7.2/§7.4): при выбранной броне корпуса итоговая
        # броня — по формуле EDCD/coriolis (app/hull_armor.py, ОБЯЗАТЕЛЬНЫЕ
        # метки; слово «точно» запрещено до игровой сверки — N-14); «не
        # выбрана» — стоковая аддитивная модель без брони (голый корпус).
        base_arm = float(ship.get("base_armour") or 0)
        hr_rows = []
        for p in fitted:
            hr = (p["module"].get("extra") or {}).get("hullreinforcement")
            if isinstance(hr, (int, float)) and hr > 0:
                hr_rows.append((p, float(hr)))
        bh_sel = self._ft_bulkhead_for_ship(res.get("ship_id"))
        if bh_sel is not None:
            armor = _bulkhead_armor_total(base_arm, bh_sel)
            lines += ["1. БРОНЯ:",
                      "  • База корпуса: %g (базовое значение брони из каталога кораблей)" % base_arm,
                      "  • Броня корпуса: %s (hullboost +%g — сырое значение из каталога брони)"
                      % (bh_sel.get("name"), float(bh_sel.get("hullboost") or 0.0)),
                      "  • ИТОГО: %g очков корпуса — формула EDCD/coriolis Calculations.js, "
                      "сверка 2026-12-29; игровая сверка не выполнена." % armor]
            if hr_rows:
                # Слой HRP в базовую модель не входит (вердикт §5.2): параметр
                # по умолчанию 0 — значения показаны справочно.
                lines.append("  • Справочно: усиление корпуса модулей фита +%g (аддитивно, "
                             "по вики-модели проекта; в формулу брони не входит — слой HRP, справочно)."
                             % sum(h for _p, h in hr_rows))
        else:
            armor_total = base_arm + sum(h for _p, h in hr_rows)
            lines += ["1. БРОНЯ (аддитивно «база + Σ усиления корпуса» — вики-подтверждено, усиление корпуса добавляет очки брони):",
                      "  • База корпуса: %g (базовое значение брони из каталога кораблей)" % base_arm]
            for p, h in hr_rows:
                lines.append("  • + %s [%s %s]: +%g" % (p["label"], p["cls"], p["rating"], h))
            lines.append("  • ИТОГО: %g очков корпуса. Множитель бронепластин НЕ "
                         "включён — в комбо «Тип брони корпуса» не выбрана броня (голый корпус); "
                         "данные брони есть в локальном каталоге — выберите тип "
                         "брони, чтобы учесть её в карточке." % armor_total)

        # 2. Щит
        lines += ["", "2. ЩИТ:"]
        sg_keys = ("regen", "brokenregen", "explres", "kinres", "thermres")
        db_path = getattr(self._data, "db_path", None) if self._data is not None else None
        sg_extra = {}
        if db_path is not None:
            try:
                sg_extra = equipment_engine.extra_fields_by_symbol(db_path, sg_keys)
            except Exception:  # noqa: BLE001
                sg_extra = {}
        boost_sum = 0.0
        for p in fitted:
            if p.get("grp") != "sg" or not p.get("symbol"):
                continue
            ex = sg_extra.get(str(p["symbol"]).lower()) or {}
            mod_ex = p["module"].get("extra") or {}
            # UXP-5 (вердикт 08 §4): «(extra_json ed.db)» → «(данные каталога)».
            lines.append("  • %s [%s %s]: regen %s/s, regen после пробоя %s/s; резисты: взрыв %s, "
                         "кинетика %s, термо %s (данные каталога)."
                         % (p["label"], p["cls"], p["rating"],
                            _ov_num(ex.get("regen")), _ov_num(ex.get("brokenregen")),
                            _ov_num(ex.get("explres")), _ov_num(ex.get("kinres")),
                            _ov_num(ex.get("thermres"))))
            if "optmass" in mod_ex or "maxmass" in mod_ex:
                # UXP-5 (вердикт 08 §4): «(extra_json)» снят.
                lines.append("    Рабочие массы генератора: min %s / opt %s / max %s т — "
                             "ёмкость щита зависит от массы корабля."
                             % (_ov_num(mod_ex.get("minmass")), _ov_num(mod_ex.get("optmass")),
                                _ov_num(mod_ex.get("maxmass"))))
        for p in fitted:
            sb = (p["module"].get("extra") or {}).get("shieldboost")
            if isinstance(sb, (int, float)) and sb > 0:
                boost_sum += float(sb)
                # UXP-5 (вердикт 08 §4): «(extra_json.shieldboost)» →
                # «(данные каталога)».
                lines.append("  • Бустер %s [%s %s]: +%.0f%% к максимальному щиту (данные каталога)."
                             % (p["label"], p["cls"], p["rating"], sb * 100))
        if boost_sum > 1:
            lines.append("    Суммарный бустер фита: +%.0f%% (складывается аддитивно по данным каталога)."
                         % (boost_sum * 100))
        base_mj = float(ship.get("base_shield_mj") or 0)
        if base_mj > 0:
            # UXP-5 (вердикт 08 §4): «([спорно] — вердикт §6.3)» →
            # «(допущение требует проверки)».
            lines.append("  • Ёмкость [ОЦЕНКА]: база корпуса (ships.base_shield_mj) = %g MJ; формула «база "
                         "корпуса x рейтинг генератора», модификатор массы неизвестен точно "
                         "(допущение требует проверки) — точное значение смотрите в игре; диапазон без "
                         "формализованного коэффициента не выводится (синтетика запрещена)." % base_mj)
        else:
            lines.append("  • Ёмкость щита в каталоге (base_shield_mj) отсутствует — не оценивается.")

        # 3. Оружие
        role_ru = {"T": "термический", "K": "кинетический", "E": "эмпульсный"}
        wpn = [p for p in fitted if p.get("kind") == "hardpoint"
               and isinstance(p["module"].get("damage"), (int, float))]
        if wpn:
            lines += ["", "3. ВООРУЖЕНИЕ (DPS с нормализацией по fireint; роль урона из damagedist):"]
            for p in wpn:
                m = p["module"]
                dmg = float(m.get("damage") or 0)
                fi = (m.get("extra") or {}).get("fireint")
                dd = (m.get("extra") or {}).get("damagedist") or {}
                roles = ", ".join(role_ru.get(str(k).upper(), str(k)) for k in dd) or "—"
                if isinstance(fi, (int, float)) and fi > 0:
                    dps_txt = "≈ %.1f DPS (damage %g / fireint %g с)" % (dmg / float(fi), dmg, float(fi))
                else:
                    dps_txt = ("%g (damage из каталога; fireint нет — для непрерывного огня это DPS, "
                               "иначе урон за выстрел/ залп)" % dmg)
                lines.append("  • %s [%s %s]: %s; тип урона: %s." % (p["label"], p["cls"], p["rating"], dps_txt, roles))
            lines.append("  • Оговорка: значения урона несовместимы между типами (лучи — DPS; кинетика — "
                         "урон/выстрел; ракеты — альфа-попадание; «термический эффективнее по щиту, "
                         "кинетический — по корпусу» — Frontier Forums 634891, 2025).")
        else:
            lines += ["", "3. ВООРУЖЕНИЕ: в фите нет fitted-оружия с данными damage в каталоге."]
        return lines

    # ------------------------------------------------- п.15: карточка корабля

    def _ship_card_module_info(self) -> dict:
        """lower(symbol) -> {"name", "mass"} по каталогу ed.db (покупные модули
        + стандартные core) — для списка установленных модулей карточки."""
        out: dict = {}
        cat = self._equip_catalog()
        for m in list(cat.get("modules") or []) \
                + list((cat.get("core_by_symbol") or {}).values()):
            sym = str(m.get("symbol") or "").strip().lower()
            if sym and sym not in out:
                out[sym] = {"name": str(m.get("name") or sym),
                            "mass": m.get("mass")}
        return out

    @staticmethod
    def _ship_card_status(d: dict) -> str:
        """Хвост статуса установленного модуля — те же правила FIX-8/D10:
        «(ВЫКЛЮЧЕН)» при On=false, «(повреждён X%)» при Health<1.0."""
        parts = []
        if d.get("on") is False:
            parts.append("ВЫКЛЮЧЕН")
        h = d.get("health")
        if isinstance(h, (int, float)) and h < 1.0:
            parts.append("повреждён %d%%" % int(round((1.0 - float(h)) * 100)))
        return (" (%s)" % "; ".join(parts)) if parts else ""

    def _show_ship_card(self):
        """Пункт 15 (волна 4): «Карточка корабля» — свой реальный корабль в
        одном месте: масса/мощность/прыжок/трюм/живучесть [ОЦЕНКА] + список
        установленных модулей (RU+EN) из Loadout журнала.

        Источники: журнал (Loadout/Cargo.json) + каталог ed.db (ships/modules)
        + jump_range — всё локально, без сети. Корабль: Loadout журнала, при
        его отсутствии — корабль настроек. Расчётные величины помечены
        [ОЦЕНКА]; терминология масс/прыжков — по EDSY lang-ru.json
        («масса без груза/с грузом», «дальность прыжка без груза/с грузом»)."""
        try:
            ld = equipment_engine.read_player_installed_loadout()
        except Exception:  # noqa: BLE001 — журнал недоступен не роняет диалог
            ld = None
        cat = self._equip_catalog()
        ship = None
        ship_id = str((ld or {}).get("ship_id") or "").strip().lower()
        if ship_id:
            for s in cat.get("ships") or []:
                if str(s.get("id") or "").strip().lower() == ship_id \
                        or str(s.get("journal_symbol") or "").strip().lower() == ship_id:
                    ship = s
                    break
        if ship is None:
            want = str(getattr(self._settings, "ship_name", "") or "").strip().lower()
            for s in cat.get("ships") or []:
                if str(s.get("name") or "").strip().lower() == want:
                    ship = s
                    break
        lines = ["КАРТОЧКА КОРАБЛЯ — свой реальный корабль (журнал игры + каталог кораблей;",
                 "расчётные величины помечены [ОЦЕНКА]; сеть не используется).", ""]
        if ship is None:
            # UXP-5 (вердикт 08 §4 п.12): «нет в каталоге ed.db» →
            # «нет в локальном каталоге».
            lines.append("Корабль не определён: Loadout журнала не найден, и корабль")
            lines.append("настроек («%s») нет в локальном каталоге."
                         % (getattr(self._settings, "ship_name", "") or "—"))
            _show_text_dialog(self, "Карточка корабля", "\n".join(lines))
            return
        lines.append("Корабль: %s (%s)." % (ship.get("name") or "?",
                                            ship.get("id") or "—"))
        if ld:
            lines.append("Источник: журнал игры, событие Loadout (%s); установлено модулей: %d."
                         % (ld.get("timestamp") or "—",
                            len(ld.get("item_list") or [])))
        else:
            lines.append("Журнал Loadout не найден — карточка по кораблю настроек;")
            lines.append("установленные модули не перечисляются (запустите игру —")
            lines.append("журнал появится после первого Loadout).")
        lines.append("")
        # Масса без/с грузом [ОЦЕНКА] (терминология EDSY ru: «Масса без груза»)
        info_by_sym = self._ship_card_module_info()
        from collections import Counter
        inst_mass = 0.0
        missing_mass = []
        for sym, n in Counter(str(s).strip().lower()
                              for s in (ld or {}).get("item_list") or []).items():
            rec = info_by_sym.get(sym)
            if rec is not None and isinstance(rec.get("mass"), (int, float)):
                inst_mass += float(rec["mass"]) * n
            else:
                missing_mass.append("%s ×%d" % (sym, n))
        hull = ship.get("hull_mass_t")
        # Волна 2 (вердикт §7.1): масса выбранной брони корпуса прибавляется
        # РОВНО ОДИН РАЗ здесь (mass_kw ниже). Комбо «Тип брони корпуса»
        # заполнено под корабль фита — для другого корабля броня не
        # применяется (стоковое поведение: голый корпус, прибавка 0.0).
        bh_sel = self._ft_bulkhead_for_ship(ship.get("id"))
        bh_mass = float(bh_sel.get("mass") or 0.0) if bh_sel is not None else 0.0
        inv = None
        try:
            inv = game_session.read_cargo_inventory()
        except Exception:  # noqa: BLE001
            inv = None
        cargo_t = None
        if isinstance(inv, dict) and inv.get("found") and isinstance(
                inv.get("count_t"), (int, float)) and inv["count_t"] > 0:
            cargo_t = float(inv["count_t"])
        if isinstance(hull, (int, float)) and hull > 0:
            total = hull + inst_mass + bh_mass
            if bh_sel is not None:
                lines.append("Масса без груза [ОЦЕНКА]: корпус %g т + установленные модули "
                             "%g т + броня %g т (%s) = %.1f т."
                             % (hull, inst_mass, bh_mass, bh_sel.get("name"), total))
            else:
                lines.append("Масса без груза [ОЦЕНКА]: корпус %g т + установленные модули "
                             "%g т = %.1f т (броня не учтена — голый корпус)."
                             % (hull, inst_mass, total))
            if cargo_t is not None:
                lines.append("Масса с грузом [ОЦЕНКА]: %.1f т + груз %g т (Cargo.json от %s) "
                             "= %.1f т." % (total, cargo_t, inv.get("timestamp") or "—",
                                            total + cargo_t))
            else:
                lines.append("Масса с грузом: Cargo.json не найден или трюм пуст — не считается.")
        else:
            lines.append("Масса корпуса в каталоге отсутствует — масса не считается.")
        if missing_mass:
            # UXP-5 (вердикт 08 §4 п.12): «нет в каталоге ed.db» →
            # «нет в локальном каталоге».
            lines.append("Масса не учтена для модулей, нет в локальном каталоге: %s."
                         % ", ".join(missing_mass[:6])
                         + (" …и ещё %d" % (len(missing_mass) - 6)
                            if len(missing_mass) > 6 else ""))
        lines.append("")
        # Дальность прыжка без/с грузом [ОЦЕНКА] (терминология EDSY ru)
        # Волна 2 (вердикт §7.1): масса брони учтена РОВНО один раз — в
        # hull+inst_mass+bh_mass выше и здесь же; существующая цепочка
        # compute_jump_range(mass_override_t=...) не правится.
        mass_kw = (hull + inst_mass + bh_mass) \
            if isinstance(hull, (int, float)) and hull > 0 else None
        sco_note = ""
        try:
            edb = jump_range.ship_edb_info(str(ship.get("id") or ""))
            if edb.found and edb.native_sco_optimised:
                sco_note = " %s." % jump_range.SCO_MARKER_TEXT
        except Exception:  # noqa: BLE001
            sco_note = ""
        if mass_kw:
            try:
                jr = jump_range.compute_jump_range(str(ship.get("id") or ""),
                                                   mass_override_t=mass_kw)
                lines.append("Дальность прыжка без груза [ОЦЕНКА]: %.1f ly (масса %.1f т).%s"
                             % (jr.jump_range_ly, mass_kw, sco_note))
                if cargo_t is not None:
                    jrl = jump_range.compute_jump_range(
                        str(ship.get("id") or ""),
                        mass_override_t=mass_kw + cargo_t)
                    lines.append("Дальность прыжка с грузом [ОЦЕНКА]: %.1f ly (масса %.1f т, "
                                 "Cargo.json)." % (jrl.jump_range_ly, mass_kw + cargo_t))
            except Exception:  # noqa: BLE001 — нет данных корабля/FSD
                lines.append("Дальность прыжка: данных FSD в каталоге нет — не считается.")
        else:
            lines.append("Дальность прыжка: масса неизвестна — не считается.")
        # Трюм и топливо (ed.db)
        hold = None
        fuel = ship.get("fuel_tank_t")
        try:
            edb2 = jump_range.ship_edb_info(str(ship.get("id") or ""))
            if edb2.found:
                if edb2.cargo_max_t:
                    hold = int(edb2.cargo_max_t)
                if edb2.fuel_tank_t:
                    fuel = edb2.fuel_tank_t
        except Exception:  # noqa: BLE001
            pass
        hold_s = ""
        if hold:
            hold_s = "Трюм (каталог): %d т." % hold
            if cargo_t is not None:
                hold_s += " Сейчас в трюме (Cargo.json): %g т." % cargo_t
        elif cargo_t is not None:
            hold_s = "Ёмкость трюма в каталоге не указана; сейчас в трюме (Cargo.json): %g т." % cargo_t
        else:
            hold_s = "Ёмкость трюма в каталоге отсутствует, Cargo.json не найден."
        lines.append(hold_s)
        if isinstance(fuel, (int, float)) and fuel > 0:
            lines.append("Топливный бак (каталог): %g т." % fuel)
        # Волна 2 (вердикт §7.3, решение ГЧ OI-6): теплоёмкость корабля —
        # дословный текст показа + строка источника; «время до перегрева» не
        # показывается и не рассчитывается.
        heat_lines = _heat_capacity_lines(self._ft_heat_capacity(ship.get("id")))
        if heat_lines:
            lines.append("")
            lines.extend(heat_lines)
        lines.append("")
        # Живучесть [ОЦЕНКА] — по фиту ЭТОГО корабля (если он построен)
        res = self._fit_result
        if res and res.get("ship_id") == ship.get("id"):
            lines += self._survivability_text(res, ship)
        else:
            lines.append("Живучесть: не считается для этого корабля — постройте фит на вкладке")
            lines.append("«Оснащение (фит)» для него и нажмите «Живучесть: оценка» [ОЦЕНКА].")
        # Установленные модули RU+EN (Loadout журнала)
        if ld and ld.get("items_detail"):
            lines.append("")
            lines.append("Установленные модули (журнал Loadout; RU+EN):")
            for d in ld.get("items_detail") or []:
                sym = str(d.get("item") or "").strip().lower()
                rec = info_by_sym.get(sym)
                en = (rec or {}).get("name") or sym
                ru = i18n.module_name_ru(sym)
                name_s = "%s [RU: %s]" % (en, ru) if ru else "%s (RU-имя не найдено)" % en
                lines.append("  • %s%s" % (name_s, self._ship_card_status(d)))
        _show_text_dialog(self, "Карточка корабля — %s" % (ship.get("name") or ""),
                          "\n".join(lines))

    def show_fit_notes(self):
        if not self._fit_result:
            self.ft_rebuild_fit()
        if not self._fit_result:
            return
        r = self._fit_result
        lines = ["Шаблон: %s — %s" % (r["preset_title"], r["ship_name"]), "", "Обоснование механики:", r["basis"],
                 "", "Сверка с текущим кораблём игрока:", r["comparison_note"],
                 "", "Ограничения и допущения модели:"] + ["- " + n for n in r["notes"]]
        _show_text_dialog(self, "Обоснование и ограничения фита", "\n".join(lines))

    def _open_ft_stop_details(self, row: int):
        if not self._fit_plan or row < 0 or row >= len(self._fit_plan["stops"]):
            return
        st = self._fit_plan["stops"][row]
        lines = ["Станция покупки: %s — система %s" % (st["station_name"], st["system_name"]),
                 "Тело/планета: %s | тип: %s | макс. пад: %s" % (st.get("body_name") or "—", st.get("station_type") or "—", st.get("max_pad") or "?"),
                 "Расстояние от точки: %g ly; от звезды: %s LS; прыжков [оценка]: %s" % (
                     st["distance_ly"], "%.0f" % st["distance_ls"] if st.get("distance_ls") is not None else "неизвестно",
                     st.get("jumps") if st.get("jumps") is not None else "—"),
                 "Возраст данных outfitting: %s (%s)" % (st.get("age_text"), st.get("age_basis")),
                 "Источник записи: %s" % st.get("data_source"), "", "Купить на этой станции:"]
        for it in st.get("items") or []:
            lbl = it["label"]
            ru = i18n.module_name_ru(it.get("symbol") or "")
            if ru and ru.lower() not in str(lbl).lower():
                lbl = "%s [RU: %s]" % (lbl, ru)
            lines.append("  • %s — %d шт. × %s = %s (цена: %s)" % (
                lbl, it["qty"], self._fmt_cr(it["unit_price"]), self._fmt_cr(it["line_cost"]),
                "станция" if it["price_kind"] == "station" else ("каталожная — уточните в игре" if it["price_kind"] == "catalog" else "неизвестна")))
        lines.append("Итого на остановке: %s" % self._fmt_cr(st["stop_cost"]))
        _show_text_dialog(self, "Покупка на станции %s" % st["station_name"], "\n".join(lines))

    def show_fit_plan_text(self):
        if not self._fit_plan and self._ft_plan_text == "":
            self.build_fit_shopping_plan()
        txt = self._ft_plan_text or "План пока не построен — нажмите «Найти в БД (без сети)» или «Синхронизировать и план»."
        _show_text_dialog(self, "План закупки фита", txt)

    def copy_fit_plan(self):
        if not self._ft_plan_text:
            self.build_fit_shopping_plan()
        if self._ft_plan_text:
            QGuiApplication.clipboard().setText(self._ft_plan_text)
            self.ft_plan_status_label.setText("План закупки скопирован в буфер обмена. " + self.ft_plan_status_label.text())
        else:
            self.ft_plan_status_label.setText("Сначала постройте план — копировать пока нечего.")

    def sync_fit_shopping_and_plan(self, refresh: bool = False):
        if self._eq_running:
            self.ft_plan_status_label.setText("Синхронизация наличия уже выполняется — дождитесь окончания текущей.")
            return
        anchor = self.ft_anchor_combo.currentText().strip()
        if not anchor:
            self.ft_plan_status_label.setText("Укажите систему «От системы» для синхронизации магазинов.")
            return
        radius = float(self.ft_radius_spin.value())
        only_sys = self.ft_only_system_chk.isChecked()
        self._eq_running = True
        self._equip_worker_origin = "fit"
        for b in (self.ft_db_plan_btn, self.ft_sync_plan_btn):
            b.setEnabled(False)
        self._activity_start(
            "equip",
            "Синхронизация наличия станций от «%s»… оценка ~1–2 мин" % anchor)
        self.ft_plan_status_label.setText("Загружаю наличие станций вокруг «%s» (%s) через sync-подпроцесс в local_cache.db…"
                                          % (anchor, "только эта система" if only_sys else "радиус %g ly" % radius))
        from PySide6.QtCore import QThreadPool
        w = EquipWorker(anchor, radius, only_system=only_sys, refresh=bool(refresh))
        w.finished.connect(self._on_equip_sync_finished)
        self._active_workers.append(w)
        w.finished.connect(lambda *a: self._active_workers.remove(w))
        QThreadPool.globalInstance().start(w)

    def _build_marker_text(self) -> str:
        """Блок «Метка сборки» темы №32 (вердикт 03 §8.6 Е, дословно):
        read_build_info() — один вызов; при present=False — честная фраза
        «запуск из исходного кода — файл метки отсутствует»."""
        info = read_build_info()
        if info.get("present"):
            built = str(info.get("built_at_utc") or "")
            try:
                dt = datetime.strptime(built, "%Y-%m-%dT%H:%M:%SZ")
                built_txt = dt.strftime("%d.%m.%Y %H:%M UTC")
            except ValueError:
                built_txt = built or "—"
            sha = str(info.get("sources_sha256") or "")
            return (
                "Метка сборки: коммит %s, сборка %s, контрольная сумма "
                "исходников %s.\nЗачем это нужно: чтобы после обновления "
                "убедиться, что открыта именно свежая версия программы. "
                "Крестик по окну НЕ завершает программу — он сворачивает её "
                "в трей, и старая версия продолжает работать. Перед проверкой "
                "обновления: полный выход через «Выход» в меню трея, затем "
                "запуск новой сборки.\n\n"
                % (info.get("git_head") or "—", built_txt, sha[:12]))
        return (
            "Метка сборки: запуск из исходного кода — файл метки отсутствует. "
            "Это нормально для запуска из репозитория; в собранной программе "
            "метка есть.\n\n")

    def _build_help_tab(self):
        """6-я вкладка «Помощь»: оглавление слева (с фильтром поиска по тексту),
        справа подробное описание выбранного раздела. Только реальное поведение
        программы — никаких обещаний несуществующих функций."""
        page = QWidget()
        root = QVBoxLayout(page)
        top_row = QHBoxLayout()
        top_row.addWidget(QLabel("Разделы помощи:"))
        self.help_filter_edit = QLineEdit()
        self.help_filter_edit.setPlaceholderText("Поиск по справке (например: трюм, прыжки, маржа)…")
        self.help_filter_edit.setToolTip(
            "Оставляет в списке слева только те разделы справки, где встречается "
            "введённое слово или фраза. Очистите поле — вернутся все разделы.")
        self.help_filter_edit.textChanged.connect(self._filter_help_topics)
        top_row.addWidget(self.help_filter_edit, 1)
        root.addLayout(top_row)

        body = QHBoxLayout()
        self.help_list = QListWidget()
        self.help_list.setMinimumWidth(270)
        self.help_list.setMaximumWidth(360)
        self.help_list.setToolTip("Выберите тему слева — её описание откроется справа.")
        self.help_list.setWordWrap(True)
        self.help_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.help_browser = QTextEdit()
        self.help_browser.setReadOnly(True)
        self.help_browser.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        font = QFont(self.help_browser.font())
        font.setPointSize(font.pointSize() + 1)
        self.help_browser.setFont(font)
        body.addWidget(self.help_list)
        body.addWidget(self.help_browser, 1)
        root.addLayout(body, 1)

        # Фича F1 (пакет фич 2026-12-29): кнопка «Проверить обновления» и
        # строка состояния адреса проверок (settings.update_check_url).
        upd_row = QHBoxLayout()
        self.update_check_btn = QPushButton("Проверить обновления")
        # UX-29 N4 (UX-2 Р-1.4): кнопка активна и в offline-режиме —
        # говорим об этом прямо (единственное сетевое действие по кнопке).
        self.update_check_btn.setToolTip(
            "Сверить версию программы с последней опубликованной.\n"
            "Если адрес проверок не задан — программа честно скажет\n"
            "об этом и как его задать. Сеть — только для этой проверки;\n"
            "кнопка работает даже в режиме «Только сохранённые\n"
            "данные (без сети)» — это единственное исключение.")
        self.update_check_btn.clicked.connect(self._on_update_check_clicked)
        self.update_check_status = QLabel("")
        self.update_check_status.setWordWrap(True)
        self.update_check_status.setStyleSheet(_muted_style())
        upd_row.addWidget(self.update_check_btn)
        upd_row.addWidget(self.update_check_status, 1)
        root.addLayout(upd_row)
        self._update_check_status_label()

        self._help_topics = [
            ("1. Быстрый старт — как получить первые маршруты", (
                "БЫСТРЫЙ СТАРТ (5 шагов)\n\n"
                "1) Нажмите кнопку «Определить позицию из игры сейчас» на панели «Фильтры» (вкладка «Поиск контрактов»). "
                "Программа прочитает локальные файлы игры без сети и подставит вашу реальную систему, станцию, "
                "корабль, размер трюма с модулями, дальность прыжка и текущий баланс (капитал).\n\n"
                "2) Если цены региона ещё не загружены — на вкладке «Синхронизация» нажмите синхронизацию региона "
                "«от текущей позиции» (или прямо здесь запустите поиск «От текущей точки»: при отсутствии/старости "
                "кэша региона старше 6 часов программа загрузит его сама — "
                "через вкладку «Синхронизация»).\n\n"
                "3) Выберите режим переключателем «Режим поиска» (между группой «Ваш корабль и общие фильтры» и панелью "
                "фильтров). На экране показывается ТОЛЬКО ОДНА панель выбранного режима — вторая скрыта, чтобы отдать "
                "больше места таблице:\n"
                "   • «От текущей точки (по региону)» → кнопка «Лучшие контракты отсюда» — ищет по данным "
                "регионального кэша (EDSM/Spansh), можно задавать радиус, лимит прыжков и разный охват сделок.\n"
                "   • «В текущей системе (обычный поиск)» → кнопка «Найти контракты» — быстрый офлайн-поиск по "
                "локальной базы данных строго внутри выбранной «Системы игрока».\n"
                "Поля корабля, трюма, капитала, минимальной прибыли/маржи, возраста и наличия собраны в верхней общей "
                "группе и действуют в обоих режимах. Выбранный режим запоминается между запусками.\n\n"
                "4) Кликните по заголовку любой колонки — таблица отсортируется (повторный клик меняет порядок). "
                "По умолчанию сделки уже отсортированы по доходности CR/час (денег в час), а не просто по цене товара.\n\n"
                "5) Двойной клик по строке (или Enter) открывает детальный расчёт: цены покупки и продажи, "
                "планету/тело, у которых стоят станции, остаток товара, точную формулу прибыли и времени, возраст цен и источник.\n\n"
                "Запускать приложение вместе с Windows — «Настройки» → «Программа» (по умолчанию выключено)."
            )),
            ("2. Позиция из игры: кнопка и автозаполнение", (
                "КАК ПОЛУЧАЕТСЯ ПОЗИЦИЯ И ПОЧЕМУ ПОЛЯ ТЕПЕРЬ СИНХРОНИЗИРОВАНЫ\n\n"
                "Что читается из файлов игры (только чтение, папка Saved Games\\Frontier Developments\\Elite Dangerous):\n"
                "   • Journal.*.log — последние события Location / FSDJump / Docked / Undocked: фактическая система, "
                "станция и пришвартованы ли вы сейчас.\n"
                "   • Событие журнала Loadout (при кнопке полного снимка) — код корабля (Ship, напр. hauler → Hauler), "
                "ФАКТИЧЕСКИЙ трюм с модулями (CargoCapacity), дальность прыжка (MaxJumpRange).\n"
                "   • Status.json (при кнопке полного снимка) — ваш текущий баланс Balance (в поле «Капитал»), "
                "юридический статус LegalState (Clean и т.д.).\n"
                "   • Cargo.json — сколько тонн груза физически лежит в трюме сейчас (показывается справочно в отчёте; "
                "расчёт прибыли считает рейс с полным трюмом).\n\n"
                "АВТОЗАПОЛНЕНИЕ (без нажатия кнопок):\n"
                "   • По умолчанию включено авто-слежение за журналом (галочка в «Настройках»): каждые 15 секунд "
                "программа проверяет хвост журнала. Когда вы прилетели на новую станцию или сделали прыжок в другую "
                "систему, поля «Система игрока», «Станция игрока», якорь «От текущей точки» и настройки сами "
                "обновляются — в течение ~15 секунд после прибытия.\n"
                "   • Авто-слежение НЕ перетирает ваши ручные правки между перелётами и НЕ трогает капитал (чтобы "
                "вы могли проверять «что если у меня капитал X»). Прилетели на новую станцию — обновится позиция.\n"
                "   • Кнопка «Определить позицию из игры сейчас» обновляет ВСЁ сразу и по требованию (позиция + "
                "корабль + трюм с модулями + дальность прыжка + капитал из Balance) и показывает окно со списком "
                "применённых значений и датами снимков. После этого любое число можно поправить руками.\n\n"
                "Если журнал не найден — проверьте, что игра запускалась на этом компьютере под вашей учётной записью Windows."
            )),
            ("3. «Фильтры» и «Найти контракты» (поиск по локальной базе данных)", (
                "ОБЫЧНЫЙ ПОИСК КОНТРАКТОВ (переключатель режима «В текущей системе (обычный поиск)», "
                "кнопка «Найти контракты» в панели «Фильтры текущей системы»)\n\n"
                "• Источник данных — только локальная база данных программы (сеть не вызывается). Поиск "
                "ограничен выбранной вами «Системой игрока» — не разбредается по сотням других систем.\n"
                "• «Станция игрока» — список содержит станции ТОЛЬКО выбранной системы (плюс пункт «любая станция системы»). "
                "Если вы явно выбрали конкретную станцию — схема автоматически переключается на «от станции», "
                "чтобы ваш выбор реально работал, а не игнорировался.\n"
                "• «Схема поиска»:\n"
                "   – «петли A→B→A» — внутрисистемные пары «купить на станции A → продать на станции B» (модель времени "
                "учитывает петлю); станция игрока в этом режиме не ограничивает покупку.\n"
                "   – «от станции» — покупка идёт именно с выбранной «Станции игрока» (требует выбрать станцию, "
                "не «любая станция»). Межсистемные пары этот v1-поиск не строит — для соседних систем используйте "
                "блок «От текущей точки» ниже.\n"
                "• «Только в наличии» (включено по умолчанию) — отсекает позиции с нулевым остатком на складе, "
                "у которых в сторонних базах висит старая цена, хотя физически купить товар нельзя.\n"
                "• «Строгий спрос» — не считать нулевой спрос бесконечным (по умолчанию выключено: demand=0 в данных "
                "стандартно означает «не ограничено»).\n"
                "• Возраст данных — галочка «фильтровать по возрасту» скрывает сделки старше указанного порога в часах. "
                "Когда галочка снята, старые цены НЕ скрываются, а помечаются в колонке «Возраст данных».\n"
                "• «Сбросить к настройкам» возвращает фильтры к сохранённым в Настройках значениям (сам поиск не запускает).\n\n"
                "Если у станции нет данных о посадочных палах, при классе «любая» она не исключается из поиска: "
                "такие станции допускаются без проверки палы, о них есть серая строка-примечание, а возможность "
                "посадки вашего корабля проверьте на месте в игре. При явно выбранном классе палы (S/M/L) станции "
                "с неизвестными палами в выдачу не попадают — соответствие классу проверить нельзя."
            )),
            ("4. «От текущей точки»: охваты и прыжки", (
                "РЕЖИМ «ОТ ТЕКУЩЕЙ ТОЧКИ (ПО РЕГИОНУ)» — МЕЖЗВЁЗДНЫЙ ПОИСК (включается переключателем «Режим поиска»)\n\n"
                "Данные — региональный кэш (TTL «живого» кэша 6 часов) вокруг системы-якоря в заданном радиусе R ly. "
                "Хранится в локальной SQLite-БД local_cache.db. При свежем кэше поиск идёт БЕЗ сети.\n\n"
                "ПОЛЕ «ОХВАТ КОНТРАКТОВ» — 4 варианта (ответ «как искать не от товаров якоря»):\n"
                "   1. «Покупка в системе-якоре (от текущей точки)» — классика: ищем товары, которые продаются в "
                "системе-якоре, и считаем выгодную продажу их в соседних системах. Время — модель петли.\n"
                "   2. «В текущей системе (любые станции, не от якоря)» — сделки между РАЗНЫМИ станциями самой "
                "системы якоря: покупать можно на любой станции, а не только на вашей. Прыжков между системами 0.\n"
                "   3. «В радиусе R ly (любые станции области)» — ищет пары «покупка A → продажа B» между любыми "
                "станциями всех систем в радиусе R (задаётся полем «Радиус»), а не только из якоря.\n"
                "   4. «В пределах N прыжков от точки» — то же, но системы отбираются по числу прыжков от якоря "
                "(N прыжков — поле справа; сколько световых лет «в прыжке», зависит от дальности прыжка корабля). "
                "Охват считается внутри загруженного радиуса кэша R ly: если нужно больше — увеличьте «Радиус».\n\n"
                "В трёх последних режимах рейс считается ОДНОСТОРОННИМ «купил в A → продал в B» (без возврата к "
                "начальной точке и без выдуманного обратного плеча): прибыль честная за груз, время = перелёт плеча "
                "+ посадки/торговля [ОЦЕНКА]. В таблице колонка «Хопов» и «Ly» означают прыжки и дистанцию "
                "между покупкой A и продажей B.\n\n"
                "«Макс. прыжков до цели» (спин «без лимита» = 0): ограничивает число прыжков В ОДНУ СТОРОНУ. "
                "В режиме «от якоря» — от якоря до цели, в режиме охвата области — на плече покупка → продажа.\n"
                "Нужно ли вводить лимит прыжков ещё и в «Настройках»? НЕТ: лимит прыжков — разовый фильтр на "
                "панели поиска (и на панели добычи). В настройках важна только ДАЛЬНОСТЬ прыжка корабля в ly — "
                "по ней программа переводит расстояние в прыжки. Меняя лимит прыжков на панели, в Настройки идти не надо.\n\n"
                "«Только система якоря» — сужает кэш и поиск строго до одной системы без соседей (синхронизируется "
                "быстро — одна система вместо сферы). При этой галочке спин «Радиус» ВЫКЛЮЧЕН в охватах «Покупка в "
                "системе-якоре» и «В текущей системе» (радиус не нужен — поиск и так строго в одной системе); "
                "в охватах «В радиусе» и «В пределах N прыжков от точки» радиус остаётся активен.\n"
                "Радиус — это дистанция по прямой, а не прыжки: сфера 20 ly при дальности прыжка 8 ly содержит "
                "системы и в 1 прыжке (8 ly), и в 3 прыжках (20 ly). Поэтому фильтр прыжков полезен дополнительно к радиусу.\n\n"
                "Программа не знает ваши полученные разрешения (permits) на вход в системы и не имеет проверенного "
                "списка закрытых систем — перед дальним рейсом проверяйте доступ в карте галактики игры "
                "(community-справочник: https://inara.cz/elite/logbook/78774/, данные сообщества, могут "
                "устаревать; у вас разрешение уже могло быть получено).\n\n"
                "«Точка закупки» — где закупаться: «любая станция охвата» (по умолчанию) — расчёт по всем допущенным "
                "станциям охвата; «моя текущая станция (из журнала)» — закупка только там, где вы сейчас пришвартованы "
                "по данным журнала игры. Если станция не найдена в данных — программа честно предупредит и посчитает "
                "по всем станциям охвата. Станции и система покупки видны также в подсказке ячеек колонок таблицы "
                "результатов («Покупка: система — станция»)."
            )),
            ("5. Трюм с модулями, капитал и корабль", (
                "ТРЮМ (вместимость грузового отсека) И КАПИТАЛ — ГЛАВНЫЕ ПАРАМЕТРЫ ПРИБЫЛИ\n\n"
                "Почему это критично: реальный объём закупки = минимум из [ваш трюм; капитал / цена товара; "
                "остаток товара на складе; спрос станции-покупателя]. Если указать трюм 100 т при реальном "
                "трюме 10 т — программа завысит ожидаемую прибыль в 10 раз. Если капитал указан 1 млн при "
                "балансе 200 тыс. — объём дорогих товаров окажется завышенным.\n\n"
                "Где задаётся трюм:\n"
                "   • В «Настройках → Корабль и капитал» поле «Трюм с модулями»: 0 («по базе корабля») берёт базовый "
                "трюм пустого корпуса из справочника кораблей (подсказка поля показывает эту цифру). Если вы ставили "
                "грузовые стойки — впишите итоговое число тонн (его же точно пишет игра в CargoCapacity!).\n"
                "   • На панели «Поиск контрактов» поле «Трюм с модулями» и на вкладке «Добыча» поле «Трюм» — "
                "это те же значения: меняя одно, вы меняете и другое (сохраняется в Настройках).\n"
                "   • Смена корабля в списке поиска сбрасывает ручной трюм к базовому трюму нового корабля — "
                "после смены корабля при расширенных модулях задайте его объём заново или нажмите позицию из игры.\n\n"
                "Откуда трюм/дальность/капитал берутся из игры автоматически по кнопке:\n"
                "   • CargoCapacity из Loadout — это вместимость С вашими грузовыми модулями (точнее базового справочника);\n"
                "   • MaxJumpRange из Loadout — дальность прыжка корабля (подставляется в настройки дальности прыжка);\n"
                "   • Balance из Status.json — фактический баланс денег на вашем счёте (подставляется в «Капитал»).\n\n"
                "Все расчёты прибыли, объёма в тоннах, выручки за рейс и CR/час во всех режимах (обычный поиск, "
                "«От текущей точки», «Сложные маршруты», «Добыча») опираются на указанный трюм."
            )),
            ("6. Таблицы, колонка маржи, сортировка, цвета", (
                "РАБОТА С ТАБЛИЦАМИ РЕЗУЛЬТАТОВ\n\n"
                "• Колонка «Маржа, %» — спред (процентный): (цена продажи − цена покупки) / цена покупки × 100 %. "
                "Она есть в обеих таблицах поиска: в обычном поиске («Маржа/т, CR» и «Маржа, %» слева) и в таблице "
                "«От текущей точки» (колонка «Маржа, %» сразу после «Продал по, CR» — специально вынесена в левую "
                "видимую часть таблицы, чтобы не уходить за край экрана).\n"
                "• Ширина КАЖДОЙ колонки регулируется вручную мышью за границу заголовка — таблицы не «прижимают» "
                "последний столбец автоматически.\n"
                "• Сортировка — клик по заголовку колонки (первый клик по числовой — по убыванию, по тексту — по алфавиту; "
                "повторный клик переворачивает порядок; стрелка ▼/▲ в заголовке показывает направление).\n"
                "• Метка «[!] » перед названием товара — аномально высокая маржа (≥100 %, товар якобы удваивается в цене). "
                "Это сигнал проверить спрос и наличие в игре: такие спреды часто стоят на фоне нулевого спроса или "
                "устаревших выгрузок.\n"
                "• Возраст данных: свежие (<6 ч), «возможно устарело» (6–24 ч), «устарело» (>24 ч). Возраст считается "
                "строго по дате самих цен (data_date рынка), а не по дате запуска скрипта.\n"
                "• Двойной клик / Enter — подробный расчёт с планетой/телом покупки и продажи (планета берётся из "
                "данных EDSM кэша региона; для старых кэшей без планеты будет подпись «обновите регион»).\n"
                "• Правый клик по строке — меню: «Детали расчёта…», «Копировать маршрут (текстом)» (удобно вставить "
                "в чат/блокнот) и «Построить сложный маршрут…».\n"
                "• Поле «Фильтр по товару (EN, символ, RU)…» над таблицей — быстрый фильтр видимых строк: скрывает "
                "строки, чей товар не совпал с текстом (название товара на английском или русском, символ товара или "
                "категория). Ctrl+F — перейти в это поле, Esc — очистить фильтр. Пока фильтр включён, рядом видно "
                "«Показано X из Y». Фильтр меняет ТОЛЬКО показ строк — расчёт прибыли, сортировка и выбор маршрута "
                "не меняются, поиск при этом НЕ перезапускается. Если русское название товара не найдено в словаре "
                "программы, фильтр сработает по английскому названию, символу или категории товара."
            )),
            ("7. Кнопка «Рынок из игры» (Market.json)", (
                "ТОЧНЫЕ ЦЕНЫ И ОСТАТКИ ВАШЕЙ СТАНЦИИ БЕЗ ИНТЕРНЕТА\n\n"
                "Кнопка «Рынок из игры» (рядом с кнопками блока «От текущей точки») читает файл игры Market.json.\n\n"
                "Как пользоваться:\n"
                "   1. Пришвартуйтесь на нужной станции и ОТКРОЙТЕ В ИГРЕ экран рынка (Commodities Market) — игра "
                "перезаписывает Market.json именно при открытии рынка. Если просто сидеть на станции, файл может "
                "хранить рынок прошлой станции или старое время — программа проверяет совпадение системы/станции "
                "и свежесть и честно предупредит, если файл не от текущего рынка.\n"
                "   2. Нажмите «Рынок из игры». Из файла берутся ТОЧНЫЕ цены покупки/продажи игры и реальный остаток "
                "Stock на складе (без «нулевых остатков со старой ценой»).\n"
                "   3. Рынок записывается в кэш текущей станции (с приоритетом над сторонними выгрузками), и поиск "
                "«От текущей точки» сразу учитывает эти цены. Если у вас выбран режим «Только система якоря» — "
                "внутри системы считаются пары между её станциями."
            )),
            ("8. Сложные маршруты (цепочки)", (
                "ВКЛАДКА «СЛОЖНЫЕ МАРШРУТЫ» — ПОСЛЕДОВАТЕЛЬНАЯ ТОРГОВЛЯ БЕЗ ХОЛОСТЫХ ПЕРЕЛЁТОВ\n\n"
                "Идея: после продажи товара в пункте B не лететь обратно пустым, а тут же купить в B другой товар "
                "и везти его в C — и так N шагов, а в конце вернуться в стартовую точку (если включена петля).\n\n"
                "Как построить:\n"
                "   • На вкладке «Поиск контрактов» правый клик по выбранному контракту → «Построить сложный маршрут…». "
                "Старт (якорь цепочки) — станция покупки выбранного контракта.\n"
                "   • В диалоге задаются число шагов (ног маршрута; шаг 1 — как раз ваш выбранный контракт), "
                "тип маршрута (петля «вернуться в начальную точку» или «конечная остановка не важна»), критерий "
                "оптимизации (CR/час, прибыль и др.), бюджет времени (необязательно) и галочка «Продолжать с лучшим "
                "доступным при обрыве» (если при заданных жёстких условиях шагов больше нет — продолжает лучшим "
                "оставшимся, иначе цепочка обрывается с пометкой «продолжений нет»).\n"
                "   • Цепочка строится по кэшу того же региона, что и «От текущей точки» (свежесть кэша 6 ч). Если "
                "кэша нет или он старый — приложение предложит синхронизировать регион и достроит маршрут автоматически.\n"
                "   • Трюм берётся с панели поиска (поле «Трюм с модулями»), капитал — с панели поиска. На каждой ноге "
                "объём заново ограничивается трюмом, капиталом, остатком и спросом, а цены пересчитываются по модели времени.\n"
                "   • Сохраняются ТОЛЬКО шаблоны (параметры поиска маршрута: якорь, число ног, тип, критерий), а не "
                "конкретные цены — при следующем применении шаблона маршрут пересчитывается по свежим ценам. Убыточное "
                "обратное плечо, если возврат обязателен, показывается честно (прибыль может уменьшиться, а не скрывается).\n\n"
                "Разрешения (permits) на вход в системы программа не проверяет — для цепочки через закрытые системы "
                "проверяйте доступ в карте галактики игры (community-справочник: "
                "https://inara.cz/elite/logbook/78774/, могут устаревать)."
            )),
            ("9. Вкладка «Добыча» (места майнинга)", (
                "ПОИСК ВЫГОДНЫХ МЕСТ ДОБЫЧИ\n\n"
                "Откуда данные: (1) сканы планетарных колец и их сигналов минералов из базы Spansh — хранятся как "
                "объекты колец в локальной SQLite-БД local_cache.db (TTL кэша 24 ч по честному времени сканирования; "
                "меньший радиус внутри уже скачанного свежего региона берётся из БД БЕЗ сети); (2) точки «Место "
                "добычи ресурсов» (Resource Extraction Site — RES) из вашего игрового журнала: события вашего "
                "сканера FSS (FSSSignalDiscovered). Важно: RES — это скопления астероидов в космосе, а НЕ кольца с "
                "хотспотами, в базе Spansh их нет — программа честно помечает их отдельно, не приписывает число "
                "хотспотов и объясняет состав неизвестен в деталях. Цены сбыта для обоих типов — ТОЛЬКО из локальной базы данных.\n\n"
                "Как выбрать, где искать и что искать:\n"
                "   • Галочка «Скан колец только в текущей системе» — кольца ищутся строго внутри системы точки "
                "отсчёта (поле радиуса тогда отключается). Если в самой системе у Spansh нет таких колец, программа "
                "прямо скажет об этом и предложит снять галочку, но точки RES из вашего журнала при этом всё равно "
                "могут быть найдены в вашей системе.\n"
                "   • Минерал «Любой минерал» — для каждого кольца программа перебирает ВСЕ его сигналы минералов и "
                "считает прибыль по тому минералу из кольца, который даст лучший CR/час с учётом вашего трюма и цен "
                "сбыта (в колонке хотспотов показано число хотспотов именно выбранного минерала). Для точек RES при "
                "«Любом» подбирается лучший торгуемый товар для оценки сбыта с пометкой в деталях, что состав руды "
                "на месте проверяется в игре.\n"
                "Параметры поиска:\n"
                "   • Точка отсчёта расстояний — выбор любой системы из списка вручную, кнопка «Из игры» "
                "(система из журнала) или кнопка «Из настроек» (система игрока из Настроек). Радиус колец 5–500 ly.\n"
                "   • Ограничения рынка сбыта (две величины, работают совместно): «Макс. удалённость сбыта» в "
                "световых годах ly («без лимита» = 0) и «Макс. прыжков до сбыта» в прыжках («без лимита» = 0) — "
                "если включены оба, рынок обязан пройти ОБА предела. Плюс выбор «Система рынка сбыта»: «Любая "
                "система» или «Только текущая система (система точки отсчёта)» — тогда минерал продаётся строго "
                "на станциях этой системы, без перелёта в соседние системы.\n"
                "   • Минерал (проверенные названия сигналов — LTD, Void Opal, Painite, Platinum, Alexandrite, "
                "Monazite, Tritium — или свой английский вариант вручную; первый пункт — «Любой минерал»).\n"
                "   • Тип кольца (любой / Icy — ледяное / Metal Rich — металлическое) и запасы (по умолчанию без Depleted — включая Major, а не только Pristine — "
                "истощённых; или только Pristine; или любые).\n"
                "   • «Макс. прыжков до сбыта» — ограничивает число прыжков в ОДНУ сторону на повторяющемся перелёте "
                "от кольца до станции продажи (по вашей дальности прыжка). «без лимита» — не ограничивать. Выбирается "
                "лучший рынок СРЕДИ доступных по прыжкам (не обязательно самый дорогой и не обязательно самый близкий — "
                "побеждает лучший CR/час цикла).\n\n"
                "Модель прибыли [ОЦЕНКА] — что программа считает и чего НЕ знает:\n"
                "   • Выручка за рейс = трюм (тонны) × цена скупки (CR/т). Закупки товара в добыче нет.\n"
                "   • Время цикла = время добычи полного трюма (трюм / «Скорость добычи [ОЦЕНКА]») + перелёт "
                "кольцо↔рынок туда и обратно (по числу прыжков) + посадка/продажа.\n"
                "   • «Скорость добычи» — это ВАШ допуск в тоннах за час (по умолчанию 50 т/ч — ориентир, а не факт "
                "игры; задайте свою реальную скорость с вашими лазерами, буром и навыком).\n"
                "   • Расход топлива на перелёты в прибыль НЕ вычитается (пометка в деталях).\n"
                "   • «Хотспотов минерала» — это количество хотспотов выбранного минерала в кольце по базе сканов. "
                "Другие минералы в списке сигналов в деталях — «тоже встречаются в этом кольце». Координат контуров "
                "хотспотов внутри кольца база НЕ хранит: пересекаются ли контуры разных минералов в одной точке — "
                "покажет только сканер кольца в игре.\n"
                "   • Сканы колец кэшируются на 24 часа в local_cache.db: повторный поиск с теми же параметрами за "
                "сутки идёт из локальной БД мгновенно и без сети. Кнопка «Обновить сканы из Spansh (сеть)» принудительно "
                "обновляет их свежими данными.\n"
                "   • Если много мест помечены «без цены сбыта» — локальная БД ещё не содержит цен станций вокруг "
                "этих колец: синхронизируйте регион экономики с якорем рядом с районом добычи (вкладка «Синхронизация»)."
            )),
            ("10. Синхронизация, кэши и локальные базы", (
                "ГДЕ ХРАНЯТСЯ ДАННЫЕ И ЧТО ОБНОВЛЯЕТСЯ ПО СЕТИ\n\n"
                "Приложение построено по принципу офлайн-доступа: поиск, детали и расчёты читают локальные базы и НЕ "
                "ходят в интернет сами. Сеть вызывается ТОЛЬКО вашими действиями (кнопки синхронизации, поиск при "
                "истёкшем кэше, обновление сканов Spansh, проверка покрытия региона).\n\n"
                "Локальные хранилища:\n"
                "   • База данных программы (SQLite, папка knowledge) — главная база знаний и экономики: "
                "справочник кораблей, модулей, товаров FDEV и таблица цен станций (econ_markets). Пересобирается "
                "только скриптом build_db.py; после синхронизации региона новые станции и системы автоматически "
                "добавляются в базу данных (существующие "
                "канонические цены дампов не затираются хуже).\n"
                "   • data/local_cache.db (SQLite, в %LOCALAPPDATA%\\EDTraderAssistant\\data\\) — единая локальная БД "
                "кэшей приложения: снимки регионов поиска и сканы колец добычи хранятся и читаются отсюда.\n"
                "   • market_store.db — per-system склад рынков (по одной самой свежей системной записи, чтобы "
                "синхронизация одного региона ускоряла следующий: системы со свежей отметкой fetched_at не качаются заново) "
                "и история цен: снимки накапливаются с каждой синхронизации, мини-график — в деталях контракта "
                "(тема «39. История цен — мини-график»).\n"
                "   • settings.json — ваши настройки (корабль, трюм, капитал, позиция и т.д.). Лежит в %LOCALAPPDATA%, "
                "поэтому пересборка дистрибутива и обновление программы НЕ сбрасывают ваши настройки.\n"
                "   • data/sync_state.json (в папке проекта) — журнал статусов последних запусков sync-скриптов "
                "(статус ok / частично / ошибка и время последней синхронизации каждого модуля).\n\n"
                "Вкладка «Синхронизация»:\n"
                "   • Таблица показывает статус и давность последней синхронизации по каждому модулю. Баннеры/цвета "
                "предупреждают, если экономика в БД давно не обновлялась.\n"
                "   • На панели кнопок вкладки «Синхронизация» оставлены «Синхронизировать корабли», «Синхронизировать "
                "модули» и «Синхронизировать всё» (отдельную кнопку «Синхронизировать экономику (Sol)» мы убрали, "
                "чтобы она не путала при работе от текущей системы). «Синхронизировать всё» обновляет и канонический "
                "снимок экономики, и после успеха пересобирает базу данных.\n"
                "   • Кнопка «Экономика от текущей точки (по позиции из игры)» синхронизирует регион вокруг системы, "
                "где вы реально находитесь в игре, без скачивания Sol.\n"
                "   • При смене системы-якоря программа оценивает покрытие радиуса (какие системы есть в БД и кэше и "
                "какого они возраста) и предлагает догрузить только недостающее — не качает заново свежие системы.\n"
                "   • Кнопка «Обновить статусы» просто перечитывает файл статусов с диска, без сети.\n"
                "   • Кнопка «Быстро обновить цены (у якоря)» прямо сейчас обновляет цены лучших станций вокруг "
                "системы-якоря (онлайн-запрос к сервисам Spansh, обычно ~30–60 секунд); данные подгружаются также "
                "автоматически при поиске в режиме «Быстрый: поиск + онлайн-обновление лучших предложений». В "
                "режиме «Только сохранённые данные (без сети)» кнопка недоступна.\n"
                "   • Кнопка «Собрать диагностику…» собирает архив для разбора сбоев: последние строки логов, "
                "файл статусов синхронизации, текущие настройки и короткая сводка о версии и состоянии базы. "
                "Архив только сохраняется в выбранную папку — сам он никуда не отправляется; при обращении в "
                "поддержку перешлите этот файл.\n\n"
                "Авто-синхронизация региона («Настройки» → «Поиск маршрутов» → «Авто-синхронизация региона»): "
                "программа сама обновляет данные региона вокруг системы-якоря и с радиусом из блока «От текущей "
                "точки» каждые N часов. По умолчанию ВЫКЛЮЧЕНО («Выключено»). Отсчёт N часов идёт от даты сборки "
                "кэша текущего якоря (перезапуск приложения отсчёт не сбрасывает); если кэш новее срока его жизни "
                "(6 ч), синк пропускается — свежие данные уже на диске. В режиме «Только сохранённые данные (без "
                "сети)» авто-синк не выполняется: ноль сетевых вызовов при любом возрасте кэша. Компьютерная задача "
                "планировщика Windows не используется — авто-синк работает, пока программа запущена (в том числе "
                "свёрнутой в трей), и завершение приходит ровно одним баллуном трея. При включённой настройке "
                "«Догружать цены EDDN по расписанию» после каждой успешной синхронизации региона дополнительно "
                "догружаются свежие сообщения EDDN из стороннего community-архива (edgalaxydata.space, до 25 "
                "станций за прогон): для тихих станций свежих сообщений может не быть — это не ошибка; в режиме "
                "«Только сохранённые данные (без сети)» не выполняется.\n\n"
                "Что показывает строка прогресса внизу окна: название операции, прошедшее время, примерная "
                "оценка; «+N» — другие операции."
            )),
            ("11. Трей, уведомления и гайд", (
                "ИКОНКА В СИСТЕМНОМ ТРЕЕ И ВСПОМОГАТЕЛЬНЫЕ ДЕЙСТВИЯ\n\n"
                "При сворачивании приложение продолжает работать и висит в трее (иконка рядом с часами Windows).\n"
                "Меню трея (правый клик по иконке):\n"
                "   • Раздел «Синхронизация данных» — запуск синхронизации отдельных модулей.\n"
                "   • «Синхронизировать…» — диалог выбора модулей синхронизации.\n"
                "   • «Синхронизировать регион «X» (r=Y ly)…» — синхронизирует регион вокруг якоря и с радиусом, "
                "которые сейчас стоят в блоке «От текущей точки» на вкладке поиска (а не систему из Настроек). "
                "Окончание приходит уведомлением (баллуном) в трее, даже если окно скрыто.\n"
                "   • «Поиск контрактов» — развернуть/показать главное окно приложения.\n"
                "   • «Открыть гайд» — открыть HTML-гайд новичка проекта в браузере (гайд по игре, механикам, "
                "интерфейсу и стратегиям заработка; если файл гайда не найден в папке рядом с программой — пункт "
                "помечается «файл не найден»).\n"
                "   • «Выход» — полностью закрыть приложение и убрать иконку из трея.\n\n"
                "Уведомления CR/час (порог в Настройках): если задан порог «Порог уведомления, CR/час», программа "
                "может сообщать через трей о сделках, превышающих этот порог доходности.\n\n"
                "Завершение долгого поиска (от текущей точки / быстрый режим, 5 секунд и дольше) тоже приходит "
                "баллуном в трее — даже когда окно свёрнуто в трей. Это работает и в офлайн-режиме «Только "
                "сохранённые данные»: чтение и пересчёт сохранённых данных могут занять несколько секунд, "
                "по завершении уведомление придёт.\n\n"
                "ВСЕ кнопки приложения имеют всплывающую подсказку: задержите курсор мыши на кнопке на ~1 секунду — "
                "появится пояснение, что именно сделает кнопка и какие данные она использует.\n\n"
                "Полный выход перед проверкой обновления: крестик по окну НЕ завершает программу (при включённом "
                "сворачивании в трей она продолжает работать со старой версией). Чтобы гарантированно запустить "
                "новую сборку: правый клик по значку в трее → «Выход», затем запустите новый файл программы и "
                "сверьте метку сборки в «Помощи» → «32. О программе — версия и список изменений» (или строку "
                "BUILD_INFO: в logs/app.log рядом с программой).\n\n"
                "Если системный трей недоступен (политика или удалённый рабочий стол), уведомления в трее не "
                "показываются — программа работает в оконном режиме."
            )),
            ("12. Что ещё можно брать из файлов игры (анализ и планы)", (
                "КАКИЕ ФАЙЛЫ ИГРЫ СУЩЕСТВУЮТ И ЧТО В НИХ ПОЛЕЗНОГО (проверено на файлах игрока 27.12.2026)\n\n"
                "В папке Saved Games\\Frontier Developments\\Elite Dangerous лежат (все — локальные JSON/логи, читаются без сети):\n"
                "   УЖЕ ИСПОЛЬЗУЕТСЯ В ПРОГРАММЕ:\n"
                "   • Market.json — цены, Stock и спрос рынка станции (кнопка «Рынок из игры»); пишется при открытии рынка.\n"
                "   • Journal.*.log — текущая система/станция (Location, Docked, Undocked, FSDJump), а из события "
                "Loadout — CargoCapacity (трюм с модулями), MaxJumpRange (дальность прыжка), модель корабля, его "
                "модули (список с классами и рейтингами), значение перепокупки Rebuy и стоимость.\n"
                "   • Status.json — баланс Balance (капитал), топливо Fuel (FuelMain и FuelReservoir в тоннах — "
                "остаток топлива прямо сейчас), LegalState (чист или в розыске — важно перед чёрным рынком), флаги "
                "состояния Flags (пришвартован/в суперкруизе/на поверхности), Destination (система и станция, куда "
                "проложена цель в вашем бортовом навигаторе прямо сейчас) и время снимка timestamp. Внимание: "
                "Status.json обновляется игрой не каждую секунду — на его свежесть ориентируетесь по timestamp.\n"
                "   • Cargo.json — точный список товаров, которые УЖЕ лежат в вашем трюме (поле Inventory: названия "
                "и количество в тоннах) и общий вес Count. Это позволяет сделать функцию «продать груз, который уже везу» "
                "или учитывать занятое место в трюме (сейчас программа показывает только вес груза справочно).\n\n"
                "   ДОСТУПНО ДЛЯ СЛЕДУЮЩИХ ДОРАБОТОК (файлы/события существуют, но пока в расчётах не используются):\n"
                "   • МодулиInfo.json (ModulesInfo.json) — точный список установленных модулей вашего корабля по "
                "слотам (класс, рейтинг, характеристики) — можно выводить фактические модули корабля вместо описания по памяти.\n"
                "   • Outfitting.json — модули, выставленные на продажу на ТЕКУЩЕЙ станции; Shipyard.json — корабли, "
                "которые продаются на текущей станции (и скидки станции, если есть) — пригодится помощнику по закупке "
                "модулей/кораблей, чтобы ехать за дешёвым модулем туда, где он есть в наличии.\n"
                "   • Backpack.json — предметы в рюкзаке командира (материалы для инженеров и т.п. на вас); "
                "ShipLocker.json — материалы и данные, лежащие в бортовом хранилище корабля. Полезно помощнику "
                "инженеров (не ходить за тем материалом, который уже лежит у вас в хранилище).\n"
                "   • События журнала MarketBuy / MarketSell (цена сделки и сколько тонн реально купили/продали), "
                "MissionCompleted (выплаты за задания), RedeemVoucher (оплата ваучеров за баны/бой) — по ним можно "
                "считать ФАКТИЧЕСКИЙ заработок за игровую сессию и сравнивать его с прогнозом CR/час нашей модели.\n\n"
                "Чего в файлах игры НЕТ (не будем выдумывать): реальной выгодности рынка СЕЙЧАС на других станциях, "
                "кроме той, чей рынок вы открыли (для этого нужны сетевые агрегаторы EDSM/Spansh); координат контуров "
                "хотспотов внутри колец; точного времени перелёта суперкруиза до конкретной планеты (зависит от "
                "расстояния в ls и манёвра — поэтому времена в приложении честно помечены как модель [ОЦЕНКА])."
            )),
            ("13. Частые проблемы и ответы (FAQ)", (
                "ЧАСТЫЕ ВОПРОСЫ И ЧТО ДЕЛАТЬ\n\n"
                "«Прилетел на новую станцию, а программа показывает старую / чужие сделки»\n"
                "   Нажмите «Определить позицию из игры сейчас» — она обновит всё мгновенно. Либо подождите до 15 секунд "
                "(работает авто-слежение). В старой версии в верхней сетке мог стоять режим «петли», который не "
                "учитывал станцию, и список станций смешивал сотни систем — теперь список станций строго по выбранной "
                "системе, а выбор станции переключает схему на «от станции».\n\n"
                "«Почему расчётная прибыль не совпадает с тем, что я получил в игре?»\n"
                "   Основные причины: (1) стоял не ваш трюм (базовый вместо расширенного или наоборот — проверьте "
                "поле «Трюм с модулями» или нажмите «Из игры»); (2) не хватило капитала — купили меньше тонн, чем "
                "поместилось бы в трюм (сверьте «Капитал» с балансом); (3) цены в агрегаторе старые — проверьте "
                "колонку «Возраст данных» и кнопку «Рынок из игры» после открытия рынка в игре; (4) низкий фактический "
                "остаток Stock или вы слили большой объём и спрос упал; (5) в добыче/маршрутах время посчитано по "
                "модели [ОЦЕНКА] — реальное время суперкруиза может отличаться.\n\n"
                "«Пишет, что в радиусе/системе не найдено ни одного контракта»\n"
                "   Проверьте: (а) регион вообще синхронизирован (есть ли станции этой системы — посмотрите подсказку "
                "в Настройках или синхронизируйте регион); (б) не стоит ли радиус слишком маленьким (например 5 ly "
                "без галочки «Только система якоря» может не захватить нужные станции продажи); (в) снимите галочку "
                "«фильтровать по возрасту» или нажмите в пустом экране «Снять фильтр возраста»; (г) проверьте капитал "
                "— если баланс 50 тыс. CR, дорогие контракты с закупкой дороже 50 тыс. за тонну физически недоступны.\n\n"
                "«Прыжки считаются слишком большими/маленькими»\n"
                "   Число прыжков = ceil(расстояние по прямой / дальность прыжка). Откройте Настройки и проверьте "
                "дальность прыжка или нажмите «Определить позицию из игры сейчас» — подставится MaxJumpRange из файла "
                "корабля. Помните: при рейсе с полным грузовым трюмом реальная дальность прыжка в игре обычно НИЖЕ, "
                "чем максимальная разгруженная, поэтому можно задать дальность чуть меньше для запаса.\n\n"
                "«Почему станция из списка синхронизирована, но рынок пустой или неправильный?»\n"
                "   Сторонние базы обновляются, когда другие игроки сливают данные с этой станции. Если туда давно "
                "никто не летал — цены старые. Встаньте на самой станции, откройте рынок в игре и нажмите «Рынок из игры» — "
                "цены вашей станции станут точными и свежими.\n\n"
                "«Можно ли лететь в систему, если для неё нужен permit?»\n"
                "   Программа не знает ваши разрешения и не имеет проверенного списка закрытых систем: перед рейсом "
                "проверяйте доступ в карте галактики игры (community-справочник: "
                "https://inara.cz/elite/logbook/78774/, данные сообщества, могут устаревать).\n\n"
                "«Куда писать жалобу или смотреть детали ошибки?»\n"
                "   Журналы работы программы — файлы logs/app.log и logs/sync.log в папке приложения (рядом с exe в "
                "собранном варианте). Там записаны причины ошибок синхронизации (например, код возврата sync-скрипта)."
            )),
        ]
        self._help_topics.append((
            "14. Факты сессии: сбыт груза, калибровка времени и цель навигатора", (
                "НОВЫЕ ИНСТРУМЕНТЫ НА ОСНОВЕ ВАШИХ ЛОКАЛЬНЫХ ФАЙЛОВ ИГРЫ (без сети)\n\n"
                "1) КНОПКА «ПРОДАТЬ ГРУЗ ИЗ ТРЮМА (CARGO.JSON)» (на вкладке поиска под фильтрами):\n"
                "   • Читает Cargo.json — точные товары и тонны, которые физически лежат в вашем трюме сейчас.\n"
                "   • Объём сбыта = ваши реальные тонны этого товара (НЕ весь размер трюма), ограниченные "
                "спросом рынка покупки: если у вас 8 т, а станция покупает только 5 т, программа честно "
                "покажет сбыт 5 т и предупредит в деталях, что 3 т останутся нераспроданными.\n"
                "   • Если ваше последнее событие MarketBuy этой покупки есть в прочитанном журнале — "
                "прибыль считается от вашей реальной закупочной цены. Если событие закупки не найдено "
                "(например, покупка была давно или файл лога старый) — программа показывает ТОЛЬКО ВЫРУЧКУ "
                "с прямой пометкой, что закупка не вычтена и это не чистая прибыль. Варианты с известной "
                "прибылью всегда стоят в списке выше вариантов-выручек.\n"
                "   • Охват поиска рынка сбыта берётся из полей блока «От текущей точки»: «Радиус» (ly) и "
                "«Макс. прыжков до цели». Если включена «Только система якоря» — сбыт ищется внутри вашей системы.\n\n"
                "2) КНОПКА «МОИ ФАКТИЧЕСКИЕ ВРЕМЕНА ИЗ ЖУРНАЛА» (в Настройках, группа временных моделей):\n"
                "   • Считает МЕДИАНЫ реальных интервалов вашей игровой сессии (по новейшему файлу журнала): "
                "посадка/торговля (Docked→Undocked), перелёт между станциями без прыжков (Undocked→Docked), "
                "подлёт после прыжка (FSDJump→Docked).\n"
                "   • Простои и AFK отсекаются: интервалы длиннее 25–30 мин в выборку не берутся. Если по "
                "параметру меньше 3 подходящих замеров — поле остаётся прежним (чтобы не подставлять случайность).\n"
                "   • Прошедшие порог значения сразу подставляются, сохраняются и пересчитывают поиск.\n\n"
                "3) КНОПКА «ФАКТИЧЕСКИЙ ЗАРАБОТОК ЭТОЙ СЕССИИ» (там же в Настройках):\n"
                "   • Считает по событиям журнала сессии реальную выручку и фактический торговый результат "
                "(TotalSale − AvgPricePaid×Count — цена продажи минус реальная цена вашей закупки из игры) "
                "и награды за выполненные задания (MissionCompleted.Reward).\n"
                "   • Показывает реальный CR/ч за всё время от старта сессии до последней сделки (в это время "
                "честно входят перелёты и простои) и сравнивает с медианным прогнозом модели из таблицы, "
                "объясняя причину разницы.\n\n"
                "4) ЗАПАС ДАЛЬНОСТИ ПРЫЖКА ПОД ГРУЗ (поле в % в Настройках):\n"
                "   MaxJumpRange из Loadout — максимальная дальность карточки корабля. С полным трюмом прыжок "
                "короче. Задайте запас (например 10–15 %) — при расчёте числа прыжков дальность берётся "
                "уменьшенной на этот процент, а исходная дальность настроек не портится.\n\n"
                "5) ЦЕЛЬ НАВИГАТОРА И ИНДИКАТОР ИЗ STATUS.JSON:\n"
                "   Под голубой строкой позиции есть серая строка, обновляемая каждые 15 секунд из Status.json: "
                "баланс в игре, остаток топлива (основной бак + резерв) и цель, проложенная в вашем навигаторе. "
                "Кнопка «Якорь = цель навигатора из игры» ставит якорь поиска на СИСТЕМУ вашей цели (система "
                "находится по точному System id64; если система неизвестна локально — программа честно покажет "
                "её id, не подставляя случайное имя). Поле Destination.Name в Status.json — это имя точки "
                "цели (станции/тела), а не обязательно имя системы — поэтому мы опираемся на id64 системы.\n\n"
                "6) ДЕТАЛИ СДЕЛКИ: ЧЁРНЫЙ РЫНОК, СТАТУС, ТОПЛИВО, ПЕРМИТЫ:\n"
                "   Внизу детального расчёта теперь блок «Состояние игрока»: остаток топлива с датой снимка, "
                "ваш юридический статус LegalState (с предупреждением, если он не Clean) и сведение о чёрном "
                "рынке станции продажи по вашему журналу (признак 'blackmarket' в услугах при посадке Docked). "
                "Отсутствие записи о чёрном рынке в логе НЕ доказывает его отсутствие — так и написано. "
                "Также честно указано: признаки пермитов (разрешений на вход в системы) в данных программы "
                "отсутствуют — нужен ли для маршрута пермит, приложение не проверяет; у вас разрешение уже "
                "могло быть получено. Проверяйте доступ в карте галактики игры (community-справочник: "
                "https://inara.cz/elite/logbook/78774/, данные сообщества, могут устаревать).\n\n"
                "7) АВТОПЕРЕСЧЁТ И ЗАПОМИНАНИЕ ШИРИН:\n"
                "   • Если изменить вручную трюм, капитал, лимит прыжков на панели или параметры модели на "
                "вкладке «Добыча», открытая таблица сама пересчитывается через ~0,7 с по УЖЕ загруженным "
                "данным — БЕЗ сети и без перезагрузки регионов/сканов. Это исключает ситуацию, когда в поле "
                "один трюм, а таблица всё ещё показывает прибыль для старого.\n"
                "   • Ширины всех колонок, которые вы подгоняете мышью, и размер окна запоминаются и "
                "восстанавливаются после перезапуска приложения. Файл settings.json теперь пишется "
                "атомарно (через временный файл и подмену) — исключён сбой настроек при одновременной записи."
            )))
        self._help_topics.append((
            "15. Вкладка «Где купить» — где взять корабль или модуль",
            "ВКЛАДКА «ГДЕ КУПИТЬ» (что продают верфи Shipyard и магазины Outfitting)\n\n"
            "1) ЧТО ИЩЕМ: переключатель «Модуль (Outfitting)» или «Корабль (Shipyard)». Для модуля выберите "
            "пункт ИЗ СПИСКА — поиск идёт по точному системному символу модуля (symbol): турель не подменится "
            "фиксированной или гимбал-версией. Галочка «Любой класс/рейтинг этого названия» (по умолчанию ВЫКЛЮЧЕНА) "
            "ищет любую модификацию с тем же английским именем. Для корабля сравнение строгое по модели: Python и "
            "Python Mk II различаются, а написания Cobra MkV и Cobra Mk V считаются одним кораблём.\n\n"
            "2) ОТКУДА СЧИТАТЬ И ГДЕ СИНХРОНИЗИРОВАТЬ:\n"
            "   • «Система-точка» — откуда считается расстояние. Кнопки «Из игры» и «Из настроек» берут вашу систему "
            "без сети. Галочка «Только система якоря» отключает радиус и ищет СТРОГО внутри этой системы.\n"
            "   • Кнопка «Синхронизировать регион и найти» запускает отдельный sync-подпроцесс tools/sync/fetch_equipment.py "
            "(сеть ТОЛЬКО там, Spansh, паузы ≥2 с). Он скачивает станции со списками модулей/кораблей и датами "
            "подтверждения источника (outfitting_updated_at / shipyard_updated_at) и сохраняет в ОБЪЕКТНУЮ БД "
            "local_cache.db (таблицы equip_stations, equip_modules, equip_ships, equip_area_scans в каталоге "
            "%LOCALAPPDATA%\\EDTraderAssistant\\data). Каноническая база данных НЕ перезаписывается — она по правилам "
            "собирается только build_db.py. Данные local_cache.db переживают перезапуск и пересборку дистрибутива.\n"
            "   • Кэш охвата живёт 24 часа (по честному времени скачивания снимка): меньший радиус внутри свежего "
            "большего читается из БД БЕЗ сети и БЕЗ повторного скачивания уже загруженного региона. Кнопка «Принудительно "
            "с сети» обходит этот кэш.\n"
            "   • «Найти в БД (без сети)» ищет только по уже скачанному в local_cache.db — мгновенно и офлайн.\n"
            "   • «Импорт из файлов игры» читает локальные Outfitting.json и Shipyard.json без сети. В них стоят "
            "НАСТОЯЩИЕ цены покупки (BuyPrice / ShipPrice) и время записи файла. Откройте магазин модулей или верфь в "
            "игре — файл обновится — и нажмите кнопку. Важно: эти два файла могут быть записаны на РАЗНЫХ станциях "
            "в разное время, поэтому каждый импортируется независимо на СВОЮ станцию (по MarketID) и не смешивается.\n\n"
            "3) ФИЛЬТРЫ И КОЛОНКИ: макс. прыжков (0 = без лимита; прыжки — [ОЦЕНКА] минимального числа перелётов по "
            "прямым расстояниям между системами при эффективной дальности прыжка из настроек, пермиты не проверяются), "
            "макс. удаление от звезды LS (0 = без лимита; если LS станции неизвестен и фильтр включён, станция не "
            "показывается — счётчик в статусе), «Пад под корабль настроек» (показываются только станции, чей максимальный "
            "пад >= паду вашего корабля). Колонка «Прыжки (оц.)» — оценка, «Тело / планета» — тело расположения станции.\n\n"
            "4) ЦЕНА И ВОЗРАСТ: «Тип цены» = «станция» (реальная цена из отчёта станции или файла игры) или «каталог*» "
            "(когда цена станции в источнике отсутствует — подставлена справочная цена из каталога модулей, она помечена * "
            "и тултипом, это НЕ цена конкретного магазина) или «за ARX» (проверено на живом Outfitting.json 27.12.2026: бывает BuyPrice=0 и указан BuyMercCoinsPrice — например 450 ARX; такой предмет продаётся за ARX, а не кредиты, поэтому каталожная цена в кредитах ему НЕ подставляется, в таблице выводится «N ARX», а в расчёт бюджета кредитного плана закупки он не входит). «Возраст данных» — от даты подтверждения состава магазина"
            "источником (а если её нет — от времени скачивания в нашу БД, с подписью в тултипе). Старше 30 суток — фоновая "
            "подсветка и «[>30 дн.]» (эвристика). Помните: Spansh собирает отчёты от игроков, и старая дата означает "
            "прежде всего «станцию давно никто из загрузчиков не проверял». Двойной клик — все детали; кнопка "
            "«Копировать систему для карты галактики» копирует название системы для вставки (Ctrl+V) в карту галактики.\n\n"
            "5) МЕТКИ РЕДКОСТИ (FIX-4 аудита 2026-12-28): модули с ограничением покупки помечены в подписи списка и "
            "подсвечены в таблице «Где купить»: «Powerplay» (за очки Powerplay — 19 модулей в каталоге), «доступ по "
            "entitlement: …» (условия покупки из fdev_outfitting, в т.ч. Guardian-ветка), «только корабль: …» "
            "(модули под конкретный корпус — например Mining Volley Repeater только для Type-11 Prospector / Anaconda "
            "Mk II), «преинженерный/CG» (варианты инженерных кампаний). Метки — информация об ограничениях покупки из "
            "наших данных; наличие на станции они не отменяют."
        ))
        self._help_topics.append((
            "16. Вкладка «Оснащение (фит)» — подбор модулей под механику и закупка",
            "ВКЛАДКА «ОСНАЩЕНИЕ (ФИТ)» (список модулей под механику и где их купить меньшим числом поездок)\n\n"
            "1) ШАБЛОНЫ ПОД МЕХАНИКИ ФАРМА/БОЯ (5 готовых базовых рекомендаций):\n"
            "   • Лазерная добыча — Mining Laser (×2), Prospector рейтинга A (множитель выхода фрагментов ×3.5 — факт "
            "по вики Prospector, не зависит от размера контроллера), Collector LC, Refinery (бункеры перерабатывают "
            "осколки в 1 т товара), DSS для поиска хотспотов, щит и грузовые трюмы.\n"
            "   • Добыча из ядер (Core) — для Void Opals, Benitoite, Monazite и др., которые НЕ добываются одним лазером: "
            "Seismic Charge Launcher (существует только класса 2 — нужен Hardpoint размера ≥2!), Abrasion Blaster, "
            "Pulse Wave Analyser (в слот Utility), лимпеты, Refinery, щит и трюмы.\n"
            "   • Торговля — малый щит + заполнение свободных внутренних слотов Cargo Rack подходящего размера "
            "(опциональный топливный ковш по галочке). Показывается итоговый тоннаж от новых трюмов.\n"
            "   • Бой PvE (охота за головами/отбитие пиратов — НЕ против инопланетян AX) — связка Multi-Cannon + Beam "
            "Laser, щит, усиление корпуса, Kill Warrant Scanner и Shield Booster в слотах Utility; свободные "
            "хардпоинты добиваются оружием тех же групп. Опции выживания глушилка (Chaff), гранатница (Heat Sink) и "
            "блок щитовых ячеек (Shield Cell Bank) есть галочками, но по умолчанию ВЫКЛЮЧЕНЫ (utility-слоты дефицитны, "
            "SCB требует внутренний слот и боезапас). Базовый учебно-практический шаблон, а не «единственная мета» и "
            "не расчёт энергопотребления в бою.\n"
            "   • Исследование — Fuel Scoop для заправки от звёзд, DSS для картографирования планет, AFMU для полевого "
            "ремонта модулей, компактный щит и трюм под расходники.\n\n"
            "2) КАК СЧИТАЮТСЯ СЛОТЫ И ЧТО ТАКОЕ «НЕ ВЛЕЗАЕТ»: слоты корабля (optional_slots, hardpoints, utility) "
            "берутся из справочника кораблей. Учитывается правило игры: модуль меньшего размера (класса) можно поставить "
            "в больший слот, больше в меньший — нельзя; каждый слот занимается максимум одним модулем. Если позиции "
            "шаблона не хватает подходящего слота (например, у Hauler всего один маленький Hardpoint и нет слота под "
            "сейсмические заряды класса 2), позиция НЕ прячется и НЕ подменяется — она выводится красной строкой "
            "«НЕ ВЛЕЗАЕТ» с причиной и оценкой стоимости. Вы можете снять галочку с конкретной позиции (например, со "
            "второго лазера) и нажать «Пересобрать» или включить/выключить «Дозаполнять свободные слоты Cargo Rack». "
            "Нумерация Opt 1.. — это сортировка слотов по убыванию размера для читаемости, а не игровые номера Slot01. "
            "Restricted-слоты кораблей (military, ship-specific майнинг-хардпоинты Type-11, отсеки лимпетов/истребителей) "
            "учитываются: в них ставится только допустимая группа модуля (данные slot_meta из локальных coriolis-файлов; "
            "Cargo Rack в military-слоты не ставится), а о пустых ограниченных слотах и о «маленьком классе в большой "
            "слот» есть честные заметки. Не моделируются инженерия и питание/тепло в бою. Справочный просмотр инженерных модификаций (БЕЗ влияния на итоги фита) — подвкладка «4. Инженерия (справка)», подробности — «Помощь», тема №36. Цена и масса — каталожные; "
            "лимпеты (по 101 CR и 1 т трюма каждый) в стоимость модулей не включены — для пресетов с "
            "лимпет-контроллерами в сводке есть заметка «покупные лимпеты занимают трюм: 1 лимпет = 1 т».\n\n"
            "3) СВЕРКА С ВАШИМ КОРАБЛЕМ: программа читает последнее событие Loadout из хвоста вашего журнала (без сети). "
            "Если выбранный в фите корабль совпадает с вашим текущим кораблём в Loadout, позиции сравниваются по точному "
            "символу модуля с учётом КОЛИЧЕСТВА одинаковых модулей (если на корабле стоит 2 трюма одного типа — они "
            "засчитают 2 позиции, а не все подряд). Такие строки помечены «Уже стоит» (зелёная подсветка статуса), а "
            "бюджет покупки считается только на недостающее. Если у установленного модуля в журнале флаг On=false или "
            "целость Health ниже 100%, статус дополняется пометками «(ВЫКЛЮЧЕН)» / «(повреждён X%)» — на расчёт мощности "
            "и массы это не влияет (модель честно считает «всё включено»). Если выбран другой корабль — сравнение честно "
            "отключается.\n\n"
            "4) ПЛАН ЗАКУПКИ (подвкладка «2. План закупки»): выберите систему «От системы», радиус (или «Только система "
            "якоря»), при желании лимит прыжков/LS/пада корабля фита. Кнопка «Найти в БД (без сети)» использует "
            "станции уже в local_cache.db (можно предварительно синхронизировать их на вкладке «Где купить» или "
            "импортировать свою станцию из игры); кнопка «Синхронизировать и план» сама загружает "
            "недостающий охват через sync-подпроцесс. Программа по способу жадного покрытия (сначала станция, продающая "
            "максимум нужных позиций из фита сразу) подбирает минимум поездок: на первой покупаете всё доступное из "
            "списка, на следующей — остаток и т.д. Одинаковые модули с количеством ×2 покупаются на одной станции, если "
            "она их продаёт. Что не нашлось в охвате — честно выносится в «НЕ НАЙДЕНО» (не подменяется другим рейтингом). "
            "Это эвристика минимума остановок, а не математически доказанно кратчайший маршрут. План можно посмотреть "
            "текстом и скопировать в буфер одной кнопкой.\n\n"
            "5) РАСЧЁТ МОЩНОСТИ ЭНЕРГОБЛОКА И МАССЫ: под сводкой фита выведена карточка энергобаланса "
            "(зелёная при запасе, бордовая при дефиците — с высококонтрастным цветом текста) и выбор «Рейтинг "
            "энергоблока» (A, B, C, D, E). Выработка берётся из каталога модулей: поле pgen стандартного "
            "Power Plant (выбранного вами рейтинга в том классе-размере, что и слот энергоблока корабля; "
            "гибридные Guardian Hybrid PP не подменяют стандартный). Потребление — сумма колонки power всех "
            "модулей фита и базовых систем (двигатели, ФСД, жизнеобеспечение, распределитель энергии, сенсоры). "
            "Если фит выбран на ваш ТЕКУЩИЙ корабль и журнал даёт Loadout — базовые системы берутся точно из "
            "вашего Loadout (реальные класс/рейтинг установленных модулей); для другого корабля базовые системы "
            "считаются по заводскому рейтингу E с явной подписью об этом. Если энергии не хватает — карточка "
            "показывает дефицит в MW и минимально достаточный рейтинг стандартного энергоблока того же размера "
            "(либо сообщает, что не хватает даже рейтинга A). Дефицит показан с оговоркой «худший случай»: в реальном "
            "полёте отключение нагрузки идёт по приоритету. В карточке также строка «энергоблок на корабле установлен: "
            "например 2E» — фактический рейтинг PP из вашего Loadout (расчёт при этом ведётся по выбранному в комбо "
            "рейтингу: дефолт «A» оставлен намеренно — это моделирование цели апгрейда). Также считается СУХАЯ масса "
            "корабля с модулями (корпус из hull_mass_t + базовые модули с учётом выбранного рейтинга PP + модули фита, "
            "БЕЗ массы топлива и лимпетов) и сравнивается с оптимальной массой двигателей (optmass каталога — выше неё "
            "управляемость и тяга хуже идеальных); рядом строка «с грузом раскладки: X + cargo = Y т» с оговоркой, что "
            "с полным трюмом оценка оптимальной массы может измениться (загрузка игрока не выдумывается). Бронепластины "
            "(bulkheads) в расчёте массы НЕ учитываются, пока в комбо «Тип брони корпуса» (вкладка «Оснащение "
            "(фит)») не выбран тип брони: «не выбрана» — голый корпус (стоковое поведение). Данные брони есть в "
            "локальном каталоге; при выборе брони её масса добавляется к массе фита РОВНО один раз, а "
            "итоговая броня показывается с меткой источника формулы. Об этом прямо сказано в допущениях. "
            "Кнопка «Энергия и масса: "
            "расчёт» открывает полную расшифровку: какие именно базовые модули взяты в расчёт, главные потребители "
            "среди модулей фита, характеристики распределителя энергии из каталога (перезарядка и ёмкость WEP/ENG/SYS; "
            "в игре запас отображается как «MW», физически ≈ МВт·с / МДж), массу по слагаемым, ориентировочную дальность "
            "прыжка и серию прыжков по топливу ([ОЦЕНКА], app/jump_range.py — формула EDCD/coriolis) и все допущения. "
            "Расчёт предполагает ВСЕ модули включёнными одновременно (пиковый спокойный случай); нагрев/тепло, циклы "
            "стрельбы и энергетические приоритеты в бою не моделируются.\n\n"
            "5а) КНОПКА «ЖИВУЧЕСТЬ: ОЦЕНКА» — карточка живучести фита [ОЦЕНКА] (только данные каталога, без выдуманных "
            "коэффициентов): броня (если в комбо «Тип брони корпуса» выбрана броня — итоговая по формуле "
            "EDCD/coriolis Calculations.js с пометкой «игровая сверка не выполнена»; иначе база корпуса + усиления "
            "корпуса, аддитивно), щит (реген/резисты из каталога, "
            "бустеры; ёмкость — только оценка с пометкой, что модификатор массы неизвестен точно) и вооружение (DPS с "
            "нормализацией по скорострельности и ролью типа урона T/K/E; значения между типами урона несопоставимы).\n\n"
            "Теплоёмкость (параметр корпуса): N — условная единица из данных Coriolis; не физическая "
            "величина, модель нагрева не симулируется.\n\n"
            "6) ПОДВКЛАДКА «3. Корабли под метод» — справка, какие корабли подходят под выбранный сверху метод "
            "и сколько стоят. Программа НЕ выдумывает собственный «балл лучшего корабля». Вместо него показываются "
            "проверяемые рекомендации двух источников проекта и фактическая проверка слотов:\n"
            "   • «Вики» — корабль входит в список рекомендованных (infobox suggestedships) страниц вики Miner, "
            "Trader, Explorer, Combat (список проверен 27.12.2026; ссылки — в деталях каждой строки). "
            "В списках вики «Eagle Mk II» и «Viper Mk III» соответствуют "
            "записям в нашей БД «Eagle» и «Viper» (точное сопоставление по ships.id). Список вики Explorer также "
            "включает Nomad, но это SLV (запускаемый аппарат), а не корабль верфи в нашей таблице из 49 корпусов — "
            "его в списке нет, как нет и Copperhead, которого нет в справочнике кораблей.\n"
            "   • «Гайд» — корабль прямо назван в гайде проекта guide/beginner-guide.html (разделы "
            "9–10: лестницы торговых петель и галактической торговли, лестница лазерной добычи «Hauler/Adder → Asp "
            "Explorer → Python → Type-11», стандарты экспедиций Diamondback/Asp и бой Vulture / Fer-de-Lance). "
            "«Вики + гайд» (зелёная плашка) — корабль назван в обоих списках. Честная оговорка (этап 09): гайд "
            "проекта — авторский синтез с указанными источниками (вики-рекомендации + расчёт по слотам/трюму "
            "каталога кораблей), поэтому совпадение списков не является независимым перекрёстным подтверждением.\n"
            "   • Галочка «Только рекомендованные источниками» по умолчанию ВКЛЮЧЕНА — показывает список "
            "рекомендаций источников, отсортированный по цене корпуса от дешёвого к дорогому (естественная лестница "
            "апгрейда; сортировать можно и по любой другой колонке кликом заголовка). Снимите галочку — появятся "
            "все 49 корпусов из каталога: группа «Вне списков (по слотам)» (формально влезает, но в списках источников "
            "не значится) и в самом конце — «Не подходит по слотам».\n"
            "   • Ключевые слоты проверяет наш фит-движок на реальных слотах корпуса из каталога кораблей. Например, для ядерной "
            "добычи без слота Hardpoint размера >=2 под сейсмозаряд класса 2 корпус получает «Не подходит по слотам» "
            "(у Hauler и Sidewinder такого слота нет, а у Adder с HP размера 2 — есть). Слоты Hardpoint модулями "
            "расширять нельзя.\n"
            "   • Колонки цен: «Цена корпуса» — retail_cost_cr из каталога (EDCommons, verified, без скидок). "
            "«Корабль+модули*» — сумма цены корпуса и модулей, реально размещённых в слоты шаблона на ЭТОМ корпусе "
            "(у разных корпусов влезают модули разных классов, поэтому сумма модулей различается). В стоимость не "
            "входят лимпеты, скидки и страховка. Фильтр «Комплект до … млн CR» ограничивает выборку по этой сумме.\n"
            "   • Колонка «Ранг Navy для покупки» (янтарная плашка) — предупреждение о 7 корпусах с закрытой покупкой "
            "по военному рангу (по вики Federal Navy / Imperial Navy / Ranks, 27.12.2026): например, Imperial "
            "Courier (ранг 3 Master Imperial Navy), Imperial Clipper (7 Baron), Imperial Cutter (12 Duke), Federal "
            "Dropship (3 Midshipman Federal Navy), Federal Corvette (12 Rear Admiral). Одних кредитов мало — без "
            "нужного ранга Navy верфь не продаст корабль; сами ранги набираются миссиями фракций Navy.\n"
            "   • Кнопка «Построить фит на этом корабле» переносит выбранный корпус в фит и переводит на вкладку "
            "«1. Состав фита». Кнопка «Найти верфи с этим корпусом» открывает вкладку «Где купить» с выбранной "
            "моделью корабля и ищет по уже скачанным в local_cache.db станциям (без сети — если верфи этого региона "
            "ещё не загружены, на вкладке «Где купить» нажмите «Синхронизировать регион и найти»). Двойной клик или "
            "«Почему / детали покупки» — источники, комментарии, ранг, цены, энергобаланс и все позиции фита."
        ))
        self._help_topics.append((
            "17. Режимы экономики: быстрый / офлайн / полная синхронизация",
            "Поиск «От текущей точки» работает в одном из трёх режимов "
            "(переключатель — «Настройки» → «Поиск маршрутов»):\n"
            "   • «Быстрый: поиск + онлайн-обновление лучших предложений» "
            "(по умолчанию) — результаты показываются сразу по сохранённым "
            "данным, затем за ~10–40 секунд приложение проверяет свежие "
            "цены в лучших станциях (сервисы Spansh) и обновляет их в базе. "
            "Если сети нет или серверы не ответили — остаются сохранённые "
            "данные с пометкой возраста (жёлтая плашка с кнопками «Повторить "
            "онлайн-проверку» и «Полная синхронизация региона»). Полная "
            "синхронизация региона не требуется.\n"
            "   • «Только сохранённые данные (без сети)» — интернет не "
            "используется вовсе; возраст данных показывается в результатах и "
            "на вкладке «Синхронизация». В этом режиме цены НЕ обновляются: "
            "кнопки синхронизации задизейблены, фоновая синхронизация "
            "приостановлена. Чтобы обновить цены, сначала переключите режим "
            "экономики в «Настройки» → «Поиск маршрутов» (например, в "
            "«Быстрый» или «Полная синхронизация региона»), затем нажмите "
            "«Синхронизировать регион» на вкладке «Синхронизация».\n"
            "   • «Сначала полная синхронизация региона (долго, но самые "
            "полные данные)» — текущее историческое поведение: перед поиском "
            "загружаются цены ВСЕХ систем в радиусе (при 30 световых годах "
            "~15–25 минут; данные хранятся 6 часов).\n\n"
            "Плашки над таблицей результатов: жёлтая — онлайн-проверка не "
            "удалась (показаны сохранённые данные, возраст до X ч); "
            "серо-зелёная — цены частично обновлены («Цены обновлены в i из "
            "N станций…», при нехватке бюджета проверяется меньше систем — "
            "честная метка «проверено N из K систем»); при пустом онлайн-"
            "результате — плашка с кнопками «Расширить радиус», «Синхронизировать "
            "регион полностью», «Перейти в режим «Только сохранённые данные»».\n\n"
            "Возраст данных считается ЧЕСТНО: по времени рынка станции в "
            "источнике (price_ts), а не по времени скачивания (fetched_at): "
            "свеже скачанная, но старая по времени рынка цена «свежей» не "
            "становится. Контрабанда по умолчанию исключается из выдачи "
            "(allow_prohibited выключен); если список запрещёнок станции "
            "неизвестен, лега сохраняется с пометкой «контрабанда "
            "неизвестна» («неизвестно» ≠ «чисто»). Ранжирование — только "
            "локальный расчёт CR/час нашей временной моделью.\n\n"
            "Смена режима НЕ сбрасывает корабль, трюм, капитал и позицию "
            "игрока. Сортировка и фильтры вкладки поиска (возраст, мин. "
            "маржа/прибыль, капитал) работают во всех режимах одинаково."
        ))
        self._help_topics.append((
            "18. Русские названия модулей в деталях фита",
            "Двойной клик по позиции фита («Оснащение (фит)» → «1. Состав фита») "
            "показывает «Модуль (RU)» и рядом «Модуль (EN)» с системным символом. "
            "Русские названия берутся из локального словаря "
            "data/fdevids/module_ru.json (948 из 958 модулей каталога). Источник — "
            "НЕ официальный перевод Frontier: это RU-локализация, извлечённая из "
            "файлов русской версии клиента игры сообществом (репозиторий "
            "Cybertveu/ed-localization-fix, тег v1.2.1, лицензия GPL-3.0), поэтому "
            "в «Помощи» указываем происхождение честно.\n"
            "Почему часть позиций остаётся английской: (а) в словаре нет строки — "
            "обычно это служебные плейсхолдеры «Unrecognised X» (10 символов), для "
            "них показывается надпись «в локальном словаре не найден» и точное "
            "английское имя из БД — без выдуманных переводов; (б) в диалоге покупки "
            "на станции RU добавляется в скобках [RU: ...] только когда перевод "
            "найден. Английское имя и системный символ всегда остаются рядом: по "
            "ним модуль сверяется с гайдами, Coriolis/Inara и Journal Loadout игры."
        ))
        # D (волна 3): абзацы «Помощи» о новых кнопках волны 06B — с РЕАЛЬНЫМИ
        # именами кнопок и честным поведением (без выдуманных механик).
        self._help_topics.append((
            "19. Вкладка «Добыча» — кнопка «Продать найденный минерал»",
            "В карточке места вкладки «Добыча» (двойной клик по строке таблицы "
            "результатов кнопки «Найти места добычи» или кнопка «Детали "
            "выбранного места») есть кнопка "
            "«Продать найденный минерал». Она переносит вас на вкладку «Поиск "
            "контрактов» в блок «От текущей точки»: точка отсчёта ("
            "«Система-якорь») становится система сбыта из вашего журнала "
            "игры, а в жёлтую заметку над выдачей выносятся ТОЧНЫЕ цифры "
            "сбыта минерала (цена, CR/ч, дистанция, число прыжков). "
            "Важно: в блоке «От текущей точки» фильтра по товару нет — "
            "после перехода нажмите «Лучшие контракты отсюда» и ищите этот "
            "товар в выдаче, сверяясь с заметкой. Если журнал не дал данных "
            "сбыта (нет событий рынка/сигналов) — программа честно скажет "
            "причину и НИКУДА не перейдёт. Если позиция из журнала не "
            "прочитана — переход без смены якоря, с явным ПРЕДУПРЕЖДЕНИЕМ "
            "(якорь не меняется автоматически). Режим экономики при этом НЕ "
            "переключается."
        ))
        self._help_topics.append((
            "20. Вкладка «Сложные маршруты» — кнопка «Освежить цены этого маршрута»",
            "Под сводкой построенного маршрута есть кнопка «Освежить цены "
            "этого маршрута»: она запрашивает цены рынков лег лучшего "
            "маршрута у Spansh (до 10 рынков, пауза ≥2 с между запросами), "
            "сливает их в кэш региона и пересчитывает цепочки по новым "
            "ценам. Результат — плашка «Цены лег обновлены: K из N рынков "
            "(Spansh, <время>); остальные — из базы (возраст до X ч)». Кнопка "
            "активна только после построения маршрута. В режиме экономики "
            "«Только сохранённые данные (без сети)» кнопка выключена с "
            "тултипом «Режим без сети: обновление невозможно». Если во время "
            "обновления сменить режим экономики — результат честно "
            "отбрасывается (check-and-discard), кэш не пишется. Леги с "
            "устаревшими ценами подсвечены янтарной строкой и колонкой "
            "«Возраст» — они и есть повод нажать кнопку."
        ))
        self._help_topics.append((
            "21. Возраст данных: какое время показывает каждая метка",
            "Метки возраста по всему приложению показывают РАЗНЫЕ времена — "
            "тултип у каждой метки говорит, какое именно время показано "
            "(единый язык возраста, модуль app/age_scale.py): (1) возраст "
            "контрактов, цепочек и колонок «Возраст данных» в таблицах "
            "поиска: для строк из локальной базы — время снимка данных "
            "Spansh (когда Spansh выгрузил цены), для региональных строк — "
            "время обновления рынка станции; "
            "(2) вкладка «Синхронизация» и метки загрузки — время скачивания "
            "данных; (3) блок «От текущей точки» и строка региона — время "
            "синхронизации региона (кэш region-данных); (4) «Недавно "
            "обновлённые рынки» — время fast-TTL кэша быстрой проверки. "
            "Пороги одинаковые везде: свежий <6 ч (зелёный), возможно "
            "устарело 6–24 ч (жёлтый), устарело >24 ч (красный). Старая дата "
            "означает прежде всего «данные давно не обновлялись», а не "
            "«цены изменились». Есть также метка «возраст неизвестен»: цена "
            "взята из свежего снимка данных, но источник не подтвердил, когда "
            "рынок этой станции обновлялся в последний раз (метка времени рынка "
            "у станции старая или недостоверная). Сама цена может быть "
            "актуальной — проверьте её в игре. Для вкладки сбыта из трюма "
            "возраст — время снимка данных рынка; если дата отсутствует — "
            "«возраст неизвестен»."
        ))
        self._help_topics.append((
            "22. Дальности прыжка: пустой корабль и полный трюм",
            "Кнопка «Энергия и масса: расчёт» вкладки «Оснащение (фит)» показывает "
            "дальность прыжка [ОЦЕНКА] (формула EDCD/coriolis, app/"
            "jump_range.py) для пустого корабля и, если в журнале есть "
            "Cargo.json, — дальность С ПОЛНЫМ ТРЮМОМ (масса раскладки + груз) "
            "с возрастом файла Cargo.json. Для старого файла (>24 ч) "
            "добавляется пометка «[оценка по старому Cargo.json]»; если "
            "файла нет — показывается только пустой вариант. Корабль со "
            "штатно SCO-оптимизированным FSD помечен «FSD SCO-оптимизирован» "
            "(флаг из каталога; нет данных — маркер не показывается). В блоке "
            "поиска вкладки «Поиск контрактов» есть указатель на эту "
            "карточку. Все дальности — оценки временной модели: реальная "
            "дальность в игре зависит от SCO-режима, энергобаланса и веса "
            "лимпетов; сверяйтесь с игрой перед длинными перелётами."
        ))
        # Волна 4 (пункты 2/15/7/8/6/14/9): новые кнопки и строки — реальные имена
        self._help_topics.append((
            "23. «Мой корабль: подтянуть Loadout» — фит из установленного на корабль",
            "Кнопка «Мой корабль: подтянуть Loadout» (вкладка «Оснащение (фит)», "
            "подвкладка «1. Состав фита») берёт ПОСЛЕДНЕЕ событие Loadout журнала "
            "игры (какие модули реально установлены на ваш корабль) и подтягивает "
            "его как basis фита: позиции пресета, совпавшие с установленными, "
            "получают статус «Уже стоит» (с суффиксами ВЫКЛЮЧЕН/повреждён), "
            "комбо «Корабль» переключается на корабль журнала, пресет НЕ меняется. "
            "Несовпавшие модули и расхождение корабля — честный список под "
            "кнопкой. Если Loadout в журнале не найден — честное сообщение, "
            "экран не меняется. Только чтение журнала — без сети."
        ))
        self._help_topics.append((
            "24. «Карточка корабля» — масса, прыжок, трюм, живучесть, модули",
            "Кнопки «Карточка корабля» есть в двух местах: «Настройки» → «Игрок» "
            "и вкладка «Оснащение (фит)», подвкладка «1. Состав фита». Диалог "
            "показывает по последнему событию Loadout журнала игры: массу без "
            "груза и с грузом, дальность прыжка без груза и с грузом, трюм и "
            "живучесть — ВСЁ с пометкой [ОЦЕНКА] (модель временная, сверяйтесь с "
            "игрой), плюс список установленных модулей с русскими именами и "
            "статусами (ВКЛ/ВЫКЛ/повреждён). Если Loadout в журнале не найден — "
            "честное сообщение. Только чтение журнала и каталога — без сети."
        ))
        self._help_topics.append((
            "25. «Маршрут поездок», «Экспорт фита…» и «Экспорт плана…»",
            "Кнопка «Маршрут поездок» (вкладка «Оснащение (фит)», подвкладка "
            "«2. План закупки») считает порядок объезда остановок плана закупки "
            "от якоря (позиция журнала, fallback — комбо «Точка отсчёта»): "
            "колонка «Порядок» в таблице плана и текст плеч с проверкой дальности "
            "прыжка. Это эвристика порядка («ближайший сосед»), НЕ оптимум. "
            "Кнопки «Экспорт фита…» (подвкладка 1) и «Экспорт плана…» "
            "(подвкладка 2) сохраняют текст фита/плана в файл .txt в папку "
            "exports пользовательского каталога программы; к экспорту плана "
            "добавляются строки маршрута, если он посчитан. Пустой фит/план не "
            "экспортируются — честное сообщение. Всё — только локальные данные, "
            "без сети."
        ))
        self._help_topics.append((
            "26. Строка «Цена фита / Rebuy» под сводкой фита",
            "Под сводкой вкладки «Оснащение (фит)» показывается цена фита по "
            "КАТАЛОЖНЫМ ценам (корпус + размещённые модули) и Rebuy "
            "(повторная покупка) [ОЦЕНКА] — стоимость страховки по уровням 95.0% "
            "(Стандарт), 96.3% (Beta тестер) и 97.5% (Alpha тестер). Терминология "
            "уровней — по дампу русской локализации EDSY (lang-ru.json, Crowdin, "
            "обращение 28.12.2026). Формула rebuy — доля от (корпус + модули); "
            "расчёт может отличаться от игры. Это НЕ цены станции покупки — для "
            "покупок смотрите план закупки."
        ))
        self._help_topics.append((
            "27. «Куда продать товар» — блок «От текущей точки» вкладки «Поиск контрактов»",
            "В блоке «От текущей точки» есть комбо «Продать товар» (заполняется из "
            "Cargo.json трюма, спроса рынка станции Market.json, рынка якоря из "
            "кэша региона и добычи) и спинбокс объёма. Кнопка «Куда продать товар» "
            "ищет станции с лучшим спросом от точки отсчёта (журнал игры, fallback "
            "— комбо/настройки) и открывает страницу результатов с честным "
            "дисклеймером: если нет данных о спросе — только выручка, если есть "
            "данные о закупке — чистая прибыль. Все цены — из локальных кэшей/базы "
            "с указанием возраста; без сети, если выбран режим «Только сохранённые "
            "данные»."
        ))
        self._help_topics.append((
            "28. Разбивка заработка сессии: торговля / добыча / миссии",
            "В диалоге «Фактический заработок сессии из журнала» (кнопка «Фактический "
            "заработок этой сессии» в блоке «Временные модели [ОЦЕНКА]» вкладки "
            "«Настройки») после разделов «Торговля» и «Награды за "
            "задания» добавляется разбивка по корзинам: торговля, добыча "
            "(минералы — категория каталога 'Minerals'), миссии, а также ЧЕСТНЫЙ "
            "счётчик событий вне расчёта заработка (неизвестные символы "
            "commodity не гонятся ни в одну корзину) и сделок без AvgPricePaid. "
            "Тоннаж добычи (MiningRefined и пр.) пока не парсится — имена событий "
            "с живым журналом не сверены. Классификация — по каталогу товаров; "
            "ничего не выдумывается."
        ))
        # Волна 6 (пункты 10/16/19): новые кнопки — реальные имена
        self._help_topics.append((
            "29. «История рейсов из журнала» — все сессии сразу",
            "Кнопка «История рейсов из журнала» (вкладка «Настройки», блок "
            "«Временные модели [ОЦЕНКА]», рядом с «Мои фактические времена из "
            "журнала» и «Фактический заработок этой сессии») обходит ВСЕ файлы "
            "Journal.*.log каталога журнала игры (те же пути, что у соседних "
            "кнопок): сессия = один файл; строки — по товару (дата, система/"
            "станция, объём, выручка, прибыль по AvgPricePaid, CR/ч [ОЦЕНКА] — "
            "модель времени). Обрезанные/старые/битые журналы Frontier — "
            "честные пометки без падения; майнинг-события в отчёт не входят. "
            "Пустой журнал — честное сообщение. Только чтение файлов — без "
            "сети, новое хранилище не растёт."
        ))
        self._help_topics.append((
            "30. «Сравнить сборки» — две сборки бок-о-бок (дельта B − A)",
            "Кнопка «Сравнить сборки» (вкладка «Оснащение (фит)», подвкладка "
            "«1. Состав фита», рядом с «Мой корабль: подтянуть Loadout») "
            "открывает диалог с ДВУМЯ селекторами (пресет+корабль A vs B) и "
            "дельта-таблицей: мощность/баланс, сухая масса, трюм, прыжок "
            "[ОЦЕНКА], каталожная цена, живучесть [ОЦЕНКА] + строка «что "
            "выигрывает B». Ответ на «стоит ли менять корабль под ту же роль» "
            "без выхода в Coriolis. ВНИМАНИЕ: прыжок — оценка от базового FSD "
            "пресета (явный FSD из фита сравнение не поддерживает); цены "
            "каталожные (не станционные); это сравнение показателей, а "
            "не метамодель и не симуляция. Только локальные данные — без сети."
        ))
        self._help_topics.append((
            "31. «Сырой DPS: агрегация» — урон по типам T/K/E без модели брони",
            "Кнопка «Сырой DPS: агрегация» (вкладка «Оснащение (фит)», строка "
            "«Энергия и масса: расчёт» рядом с «Живучесть: оценка») агрегирует DPS "
            "оружия ТЕКУЩЕГО фита по типам урона T/K/E из каталога "
            "(damagedist/fireint/clip/reload) — БЕЗ модели проникновения "
            "брони/резистов противника (полная боевая модель — будущее). "
            "Майнинг-лазеры (группа 'ml') ИСКЛЮЧЕНЫ: их damage относится к "
            "добыче, а не к бою. Оружие без damagedist в каталоге — честное "
            "предупреждение; пустой агрегат — честный текст; выдуманные DPS не "
            "показываются. Числа каталожные: сравнивать можно порядок "
            "величины, не «эффективность» оружия. Только каталог — без сети."
        ))
        # Запрос пользователя 2026-12-28: версия и список изменений.
        # Порядок показа — «новая версия — первой» (обещание в тексте темы
        # ниже); RELEASE_NOTES хранит старые версии ПЕРВЫМИ (конвенция:
        # publish_update_meta берёт [-1]), поэтому показываем reversed().
        _notes_lines = []
        for _ver, _date, _bullets in reversed(RELEASE_NOTES):
            _notes_lines.append("Версия %s от %s:" % (_ver, _date))
            _notes_lines.extend("  • %s" % b for b in _bullets)
            _notes_lines.append("")
        # Блок «Метка сборки» (вердикт 03 §8.6 Е): ОДИН вызов read_build_info()
        # при построении темы; тесты подменяют app.window.read_build_info.
        self._help_topics.append((
            "32. О программе — версия и список изменений",
            "Версия программы: %s. Кнопка «Проверить обновления» внизу "
            "вкладки «Помощь» сверяет её с последней опубликованной "
            "(адрес задаётся в настройках; тема «37. Проверка "
            "обновлений»).\n\n%s"
            "Список изменений (новая версия — первой):\n\n%s\n\n%s"
            % (APP_VERSION, self._build_marker_text(),
               "\n".join(_notes_lines).rstrip(),
               # Раунд 1.6 (хвост этапа 02, night29-01-h3-r2 п.3, OI-8):
               # оговорка ДОСЛОВНО, отдельным абзацем в конце темы; номер
               # темы и карта _HELP_SECTIONS не меняются.
               "Данные корпуса, модулей и брони — игровая статистика, "
               "собранная сообществом из файлов игры и открытых "
               "community-датасетов (EDCD/coriolis-data, EDCommons). "
               "Программа не аффилирована и не одобрена Frontier "
               "Developments; Elite Dangerous — товарный знак Frontier "
               "Developments plc.")
        ))
        # Темы №33/№34 (вердикт 03 §8.8): В КОНЕЦ списка — номера 1-32 и их
        # привязки не меняются (механика (idx + 1)); номера дописаны в кортеж
        # секции «Сессии и разное» ниже.
        self._help_topics.append((
            "33. Перенос настроек и кэша между компьютерами", (
                "Программа работает на двух компьютерах? Перенести настройки, сохранённые поиски "
                "и региональный кэш можно вручную — без сети и без облаков.\n\n"
                "1. На компьютере-источнике: «Настройки» → «Перенос настроек и кэша (резервная копия)» → "
                "«Экспорт настроек и кэша…» — выберите имя архива. В пакет входят настройки, сохранённые "
                "поиски и кэш регионов; сама программа и базовая база данных не нужны — они есть на "
                "каждом компьютере.\n"
                "2. Перенесите файл архива на второй компьютер любым способом (флешка, мессенджер — на "
                "ваш выбор; программа ничего не отправляет сама).\n"
                "3. На втором компьютере: дождитесь, пока закончится любая синхронизация (в это время "
                "импорт недоступен), затем «Настройки» → «Импорт настроек и кэша…» — выберите пакет. "
                "Программа сначала проверит его, создаст резервную копию текущего профиля, покажет "
                "список того, что заменится, и попросит подтверждение. Не импортируйте во время "
                "идущей синхронизации.\n"
                "4. После импорта проверьте «Систему игрока», станцию и корабль: настройки приходят с "
                "другого компьютера и могут описывать другую позицию.\n"
                "5. Автозапуск вместе с Windows на втором компьютере НЕ меняется импортом — он "
                "управляется локально в «Настройках» этого компьютера."
            )))
        self._help_topics.append((
            "34. Активный маршрут", (
                "Активный маршрут — контракт, взятый в работу из таблицы результатов.\n\n"
                "Правый клик по строке в блоке «От текущей точки» (или в таблице «В текущей системе») → "
                "«Взять маршрут в работу». Программа начнёт вести этот маршрут по журналу игры "
                "(Journal.*.log): отмечать фактически совершённые покупки и продажи и считать шаги "
                "маршрута. Чтение журнала — без сети; в расчётах используются только фактические "
                "поля событий журнала. План в тоннах берётся из поля «Трюм с модулями» панели поиска.\n\n"
                "Панель «Активный маршрут» (под строкой позиции игры) показывает текущий шаг, план "
                "покупки/продажи и фактический прогресс. Панель никогда не пишет «сейчас на станции» — "
                "только «последнее событие журнала» с его возрастом; возраст 15 минут и больше честно "
                "помечается как «данные могут быть устарели».\n\n"
                "Когда маршрут выполнен, панель показывает строку: «Маршрут выполнен: выручка X CR − "
                "закупка Y CR = прибыль Z CR. Комиссии рынка в полях события журнала нет — из расчёта "
                "не вычитались; фактическое зачисление в игре может отличаться.»\n\n"
                "Частичная покупка, продажа не на целевую станцию и несопоставленный груз показываются "
                "честно (факт — отдельно от плана). Сброс — только вручную: кнопка «Сбросить маршрут» "
                "(завершает отслеживание маршрута; данные журнала и результаты поиска не удаляются). "
                "Если есть уже взятый маршрут, пункт меню становится «Заменить активный маршрут…» и "
                "спрашивает подтверждение.\n\n"
                "После перезапуска программы маршрут восстанавливается, если журнал подтверждает его; "
                "иначе программа честно предупреждает, что маршрут не подтверждён журналом, и "
                "предлагает начать заново."
            )))
        # Оверлей поверх игры (вердикт 06 §13/§15.3): тема в КОНЕЦ списка —
        # номера 1-34 не сдвинуты. Все названия кнопок/пунктов идентичны
        # реальным строкам UI: чекбоксы «Показывать оверлей поверх игры» /
        # «Пропускать клики мыши сквозь оверлей» (вкладка «Настройки», группа
        # «Оверлей поверх игры»), пункты трея «Показать оверлей» /
        # «Скрыть оверлей» / «Выход», кнопка «×» в полосе заголовка оверлея
        # (тултип «Скрыть оверлей — вернуть можно из трея или «Настроек»»).
        self._help_topics.append((
            "35. Оверлей поверх игры — окно данных поверх игрового окна",
            "Оверлей — небольшое окно программы поверх окон игры: маршрут и план, "
            "фактический прогресс, баланс и топливо, позиция из журнала. "
            "Отдельного окна поиска или сети оверлей не касается.\n\n"
            "КАК ВКЛЮЧИТЬ (при запуске программы оверлей ВСЕГДА выключен — "
            "«чистый старт»: даже если он был включён в прошлый раз, включать "
            "нужно заново):\n"
            "1. Вкладка «Настройки» → группа «Оверлей поверх игры» → галочка "
            "«Показывать оверлей поверх игры».\n"
            "2. Или в меню значка программы в трее — пункт «Показать оверлей».\n\n"
            "КАК ВЫКЛЮЧИТЬ (все способы):\n"
            "1. Пункт «Скрыть оверлей» в меню значка в трее — работает всегда, "
            "не зависит от мыши над оверлеем и от видимости главного окна.\n"
            "2. Кнопка «×» в полосе заголовка оверлея (подсказка кнопки: "
            "«Скрыть оверлей — вернуть можно из трея или «Настроек»») — работает, "
            "когда выключен режим «Пропускать клики мыши сквозь оверлей».\n"
            "3. Снять галочку «Показывать оверлей поверх игры» на вкладке "
            "«Настройки».\n"
            "4. «Выход» в меню трея — программа завершается полностью, "
            "оверлей гаснет вместе с ней. Простое закрытие главного окна "
            "крестиком программу НЕ завершает: по умолчанию она сворачивается "
            "в трей (см. «Сворачивать в трей при закрытии» в «Программе»), "
            "а оверлей останется виден — в этом случае скрывайте оверлей "
            "способами 1–3.\n"
            "Если системный трей недоступен (политика/RDP-сессия), способы 1 и 4 "
            "недоступны — используйте галочку на вкладке «Настройки» или "
            "кнопку «×» на оверлее.\n\n"
            "НАСТРОЙКИ ОВЕРЛЕЯ (вкладка «Настройки», группа «Оверлей поверх игры»):\n"
            "• «Прозрачность оверлея» — 0–25 % (шаг 5 %): прозрачность подложки; "
            "0 % — максимальный контраст текста (рекомендуется).\n"
            "• «Шрифт оверлея» — 80–150 %: 80–99 % уменьшает только отступы, "
            "шрифт не меньше основного окна.\n"
            "• Позиция: перетащите оверлей за полосу заголовка (верхняя полоса "
            "окна); позиция запоминается и сохраняется после скрытия (окно "
            "всегда остаётся на экране).\n"
            "• «Пропускать клики мыши сквозь оверлей» — при включении мышь "
            "проходит сквозь окно: двигать и закрывать оверлей мышью нельзя, "
            "в полосе заголовка появляется подпись «клик сквозь — скрыть: меню "
            "трея»; вернуть управление можно пунктом в меню значка в трее или "
            "снятием галочки здесь.\n"
            "• Галочки «Показывать на оверлее маршрут и план», «Показывать на "
            "оверлее статус игры и позицию», «Показывать на оверлее трюм», "
            "«Показывать на оверлее возраст цен» — какие строки видны (по "
            "умолчанию трюм и возраст цен выключены).\n\n"
            "ДАННЫЕ — ЛОКАЛЬНЫЕ, С ЧЕСТНЫМ ВОЗРАСТОМ: оверлей показывает только "
            "то, что программа уже прочитала локально (журнал игры, Status.json, "
            "Cargo.json, взятый маршрут, рассчитанные результаты поиска) — сети "
            "он не касается. Возраст каждой строки виден сразу: баланс и топливо "
            "— «снимок Status.json <время>»; позиция — «событие <имя> (N назад)», "
            "если событию 15 минут и больше — «данные могут быть устарели»; "
            "план маржи — с датой снимка цен. Обновление — на существующих "
            "тиках программы (примерно раз в 15 секунд), оверлей сам ничего не "
            "запрашивает.\n\n"
            "Почему оверлей может быть не виден поверх игры.\n"
            "Оверлей — обычное окно программы-помощника; Windows отображает его "
            "поверх других окон средствами своего композитора (Desktop Window "
            "Manager). В оконных режимах игры (Windowed — «оконный»; Borderless — "
            "«оконный режим без рамок») Windows композитит все окна, и оверлей "
            "гарантированно видим поверх игрового окна.\n"
            "В полноэкранном монопольном режиме (Fullscreen / exclusive "
            "fullscreen) игра захватывает экран напрямую: поверх неё окно "
            "оверлея может быть скрыто.\n"
            "Штатных средств показать обычное окно поверх такого режима Windows "
            "не даёт, а обходные приёмы (перехват кадра, системные хуки, "
            "внедрение в процесс игры) программой НЕ используются намеренно — "
            "это запрещено правилами игры и чревато конфликтами с античитом и "
            "нестабильностью.\n"
            "Что делать: если игра запущена в полноэкранном монопольном режиме — "
            "переключите её в режим Borderless («оконный режим без рамок») или "
            "Windowed: в Elite Dangerous это Options → Graphics → Display. "
            "Визуально игра останется на весь экран, а оверлей сможет "
            "отображаться поверх неё.\n"
            "Примечание: названия пунктов меню игры приведены на английском "
            "(EN) — русское написание пунктов в интерфейсе игры может "
            "отличаться."
        ))
        # Тема №36 (вердикт 07-engineering-consensus §4.5) — в КОНЕЦ списка;
        # заголовок и 7 тезисов дословно из вердикта.
        self._help_topics.append((
            "36. «Инженерия (справка)» — что показывает подвкладка и почему "
            "итоги фита не меняются",
            "1. Где: вкладка «Оснащение (фит)» → подвкладка «4. Инженерия "
            "(справка)».\n"
            "2. Что в таблице: инженерные модификации по типам модулей — "
            "эффект (EN как в источнике), суть (RU-пояснение проекта, не "
            "официальный перевод), сырые значения по ступеням Improvement "
            "(G1–G5).\n"
            "3. Это СПРАВОЧНИК: инженерные модификации НЕ применяются в "
            "расчётах фита — масса, трюм, цена, прыжок, энергобаланс и "
            "живучесть остаются базовыми и сопоставимы с прошлыми снимками "
            "программы.\n"
            "4. Существующие оговорки дополняются, а не заменяются: "
            "«Инженерия и питание/тепло в бою не моделируются» (заметка "
            "пересборки фита) и допущения расчёта энергоблока остаются в "
            "силе; дальность прыжка тоже считается без инженерных "
            "множителей.\n"
            "5. Данные: источник и дата снимка — строкой сверху таблицы; "
            "справочник односторонний (независимый второй источник не "
            "подтверждён), значения — [ОЦЕНКА], сверяйтесь с игрой перед "
            "покупкой модов.\n"
            "6. Галочка «Показывать «с инженерией» в таблице [ОЦЕНКА]» "
            "добавляет к справочной таблице лишь дополнительную колонку "
            "значений и ничего в расчётах фита не меняет.\n"
            "7. Если файл данных отсутствует — подвкладка честно об этом "
            "сообщает, экраны фита работают как прежде.\n"
            "8. Расчёт «до/после»: на подвкладке «5. Инженерия-расчёт "
            "[ОЦЕНКА]» — ОТДЕЛЬНАЯ оценка для ОДНОЙ выбранной модификации "
            "(значения — диапазоны, quality-ролл случаен); итоги фита на "
            "соседних подвкладках не меняются."
        ))
        # Тема №37 (фича F1, пакет фич 2026-12-29) — в КОНЕЦ списка.
        self._help_topics.append((
            "37. Проверка обновлений",
            "КНОПКА «ПРОВЕРИТЬ ОБНОВЛЕНИЯ» (внизу вкладки «Помощь»)\n\n"
            "Сверяет версию программы (показана в теме «32. О программе») с "
            "версией, опубликованной разработчиком, и показывает результат в "
            "окне: есть ли новая версия, её дату и ссылку на релиз.\n\n"
            "АДРЕС ПРОВЕРКИ:\n"
            "   • По умолчанию адрес НЕ задан — кнопка тогда честно пишет, "
            "что проверка не настроена, и как её настроить.\n"
            "   • Чтобы включить: откройте файл settings.json в папке "
            "%LOCALAPPDATA%\\EDTraderAssistant и заполните поле "
            "\"update_check_url\" публичной ссылкой на JSON-файл с метой "
            "релиза (version, url, published_at). Такую мету и команду "
            "публикации печатает скрипт tools/publish/publish_update_meta.py "
            "(в собранной программе он не нужен — только при выпуске "
            "релиза).\n\n"
            "ЧЕСНОСТЬ ПРОВЕРКИ:\n"
            "   • Проверка — единственное сетевое действие по кнопке; все "
            "остальные функции программы работают с локальными данными.\n"
            "   • Если сети нет, адрес истёк или формат файла изменился — "
            "программа не падает, а пишет причину неудачи и работает дальше "
            "как обычно.\n"
            "   • Установка новой версии — вручную: старую программу можно "
            "закрыть (полный выход — «Выход» в меню трея) и запустить "
            "новый установщик по ссылке из результата проверки."
        ))
        # Темы №38/№39 (фичи F8/F9, пакет фич 2026-12-29) — в КОНЕЦ списка.
        self._help_topics.append((
            "38. Фильтр контрактов: категория товара и посадка",
            "ФИЛЬТРЫ ПАНЕЛИ «ВАШ КОРАБЛЬ И ОБЩИЕ ФИЛЬТРЫ» (вкладка "
            "«Поиск контрактов», действуют в обоих режимах поиска)\n\n"
            "• «Категория товара» — сужает выдачу по категории товара "
            "(например, Металлы, Потребительские товары). Список строится "
            "из каталога товаров программы, «Любая» — без фильтра. "
            "Важно: при активном фильтре товары с НЕИЗВЕСТНОЙ категорией "
            "(пустая категория в данных рынка) в выдачу не попадают — это "
            "правило расчёта, а не потеря данных.\n\n"
            "• «Только станции, где садится мой корабль» (по умолчанию "
            "ВЫКЛ) — в обычном поиске оставляет только станции, куда ваш "
            "корабль садится по классу посадочной площадки (S/M/L); "
            "станции без данных о посадке исключаются. Без галочки "
            "действует прежняя мягкая логика «любая пала»: станции с "
            "неизвестной посадкой допускаются с предупреждением.\n\n"
            "ЧЕСТНО О ДАННЫХ: «контракты» программы — это торговые маршруты "
            "«купить товар → продать товар», а не игровые задания. Заданий "
            "типа bounty/passenger/exploration в данных программы нет — "
            "фильтровать их нечем; разрешения (permits) и репутация тоже не "
            "проверяются.\n\n"
            "Пригодность под корабль учитывается расчётом и без фильтров: "
            "объём сделки ограничивается вашим трюмом и капиталом; класс "
            "палы корабля движок проверяет в обоих режимах поиска. "
            "Различие режимов честно: в режиме «От текущей точки» галочка "
            "ни на что не влияет — палы корабля проверяются движком "
            "всегда, а станции, для которых в региональном кэше нет "
            "данных о посадке, допускаются с предупреждением (кэш не "
            "всегда содержит палы станции). В обычном поиске галочка "
            "переключает станции с неизвестной посадкой из «допущены с "
            "предупреждением» в «исключены»."
        ))
        self._help_topics.append((
            "39. История цен — мини-график в деталях контракта",
            "МИНИ-ГРАФИК ЦЕН ТОВАРА (фича 2026-12-29)\n\n"
            "Где: двойной клик по строке результата (или Enter) открывает "
            "«Детали контракта»; под подробным расчётом — блок «История цен "
            "товара» с переключателем станции покупки/продажи.\n\n"
            "Что показывает: две линии — цена закупки и цена сбыта товара "
            "на выбранной станции по снимкам данных, которые программа "
            "СОХРАНЯЛА при синхронизациях региона (локальный склад "
            "market_store.db, таблица price_history). Наведение мышью на "
            "точку показывает дату и обе цены.\n\n"
            "ЧЕСТНО О НАКОПЛЕНИИ: история начинается с момента установки "
            "этой версии программы и накапливается с каждой синхронизацией "
            "региона. Глубина хранения — 14 последних снимков по каждой "
            "паре система — станция — товар и не старше 30 дней (снимки "
            "старше отсекаются при синхронизациях). "
            "Пока снимков меньше двух, блок честно пишет: «Истории цен "
            "пока нет — она накапливается с следующих синхронизаций "
            "региона. График появится после второго снимка цен этой "
            "станции» — это НЕ ошибка.\n\n"
            "ДОПОЛНИТЕЛЬНЫЙ ИСТОЧНИК («Цены из EDDN»): в меню трея "
            "«Синхронизировать…» есть чекбокс «Цены из EDDN (commodity-"
            "архив)» — он точечно догружает в ту же историю свежие "
            "сообщения EDDN из community-архива (edgalaxydata.space) для "
            "станций синхронизированного региона. Покрытие архива "
            "неравномерное: для тихих станций свежих сообщений может не "
            "быть — это не ошибка; основная синка региона EDDN не заменяет. "
            "Есть также настройка «Догружать цены EDDN по расписанию» на "
            "вкладке «Настройки» (по умолчанию выключена): после каждой "
            "успешной синки региона — по расписанию авто-синхронизации или "
            "после ручной — свежие сообщения EDDN догружаются автоматически "
            "(до 25 станций за прогон)."
            "\n\n"
            "График — только просмотр цен из уже сохранённых данных; "
            "сеть для него не вызывается."
        ))
        self.help_list.currentRowChanged.connect(self._show_help_row)
        self.help_tab = page
        _ti = self.tabs.addTab(page, "Помощь")
        # N-10 (вердикт 08 §7.2): тултип вкладки дословно.
        self.tabs.setTabToolTip(_ti, "Справочник по программе: темы по всем "
                                     "вкладкам и функциям.")
        self._filter_help_topics("")

    # Этап 08 (U4-5, консенсус §6, арбитраж 10): карта «тема (№) → секция»
    # для оглавления «Помощи» — черновик по схеме UX4-r2 §6; 7 секций по
    # вкладкам. Непривязанные темы (безопасность карты) — в «Сессии и разное».
    _HELP_SECTIONS = (
        ("Старт", (1, 2, 13)),
        # Темы №38/№39 (фичи F8/F9, пакет 2026-12-29) — дописаны в конец.
        ("Поиск контрактов", (3, 4, 5, 6, 7, 12, 27, 38, 39)),
        ("Синхронизация и данные", (10, 11, 17, 21)),
        ("Маршруты и цепочки", (8, 20)),
        ("Добыча", (9, 19)),
        # Тема №36 «Инженерия (справка)» (вердикт 07 §4.5) — в кортеж
        # «Оснащение и закупка» (дословно из вердикта).
        ("Оснащение и закупка", (15, 16, 18, 22, 23, 24, 25, 26, 30, 31, 36)),
        # Темы №33/№34 дописаны в конец (вердикт 03 §8.8) — номера 1-32 не
        # сдвинуты; тема №32 «О программе» остаётся в прежней секции.
        # Тема №35 «Оверлей поверх игры» (вердикт 06 §15.3) — в конец списка.
        # Тема №37 «Проверка обновлений» (фича F1, пакет 2026-12-29) — рядом
        # с темой №32 «О программе» в этой же секции.
        ("Сессии и разное", (14, 28, 29, 32, 33, 34, 35, 37)),
    )

    def _filter_help_topics(self, query: str):
        q = (query or "").strip().lower()
        self.help_list.blockSignals(True)
        self.help_list.clear()
        first_idx = None
        mapped = {n for _t, nums in self._HELP_SECTIONS for n in nums}

        def _matches(title: str, text: str) -> bool:
            return not q or q in title.lower() or q in text.lower()

        for sec_title, sec_nums in self._HELP_SECTIONS:
            # Пустые секции при фильтрации скрываются (консенсус §6)
            rows = [(idx, title, text)
                    for idx, (title, text) in enumerate(self._help_topics)
                    if (idx + 1) in sec_nums and _matches(title, text)]
            if not rows:
                continue
            sec_item = QListWidgetItem(sec_title)
            # Невыбираемый заголовок секции (Qt.NoItemFlags) — _show_help_row
            # и поиск по UserRole его игнорируют
            sec_item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.help_list.addItem(sec_item)
            for idx, title, _text in rows:
                item = QListWidgetItem(title)
                item.setData(Qt.ItemDataRole.UserRole, idx)
                self.help_list.addItem(item)
                if first_idx is None:
                    first_idx = self.help_list.count() - 1
        # Темы вне карты _HELP_SECTIONS (страховка) — в секцию «Сессии и разное»
        loose = [(idx, title, text)
                 for idx, (title, text) in enumerate(self._help_topics)
                 if (idx + 1) not in mapped and _matches(title, text)]
        if loose:
            sec_item = QListWidgetItem("Сессии и разное")
            sec_item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.help_list.addItem(sec_item)
            for idx, title, _text in loose:
                item = QListWidgetItem(title)
                item.setData(Qt.ItemDataRole.UserRole, idx)
                self.help_list.addItem(item)
                if first_idx is None:
                    first_idx = self.help_list.count() - 1
        self.help_list.blockSignals(False)
        if first_idx is not None:
            self.help_list.setCurrentRow(first_idx)
            self._show_help_row(first_idx)
        else:
            self.help_browser.setPlainText("По запросу «%s» ничего не найдено. Попробуйте другое слово или очистите поле поиска." % (query or ""))

    def _show_help_row(self, row: int):
        if row < 0 or row >= self.help_list.count():
            return
        item = self.help_list.item(row)
        t_idx = item.data(Qt.ItemDataRole.UserRole) if item is not None else -1
        if isinstance(t_idx, int) and 0 <= t_idx < len(self._help_topics):
            self.help_browser.setPlainText(self._help_topics[t_idx][1])

    # ------------------------- фича F1: самопроверка обновлений («Помощь»)

    def _update_check_status_label(self):
        """Строка состояния адреса проверок под справкой (фича F1)."""
        lbl = getattr(self, "update_check_status", None)
        if lbl is None:
            return
        url = (getattr(self._settings, "update_check_url", "") or "").strip()
        if url:
            lbl.setText("Адрес проверок обновлений задан: %s" % url)
        else:
            # UX-29 N4 (UX-1 §1): без внутренних имён полей/файлов в
            # пользовательской строке — инструкция вынесена в тему 37.
            lbl.setText("Адрес проверок обновлений не задан — кнопка честно "
                        "об этом скажет; как задать — в теме «37. Проверка "
                        "обновлений».")

    @Slot()
    def _on_update_check_clicked(self):
        url = (getattr(self._settings, "update_check_url", "") or "").strip()
        if not url:
            QMessageBox.information(
                self, "Проверка обновлений",
                update_check.NOT_CONFIGURED_MESSAGE % APP_VERSION)
            return
        if getattr(self, "_update_check_running", False):
            return
        self._update_check_running = True
        self.update_check_btn.setEnabled(False)
        # UX-29 N4 (UX-2 Р-1.2/С1): до ~20 с проверки единственный признак
        # была погасшая кнопка — добавляем видимый индикатор в текст кнопки.
        self._update_check_btn_saved_text = self.update_check_btn.text()
        self.update_check_btn.setText("Идёт проверка…")
        worker = UpdateCheckWorker(url, APP_VERSION)
        self._active_workers.append(worker)
        worker.finished.connect(
            lambda res: self._on_update_check_done(res, worker))
        worker.finished.connect(lambda *a: self._active_workers.remove(worker))
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().start(worker)

    @Slot(object)
    def _on_update_check_done(self, res, worker):
        self._update_check_running = False
        btn = getattr(self, "update_check_btn", None)
        if btn is not None:
            btn.setEnabled(True)
            saved = getattr(self, "_update_check_btn_saved_text", "")
            if saved:
                btn.setText(saved)
        self._update_check_status_label()
        if getattr(res, "status", "") == update_check.STATUS_ERROR:
            QMessageBox.warning(self, "Проверка обновлений",
                                getattr(res, "message", "Неизвестная ошибка"))
        else:
            QMessageBox.information(self, "Проверка обновлений",
                                    getattr(res, "message", ""))

    def _tune_tables_compact(self):
        """Однострочные ячейки и заголовки без переноса (длинный текст — многоточие
        и тултип, вместо раздувания высоты строк до 3–4 линий и сжатия таблицы до
        нескольких видимых строк на вкладке поиска)."""
        for name in self._LAYOUT_TABLES:
            tbl = getattr(self, name, None)
            if tbl is None:
                continue
            tbl.setWordWrap(False)
            tbl.setTextElideMode(Qt.TextElideMode.ElideRight)
            tbl.verticalHeader().setDefaultSectionSize(26)

    def _ensure_button_tooltips(self):
        """Контроль UX: ни одна кнопка окна не остаётся без подсказки при наведении."""
        by_label = {
            "Применить": "Открыть диалог параметров выбранного шаблона маршрута.",
            "Сохранить шаблон": "Сохранить параметры последнего построенного маршрута как шаблон (только параметры, не цены).",
            "Закрыть": "Закрыть текущее окно или диалог.",
            "Отмена": "Закрыть диалог без применения изменений.",
        }
        for btn in self.findChildren(QPushButton):
            if not (btn.toolTip() or "").strip():
                label = btn.text().strip()
                btn.setToolTip(by_label.get(
                    label, "Выполнить действие «%s». Подробнее — на вкладке «Помощь»." % label))

    def _normalize_static_tooltips(self):
        """Этап 08 (UXP-7, контур 1, вердикт 08 §3.2): нормализация тултипов
        всех дочерних виджетов по стандарту §2 (длинные токены/строки — без
        потери символов; короткие подсказки остаются текстуально идентичными).
        Динамическое наполнение таблиц — контур 2 (set_item_tooltip в местах
        наполнения)."""
        for w in self.findChildren(QWidget):
            tip = w.toolTip()
            if tip:
                set_widget_tooltip(w, tip)

    # ------------------------------------ layout, автопересчёт, факты игры

    _LAYOUT_TABLES = ("results_table", "region_table", "chain_table",
                      "sync_table", "mining_table", "eq_table", "ft_table",
                      "ft_plan_table", "ft_guide_table")

    def _collect_layout_to_settings(self):
        s = self._settings
        tmap = {}
        for name in self._LAYOUT_TABLES:
            tbl = getattr(self, name, None)
            if tbl is not None:
                tmap[name] = {str(c): int(tbl.columnWidth(c))
                              for c in range(tbl.columnCount())}
        s.table_widths = tmap
        s.window_width = int(self.width())
        s.window_height = int(self.height())

    def _restore_layout_from_settings(self):
        s = self._settings
        if int(getattr(s, "layout_version", 0) or 0) < 2:
            # Разовая миграция: в settings.json остался авто-слепок СТАРЫХ дефолтных
            # ширин (Маршрут 100 px, Детали синка 100 px) — не перекрываем им новые
            # выверенные ширины. При закрытии окна layout_version=2 и новые ширины
            # сохранятся, и дальнейшие ручные правки пользователя восстанавливаются.
            s.layout_version = 2
            return
        tmap = s.table_widths if isinstance(s.table_widths, dict) else {}
        if int(getattr(s, "layout_version", 0) or 0) < 3:
            # Разовая миграция (F-TR-1, волна 1 06B): в region_table добавлена
            # колонка покупки — сохранённые ширины привязаны к СТАРЫМ индексам
            # и больше не соответствуют колонкам. Сбрасываем ТОЛЬКО
            # region_table на дефолтные ширины; остальные таблицы — как
            # сохранены.
            tmap = dict(tmap)
            tmap.pop("region_table", None)
            s.layout_version = 3
        if int(getattr(s, "layout_version", 0) or 0) < 4:
            # Разовая миграция (этап 08, U1-1/U1-3/T10, консенсус §3): дефолтные
            # ширины изменены — mining «Система» 100→140, eq «Система»
            # 125→150, ft «Позиция шаблона» 230→270, chain «Шаг» 60→80,
            # region кол. 9 64→84. Сохранённые ширины этих таблиц сбрасываются
            # на новые дефолты; ручные правки ОСТАЛЬНЫХ таблиц сохраняются.
            tmap = dict(tmap)
            for _tn in ("mining_table", "eq_table", "ft_table", "chain_table",
                        "region_table"):
                tmap.pop(_tn, None)
            s.layout_version = 4
        for name, cmap in tmap.items():
            tbl = getattr(self, name, None)
            if tbl is None or not isinstance(cmap, dict):
                continue
            for ck, w in cmap.items():
                try:
                    col, width = int(ck), int(w)
                except (TypeError, ValueError):
                    continue
                if 0 <= col < tbl.columnCount() and width >= 48:
                    tbl.setColumnWidth(col, width)
        if s.window_width and s.window_height:
            if 640 <= int(s.window_width) <= 10000 and 400 <= int(s.window_height) <= 10000:
                self.resize(int(s.window_width), int(s.window_height))

    def _save_layout_silent(self):
        try:
            self._collect_layout_to_settings()
            save_settings(self._settings)
        except Exception as exc:  # noqa: BLE001
            log.warning("Не удалось сохранить размеры таблиц/окна: %s", exc)

    @Slot()
    def _stop_timers_on_quit(self):
        """§1.7 (aboutToQuit): СНАЧАЛА terminate активных sync-подпроцессов
        (контракт FIX-2a: SyncService.terminate_active() — без аргументов,
        идемпотентный, не бросает; Popen-трекинг ВСЕХ sync-воркеров —
        реализация в app/sync_service.py; на Windows taskkill /T /F как
        fallback), ПОСЛЕ — остановить таймеры окна, чтобы отложенные
        колбэки не стартовали после закрытия."""
        # R1-P2-2 (ревью 05): сначала помечаем сервис «выходом приложения» —
        # отложенные колбэки sync-воркеров не должны ничего перезапускать
        # во время terminate. getattr+try/except: функция может отсутствовать.
        try:
            markq = getattr(sync_service, "mark_app_quitting", None)
            if callable(markq):
                markq()
        except Exception:  # noqa: BLE001 — контракт: не бросает; страховка
            log.exception("mark_app_quitting: непредвиденная ошибка при "
                          "закрытии окна")
        try:
            terminate = getattr(sync_service, "terminate_active", None)
            if callable(terminate):
                terminate()
        except Exception:  # noqa: BLE001 — контракт: не бросает; страховка
            log.exception("terminate_active: непредвиденная ошибка при "
                          "закрытии окна")
        # Финальный flush состояния активного маршрута при выходе
        # (вердикт 03 §4.8: триггер (4) — aboutToQuit).
        try:
            tr = getattr(self, "_route_tracker", None)
            if tr is not None and tr.dirty:
                self._persist_route_state()
                tr.clear_dirty()
        except Exception:  # noqa: BLE001 — выход не должен падать
            log.exception("Трекер маршрута: финальный flush не удался")
        for timer_name in ("_journal_timer", "_recalc_timer", "_bg_timer",
                           "_coverage_debounce", "_activity_timer"):
            timer = getattr(self, timer_name, None)
            if timer is not None:
                try:
                    timer.stop()
                except RuntimeError as exc:
                    # Вердикт 05 §6.1 место 4: безопасное закрытие — log.debug.
                    log.debug("Таймер %s не остановлен при закрытии: %s",
                              timer_name, exc)
        # Оверлей (вердикт 06 §4.1/§15.3): при выходе останавливаются ТОЛЬКО
        # таймеры перерисовки — оверлей НЕ close'ится и НЕ скрывается (процесс
        # уничтожит окна сам). OverlayWindow сам подписан на aboutToQuit —
        # stop идемпотентен, дубль безопасен.
        overlay = getattr(self, "_overlay", None)
        if overlay is not None:
            try:
                overlay._stop_timers()
            except RuntimeError:
                pass

    def _schedule_recalc_if_ready(self, *_args):
        if getattr(self, "_loading_filters", False) or getattr(self, "_loading_cargo", False):
            return
        if hasattr(self, "_recalc_timer"):
            self._recalc_timer.start()  # перезапускает 700 мс дебаунс

    def _auto_rerun_filtered(self):
        """Тихий пересчёт по УЖЕ загруженным данным (без сети и без диалогов)
        после ручной правки трюма/капитала/лимита прыжков/параметров добычи."""
        if self._search_running or self._region_running or self._mining_running:
            # занято — повторим ещё раз через дебаунс
            self._recalc_timer.start()
            return
        cur_tab = self.tabs.currentWidget()
        if cur_tab is getattr(self, "chains_tab", None):
            # §1.8 п.3 (арбитраж E): автопересчёт цепочек при смене
            # трюма/капитала — повторный build_chains БЕЗ сети
            self._recalc_chains_from_form()
            return
        if cur_tab is getattr(self, "mining_tab", None):
            if not self._mining_last_sites or self.mining_table.rowCount() == 0:
                return
            cfg = self._mining_config_from_ui()
            self._mining_last_cfg = cfg
            offers, _stats = evaluate_sites(
                self._mining_last_sites, cfg,
                self._mining_symbol_lookup, self._mining_market_lookup)
            self._mining_offers = offers
            self._sort_mining_offers()
            self._populate_mining_results()
            self.mining_status_label.setText(
                self.mining_status_label.text().split(" (пересчитано")[0]
                + " (пересчитано по новым параметрам без сети — прежние сканы колец)")
            return
        if cur_tab is not self.search_tab:
            return
        page = self.states.currentWidget()
        if page is self._results_page and self._offers:
            if str(getattr(self._offers[0], "source", "") or "").startswith("cargo_sell"):
                self.run_cargo_sell()
            else:
                self.run_search()
        elif page is self._region_results_page and self._quick_last \
                and self._quick_last.get("loops_items") \
                and self._economy_mode() == "hybrid":
            # §1.8/инвариант 5: hybrid — пересчёт loops-кандидатов по новым
            # трюму/капиталу ЛОКАЛЬНО (данные уже в _quick_last, сети нет)
            self._rerun_quick_normalized()
        elif page is self._region_results_page and self._region_offers:
            cache = (self._last_region or {}).get("cache")
            anchor = (self._last_region or {}).get("anchor")
            if not cache or not anchor:
                # F-TR-2 (06B волна 1, N4-6): метку возраста НЕ заменяем —
                # дописываем (§1.7: честный возраст остаётся на экране)
                self._append_region_note(
                    "Фильтры не пересчитаны: кэш региона недоступнён; возраст "
                    "данных — в колонке «Возраст данных».")
                return
            # F-TR-2 (06B волна 1, N4-6): устаревший кэш — пересчёт возможен
            # (строки на экране и были посчитаны по этому же кэшу); метка
            # честная («по устаревшему кэшу») и ДОПИСЫВАЕТСЯ к метке возраста
            # из поиска, а не заменяет её
            stale_cache = not _region_cache_fresh(cache)
            # Берём ТЕКУЩИЙ охват из комбобокса, а не режим прошлого запуска:
            # иначе при смене охвата автопересчёт возвращал чужие строки.
            amode = self.area_mode_combo.currentData() or "anchor"
            if not self._recalc_region_view(amode=amode):
                return
            if stale_cache:
                # F-TR-2 (06B волна 1): возраст ДОПИСЫВАЕТСЯ, не заменяется
                self._append_region_note(
                    "Фильтры пересчитаны по устаревшему кэшу региона; возраст "
                    "данных — в колонке «Возраст данных».")
            log.info("Офлайн-пересчёт региона после правки фильтров: %d строк "
                     "(охват: %s, устаревший кэш: %s)",
                     len(self._region_offers), amode, stale_cache)

    def _recalc_chains_from_form(self):
        """§1.8 п.3 (арбитраж E): автопересчёт цепочек при смене
        трюма/капитала на вкладке «Сложные маршруты» — повторный
        build_chains с НОВЫМ cfg (рёбра от трюма не зависят: трюм в рёбрах
        только верхний предел вместимости). Сети нет; метка честная."""
        if self._chain_running:
            # занято — повторим ещё раз через дебаунс (образец :6910–6913)
            self._recalc_timer.start()
            return
        if not self._chains or not self._last_chain_params:
            return
        params = dict(self._last_chain_params)
        cargo = int(self.search_cargo_spin.value())
        if cargo > 0:
            params["cargo_max_t"] = cargo
        capital = int(self.capital_edit.text() or 0)
        if capital > 0:
            params["capital_cr"] = capital
        self._chain_recalc = True
        self._start_chain_build(params)

    def _rerun_quick_normalized(self):
        """Hybrid: пересчёт loops по новым параметрам формы БЕЗ сети
        (инвариант 5 / §1.8 п.3): данные уже в _quick_last."""
        cfg = self._v2_cfg_from_form(float(self.region_radius_spin.value()))
        if cfg is None:
            return
        last = self._quick_last or {}
        out = quick_check.normalize_loops(
            last.get("loops_items") or [], cfg,
            prohibited_map=last.get("prohibited_map"),
            anchor_coords=last.get("anchor_coords"),
            max_hops=cfg.max_hops)
        rows = [_RegionRow(o, bp, sp) for o, bp, sp in out["rows"]]
        if not rows:
            return  # пусто — прежняя выдача остаётся на экране
        self._region_offers = rows
        self._region_sort_col = None
        self._region_sort_order = Qt.DescendingOrder
        self._populate_region_results(rows)
        self.region_note_label.setText(
            self._quick_loops_note(out)
            + "\n(пересчитано по новым параметрам без сети)")
        self.region_note_label.setVisible(True)
        log.info("Офлайн-пересчёт быстрых петель после правки фильтров: %d строк",
                 len(rows))

    def _v2_cfg_from_form(self, radius: float):
        ship = self.ship_combo.currentData()
        if ship is None:
            return None
        age_h = float(self.age_edit.value()) if self.age_check.isChecked() else None
        amode = self.area_mode_combo.currentData() or "anchor"
        horizon = radius
        try:
            cfg = replace(to_trade_config(replace(
                self._settings, ship_name=ship.name,
                capital_cr=int(self.capital_edit.text() or 0),
                max_price_age_h=age_h, min_profit_cr=self.min_profit_edit.value(),
                min_margin_pct=self.min_margin_edit.value(),
                horizon_radius_ly=horizon,
                max_hops=(int(self.region_max_hops_spin.value())
                          if self.region_max_hops_spin.value() > 0 else None),
            ), ship), strict_demand=self.strict_demand_chk.isChecked(),
                strict_stock=self.strict_stock_chk.isChecked(),
                cargo_max_t=int(self.search_cargo_spin.value()))
            # Фича F8: фильтр категории товара (v2 — то же поле
            # TradeConfig.categories; движок фильтрует сам)
            cat_sel = (self.search_category_combo.currentData()
                       if hasattr(self, "search_category_combo") else None)
            if cat_sel:
                cfg = replace(cfg, categories=frozenset([str(cat_sel)]))
            # Контракт точки закупки (вердикт 03 §8.2 Г): побочный эффект
            # to_trade_config (home_station_id=player_station_id) СНЯТ единым
            # сбросом для ВСЕХ call-site'ов этой функции при режиме "any"
            # (offline/hybrid/region/пересчёт). При "my_station" cfg сохраняет
            # идентитет станции игрока — воркеры применяют свой replace после
            # резолва самодостаточно, сужение не ломается.
            if self._buy_point_mode_value() != "my_station":
                cfg = replace(cfg, home_station_id=None)
            return cfg
        except Exception as exc:  # noqa: BLE001
            log.warning("Пересчёт cfg региона не удался: %s", exc)
            return None

    def _status_footer_text(self, sell_station_name: str) -> str:
        st = getattr(self, "_status_extras", None)
        if st is None:
            st = game_session.read_player_status_extras()
            self._status_extras = st
        lines = ["Состояние игрока и ограничения данных (проверка честности):"]
        if st and st.get("fuel_main_t") is not None:
            fr = st.get("fuel_reserve_t")
            lines.append(
                "  топливо по Status.json (на %s): основной бак %g т%s — расход "
                "топлива в CR расчёта НЕ вычтен, на длинных перелётах учитывайте "
                "дозаправку сами" % (
                    st.get("timestamp") or "—", st["fuel_main_t"],
                    (", резерв %g т" % fr) if fr is not None else ""))
        else:
            lines.append("  топливо по Status.json: данных нет (файл не найден)")
        legal = (st or {}).get("legal_state")
        if legal:
            warn = (" Внимание: статус НЕ Clean — проверьте доступ к станциям/сбыту "
                    "и риски штрафов." if str(legal).lower() != "clean" else "")
            lines.append("  юридический статус в игре (LegalState, на %s): %s%s" % (
                st.get("timestamp") or "—", legal, warn))
        bm = getattr(self, "_bm_stations", None)
        if bm is None:
            try:
                bm = game_session.read_blackmarket_stations()
            except Exception:  # noqa: BLE001
                bm = {}
            self._bm_stations = bm
        rec = (bm or {}).get(str(sell_station_name or "").strip().lower())
        if rec:
            lines.append("  чёрный рынок на станции сбыта: ЗАФИКСИРОВАН вашим журналом "
                         "игры (услуга 'blackmarket' в Docked, посадка %s)" % (rec.get("last_docked") or "—"))
        else:
            lines.append("  чёрный рынок на станции сбыта: в вашем журнале посадок не "
                         "зафиксирован (это НЕ доказывает отсутствие чёрного рынка)")
        # Permit-ветвь B (вердикт 03 §7.2 правка 3): без внутренних кодов.
        lines.append("  разрешения на вход в системы (permits): в данных программы их нет — "
                     "нужен ли для маршрута permit, программа НЕ проверяет; у вас "
                     "разрешение уже могло быть получено. Проверяйте доступ в карте "
                     "галактики игры; community-справочник: "
                     "https://inara.cz/elite/logbook/78774/ (данные сообщества, "
                     "могут устаревать).")
        return "\n".join(lines)

    def _refresh_game_fuel_label(self):
        lbl = getattr(self, "game_fuel_label", None)
        if lbl is None:
            return
        st = game_session.read_player_status_extras()
        self._status_extras = st
        if not st:
            lbl.setText("Status.json игры не прочитан — топливо/баланс/цель навигатора недоступны.")
            return
        parts = []
        if st.get("balance_cr") is not None:
            parts.append("баланс в игре %s CR" % "{:,}".format(st["balance_cr"]).replace(",", " "))
        if st.get("fuel_main_t") is not None:
            ftxt = "топливо %g т" % st["fuel_main_t"]
            if st.get("fuel_reserve_t") is not None:
                ftxt += " (+ резерв %g т)" % st["fuel_reserve_t"]
            parts.append(ftxt)
        if st.get("dest_name"):
            dn = st["dest_name"]
            if dn.startswith("$"):
                parts.append("цель навигатора — особая точка в космосе (код %s, не станция)" % dn)
            else:
                parts.append("цель навигатора: «%s»" % dn)
        lbl.setText("Из Status.json (снимок %s): %s." % (
            st.get("timestamp") or "—", "; ".join(parts) if parts else "ключи не найдены"))

    def _anchor_from_nav_dest(self):
        st = game_session.read_player_status_extras()
        self._status_extras = st
        self._refresh_game_fuel_label()
        did64 = (st or {}).get("dest_system_id64")
        dname = (st or {}).get("dest_name") or "—"
        if not did64:
            self.game_pos_label.setText(
                "Цель навигатора не найдена в Status.json (Destination.System пуст) — "
                "в игре сейчас нет проложенного маршрута или Status.json устарел.")
            return
        sys_name = None
        if self._data is not None:
            try:
                for s in self._data.get_systems():
                    if s.id64 == did64:
                        sys_name = s.name
                        break
            except DataLayerError as exc:
                # Вердикт 05 §6.1 место 5: ошибка чтения данных — лог с
                # контекстом (фолбэк на кэш НЕ меняем).
                log.warning("Цель навигатора (id64=%s, «%s»): имя системы не "
                            "прочитано из ed.db — фолбэк на кэш: %s",
                            did64, dname, exc)
        if not sys_name:
            sys_name = cache_db.find_system_name_by_id64(
                sync_service.local_cache_db_path(), did64)
        if sys_name:
            self._loading_filters = True
            try:
                self.region_anchor_combo.setCurrentText(sys_name)
            finally:
                self._loading_filters = False
            self._update_region_cache_label()
            dest_desc = ("особая точка (код %s, не станция)" % dname
                         if str(dname).startswith("$") else "«%s»" % dname)
            self.game_pos_label.setText(
                "Якорь поставлен по цели вашего навигатора: система «%s» (в игре цель — %s, "
                "Status.json на %s). Нажмите «Лучшие контракты отсюда» для поиска." % (
                    sys_name, dest_desc, st.get("timestamp") or "—"))
        else:
            self.game_pos_label.setText(
                "В навигаторе цель «%s» (id системы %s), но эта система пока не "
                "синхронизирована локально (ни в БД, ни в кэшах) — имя системы без "
                "догрузки неизвестно. Синхронизируйте регион/систему или введите "
                "название системы вручную." % (dname, did64))

    def _sell_core(self, items, origin_pref: str | None = None):
        """Обобщённая machinery сбыта (пункт 14, волна 4 — общая для
        «Продать груз из трюма» и «Куда продать товар», НЕ дублирование).

        items = [{"token", "name", "count_t"}]; точка отсчёта: позиция
        журнала -> origin_pref (якорь поиска) -> комбо системы -> настройки;
        охват — радиус/прыжки панели «От текущей точки». Возврат
        (offers, dmap, origin_sys_name, scope_txt) или None (честное
        сообщение уже показано)."""
        if self._data is None:
            QMessageBox.information(self, "Сбыт товара",
                                    "Локальная база данных недоступна — выполните синхронизацию.")
            return None
        loc = journal_tracker.read_current_location()
        origin_sys_name = ((loc or {}).get("system")
                           or (origin_pref or "").strip()
                           or self.system_combo.currentText().strip()
                           or self._settings.player_system or "").strip()
        if not origin_sys_name:
            QMessageBox.information(
                self, "Сбыт товара",
                "Точка отсчёта не определена: позиция журнала не прочитана, "
                "якорь пуст — укажите систему-якорь «От текущей точки».")
            return None
        origin_id64 = self.system_combo.currentData()
        origin_coords = None
        try:
            for s in self._data.get_systems():
                if str(s.name).strip().lower() == origin_sys_name.lower():
                    origin_id64 = s.id64
                    if s.x is not None and s.y is not None and s.z is not None:
                        origin_coords = (float(s.x), float(s.y), float(s.z))
                    break
        except DataLayerError as exc:
            # Вердикт 05 §6.1 место 6: ошибка чтения данных — лог с контекстом
            # (расчёт продолжается без coords, поведение НЕ меняем).
            log.warning("Сбыт: система отсчёта «%s» не прочитана из ed.db "
                        "(DataLayerError: %s) — расчёт без координат",
                        origin_sys_name, exc)
        cfg = self._v2_cfg_from_form(float(self.region_radius_spin.value()))
        if cfg is None:
            QMessageBox.information(self, "Сбыт товара",
                                    "Проверьте корабль и фильтры на панели поиска.")
            return None
        max_rad = float(self.region_radius_spin.value()) \
            if not self.region_only_anchor_chk.isChecked() else None
        max_j = int(self.region_max_hops_spin.value()) \
            if self.region_max_hops_spin.value() > 0 else None
        prices = game_session.read_last_buy_prices()
        offers, dmap = game_session.evaluate_cargo_offers(
            items, prices,
            lambda tok, ru: (self._data.commodity_symbol_for_token(tok, ru)
                             if hasattr(self._data, "commodity_symbol_for_token") else None),
            self._mining_market_lookup,
            origin_coords, origin_sys_name, int(origin_id64 or 0), cfg,
            max_radius_ly=max_rad, max_jumps=max_j)
        scope_txt = ("только текущая система «%s» (галочка «Только система якоря»)" % origin_sys_name
                     if max_rad is None else "радиус %g ly от вашей системы%s" % (
                         max_rad, (" и до %d прыжков до рынка" % max_j) if max_j else ""))
        return offers, dmap, origin_sys_name, scope_txt

    def run_cargo_sell(self):
        """Кнопка «Продать груз из трюма (Cargo.json)» — сбыт реально лежащего груза."""
        if self._data is None:
            QMessageBox.information(self, "Сбыт груза из трюма",
                                    "Локальная база данных недоступна — выполните синхронизацию.")
            return
        inv = game_session.read_cargo_inventory()
        if not inv.get("items"):
            msg = ("По файлу Cargo.json в вашем трюме сейчас нет груза "
                   "(Count=%s, файл от %s). Файл Cargo.json игра перезаписывает при "
                   "покупке/продаже/сбросе груза — купите или загрузите товар и повторите."
                   % (inv.get("count_t"), inv.get("timestamp") or "—"))
            QMessageBox.information(self, "Сбыт груза из трюма", msg)
            return
        res = self._sell_core(inv["items"])
        if res is None:
            return
        offers, dmap, origin_sys_name, scope_txt = res
        self._cargo_detail_map = dmap
        self._offers = offers
        self.tabs.setCurrentWidget(self.search_tab)
        self._populate_results(offers)
        self.states.setCurrentWidget(self._results_page)
        known_n = sum(1 for o in offers if o.source == "cargo_sell")
        self.disclaimer.setText(
            "СБЫТ ГРУЗА ИЗ ТРЮМА (Cargo.json от %s, в трюме %s т): показано %d вариантов "
            "сбыта %d товаров в охвате %s. Объём в строке — реальные тонны ЭТОГО товара "
            "(не весь трюм), ограниченные спросом рынка. Вариантов с известной ценой "
            "вашей закупки из журнала (чистая прибыль) — %d; остальные в колонке прибыли "
            "показывают ВЫРУЧКУ (подписано в деталях). Двойной клик — подробный расчёт."
            % (inv.get("timestamp") or "—", inv.get("count_t"), len(offers),
               len(inv["items"]), scope_txt, known_n))
        log.info("Сбыт груза из трюма: %d позиций Cargo.json -> %d вариантов", len(inv["items"]), len(offers))

    # ------------------------------------------- п.14: «Куда продать товар X»

    def _refresh_sell_commodities(self):
        """Пункт 14 (волна 4): комбо «Продать товар» — из ТЕХ ЖЕ источников,
        что и machinery сбыта: Cargo.json (трюм, реальные тонны), Market.json
        (рынок текущей станции, спрос>0), кэш региона (рынок системы-якоря,
        спрос>0), минералы «Добычи». Данные комбо: {symbol, name, source,
        count_t}."""
        combo = getattr(self, "sell_commodity_combo", None)
        if combo is None:
            return
        was = getattr(self, "_loading_filters", False)
        self._loading_filters = True
        try:
            combo.clear()
            seen: set = set()

            def _add(symbol, name, source, count_t=None):
                sym = str(symbol or "").strip()
                if not sym or sym.lower() in seen:
                    return
                seen.add(sym.lower())
                combo.addItem("%s — %s" % (name or sym, source),
                              {"symbol": sym, "name": name or sym,
                               "source": source, "count_t": count_t})

            def _sym_of(token, ru_name=None):
                if self._data is not None and hasattr(
                        self._data, "commodity_symbol_for_token"):
                    try:
                        return self._data.commodity_symbol_for_token(token, ru_name)
                    except Exception:  # noqa: BLE001
                        return None
                return None

            # 1. Трюм (Cargo.json) — реальные тонны
            cargo_count = None
            try:
                inv = game_session.read_cargo_inventory()
            except Exception:  # noqa: BLE001
                inv = {"found": False, "items": []}
            items = (inv or {}).get("items") or []
            for it in items:
                tok = str(it.get("token") or "")
                _add(_sym_of(tok, it.get("name")) or tok,
                     it.get("name") or tok,
                     "трюм (Cargo.json, %s т)" % it.get("count_t"),
                     it.get("count_t"))
            if items:
                tot = (inv or {}).get("count_t")
                if isinstance(tot, (int, float)) and tot > 0:
                    cargo_count = tot
            # 2. Рынок текущей станции (Market.json) — позиции со спросом
            try:
                market = market_import.load_market_json()
            except Exception:  # noqa: BLE001
                market = None
            if isinstance(market, dict):
                n_mj = 0
                for it in market.get("Items") or []:
                    if not isinstance(it, dict):
                        continue
                    if int(it.get("Demand") or 0) <= 0:
                        continue  # без спроса продавать некуда
                    fid = it.get("id")
                    entry = i18n.by_fdev_id(int(fid)) if isinstance(fid, int) else None
                    if not entry:
                        continue
                    _add(entry.get("symbol"), entry.get("en") or entry.get("symbol"),
                         "рынок станции (Market.json)")
                    n_mj += 1
                if n_mj:
                    log.debug("Комбо сбыта: +%d позиций Market.json", n_mj)
            # 3. Рынок системы-якоря из кэша региона (спрос>0)
            anchor = (self.region_anchor_combo.currentText() or "").strip()
            cache = (self._last_region or {}).get("cache") or {}
            if anchor and cache:
                for srec in cache.get("systems") or []:
                    if not isinstance(srec, dict):
                        continue
                    if str(srec.get("name") or "").strip().lower() != anchor.lower():
                        continue
                    for stn in srec.get("stations") or []:
                        if not isinstance(stn, dict):
                            continue
                        for c in stn.get("commodities") or []:
                            if not isinstance(c, dict):
                                continue
                            if int(c.get("demand") or 0) <= 0:
                                continue
                            _add(c.get("symbol"), c.get("name") or c.get("symbol"),
                                 "рынок якоря (кэш региона)")
                    break
            # 4. Минералы «Добычи»
            for o in getattr(self, "_mining_offers", None) or []:
                mineral = str(getattr(o, "target_mineral", "") or "").strip()
                if not mineral:
                    continue
                _add(getattr(o, "symbol", None) or mineral, mineral,
                     "добыча (%s)" % (getattr(o, "system_name", "") or "—"))
            # Дефолтный объём: тонна первого товара трюма, иначе трюм из комбо поиска
            if cargo_count is not None:
                self.sell_volume_spin.setValue(
                    int(min(max(cargo_count, 1), self.sell_volume_spin.maximum())))
            elif self.sell_volume_spin.value() <= 1:
                try:
                    self.sell_volume_spin.setValue(
                        int(self.search_cargo_spin.value()))
                except Exception:  # noqa: BLE001
                    pass
        finally:
            self._loading_filters = was

    def _on_sell_commodity_changed(self, _idx: int = -1):
        """Для товара из Cargo.json объём = реальные тонны этого товара."""
        spin = getattr(self, "sell_volume_spin", None)
        combo = getattr(self, "sell_commodity_combo", None)
        if spin is None or combo is None:
            return
        data = combo.currentData()
        if isinstance(data, dict) and isinstance(data.get("count_t"), (int, float)) \
                and data["count_t"] > 0:
            spin.setValue(int(min(max(data["count_t"], 1), spin.maximum())))

    def _sell_commodity_clicked(self):
        """Пункт 14 (волна 4): «Куда продать товар» — таблица станций сбыта
        выбранного товара в охвате панели «От текущей точки» (общая machinery
        _sell_core; результат — на странице результатов, как сбыт трюма)."""
        data = self.sell_commodity_combo.currentData()
        if not isinstance(data, dict) or not data.get("symbol"):
            QMessageBox.information(
                self, "Куда продать товар",
                "В комбе нет товара: трюм (Cargo.json) пуст, рынок станции и "
                "якоря не загружены, минералы добычи не найдены. Купите "
                "товар, откройте экран рынка в игре (Market.json) или "
                "синхронизируйте регион — и повторите.")
            return
        if self._data is None:
            QMessageBox.information(self, "Куда продать товар",
                                    "Локальная база данных недоступна — выполните синхронизацию.")
            return
        vol = int(self.sell_volume_spin.value())
        items = [{"token": data["symbol"], "name": data["name"], "count_t": vol}]
        origin_pref = (self.region_anchor_combo.currentText() or "").strip()
        res = self._sell_core(items, origin_pref=origin_pref)
        if res is None:
            return
        offers, dmap, origin_sys_name, scope_txt = res
        self._cargo_detail_map = dmap
        self._offers = offers
        self.tabs.setCurrentWidget(self.search_tab)
        self._populate_results(offers)
        self.states.setCurrentWidget(self._results_page)
        known_n = sum(1 for o in offers if o.source == "cargo_sell")
        src = data.get("source") or "—"
        self.disclaimer.setText(
            "КУДА ПРОДАТЬ ТОВАР: «%s» (%s), объём %d т — показано %d вариантов "
            "сбыта в охвате %s (точка отсчёта: %s). Объём в строке ограничен "
            "спросом рынка. %s"
            % (data["name"], src, vol, len(offers), scope_txt, origin_sys_name,
               ("Вариантов с известной ценой вашей закупки из журнала "
                "(чистая прибыль) — %d; остальные показывают ВЫРУЧКУ." % known_n)
               if known_n else
               "Цены закупки этого товара в журнале не найдены — в колонке "
               "прибыли показана ВЫРУЧКА (не маржа)."))
        log.info("Куда продать товар «%s» (%d т): %d вариантов",
                 data["name"], vol, len(offers))

    def _calibrate_times_from_journal(self):
        data = game_session.read_session_events()
        cal = game_session.compute_time_calibration(data["events"])
        labels = (("t_dock_min", "Время на посадку и торговлю", self.set_t_dock),
                  ("t_intra_min", "Время перелёта между станциями", self.set_t_intra),
                  ("t_jump_min", "Время прыжка с суперкрузом", self.set_t_jump))
        applied_lines = []
        report = [
            "Источник: %s (события текущей игровой сессии%s)" % (
                data.get("file") or "не найден",
                "; файл большой — прочитан только последний хвост" if data.get("truncated") else ""),
            "Методика: медиана интервалов между фактическими событиями журнала с отсечением "
            "простоев (для посадки/перелёта 0,2–30 мин, для прыжка до стыковки 0,2–25 мин). "
            "Параметр обновляется только при наличии не менее 3 подходящих замеров.", ""]
        for key, title, spin in labels:
            item = cal.get(key) or {}
            med, n, val = item.get("median"), item.get("n", 0), item.get("value")
            report.append("%s: медиана %s мин по %d замерам." % (
                title, ("%g" % med) if med is not None else "—", n))
            if val is not None:
                spin.setValue(float(val))
                applied_lines.append((key, val))
            else:
                report.append("   → значение НЕ изменено (нужно ≥3 замеров в пределах окна отбора).")
        s = self._settings
        if applied_lines:
            now_s = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            s.time_calibration_info = "Калибровано по журналу %s (%s)" % (
                data.get("file") or "", now_s)
        report += ["", "Новые значения, прошедшие порог замеров, уже подставлены в поля выше. "
                   "Нажмите «Сохранить» (или поле ниже применит автоматически) — кнопка "
                   "сохраняет и пересчитывает поиск сразу."]
        if applied_lines:
            self._save_settings()
        _show_text_dialog(self, "Калибровка времени по вашему журналу", "\n".join(report))

    def _show_session_profit(self):
        data = game_session.read_session_events()
        st = game_session.compute_session_profit(
            data["events"], data.get("file"), data.get("truncated"))
        cr_h_t = ("{:,.0f}".format(st["cr_per_h_trade"]).replace(",", " ") + " CR/ч")
        if st["cr_per_h_trade"] is None:
            cr_h_t = "не считается (мало времени охвата <3 мин или нет продаж)"
        cr_h_all = ("{:,.0f}".format(st["cr_per_h_total"]).replace(",", " ") + " CR/ч")
        if st["cr_per_h_total"] is None:
            cr_h_all = "не считается"
        lines = [
            "ФАКТИЧЕСКИЙ ЗАРАБОТОК ПО ЖУРНАЛУ ИГРЫ (только факты событий)",
            "Файл журнала сессии: %s%s" % (
                st.get("file") or "не найден",
                " (прочитан хвост большого файла)" if st.get("truncated") else ""),
            "Первое событие в журнале: %s" % (st.get("first_ts") or "—"),
            "Последняя сделка/награда: %s" % (st.get("last_ts") or "—"),
            "",
            "1. Торговля (события MarketSell):",
            "   продаж совершено: %d (на суммарно %g т)" % (st["trades_n"], st["sold_t"]),
            "   выручка от продаж: %s CR" % "{:,}".format(st["trade_revenue_cr"]).replace(",", " "),
            "   фактический торговый результат (TotalSale − AvgPricePaid×Count): %s CR" % (
                ("{:+,.0f}".format(st["trade_profit_cr"]).replace(",", " "))),
            ("   сделок без поля AvgPricePaid (не вошли в расчёт прибыли): %d" % st["no_cost_n"])
            if st["no_cost_n"] else "",
            "2. Награды за задания (MissionCompleted, поле Reward): %s CR за %d заданий" % (
                "{:,}".format(st["missions_cr"]).replace(",", " "), st["missions_n"]),
            "3. Итого торговля + награды за задания: %s CR" % (
                "{:+,.0f}".format(st["trade_profit_cr"] + st["missions_cr"]).replace(",", " ")),
            "",
            "Время охвата (от первого события журнала до последней сделки/награды): %.2f ч" % st["span_h"],
            "   Реальный CR/ч по торговле: %s" % cr_h_t,
            "   Реальный CR/ч по торговле + заданиям: %s" % cr_h_all,
            "   ВНИМАНИЕ: в этот интервал времени входят и все перелёты, стыковки и простои "
            "между сделками — это честная скорость заработка за время жизни сессии, а не "
            "идеализированный цикл «купил-продал».",
        ]
        # Пункт 9 (волна 4): разбивка сессии торговля/добыча/миссии + честный
        # счётчик событий вне расчёта (app/session_stats.py, модуль волны 4A).
        # Модуль не готов или ошибка расчёта — честная строка, итог не роняется.
        breakdown: list = []
        try:
            from app import session_stats as _session_stats
            try:
                _stats = _session_stats.compute_session_stats(data["events"])
                breakdown = _session_stats.stats_text(_stats).split("\n")
            except Exception as exc:  # noqa: BLE001
                breakdown = ["Разбивка торговля/добыча/миссии: ошибка расчёта — %s" % exc]
        except ImportError:
            breakdown = ["Разбивка торговля/добыча/миссии: модуль app/session_stats.py "
                         "ещё не готов — появится после интеграции волной 4A."]
        if breakdown:
            try:
                _i3 = next(i for i, x in enumerate(lines) if x.startswith("3. Итого"))
            except StopIteration:
                _i3 = len(lines) - 1
            lines[_i3 + 1:_i3 + 1] = (
                ["", "4. Разбивка сессии (торговля / добыча / миссии):"] + breakdown)
        lines = [x for x in lines if x != ""]
        # Сравнение с прогнозом — медиана прогнозных CR/ч сейчас показанной таблицы
        preds = [o.cr_per_h for o in (self._offers or [])]
        preds += [r.offer.cr_per_h for r in (self._region_offers or [])]
        if preds and st["cr_per_h_trade"] is not None:
            import statistics as _stat
            med_p = _stat.median(preds)
            lines += [
                "",
                "Сравнение с прогнозом приложения:",
                "  медианный прогноз CR/ч по сейчас показанным в таблице маршрутам: %s CR/ч"
                % "{:,.0f}".format(med_p).replace(",", " "),
                "  Почему числа различаются: прогноз считает чистое модельное время маршрута "
                "([ОЦЕНКА] — можно уточнить кнопкой «Мои фактические времена из журнала» выше), "
                "а факт сессии делит реальные деньги на ВСЁ время сессии (перелёты, поиск, стоянки).",
            ]
        _show_text_dialog(self, "Фактический заработок сессии из журнала", "\n".join(lines))

    def _on_main_tab_changed(self, index: int):
        """При открытии вкладки «Настройки» перечитываем поля из settings —
        список кораблей всегда актуален из ship_combo (после пересборок БД)."""
        if 0 <= index < self.tabs.count():
            w = self.tabs.widget(index)
            if w is self.settings_tab:
                self._load_settings_tab()
            elif w is getattr(self, "mining_tab", None):
                self._refresh_mining_anchor_items()
            elif w is getattr(self, "equip_tab", None):
                self._refresh_eq_anchor_items()
            elif w is getattr(self, "fit_tab", None):
                self._refresh_ft_anchor_items()

    def _load_settings_tab(self):
        s = self._settings
        self.set_system_edit.setText(s.player_system or "")
        ship_names = [self.ship_combo.itemText(i)
                      for i in range(self.ship_combo.count())]
        if s.ship_name and s.ship_name not in ship_names:
            ship_names.append(s.ship_name)
        self.set_ship_combo.blockSignals(True)
        self.set_ship_combo.clear()
        self.set_ship_combo.addItems(ship_names)
        self.set_ship_combo.setCurrentText(s.ship_name or "")
        self.set_ship_combo.blockSignals(False)
        self.set_capital_edit.setText(str(s.capital_cr))
        self.set_cargo_spin.setValue(int(s.cargo_capacity_t or 0))
        self._update_cargo_base_tooltip(self.set_ship_combo.currentText())
        self.set_forbidden_edit.setText(", ".join(s.forbidden_commodities))
        self.set_t_intra.setValue(s.t_intra_min)
        self.set_t_dock.setValue(s.t_dock_min)
        self.set_t_jump.setValue(float(s.t_jump_min))
        self.set_jump_reserve.setValue(float(s.jump_range_reserve_pct or 0.0))
        self.set_notify.setText(
            "" if s.notify_threshold_cr_per_h is None
            else str(s.notify_threshold_cr_per_h))
        # Быстрые режимы экономики (blockSignals — программная установка не
        # должна запускать _on_economy_mode_changed)
        if hasattr(self, "set_economy_combo"):
            self.set_economy_combo.blockSignals(True)
            idx = self.set_economy_combo.findData(
                str(getattr(s, "economy_mode", "hybrid") or "hybrid"))
            self.set_economy_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.set_economy_combo.blockSignals(False)
            self.set_quick_count_spin.setValue(
                int(getattr(s, "quick_check_count", 5) or 5))
            ttl_idx = self.set_quick_ttl_combo.findData(
                int(getattr(s, "quick_check_ttl_min", 30) or 30))
            self.set_quick_ttl_combo.setCurrentIndex(
                ttl_idx if ttl_idx >= 0 else 1)
            self._update_economy_combo_tooltip()
            self._update_player_market_label()
        # Авто-синхронизация региона (вердикт 03 §3.5): восстановление —
        # программная установка под blockSignals (handler не срабатывает);
        # не найден в пунктах -> индекс 0 «Выключено».
        if hasattr(self, "set_region_auto_sync_combo"):
            self.set_region_auto_sync_combo.blockSignals(True)
            auto_idx = self.set_region_auto_sync_combo.findData(
                int(getattr(s, "region_auto_sync_interval_h", 0) or 0))
            self.set_region_auto_sync_combo.setCurrentIndex(
                auto_idx if auto_idx >= 0 else 0)
            self.set_region_auto_sync_combo.blockSignals(False)
            self._update_region_auto_sync_label()
        # Догрузка EDDN (EXEC-P3, major batch 2026-12-29): программная
        # установка под blockSignals — обработчик _on_eddn_auto_changed не
        # срабатывает (сохранение не дублируется).
        if hasattr(self, "set_eddn_auto_sync_chk"):
            self.set_eddn_auto_sync_chk.blockSignals(True)
            self.set_eddn_auto_sync_chk.setChecked(
                bool(getattr(s, "eddn_auto_sync", False)))
            self.set_eddn_auto_sync_chk.blockSignals(False)
        self._refresh_station_combo(s.player_station_id)

    @Slot()
    def _save_settings(self):
        s = self._settings
        s.player_system = self.set_system_edit.text().strip() or s.player_system
        # U5: станция — из дропдауна (currentData: station_id или None)
        s.player_station_id = self.set_station_combo.currentData()
        s.ship_name = self.set_ship_combo.currentText().strip() or s.ship_name
        s.cargo_capacity_t = (float(self.set_cargo_spin.value())
                              if self.set_cargo_spin.value() > 0 else None)
        try:
            s.capital_cr = int(self.set_capital_edit.text().strip() or 0)
        except ValueError:
            self.settings_status.setText("Капитал — целое число CR.")
            return
        # M3-пробел: проброс запрещёнок в settings -> cfg.forbidden_symbols
        s.forbidden_commodities = [
            t.strip() for t in self.set_forbidden_edit.text().split(",") if t.strip()]
        s.t_intra_min = self.set_t_intra.value()
        s.t_dock_min = self.set_t_dock.value()
        s.t_jump_min = self.set_t_jump.value()
        s.jump_range_reserve_pct = self.set_jump_reserve.value()
        # Быстрые режимы экономики (§1.1): корабль/трюм/капитал/позиция —
        # выше по коду, здесь economy-поля
        if hasattr(self, "set_economy_combo"):
            s.economy_mode = str(self.set_economy_combo.currentData()
                                 or "hybrid")
            s.quick_check_count = int(self.set_quick_count_spin.value())
            s.quick_check_ttl_min = int(self.set_quick_ttl_combo.currentData()
                                        or 30)
            # Вердикт 05 §4.3 п.3: точка смены economy_mode (могла пройти
            # под blockSignals/флазом загрузки) — обновить кнопки.
            self._update_network_buttons_enabled()
        self._collect_layout_to_settings()
        notify_txt = self.set_notify.text().strip()
        if notify_txt:
            try:
                s.notify_threshold_cr_per_h = float(notify_txt)
            except ValueError:
                self.settings_status.setText(
                    "Порог уведомления — число CR/час (пусто = выкл).")
                return
        else:
            s.notify_threshold_cr_per_h = None
        try:
            save_settings(s)
        except OSError as exc:
            self.settings_status.setText("Не удалось сохранить: %s" % exc)
            return
        self.settings_status.setText(
            "Настройки сохранены (%LOCALAPPDATA%\\EDTraderAssistant\\settings.json).")
        log.info("Настройки сохранены")
        self._load_filters()
        self._sync_cargo_spins_from_settings()
        self._load_settings_tab()
        # Пересчитываем фоново и при сохранении с вкладки «Настройки», иначе
        # пользователь при возврате видел таблицу со СТАРЫМ кораблём/капиталом
        self.run_search()

    # ------------------------------------------------------------------ добыча

    def _build_mining_tab(self):
        self._mining_running = False
        self._mining_offers = []
        self._mining_last_sites = []
        self._mining_meta = {}
        self._mining_sort_col = 8
        self._mining_sort_order = Qt.DescendingOrder
        self._mining_last_cfg = MiningConfig()

        page = QWidget()
        root = QVBoxLayout(page)

        grp_scan = QGroupBox("Поиск мест добычи — сканы колец (данные Spansh)")
        f = QFormLayout(grp_scan)
        row_a = QHBoxLayout()
        self.mining_anchor_combo = QComboBox()
        self.mining_anchor_combo.setEditable(True)
        self.mining_anchor_combo.setToolTip(
            "Система-точка отсчёта расстояний до колец: выберите из списка, "
            "нажмите «Из игры» для вашей текущей позиции или введите вручную")
        self.mining_from_journal_btn = QPushButton("Из игры")
        self.mining_from_journal_btn.setToolTip(
            "Подставить в точку отсчёта фактическую систему игрока из журнала игры")
        self.mining_from_journal_btn.clicked.connect(self._mining_anchor_from_journal)
        self.mining_radius_spin = QSpinBox()
        self.mining_radius_spin.setRange(5, 500)
        self.mining_radius_spin.setSuffix(" ly")
        self.mining_radius_spin.setValue(60)
        row_a.addWidget(QLabel("Точка отсчёта"))
        row_a.addWidget(self.mining_anchor_combo, 1)
        row_a.addWidget(self.mining_from_journal_btn)
        self.mining_anchor_settings_btn = QPushButton("Из настроек")
        self.mining_anchor_settings_btn.setToolTip(
            "Подставить в «Точку отсчёта» систему игрока из вкладки «Настройки» "
            "(без чтения журнала). Удобно для поиска колец и сбыта вокруг вашей "
            "выбранной текущей системы.")
        self.mining_anchor_settings_btn.clicked.connect(self._mining_anchor_from_settings)
        row_a.addWidget(self.mining_anchor_settings_btn)
        row_a.addWidget(QLabel("Радиус колец"))
        row_a.addWidget(self.mining_radius_spin)
        f.addRow(row_a)

        self.mining_only_system_chk = QCheckBox(
            "Скан колец только в текущей системе (системы точки отсчёта)")
        # UXP-8 (вердикт 08 §4): 453 → 429 — снят 1 оценочный оборот
        # («Честное предупреждение»), само предупреждение и условия сохранены.
        self.mining_only_system_chk.setToolTip(
            "Когда включено: ищем кольца с сигналами минералов СТРОГО внутри системы, "
            "указанной в «Точке отсчёта», без соседних систем (поле «Радиус колец» "
            "тогда не используется и отключено). Где искать рынок сбыта — отдельная "
            "настройка «Система рынка сбыта» в блоке ниже. "
            "Если в самой этой системе в базе Spansh нет отсканированных колец с "
            "хотспотами, программа прямо сообщит об этом и предложит снять галочку "
            "для поиска в соседних системах.")
        self.mining_only_system_chk.toggled.connect(
            lambda checked: self.mining_radius_spin.setEnabled(not checked))
        only_sys_row = QHBoxLayout()
        only_sys_row.addWidget(self.mining_only_system_chk)
        os_note = QLabel("Определяет, ГДЕ добывать (в этой системе или в соседних вокруг). "
                         "Где продавать — параметр «Система рынка сбыта» ниже.")
        os_note.setStyleSheet(_muted_style())
        os_note.setWordWrap(True)
        only_sys_row.addWidget(os_note, 1)
        f.addRow(only_sys_row)
        self.mining_include_res_chk = QCheckBox(
            "Добавлять точки «Место добычи ресурсов» (RES) из моего журнала FSS")
        self.mining_include_res_chk.setChecked(True)
        # UXP-8 (вердикт 08 §4): 548 → 398 дословно; имя события
        # FSSSignalDiscovered убрано, числа/условия сохранены.
        self.mining_include_res_chk.setToolTip(
            "«Место добычи ресурсов [низк./сред./…]» — это RES: скопления "
            "астероидов в космосе, которые находит сканер FSS, а НЕ "
            "планетарные кольца. В базе Spansh таких колец нет, но они есть "
            "в вашем игровом журнале. Включите — и такие точки из систем в "
            "радиусе будут добавлены в таблицу с расчётом сбыта по "
            "локальным ценам. Точный состав астероидов точка в журнале не "
            "хранит — в деталях об этом предупреждение.")
        f.addRow(self.mining_include_res_chk)

        row_b = QHBoxLayout()
        self.mining_mineral_combo = QComboBox()
        self.mining_mineral_combo.setEditable(True)
        self.mining_mineral_combo.setToolTip(
            "Минерал хотспота: список проверенных названий или ручной ввод "
            "английского названия минерала, как на кольце в сканере")
        self.mining_mineral_combo.addItem("Любой минерал (без фильтра)", None)
        for label, val in MINING_MINERALS:
            self.mining_mineral_combo.addItem(label, val)
        idx_def = self.mining_mineral_combo.findData("Low Temperature Diamonds")
        self.mining_mineral_combo.setCurrentIndex(idx_def if idx_def >= 0 else 0)
        self.mining_ring_type_combo = QComboBox()
        self.mining_ring_type_combo.addItem("Любой тип кольца", None)
        self.mining_ring_type_combo.addItem("Ледяное (Icy)", "Icy")
        self.mining_ring_type_combo.addItem("Металлическое (Metal Rich)", "Metal Rich")
        self.mining_reserves_combo = QComboBox()
        self.mining_reserves_combo.setToolTip(
            "Фильтр уровня запасов кольца по базе Spansh. «без Depleted» включает "
            "Pristine, Major, Common и Low — раньше уровень Major ошибочно "
            "отсутствовал в этом списке и отсекал кольца со средними запасами.")
        self.mining_reserves_combo.addItem(
            "Запасы: без Depleted", ["Pristine", "Major", "Common", "Low"])
        self.mining_reserves_combo.addItem("Только Pristine", ["Pristine"])
        self.mining_reserves_combo.addItem("Любые запасы (даже Depleted)", None)
        row_b.addWidget(QLabel("Минерал"))
        row_b.addWidget(self.mining_mineral_combo, 1)
        row_b.addWidget(self.mining_ring_type_combo)
        row_b.addWidget(self.mining_reserves_combo)
        f.addRow(row_b)
        root.addWidget(grp_scan)

        grp_econ = QGroupBox("Модель прибыли цикла [ОЦЕНКА] — цены сбыта только из локальной БД")
        fe = QFormLayout(grp_econ)
        row_e = QHBoxLayout()
        self.mining_cargo_spin = QDoubleSpinBox()
        self.mining_cargo_spin.setRange(1.0, 2000.0)
        self.mining_cargo_spin.setSuffix(" т")
        self.mining_cargo_spin.setValue(60.0)
        self.mining_cargo_spin.valueChanged.connect(self._on_mining_cargo_changed)
        self.mining_max_jumps_spin = QSpinBox()
        self.mining_max_jumps_spin.setRange(0, 100)
        self.mining_max_jumps_spin.setSpecialValueText("без лимита")
        self.mining_max_jumps_spin.setSuffix(" пр.")
        self.mining_max_jumps_spin.setToolTip(
            "Максимальное число прыжков в ОДНУ сторону на плече «кольцо → рынок "
            "сбыта» (при текущей дальности прыжка из настроек). Отсекает рынки "
            "сбыта, куда лететь больше заданного числа прыжков, и выбирает "
            "лучший оставшийся рынок. «без лимита» — фильтр выключен. Число "
            "прыжков — это не расстояние по прямой: 20 ly при прыжке 8 ly = 3 пр.")
        self.mining_yield_spin = QDoubleSpinBox()
        self.mining_yield_spin.setRange(1.0, 1000.0)
        self.mining_yield_spin.setSuffix(" т/ч")
        self.mining_yield_spin.setValue(50.0)
        self.mining_yield_spin.setToolTip(
            "[ОЦЕНКА] Это ваш допуск скорости добычи, а НЕ факт игры: реальная "
            "добыча зависит от лазеров/буров, проспектора и навыка. Задайте свою "
            "среднюю скорость получения очищенного минерала в тоннах в час — "
            "по ней считается время добычи трюма и CR/ч.")
        row_e.addWidget(QLabel("Трюм"))
        row_e.addWidget(self.mining_cargo_spin)
        row_e.addWidget(QLabel("Скорость добычи [ОЦЕНКА]"))
        row_e.addWidget(self.mining_yield_spin)
        row_e.addStretch()
        fe.addRow(row_e)
        row_j = QHBoxLayout()
        row_j.addWidget(QLabel("Макс. прыжков до сбыта"))
        row_j.addWidget(self.mining_max_jumps_spin)
        self.mining_sell_dist_spin = QSpinBox()
        self.mining_sell_dist_spin.setRange(0, 2000)
        self.mining_sell_dist_spin.setSpecialValueText("без лимита")
        self.mining_sell_dist_spin.setSuffix(" ly")
        self.mining_sell_dist_spin.setToolTip(
            "Максимальная удалённость рынка сбыта от системы кольца в световых "
            "годах (расстояние между звёздами; «без лимита» = 0 — без ограничения). "
            "Работает ВМЕСТЕ с фильтром «Макс. прыжков до сбыта»: рынок обязан "
            "пройти оба заданных вами предела (если оба включены).")
        row_j.addWidget(QLabel("Макс. удалённость сбыта"))
        row_j.addWidget(self.mining_sell_dist_spin)
        jnote = QLabel("Оба предела ограничивают перелёт от кольца до рынка "
                       "продажи в одну сторону; «без лимита» = фильтр выключен.")
        jnote.setStyleSheet(_muted_style())
        jnote.setWordWrap(True)
        row_j.addWidget(jnote, 1)
        fe.addRow(row_j)
        row_scope = QHBoxLayout()
        row_scope.addWidget(QLabel("Система рынка сбыта"))
        self.mining_sell_scope_combo = QComboBox()
        self.mining_sell_scope_combo.addItem(
            "Любая система в пределах дистанции / прыжков", None)
        self.mining_sell_scope_combo.addItem(
            "Только текущая система (система точки отсчёта)", "anchor_system")
        self.mining_sell_scope_combo.setToolTip(
            "Где продавать добытый минерал: «Любая система» — программа ищет "
            "лучший рынок среди всех станций локальной БД, прошедших ваши лимиты "
            "в ly и прыжках. «Только текущая система» — продажа ТОЛЬКО внутри "
            "системы, указанной в «Точке отсчёта» (например в вашей текущей "
            "системе из настроек или журнала): перелёты между системами не "
            "нужны, сбыт внутрисистемный.")
        row_scope.addWidget(self.mining_sell_scope_combo, 1)
        fe.addRow(row_scope)
        row_btn = QHBoxLayout()
        self.mining_search_btn = QPushButton("Найти места добычи")
        # Этап 08 (U5-5): primary-кнопка экрана добычи
        self.mining_search_btn.setObjectName("primaryMiningBtn")
        self.mining_search_btn.setStyleSheet(_primary_btn_style())
        # F-JT-5 (06B волна 3): честная маркировка сети — первый поиск при
        # пустом/старом кэше требует сети (Spansh)
        self.mining_search_btn.setToolTip(
            "Ищет по кэшу сканов (свежий кэш 24 ч — без сети). ВНИМАНИЕ: "
            "первый поиск при пустом или старом кэше ТРЕБУЕТ СЕТИ — идёт "
            "загрузка сканов через sync-модуль Spansh с паузами; статус под "
            "кнопкой маркирует сетевые фазы суффиксом «(сеть)». Принудительная "
            "загрузка — отдельная кнопка «Обновить сканы из Spansh (сеть)».")
        self.mining_search_btn.clicked.connect(
            lambda: self.run_mining_search(refresh=False))
        self.mining_force_btn = QPushButton("Обновить сканы из Spansh (сеть)")
        self.mining_force_btn.setToolTip(
            "Принудительно загрузить свежие сканы колец Spansh через сетевой "
            "sync-модуль (с паузой ≥2 с между запросами), затем пересчитать цены")
        self.mining_force_btn.clicked.connect(
            lambda: self.run_mining_search(refresh=True))
        self.mining_details_btn = QPushButton("Детали выбранного места")
        self.mining_details_btn.setToolTip(
            "Открыть подробный расчёт выбранной в таблице строки (также — "
            "двойной клик по строке): все сигналы минералов кольца, цена сбыта "
            "и её дата в локальной БД, число прыжков до сбыта, формула времени "
            "цикла, выручки и CR/час с честными допусками модели.")
        self.mining_details_btn.clicked.connect(self._open_selected_mining_details)
        row_btn.addWidget(self.mining_search_btn)
        row_btn.addWidget(self.mining_force_btn)
        row_btn.addWidget(self.mining_details_btn)
        row_btn.addStretch()
        fe.addRow(row_btn)
        root.addWidget(grp_econ)

        # Сворачиваемая памятка игрока — по фактам механики добычи и форматов данных
        self.mining_memo_box = QFrame()
        self.mining_memo_box.setObjectName("miningMemoBox")
        # Этап 08 (U2-12, консенсус §1): тема-зависимая палитра карточки —
        # light прежняя (#f4f7fa/#c9d3dd/#1f2d3d), dark — палитра терминальных
        # блоков (#2b2e33/#565c63/#e8e8e8), новых hex не введено.
        if _is_dark_ui():
            self.mining_memo_box.setStyleSheet(
                "#miningMemoBox { background-color: #2b2e33; border: 1px solid #565c63;"
                " border-radius: 4px; }"
                "#miningMemoBox QLabel { background: transparent; border: none;"
                " color: #e8e8e8; }")
            _memo_fg = "#e8e8e8"
        else:
            self.mining_memo_box.setStyleSheet(
                "#miningMemoBox { background-color: #f4f7fa; border: 1px solid #c9d3dd;"
                " border-radius: 4px; }"
                "#miningMemoBox QLabel { background: transparent; border: none;"
                " color: #1f2d3d; }")
            _memo_fg = "#1f2d3d"
        memo_outer = QVBoxLayout(self.mining_memo_box)
        memo_outer.setContentsMargins(8, 4, 8, 5)
        memo_outer.setSpacing(3)
        # Этап 08 (U5-12): подпись 81→~35 символов (в одну строку w=481 не
        # влезала); подробности о содержании — в тултипе
        self.mining_memo_btn = QPushButton(
            "Памятка добычи (свернуть/развернуть)")
        self.mining_memo_btn.setCheckable(True)
        self.mining_memo_btn.setChecked(True)
        self.mining_memo_btn.setToolTip(
            "Памятка добычи: куда лететь по строкам (кольца и RES), модули на "
            "корабле и колонки таблицы. Сворачивает или разворачивает памятку; "
            "свёрнутая освобождает больше высоты для таблицы мест добычи.")
        # Этап 08 (U2-6+U5-2 — ОДИН фикс): тема-зависимый fg кнопки.
        # Light — прежний #16324f на фоне карточки #f4f7fa (явно задан);
        # dark — accent-роль #9cc5ff на фоне Button темы (было: #16324f
        # без фона, контраст 1.04 — текст невидим).
        if _is_dark_ui():
            self.mining_memo_btn.setStyleSheet(
                "text-align: left; font-weight: bold; color: #9cc5ff;"
                " padding: 2px 0;")
        else:
            self.mining_memo_btn.setStyleSheet(
                "text-align: left; font-weight: bold; background-color: #f4f7fa;"
                " color: #16324f; padding: 2px 0;")
        self.mining_memo_btn.toggled.connect(self._toggle_mining_memo)
        memo_outer.addWidget(self.mining_memo_btn, 0, Qt.AlignmentFlag.AlignLeft)

        # QTextEdit только для чтения фиксированной высоты: QLabel с длинным
        # текстом при сжатии окна молча обрезал последние строки без скролла.
        # Здесь текст либо помещается целиком, либо внутри поля есть прокрутка.
        self.mining_memo_label = QTextEdit()
        self.mining_memo_label.setReadOnly(True)
        self.mining_memo_label.setFixedHeight(168)
        self.mining_memo_label.setFrameShape(QFrame.Shape.NoFrame)
        # Этап 08 (U5-4): objectName + палитра карточки из _memo_fg
        self.mining_memo_label.setObjectName("miningMemoEdit")
        self.mining_memo_label.setStyleSheet(
            "QTextEdit#miningMemoEdit { background: transparent; border: none;"
            " color: %s; }" % _memo_fg)
        self.mining_memo_label.setHtml(
            "<b>Куда лететь по строкам (не путайте):</b><br>"
            "• <b>«... A Ring» (Icy/Metal Rich/Rocky)</b> — кольцо планеты: выбирайте в навигации <b>планету-владельца</b> "
            "(её имя — в деталях по двойному клику и тултипе строки), а НЕ спутник «... 2 a». Строки «A Ring» в навигации "
            "нет: выберите планету, подлетите суперкруизом к <b>полосе кольца</b> (не к центру планеты) и запустите зонды "
            "<b>DSS</b> — после этого проявятся и захватятся локации минералов. Состав в строке — прошлые чужие сканы Spansh (дата в колонке дат).<br>"
            "• <b>«Место добычи ресурсов [...]» (RES)</b> — скопление астероидов из вашего журнала FSS: летите прямо по "
            "названию в навигации, DSS не нужен, состав руды смотрите на месте («Хотспотов» — «—»). «Участок для планетарной добычи» в FSS — наземная точка на планете, не кольцо.<br>"
            "<b>Модули на корабле (нужны и на кольцах, и на RES):</b> <b>Refinery («Очиститель»)</b> — <b>обязателен</b>: "
            "перерабатывает осколки в тонны товара в трюме (внутренний слот, хватает класса 1). <b>Mining Laser</b> — бьёт "
            "по астероидам. <b>Collector Limpet Controller + лимпеты</b> — собирают осколки (<b>купите сами лимпеты на "
            "станции</b>, грузовой люк открыт). Для хотспотов колец дополнительно <b>DSS</b> (на корабле, плюс зонды).<br>"
            "<b>Колонки и прибыль:</b> «Система» (1-я) — где добывать (при галочке только текущей — все строки из неё). "
            "«Рынок сбыта» (система в скобках) — куда <b>продавать</b>: при «Любой системе» это соседние системы с лучшей "
            "ценой — туда везём товар (для продажи дома — «Только текущая система»). CR/ч — модель [ОЦЕНКА] с вашим трюмом "
            "и скоростью, без топлива; цены — только из локальной базы данных (формула и дата цен — в деталях двойным кликом).")
        memo_outer.addWidget(self.mining_memo_label)
        root.addWidget(self.mining_memo_box)

        self.mining_status_label = QLabel(
            "Данные сканов колец: Spansh (загрузка только через кнопки поиска; "
            "повторный запрос тех же параметров за 24 ч идёт из кэша без сети). "
            "Цены сбыта — только из локальной базы проекта. Двойной клик по "
            "строке — подробный расчёт.")
        self.mining_status_label.setWordWrap(True)
        self.mining_status_label.setStyleSheet(_muted_style())
        root.addWidget(self.mining_status_label)

        self.mining_table = QTableWidget(0, len(MINING_COLUMNS))
        _set_left_headers(self.mining_table, MINING_COLUMNS, MINING_HEADER_HINTS)
        mhdr = self.mining_table.horizontalHeader()
        mhdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        mhdr.setStretchLastSection(False)
        mhdr.setMinimumSectionSize(48)
        for col, width in MINING_COL_WIDTHS.items():
            self.mining_table.setColumnWidth(col, width)
        self.mining_table.verticalHeader().setVisible(False)
        self.mining_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows)
        self.mining_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.mining_table.doubleClicked.connect(
            lambda index: self._open_mining_details(index.row()))
        mhdr.sectionClicked.connect(self._on_mining_header_clicked)
        root.addWidget(self.mining_table, 1)

        self.mining_tab = page
        _ti = self.tabs.addTab(page, "Добыча")
        # N-10 (вердикт 08 §7.2): тултип вкладки дословно.
        self.tabs.setTabToolTip(_ti, "Места майнинга колец и астероидов с "
                                     "расчётом сбыта.")
        self._refresh_mining_anchor_items()
        init_j = None
        try:
            loc = journal_tracker.read_current_location()
            init_j = (loc or {}).get("system")
        except Exception:  # noqa: BLE001
            init_j = None
        anchor0 = (init_j or self._settings.player_system or "Sol")
        self.mining_anchor_combo.setCurrentText(anchor0)
        self._sync_cargo_spins_from_settings()

    def _toggle_mining_memo(self, checked: bool):
        if hasattr(self, "mining_memo_label"):
            self.mining_memo_label.setVisible(bool(checked))
        if hasattr(self, "mining_memo_btn"):
            self.mining_memo_btn.setText(
                "Памятка добычи: что лететь, модули и колонки (нажмите, чтобы свернуть)"
                if checked else
                "Памятка добычи: что лететь, модули и колонки (нажмите, чтобы развернуть)")

    def _refresh_mining_anchor_items(self):
        if not hasattr(self, "mining_anchor_combo"):
            return
        cur = self.mining_anchor_combo.currentText()
        names = []
        if self._data is not None:
            try:
                names = [s.name for s in self._data.get_systems()]
            except DataLayerError:
                names = []
        for i in range(self.region_anchor_combo.count()):
            t = self.region_anchor_combo.itemText(i)
            if t and t not in names:
                names.append(t)
        self.mining_anchor_combo.blockSignals(True)
        self.mining_anchor_combo.clear()
        self.mining_anchor_combo.addItems(names)
        if cur:
            self.mining_anchor_combo.setCurrentText(cur)
        self.mining_anchor_combo.blockSignals(False)

    def _mining_anchor_from_settings(self):
        ps = (self._settings.player_system or "").strip() or "Sol"
        self.mining_anchor_combo.setCurrentText(ps)
        self.mining_status_label.setText(
            "Точка отсчёта установлена из настроек (система игрока): %s" % ps)

    def _mining_anchor_from_journal(self):
        loc = journal_tracker.read_current_location()
        sname = str((loc or {}).get("system") or "").strip()
        if not sname:
            self.mining_status_label.setText(
                "Журнал игры не найден или в нём нет событий положения — "
                "введите систему отсчёта вручную.")
            return
        self.mining_anchor_combo.setCurrentText(sname)
        st = (loc or {}).get("station")
        self.mining_status_label.setText(
            "Точка отсчёта взята из журнала игры: %s%s"
            % (sname, (" (станция %s)" % st) if st else ""))

    def _mining_symbol_lookup(self, name: str):
        if self._data is not None and hasattr(self._data, "commodity_symbol_for_name"):
            try:
                return self._data.commodity_symbol_for_name(name)
            except DataLayerError:
                return None
        return None

    def _mining_market_lookup(self, symbol: str):
        if self._data is not None and hasattr(self._data, "sell_markets_for_symbol"):
            try:
                return self._data.sell_markets_for_symbol(symbol)
            except DataLayerError:
                return []
        return []

    def _mining_config_from_ui(self) -> MiningConfig:
        s = self._settings
        mj = int(self.mining_max_jumps_spin.value())
        sd = float(self.mining_sell_dist_spin.value())
        scope = self.mining_sell_scope_combo.currentData()
        sell_sys = (self.mining_anchor_combo.currentText().strip()
                    if scope == "anchor_system" else None) or None
        return MiningConfig(
            cargo_max_t=float(self.mining_cargo_spin.value()),
            yield_t_per_h=float(self.mining_yield_spin.value()),
            t_jump_min=float(s.t_jump_min), t_intra_min=float(s.t_intra_min),
            t_dock_min=float(s.t_dock_min), jump_range_ly=effective_jump_range_ly(s),
            max_sell_jumps=(mj if mj > 0 else None),
            max_sell_dist_ly=(sd if sd > 0 else None),
            sell_system_name=sell_sys)

    def run_mining_search(self, refresh: bool = False):
        if self._mining_running:
            self.mining_status_label.setText("Поиск мест добычи уже выполняется — подождите.")
            return
        anchor = self.mining_anchor_combo.currentText().strip()
        if not anchor:
            self.mining_status_label.setText("Укажите систему-точку отсчёта.")
            return
        mineral = self.mining_mineral_combo.currentData()
        if mineral is None:
            txt = self.mining_mineral_combo.currentText().strip()
            # индекс 0 — пункт «Любой минерал»: для него фильтр пустой
            mineral = None if self.mining_mineral_combo.currentIndex() == 0 else (txt or None)
        ring_type = self.mining_ring_type_combo.currentData()
        reserves = self.mining_reserves_combo.currentData()
        radius = float(self.mining_radius_spin.value())
        self._mining_running = True
        self.mining_search_btn.setEnabled(False)
        self.mining_force_btn.setEnabled(False)
        self._activity_start(
            "mining",
            "Запрос сканов колец «%s» (r=%g ly)… оценка ~1 мин"
            % (anchor, radius))
        self.mining_status_label.setText(
            "Запрашиваю сканы колец Spansh через sync-модуль (точка «%s», радиус "
            "%g ly)%s. Если кэш этих параметров свежий — сеть не вызывается…"
            % (anchor, radius, " [принудительное обновление]" if refresh else ""))
        worker = MiningWorker(anchor, radius, mineral, ring_type, reserves,
                              refresh=refresh,
                              only_system=self.mining_only_system_chk.isChecked())
        worker.finished.connect(self._on_mining_finished)
        self._active_workers.append(worker)
        worker.finished.connect(lambda *a: self._active_workers.remove(worker))
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().start(worker)

    def _on_mining_finished(self, result: dict):
        self._activity_finish("mining")
        self._mining_running = False
        self.mining_search_btn.setEnabled(True)
        self.mining_force_btn.setEnabled(True)
        status = (result or {}).get("status", "error")
        if status == "error" or not result.get("data"):
            self._mining_offers = []
            self.mining_table.setRowCount(0)
            self.mining_status_label.setText(
                "Ошибка получения сканов колец: %s"
                % ((result or {}).get("detail") or "неизвестная ошибка")[:400])
            return
        data = result["data"]
        self._mining_meta = data.get("meta") or {}
        # Якорь обязан быть определён ДО расчёта RES: раньше строка
        # only_system_name=(anchor if only_sys else None) брала необъявленную
        # переменную и при включённой галочке падала с NameError ДО обновления
        # таблицы — на экране оставались старые строки с чужими системами.
        anchor = str(self._mining_meta.get("anchor")
                     or self.mining_anchor_combo.currentText() or "").strip()
        mineral = self.mining_mineral_combo.currentData()
        if mineral is None and self.mining_mineral_combo.currentIndex() != 0:
            mineral = self.mining_mineral_combo.currentText().strip() or None
        cfg = self._mining_config_from_ui()
        self._mining_last_cfg = cfg
        self._mining_last_sites = list(data.get("sites") or [])
        offers, stats = evaluate_sites(
            self._mining_last_sites, cfg,
            self._mining_symbol_lookup, self._mining_market_lookup)
        # Точки Resource Extraction Site (RES) из вашего журнала FSS (не кольца!)
        res_offers, rstats = [], {"offers": 0}
        if self.mining_include_res_chk.isChecked():
            res_all = game_session.read_res_sites()
            acoords = (self._mining_meta or {}).get("anchor_coords") or {}
            origin_xyz = (float(acoords["x"]), float(acoords["y"]), float(acoords["z"])) \
                if all(isinstance(acoords.get(k), (int, float)) for k in ("x", "y", "z")) else None
            only_sys = self.mining_only_system_chk.isChecked()
            cand_min = [val for _label, val in MINING_MINERALS if val]
            res_offers, rstats = evaluate_res_sites(
                res_all, cfg, mineral, cand_min,
                self._mining_symbol_lookup, self._mining_market_lookup,
                origin_coords=origin_xyz,
                max_dist_ly=(None if only_sys else float(self.mining_radius_spin.value())),
                only_system_name=(anchor if only_sys else None))

        self._mining_offers = list(offers) + list(res_offers)
        try:
            ring_conf = game_session.read_scanned_ring_confirmations()
        except Exception:  # noqa: BLE001
            ring_conf = {}
        for _o in self._mining_offers:
            if not getattr(_o, "is_res", False) and ring_conf:
                _o.player_scanned_at = ring_conf.get(_o.ring_name)
        self._sort_mining_offers()
        self._populate_mining_results()
        src_word = ("объекты колец прочитаны из локальной БД-кэша local_cache.db (без сети)"
                    if status == "cache_hit"
                    else "кольца скачаны через сеть из Spansh и сохранены в базе local_cache.db")
        anchor_txt = (self._mining_meta.get("anchor")
                      or self.mining_anchor_combo.currentText().strip() or "?")
        only_sys_txt = ("только система «%s»" % anchor_txt
                        if self.mining_only_system_chk.isChecked()
                        else "радиус %g ly вокруг «%s»" % (
                            float(self.mining_radius_spin.value()), anchor_txt))
        miner_txt = (mineral if mineral else "любой минерал (лучший по CR/ч из сигналов кольца)")

        if stats["input_sites"] == 0 and not res_offers:
            extra_hint = (" Попробуйте снять галочку «Скан колец только в текущей системе» "
                          "(поиск в соседних системах), сменить минерал на «Любой минерал», "
                          "ослабить фильтры типа кольца/запасов или увеличить радиус."
                          if self.mining_only_system_chk.isChecked() else
                          " Попробуйте увеличить радиус или сменить фильтр минерала/типа.")
            self.mining_status_label.setText(
                "По сканам колец Spansh (%s) в источнике не найдено отсканированных колец "
                "с сигналами (%s, минерал: %s). Если в самой системе вам в игре видны "
                "«Место добычи ресурсов» — это точки Resource Extraction Site, их ищет "
                "галочка учёта RES из журнала (сейчас %s). Проверка цен сбыта из БД "
                "не понадобилась: 0 кандидатов-объектов.%s"
                % (src_word, only_sys_txt, miner_txt,
                   ("включена, но таких сигналов в журнале для этого охвата не найдено"
                    if self.mining_include_res_chk.isChecked() else "выключена"),
                   extra_hint))
            return

        sell_filter_note = ""
        if not offers and stats["input_sites"] > 0 and stats["no_local_market"] > 0:
            sell_filter_note = (
                " Кольца с сигналами найдены (%d шт.), но сбыт не подобран: проверьте "
                "фильтры «Макс. удалённость сбыта» / «Макс. прыжков до сбыта» и поле "
                "«Система рынка сбыта» (у вас %s). Поставьте «Любая система» или увеличьте "
                "пределы, либо синхронизируйте цены станций около мест добычи."
                % (stats["input_sites"],
                   ("стоит «Только текущая система»" if cfg.sell_system_name else
                    ("стоит ограничение %g ly" % cfg.max_sell_dist_ly)
                    if cfg.max_sell_dist_ly is not None else "в пределах заданных прыжков/БД")))
        mineral_note = ""
        if mineral is None and offers:
            chosen_names = sorted({o.target_mineral for o in offers})[:5]
            mineral_note = (" Для «Любого минерала» на каждом кольце выбран минерал с "
                            "лучшим CR/ч из его сигналов (напр. %s)." % ", ".join(chosen_names))

        self.mining_status_label.setText(
            "Места добычи: строк в таблице — %d (мест с кольцами от Spansh — %d; точек RES "
            "«Место добычи ресурсов» из вашего журнала FSS — %d). Источник колец: %s. "
            "Охват: %s; минерал: %s. От источника получено колец-кандидатов: %d (отсев: "
            "символ не найден — %d, рынок сбыта не подошёл в локальной БД/лимитах — %d). "
            "Дата сканов/снимка БД: %s. Цены сбыта — только из локальной базы данных.%s%s"
            % (len(self._mining_offers), len(offers), len(res_offers),
               src_word, only_sys_txt, miner_txt, stats["input_sites"],
               stats["unmapped_symbol"], stats["no_local_market"],
               self._mining_meta.get("generated_at") or "—",
               mineral_note, sell_filter_note))

    def _mining_sort_key(self, o):
        col = self._mining_sort_col
        rmap = {"Pristine": 0, "Common": 1, "Low": 2, "Depleted": 3}
        keys = {
            0: o.system_name.lower(), 1: o.ring_name.lower(), 2: o.distance_ly,
            3: rmap.get(o.reserve_level, 9), 4: o.hotspot_count or 0,
            5: o.sell_price, 6: o.sell_station_name.lower(), 7: o.time_min,
            8: o.cr_per_h, 9: o.signals_updated_at or "",
            10: (o.target_mineral or "").lower(),  # N1-4: колонка «Минерал»
        }
        return keys.get(col, o.cr_per_h)

    def _sort_mining_offers(self):
        self._mining_offers.sort(key=self._mining_sort_key,
                                 reverse=(self._mining_sort_order == Qt.DescendingOrder))

    def _on_mining_header_clicked(self, col: int):
        if col == self._mining_sort_col:
            self._mining_sort_order = (
                Qt.AscendingOrder if self._mining_sort_order == Qt.DescendingOrder
                else Qt.DescendingOrder)
        else:
            self._mining_sort_col = col
            self._mining_sort_order = (Qt.AscendingOrder
                                       if col in (0, 1, 3, 6, 9, 10)
                                       else Qt.DescendingOrder)
        self._sort_mining_offers()
        self._populate_mining_results()

    def _populate_mining_results(self):
        self.mining_table.setRowCount(len(self._mining_offers))
        # N1-4 (06B волна 3): режим «Любой минерал» — имя в строке выбрано
        # программой (лучший CR/ч из сигналов кольца) — сноска в тултипе
        any_mineral = self.mining_mineral_combo.currentIndex() == 0
        for row, o in enumerate(self._mining_offers):
            ring_cell = o.ring_name if getattr(o, "is_res", False) else "%s (%s)" % (o.ring_name, o.ring_type)
            # N4-10 (06B волна 3): «Дата сканов / цен» — две подстроки с
            # явными источниками (скан кольца / цена рынка сбыта)
            scan_txt = ("Скан кольца: %s (TTL 24 ч)" % fmt_data_date(o.signals_updated_at)
                        if o.signals_updated_at else "Скан кольца: —")
            price_txt = ("Цена рынка сбыта: %s" % fmt_data_date(o.price_data_date)
                         if o.price_data_date else "Цена рынка сбыта: —")
            vals = (
                o.system_name, ring_cell, "%.1f" % o.distance_ly,
                o.reserve_level,
                (str(o.hotspot_count) if o.hotspot_count is not None else "—"),
                "{:,}".format(o.sell_price).replace(",", " "),
                "%s (%s)" % (o.sell_station_name, o.sell_system_name),
                "%.1f" % o.time_min,
                "{:,.0f}".format(o.cr_per_h).replace(",", " "),
                "%s; %s" % (scan_txt, price_txt),
                o.target_mineral or "—",
            )
            for col, text in enumerate(vals):
                item = QTableWidgetItem(text)
                if col == 1:
                    if getattr(o, "is_res", False):
                        item.setToolTip("Точка Resource Extraction Site (RES, не планетарное "
                                        "кольцо): «%s» в системе %s — обнаружена вашим FSS "
                                        "в журнале игры %s. Состав астероидов точки журнал не хранит."
                                        % (o.ring_name, o.system_name, o.signals_updated_at or "—"))
                    else:
                        item.setToolTip("Кольцо: %s; планета/тело: %s (%s)" % (
                            o.ring_name, o.planet_name, o.ring_type))
                elif col == 5 or col == 6:
                    item.setToolTip("Рынок сбыта: станция «%s», система «%s» — цены "
                                    "из локальной БД на %s" % (
                                        o.sell_station_name, o.sell_system_name,
                                        o.price_data_date or "—"))
                elif col == 9:
                    # N4-10: полная дата обоих источников + единый язык возраста
                    item.setToolTip("%s\n%s\n%s" % (
                        scan_txt, price_txt,
                        "%s %s" % (AGE_TIP_DOWNLOAD, AGE_TIP_MARKET)))
                elif col == 10:
                    # N1-4: assumed-имя — пометка «выбран автоматически»
                    if any_mineral:
                        item.setToolTip(
                            "«%s» — выбран автоматически (лучший CR/ч из сигналов "
                            "этого кольца) в режиме «Любой минерал»."
                            % (o.target_mineral or "—"))
                    else:
                        item.setToolTip("Минерал, под который посчитан сбыт: «%s»"
                                        % (o.target_mineral or "—"))
                elif col in (0, 2, 3, 4, 7, 8):
                    # Этап 08 (U1-1): остальные колонки добычи — полный текст
                    # в тултипе (элидирование в узких колонках)
                    item.setToolTip(text)
                self.mining_table.setItem(row, col, item)
        # Пункт 14 (волна 4): минералы добычи — источник комбо «Продать товар»
        self._refresh_sell_commodities()

    def _open_mining_details(self, row: int):
        if row < 0 or row >= len(self._mining_offers):
            return
        o = self._mining_offers[row]
        attr = ("событие FSSSignalDiscovered вашего журнала игры (точка RES из сканера системы); "
                "цены сбыта — локальная база данных проекта"
                if getattr(o, "is_res", False)
                else "Spansh (spansh.co.uk) — сканы колец; цены — локальная БД проекта")
        text = mining_offer_details_text(o, self._mining_last_cfg,
                                         attribution=attr)
        # 06B волна 3 (пункт 1, F-MI-3): диалог деталей С КНОПКОЙ-МОСТОМ
        # «Продать найденный минерал» (app/mining_trade_bridge)
        dlg = QDialog(self)
        dlg.setWindowTitle("Детали места добычи — %s" % o.ring_name)
        layout = QVBoxLayout(dlg)
        # Этап 08 (U5-4): единый хелпер текстовых блоков диалогов
        edit = _styled_text_edit(dlg, "miningDetailsEdit")
        edit.setReadOnly(True)
        edit.setFont(QFont("Consolas"))
        edit.setPlainText(text)
        edit.setMinimumWidth(640)
        edit.document().setDocumentMargin(6)
        layout.addWidget(edit)
        btns = QHBoxLayout()
        btns.addStretch()
        sell_btn = QPushButton("Продать найденный минерал")
        sell_btn.setToolTip(
            "Мост в «Поиск контрактов»: переносит товар, систему сбыта и "
            "точку отсчёта (позиция из журнала) — готовый сбыт вместо ручного "
            "переноса цифр. Числа сбыта (цена, ly, прыжки, CR/ч) — как в "
            "таблице добычи. Если сбыта нет — честное сообщение БЕЗ перехода.")
        sell_btn.clicked.connect(lambda: self._mine_sell_bridge(o, dlg))
        btns.addWidget(sell_btn)
        close_btn = _dialog_close_btn(dlg)
        close_btn.setToolTip("Закрыть окно деталей места добычи.")
        close_btn.clicked.connect(dlg.accept)
        btns.addWidget(close_btn)
        layout.addLayout(btns)
        dlg.exec()

    def _mine_sell_bridge(self, o, dlg):
        """06B волна 3 (пункт 1): «Продать найденный минерал» — предзаполнение
        блока «От текущей точки» (товар/сбыт — в заметку выдачи, точка
        отсчёта — якорь из позиции журнала). !ok → честное сообщение без
        перехода; anchor_available=False → переход БЕЗ якоря с предупреждением
        (якорь не трогаем)."""
        pre = mining_trade_bridge.prefill_from_journal(o)
        if not pre.get("ok"):
            QMessageBox.warning(
                self, "Продажа найденного минерала",
                pre.get("message")
                or "Предзаполнение недоступно: данных сбыта нет.")
            return
        dlg.accept()
        anchor = pre.get("anchor") or None
        if pre.get("anchor_available") and anchor:
            was = self._loading_filters
            self._loading_filters = True
            try:
                self.region_anchor_combo.setCurrentText(
                    str(anchor.get("system") or ""))
            finally:
                self._loading_filters = was
        note = ("Мост «добыть → продать»: товар «%s» → сбыт %s%s: %s CR/т, %s "
                "CR/ч; перелёт %g ly (~%d прыжков в одну сторону). "
                % (pre.get("commodity"), pre.get("sell_system"),
                   (", станция «%s»" % pre["sell_station"])
                   if pre.get("sell_station") else "",
                   pre.get("sell_price_cr", 0),
                   pre.get("cr_per_h", 0.0),
                   pre.get("sell_distance_ly", 0.0),
                   pre.get("sell_jumps", 0)))
        if pre.get("anchor_available") and anchor:
            note += ("Точка отсчёта — позиция из журнала: %s%s. Нажмите "
                     "«Лучшие контракты отсюда» — в выдаче ищите этот товар "
                     "(фильтра по товару в блоке нет — цифры сбыта выше точные)."
                     % (anchor.get("system"),
                        (" (станция %s)" % anchor["station"])
                        if anchor.get("station") else ""))
        else:
            note += ("ПРЕДУПРЕЖДЕНИЕ: позиция из журнала не прочитана — "
                     "якорь НЕ изменён (%s). Поставьте систему сбыта/свою "
                     "систему в «Система-якорь» вручную или кнопкой «Из игры»."
                     % (self.region_anchor_combo.currentText() or "—"))
        self.region_note_label.setText(note)
        self.region_note_label.setVisible(True)
        # Переключение на вкладку «Поиск контрактов»; блок «От текущей
        # точки» видим — режим радиокнопки «От текущей точки» (это UI-режим
        # вкладки, НЕ режим экономики; автосмены режима экономики нет)
        if not self.search_mode_region_rb.isChecked():
            self.search_mode_region_rb.setChecked(True)
        self.tabs.setCurrentWidget(self.search_tab)
        self.region_tray_message.emit("Мост «добыть → продать найденный минерал»",
                                      str(pre.get("message") or note))

    def _open_selected_mining_details(self):
        row = self.mining_table.currentRow()
        if row < 0 and self._mining_offers:
            row = 0
        self._open_mining_details(row)

    # ------------------------------------------------------------------ misc

    def showEvent(self, event):
        super().showEvent(event)
        if not self._initial_done:
            self._initial_done = True
            if self._data is not None:
                self.run_search()

    def closeEvent(self, event):
        """Запрос пользователя 2026-12-28: крестик при settings.close_to_tray
        и доступном системном трее сворачивает помощника в трей вместо
        выхода (выход — «Выход» в меню трея). Иначе — обычное закрытие с
        очисткой (таймеры, размеры, слой данных)."""
        if (bool(getattr(self._settings, "close_to_tray", True))
                and QSystemTrayIcon.isSystemTrayAvailable()):
            event.ignore()
            self.hide()
            log.info("Окно свёрнуто в трей (close_to_tray)")
            self.region_tray_message.emit(
                "Свёрнуто в трей",
                "Помощник работает в трее: двойной клик по значку или "
                "«Поиск контрактов» в меню вернут окно. Выход — «Выход» в "
                "меню трея.")
            return
        # Страховка U1 (вердикт 06 §4.3): в ветке ОБЫЧНОГО закрытия оверлей
        # скрыт ДО очистки и super() — видимый Tool-оверлей считается
        # «последним видимым окном» и удержал бы процесс живым после закрытия
        # главного окна без трея. Ветка сворачивания в трей (выше) оверлей
        # НЕ трогает.
        overlay = getattr(self, "_overlay", None)
        if overlay is not None:
            try:
                overlay.hide_overlay()
            except RuntimeError:
                pass
        self._bg_timer.stop()
        if hasattr(self, "_journal_timer"):
            self._journal_timer.stop()
        self._save_layout_silent()
        if self._data is not None and hasattr(self._data, "close"):
            try:
                self._data.close()
            except Exception:  # noqa: BLE001
                pass
        log.info("Окно закрыто")
        super().closeEvent(event)