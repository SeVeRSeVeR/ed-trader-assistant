"""Тесты вердикта 05 «Надёжность синхронизации, честность статусов» (волна A,
sync-домен) — контракт RESULT_JSON и статусы синка.

Вердикт: instructions/2026-12-29/reports/05-sync-economy-trust-consensus.md
§1.3 (К2-К7), §1.4 (К1), §2.1-§2.5; тест-план — §11.1 (E5-r2 §2.1 + E1-r2).

Критерии:
  К1 — статус = худшее из (state, rc_floor); rc!=0 НИКОГДА не ok;
  К2 — маркер RESULT_JSON отсутствует при rc=0 (mining/equipment) -> error;
  К3 — битый JSON маркера -> error (молчаливый pass ЗАМЕНЁН);
  К4 — не-dict маркер -> error БЕЗ AttributeError;
  К5 — status вне допустимого множества -> error (принудительный ok :1055 УДАЛЁН);
  К7 — валидный маркер -> статус насквозь (cache_hit НЕ приводить к ok);
  §2.1 — причина первой строкой (≤500) + сепаратор «---» + хвост;
  §2.4 — запись status/error/failed_at в sync_state при сбоях сервиса
         (таймаут/quit/OSError/К1; только 1:1-модули; 'all' НЕ пишется;
         last_sync НЕ трогается; атомарная запись);
  §2.5 — sc.mark при status!=error убирает остаточный error;
  K-2 — поле error ВСЕГДА однострочное ≤300: sc.flat применён во всех
        точках mark(error=...) tools/sync (QA-план 05-r1, 5 правок).

Изоляция: ВСЕ подпроцессы — моки (ss._run_subprocess/ss._run_build/
ss.subprocess.run), состояние — tmp (подмена ss.STATE_FILE / sc.STATE_FILE);
боевой data/sync_state.json и сеть НЕ трогаются. Фикстуры маркера — живые
образцы read-only прогона E5 r1 §0 (_scratch/night29-05-e5/{mining,equip}_stdout.txt).

Запуск из корня проекта: python app/tests/test_sync_service_stage05.py
"""
import contextlib
import json
import logging
import shutil
import subprocess
import sys
import tempfile
import types
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import sync_service as ss  # noqa: E402

CHECKS = 0

# Живые фикстуры маркера (read-only прогон E5 r1 §0; образцы сохранены в
# _scratch/night29-05-e5/{mining,equip}_stdout.txt, rc=0):
LIVE_MINING_STDOUT = (
    "2026-12-28T21:08:31Z [INFO] [mining_spansh] готово: 0 колец-кандидатов "
    "(тел найдено Spansh: 72, страниц: 1) -> mining_sample.json\n"
    r'RESULT_JSON {"status": "ok", "path": "..\\..\\mining_sample.json"}'
    + "\n")
LIVE_EQUIP_STDOUT = (
    "2026-12-28T21:08:46Z [INFO] [equipment_spansh] готово: 17 станций "
    "с услугами в наличии (страниц 2) -> equip_sample.json\n"
    r'RESULT_JSON {"status": "ok", "path": "..\\..\\equip_sample.json"}'
    + "\n")


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class _FakeProc:
    def __init__(self, rc, stdout, stderr):
        self.returncode = rc
        self.stdout = stdout
        self.stderr = stderr


@contextlib.contextmanager
def _e2e_mocks(tmp: Path, fake_run):
    """Контекст e2e-прогона fetch_mining_data/fetch_equipment_data: кэши в tmp
    + fake-подпроцесс (образец test_mining.py §4 / test_sync_quit_race)."""
    orig = (ss.region_cache_dir, ss.mining_cache_dir, ss.local_cache_db_path,
            ss.subprocess)
    ss.region_cache_dir = lambda: tmp / "data" / "economy"
    ss.mining_cache_dir = lambda: tmp / "data" / "mining"
    ss.local_cache_db_path = lambda: tmp / "data" / "local_cache.db"
    ss.subprocess = types.SimpleNamespace(
        run=fake_run, TimeoutExpired=subprocess.TimeoutExpired)
    try:
        yield
    finally:
        (ss.region_cache_dir, ss.mining_cache_dir, ss.local_cache_db_path,
         ss.subprocess) = orig


def _fake_run(out_writer, rc=0, stdout="", stderr=""):
    """fake subprocess.run: пишет файл обмена --out и возвращает FakeProc."""
    def run(cmd, **kw):
        if "--out" in cmd:
            out_p = Path(cmd[cmd.index("--out") + 1])
            out_writer(out_p)
        return _FakeProc(rc, stdout, stderr)
    return run


