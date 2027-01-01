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
  4. неизвестное происхождение — честная оговорка «не определено», не ложь;
  5. `fetch_region_data` в ветке cache_hit даёт честный `detail` (обещание
     этого пункта было в исходной версии докстринга, но проверок не было —
     закрыт пробел R1 F2 волной W6-A);
  6. СМЕШАННОЕ происхождение (T-1, волна W6-A, находки R1 F1 / R2 P2-1):
     строка «Источник:» И `detail` называют смешанное происхождение и НЕ
     утверждают полный игровой импорт (старый fall-through лгал);
  7. защита от fall-through (T-1): ЛЮБОЕ значение происхождения вне
     четвёрки получает честное «не определено» — НИКОГДА «импорт рынка из
     игры» (принцип D-6);
  8. ЕДИНЫЙ источник текста (`region_cache_origin_phrase`): оконная строка
     и `detail` используют ОДНУ и ту же фразу — утверждения не расходятся.

Красный до: до фикса волны W6-A ветки `mixed`/`unknown` обоих производителей
падали в fall-through «импорт рынка из игры» → проверки п.6-8 падали
(зонд `_scratch/night30-lab/w6a_t1_redprobe.py`).

Сеть не используется; профиль — временный.
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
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


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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


def _mixed_cache() -> dict:
    """Смешанный anchor-кэш (сценарий R1 F1): сетевой синк `--only-anchor`
    (станции source=edsm/spansh) + «Рынок из игры» для другой станции
    (source=game_Market.json, market_import сохраняет чужие станции)."""
    cache = _cache(GAME_SRC)
    cache["systems"].append(
        {"name": "Сосед", "stations": [{"id": 2, "name": "X",
                                        "source": "spansh",
                                        "commodities": []}]})
    return cache


def _write_anchor_cache(ss, anchor: str, sources: list[str]) -> Path:
    """Синтетический anchor-файл региона (свежий generated_at) — читается
    `load_region_cache_any` через fallback с маркером anchor_import."""
    path = ss.region_cache_path(anchor, 1.0, only_anchor=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    stations = [{"id": i + 1, "name": "Станция %d" % (i + 1),
                 "type": "Coriolis", "landing_pads": [],
                 "source": src, "commodities": []}
                for i, src in enumerate(sources)]
    payload = {"meta": {"anchor": anchor, "radius_ly": 1.0,
                        "only_anchor": True, "source": "edsm",
                        "generated_at": _now_iso()},
               "anchor": {"name": anchor},
               "systems": [{"name": anchor, "id64": None,
                            "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                            "distance_ly": 0.0, "stations": stations}]}
    path.write_text(json.dumps(payload, ensure_ascii=False),
                    encoding="utf-8")
    return path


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
        mixed = _mixed_cache()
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

        # 5. fetch_region_data (cache_hit) — честный detail: смешанный кэш
        #    НЕ называет игровым импортом (пробел R1 F2 закрыт).
        _write_anchor_cache(sync_service, ANCHOR, [NET_SRC, GAME_SRC])
        r_mixed = sync_service.fetch_region_data(ANCHOR, 10)
        detail_mixed = str(r_mixed.get("detail") or "")
        check(r_mixed.get("status") == "cache_hit",
              "fetch_region_data: mixed-кэш должен давать cache_hit, получен "
              "%r (detail=%r)" % (r_mixed.get("status"), detail_mixed))
        check("импорт рынка из игры" not in detail_mixed,
              "T-1/D-6: detail ЛЖЁТ — называет mixed-кэш игровым импортом: "
              "%r"
              % detail_mixed)
        check("смешан" in detail_mixed and "якоря" in detail_mixed,
              "T-1: detail не называет смешанное происхождение кэша: %r"
              % detail_mixed)
        check("region_%s_anchor.json"
              % sync_service._region_slug(ANCHOR) in detail_mixed,
              "detail не называет ключ кэша: %r" % detail_mixed)

        # 5b. игровое происхождение — формулировка DEF-017 в detail цела.
        game_anchor = "Riedquat 5523"
        _write_anchor_cache(sync_service, game_anchor, [GAME_SRC])
        r_game = sync_service.fetch_region_data(game_anchor, 10)
        detail_game = str(r_game.get("detail") or "")
        check(r_game.get("status") == "cache_hit",
              "fetch_region_data: игровой кэш должен давать cache_hit: %r"
              % (r_game.get("status"),))
        check("импорт рынка из игры" in detail_game,
              "DEF-017: detail игрового импорта потерял формулировку: %r"
              % detail_game)

        # 6. Смешанное происхождение — строка «Источник:» честна (T-1).
        note_mixed = win._source_note_for_cache(_mixed_cache())
        check(note_mixed, "«Источник:» пуст для смешанного anchor-кэша")
        check("импорт рынка из игры" not in note_mixed,
              "T-1/D-6: строка ЛЖЁТ — утверждает полный игровой импорт для "
              "смешанного кэша: %r" % note_mixed)
        check("смешан" in note_mixed and "якоря" in note_mixed,
              "T-1: строка не называет смешанное происхождение: %r"
              % note_mixed)
        check("2 станции" in note_mixed,
              "T-1: число станций потеряно/склонение сломано: %r" % note_mixed)

        # 7. Защита от fall-through: ЛЮБОЕ неизвестное значение — честное
        #    «не определено», НИКОГДА «импорт рынка из игры» (принцип D-6).
        phrase_odd = sync_service.region_cache_origin_phrase(
            "гипотетическое-пятое-происхождение")
        check("не определено" in phrase_odd,
              "T-1: fall-through хелпера не честный — %r" % phrase_odd)
        check("импорт рынка из игры" not in phrase_odd,
              "T-1: fall-through хелпера утверждает игровой импорт — %r"
              % phrase_odd)
        orig_origin = sync_service.region_cache_market_origin
        try:
            sync_service.region_cache_market_origin = \
                lambda cache: "гипотетическое-пятое-происхождение"
            note_odd = win._source_note_for_cache(_cache(GAME_SRC))
        finally:
            sync_service.region_cache_market_origin = orig_origin
        check("импорт рынка из игры" not in note_odd,
              "T-1: fall-through окна утверждает игровой импорт при "
              "неизвестном значении происхождения — %r" % note_odd)
        check("не определено" in note_odd,
              "T-1: fall-through окна не честный — %r" % note_odd)

        # 8. ЕДИНЫЙ источник текста: строка окна и detail используют ОДНУ
        #    фразу (region_cache_origin_phrase) — утверждения не расходятся.
        for cache, label in ((_cache(GAME_SRC), "game"),
                             (_cache(NET_SRC), "network"),
                             (_mixed_cache(), "mixed"),
                             (blank, "unknown")):
            origin = sync_service.region_cache_market_origin(cache)
            phrase = sync_service.region_cache_origin_phrase(origin)
            note = win._source_note_for_cache(cache)
            check(phrase in (note or ""),
                  "единый текст: окно (%s) не содержит фразу хелпера %r — "
                  "%r" % (label, phrase, note))
        detail_phrase_mixed = sync_service.region_cache_origin_phrase(
            "mixed")
        check(detail_phrase_mixed in detail_mixed,
              "единый текст: detail (%s) не содержит фразу хелпера — %r"
              % (detail_mixed, detail_phrase_mixed))
    finally:
        win.close()

    print("OK test_wm_d6_source_origin_honest: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())