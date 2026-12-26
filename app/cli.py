"""app/cli.py — fallback CLI приложения-помощника (app-spec §2: CLI обязателен
к реализации при недоступности GUI). Тот же trade_engine + sync_service, БЕЗ Qt:
чистый stdlib + модули пакета app (контракт 06a §1.6).

Команды:
  search — поиск контрактов на перепродажу. Фильтры как в UI: --system, --ship,
           --capital, --mode station|loop, --max-age-h, --min-profit-pct, --pad,
           --limit (+ --station-id для режима station, --json для машинного вывода).
           Выдача: таблица маршрут/товар/маржа/объём/profit/CR-ч/возраст +
           дисклеймер M5 в конце.
  sync   — запуск модуля tools/sync/* через sync_service.run_sync:
           --module ships|modules|economy|coords|all (или позиционный аргумент).
  status — статусы синхронизации (data/sync_state.json) + возраст данных
           экономики + версия данных.

Коды возврата: 0 — ok; 1 — ошибка (аргументы, нет данных, sync error);
2 — partial (search: пусто по фильтрам; sync: статус partial).

Запуск из корня проекта: `python -m app.cli <команда>` или напрямую
`python app/cli.py <команда>` (бутстрап корня в sys.path — ниже).
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import sync_service
from app.data_layer import DataLayer, DataLayerError
from app.settings import load_settings, to_trade_config
from app.trade_engine import find_trades, rank_offers

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_PARTIAL = 2

# CLI-алиасы режимов -> значения TradeConfig.mode (06a §1.6: station|loop).
MODE_MAP = {"station": "from_station", "loop": "loops"}

# Консоль Windows может быть cp1251/cp866 — UTF-8 с заменой неэнкодируемых.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _fmt_int(value: int | float) -> str:
    """Целые с разделителями пробелов: 1 234 567."""
    return f"{int(value):,}".replace(",", " ")


def _parse_iso(ts: str | None) -> datetime | None:
    """ISO-метка -> aware datetime; naive-метка (без Z) считается UTC (CR-10)
    — иначе вычитание aware-now − naive бросает TypeError."""
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _age_str(ts: str | None, now: datetime | None = None) -> str:
    """'X.X ч назад' по ISO-метке; '—' если метка отсутствует/битая."""
    dt = _parse_iso(ts)
    if dt is None:
        return "—"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    hours = (now or _now_utc()) - dt
    return "%.1f ч назад" % (hours.total_seconds() / 3600.0)


def exit_for_status(status: str) -> int:
    """Статус sync-модуля -> код возврата: ok 0, partial 2, прочее 1."""
    if status == "ok":
        return EXIT_OK
    if status == "partial":
        return EXIT_PARTIAL
    return EXIT_ERROR


class _CliParser(argparse.ArgumentParser):
    """ArgumentParser с кодом возврата 1 при ошибках аргументов (2 занят
    под 'partial', см. docstring модуля)."""

    def error(self, message):  # type: ignore[override]
        self.print_usage(sys.stderr)
        sys.stderr.write("error: %s\n" % message)
        raise SystemExit(EXIT_ERROR)


def _offer_to_dict(o) -> dict:
    """TradeOffer -> dict для --json (машинно-читаемый вывод; provenance наружу)."""
    return {
        "route": {
            "buy_station": o.buy_station_name,
            "sell_station": o.sell_station_name,
            "buy_system_id64": o.buy_system_id64,
            "sell_system_id64": o.sell_system_id64,
            "legs": o.legs,
            "hops": o.hops,
            "distance_ly": o.distance_ly,
        },
        "commodity": {"symbol": o.symbol, "name": o.commodity_name,
                      "category": o.category},
        "margin": {"unit_cr": o.unit_margin_cr, "pct": round(o.margin_pct, 2)},
        "volume_t": o.volume_t,
        "profit_cr": o.profit_cr,
        "time_min": round(o.time_min, 1),
        "cr_per_h": round(o.cr_per_h),
        "data_age_h": round(o.data_age_h, 1),
        "age_flag": o.age_flag,
        "data_date": o.data_date,
        "source": o.source,
    }


def _fmt_data_date(ts: str | None) -> str:
    """Человеческая дата данных (U4): '26.12.2026 20:56 UTC (2.4 ч назад)';
    сырой ISO с T/Z в пользовательском тексте не показывается."""
    dt = _parse_iso(ts)
    if dt is None:
        return ts or "неизвестно"
    return "%s (%s)" % (dt.strftime("%d.%m.%Y %H:%M UTC"), _age_str(ts))


def _disclaimer_lines(econ_date: str | None, system_names: list[str]) -> list[str]:
    """Дисклеймер M5 (FEATURE_SPEC M5, app-spec §5.4/§8): динамичность рынка +
    честная граница «вся вселенная = синхронизированные системы».
    (source отдельных строк — в --json у каждого offer'а.)"""
    lines = ["Данные от %s; цены в игре могут отличаться."
             % _fmt_data_date(econ_date)]
    if system_names:
        names = ", ".join(system_names[:5])
        if len(system_names) > 5:
            names += " и ещё %d" % (len(system_names) - 5)
        lines.append("«Вся вселенная» = синхронизированные системы (%d: %s)."
                     % (len(system_names), names))
    else:
        lines.append("«Вся вселенная» = синхронизированные системы "
                     "(список пуст — выполните sync economy).")
    lines.append("Время маршрута и CR/час — оценки [ОЦЕНКА] (переопределяются "
                 "в app/settings.json); ранжирование по CR/час.")
    return lines


def _print_table(offers: list, total: int) -> None:
    headers = ("#", "маршрут", "товар", "маржа", "объём,т", "profit,CR",
               "CR/ч", "возраст")
    rows = []
    for i, o in enumerate(offers, 1):
        rows.append((
            str(i),
            "%s → %s" % (o.buy_station_name, o.sell_station_name),
            o.commodity_name,
            "+%.1f%% / %s" % (o.margin_pct, _fmt_int(o.unit_margin_cr)),
            str(o.volume_t),
            _fmt_int(o.profit_cr),
            _fmt_int(round(o.cr_per_h)),
            "%.1f ч (%s)" % (o.data_age_h, o.age_flag),
        ))
    widths = [max(len(h), max((len(r[c]) for r in rows), default=0))
              for c, h in enumerate(headers)]
    print("  ".join(h.ljust(w) for h, w in zip(headers, widths)))
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)))
    print()
    print("Найдено %d; показано %d (сортировка: CR/час по убыванию)."
          % (total, len(offers)))


