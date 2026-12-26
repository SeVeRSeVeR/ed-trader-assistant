"""Запуск всех синхронизаций последовательно: ships -> modules -> economy.

Использование: python tools/sync/run_all.py
Результат каждой синхронизации — в data/sync_state.json и logs/sync.log.
Код возврата: 0 — всё ok; 1 — есть ошибки; 2 — economy partial (часть систем не грузилась).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_ships
import fetch_modules
import fetch_economy
import sync_common as sc


def main():
    results = {}
    for name, mod in (("ships", fetch_ships), ("modules", fetch_modules), ("economy", fetch_economy)):
        sc.log("run_all", "=== %s ===" % name)
        results[name] = mod.main()
    rc = 0 if all(v == 0 for v in results.values()) else (2 if results.get("economy") == 2 else 1)
    sc.log("run_all", "итог: ships=%d modules=%d economy=%d -> rc=%d"
           % (results["ships"], results["modules"], results["economy"], rc))
    return rc


if __name__ == "__main__":
    sys.exit(main())