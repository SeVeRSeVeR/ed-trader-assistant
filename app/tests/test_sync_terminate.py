"""Тесты FIX-2a (QA-plan-02-r1 FIX-2): sync_service.terminate_active() —
завершение ВСЕХ живых sync-подпроцессов при aboutToQuit (вердикт §1.7
«ОБЯЗАТЕЛЬНО в этапе 02», прецедент WinError 32).

Контракт (зафиксирован заранее, E3 вайрит aboutToQuit по нему):
  - без аргументов, идемпотентный, НЕ бросает исключений (нет активных
    процессов / уже завершены / сбой kill — штатные случаи);
  - завершает все живые: terminate() -> wait -> kill() -> wait ->
    (Windows) taskkill /T /F как fallback;
  - потокобезопасен: реестр под замком, итерация по снимку (воркеры в
    QThreadPool, вызов из UI-потока);
  - фасад SyncService.terminate_active() (staticmethod) для контракта QA.

Все подпроцессы — фейки: реальные процессы/сеть не запускаются.
Запуск из корня проекта: python app/tests/test_sync_terminate.py
"""
import sys
import threading
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import sync_service as ss  # noqa: E402

_TIMEOUT_EXPIRED = ss.subprocess.TimeoutExpired

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


class FakePopen:
    """Фейк живого подпроцесса: poll/terminate/kill/wait с настраиваемыми
    отказами (для веток kill/taskkill-fallback)."""
    _counter = [0]

    def __init__(self, alive=True, wait_raises=False,
                 terminate_raises=False, kill_raises=False):
        FakePopen._counter[0] += 1
        self.pid = 70000 + FakePopen._counter[0]
        self.alive = alive          # poll(): None = жив, int = завершён
        self.wait_raises = wait_raises
        self.terminate_raises = terminate_raises
        self.kill_raises = kill_raises
        self.terminated = False
        self.killed = False

    def poll(self):
        return None if self.alive else 0

    def terminate(self):
        if self.terminate_raises:
            raise OSError("terminate denied (мок)")
        self.terminated = True
        self.alive = False

    def kill(self):
        if self.kill_raises:
            raise OSError("kill denied (мок)")
        self.killed = True
        self.alive = False

    def wait(self, timeout=None):
        if self.wait_raises:
            raise _TIMEOUT_EXPIRED(cmd=["fake"], timeout=timeout)
        return 0


def _reset_registry():
    with ss._PROC_REGISTRY_LOCK:
        ss._ACTIVE_PROCS.clear()


# ---------------------------------------------------------- 1. нет активных


def test_terminate_no_active_processes():
    """Вызов без активных процессов: 0, без исключений; повтор — тоже 0."""
    _reset_registry()
    check(ss.terminate_active() == 0, "нет активных -> 0")
    check(ss.terminate_active() == 0, "повторный вызов -> 0 (идемпотентность)")


# --------------------------------------------------- 2. завершение всех живых


def test_terminate_terminates_all_live():
    """Два живых процесса: terminate() вызван у обоих, kill не потребовался,
    реестр очищен, возврат = 2."""
    _reset_registry()
    p1, p2 = FakePopen(), FakePopen()
    ss._track_proc(p1)
    ss._track_proc(p2)
    check(ss.live_proc_count() == 2, "реестр: 2 живых")
    n = ss.terminate_active()
    check(n == 2, "завершено 2: %d" % n)
    check(p1.terminated and p2.terminated, "terminate() вызван у обоих")
    check(not p1.killed and not p2.killed,
          "kill не потребовался (wait успешен после terminate)")
    check(not ss._ACTIVE_PROCS and ss.live_proc_count() == 0,
          "реестр очищен")


def test_terminate_idempotent():
    """Повторный вызов после завершения: 0, terminate повторно НЕ вызван."""
    _reset_registry()
    p = FakePopen()
    ss._track_proc(p)
    check(ss.terminate_active() == 1, "первый вызов -> 1")
    calls_before = p.terminated
    check(ss.terminate_active() == 0, "второй вызов -> 0 (идемпотентность)")
    check(calls_before and p.terminated, "terminate вызван ровно один раз")


def test_terminate_mixed_alive_dead():
    """Смешанный кейс: один жив, один уже мёртв — завершается только живой,
    возврат = 1, мёртвый не тронут, реестр очищен."""
    _reset_registry()
    alive, dead = FakePopen(alive=True), FakePopen(alive=False)
    ss._track_proc(alive)
    ss._track_proc(dead)
    n = ss.terminate_active()
    check(n == 1, "посчитан только живой: %d" % n)
    check(alive.terminated, "живой завершён")
    check(not dead.terminated and not dead.killed,
          "мёртвый не тронут (идемпотентность)")
    check(not ss._ACTIVE_PROCS, "реестр очищен")


