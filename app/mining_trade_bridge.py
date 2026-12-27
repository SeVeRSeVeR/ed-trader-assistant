"""app/mining_trade_bridge.py — мост «добыть -> продать найденный минерал»
(06B волна 2A, пункт 1; закрывает F-MI-3).

Сценарий: игрок нашёл место добычи (вкладка «Добыча», диалог деталей места) и
нажимает «Продать найденный минерал». Вместо ручного переноса цифр строится
предзаполнение вкладки «Поиск контрактов» (блок «От текущей точки»): товар,
система сбыта из MiningOffer (кэш сканов колец mining_rings + цены ed.db) и
точка отсчёта — ПОЗИЦИЯ ИЗ ЖУРНАЛА (journal_tracker.read_current_location),
НЕ комбо настроек (требование пункта (и) карточки).

Чистый построитель build_sell_prefill(offer, anchor): без Qt, без сети, без
записи. Пустой сбыт (нет системы сбыта / нет цены / нет товара) -> честное
сообщение ok=False БЕЗ перехода. Точка отсчёта передаётся вызывающей
стороной; удобная обёртка prefill_from_journal читает позицию из журнала
(journal_dir для тестов — временный каталог).

Числа сбыта (sell_price/sell_distance_ly/sell_jumps/cr_per_h) несутся из
MiningOffer как есть — этот модуль их НЕ пересчитывает (машину обратного
сбыта run_cargo_sell и расчёт cr_per_h не дублирует).
"""
from __future__ import annotations

from app import journal_tracker


def anchor_from_journal(journal_dir=None) -> dict | None:
    """Точка отсчёта = текущая позиция из игрового журнала (журнал игрока или
    каталог journal_dir). None — журнал недоступен/позиция не найдена."""
    return journal_tracker.read_current_location(journal_dir)


def build_sell_prefill(offer, anchor=None) -> dict:
    """Построитель предзаполнения «Продать найденный минерал».

    offer — MiningOffer (app/mining_engine.py); anchor — позиция из журнала
    (dict формата journal_tracker.read_current_location: system/station/
    docked/timestamp/journal_file) или None.

    Возвращает словарь:
      ok=True  (сбыт есть, можно переходить):
        commodity          — название минерала (товар для поиска контрактов)
        commodity_symbol   — символ товара (FDEV) или None
        sell_system        — система сбыта
        sell_station       — станция сбыта или None
        sell_price_cr      — цена сбыта, CR/ед.
        sell_distance_ly   — перелёт кольцо -> рынок, ly
        sell_jumps         — прыжков в одну сторону до рынка
        cr_per_h           — доход цикла, CR/ч (из MiningOffer, без пересчёта)
        anchor             — позиция из журнала (или None)
        anchor_available   — bool: есть ли точка отсчёта
        message            — человекочитаемый итог
      ok=False (пустой сбыт — переход НЕ выполнять):
        message            — честное объяснение, почему сбыта нет.
    """
    if offer is None:
        raise ValueError("offer обязателен (MiningOffer)")
    commodity = str(getattr(offer, "target_mineral", "") or "").strip()
    sell_system = str(getattr(offer, "sell_system_name", "") or "").strip()
    sell_price = getattr(offer, "sell_price", None)
    price_ok = isinstance(sell_price, (int, float)) \
        and not isinstance(sell_price, bool) and sell_price > 0

    if not commodity or not sell_system or not price_ok:
        reasons = []
        if not commodity:
            reasons.append("минерал не определён")
        if not sell_system:
            reasons.append("система сбыта не найдена")
        if not price_ok:
            reasons.append("цена сбыта отсутствует")
        return {
            "ok": False,
            "commodity": commodity or None,
            "commodity_symbol": None,
            "sell_system": sell_system or None,
            "sell_station": None,
            "anchor": anchor if isinstance(anchor, dict) else None,
            "anchor_available": isinstance(anchor, dict),
            "message": ("Продажа найденного минерала невозможна: %s. "
                        "Переход к поиску контрактов не выполняется."
                        % "; ".join(reasons)),
        }

    anchor = anchor if isinstance(anchor, dict) else None
    if anchor is not None:
        anchor_txt = "точка отсчёта — позиция из журнала (%s%s)" % (
            anchor.get("system") or "система неизвестна",
            ", станция %s" % anchor["station"] if anchor.get("station") else "")
    else:
        anchor_txt = ("точка отсчёта недоступна: позиция из журнала не "
                      "прочитана (журнал пуст или недоступен)")
    message = ("Предзаполнение готово: товар «%s», сбыт %s (%s, %s CR/ед, "
               "%s CR/ч); %s."
               % (commodity, sell_system,
                  getattr(offer, "sell_station_name", "") or "станция не указана",
                  int(sell_price),
                  ("%.0f" % float(getattr(offer, "cr_per_h", 0.0) or 0.0)),
                  anchor_txt))
    return {
        "ok": True,
        "commodity": commodity,
        "commodity_symbol": str(getattr(offer, "symbol", "") or "").strip() or None,
        "sell_system": sell_system,
        "sell_station": str(getattr(offer, "sell_station_name", "") or "").strip() or None,
        "sell_price_cr": int(sell_price),
        "sell_distance_ly": float(getattr(offer, "sell_distance_ly", 0.0) or 0.0),
        "sell_jumps": int(getattr(offer, "sell_jumps", 0) or 0),
        "cr_per_h": float(getattr(offer, "cr_per_h", 0.0) or 0.0),
        "anchor": anchor,
        "anchor_available": anchor is not None,
        "message": message,
    }


def prefill_from_journal(offer, journal_dir=None) -> dict:
    """build_sell_prefill с точкой отсчёта из журнала: позиция читается через
    journal_tracker.read_current_location (журнал игрока или каталог
    journal_dir). Точка отсчёта — ТОЛЬКО журнал, не комбо настроек."""
    return build_sell_prefill(offer, anchor=anchor_from_journal(journal_dir))