def _mining_out_writer(now_iso):
    def write(out_p):
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps({
            "meta": {"candidates_rings": 1, "generated_at": now_iso,
                     "anchor_coords": {"x": 0.0, "y": 0.0, "z": 0.0}},
            "sites": [{"system_name": "Sol", "system_id64": 100,
                       "planet_name": "Earth Ring", "ring_name": "Earth Ring A",
                       "ring_type": "Metal Rich", "reserve_level": "Pristine",
                       "x": 10.0, "y": 0.0, "z": 0.0,
                       "signals": [{"name": "Platinum", "count": 2}],
                       "target_mineral": "Platinum", "hotspot_count": 2,
                       "signals_updated_at": now_iso}]}), encoding="utf-8")
    return write


def _equip_out_writer(now_iso):
    def write(out_p):
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps({
            "meta": {"anchor": "TestAnchor",
                     "anchor_coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                     "generated_at": now_iso},
            "stations": []}), encoding="utf-8")
    return write


# ------------------------------------------------------------------ К7/К2-К5

def test_valid_marker_ok():
    """К7: валидный маркер -> статус насквозь (живые фикстуры E5 r1);
    cache_hit НЕ приводить к ok; строки без префикса игнорируются; побеждает
    ПОСЛЕДНЯЯ строка с префиксом."""
    st, cause = ss._parse_result_status(LIVE_MINING_STDOUT, "fetch_mining.py")
    check(st == "ok" and cause is None,
          "живая фикстура mining -> ok (получено %r)" % (st,))
    st, cause = ss._parse_result_status(LIVE_EQUIP_STDOUT, "fetch_equipment.py")
    check(st == "ok" and cause is None,
          "живая фикстура equipment -> ok (получено %r)" % (st,))
    st, cause = ss._parse_result_status(
        'RESULT_JSON {"status": "cache_hit", "path": "x"}', "fetch_mining.py")
    check(st == "cache_hit" and cause is None,
          "cache_hit сквозной, НЕ приводить к ok (К7)")
    st, _ = ss._parse_result_status(
        'лог-строка sc.log\nRESULT_JSON {"status": "ok"}\n'
        'RESULT_JSON {"status": "cache_hit"}\n', "fetch_mining.py")
    check(st == "cache_hit",
          "побеждает ПОСЛЕДНЯЯ строка с префиксом (получено %r)" % (st,))
    # e2e: mining с живой фикстурой -> ok, данные загружены
    with tempfile.TemporaryDirectory() as td:
        now_iso = _now_iso()
        fake = _fake_run(_mining_out_writer(now_iso), stdout=LIVE_MINING_STDOUT)
        with _e2e_mocks(Path(td), fake):
            res = ss.fetch_mining_data("Sol", 50, refresh=True, timeout_s=5)
        check(res["status"] == "ok",
              "e2e mining: живая фикстура -> ok (получено %r)" % res["status"])
        check(res["data"]["sites"], "e2e mining: данные загружены")


def test_marker_broken_json_error():
    """К3: строка RESULT_JSON есть, JSON битый -> error (молчаливый pass
    ЗАМЕНЁН атрибуцией); причина «невалидный JSON» + обрезок значения ≤120."""
    st, cause = ss._parse_result_status('RESULT_JSON {"sta', "fetch_mining.py")
    check(st == "error", "битый JSON -> error (получено %r)" % (st,))
    check(cause is not None
          and cause.startswith("RESULT_JSON: невалидный JSON:"),
          "причина К3: %r" % (cause,))
    st, cause = ss._parse_result_status(
        'RESULT_JSON {"status": "' + "x" * 300, "fetch_mining.py")
    check(st == "error", "битый длинный JSON -> error")
    frag = cause.split("невалидный JSON: ", 1)[1]
    check(len(frag) <= 120, "обрывок значения ≤120 симв. (получено %d)" % len(frag))
    check("\n" not in frag, "обрывок однострочный")
    # e2e: данные сохранены (upsert ДО разбора), статус error
    with tempfile.TemporaryDirectory() as td:
        now_iso = _now_iso()
        fake = _fake_run(_mining_out_writer(now_iso),
                         stdout='готово: 1 кольцо\nRESULT_JSON {"sta\n')
        with _e2e_mocks(Path(td), fake):
            res = ss.fetch_mining_data("Sol", 50, refresh=True, timeout_s=5)
        check(res["status"] == "error",
              "e2e К3: error (получено %r)" % res["status"])
        first = res["detail"].split("\n---\n")[0]
        check("невалидный JSON" in first,
              "причина К3 первой строкой: %r" % first)
        check(res["data"]["sites"],
              "К3: данные сохранены (error не откатывает кэш)")


