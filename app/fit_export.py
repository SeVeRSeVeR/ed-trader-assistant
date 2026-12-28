"""app/fit_export.py — текстовые билдеры «Экспорт фита» и «Экспорт плана закупки»
в .txt (06B волна 4A, пункт 8; консенсус-карточка № 8 в
instructions/2026-12-28/reports/06-functional-consensus.md).

Формат — ТОЛЬКО свой текстовый (парсинг ссылок Coriolis/GPX/CSV отвергнут —
R2 вердикта 06B). На каждую позицию фита: RU-имя + EN-имя/символ + слот +
цена/масса/мощность — шпаргалка, пригодная для игры (поиск в игре по EN-
названию/символу). RU-имена — data/fdevids/module_ru.json (948 записей) через
i18n.module_name_ru; при отсутствии записи — честный fallback на EN (выдуманных
переводов нет). Образец структуры текста — работающий shopping_plan_text
(equipment_engine.py:788; только ЧТЕНИЕ, файл не менялся).

Пустой фит/план — честное сообщение; файл при пустом содержимом НЕ создаётся.
Файл пишется в пользовательский каталог (paths.user_data_root()/exports —
учитывает ED_TRADER_USER_DATA, тест-изоляция).

Контракт модуля: без Qt и без сети; IO — чтение module_ru.json/i18n, ed.db
(mode=ro, только цена корпуса) и запись .txt в пользовательский каталог.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from app import i18n
from app.paths import project_root, user_data_root

DEFAULT_DB_PATH = project_root() / "knowledge" / "ed.db"


def default_export_dir() -> Path:
    """Каталог экспорта: <пользовательский каталог приложения>/exports."""
    return user_data_root() / "exports"


def format_cr(value) -> str:
    if value is None:
        return "—"
    return "{:,}".format(int(value)).replace(",", " ")


def _ru_name(symbol: str, name_en: str = "") -> str:
    """RU-имя модуля по символу (module_ru.json) с честным fallback на EN."""
    ru = i18n.module_name_ru(symbol or "")
    if ru:
        return ru
    return str(name_en or symbol or "?").strip() or "?"


def _ship_retail_cr(db_path, ship_id) -> int | None:
    """Каталожная цена корпуса из ed.db ships (mode=ro); None — нет данных."""
    if not ship_id:
        return None
    p = Path(db_path) if db_path else DEFAULT_DB_PATH
    if not p.is_file():
        return None
    try:
        con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        rows = con.execute(
            "SELECT retail_cost_cr FROM ships "
            "WHERE lower(id) = lower(?) OR lower(name) = lower(?) LIMIT 1",
            (str(ship_id), str(ship_id))).fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        con.close()
    if rows and isinstance(rows[0][0], (int, float)) and rows[0][0] >= 0:
        return int(rows[0][0])
    return None


def build_fit_text(fit: dict, db_path=None) -> str:
    """Текст «Экспорт фита» по результату fit_engine.build_fit.

    Каждая установленная позиция: RU-имя (module_ru.json, fallback EN) +
    EN-имя [symbol] + слот + цена/масса/мощность. Позиции без установленного
    модуля помечаются честно. Пустой фит — честное сообщение (файл не нужен)."""
    if not isinstance(fit, dict):
        return "Фит пуст — экспортировать нечего (данные фита отсутствуют)."
    positions = [p for p in (fit.get("positions") or []) if isinstance(p, dict)]
    fitted = [p for p in positions if p.get("fitted")]
    if not positions:
        return "Фит пуст — экспортировать нечего (нет ни одной позиции)."
    if not fitted:
        # Этап 08 (T9/U3-9): раскрытое «позиц(ий)» (fit_cost.plural_positions)
        from app.fit_cost import plural_positions
        return ("Фит пуст — экспортировать нечего: все %s не удалось "
                "разместить (причины — в вкладке «Оснащение (фит)»)."
                % plural_positions(len(positions)))

    ship_name = str(fit.get("ship_name") or fit.get("ship_id") or "?")
    lines: list[str] = ["Экспорт фита: %s — %s" % (fit.get("preset_title") or "фит",
                                                    ship_name)]
    retail = _ship_retail_cr(db_path, fit.get("ship_id"))
    if retail is not None:
        lines.append("Корпус: %s — каталожная цена %s CR (ed.db ships.retail_cost_cr)."
                     % (ship_name, format_cr(retail)))
    else:
        lines.append("Корпус: %s — каталожная цена в ed.db не найдена (не выдумывается)."
                     % ship_name)
    lines.append("Цены — КАТАЛОЖНЫЕ (ed.db modules.cost), не станционные; "
                 "мощность/масса — из каталога модулей.")
    lines.append("")
    for p in fitted:
        sym = str(p.get("symbol") or "")
        mod = p.get("module") if isinstance(p.get("module"), dict) else {}
        name_en = str(mod.get("name") or sym or "?")
        ru = _ru_name(sym, name_en)
        slot = str(p.get("slot_label") or "—")
        price = p.get("cost")
        price_s = format_cr(price) if isinstance(price, (int, float)) else "—"
        if p.get("cost_is_est"):
            price_s += " [ОЦЕНКА]"
        mass = p.get("mass")
        mass_s = ("%g т" % mass) if isinstance(mass, (int, float)) else "—"
        power = mod.get("power")
        power_s = ("%g МВт" % power) if isinstance(power, (int, float)) else "—"
        cls_rating = ""
        if p.get("cls") is not None:
            cls_rating = ", класс %s рейтинг %s" % (p.get("cls"), p.get("rating") or "—")
        lines.append("• %s — %s [%s]%s" % (ru, name_en, sym or "symbol ?", cls_rating))
        lines.append("  Слот: %s; цена: %s CR (каталожная); масса: %s; мощность: %s"
                     % (slot, price_s, mass_s, power_s))
        if p.get("installed") is True:
            lines.append("  Позиция уже установлена на корабле (Loadout) — в плане "
                         "закупки не участвует.")
    lines.append("")
    lines.append("Итого позиций: %d (установлено модулей: %d)."
                 % (len(positions), len(fitted)))
    return "\n".join(lines)


def build_shopping_plan_text(plan: dict) -> str:
    """Текст «Экспорт плана закупки» по результату equipment_engine.plan_shopping.

    Образец — shopping_plan_text (equipment_engine.py:788, ЧТЕНИЕ): та же
    структура, но на каждую позицию добавлены EN-символ (поиск в игре) и RU-имя
    из module_ru.json с fallback на EN. Слот/масса/мощность в плане закупки не
    фигурируют (это список покупки станций, а не раскладка) — честно не
    выдумываются. Пустой план — честное сообщение."""
    if not isinstance(plan, dict):
        return "План закупки пуст — экспортировать нечего (данные плана отсутствуют)."
    stops = [s for s in (plan.get("stops") or []) if isinstance(s, dict)]
    uncovered = plan.get("uncovered") or []
    anchor = (plan.get("meta") or {}).get("anchor_name") or "—"
    if not stops and not uncovered:
        return ("План закупки пуст — экспортировать нечего (позиций для покупки "
                "нет: всё уже установлено или снято галочками).")

    lines: list[str] = ["Экспорт плана закупки (точка отсчёта: %s)" % anchor,
                        "RU-имена — data/fdevids/module_ru.json; EN-символы даны для "
                        "поиска модулей в игре (Outfitting)."]
    lines.append("")
    for idx, st in enumerate(stops, 1):
        lines.append("%d) %s — система %s" % (idx, st.get("station_name") or "?",
                                              st.get("system_name") or "?"))
        for it in (st.get("items") or []):
            if not isinstance(it, dict):
                continue
            sym = str(it.get("symbol") or "")
            label = str(it.get("label") or sym or "?")
            ru = _ru_name(sym, label)
            name_part = ru if ru == label else "%s (%s)" % (ru, label)
            ptxt = ("%s CR/шт." % format_cr(it["unit_price"])
                    if it.get("unit_price") else "цена неизвестна")
            if it.get("price_kind") == "catalog":
                ptxt += " (каталожная)"
            elif it.get("price_kind") == "unknown":
                ptxt += " (в каталоге не найдена — не выдумывается)"
            lines.append("   • %s — EN-символ: %s — %d шт. × %s = %s CR"
                         % (name_part, sym or "?", it.get("qty") or 1, ptxt,
                            format_cr(it.get("line_cost")) if it.get("line_cost") else "—"))
        if st.get("stop_cost"):
            lines.append("   Итого по остановке: %s CR" % format_cr(st["stop_cost"]))
        lines.append("")
    if uncovered:
        lines.append("НЕ НАЙДЕНО в выбранном радиусе/фильтрах (не подменено другим "
                     "классом/рейтингом):")
        for p in uncovered:
            if isinstance(p, dict):
                lines.append("   • %s (EN-символ: %s)"
                             % (p.get("label") or "?", p.get("symbol") or "?"))
            else:
                lines.append("   • %s" % p)
        lines.append("")
    lines.append("Всего остановок: %d; позиций закрыто: %d из %d; расчётная сумма "
                 "известных цен: %s CR."
                 % (len(stops), plan.get("positions_covered", 0),
                    plan.get("positions_total", 0),
                    format_cr(plan.get("total_cost", 0))))
    return "\n".join(lines)


def _safe_base_name(base_name: str) -> str:
    s = "".join(c if (c.isalnum() or c in "-_") else "_" for c in str(base_name or ""))
    return s.strip("_") or "export"


def export_text(content: str, base_name: str, out_dir=None) -> tuple:
    """Запись текста в .txt пользовательского каталога.

    out_dir — каталог вывода (по умолчанию default_export_dir():
    <пользовательский каталог приложения>/exports, учитывает ED_TRADER_USER_DATA).
    Пустое содержимое — файл НЕ создаётся, возвращается честное сообщение.
    Возврат: (path | None, message)."""
    if not isinstance(content, str) or not content.strip():
        return None, "Нечего экспортировать — файл не создан (пустой контент)."
    d = Path(out_dir) if out_dir else default_export_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = d / ("%s_%s.txt" % (_safe_base_name(base_name), ts))
        path.write_text(content, encoding="utf-8")
    except OSError as e:
        return None, "Не удалось создать файл экспорта: %s" % e
    return path, "Файл экспорта создан: %s" % path