def cmd_search(args) -> int:
    settings, warnings = load_settings()
    for w in warnings:
        print("Предупреждение: %s" % w, file=sys.stderr)
    try:
        data = DataLayer()
    except DataLayerError as exc:
        print("Ошибка: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    try:
        # --- система (по умолчанию из настроек) ---
        systems = {s.name.lower(): s for s in data.get_systems()}
        sys_name = args.system or settings.player_system
        if not sys_name or sys_name.lower() not in systems:
            available = ", ".join(sorted(s.name for s in systems.values())) or "нет"
            print("Ошибка: система '%s' не синхронизирована. "
                  "Доступны: %s" % (sys_name, available), file=sys.stderr)
            return EXIT_ERROR
        system = systems[sys_name.lower()]
        # --- корабль (по умолчанию из настроек) ---
        ship_name = args.ship or settings.ship_name
        ship = data.get_ship(ship_name)
        if ship is None:
            print("Ошибка: корабль '%s' не найден в ed.db (таблица ships)."
                  % ship_name, file=sys.stderr)
            return EXIT_ERROR
        # --- режим ---
        mode = MODE_MAP.get(args.mode, args.mode) if args.mode else settings.mode
        if mode not in ("from_station", "loops"):
            print("Ошибка: неизвестный режим '%s' (ожидается station|loop)."
                  % mode, file=sys.stderr)
            return EXIT_ERROR
        home_station_id = settings.player_station_id
        if mode == "from_station":
            if args.station_id is not None:
                home_station_id = args.station_id
            if home_station_id is None:
                print("Ошибка: режим station требует станцию игрока — укажите "
                      "--station-id или player_station_id в app/settings.json",
                      file=sys.stderr)
                return EXIT_ERROR
        # --- конфигурация: настройки -> TradeConfig + переопределения CLI ---
        capital = args.capital if args.capital is not None else settings.capital_cr
        max_age_h = (args.max_age_h if args.max_age_h is not None
                     else settings.max_price_age_h)
        min_margin_pct = (args.min_profit_pct if args.min_profit_pct is not None
                          else settings.min_margin_pct)
        cfg = to_trade_config(settings, ship)
        overrides = dict(mode=mode, capital_cr=capital,
                         min_margin_pct=min_margin_pct,
                         home_station_id=home_station_id)
        if args.pad:
            overrides["pad_size"] = args.pad.upper()
        if max_age_h is not None:
            overrides["max_price_age_h"] = max_age_h
        cfg = replace(cfg, **overrides)
        # --- поиск ---
        rows = data.get_market_rows(system.id64)
        stations = data.get_stations(system.id64)
        offers = find_trades(
            rows, cfg, stations,
            on_warning=lambda m: print("Предупреждение: %s" % m,
                                       file=sys.stderr))
        ranked = rank_offers(offers)
        shown = ranked[:args.limit] if args.limit and args.limit > 0 else ranked
        econ_date = data.get_economy_data_date()
        sys_names = data.get_system_names()
        disclaimer = _disclaimer_lines(econ_date, sys_names)
        if args.json:
            payload = {
                "command": "search",
                "generated_at": _now_utc().isoformat(timespec="seconds"),
                "system": system.name,
                "ship": ship.name,
                "filters": {
                    "mode": mode, "capital_cr": capital,
                    "max_age_h": max_age_h, "min_margin_pct": min_margin_pct,
                    "pad": cfg.pad_size, "limit": args.limit,
                    "home_station_id": home_station_id,
                },
                "count": len(shown),
                "total": len(ranked),
                "offers": [_offer_to_dict(o) for o in shown],
                "disclaimer": disclaimer,
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print("Система: %s | корабль: %s (%s, %d т) | капитал: %s CR | "
                  "режим: %s | макс. возраст: %s ч | мин. маржа: %.1f%% | пала: %s"
                  % (system.name, ship.name, cfg.pad_size, cfg.cargo_max_t,
                     _fmt_int(capital), args.mode or mode,
                     max_age_h if max_age_h is not None else "∞",
                     min_margin_pct, cfg.pad_size))
            if shown:
                _print_table(shown, len(ranked))
            else:
                print("Контракты не найдены при данных фильтрах.")
            for line in disclaimer:
                print(line)
        return EXIT_OK if shown else EXIT_PARTIAL
    finally:
        data.close()


def resolve_sync_module(name: str | None) -> str | None:
    """Имя модуля sync -> валидное имя из sync_service.MODULE_SCRIPTS;
    None если имя не задано/неизвестно (для тестов аргументов без сети)."""
    if not name:
        return None
    name = name.strip().lower()
    return name if name in sync_service.MODULE_SCRIPTS else None


def cmd_sync(args) -> int:
    module = resolve_sync_module(args.module or args.module_pos)
    if module is None:
        given = args.module or args.module_pos
        available = ", ".join(sorted(sync_service.MODULE_SCRIPTS))
        if given:
            print("Ошибка: неизвестный модуль '%s'. Доступны: %s"
                  % (given, available), file=sys.stderr)
        else:
            print("Ошибка: укажите модуль: --module ships|modules|economy|"
                  "coords|all (или позиционный аргумент). Доступны: %s"
                  % available, file=sys.stderr)
        return EXIT_ERROR
    sync_service.configure_logging()
    print("Синхронизация '%s' (%s)…"
          % (module, sync_service.MODULE_SCRIPTS[module]))
    result = sync_service.run_sync(module)
    print("Модуль: %s" % result.module)
    print("Статус: %s (rc=%d, %.1f с)" % (result.status, result.rc,
                                          result.duration_s))
    if result.detail:
        tail = result.detail.strip().splitlines()[-5:]
        print("Вывод (последние строки):")
        for line in tail:
            print("  %s" % line)
    return exit_for_status(result.status)


# Подписи модулей sync_state.json для команды status.
MODULE_LABELS = {
    "ed_commons_ships": "ships (EDCommons)",
    "coriolis_modules": "modules (coriolis)",
    "fdevids_csv": "реестры ID (FDevIDs)",
    "spansh_economy": "экономика (Spansh)",
    "ed_db": "ed.db (сборка)",
    "system_coords": "координаты (EDSM)",
}


def _entry_detail(key: str, entry: object) -> str:
    if not isinstance(entry, dict):
        return ""
    if key == "ed_commons_ships":
        return "кораблей: %s" % entry.get("ships", "?")
    if key == "coriolis_modules":
        return "модулей: %s, кораблей: %s" % (entry.get("modules", "?"),
                                              entry.get("ships", "?"))
    if key == "fdevids_csv":
        return "файлов: %s, строк: %s" % (entry.get("files", "?"),
                                          entry.get("rows", "?"))
    if key == "spansh_economy":
        return "систем ok: %s, снимок: %s" % (entry.get("systems_ok", "?"),
                                              entry.get("snapshot", "—"))
    if key == "ed_db":
        rows = entry.get("rows") or {}
        return "commodities: %s строк" % rows.get("econ_commodities", "?")
    if key == "system_coords":
        return "систем ok: %s" % entry.get("systems_ok", "?")
    return ""


def cmd_status() -> int:
    state = sync_service.get_status()
    if not state:
        print("Ошибка: data/sync_state.json отсутствует или пуст — выполните "
              "синхронизацию: python -m app.cli sync --module all",
              file=sys.stderr)
        return EXIT_ERROR
    now = _now_utc()
    headers = ("модуль", "статус", "последняя синхронизация", "возраст",
               "детали")
    rows = []
    statuses = []
    for key in sorted(state):
        entry = state[key]
        if not isinstance(entry, dict):
            continue
        status = str(entry.get("status", "?"))
        statuses.append(status)
        rows.append((MODULE_LABELS.get(key, key), status,
                     str(entry.get("last_sync", "—")),
                     _age_str(entry.get("last_sync"), now),
                     _entry_detail(key, entry)))
    widths = [max(len(h), max((len(r[c]) for r in rows), default=0))
              for c, h in enumerate(headers)]
    print("Состояние синхронизации (data/sync_state.json):")
    print("  ".join(h.ljust(w) for h, w in zip(headers, widths)))
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)))
    econ = state.get("spansh_economy") or {}
    econ_date = econ.get("data_date") if isinstance(econ, dict) else None
    print()
    if econ_date:
        # U4: дата по-человечески, возраст уже внутри _fmt_data_date
        print("Экономика: данные от %s" % _fmt_data_date(econ_date))
    db = state.get("ed_db") or {}
    if isinstance(db, dict) and db:
        sha = str(db.get("sha256", ""))[:8]
        print("Версия данных: ed.db last_sync %s%s"
              % (db.get("last_sync", "—"),
                 ", sha256 %s…" % sha if sha else ""))
    if "error" in statuses:
        return EXIT_ERROR
    if "partial" in statuses:
        return EXIT_PARTIAL
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    p = _CliParser(
        prog="app.cli",
        description="CLI-помощник Elite Dangerous: поиск контрактов, "
                    "синхронизация, статусы.")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("search", help="поиск контрактов на перепродажу")
    s.add_argument("--system", metavar="NAME", default=None,
                   help="система поиска (по умолчанию player_system из настроек)")
    s.add_argument("--ship", metavar="NAME", default=None,
                   help="корабль (по умолчанию ship_name из настроек)")
    s.add_argument("--capital", metavar="CR", type=int, default=None,
                   help="стартовый капитал, CR (по умолчанию из настроек)")
    s.add_argument("--mode", choices=["station", "loop"], default=None,
                   help="режим поиска: station («от станции») или loop (петля)")
    s.add_argument("--station-id", metavar="ID", type=int, default=None,
                   help="id станции игрока для режима station")
    # CR-17/U6: по умолчанию фильтр возраста ВЫКЛЮЧЕН (max_price_age_h=None
    # в настройках); числовое значение включает фильтрацию.
    s.add_argument("--max-age-h", metavar="H", type=float, default=None,
                   help="макс. возраст данных, ч (по умолчанию из настроек; "
                        "по умолчанию — без фильтра возраста; пример: 6)")
    s.add_argument("--min-profit-pct", metavar="PCT", type=float, default=None,
                   help="мин. маржа, %% (по умолчанию из настроек)")
    s.add_argument("--pad", choices=["S", "M", "L"], default=None,
                   help="пала корабля для фильтра посадки (переопределяет "
                        "класс из данных корабля)")
    s.add_argument("--limit", metavar="N", type=int, default=20,
                   help="сколько строк показать (0 = все; по умолчанию 20)")
    s.add_argument("--json", action="store_true",
                   help="машинно-читаемый вывод (JSON в stdout)")

    y = sub.add_parser("sync", help="запуск синхронизации tools/sync/*")
    y.add_argument("module_pos", nargs="?", metavar="module", default=None,
                   help="модуль: ships|modules|economy|coords|all")
    y.add_argument("--module", metavar="NAME", default=None,
                   help="то же, что позиционный аргумент")

    sub.add_parser("status", help="статусы синхронизации и возраст данных")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "search":
            return cmd_search(args)
        if args.command == "sync":
            return cmd_sync(args)
        if args.command == "status":
            return cmd_status()
    except KeyboardInterrupt:
        print("Прервано пользователем.", file=sys.stderr)
        return EXIT_ERROR
    except (DataLayerError, ValueError, OSError) as exc:
        print("Ошибка: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    print("Ошибка: неизвестная команда '%s'" % args.command, file=sys.stderr)
    return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())