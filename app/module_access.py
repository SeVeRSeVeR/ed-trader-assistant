"""app/module_access.py — чистая классификация доступа к модулю и валюты покупки
(заказ W1-J2, instructions/2027-01-02-fit-tiers/NIGHT-GOAL-INSTRUCTION.md §4.2).

Без Qt, без сети, без записи в БД: только разбор переданного словаря модуля
(поля `cost`, `extra`/`extra_json`, `symbol`, `name`, `rating`, `entitlement`,
`ship_restriction`/`ship`, `merc_coins_price`).

Валюты и доступ (факты подтверждены до задания, §4.2):
- `BuyMercCoinsPrice` в Outfitting.json (схема EDDN outfitting-v3.0) — цена в
  MERC COINS, а не ARX; преинженерные модули каталога (`preEngineered`) имеют
  `availability` ('MercCoin'/'CG') и `mercCoin` (300–950).
- `entitlement == 'removed'` — модуль снят с продажи; базовый код планетарных
  посадок ELITE_HORIZONS_V_PLANETARY_LANDINGS запретом покупки за CR НЕ является.
- Powerplay-модули требуют условий державы; `ship`/ship_restriction — ограничение
  применимости корабля, а не запрет цены в CR.

Поведение для RESTRICTED_SHIP (задокументировано по DOD п.4.1): ограничение
корпуса НЕ делает модуль «не за CR» — `is_cr_only_eligible=True`, а фильтрация
«подходит ли корпусу» остаётся отдельным слот/корабельным фильтром вызывающей
стороны (флаг явного запрета чужих корпусов здесь не выводится).
"""
from __future__ import annotations

import json

KIND_CR = "CR"
KIND_MERCOIN = "MERCOIN"
KIND_CG = "CG"
KIND_POWERPLAY = "POWERPLAY"
KIND_REMOVED = "REMOVED"
KIND_RESTRICTED_SHIP = "RESTRICTED_SHIP"

KINDS = (KIND_CR, KIND_MERCOIN, KIND_CG, KIND_POWERPLAY, KIND_REMOVED,
         KIND_RESTRICTED_SHIP)

_KIND_LABELS_RU = {
    KIND_CR: "за кредиты",
    KIND_MERCOIN: "за Merc Coins",
    KIND_CG: "награда Community Goal — в витрине за CR обычно нет",
    KIND_POWERPLAY: "Powerplay (нужны условия державы)",
    KIND_REMOVED: "снят с продажи",
    KIND_RESTRICTED_SHIP: "только для конкретного корабля — проверьте применимость",
}

PLACEHOLDER_SYMBOL = "hpt_missing_utility"
_UNRECOGNISED_PREFIXES = ("unrecognised", "unrecognized")


