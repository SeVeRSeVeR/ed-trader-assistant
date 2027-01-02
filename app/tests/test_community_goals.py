"""Тесты app/community_goals.py (заказ F3-A, DOD).

ТОЛЬКО временные канареечные журналы (tempfile + Journal.20990101.000000.log)
и МОКИ транспорта: реальная сеть не вызывается ни разу — каждый онлайн-вызов
получает fake_fetch_json, а main() дополнительно падчит
urllib.request.urlopen на AssertionError (образец app/tests/test_module_watch.py).
Изоляция: ED_TRADER_USER_DATA и ED_JOURNAL_DIR — временные папки, выставляются
ДО импортов app. Запуск: из корня
`python tools/tests/run_target_tests.py app/tests/test_community_goals.py`
или `python app/tests/test_community_goals.py`."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_tmpdir = tempfile.TemporaryDirectory(prefix="ed_f3a_cg_")
os.environ["ED_TRADER_USER_DATA"] = _tmpdir.name
os.environ["ED_JOURNAL_DIR"] = str(Path(_tmpdir.name) / "empty_journal")

if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app import community_goals  # noqa: E402

FAILURES: list[str] = []
CHECKS = 0
JOURNAL_NAME = "Journal.20990101.000000.log"


def check(cond, label):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(label)


def _write_journal(tmp: Path, events: list[dict], broken_tail: bool = False) -> Path:
    d = tmp / "journal"
    d.mkdir(parents=True, exist_ok=True)
    path = d / JOURNAL_NAME
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"timestamp": "2099-01-01T00:00:00Z",
                             "event": "Fileheader"}, ensure_ascii=False) + "\n")
        for ev in events:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
        if broken_tail:
            fh.write("{broken json")
    return d


def _cg_event(ts="2099-01-01T01:00:00Z", goals=None):
    if goals is None:
        goals = [{
            "CGID": 726,
            "Title": "Alliance Research Initiative – Trade",
            "SystemName": "Kaushpoos",
            "MarketName": "Neville Horizons",
            "Expiry": "2099-01-04T14:58:14Z",
            "IsComplete": False,
            "CurrentTotal": 10062,
            "PlayerContribution": 562,
            "NumContributors": 101,
            "TopRankSize": 10,
            "PlayerInTopRank": False,
            "TierReached": "Tier 1",
            "PlayerPercentileBand": 50,
            "Bonus": 200000,
        }]
    return {"timestamp": ts, "event": "CommunityGoal", "CurrentGoals": goals}


def _boom_fetch_json(url):
    raise AssertionError("реальная сеть не допускается: fetch_json вызван")


# --- Журнал: снимок + действия игрока -------------------------------------------


def test_journal_snapshot_and_actions(tmp: Path):
    d = _write_journal(tmp, [
        _cg_event(),
        {"timestamp": "2099-01-01T01:05:00Z", "event": "CommunityGoalJoin",
         "CGID": 726, "Name": "Alliance Research Initiative – Trade",
         "System": "Kaushpoos"},
        {"timestamp": "2099-01-01T02:00:00Z", "event": "CommunityGoalReward",
         "CGID": 726, "Name": "x", "System": "Kaushpoos", "Reward": 50000},
        {"timestamp": "2099-01-01T02:10:00Z", "event": "CommunityGoalReward",
         "CGID": 726, "Name": "x", "System": "Kaushpoos", "Reward": 25000},
    ])
    res = community_goals.goals_from_journal(d)
    check(res["available"] is True, "журнал: available")
    check(res["goals"] is not None and len(res["goals"]) == 1,
          "журнал: один CG в снимке")
    g = res["goals"][0]
    check(g["cg_id"] == 726, "журнал: CGID")
    check(g["name"] == "Alliance Research Initiative – Trade", "журнал: Title")
    check(g["system"] == "Kaushpoos", "журнал: SystemName")
    check(g["station"] == "Neville Horizons", "журнал: MarketName")
    check(g["deadline"] == "2099-01-04T14:58:14Z", "журнал: Expiry")
    check(g["is_complete"] is False, "журнал: IsComplete")
    check(g["current_total"] == 10062, "журнал: CurrentTotal")
    check(g["player_contribution"] == 562, "журнал: PlayerContribution")
    check(g["joined"] is True, "журнал: joined по событию Join")
    check(g["reward_total"] == 75000, "журнал: сумма Reward по CGID")
    check(g["faction"] is None and g["goal_type"] is None,
          "журнал: фракция/тип неизвестны (None, не 0/пусто)")
    check(g["source"] == "journal", "журнал: source")


def test_journal_unknown_not_zero(tmp: Path):
    d = _write_journal(tmp, [
        _cg_event(goals=[{"CGID": 1, "Title": "Sparse CG"}]),
    ])
    res = community_goals.goals_from_journal(d)
    g = res["goals"][0]
    check(g["current_total"] is None, "неизвестно ≠ 0: CurrentTotal None")
    check(g["player_contribution"] is None, "неизвестно ≠ 0: None")
    check(g["deadline"] is None, "неизвестно ≠ 0: deadline None")
    check(g["is_complete"] is None, "неизвестно ≠ 0: is_complete None")
    check(g["reward_total"] is None, "неизвестно ≠ 0: reward_total None")


def test_journal_last_snapshot_wins(tmp: Path):
    d = _write_journal(tmp, [
        _cg_event(ts="2099-01-01T01:00:00Z", goals=[{"CGID": 726, "Title": "old"}]),
        _cg_event(ts="2099-01-01T03:00:00Z", goals=[{"CGID": 800, "Title": "new"}]),
    ])
    res = community_goals.goals_from_journal(d)
    check(len(res["goals"]) == 1 and res["goals"][0]["cg_id"] == 800,
          "журнал: берётся ПОСЛЕДНЕЕ событие CommunityGoal")
    check(res["timestamp"] == "2099-01-01T03:00:00Z", "журнал: timestamp снимка")


def test_journal_broken_tail(tmp: Path):
    d = _write_journal(tmp, [_cg_event()], broken_tail=True)
    res = community_goals.goals_from_journal(d)
    check(res["available"] is True and len(res["goals"]) == 1,
          "журнал: битая последняя строка не роняет парсер")


def test_journal_missing(tmp: Path):
    empty = tmp / "no_journal"
    empty.mkdir(parents=True, exist_ok=True)
    res = community_goals.goals_from_journal(empty)
    check(res["available"] is False, "журнал: пустая папка → available False")
    check(res["goals"] is None, "журнал: goals None (не пустой список)")
    check(res["unavailable_reason"], "журнал: причина недоступности")


def test_journal_no_snapshot_but_actions(tmp: Path):
    d = _write_journal(tmp, [
        {"timestamp": "2099-01-01T01:00:00Z", "event": "CommunityGoalJoin",
         "CGID": 726, "Name": "x", "System": "Kaushpoos"},
    ])
    res = community_goals.goals_from_journal(d)
    check(res["available"] is False and res["goals"] is None,
          "журнал: без снимка goals None")
    acts = res.get("goal_actions") or []
    check(len(acts) == 1 and acts[0]["cg_id"] == 726,
          "журнал: действия Join сохранены без снимка")


# --- Онлайн: моки транспорта (0 реальной сети) ------------------------------------


def test_online_success():
    payload = {"activeInitiatives": [{
        "Name": "Test CG", "System": "Kaushpoos", "Station": "Neville Horizons",
        "Faction": "Alliance", "Type": "trade",
        "Expiry": "2099-01-04T14:58:14Z", "Reward": "Title", "CGID": 900,
    }]}
    calls = []

    def fake(url):
        calls.append(url)
        return payload

    res = community_goals.fetch_goals_online(fetch_json=fake)
    check(res["status"] == "ok", "онлайн: успех")
    check(len(calls) == 1 and "lang=en" in calls[0],
          "онлайн: эндпоинт с lang=en (без него 401)")
    g = res["goals"][0]
    check(g["name"] == "Test CG" and g["system"] == "Kaushpoos"
          and g["goal_type"] == "trade" and g["cg_id"] == 900,
          "онлайн: нормализация элемента")
    check(g["raw"] == payload["activeInitiatives"][0],
          "онлайн: raw сохранён (схема элемента не документирована)")
    check(res["goals"][0]["deadline"] == "2099-01-04T14:58:14Z",
          "онлайн: deadline")


def test_online_empty_list():
    def fake(url):
        return {"activeInitiatives": []}

    res = community_goals.fetch_goals_online(fetch_json=fake)
    check(res["status"] == "ok" and res["goals"] == [],
          "онлайн: активных CG нет — ok и пустой список (это НЕ ошибка)")


def test_online_broken_json_and_timeout():
    def broken(url):
        raise community_goals.CGFetchError("битый JSON в ответе https://x")

    def timeout(url):
        raise community_goals.CGFetchError(
            "эндпоинт FDev недоступен (timeout): таймаут")

    for fake, label in ((broken, "битый JSON"), (timeout, "таймаут")):
        res = community_goals.fetch_goals_online(fetch_json=fake)
        check(res["status"] == "error", "онлайн: %s → status error" % label)
        check(res["goals"] is None,
              "онлайн: %s → goals None (не пустой список)" % label)
        check(res["error"], "онлайн: %s → текст ошибки честный" % label)


def test_online_generic_transport_crash():
    def crash(url):
        raise RuntimeError("внезапный сбой")

    res = community_goals.fetch_goals_online(fetch_json=crash)
    check(res["status"] == "error" and res["goals"] is None
          and "сбой транспорта" in res["error"],
          "онлайн: произвольный сбой транспорта → error")


def test_online_bad_formats():
    def no_key(url):
        return {"foo": 1}

    def not_list(url):
        return {"activeInitiatives": "x"}

    for fake in (no_key, not_list):
        res = community_goals.fetch_goals_online(fetch_json=fake)
        check(res["status"] == "error" and res["goals"] is None,
              "онлайн: inesperado формат → error")


# --- Офлайн-гейт ------------------------------------------------------------------


def test_offline_gate():
    calls = []

    def counting(url):
        calls.append(url)
        return {"activeInitiatives": []}

    res = community_goals.fetch_goals_online(offline=True,
                                             fetch_json=counting)
    check(res["status"] == "skipped_offline" and res["goals"] is None,
          "гейт: fetch_goals_online(offline=True) → skipped_offline")
    check(calls == [], "гейт: ни одного вызова fetch_json")

    d = _write_journal(Path(tempfile.mkdtemp(prefix="ed_f3a_gate_")), [_cg_event()])
    summ = community_goals.get_goal_summary(offline=True, journal_dir=d,
                                            fetch_json=counting)
    check(summ["online"]["status"] == "skipped_offline",
          "гейт: сводка offline → skipped_offline")
    check(calls == [], "гейт: сводка offline — 0 сетевых вызовов")
    check(summ["journal"]["available"] is True,
          "гейт: журнал (локальный) при offline читается")


def test_no_network_without_request(tmp: Path):
    d = _write_journal(tmp / "plain", [_cg_event()])
    summ = community_goals.get_goal_summary(journal_dir=d,
                                            fetch_json=_boom_fetch_json)
    check(summ["online"]["status"] == "not_requested",
          "гейт: online=False → not_requested, сеть не тронута")
    check(summ["journal"]["available"] is True, "гейт: журнал прочитан")


# --- Объединённая сводка ------------------------------------------------------------


def test_summary_merge(tmp: Path):
    d = _write_journal(tmp / "merge", [
        _cg_event(goals=[{"CGID": 726, "Title": "Journal CG",
                          "CurrentTotal": 10062, "PlayerContribution": 562}]),
    ])
    payload = {"activeInitiatives": [
        {"CGID": 726, "Name": "Online CG", "System": "Kaushpoos",
         "Type": "trade", "Expiry": "2099-01-04T14:58:14Z"},
        {"Name": "Only online", "System": "Exphiay"},
    ]}

    def fake(url):
        return payload

    summ = community_goals.get_goal_summary(
        online=True, journal_dir=d, fetch_json=fake)
    check(summ["status"] == "ok", "сводка: status ok")
    check(len(summ["goals"]) == 2, "сводка: 2 CG (слияние по cg_id + отдельный)")
    merged = next(g for g in summ["goals"] if g.get("cg_id") == 726)
    check(merged["source"] == "journal+online", "сводка: слияние source")
    check(merged["player_contribution"] == 562,
          "сводка: прогресс из журнала сохранился")
    check(merged["goal_type"] == "trade", "сводка: тип из онлайна")
    check(summ["goals"][0].get("deadline") is not None or
          summ["goals"][1].get("deadline") is not None,
          "сводка: дедлайн есть хотя бы у одного CG")


def test_summary_online_error_honest(tmp: Path):
    d = _write_journal(tmp / "err", [_cg_event()])

    def broken(url):
        raise community_goals.CGFetchError("эндпоинт FDev нестабилен: HTTP 500")

    summ = community_goals.get_goal_summary(online=True, journal_dir=d,
                                            fetch_json=broken)
    check(summ["status"] == "partial", "сводка: онлайн упал, журнал есть → partial")
    check(summ["online"]["status"] == "error" and summ["online"]["goals"] is None,
          "сводка: честный статус ошибки без фолбэка")
    check(any("нестабил" in w for w in summ["warnings"]),
          "сводка: предупреждение о недоступности эндпоинта")


def main() -> int:
    tmp = Path(_tmpdir.name)
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            import inspect
            params = inspect.signature(fn).parameters
            if params:
                fn(tmp)
            else:
                fn()
    # Железная гарантия 0 реальной сети: любой прямой вызов urlopen — падение.
    import urllib.request

    def _no_urlopen(*args, **kwargs):
        raise AssertionError("реальная сеть в тестах community_goals "
                             "не допускается (urlopen вызван)")

    urllib.request.urlopen = _no_urlopen
    print("CHECKS=%d FAILURES=%d" % (CHECKS, len(FAILURES)))
    for f in FAILURES:
        print("FAIL: %s" % f)
    if FAILURES:
        return 1
    print("OK test_community_goals: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())