def test_marker_nondict_no_crash():
    """К4: JSON валидный, но не объект -> error БЕЗ AttributeError
    (прежний .get на не-dict в :949/:1046 неперехватываем)."""
    for payload, tname in (("[1,2]", "list"), ('"str"', "str"),
                           ("null", "NoneType"), ("42", "int")):
        try:
            st, cause = ss._parse_result_status(
                "RESULT_JSON " + payload, "fetch_mining.py")
        except AttributeError as exc:
            check(False, "К4 payload=%s: AttributeError: %s" % (payload, exc))
            continue
        check(st == "error", "К4 %s -> error (получено %r)" % (payload, st))
        check("ожидался объект" in (cause or "") and tname in (cause or ""),
              "К4 причина про тип %s: %r" % (tname, cause))
    # e2e: не-dict маркер не роняет fetch_mining_data
    with tempfile.TemporaryDirectory() as td:
        now_iso = _now_iso()
        fake = _fake_run(_mining_out_writer(now_iso),
                         stdout='RESULT_JSON [1,2]\n')
        with _e2e_mocks(Path(td), fake):
            res = ss.fetch_mining_data("Sol", 50, refresh=True, timeout_s=5)
        check(res["status"] == "error",
              "e2e К4: error без AttributeError (получено %r)" % res["status"])


def test_marker_status_out_of_set():
    """К5: status вне допустимого множества -> error; equipment :1055
    принудительный ok УДАЛЁН — статус насквозь после валидации."""
    st, cause = ss._parse_result_status(
        'RESULT_JSON {"status": "partial"}', "fetch_mining.py")
    check(st == "error" and 'неизвестный статус "partial"' in (cause or "")
          and "ok|cache_hit" in (cause or ""),
          "К5б mining: %r" % (cause,))
    st, cause = ss._parse_result_status(
        'RESULT_JSON {"status": "whatever"}', "fetch_equipment.py")
    check(st == "error" and "неизвестный статус" in (cause or ""),
          "К5б equipment: %r" % (cause,))
    st, cause = ss._parse_result_status(
        'RESULT_JSON {"status": 42}', "fetch_mining.py")
    check(st == "error" and "отсутствует или не строка" in (cause or ""),
          "К5а (число): %r" % (cause,))
    st, cause = ss._parse_result_status(
        'RESULT_JSON {"path": "x"}', "fetch_mining.py")
    check(st == "error" and "отсутствует или не строка" in (cause or ""),
          "К5а (нет поля status): %r" % (cause,))
    # e2e equipment: раньше принудительный ok (:1055) — теперь error
    with tempfile.TemporaryDirectory() as td:
        now_iso = _now_iso()
        fake = _fake_run(_equip_out_writer(now_iso),
                         stdout='готово: 0 станций\n'
                                'RESULT_JSON {"status": "partial"}\n')
        with _e2e_mocks(Path(td), fake):
            res = ss.fetch_equipment_data("TestAnchor", radius_ly=10.0,
                                          refresh=True, timeout_s=5)
        check(res["status"] == "error",
              "e2e К5: equipment partial-маркер -> error (без приведения "
              "к ok; получено %r)" % res["status"])
        first = res["detail"].split("\n---\n")[0]
        check("неизвестный статус" in first,
              "причина К5б первой строкой: %r" % first)


def test_marker_absent_rc0_contract():
    """К2: ноль строк RESULT_JSON при rc=0 (mining+equipment) -> error
    «скрипт не вывел маркер...»; данные сохранены (upsert до разбора).
    Граница: К2 применяется ТОЛЬКО к equipment/mining — см.
    test_no_marker_no_error_for_plain_scripts."""
    st, cause = ss._parse_result_status("лог-строка\nещё лог\n",
                                        "fetch_mining.py")
    check(st == "error" and "не вывел маркер RESULT_JSON при rc=0" in (cause or ""),
          "К2 helper: %r" % (cause,))
    now_iso = _now_iso()
    with tempfile.TemporaryDirectory() as td:
        # mining: stdout без маркера при rc=0
        fake = _fake_run(_mining_out_writer(now_iso),
                         stdout="готово: 1 кольцо-кандидат\n")
        with _e2e_mocks(Path(td), fake):
            res = ss.fetch_mining_data("Sol", 50, refresh=True, timeout_s=5)
        check(res["status"] == "error",
              "e2e К2 mining: error (получено %r)" % res["status"])
        check("не вывел маркер" in res["detail"].split("\n---\n")[0],
              "К2 причина первой строкой: %r"
              % res["detail"].split("\n---\n")[0])
        check(res["data"]["sites"], "К2: данные сохранены")
    with tempfile.TemporaryDirectory() as td:
        # equipment: stdout без маркера при rc=0
        fake = _fake_run(_equip_out_writer(now_iso),
                         stdout="готово: 0 станций\n")
        with _e2e_mocks(Path(td), fake):
            res = ss.fetch_equipment_data("TestAnchor", radius_ly=10.0,
                                          refresh=True, timeout_s=5)
        check(res["status"] == "error",
              "e2e К2 equipment: error (получено %r)" % res["status"])