def _pos_num(v):
    """Целое число > 0 или None (bool и отрицательные/нечисловые — не цена)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return int(v) if v > 0 else None


def _parse_extra(mod: dict) -> dict:
    ex = mod.get("extra")
    if ex is None:
        ex = mod.get("extra_json")
    if isinstance(ex, str):
        try:
            ex = json.loads(ex)
        except (ValueError, TypeError):
            ex = None
    return ex if isinstance(ex, dict) else {}


def is_placeholder_module(mod: dict) -> bool:
    """Плейсхолдер каталога: символ Hpt_Missing_Utility, имя «Unrecognised...»
    или рейтинг Z (явный last-resort). Флаг НЕзависим от kind."""
    sym_l = str(mod.get("symbol") or "").strip().lower()
    name_l = str(mod.get("name") or "").strip().lower()
    rating_s = str(mod.get("rating") or "").strip().upper()
    if sym_l == PLACEHOLDER_SYMBOL:
        return True
    if any(name_l.startswith(p) for p in _UNRECOGNISED_PREFIXES):
        return True
    return rating_s == "Z"


def classify_module(mod: dict) -> dict:
    """Классификация доступа/валюты модуля.

    Возвращает словарь:
    - kind: 'CR' | 'MERCOIN' | 'CG' | 'POWERPLAY' | 'REMOVED' | 'RESTRICTED_SHIP';
    - merc_coins: число Merc Coins (extra.mercCoin или переданный
      merc_coins_price, если известно и > 0), иначе None;
    - is_placeholder: bool (флаг отдельно от kind);
    - is_cr_only_eligible: True только если модуль покупается за CR без
      обязательной спецвалюты/особого доступа (не REMOVED, не плейсхолдер;
      RESTRICTED_SHIP с любым кораблём — True, совместимость корпусов проверяет
      отдельный фильтр);
    - label_ru: короткая человеческая подпись доступа;
    - reasons: кортеж строк-обоснований (отладка/тексты).
    """
    if not isinstance(mod, dict):
        mod = {}
    ex = _parse_extra(mod)
    reasons: list[str] = []

    is_placeholder = is_placeholder_module(mod)

    pre = ex.get("preEngineered")
    availability = ""
    if isinstance(pre, dict):
        availability = str(pre.get("availability") or "").strip().lower()
    # mercCoin встречается внутри preEngineered (ed.db) и на верхнем уровне extra
    merc_coin_v = _pos_num(pre.get("mercCoin")) if isinstance(pre, dict) else None
    if merc_coin_v is None:
        merc_coin_v = _pos_num(ex.get("mercCoin"))
    merc_price_v = _pos_num(mod.get("merc_coins_price"))
    # значение EDDN — "MercCoin"; .lower() даёт "merccoin" (две «c»)
    if availability == "merccoin":
        reasons.append("preEngineered.availability=MercCoin")
    if merc_coin_v is not None:
        reasons.append("каталожный mercCoin=%d" % merc_coin_v)
    if merc_price_v is not None:
        reasons.append("цена станции в Merc Coins=%d" % merc_price_v)

    ent_l = str(mod.get("entitlement") or "").strip().lower()
    removed = ent_l == "removed" or bool(mod.get("removed"))
    if removed:
        reasons.append("entitlement=removed (снято с продажи)")

    powerplay = bool(ex.get("powerplay") or ex.get("pp"))
    if powerplay:
        reasons.append("признак Powerplay в extra_json")

    ship_v = mod.get("ship_restriction") or ex.get("ship")
    ship_restricted = bool(isinstance(ship_v, str) and ship_v.strip()) or bool(ship_v)
    if ship_restricted:
        reasons.append("ограничение корабля (ship/ship_restriction)")

    merc_coins = merc_coin_v if merc_coin_v is not None else merc_price_v

    is_merc = availability == "merccoin" or merc_coin_v is not None \
        or merc_price_v is not None
    if is_merc:
        kind = KIND_MERCOIN
    elif availability == "cg":
        kind = KIND_CG
        reasons.append("preEngineered.availability=CG")
    elif removed:
        kind = KIND_REMOVED
    elif powerplay:
        kind = KIND_POWERPLAY
    elif ship_restricted:
        kind = KIND_RESTRICTED_SHIP
    else:
        kind = KIND_CR

    # Приоритет определения kind: валюта (Merc/CG) > removed > powerplay >
    # корабельное ограничение > CR. merc_coins может остаться None, если цена
    # в Merc Coins известна не всегда (availability без числа mercCoin).

    is_cr_only = (not is_placeholder) and kind in (KIND_CR, KIND_RESTRICTED_SHIP)
    label = _KIND_LABELS_RU.get(kind, _KIND_LABELS_RU[KIND_CR])
    return {
        "kind": kind,
        "merc_coins": merc_coins,
        "is_placeholder": is_placeholder,
        "is_cr_only_eligible": is_cr_only,
        "label_ru": label,
        "reasons": tuple(reasons),
    }


def resolve_legacy_arx_price(arc_price, *, catalog_merc_coins=None, mod=None) -> dict | None:
    """Хелпер совместимости со СТАРЫМ кэшем local_cache.db: прошлые версии
    equipment_engine писали BuyMercCoinsPrice в arc_price с price_kind='arx'
    («450 ARX») — это ошибка: BuyMercCoinsPrice по схеме EDDN есть цена в
    MERC COINS.

    Правила (DOD п.4.2):
    - если у модуля каталожный mercCoin == arc_price (или модуль вообще
      классифицируется как Merc Coins) — старая запись распознаётся как MERC
      COINS (значение = arc_price — фактически замеченная цена);
    - иначе старая запись БЕЗ доказанного источника ARX НЕ выводится как ARX:
      возвращается display='unverified' с пометкой «особый доступ — старую
      запись валюты перепроверьте» (цену особого доступа уточните в игре).

    Возвращает None, если arc_price не положительное число."""
    arc = _pos_num(arc_price)
    if arc is None:
        return None
    cat_merc = _pos_num(catalog_merc_coins)
    is_merc_mod = False
    if isinstance(mod, dict):
        try:
            is_merc_mod = classify_module(mod)["kind"] == KIND_MERCOIN
        except Exception:  # noqa: BLE001 — справочная классификация не роняет вывод
            is_merc_mod = False
    if cat_merc is not None or is_merc_mod:
        return {"display": "merc_coins", "merc_coins": arc,
                "note": None}
    return {"display": "unverified", "merc_coins": None,
            "note": "особый доступ — старую запись валюты перепроверьте "
                    "(цену особого доступа уточните в игре)"}