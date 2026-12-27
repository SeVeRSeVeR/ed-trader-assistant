"""app/fit_compare.py — сравнение ДВУХ сборок/кораблей бок-о-бок (06B волна 5B,
пункт 16; консенсус-карточка № 16 в
instructions/2026-12-28/reports/06-functional-consensus.md, N3-3 = N5-5, P2).

Чистые вычисления поверх СУЩЕСТВУЮЩИХ движков (только импорт, они не меняются):
- fit_engine.build_fit + fit_engine.compute_power_stats — раскладка фита,
  энергобаланс и масса (мощность/баланс, сухая масса);
- jump_range.compute_jump_range — дальность прыжка [ОЦЕНКА] (масса фита —
  mass_override_t; бустеры/SCO не моделируются — честная оговорка в note);
- fit_cost.compute_fit_cost — каталожная цена комплекта (не станционные цены).
Живучесть [ОЦЕНКА] — аддитивное правило карточки живучести window.py (GAP-2/D7):
броня = ships.base_armour + Σ extra_json.hullreinforcement fitted-модулей;
бустеры щита = Σ extra_json.shieldboost (в note строки). Синтетические
коэффициенты НЕ вводятся (те же правила, что и в существующей карточке).

Строка «что выигрывает B» — суммарные дельты показателей с ОБЯЗАТЕЛЬНОЙ оговоркой:
это сравнение каталожных показателей, а не метамодель и не боевая/торговая
симуляция; расчётные величины помечены [ОЦЕНКА].

Вход (spec_a / spec_b) — dict:
    {"preset": <ключ fit_engine.PRESETS>,
     "ship": <id/имя корабля в ed.db ships ИЛИ dict корабля>,
     "positions": <опц. готовый список позиций fit_engine — иначе build_fit>,
     "pp_rating": <опц., по умолчанию "A">,
     "include_keys": <опц. set ключей пресета>,
     "fill_cargo": <опц. bool>}
Выход: FitComparison(rows, winner_text, warnings) + format_comparison_text(cmp).

Контракт модуля: без Qt и без сети; IO — только чтение ed.db (mode=ro через
DataLayer/fit_cost) и локальных data/coriolis (jump_range).
"""
from __future__ import annotations

from dataclasses import dataclass

from app import fit_cost, fit_engine, jump_range
from app.data_layer import DataLayer

# Направление «лучше» для каждой метрики: +1 — больше лучше, -1 — меньше лучше.
_BETTER = {
    "power": +1,       # энергобаланс (MW): запас больше — лучше
    "mass": -1,        # сухая масса (т): меньше — лучше
    "cargo": +1,       # трюм (т): больше — лучше
    "jump": +1,        # дальность прыжка (sv): больше — лучше
    "price": -1,       # каталожная цена (CR): меньше — лучше
    "armor": +1,       # живучесть (броня+усиление): больше — лучше
}
_METRIC_LABELS = {
    "power": "Мощность / баланс [ОЦЕНКА]",
    "mass": "Сухая масса [ОЦЕНКА]",
    "cargo": "Трюм (добавлено модулями)",
    "jump": "Прыжок [ОЦЕНКА]",
    "price": "Каталожная цена",
    "armor": "Живучесть [ОЦЕНКА]",
}
_ROW_ORDER = ("power", "mass", "cargo", "jump", "price", "armor")
_DIGITS = {"power": 3, "mass": 2, "cargo": 2, "jump": 1, "price": 0, "armor": 1}
_EPS = 1e-9