def test_rc_nonzero_error_detail():
    """К1 для mining/equipment: rc!=0 обрабатывается РАНЬШЕ разбора маркера
    -> error; причина в detail, обрезка DETAIL_LIMIT."""
    long_err = "x" * 2500 + " ФИНАЛЬНАЯ_ПРИЧИНА"
    with tempfile.TemporaryDirectory() as td:
        now_iso = _now_iso()
        fake = _fake_run(_mining_out_writer(now_iso), rc=1, stderr=long_err)
        with _e2e_mocks(Path(td), fake):
            res = ss.fetch_mining_data("Sol", 50, refresh=True, timeout_s=5)
        check(res["status"] == "error", "rc=1 -> error (К1)")
        check("ФИНАЛЬНАЯ_ПРИЧИНА" in res["detail"],
              "причина stderr сохранена в detail")
        check(len(res["detail"]) <= ss.DETAIL_LIMIT,
              "DETAIL_LIMIT обрезка: %d" % len(res["detail"]))
    with tempfile.TemporaryDirectory() as td:
        now_iso = _now_iso()
        fake = _fake_run(_equip_out_writer(now_iso), rc=2, stderr="boom")
        with _e2e_mocks(Path(td), fake):
            res = ss.fetch_equipment_data("TestAnchor", radius_ly=10.0,
                                          refresh=True, timeout_s=5)
        check(res["status"] == "error",
              "equipment rc=2 -> error (rc!=0 РАНЬШЕ разбора маркера)")


# ------------------------------------------------------------------------- К1

def test_rc_fallback_matrix():
    """К1 fallback: при ОТСУТСТВИИ валидного статуса модуля в state —
    прежний rc-маппинг (0->ok, 2->partial, прочее->error)."""
    for rc, expected in ((0, "ok"), (2, "partial"), (1, "error"),
                         (-1, "error"), (3, "error")):
        check(ss._status_from_state("economy", {}, rc) == expected,
              "пустой state: rc=%d -> %s" % (rc, expected))
        check(ss._status_from_state(
                  "economy", {"spansh_economy": {"status": "мусор"}},
                  rc) == expected,
              "битый status в state: rc=%d -> %s" % (rc, expected))
    # модуль без 1:1-ключа (db/rebuild_db) — чистый rc-маппинг, state НЕ участвует
    check(ss._status_from_state("db", {"ed_db": {"status": "ok"}}, 1) == "error",
          "db: state не участвует, rc=1 -> error")
    check(ss._status_from_state("db", {}, 0) == "ok", "db: rc=0 -> ok")
    check(ss._status_from_state("db", {}, 2) == "partial", "db: rc=2 -> partial")


def test_rc_guard_caps_status():
    """К1 (инверсия прежнего test_state_wins_over_rc — вердикт 05 §1.4):
    rc!=0 НИКОГДА не даёт ok — state-статус НЕ может поднять итог выше
    rc_floor; при rc==1 и state ok итог — error с причиной в detail."""
    state_ok = {"spansh_economy": {"status": "ok",
                                   "last_sync": "2026-12-20T00:00:00Z"}}
    check(ss._status_from_state("economy", state_ok, 1) == "error",
          "rc=1 + state ok -> error")
    check(ss._status_from_state("economy", state_ok, -1) == "error",
          "rc=-1 + state ok -> error")
    check(ss._status_from_state("economy", state_ok, 2) == "partial",
          "rc=2 + state ok -> partial")
    check(ss._status_from_state("economy", state_ok, 0) == "ok",
          "rc=0 + state ok -> ok")
    check(ss._status_from_state(
              "economy", {"spansh_economy": {"status": "partial"}}, 1) == "error",
          "rc=1 + state partial -> error (rc_floor хуже)")
    check(ss._status_from_state(
              "economy", {"spansh_economy": {"status": "error"}}, 0) == "error",
          "state error + rc=0 -> error (state может ПОВЫСИТЬ до rc_floor)")
    # run_sync-уровень: rc=1 + state ok -> error, причина первой строкой
    with tempfile.TemporaryDirectory() as td:
        state_p = Path(td) / "sync_state.json"
        state_p.write_text(json.dumps(state_ok), encoding="utf-8")
        orig = (ss.STATE_FILE, ss._run_subprocess)
        ss.STATE_FILE = state_p
        ss._run_subprocess = lambda script, timeout_s: (1, "", "boom")
        try:
            res = ss.run_sync("economy")
            check(res.status == "error", "run_sync К1: rc=1 -> error")
            first = res.detail.split("\n---\n")[0]
            check("rc=1" in first and "\n" not in first,
                  "причина первой строкой: %r" % first)
        finally:
            (ss.STATE_FILE, ss._run_subprocess) = orig