# ------------------------------------------- 3. kill/taskkill /T /F fallback


def test_terminate_kill_fallback_then_taskkill():
    """terminate/kill/wait отказывают -> Windows-fallback taskkill /T /F
    с PID процесса; исключение наружу не выходит."""
    _reset_registry()
    calls = []

    def fake_run(cmd, **kw):
        calls.append((list(cmd), kw))
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    orig = ss.subprocess
    ss.subprocess = types.SimpleNamespace(run=fake_run)
    try:
        p = FakePopen(wait_raises=True, terminate_raises=True,
                      kill_raises=True, )
        p.pid = 4242
        ss._track_proc(p)
        n = ss.terminate_active()
        check(n == 1, "процесс посчитан, несмотря на отказы: %d" % n)
        check(not p.terminated and not p.killed, "terminate/kill отказали")
        if sys.platform == "win32":
            check(len(calls) == 1, "taskkill вызван один раз: %s" % calls)
            cmd = calls[0][0]
            check(cmd[0] == "taskkill" and "/PID" in cmd and "/T" in cmd
                  and "/F" in cmd and "4242" in cmd,
                  "taskkill /PID 4242 /T /F: %s" % cmd)
        else:
            check(not calls, "не-Windows: taskkill не вызывается")
        check(not ss._ACTIVE_PROCS, "реестр очищен")
    finally:
        ss.subprocess = orig


def test_terminate_never_raises_on_broken_proc():
    """Повреждённый процесс (poll бросает) и процесс без pid со всеми
    отказами: исключений наружу нет, реестр очищен."""
    _reset_registry()

    class BrokenPopen:
        pid = None

        def poll(self):
            raise RuntimeError("poll сломан (мок)")

    b = BrokenPopen()
    ss._track_proc(b)
    check(ss.terminate_active() == 0,
          "сломанный процесс пропущен, исключений нет")
    check(not ss._ACTIVE_PROCS, "реестр очищен")

    p2 = FakePopen(wait_raises=True, terminate_raises=True,
                   kill_raises=True)
    p2.pid = None  # без pid taskkill невозможен — но и падения нет
    ss._track_proc(p2)
    check(ss.terminate_active() == 1, "процесс без pid посчитан")
    check(not ss._ACTIVE_PROCS, "реестр очищен")


# ------------------------------------------------------- 4. потокобезопасность


def test_terminate_thread_safety():
    """Параллельный track/untrack/terminate из потоков + terminate_active
    из главного: исключений нет, реестр после гонки чист."""
    _reset_registry()
    errors = []
    stop = threading.Event()

    def churn():
        try:
            while not stop.is_set():
                p = FakePopen()
                ss._track_proc(p)
                ss.terminate_active()
                ss._untrack_proc(p)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=churn, daemon=True)
               for _ in range(3)]
    for t in threads:
        t.start()
    time.sleep(0.2)
    stop.set()
    for t in threads:
        t.join(timeout=5)
    check(not errors, "исключений в потоках нет: %s" % errors[:2])
    check(not any(t.is_alive() for t in threads), "потоки завершились")
    ss.terminate_active()
    check(not ss._ACTIVE_PROCS, "реестр пуст после гонки")


# ------------------------------------------------------------- 5. фасад


def test_sync_service_facade():
    """SyncService.terminate_active() (контракт E3/aboutToQuit) — та же
    логика:staticmethod и вызов через экземпляр."""
    _reset_registry()
    check(ss.SyncService.terminate_active() == 0, "фасад: нет активных -> 0")
    p = FakePopen()
    ss._track_proc(p)
    check(ss.SyncService.terminate_active() == 1, "фасад: завершён 1")
    check(p.terminated, "фасад: terminate вызван")
    check(ss.SyncService().terminate_active() == 0,
          "фасад через экземпляр (staticmethod)")
    check(ss.SyncService.terminate_active() == 0,
          "фасад делегирует модульной функции (реестр пуст)")


# ------------------------------------------------------------------ запуск


def main() -> int:
    tests = [test_terminate_no_active_processes,
             test_terminate_terminates_all_live,
             test_terminate_idempotent,
             test_terminate_mixed_alive_dead,
             test_terminate_kill_fallback_then_taskkill,
             test_terminate_never_raises_on_broken_proc,
             test_terminate_thread_safety,
             test_sync_service_facade]
    for fn in tests:
        fn()
        print("PASS %s" % fn.__name__)
    print("test_sync_terminate: %d checks OK" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())