@dataclass(frozen=True)
class FitComparison:
    """Результат сравнения двух сборок.

    rows — [(metric_key, a, b, delta, note)]: a/b — значения (float/None),
    delta = b - a (None, если хоть одна сторона без данных), note — единицы,
    источник и [ОЦЕНКА]-пометки. winner_text — строка «что выигрывает B/ A»
    с оговоркой «сравнение показателей, не метамодель». warnings — честные
    пропуски (нет данных по метрике/кораблю)."""
    rows: tuple
    winner_text: str
    warnings: tuple = ()


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _find_ship(catalog_ships: list, spec_ship):
    """Строка корабля каталога по id/имени/journal_symbol (регистронезависимо).
    None — не найден (честная ошибка вызывающей стороне)."""
    if isinstance(spec_ship, dict):
        return spec_ship
    key = str(spec_ship or "").strip().lower()
    if not key:
        return None
    for s in catalog_ships:
        if key in (str(s.get("id") or "").lower(),
                   str(s.get("name") or "").lower(),
                   str(s.get("journal_symbol") or "").lower()):
            return s
    return None


def _build_side(spec, side, catalog, warnings):
    """(fit, positions, ship_dict) одной стороны сравнения.

    spec без 'preset'/'ship' или с неизвестным пресетом/кораблём — ValueError
    с честным текстом (выдумывать фит нельзя). Готовые 'positions' принимаются
    как есть (build_fit не вызывается)."""
    if not isinstance(spec, dict):
        raise ValueError("описание сборки %s должно быть dict" % side)
    preset_key = spec.get("preset")
    ship_spec = spec.get("ship")
    if not preset_key or not fit_engine.PRESETS.get(preset_key):
        raise ValueError("сборка %s: неизвестный пресет %r (доступны: %s)"
                         % (side, preset_key, ", ".join(sorted(fit_engine.PRESETS))))
    if not ship_spec:
        raise ValueError("сборка %s: не задан корабль ('ship')" % side)
    ship = _find_ship(catalog["ships"], ship_spec)
    if ship is None:
        raise ValueError("сборка %s: корабль %r не найден в ed.db ships "
                         "(id/имя/journal_symbol)" % (side, ship_spec))
    if isinstance(ship, dict) and not (ship.get("optional_slots")
                                       or ship.get("hardpoints")
                                       or ship.get("utilities")):
        warnings.append("сборка %s: переданный dict корабля %r без данных слотов — "
                        "fit будет почти пустым (честно, слоты не выдумываются)"
                        % (side, ship.get("id") or ship.get("name")))

    positions = spec.get("positions")
    if isinstance(positions, list) and positions:
        fit = None
    else:
        positions = None
        fit = fit_engine.build_fit(
            preset_key, ship, catalog["modules"],
            include_keys=spec.get("include_keys"),
            fill_cargo=spec.get("fill_cargo"),
            pp_rating=str(spec.get("pp_rating") or "A"),
            core_modules=catalog.get("core_modules"),
            core_by_symbol=catalog.get("core_by_symbol"))
    return fit, positions, ship


def _power_metric(fit, positions, side, warnings):
    ps = (fit or {}).get("power_stats")
    if not ps:
        warnings.append("сборка %s: энергобаланс/масса не рассчитаны "
                        "(power_stats отсутствует)" % side)
        return None, None
    return ps.get("balance_mw"), ps.get("mass_total_t")


def _cargo_metric(fit, positions, side):
    if fit is not None:
        return fit.get("cargo_added_t")
    total = 0.0
    for p in positions or []:
        if isinstance(p, dict) and p.get("fitted", True):
            c = p.get("cargo_t")
            if _num(c):
                total += float(c)
    return round(total, 2)


def _jump_metric(fit, positions, ship, side, warnings):
    """Дальность прыжка [ОЦЕНКА]: корабль из ed.db резолвится в coriolis-каталог
    jump_range; масса фита (если рассчитана) — mass_override_t. Не резолвится —
    честная оговорка, число не выдумывается."""
    ps = (fit or {}).get("power_stats") or {}
    mass = ps.get("mass_total_t") if _num(ps.get("mass_total_t")) else None
    candidates = [ship.get("id"), ship.get("name"), ship.get("journal_symbol")]
    last_err = None
    for cand in candidates:
        if not cand:
            continue
        try:
            res = jump_range.compute_jump_range(str(cand), mass_override_t=mass)
            return float(res.jump_range_ly)
        except jump_range.JumpRangeError as e:
            last_err = e
    warnings.append("сборка %s: дальность прыжка не рассчитана (%s) — корабль не "
                    "резолвится в локальный каталог coriolis/jump_range" % (side, last_err))
    return None