def test_run_sync_state_status_paths():
    """К1: 1:1-модули — статус из state (не хуже rc_floor); агрегат 'all' —
    худший из ТРЁХ ключей MODULE_STATUS_KEYS; rc==1 при ok-агрегате —
    причина упоминает базу данных (§1.4)."""
    orig = (ss.STATE_FILE, ss._run_subprocess, ss._run_build, ss.get_status)
    try:
        with tempfile.TemporaryDirectory() as td:
            ss.STATE_FILE = Path(td) / "sync_state.json"
            ss._run_subprocess = lambda script, timeout_s: (0, "", "")
            ss._run_build = lambda timeout_s: (0, "", "")
            ss.get_status = lambda: {"ed_commons_ships": {"status": "error"}}
            res = ss.run_sync("ships")
            check(res.status == "error",
                  "ships: state error + rc=0 -> error (state может ПОВЫСИТЬ)")
            # агрегат 'all': худший из трёх ключей
            ss.get_status = lambda: {"ed_commons_ships": {"status": "ok"},
                                     "coriolis_modules": {"status": "error"},
                                     "spansh_economy": {"status": "ok"}}
            res = ss.run_sync("all")
            check(res.status == "error", "all: ok+error+ok -> error")
            ss.get_status = lambda: {"ed_commons_ships": {"status": "partial"},
                                     "spansh_economy": {"status": "ok"}}
            res = ss.run_sync("all")
            check(res.status == "partial", "all: partial+ok -> partial")
            # rc==1 при ok-агрегате -> error по rc_floor + причина про БД
            ss.get_status = lambda: {"ed_commons_ships": {"status": "ok"},
                                     "coriolis_modules": {"status": "ok"},
                                     "spansh_economy": {"status": "ok"}}
            ss._run_subprocess = lambda script, timeout_s: (1, "", "")
            res = ss.run_sync("all")
            check(res.status == "error",
                  "all: rc=1 при ok-агрегате -> error (rc_floor)")
            check("базы данных" in res.detail and "База данных" in res.detail,
                  "причина упоминает БД: %r" % res.detail[:200])
    finally:
        (ss.STATE_FILE, ss._run_subprocess, ss._run_build,
         ss.get_status) = orig


def test_no_marker_no_error_for_plain_scripts():
    """Граница К2: скрипты БЕЗ маркера (ships/modules/economy/coords/all —
    stdout = лог-строки sc.log) при rc=0 и ok-состоянии -> НЕ error
    (защита от ложных panic; К2 применяется ТОЛЬКО к equipment/mining)."""
    orig = (ss.STATE_FILE, ss._run_subprocess, ss._run_build, ss.get_status)
    try:
        with tempfile.TemporaryDirectory() as td:
            ss.STATE_FILE = Path(td) / "sync_state.json"
            ss._run_subprocess = lambda script, timeout_s: (0, "лог-строка\n", "")
            ss._run_build = lambda timeout_s: (0, "", "")
            ss.get_status = lambda: {
                "ed_commons_ships": {"status": "ok"},
                "coriolis_modules": {"status": "ok"},
                "system_coords": {"status": "ok"},
                "spansh_economy": {"status": "ok"}}
            for mod in ("ships", "modules", "coords", "economy", "all"):
                res = ss.run_sync(mod)
                check(res.status == "ok",
                      "%s: rc=0 без маркера -> ok (К2 не применяется)" % mod)
    finally:
        (ss.STATE_FILE, ss._run_subprocess, ss._run_build,
         ss.get_status) = orig


# ------------------------------------------------------- §2.1/§2.4 записи

