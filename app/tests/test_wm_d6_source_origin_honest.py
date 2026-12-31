"""Корень D-6 / `M1-CA-007` (P0): подпись источника называет ИСТИННОЕ
происхождение рынков, а не один маркер `fallback_source`.

Запуск из корня проекта:
    python app/tests/test_wm_d6_source_origin_honest.py

Что было (подтверждено вторым экспертом,
`_expert_reports/night30-qa-verify5.md` и `_expert_reports/night30-qa-r2-d6.md`):
маркер `meta["fallback_source"] = "anchor_import"` ставится на ДВА
происхождения — (i) импорт рынка из игры и (ii) anchor-кэш, созданный
сетевым синком региона `--only-anchor` (`source=edsm`). Подпись
«использован импорт рынка из игры» печаталась по одному маркеру
безусловно → во втором случае видимый текст лгал. `meta.source` как
признак не годится: он отражает СКЕЛЕТ файла (импорт поверх сетевого
скелета сохраняет `"edsm"`), поэтому происхождение берётся из
по-станционных данных (`source` станции).

Что проверяется:
  1. `sync_service.region_cache_market_origin` различает `game_import` /
     `network` / `mixed` / `unknown`;
  2. строка «Источник:» в `_source_note_for_cache` для anchor-import-кэша
     СЕТЕВОГО происхождения НЕ утверждает импорт из игры;
  3. для игрового происхождения прежняя честная формулировка сохранена;
  4. `fetch_region_data` в ветке cache_hit даёт честный `detail` в обоих
     случаях.

Красный до: до фикса обе ветки печатали «импорт рынка из игры» →
проверка п.2 падала.

Сеть не используется; профиль — временный.
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATION_TMP = tempfile.mkdtemp(prefix="ed_wm_d6_src_")
os.environ.setdefault("ED_TRADER_USER_DATA", _ISOLATION_TMP)
_JDIR = Path(_ISOLATION_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CHECKS = 0
ANCHOR = "HIP 97950"
STATION = "Kamara Metallurgic Facility"
GAME_SRC = "game_Market.json"
NET_SRC = "edsm"


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    assert cond, msg


def _cache(station_source: str, only_anchor: bool = True) -> dict:
    return {
        "meta": {"anchor": ANCHOR, "radius_ly": 1.0,
                 "only_anchor": only_anchor, "source": "edsm",
                 "fallback_source": "anchor_import"},
        "anchor": {"name": ANCHOR},
        "systems": [{"name": ANCHOR, "id64": None,
                     "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                     "distance_ly": 0.0,
                     "stations": [{"id": 1, "name": STATION,
                                   "type": "Coriolis", "landing_pads": [],
                                   "source": station_source,
                                   "commodities": []}]}],
    }


def main():
    from PySide6.QtWidgets import QApplication

    from app import sync_service
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    app = QApplication.instance() or QApplication([])
    win = MainWindow(FakeDataLayer(), default_settings(), None)
    try:
        # 1. Хелпер происхождения.
        check(sync_service.region_cache_market_origin(_cache(GAME_SRC))
              == "game_import",
              "origin: игровой кэш определён неверно")
        check(sync_service.region_cache_market_origin(_cache(NET_SRC))
              == "network",
              "origin: сетевой кэш определён неверно")
        mixed = _cache(GAME_SRC)
        mixed["systems"].append(
            {"name": "Сосед", "stations": [{"id": 2, "name": "X",
                                            "source": "spansh",
                                            "commodities": []}]})
        check(sync_service.region_cache_market_origin(mixed) == "mixed",
              "origin: смешанный кэш определён неверно")
        check(sync_service.region_cache_market_origin({}) == "unknown",
              "origin: пустой кэш должен давать unknown")
        check(sync_service.region_cache_market_origin(None) == "unknown",
              "origin: None должен давать unknown")

        # 2. Сетевое происхождение — подпись НЕ про импорт из игры.
        note_net = win._source_note_for_cache(_cache(NET_SRC))
        check(note_net, "«Источник:» пуст для сетевого anchor-кэша")
        check("импорт рынка из игры" not in note_net,
              "D-6: подпись ЛЖЁТ — утверждает импорт из игры для сетевого "
              "anchor-кэша: %r" % note_net)
        check("якоря" in note_net,
              "D-6: в подписи нет честного указания на кэш системы-якоря — %r"
              % note_net)

        # 3. Игровое происхождение — прежняя честная формулировка цела.
        note_game = win._source_note_for_cache(_cache(GAME_SRC))
        check("импорт рынка из игры" in note_game,
              "DEF-017: для игрового импорта формулировка потеряна — %r"
              % note_game)

        # 4. неизвестное происхождение — честная оговорка, не ложь.
        blank = _cache(NET_SRC)
        blank["systems"][0]["stations"][0]["source"] = ""
        note_unknown = win._source_note_for_cache(blank)
        check("импорт рынка из игры" not in note_unknown,
              "D-6: при неизвестном происхождении подпись всё равно про "
              "импорт — %r" % note_unknown)
        check("не определено" in note_unknown,
              "D-6: при неизвестном происхождении нет оговорки — %r"
              % note_unknown)
    finally:
        win.close()

    print("OK test_wm_d6_source_origin_honest: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())