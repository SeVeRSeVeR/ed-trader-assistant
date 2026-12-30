"""DEF-017 (P1, волна W1-E, план D5): поиск БЕЗ галочки «Только система якоря»
видит рынок, импортированный из игры.

«Рынок из игры» (market_import.py) пишет ТОЛЬКО anchor-ключ
region_<slug>_anchor.json (meta.only_anchor=True, meta.anchor=система) —
контракт стороны импорта закреплён test_market_and_i18n.py:132-136 [З] и
фиксом НЕ меняется. До фикса сторона чтения (sync_service.load_region_cache_any,
only_anchor=False) отвергала anchor-кэш: поиск без галочки давал rows=0 и
generic «ещё не синхронизирован» (M4-MARKET-003). Фикс (вердикт 04, D1 §2.2):
fallback НА СТОРОНЕ ЧТЕНИЯ — единая точка load_region_cache_any + маркер
meta["fallback_source"]="anchor_import"; detail fetch_region_data честно
называет источник и ключ (инвариант region_cache_key_strict — называть КЛЮЧ,
а не generic; импорт НЕ подаётся как «синхронизация Spansh» — D3).

Утверждения (карточка DEF-017, план D5 §1):
  U1 — импорт пишет anchor-ключ (r-ключ НЕ пишется) — регресс стороны импорта [З];
  U2 (test_imported_market_visible_in_search) — поиск без галочки находит
       импортированную станцию: load_region_cache_any(anchor, 10,
       only_anchor=False) — ДО фикса None (красный), ПОСЛЕ — кэш со станцией
       + маркер «anchor_import»;
  U3 — строгость контракта ключей сохранена: существующий r-ключ (в т.ч. с
       расхождением радиуса) fallback НЕ подменяет; anchor-кэш чужого якоря
       отвергается (region_cache_key_strict / region_cache_key_separation);
  U4 (test_honest_message_names_key) — честный detail называет ключ:
       fetch_region_data — БЕЗ подпроцесса (spy на _run_tracked),
       status=cache_hit, detail упоминает «импорт рынка из игры» и называет
       ключ region_<slug>_anchor.json, без «Spansh»/«синхронизация».

Изоляция: ED_TRADER_USER_DATA -> временный каталог (паттерн
test_market_and_i18n.py); сеть и реальные подпроцессы отсутствуют.
Запуск: из корня `python app/tests/test_market_import_search_fallback.py`
или run_all.py.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ANCHOR = "Kamara"
STATION = "Kamara Academy"
GOLD_ID = 128049154          # Gold — FDEV id (как test_market_and_i18n)
BENITOITE_ID = 128924329     # мёртвая позиция (Stock=0, Demand=0) — отсеивается


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _market():
    return {
        "timestamp": _now_iso(), "MarketID": 500001,
        "StationName": STATION, "StationType": "Orbis Starport",
        "StarSystem": ANCHOR,
        "Items": [
            {"id": GOLD_ID, "Name": "$gold_name;", "BuyPrice": 900,
             "SellPrice": 950, "Stock": 500, "Demand": 0},
            {"id": BENITOITE_ID, "Name": "$benitoite_name;",
             "BuyPrice": 34153, "SellPrice": 34151, "Stock": 0, "Demand": 0},
        ],
    }


def _scenario(fn):
    """Прогон fn(td, market_import, sync_service) в изолированном временном
    профиле (ED_TRADER_USER_DATA -> td; паттерн test_market_and_i18n.py)."""
    with tempfile.TemporaryDirectory(prefix="w1e_misf_") as td:
        prev = os.environ.get("ED_TRADER_USER_DATA")
        os.environ["ED_TRADER_USER_DATA"] = td
        try:
            from app import i18n, market_import, sync_service
            i18n._CACHE = None
            return fn(Path(td), market_import, sync_service)
        finally:
            if prev is None:
                os.environ.pop("ED_TRADER_USER_DATA", None)
            else:
                os.environ["ED_TRADER_USER_DATA"] = prev


def _s1_import_writes_anchor_key(td, mi, ss):
    fails = []
    res = mi.import_into_user_cache(_market())
    edir = td / "data" / "economy"
    anchor_file = edir / "region_kamara_anchor.json"
    if not anchor_file.is_file():
        fails.append("U1: anchor-ключ region_kamara_anchor.json не записан "
                     "(res=%s)" % res)
        return fails
    saved = json.loads(anchor_file.read_text(encoding="utf-8"))
    meta = saved.get("meta") or {}
    if not (meta.get("anchor") == ANCHOR and meta.get("only_anchor") is True):
        fails.append("U1: meta anchor-кэша неверна: %s" % meta)
    if (edir / "region_kamara_10.json").exists():
        fails.append("U1: импорт записал r-ключ region_kamara_10.json — "
                     "контракт market_import_anchor_key_only нарушен")
    if res.get("station") != STATION or res.get("n_commodities") != 1:
        fails.append("U1: статистика импорта неверна (ожидалась 1 активная "
                     "позиция Gold): %s" % res)
    st = (saved.get("systems") or [{}])[0].get("stations") or []
    if not st or st[0].get("source") != "game_Market.json":
        fails.append("U1: источник станции != game_Market.json: %s" % st)
    return fails


def _s2_search_finds_imported_station(td, mi, ss):
    fails = []
    mi.import_into_user_cache(_market())
    cache = ss.load_region_cache_any(ANCHOR, 10, only_anchor=False)
    if cache is None:
        fails.append("U2/test_imported_market_visible_in_search: поиск "
                     "отверг anchor-кэш при only_anchor=False "
                     "(load_region_cache_any -> None) — импортированная "
                     "станция невидима (M4-MARKET-003)")
        return fails
    meta = cache.get("meta") or {}
    if meta.get("fallback_source") != "anchor_import":
        fails.append("U2: маркер источника meta['fallback_source'] != "
                     "'anchor_import': %r" % meta.get("fallback_source"))
    stations = [st for s in cache.get("systems") or []
                for st in s.get("stations") or []]
    names = {st.get("name") for st in stations}
    if STATION not in names:
        fails.append("U2: импортированная станция %r не найдена в кэше: %s"
                     % (STATION, sorted(names)))
    gold = [c for st in stations if st.get("name") == STATION
            for c in st.get("commodities") or []
            if c.get("symbol") == "Gold"]
    if not gold or int(gold[0].get("supply") or 0) <= 0:
        fails.append("U2: закупка Gold на %s не видима в кэше: %s"
                     % (STATION, gold))
    return fails


def _s3_key_contract_strict(td, mi, ss):
    fails = []
    mi.import_into_user_cache(_market())
    edir = td / "data" / "economy"
    # r-ключ СУЩЕСТВУЕТ, но meta.radius_ly не совпадает с запрошенным ->
    # отвергается; fallback НЕ срабатывает (файл есть — ключ не «отсутствует»)
    (edir / "region_kamara_10.json").write_text(json.dumps({
        "meta": {"anchor": ANCHOR, "radius_ly": 25,
                 "generated_at": _now_iso()},
        "systems": []}), encoding="utf-8")
    if ss.load_region_cache_any(ANCHOR, 10, only_anchor=False) is not None:
        fails.append("U3: r-ключ с расхождением радиуса принят — "
                     "region_cache_key_strict нарушен (кэш другого радиуса "
                     "должен отвергаться, расхождение называет UI)")
    # корректный r-ключ -> возвращается как есть, БЕЗ маркера fallback
    (edir / "region_kamara_30.json").write_text(json.dumps({
        "meta": {"anchor": ANCHOR, "radius_ly": 30,
                 "generated_at": _now_iso()},
        "systems": [{"name": ANCHOR, "stations": []}]}), encoding="utf-8")
    c30 = ss.load_region_cache_any(ANCHOR, 30, only_anchor=False)
    if c30 is None or (c30.get("meta") or {}).get("fallback_source") is not None:
        fails.append("U3: существующий r-ключ должен возвращаться как есть, "
                     "без маркера fallback: %s"
                     % (c30 and (c30.get("meta") or {})))
    # чужой якорь: нет ни r-ключа, ни anchor-файла -> None
    if ss.load_region_cache_any("Kamara Refinery", 10,
                                only_anchor=False) is not None:
        fails.append("U3: anchor-кэш чужого якоря принят чужим поиском")
    return fails


def _s4_honest_detail_names_key(td, mi, ss):
    fails = []
    mi.import_into_user_cache(_market())
    spawned = []
    orig = ss._run_tracked

    class _FakeProc:
        returncode = 1
        stdout = ""
        stderr = "fake-подпроцесс (spy)"

    def fake_run(cmd, timeout_s):
        spawned.append(list(cmd))
        return _FakeProc()

    ss._run_tracked = fake_run
    try:
        r = ss.fetch_region_data(ANCHOR, 10)
    finally:
        ss._run_tracked = orig
    detail = str(r.get("detail") or "")
    if spawned:
        fails.append("U4/test_honest_message_names_key: fetch_region_data "
                     "ушёл в подпроцесс (spy вызван) вместо cache_hit из "
                     "anchor-fallback: %s" % spawned)
    if r.get("status") != "cache_hit":
        fails.append("U4: status != 'cache_hit': %r (detail=%r)"
                     % (r.get("status"), detail))
    if r.get("cache") is None:
        fails.append("U4: cache=None при cache_hit")
    if "импорт" not in detail or "из игры" not in detail:
        fails.append("U4: detail не упоминает импорт рынка из игры: %r"
                     % detail)
    if "region_kamara_anchor.json" not in detail:
        fails.append("U4: detail не называет ключ (region_cache_key_strict "
                     "требует называть КЛЮЧ): %r" % detail)
    low = detail.lower()
    if "spansh" in low or "синхрониза" in low:
        fails.append("U4: импорт подан как синхронизация/Spansh (D3): %r"
                     % detail)
    return fails


def main() -> int:
    failures: list[str] = []
    for fn in (_s1_import_writes_anchor_key,
               _s2_search_finds_imported_station,
               _s3_key_contract_strict,
               _s4_honest_detail_names_key):
        failures.extend(_scenario(fn))
    if failures:
        raise AssertionError("\n".join(failures))
    print("OK test_market_import_search_fallback: U1-U4 (импорт пишет "
          "anchor-ключ; поиск находит импортированную станцию; контракт "
          "ключей строг; честный detail называет ключ)")
    return 0


if __name__ == "__main__":
    sys.exit(main())