def test_service_writes_error_state_on_timeout():
    """§2.4: запись status/error/failed_at в sync_state при сбоях сервиса —
    таймаут/quit/К1-понижение (только 1:1-модули; 'all' НЕ пишется);
    last_sync НЕ трогается; атомарная запись (без .tmp-остатков);
    rebuild_db: таймаут -> ключ ed_db."""
    last_sync = "2026-12-20T00:00:00Z"
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        state_p = tmp / "sync_state.json"
        state_p.write_text(json.dumps({
            "spansh_economy": {"status": "ok", "last_sync": last_sync},
            "ed_commons_ships": {"status": "ok", "last_sync": last_sync},
        }), encoding="utf-8")
        orig = (ss.STATE_FILE, ss._run_subprocess, ss._run_build)
        ss.STATE_FILE = state_p
        try:
            # 1) таймаут подпроцесса
            def raise_timeout(script, timeout_s):
                raise subprocess.TimeoutExpired(cmd="mock", timeout=timeout_s)
            ss._run_subprocess = raise_timeout
            res = ss.run_sync("economy")
            check(res.status == "error" and res.rc == -1,
                  "таймаут -> error (получено rc=%s)" % res.rc)
            entry = json.loads(state_p.read_text(encoding="utf-8"))
            entry = entry["spansh_economy"]
            check(entry["status"] == "error", "таймаут: status=error записан")
            check("таймаут" in entry["error"]
                  and "\n" not in entry["error"]
                  and len(entry["error"]) <= 300,
                  "error однострочный ≤300: %r" % entry["error"])
            check(entry.get("failed_at"), "failed_at есть: %r"
                  % entry.get("failed_at"))
            check(entry["last_sync"] == last_sync,
                  "last_sync НЕ тронут (§2.4 п.4)")
            check(not list(tmp.glob("*.tmp")),
                  "атомарная запись: .tmp-остатков нет")
            # 2) quit-путь (rc=-1 + QUIT_INTERRUPTED_DETAIL)
            ss._run_subprocess = lambda script, timeout_s: (
                -1, "", ss.QUIT_INTERRUPTED_DETAIL)
            res = ss.run_sync("ships")
            check(res.status == "error", "quit -> error")
            st = json.loads(state_p.read_text(encoding="utf-8"))
            check(st["ed_commons_ships"]["status"] == "error"
                  and st["ed_commons_ships"]["last_sync"] == last_sync,
                  "quit: error записан, last_sync цел")
            # 3) К1-понижение: rc!=0 + state ok -> пониженный статус + причина
            state_p.write_text(json.dumps({
                "ed_commons_ships": {"status": "ok", "last_sync": last_sync},
            }), encoding="utf-8")
            ss._run_subprocess = lambda script, timeout_s: (1, "", "boom")
            res = ss.run_sync("ships")
            check(res.status == "error", "К1: rc=1 при state-ok -> error")
            st = json.loads(state_p.read_text(encoding="utf-8"))
            entry = st["ed_commons_ships"]
            check(entry["status"] == "error" and "rc=1" in entry["error"],
                  "К1: понижение записано: %r" % entry.get("error"))
            check(entry["last_sync"] == last_sync, "К1: last_sync НЕ тронут")
            # 4) модуль 'all' — НЕ пишется (§2.4 п.1: агрегат/гонки):
            # ok-агрегат + rc=1 -> error по rc_floor, причина про БД в detail,
            # но sync_state остаётся байт-в-байт прежним
            state_p.write_text(json.dumps({
                "ed_commons_ships": {"status": "ok", "last_sync": last_sync},
                "coriolis_modules": {"status": "ok", "last_sync": last_sync},
                "spansh_economy": {"status": "ok", "last_sync": last_sync},
            }), encoding="utf-8")
            before = state_p.read_text(encoding="utf-8")
            res = ss.run_sync("all")
            check(res.status == "error", "all: rc=1 -> error (rc_floor)")
            check("базы данных" in res.detail,
                  "all: причина про БД в detail: %r" % res.detail[:160])
            check(state_p.read_text(encoding="utf-8") == before,
                  "'all': sync_state НЕ тронут")
            # 5) rebuild_db: таймаут -> ключ ed_db (build_db mark не ставил)
            def raise_build_timeout(timeout_s):
                raise subprocess.TimeoutExpired(cmd="mock", timeout=timeout_s)
            ss._run_build = raise_build_timeout
            rb = ss.rebuild_db(timeout_s=5)
            check(rb.status == "error", "rebuild_db таймаут -> error")
            st = json.loads(state_p.read_text(encoding="utf-8"))
            check(st["ed_db"]["status"] == "error"
                  and "таймаут" in st["ed_db"]["error"]
                  and st["ed_db"].get("failed_at"),
                  "rebuild_db: ed_db error записан: %r" % st.get("ed_db"))
        finally:
            (ss.STATE_FILE, ss._run_subprocess, ss._run_build) = orig


