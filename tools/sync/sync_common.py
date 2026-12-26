"""Общая инфраструктура синхронизации данных: логи, состояние, HTTP (stdlib only)."""
import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
LOGS = ROOT / "logs"
STATE_FILE = DATA / "sync_state.json"
LOG_FILE = LOGS / "sync.log"
UA = "EliteDangerous-project-sync/1.0"


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(source, msg, level="INFO"):
    LOGS.mkdir(parents=True, exist_ok=True)
    line = "%s [%s] [%s] %s" % (now_iso(), level, source, msg)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line)


def read_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_state(state):
    DATA.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def mark(source, status, **details):
    """Фиксация последней синхронизации источника в data/sync_state.json."""
    state = read_state()
    entry = state.get(source, {})
    entry.update({"last_sync": now_iso(), "status": status, **details})
    state[source] = entry
    save_state(state)


def http_get(url, timeout=30, retries=3, pause=2.0):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    last = None
    for i in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            last = e
            if i < retries - 1:
                time.sleep(pause * (i + 1))
    raise last


def http_get_json(url, **kw):
    return json.loads(http_get(url, **kw).decode("utf-8"))


def http_download(url, dest, timeout=120, chunk=1 << 20):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        while True:
            b = r.read(chunk)
            if not b:
                break
            f.write(b)
    return dest.stat().st_size