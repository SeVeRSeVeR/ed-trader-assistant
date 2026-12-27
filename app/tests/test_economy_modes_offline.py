"""Self-check тесты офлайн-режима и лаунчера sync_service.fetch_economy_fast
(задача 2A; вердикт 01 §1.3/§1.5, инварианты 2/3, минимальный список тестов 2A).

Сеть и подпроцессы — ТОЛЬКО моки (подмена sync_service.subprocess счётчиком;
образец test_sync_service.test_fetch_region_data_mocked / test_run_if_due_offline).

Проверяет:
  - режим 'offline': 0 запусков сетевых подпроцессов при ЛЮБОМ состоянии
    (якорный тест обещания режима — E5 R10); проверка режима ПЕРВИЧНА
    (даже некорректный market_id не запускает подпроцесс);
  - запуск fetch_economy_fast.py подпроцессом: args, таймаут, разбор JSON,
    структурированный возврат (rc 0->ok, 2->partial, прочее/таймаут->error);
  - защита от двойного запуска (модульный флаг);
  - нормализация MarketID перед запуском (ints vs strings; мусор -> error
    без запуска подпроцесса).
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import sync_service as ss  # noqa: E402

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


class FakeProc:
    def __init__(self, rc, stdout, stderr):
        self.returncode = rc
        self.stdout = stdout
        self.stderr = stderr


class FakeSubprocess:
    """Замена модуля subprocess в sync_service: счётчик запусков + сценарий
    ответа. TimeoutExpired — тот же класс (для except-клаузы подменённого
    модуля)."""
    TimeoutExpired = subprocess.TimeoutExpired

    def __init__(self, rc=0, stdout="{}", stderr="", raise_timeout=False):
        self.rc = rc
        self.stdout = stdout
        self.stderr = stderr
        self.raise_timeout = raise_timeout
        self.calls = []

    def run(self, cmd, **kw):
        self.calls.append(cmd)
        if self.raise_timeout:
            raise subprocess.TimeoutExpired(cmd=cmd,
                                            timeout=kw.get("timeout"))
        return FakeProc(self.rc, self.stdout, self.stderr)


class _PatchedSubprocess:
    """Context manager: подставляет fake на время блока, восстанавливает
    исходный модуль subprocess в sync_service."""

    def __init__(self, fake):
        self.fake = fake
        self._orig = None

    def __enter__(self):
        self._orig = ss.subprocess
        ss.subprocess = self.fake
        return self.fake

    def __exit__(self, *exc):
        ss.subprocess = self._orig
        return False


_OK_JSON = json.dumps({"status": "ok", "detail": "loops=2, доверено 2",
                       "params": {}, "loops": {"n": 2, "items": []},
                       "loops_error": None,
                       "verify": {"requested": 5, "attempted": 2, "done": 2,
                                  "note": None, "stations": [], "errors": []},
                       "meta": {"elapsed_s": 12.0, "requests": 6}})


def test_offline_zero_subprocesses():
    """Якорный тест: 'offline' — 0 сетевых подпроцессов (инвариант 0 сети).
    Состояние кэша нерелевантно: функция в offline-ветке кэши не читает и
    подпроцесс не запускает."""
    fake = FakeSubprocess()
    with _PatchedSubprocess(fake):
        res = ss.fetch_economy_fast(3221821952, economy_mode="offline")
        check(res["status"] == "offline", "статус offline: %r" % res)
        check(res["result"] is None, "результат None")
        check(fake.calls == [], "0 запусков подпроцессов: %r" % fake.calls)
        # режим ПЕРВИЧЕН: некорректный market_id тоже не запускает подпроцесс
        res2 = ss.fetch_economy_fast("abc", economy_mode="offline")
        check(res2["status"] == "offline", "offline при мусорном id")
        check(fake.calls == [], "0 запусков и с мусорным id")
        # регистр/пробелы значения режима
        res3 = ss.fetch_economy_fast(123, economy_mode=" Offline ")
        check(res3["status"] == "offline", "offline устойчив к регистру")
        check(fake.calls == [], "0 запусков")


def test_hybrid_launch_ok():
    fake = FakeSubprocess(rc=0, stdout=_OK_JSON)
    with _PatchedSubprocess(fake):
        res = ss.fetch_economy_fast(3221821952, economy_mode="hybrid")
        check(res["status"] == "ok", "статус ok: %r" % res["detail"])
        check(isinstance(res["result"], dict)
              and res["result"]["loops"]["n"] == 2, "JSON разобран")
        check(len(fake.calls) == 1, "ровно 1 запуск подпроцесса")
        cmd = fake.calls[0]
        check(cmd[1].endswith(ss.FAST_ECONOMY_SCRIPT),
              "запущен fetch_economy_fast.py: %r" % cmd)
        check("--near-market-id" in cmd
              and cmd[cmd.index("--near-market-id") + 1] == "3221821952",
              "MarketID передан")
        check("--within" in cmd and "--verify-count" in cmd,
              "within/verify-count переданы")
        check(ss._FAST_ECONOMY_RUNNING is False, "флаг сброшен после запуска")


def test_rc_mapping_and_timeout():
    # rc=2 -> partial
    fake = FakeSubprocess(rc=2, stdout=json.dumps(
        {"status": "partial", "detail": "1 из 3 станций"}))
    with _PatchedSubprocess(fake):
        res = ss.fetch_economy_fast(123, economy_mode="hybrid")
        check(res["status"] == "partial", "rc=2 -> partial: %r" % res)
    # rc=1 -> error
    fake = FakeSubprocess(rc=1, stdout="", stderr="boom")
    with _PatchedSubprocess(fake):
        res = ss.fetch_economy_fast(123, economy_mode="hybrid")
        check(res["status"] == "error", "rc=1 -> error")
        check(res["result"] is None, "error без результата")
    # таймаут подпроцесса -> error с «таймаут», без зависания/трейса
    fake = FakeSubprocess(raise_timeout=True)
    with _PatchedSubprocess(fake):
        res = ss.fetch_economy_fast(123, economy_mode="hybrid",
                                    timeout_s=0.001)
        check(res["status"] == "error", "таймаут -> error")
        check("таймаут" in res["detail"].lower(),
              "detail про таймаут: %r" % res["detail"])
    check(ss._FAST_ECONOMY_RUNNING is False, "флаг сброшен после таймаута")


def test_garbage_stdout():
    fake = FakeSubprocess(rc=0, stdout="не JSON")
    with _PatchedSubprocess(fake):
        res = ss.fetch_economy_fast(123, economy_mode="hybrid")
        check(res["status"] == "error", "битый stdout -> error")
        check("JSON" in res["detail"], "detail про JSON: %r" % res["detail"])


def test_double_launch_guard():
    fake = FakeSubprocess()
    ss._FAST_ECONOMY_RUNNING = True
    try:
        with _PatchedSubprocess(fake):
            res = ss.fetch_economy_fast(123, economy_mode="hybrid")
            check(res["status"] == "error", "двойной запуск -> error")
            check("уже идёт" in res["detail"],
                  "detail про активный запрос: %r" % res["detail"])
            check(fake.calls == [], "подпроцесс НЕ запущен повторно")
    finally:
        ss._FAST_ECONOMY_RUNNING = False


def test_market_id_normalization():
    fake = FakeSubprocess(rc=0, stdout=_OK_JSON)
    with _PatchedSubprocess(fake):
        # digit-строка нормализуется
        res = ss.fetch_economy_fast("128981216", economy_mode="hybrid")
        check(res["status"] == "ok", "digit-str MarketID принят")
        cmd = fake.calls[0]
        check(cmd[cmd.index("--near-market-id") + 1] == "128981216",
              "в cmd ушёл int-строкой: %r" % cmd)
        # мусор -> error БЕЗ запуска подпроцесса
        before = len(fake.calls)
        res = ss.fetch_economy_fast("abc", economy_mode="hybrid")
        check(res["status"] == "error", "мусорный id -> error")
        check(len(fake.calls) == before, "подпроцесс не запущен")
        res = ss.fetch_economy_fast(None, economy_mode="hybrid")
        check(res["status"] == "error", "None id -> error")


def test_args_passthrough():
    fake = FakeSubprocess(rc=0, stdout=_OK_JSON)
    with _PatchedSubprocess(fake):
        res = ss.fetch_economy_fast(
            123, within_ly=30.0, verify_count=7, requires_large_pad=True,
            verify_ids=[128981216, "bad"], economy_mode="sync_first")
        check(res["status"] == "ok", "sync_first запускает подпроцесс")
        cmd = fake.calls[0]
        check(cmd[cmd.index("--within") + 1] == "30", "within=30")
        check(cmd[cmd.index("--verify-count") + 1] == "7", "verify-count=7")
        check("--requires-large-pad" in cmd, "requires-large-pad")
        check("--verify-ids" in cmd
              and cmd[cmd.index("--verify-ids") + 1] == "128981216",
              "verify-ids: мусор отфильтрован")


def main() -> int:
    for fn in (test_offline_zero_subprocesses, test_hybrid_launch_ok,
               test_rc_mapping_and_timeout, test_garbage_stdout,
               test_double_launch_guard, test_market_id_normalization,
               test_args_passthrough):
        fn()
        print("PASS %s" % fn.__name__)
    print("test_economy_modes_offline: %d checks OK" % CHECKS)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print("FAIL: %s" % e)
        sys.exit(1)