def test_detail_cause_first():
    """§2.1: detail = причина ОДНОЙ строкой (≤500) + сепаратор «---» + хвост
    stdout/stderr; успешный путь — detail только хвост. _one_line_cause
    сворачивает переносы/пробелы (образец build_db.flat_error)."""
    check(ss._one_line_cause("a\n b\t c\nd", 500) == "a b c d",
          "свёртка переносов и пробелов")
    check(ss._one_line_cause("x" * 600, 500) == "x" * 500, "лимит причины 500")
    check(ss._with_cause("причина", "хвост") == "причина\n---\nхвост",
          "формат «причина + сепаратор + хвост»")
    check(ss._with_cause("причина", "") == "причина",
          "пустой хвост — сепаратор не добавляется")
    orig = (ss.STATE_FILE, ss._run_subprocess)
    try:
        with tempfile.TemporaryDirectory() as td:
            state_p = Path(td) / "sync_state.json"
            state_p.write_text(json.dumps(
                {"ed_commons_ships": {"status": "ok",
                                      "last_sync": "2026-12-20T00:00:00Z"}}),
                encoding="utf-8")
            ss.STATE_FILE = state_p
            # ошибка (К1): причина первой, хвост после сепаратора
            ss._run_subprocess = lambda script, timeout_s: (1, "", "хвост-stderr")
            res = ss.run_sync("ships")
            first, sep, tail = res.detail.partition("\n---\n")
            check(sep, "сепаратор «---» присутствует: %r" % res.detail[:120])
            check(first and "\n" not in first and len(first) <= 500,
                  "причина — одна строка ≤500: %r" % first)
            check("rc=1" in first, "причина К1: %r" % first)
            check(tail == "хвост-stderr", "хвост после сепаратора: %r" % tail)
            # успех: detail только хвост (без причины и сепаратора)
            state_p.write_text(json.dumps(
                {"ed_commons_ships": {"status": "ok",
                                      "last_sync": "2026-12-20T00:00:00Z"}}),
                encoding="utf-8")
            ss._run_subprocess = lambda script, timeout_s: (0, "ок\n", "")
            res2 = ss.run_sync("ships")
            check("\n---\n" not in res2.detail and res2.status == "ok",
                  "успех: detail только хвост: %r" % res2.detail)
    finally:
        (ss.STATE_FILE, ss._run_subprocess) = orig


def test_sc_mark_pops_error_on_success():
    """§2.5: sc.mark при status!=error убирает остаточный error (прецедент
    шага B ГЧ п.3); sc.flat — однострочная свёртка ≤300 для поля error."""
    tools = str(ROOT / "tools" / "sync")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import sync_common as sc
    with tempfile.TemporaryDirectory() as td:
        state_p = Path(td) / "sync_state.json"
        state_p.write_text(json.dumps({
            "ed_commons_ships": {"status": "error", "error": "старая причина",
                                 "last_sync": "2026-12-20T00:00:00Z"}}),
            encoding="utf-8")
        orig = sc.STATE_FILE
        sc.STATE_FILE = state_p
        try:
            sc.mark("ed_commons_ships", "ok", ships=10)
            entry = json.loads(state_p.read_text(encoding="utf-8"))
            entry = entry["ed_commons_ships"]
            check(entry["status"] == "ok", "статус ok записан")
            check("error" not in entry,
                  "остаточный error убран при status!=error (§2.5)")
            check(entry.get("last_sync") != "2026-12-20T00:00:00Z",
                  "last_sync обновлён mark'ом")
            # status=error — error-поле пишется (свёртка — на стороне вызова)
            sc.mark("ed_commons_ships", "error",
                    error=sc.flat("причина\nмногострочная"))
            entry = json.loads(state_p.read_text(encoding="utf-8"))
            entry = entry["ed_commons_ships"]
            check(entry["status"] == "error"
                  and entry["error"] == "причина многострочная",
                  "error + sc.flat: %r" % entry.get("error"))
            check(len(sc.flat("y" * 500)) <= 300, "sc.flat лимит 300")
            check(sc.flat(None) == "", "sc.flat(None) -> пустая строка")
        finally:
            sc.STATE_FILE = orig