def _price_metric(ship, positions, side, warnings):
    """Каталожная цена комплекта (корпус + модули, ed.db). None — цены нет."""
    result = fit_cost.compute_fit_cost(ship, positions or [])
    if result.total_fit_cr is None:
        warnings.append("сборка %s: полная каталожная цена не получена "
                        "(нет цены корпуса в ed.db ships)" % side)
        return None
    return float(result.total_fit_cr)


def _armor_metric(ship, positions, side, warnings):
    """Живучесть [ОЦЕНКА]: base_armour + сумма hullreinforcement (аддитивно,
    правило карточки живучести GAP-2/D7). Σ shieldboost возвращается для note."""
    base = ship.get("base_armour")
    base_f = float(base) if _num(base) else 0.0
    hr_sum = 0.0
    sb_sum = 0.0
    for p in positions or []:
        if not isinstance(p, dict) or not p.get("fitted", True):
            continue
        extra = (p.get("module") or {}).get("extra") or {}
        hr = extra.get("hullreinforcement")
        if _num(hr) and hr > 0:
            hr_sum += float(hr)
        sb = extra.get("shieldboost")
        if _num(sb) and sb > 0:
            sb_sum += float(sb)
    if not _num(base):
        warnings.append("сборка: у корабля %r base_armour отсутствует — живучесть "
                        "посчитана только по усилениям корпуса" % (ship.get("name") or "?"))
    return base_f + hr_sum, sb_sum


def _row(metric, a, b, note):
    delta = None
    if _num(a) and _num(b):
        delta = round(float(b) - float(a), _DIGITS.get(metric, 2))
    return (metric, a, b, delta, note)


