"""Тесты app/module_watch.py (заказ W4-J2, WAVE-4.md §1.2).

ВСЕ тесты офлайн: каждый вызов цепочки получает fake_fetch_json (мок), а main()
дополнительно падчит urllib.request.urlopen на AssertionError — железная
гарантия, что реальная сеть в тестах не вызывается ни разу. Сопоставление
каталога — на настоящей knowledge/ed.db в режиме mode=ro (файл в проекте) +
проверка недоступной БД несуществующим путём (без исключения).

Запуск: из корня `python app/tests/test_module_watch.py`
или `python _scratch/night-fit-tools/run_target_tests.py app/tests/test_module_watch.py`.
"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import unittest.mock
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_w4j2_test_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import module_watch as mw  # noqa: E402

FIXTURE = json.loads(
    (Path(__file__).resolve().parent / "fixtures"
     / "eddn_outfitting_sample.json").read_text(encoding="utf-8"))
ED_DB = ROOT / "knowledge" / "ed.db"
CATALOG_IDX, CATALOG_OK = mw._catalog_module_index(ED_DB)

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _store_from_fixture():
    return mw.parse_outfitting_extract(
        FIXTURE["extract_payload"], CATALOG_IDX,
        expected_market_id=128666762, station_name="Jameson Memorial")


def _journal_fetch(responder, journal):
    def fake_fetch_json(url):
        journal.append(("fetch", url))
        return responder(url)
    return fake_fetch_json


def _journal_sleep(journal):
    def sleep_or_stop(sec):
        journal.append(("sleep", sec))
        return False
    return sleep_or_stop


def _check_pacer(journal, min_interval=2.0):
    """Между двумя соседними записями "fetch" — ровно одна запись "sleep"
    с секундами >= min_interval (машинное доказательство пейсера ED-8)."""
    fetch_pos = [i for i, e in enumerate(journal) if e[0] == "fetch"]
    check(fetch_pos, "в журнале нет ни одного fetch")
    check(journal[0][0] == "fetch",
          "перед первым fetch не должно быть паузы")
    for a, b in zip(fetch_pos, fetch_pos[1:]):
        between = journal[a + 1:b]
        check(len(between) == 1 and between[0][0] == "sleep"
              and between[0][1] >= min_interval,
              "между fetch #%d и fetch #%d нет ровно одной паузы >= %s: %r"
              % (fetch_pos.index(a), fetch_pos.index(b), min_interval,
                 between))


# ------------------------------------------------------------------ выбор Extract


def test_select_latest_outfitting_extract():
    item, info = mw.select_latest_outfitting_extract(
        FIXTURE["lookup_payload"], station_name="Jameson Memorial",
        market_id=128666762)
    check(item is not None, "карточка Jameson не выбрана")
    check(item["Extract"].endswith("test_fresh"),
          "выбран не test_fresh (свежий outfitting/3): %s" % item["Extract"])
    check(info["matched_by_market_id"] is True, "market_id не распознан")
    check(info["matches_seen"] == 3, "matches_seen != 3")
    check(info["status"] == "ok", "status != ok")

    item2, _ = mw.select_latest_outfitting_extract(
        FIXTURE["lookup_payload"], station_name="Noise Outpost")
    check(item2 is not None and item2["Extract"].endswith("test_noise"),
          "фильтр карточки по StationName не работает (шум не отсеян)")

    item3, info3 = mw.select_latest_outfitting_extract(
        FIXTURE["lookup_payload"], station_name="Nope Station")
    check(item3 is None and info3["status"] == "lookup_no_card",
          "несуществующая станция должна давать lookup_no_card")

    item4, info4 = mw.select_latest_outfitting_extract(
        FIXTURE["lookup_payload"], station_name="Jameson Memorial",
        market_id=1)
    check(item4 is not None and info4["matched_by_market_id"] is False,
          "несовпадение market_id при совпадении имени — флаг False")


# ------------------------------------------------------------------ разбор Extract


def test_parse_outfitting_extract():
    store = _store_from_fixture()
    check(store["entries_count"] == 3, "ожидалось 3 модуля витрины")
    check(store["unmatched_module_count"] == 0,
          "все 3 символа есть в ed.db — unmatched должен быть 0")
    check(store["report_timestamp"] == "2027-01-01T19:09:06Z",
          "report_timestamp берётся из message.timestamp")
    check(store["market_id"] == 128666762, "market_id из message")
    check(store["station_name"] == "Jameson Memorial", "station_name")
    check(store["system_name"] == "Shinrarta Dezhra", "system_name")

    by_key = store["by_symbol_key"]
    merc = by_key["int_modulereinforcement_size5_class2"][0]
    check(merc["price_kind"] == "merc_coins", "Merc-модуль: price_kind")
    check(merc["price_merc_coins"] == 450, "Merc-модуль: цена 450")
    check(merc["price_cr"] is None,
          "Merc-модуль: цена НИКОГДА не попадает в price_cr")
    check("Heavy Duty" in (merc["name"] or ""),
          "выбрана Merc-строка Heavy Duty MRP, а не стандартная: %r"
          % merc["name"])
    check(merc["matched_by"] != "unmatched", "Merc-модуль сопоставлен")

    pd = by_key["int_powerdistributor_size1_class2"][0]
    check(pd["price_kind"] == "cr" and pd["price_cr"] == 1135
          and pd["price_merc_coins"] is None, "PD: 1135 CR")
    beam = by_key["hpt_beamlaser_fixed_small"][0]
    check(beam["price_cr"] == 999999 and beam["price_kind"] == "cr",
          "Beam Laser: 999999 CR")

    # Форматная ошибка и мягкий fallback «payload == message».
    bad = mw.parse_outfitting_extract({"message": {"timestamp": "x"}},
                                      CATALOG_IDX)
    check(bad["module_entries"] == [] and bad["format_error"],
          "нет списка modules → format_error")
    fb = mw.parse_outfitting_extract(
        {"modules": [{"BuyMercCoinsPrice": 0, "BuyPrice": 5,
                      "Name": "zzz_unknown_new_patch", "id": 0}],
         "timestamp": "2027-01-01T00:00:00Z"}, CATALOG_IDX)
    check(fb["entries_count"] == 1
          and fb["module_entries"][0]["unmatched_catalog"] is True,
          "модуль нового патча не теряется при unmatched")


def test_catalog_unavailable_db():
    with tempfile.TemporaryDirectory() as td:
        idx, ok = mw._catalog_module_index(db_path=str(Path(td) / "no.db"))
        check(ok is False and idx["by_symbol"] == {},
              "недоступная БД → пустой индекс без исключения")
        rule = mw.preset_watch_rules("merc_coins",
                                     db_path=str(Path(td) / "no.db"))
        check(rule["catalog_unavailable"] is True
              and rule["symbols_lower"] == set(),
              "пресет при недоступной БД не падает")# ---------------------------------------------------------------------- пресеты


def test_presets_and_hits():
    store = _store_from_fixture()
    rule_merc = mw.preset_watch_rules("merc_coins")
    hits = mw.find_hits_for_rule(store, rule_merc,
                                 now_ts="2027-01-02T19:09:06Z")
    check(len(hits) == 1, "пресет merc_coins: ожидался 1 хит (450 Merc Coins)")
    h = hits[0]
    check(h["price_merc_coins"] == 450 and h["price_kind"] == "merc_coins",
          "хит merc_coins: цена")
    check(h["price_text"] == "450 Merc Coins",
          "price_text == '450 Merc Coins': %r" % h["price_text"])
    check("ARX" not in h["price_text"].upper(),
          "price_text никогда не содержит ARX")
    check("Heavy Duty" in h["name"], "хит — Heavy Duty MRP")
    check(h["report_timestamp"] == "2027-01-01T19:09:06Z",
          "report_timestamp — точная строка message.timestamp")
    check(h["report_age_hours"] == 24.0,
          "возраст при now_iso=2027-01-02T19:09:06Z: %r" % h["report_age_hours"])
    check(h["report_age_text"] and "Traceback" not in h["report_age_text"],
          "report_age_text непустой")
    check(h["dedup_key"] == "128666762|Int_ModuleReinforcement_Size5_Class2"
          "|2027-01-01T19:09:06Z|merc_coins", "dedup_key: %s" % h["dedup_key"])

    # Двойное условие пресета merc_coins: тот же symbol с ценой CR — НЕ хит.
    synth = mw.parse_outfitting_extract(
        {"message": {"stationName": "Synth Station", "systemName": "Sys",
                     "marketId": 42, "timestamp": "2027-01-01T19:09:06Z",
                     "modules": [{"BuyMercCoinsPrice": 0, "BuyPrice": 450000,
                                  "Name": "int_modulereinforcement_size5_class2",
                                  "id": 128737279}]}},
        CATALOG_IDX)
    check(mw.find_hits_for_rule(synth, rule_merc) == [],
          "merc_coins: стандартная CR-позиция с тем же symbol не даёт хита")
    rule_custom = mw.preset_watch_rules(
        "custom", custom_symbols=["int_modulereinforcement_size5_class2"])
    hits_c = mw.find_hits_for_rule(synth, rule_custom)
    check(len(hits_c) == 1 and hits_c[0]["price_text"] == "450 000 CR",
          "custom с этим символом хит даёт: %r"
          % (hits_c[0]["price_text"] if hits_c else None,))

    # custom с PD: price_text с «CR» и разделителями.
    rule_pd = mw.preset_watch_rules(
        "custom", custom_symbols=["int_powerdistributor_size1_class2"])
    hits_pd = mw.find_hits_for_rule(store, rule_pd)
    check(len(hits_pd) == 1 and hits_pd[0]["price_text"] == "1 135 CR",
          "custom PD: '1 135 CR': %r"
          % (hits_pd[0]["price_text"] if hits_pd else None,))

    # Обязательные caveat у powerplay/preeng_cg.
    rule_pp = mw.preset_watch_rules("powerplay")
    check(rule_pp["caveat"] and "НЕ доказывает" in rule_pp["caveat"],
          "powerplay caveat на месте")
    rule_cg = mw.preset_watch_rules("preeng_cg")
    check(rule_cg["caveat"] and "не означает" in rule_cg["caveat"],
          "preeng_cg caveat на месте")
    check(rule_merc["caveat"] is None and rule_pd["caveat"] is None,
          "у custom/merc_coins caveat не требуется")
    check(len(rule_pp["symbols_lower"]) > 0, "powerplay-символы в ed.db есть")


# ------------------------------------------------------------------ дедупликация


def test_dedup_is_new():
    store = _store_from_fixture()
    rule = mw.preset_watch_rules(
        "custom", custom_symbols=["int_powerdistributor_size1_class2",
                                  "int_modulereinforcement_size5_class2",
                                  "hpt_beamlaser_fixed_small"])
    seen = set()
    hits1 = mw.find_hits_for_rule(store, rule, seen_keys=seen)
    check(len(hits1) == 3, "ожидалось 3 хита")
    check(all(h["is_new"] for h in hits1), "первый прогон: все is_new=True")
    check(len(seen) == 0, "find_hits_for_rule ЧИСТАЯ — seen_keys не мутирует")
    mw.mark_seen(hits1, seen)
    check(len(seen) == 3, "mark_seen добавил 3 ключа")
    hits2 = mw.find_hits_for_rule(store, rule, seen_keys=seen)
    check(all(not h["is_new"] for h in hits2),
          "повторный прогон с тем же seen: все is_new=False")
    fresh = copy.deepcopy(store)
    fresh["report_timestamp"] = "2027-01-02T19:09:06Z"
    hits3 = mw.find_hits_for_rule(fresh, rule, seen_keys=seen)
    check(len(hits3) == 3 and all(h["is_new"] for h in hits3),
          "новый report_timestamp → новые ключи, is_new=True")


# ------------------------------------------------------- сквозная check_system


def _e2e_responder(url):
    if "Jameson%20Memorial" in url and "/events/" not in url:
        return FIXTURE["lookup_payload"]
    if "/events/" in url:
        return FIXTURE["extract_payload"]
    return []


def test_check_system_end_to_end():
    journal = []
    rule = mw.preset_watch_rules(
        "custom", custom_symbols=["int_modulereinforcement_size5_class2"])
    result = mw.check_system_watchlist(
        [{"name": "Jameson Memorial", "market_id": 128666762},
         {"name": "Second Outpost", "has_outfitting": 1}],
        rule,
        fetch_json=_journal_fetch(_e2e_responder, journal),
        sleep_or_stop=_journal_sleep(journal))
    urls = [e[1] for e in journal if e[0] == "fetch"]
    check(len(urls) == 3, "ожидалось 3 сетевых вызова (2 lookup + Extract): %r"
          % urls)
    check("Jameson%20Memorial" in urls[0] and "limitMatches=150" in urls[0],
          "первый URL: %r" % urls[0])
    check("/events/" in urls[1] and "test_fresh" in urls[1],
          "второй вызов — Extract test_fresh: %r" % urls[1])
    check(urls[1].startswith("https://edgalaxydata.space/"),
          "http→https приоритетно для Extract: %r" % urls[1])
    _check_pacer(journal, min_interval=2.0)
    check(result["status"] == "ok", "status ok: %r" % result["status"])
    check(result["meta"]["stations_checked"] == 2
          and result["meta"]["stations_available"] == 2, "meta счётчики")
    check(len(result["hits"]) == 1
          and result["hits"][0]["price_text"] == "450 Merc Coins",
          "хит Jameson: %r" % (result["hits"],))
    s0, s1 = result["station_summaries"]
    check(s0["entries_count"] == 3 and s0["matched_hits_count"] == 1,
          "summary Jameson")
    check(s1["status"] == "lookup_no_card",
          "Second Outpost без карточки: %r" % s1["status"])
    check(mw.DISCLAIMER_RU in result["note_ru"]
          and "не доказывает" in result["note_ru"]
          and "не означает" in result["note_ru"],
          "DISCLAIMER_RU в note_ru")


def test_second_pass_limit_300():
    card = [{"MarketId": 555, "StationName": "Solo Outpost",
             "Matches": [{"Schema": "https://eddn.edcd.io/schemas/shipyard/2",
                          "Timestamp": "2027-01-01T19:00:00Z",
                          "Extract": "http://edgalaxydata.space/x"}]}]
    journal = []
    result = mw.check_system_watchlist(
        [{"name": "Solo Outpost"}], mw.preset_watch_rules("merc_coins"),
        fetch_json=_journal_fetch(lambda url: card, journal),
        sleep_or_stop=_journal_sleep(journal))
    urls = [e[1] for e in journal if e[0] == "fetch"]
    check(len(urls) == 2 and "limitMatches=150" in urls[0]
          and "limitMatches=300" in urls[1],
          "ровно один повторный шаг с limitMatches=300: %r" % urls)
    check(not any("/events/" in u for u in urls),
          "без outfitting шаг Extract не вызывается")
    _check_pacer(journal, min_interval=2.0)
    s = result["station_summaries"][0]
    check(s["status"] == "no_outfitting_in_window"
          and "не значит" in s.get("note", ""),
          "честный текст станции без outfitting: %r" % s)


def test_offline_gate():
    journal = []

    def boom(url):
        raise AssertionError("сеть вызвана!")

    result = mw.check_system_watchlist(
        [{"name": "Jameson Memorial", "market_id": 128666762}],
        mw.preset_watch_rules("merc_coins"),
        offline=True, fetch_json=boom,
        sleep_or_stop=_journal_sleep(journal))
    check(result["status"] == "skipped_offline", "статус skipped_offline")
    check(result["stations_checked"] == 0 and result["hits"] == [],
          "офлайн: 0 проверенных, пусто")
    check(journal == [], "ни одного fetch и ни одной паузы")
    check("сетевые запросы не выполнялись" in result["note_ru"], "note_ru")


def test_should_stop():
    journal = []
    calls = {"n": 0}

    def should_stop():
        calls["n"] += 1
        return calls["n"] > 2  # первые два вызова пропускаем

    result = mw.check_system_watchlist(
        [{"name": "Jameson Memorial", "market_id": 128666762},
         {"name": "Second Outpost", "has_outfitting": 1}],
        mw.preset_watch_rules(
            "custom", custom_symbols=["int_modulereinforcement_size5_class2"]),
        fetch_json=_journal_fetch(_e2e_responder, journal),
        sleep_or_stop=_journal_sleep(journal), should_stop=should_stop)
    check(result["stopped"] is True, "stopped=True")
    check(result["status"] == "partial", "status partial: %r" % result["status"])
    check(result["meta"]["stations_checked"] == 1 < 2,
          "остановка до второй станции")
    check(len(result["hits"]) == 1,
          "хиты до остановки сохранены: %r" % (result["hits"],))
    check("остановлена пользователем" in result["note_ru"], "честная строка")


def test_network_error_partial():
    journal = []

    def responder(url):
        if "Jameson%20Memorial" in url:
            raise mw.WatchFetchError("timeout")
        return []

    result = mw.check_system_watchlist(
        [{"name": "Jameson Memorial", "market_id": 128666762},
         {"name": "Second Outpost", "has_outfitting": 1}],
        mw.preset_watch_rules("merc_coins"),
        fetch_json=_journal_fetch(responder, journal),
        sleep_or_stop=_journal_sleep(journal))
    check(result["status"] == "partial_errors", "status partial_errors: %r"
          % result["status"])
    check(len(result["station_errors"]) == 1
          and "timeout" in result["station_errors"][0]["error"],
          "station_errors: %r" % (result["station_errors"],))
    check(result["station_summaries"][0]["status"] == "network_error",
          "summary первой станции — network_error")
    check(len([e for e in journal if e[0] == "fetch"]) == 2,
          "вторая станция продолжала проверяться")


def test_unsafe_extract_url():
    evil = [{"MarketId": 128666762, "StationName": "Jameson Memorial",
             "Matches": [{"Schema": "https://eddn.edcd.io/schemas/outfitting/3",
                          "Timestamp": "2027-01-01T19:09:06Z",
                          "Extract": "http://evil.example.com/steal"}]}]
    journal = []
    result = mw.check_system_watchlist(
        [{"name": "Jameson Memorial", "market_id": 128666762}],
        mw.preset_watch_rules("merc_coins"),
        fetch_json=_journal_fetch(lambda url: evil, journal),
        sleep_or_stop=_journal_sleep(journal))
    urls = [e[1] for e in journal if e[0] == "fetch"]
    check(all("evil.example.com" not in u for u in urls),
          "evil URL не передан в fetch_json: %r" % urls)
    check(result["station_summaries"][0]["status"] == "unsafe_extract_url",
          "флаг безопасности в summary станции")
    check(any("unsafe_extract_url" in e["error"]
              for e in result["station_errors"]),
          "ошибка безопасности в station_errors")
    check(mw._safe_extract_url("http://edgalaxydata.space/a")
          == "https://edgalaxydata.space/a", "http→https")
    check(mw._safe_extract_url("https://edgalaxydata.space/a")
          == "https://edgalaxydata.space/a", "https проходит")
    check(mw._safe_extract_url("http://evil.example.com/x") is None,
          "чужой хост — None")
    check(mw._safe_extract_url("ftp://edgalaxydata.space/x") is None,
          "чужая схема — None")# ------------------------------------------------------- watchlist: сохранение


def test_watchlist_io():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "module_watchlist.json"
        mw.save_watchlist(
            ["Int_PowerDistributor_Size1_Class2", "Hpt_BeamLaser_Fixed_Small",
             "Int_PowerDistributor_Size1_Class2", "   ", ""], path=p)
        got = mw.load_watchlist(path=p)
        check(got == ["Int_PowerDistributor_Size1_Class2",
                      "Hpt_BeamLaser_Fixed_Small"],
              "дедупликация и порядок: %r" % got)
        check(sorted(os.listdir(td)) == ["module_watchlist.json"],
              "после успешной записи не остаётся .tmp: %r" % os.listdir(td))
        data = json.loads(p.read_text(encoding="utf-8"))
        check(data["version"] == 1 and data["symbols"] == got, "структура JSON")
        check(mw.load_watchlist(path=Path(td) / "missing.json") == [],
              "отсутствующий файл → []")
        broken = Path(td) / "broken.json"
        broken.write_text("{broken", encoding="utf-8")
        check(mw.load_watchlist(path=broken) == [],
              "битый JSON → [] без исключения")


# --------------------------- цепочка с недоступным каталогом (без падения)


def test_check_with_missing_catalog():
    journal = []
    with tempfile.TemporaryDirectory() as td:
        result = mw.check_system_watchlist(
            [{"name": "Jameson Memorial", "market_id": 128666762}],
            mw.preset_watch_rules(
                "custom", custom_symbols=["int_modulereinforcement_size5_class2",
                                          "int_powerdistributor_size1_class2"]),
            fetch_json=_journal_fetch(_e2e_responder, journal),
            sleep_or_stop=_journal_sleep(journal),
            db_path=str(Path(td) / "no.db"))
    check(result["meta"]["catalog_unavailable"] is True,
          "каталог недоступен — флаг в meta")
    check(result["status"] == "ok" and len(result["hits"]) == 2,
          "цены EDDN и сырые Name отображаются без каталога")
    check(all(h["unmatched_catalog"] for h in result["hits"]),
          "все позиции unmatched_catalog=True")


def main() -> int:
    tests = (test_select_latest_outfitting_extract,
             test_parse_outfitting_extract, test_catalog_unavailable_db,
             test_presets_and_hits, test_dedup_is_new,
             test_check_system_end_to_end, test_second_pass_limit_300,
             test_offline_gate, test_should_stop, test_network_error_partial,
             test_unsafe_extract_url, test_watchlist_io,
             test_check_with_missing_catalog)
    # Железная гарантия 0 реальной сети: любой прямой вызов urlopen — падение.
    with unittest.mock.patch(
            "urllib.request.urlopen",
            side_effect=AssertionError("реальный HTTP вызван в тесте!")):
        for fn in tests:
            fn()
    print("OK test_module_watch: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())