def test_k2_error_flat_at_call_sites():
    """K-2 (QA-план 05-r1): поле error в sync_state.json ВСЕГДА однострочное
    ≤300 (вердикт §2.1 binding). sc.mark сам НЕ сворачивает — свёртка на
    стороне вызова, поэтому проверяются три уровня: (1) юнит sc.flat на
    многострочном длинном входе; (2) поведенческий — mark с вызывной
    свёрткой пишет в tmp-STATE однострочное error; (3) статические якоря —
    все 5 точек mark(error=...) в tools/sync завёрнуты в sc.flat,
    неразвёрнутых вариантов (error=str(e), error=str(e)[:300]) нет."""
    tools = str(ROOT / "tools" / "sync")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import sync_common as sc
    # 1) юнит: многострочный длинный текст -> одна строка ≤300
    long_multi = ('Traceback (most recent call last):\n'
                  '  File "x.py", line 1\n' + "y" * 500)
    flat = sc.flat(long_multi)
    check("\n" not in flat, "sc.flat: в результате нет \\n")
    check(len(flat) <= 300, "sc.flat: длина ≤300 (получено %d)" % len(flat))
    check(flat == " ".join(long_multi.split())[:300],
          "sc.flat: семантика свёртки + лимита")
    # 2) поведенческий: mark(error=sc.flat(...)) в tmp-STATE -> однострочно
    with tempfile.TemporaryDirectory() as td:
        state_p = Path(td) / "sync_state.json"
        orig = sc.STATE_FILE
        sc.STATE_FILE = state_p
        try:
            sc.mark("ed_commons_ships", "error", error=sc.flat(long_multi))
            entry = json.loads(
                state_p.read_text(encoding="utf-8"))["ed_commons_ships"]
            check(entry["status"] == "error", "status=error записан")
            err = entry["error"]
            check(err.count("\n") == 0, "поле error: одна строка")
            check(len(err) <= 300, "поле error: ≤300 (получено %d)" % len(err))
        finally:
            sc.STATE_FILE = orig
    # 3) статические якоря: 5 точек завёрнуты, неразвёрнутых вариантов нет
    expected = {"fetch_ships.py": 1, "fetch_modules.py": 2,
                "fetch_equipment.py": 1, "fetch_mining.py": 1}
    for name, n in expected.items():
        src = (ROOT / "tools" / "sync" / name).read_text(encoding="utf-8")
        check(src.count("error=sc.flat(str(e))") == n,
              "%s: точек error=sc.flat(str(e)) == %d (получено %d)"
              % (name, n, src.count("error=sc.flat(str(e))")))
        check("error=str(e)" not in src,
              "%s: нет неразвёрнутого error=str(e)" % name)
        check("error=str(e)[:300]" not in src,
              "%s: нет error=str(e)[:300] (усечение без свёртки)" % name)


def test_fast_route_unknown_status():
    """§2.3 (симметрично К5): result["status"] ПРИСУТСТВУЕТ, но вне
    {ok, partial, error} при rc∈{0,2} -> error с причиной «неизвестный
    статус...» (раньше молча приводился по rc); поле отсутствует — прежний
    rc-маппинг (контракт фикстур test_fetch_economy_fast)."""
    orig = ss.subprocess
    try:
        for script, call in (
                ("fetch_economy_fast",
                 lambda: ss.fetch_economy_fast(128981216, timeout_s=5.0)),
                ("fetch_route_prices",
                 lambda: ss.fetch_route_prices([128981216], timeout_s=5.0))):
            def fake_run(cmd, **kw):
                return _FakeProc(0, '{"status": "weird", "detail": "d"}', "")
            ss.subprocess = types.SimpleNamespace(
                run=fake_run, TimeoutExpired=subprocess.TimeoutExpired)
            res = call()
            check(res["status"] == "error",
                  "%s: status вне множества -> error (получено %r)"
                  % (script, res["status"]))
            first = res["detail"].split("\n---\n")[0]
            check("неизвестный статус" in first and "weird" in first,
                  "%s: причина первой строкой: %r" % (script, first))
            # поле отсутствует — прежний rc-маппинг (rc=0 -> ok)
            def fake_run_nostatus(cmd, **kw):
                return _FakeProc(0, '{"detail": "d"}', "")
            ss.subprocess = types.SimpleNamespace(
                run=fake_run_nostatus,
                TimeoutExpired=subprocess.TimeoutExpired)
            res2 = call()
            check(res2["status"] == "ok",
                  "%s: status отсутствует — rc-маппинг (получено %r)"
                  % (script, res2["status"]))
    finally:
        ss.subprocess = orig


# -------------------------------------------------------------------- запуск

def _setup_logging():
    td = tempfile.mkdtemp(prefix="ed_test_stage05_log_")
    ss.configure_logging(Path(td) / "app_test.log")
    return td


def _close_app_logger(td):
    logger = logging.getLogger("app")
    for h in logger.handlers:
        h.close()
    logger.handlers.clear()
    ss._log_configured = False
    shutil.rmtree(td, ignore_errors=True)


def main():
    tests = [test_valid_marker_ok,
             test_marker_broken_json_error,
             test_marker_nondict_no_crash,
             test_marker_status_out_of_set,
             test_marker_absent_rc0_contract,
             test_rc_nonzero_error_detail,
             test_rc_fallback_matrix,
             test_rc_guard_caps_status,
             test_run_sync_state_status_paths,
             test_no_marker_no_error_for_plain_scripts,
             test_service_writes_error_state_on_timeout,
             test_detail_cause_first,
             test_fast_route_unknown_status,
             test_sc_mark_pops_error_on_success,
             test_k2_error_flat_at_call_sites]
    td = _setup_logging()
    try:
        for fn in tests:
            fn()
            print("PASS %s" % fn.__name__)
    finally:
        _close_app_logger(td)
    print("OK test_sync_service_stage05: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())