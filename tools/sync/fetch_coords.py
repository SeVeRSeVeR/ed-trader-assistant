"""Синхронизация координат систем: EDSM api-v1 -> data/economy/system_coords.json.

Зачем: в ed.db у econ_systems x/y/z = 0.0 (координат у Spansh-дампов нет) — для
межсистемной модели времени (app-spec §4, GAPS/риск 2 отчёта 06a) нужны реальные
координаты систем из EDSM (docs/sources.md №1).

Эндпоинт (сверено лично 2026-12-27):
  GET https://www.edsm.net/api-v1/system?systemName=<имя>&showCoordinates=1
    -> {"name": ..., "coords": {"x":..,"y":..,"z":..}, ...}
  БЕЗ showCoordinates=1 эндпоинт отдаёт минимум {"name": ...}; id64 эндпоинт НЕ
  отдаёт — берётся из локального снимка Spansh (data/economy/snapshots/, поле
  system.id64, там же у fetch_economy) и может быть None, если снимка нет.
Системы — список имён из data/economy/systems.json (тот же файл, что у
fetch_economy; список расширяется пользователем).

Pacing (GAPS ED-8 — rate-limit EDSM не документирован, серия быстрых запросов
-> 503): пауза >= 2 с между системами (PAUSE_S, как в fetch_economy) + backoff
429/5xx (экспоненциальный 2/4/8 с, до 3 повторов на систему).

Результат: data/economy/system_coords.json — {имя: {id64, x, y, z}} (id64 — из
локального снимка Spansh или None); существующие записи других систем сохраняются
(merge). Статус — sync_state.json, ключ
'system_coords' (ok / partial / error). Коды возврата: 0 — все ok; 2 — partial;
1 — все системы не загружены (error). Файл НЕ трогает economy-sync — при сбое
сеть только mark('system_coords','error') + exit 1.
"""
import json
import sys
import time
import urllib.error
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sync_common as sc
import fetch_economy

SOURCE = "system_coords"
BASE = "https://www.edsm.net/api-v1/system"
DEST = sc.DATA / "economy" / "system_coords.json"
PAUSE_S = 2.0          # >= 2 с между системами (ED-8 conservative pacing)
RETRIES = 3            # попыток на систему при 429/5xx/сетевых ошибках
BACKOFF_BASE = 2.0     # backoff: 2, 4, 8 с


def load_coords():
    if DEST.exists():
        try:
            data = json.loads(DEST.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception as e:
            sc.log(SOURCE, "system_coords.json не разобран (%s) — перезаписываю" % e, "WARN")
    return {}


def snapshot_id64(name):
    """id64 системы из самого свежего локального снимка Spansh (или None).

    EDSM api-v1/system id64 не отдаёт (сверено 2026-12-27); снимки fetch_economy
    его содержат — офлайн-перекрёстный источник без лишних сетевых вызовов.
    """
    snaps = sorted(sc.data_read_path("economy/snapshots").glob("*/*.json"),
                   reverse=True)
    for f in snaps:
        try:
            sysd = json.loads(f.read_text(encoding="utf-8")).get("system") or {}
        except Exception:
            continue
        if sysd.get("name") == name and sysd.get("id64") is not None:
            return sysd["id64"]
    return None


def fetch_system(name):
    """Одна система с backoff на 429/5xx; возвращает {id64, x, y, z} или бросает."""
    url = "%s?systemName=%s&showCoordinates=1" % (BASE, urllib.parse.quote(name))
    last = None
    for attempt in range(RETRIES):
        try:
            data = sc.http_get_json(url, timeout=30, retries=1)
            if not isinstance(data, dict):
                raise ValueError("ответ EDSM не объект: %s" % str(data)[:200])
            coords = data.get("coords") or {}
            if coords.get("x") is None or coords.get("y") is None or coords.get("z") is None:
                raise ValueError("ответ EDSM без coords для '%s': %s"
                                 % (name, str(data)[:200]))
            return {"id64": data.get("id64") if data.get("id64") is not None
                    else snapshot_id64(name),
                    "x": coords["x"], "y": coords["y"], "z": coords["z"]}
        except urllib.error.HTTPError as e:
            last = e
            if e.code != 429 and e.code < 500:
                raise  # остальные 4xx (400/404/403) — повтор бессмысленен
            if attempt < RETRIES - 1:
                pause = BACKOFF_BASE * (2 ** attempt)
                sc.log(SOURCE, "%s: HTTP %d — backoff %.0f с" % (name, e.code, pause), "WARN")
                time.sleep(pause)
        except Exception as e:
            last = e
            if attempt < RETRIES - 1:
                pause = BACKOFF_BASE * (2 ** attempt)
                sc.log(SOURCE, "%s: %s — backoff %.0f с" % (name, e, pause), "WARN")
                time.sleep(pause)
    raise last


def main():
    systems = fetch_economy.load_systems()
    sc.log(SOURCE, "start: %d систем -> %s" % (len(systems), DEST.relative_to(sc.ROOT)))
    coords = load_coords()
    ok, errors = 0, []
    for i, name in enumerate(systems):
        try:
            coords[name] = fetch_system(name)
            ok += 1
            sc.log(SOURCE, "%s: id64=%s coords=(%.1f, %.1f, %.1f)"
                   % (name, coords[name]["id64"],
                      coords[name]["x"], coords[name]["y"], coords[name]["z"]))
        except Exception as e:
            errors.append(name)
            sc.log(SOURCE, "%s: error %s" % (name, e), "ERROR")
        if i < len(systems) - 1:
            time.sleep(PAUSE_S)
    if ok:
        DEST.parent.mkdir(parents=True, exist_ok=True)
        DEST.write_text(json.dumps(coords, ensure_ascii=False, indent=2), encoding="utf-8")
        status = "ok" if not errors else "partial"
        # убрать stale 'error' от предыдущего неудачного прогона (sc.mark только update)
        state = sc.read_state()
        state.get(SOURCE, {}).pop("error", None)
        sc.save_state(state)
        sc.mark(SOURCE, status, systems_ok=ok, systems_failed=errors,
                path=str(DEST.relative_to(sc.ROOT)))
        sc.log(SOURCE, "%s: %d/%d систем -> %s" % (status, ok, len(systems),
               DEST.relative_to(sc.ROOT)))
        return 0 if not errors else 2
    sc.mark(SOURCE, "error", error="все системы не загружены")
    sc.log(SOURCE, "error: не загружена ни одна система", "ERROR")
    return 1


if __name__ == "__main__":
    sys.exit(main())