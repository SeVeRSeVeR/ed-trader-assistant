"""Точечное обновление цен рынков леги маршрута (волна 2B, N4-4/P1;
арбитраж ГЧ п.1 — decision-log 2026-12-28).

Сеть — ТОЛЬКО здесь: Spansh GET /api/station/{marketId} по каждому MarketID
лег маршрута. Кап MAX_MARKETS = 10 (арбитраж): больше — честная ошибка, exit 1,
запросов к сети НЕТ. Pacing PAUSE_S >= 2 с между запросами, ретраи 3 на
429/5xx/сеть (backoff 2/4/8) — хелперы и константы переиспользуются из
fetch_economy_fast.py (тот же каталог tools/sync, stdlib-only, импорт
side-effect-free).

Слои app/ сеть НЕ трогают: подпроцесс запускает воркер
sync_service.fetch_route_prices (app/sync_service.py, через _run_tracked);
оркестрация слияния в region-кэш — app/refresh_service.py.

Выход: структурированный JSON в stdout (или --out файл); прогресс/ошибки —
ТОЛЬКО stderr (stdout занят JSON). Коды возврата: 0 — ok (все станции
загружены); 2 — partial (данные есть, часть станций с ошибкой); 1 — error.

JSON-результат:
  {"status": "ok"|"partial"|"error", "detail": str,
   "markets": {"<marketId>": <срез станции схемы region_cache>},
       # полевой состав — как fetch_economy_fast._record_to_slice:
       # id/name/system_name/type/landing_pads/market_update_time/data_date/
       # prohibited_commodities/source/commodities[{symbol,name,category,
       # buy_price,sell_price,demand,supply}]. Timestamp цен — data_date /
       # market_update_time (record.market_updated_at; мусор -> None честно).
   "errors": {"<marketId>": "причина"},
   "meta": {"source": "spansh_station", "requested": N, "ok": K,
            "fetched_at": ISO}}

Тестируемость: инъекции http/sleep/log/sym_map/now_iso — живых запросов в
тестах нет (образец fetch_economy_fast.py / test_fetch_region.py).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

if __package__ in (None, ""):
    _HERE = str(Path(__file__).resolve().parent)
    if _HERE not in sys.path:
        sys.path.insert(0, _HERE)

import fetch_economy_fast as ef  # noqa: E402
import sync_common as sc  # noqa: E402

SOURCE = "route_prices"
MAX_MARKETS = 10          # кап арбитража ГЧ п.1; больше — честная ошибка (exit 1)
_STATION_URL = ef.SPANSH_API + "/station/%d"


def _default_log(msg: str) -> None:
    """Прогресс/ошибки — stderr + logs/sync.log (stdout занят JSON)."""
    print(msg, file=sys.stderr)
    try:
        sc.log(SOURCE, msg)
    except OSError:
        pass


def parse_market_ids(raw: str):
    """'1, 2,3' -> (ids, errors): ids — уникальные положительные int в порядке
    следования; errors — {'аргумент: <токен>': 'не является MarketID'}
    (мусорные токены не отбрасываются молча, а фиксируются честно)."""
    ids: list[int] = []
    errors: dict = {}
    for tok in str(raw or "").split(","):
        tok = tok.strip()
        if not tok:
            continue
        mid = ef._to_int(tok)
        if mid is None:
            errors["аргумент: %s" % tok] = "не является корректным MarketID"
            continue
        if mid not in ids:
            ids.append(mid)
    return ids, errors


def run(market_ids, http=None, sleep=None, log=None, sym_map=None,
        now_iso=None):
    """Обновление цен по списку MarketID (один GET /api/station/{id} на рынок).

    Исключения наружу НЕ бросает: сеть/ретраи обрабатываются внутри
    ef._request_with_backoff, ошибки отдельных станций — в 'errors'
    (частичный успех — status 'partial', честная деградация)."""
    http = http or ef._default_http
    sleep = sleep or time.sleep
    log = log or _default_log
    sym_map = ef._load_symbol_map() if sym_map is None else sym_map
    now_iso = now_iso or sc.now_iso
    pacer = ef._Pacer(sleep)
    ids = [mid for mid in (ef._to_int(m) for m in market_ids) if mid is not None]
    markets: dict = {}
    errors: dict = {}
    t0 = time.monotonic()
    for mid in ids:
        label = "station/%d" % mid
        url = _STATION_URL % mid
        try:
            status, body = ef._request_with_backoff(http, url, label, pacer, log)
        except Exception as exc:  # noqa: BLE001 — исчерпаны ретраи/сеть
            errors[str(mid)] = str(exc)
            log("%s: ошибка запроса: %s" % (label, exc))
            continue
        if status != 200:
            errors[str(mid)] = "HTTP %d" % status
            log("%s: HTTP %d — станция пропущена" % (label, status))
            continue
        payload = ef._json_or_none(body)
        record = payload.get("record") if isinstance(payload, dict) else None
        if not isinstance(record, dict):
            errors[str(mid)] = "ответ без ключа 'record' (битый JSON?)"
            log("%s: ответ без 'record'" % label)
            continue
        if not record.get("market"):
            errors[str(mid)] = "рынок без позиций (пустой market)"
            log("%s: пустой market" % label)
            continue
        markets[str(mid)] = ef._record_to_slice(record, sym_map)
    ok_n, total = len(markets), len(ids)
    if total == 0:
        status = "error"
        detail = "не передано ни одного корректного MarketID"
    elif ok_n == total:
        status = "ok"
        detail = "обновлено %d из %d рынков" % (ok_n, total)
    elif ok_n:
        status = "partial"
        detail = ("обновлено %d из %d рынков (часть станций с ошибками)"
                  % (ok_n, total))
    else:
        status = "error"
        detail = "ни один рынок не обновлен (%d запросов)" % total
    return {"status": status, "detail": detail, "markets": markets,
            "errors": errors,
            "meta": {"source": "spansh_station", "requested": total,
                     "ok": ok_n, "fetched_at": now_iso(),
                     "duration_s": round(time.monotonic() - t0, 1)}}


def build_arg_parser():
    p = argparse.ArgumentParser(
        description="Точечное обновление цен рынков маршрута: Spansh "
                    "GET /api/station/{marketId} (кап %d MarketID)" % MAX_MARKETS)
    p.add_argument("--market-ids", required=True,
                   help="MarketID через запятую (уникальных <= %d)" % MAX_MARKETS)
    p.add_argument("--out", default=None,
                   help="путь JSON-результата (по умолчанию — stdout)")
    return p


def _emit(result: dict, out: str | None) -> None:
    text = json.dumps(result, ensure_ascii=False, indent=1)
    if out:
        p = Path(out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    else:
        print(text)


def main(argv=None, http=None, sleep=None, log=None, mark=None) -> int:
    args = build_arg_parser().parse_args(argv)
    log = log or _default_log
    mark = mark or sc.mark
    ids, errors = parse_market_ids(args.market_ids)
    if len(ids) > MAX_MARKETS:
        detail = ("MarketID в аргументе %d шт. — больше капа %d; обновите "
                  "маршрут укоротив цепочку" % (len(ids), MAX_MARKETS))
        errors["аргумент: --market-ids"] = detail
        result = {"status": "error", "detail": detail, "markets": {},
                  "errors": errors,
                  "meta": {"source": "spansh_station", "requested": len(ids),
                           "ok": 0, "fetched_at": sc.now_iso()}}
        _emit(result, args.out)
        mark(SOURCE, "error", requested=len(ids), ok=0, detail=detail)
        log("error: %s" % detail)
        return 1
    result = run(ids, http=http, sleep=sleep, log=log)
    if errors:
        result["errors"] = dict(errors, **(result.get("errors") or {}))
    _emit(result, args.out)
    mark(SOURCE, result["status"],
         requested=result["meta"]["requested"], ok=result["meta"]["ok"],
         detail=result["detail"])
    log("%s: %s" % (SOURCE, result["detail"]))
    return {"ok": 0, "partial": 2, "error": 1}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())