def compare_fits(spec_a, spec_b, db_path=None) -> FitComparison:
    """Дельта-таблица двух сборок бок-о-бок (карточка 16). См. docstring модуля
    про формат spec_a/spec_b. Ошибки описания (неизвестный пресет/корабль) —
    ValueError с честным текстом; отсутствующие данные — None в строке +
    warning, а не выдуманное число."""
    warnings: list[str] = []
    catalog = DataLayer(db_path).get_equipment_catalog()

    fit_a, pos_a, ship_a = _build_side(spec_a, "A", catalog, warnings)
    fit_b, pos_b, ship_b = _build_side(spec_b, "B", catalog, warnings)
    bal_a, mass_a = _power_metric(fit_a, pos_a, "A", warnings)
    _bal_b, mass_b = _power_metric(fit_b, pos_b, "B", warnings)
    cargo_a = _cargo_metric(fit_a, pos_a, "A")
    cargo_b = _cargo_metric(fit_b, pos_b, "B")
    jump_a = _jump_metric(fit_a, pos_a, ship_a, "A", warnings)
    jump_b = _jump_metric(fit_b, pos_b, ship_b, "B", warnings)
    price_a = _price_metric(ship_a, pos_a if pos_a else (fit_a or {}).get("positions"), "A", warnings)
    price_b = _price_metric(ship_b, pos_b if pos_b else (fit_b or {}).get("positions"), "B", warnings)
    armor_a, sb_a = _armor_metric(ship_a, pos_a if pos_a else (fit_a or {}).get("positions"), "A", warnings)
    armor_b, sb_b = _armor_metric(ship_b, pos_b if pos_b else (fit_b or {}).get("positions"), "B", warnings)

    name_a = (fit_a or {}).get("ship_name") or ship_a.get("name") or "A"
    name_b = (fit_b or {}).get("ship_name") or ship_b.get("name") or "B"
    preset_a = (fit_a or {}).get("preset_title") or (spec_a.get("preset") if isinstance(spec_a, dict) else "?")
    preset_b = (fit_b or {}).get("preset_title") or (spec_b.get("preset") if isinstance(spec_b, dict) else "?")

    rows = [
        _row("power", bal_a, _bal_b,
             "MW, запас над потреблением (отрицательное = дефицит). Источник: "
             "fit_engine.compute_power_stats (ed.db); [ОЦЕНКА] — без боевого "
             "энергоуправления"),
        _row("mass", mass_a, mass_b,
             "т, корпус + базовые модули + модули фита, без топлива "
             "(fit_engine.compute_power_stats); [ОЦЕНКА]"),
        _row("cargo", cargo_a, cargo_b,
             "т, грузоподъёмность, добавленная модулями фита (cargo_t ed.db); "
             "базовый трюм корпуса не учитывается"),
        _row("jump", jump_a, jump_b,
             "sv при полной массе фита и полном баке (jump_range.compute_jump_range, "
             "локальный каталог coriolis); [ОЦЕНКА] — бустеры/SCO не моделируются"),
        _row("price", price_a, price_b,
             "CR, КАТАЛОЖНЫЕ цены ed.db (корпус + модули); не станционные цены "
             "рынка (fit_cost.compute_fit_cost)"),
        _row("armor", armor_a, armor_b,
             ("очки брони: base_armour + сумма hullreinforcement (аддитивно, правило "
              "карточки живучести GAP-2); [ОЦЕНКА]. Бустеры щита в этих числах НЕ "
              "участвуют: A — +%.0f%%, B — +%.0f%% (extra_json.shieldboost)"
              % (sb_a * 100, sb_b * 100))),
    ]

    # «Что выигрывает B» — суммарные дельты с честной оговоркой.
    b_wins, a_wins, ties = [], [], []
    for metric in _ROW_ORDER:
        _mk, va, vb, delta, _note = next(r for r in rows if r[0] == metric)
        if delta is None or not _num(va) or not _num(vb):
            continue
        direction = _BETTER[metric]
        if abs(delta) < _EPS:
            ties.append(metric)
        elif delta * direction > 0:
            b_wins.append(metric)
        else:
            a_wins.append(metric)

    def _fmt_side(labels):
        return ", ".join(_METRIC_LABELS[m] for m in labels)

    parts = []
    if b_wins:
        parts.append("B (%s/%s) выигрывает: %s." % (name_b, preset_b, _fmt_side(b_wins)))
    if a_wins:
        parts.append("A (%s/%s) выигрывает: %s." % (name_a, preset_a, _fmt_side(a_wins)))
    if not b_wins and not a_wins:
        parts.append("Явного перевеса ни одной стороны нет (все посчитанные метрики "
                     "равны либо данных недостаточно).")
    parts.append("Это сравнение КАТАЛОЖНЫХ показателей, а не метамодель, не боевая "
                 "и не торговая симуляция; расчётные величины — [ОЦЕНКА], цены "
                 "каталожные (не станционные).")
    winner_text = " ".join(parts)

    return FitComparison(rows=tuple(rows), winner_text=winner_text,
                         warnings=tuple(warnings))


def format_comparison_text(cmp: FitComparison) -> str:
    """Текст дельта-таблицы для диалога/отчёта (оконный код — за window.py,
    E3 карточки 16)."""
    lines = ["Сравнение сборок (дельта B - A):", ""]

    def _v(x, digits):
        return "—" if not _num(x) else format(x, ".%df" % digits)

    for metric, va, vb, delta, note in cmp.rows:
        digits = _DIGITS.get(metric, 2)
        delta_s = (("+" if delta > 0 else "") + _v(delta, digits)) if _num(delta) else "—"
        lines.append("• %s: A = %s, B = %s, дельта = %s" % (
            _METRIC_LABELS.get(metric, metric), _v(va, digits), _v(vb, digits), delta_s))
        lines.append("    %s" % note)
    lines.append("")
    lines.append(cmp.winner_text)
    if cmp.warnings:
        lines.append("Примечания:")
        lines.extend("  • %s" % w for w in cmp.warnings)
    return "\n".join(lines)