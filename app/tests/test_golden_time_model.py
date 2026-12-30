"""Golden-тест модели времени: CR/час цепочки (chain_engine) vs CR/час
региональной строки (trade_engine v2). Пункт 17 этапа 06B (N1-7b, F-TR-7).

ЦЕЛЬ — ИЗМЕРИТЬ И ЗАФИКСИРОВАТЬ ТЕКУЩЕЕ расхождение, а НЕ чинить его:
решение о каноничной модели времени принимает главный чат по результатам
этого теста (вердикт N5-r2 §4.4: правка вслепую = риск сломать работающие
числа). UI в этом тесте НЕ меняётся.

ЧТО ИЗМЕРЯЕТСЯ (синтетический детерминированный фикстур-регион, БЕЗ сети):
  T1. Одна и та же функция estimate_time_min (trade_engine) даёт РАЗНОЕ время
      для сопоставимого плеча 10 ly (1 хоп при jump_range=15):
        - лега цепочки: estimate_time_min([10.0], 1, adapter) = 5.0 мин
          (перелёт 1 хоп × t_jump 4 × SCO 0.5 + 1 посадка t_dock 3);
        - региональная строка (петля A->B->A): estimate_time_min([10, 10], 3)
          = 13.0 мин (2 плеча × 2.0 + 3 посадки × 3.0).
      Отношение времён на сопоставимое плечо: 13.0 / 5.0 = 2.6x.
      Цепочки идут через _time_adapter (chain_engine) — TradeConfig с
      дефолтами v1; региональная строка — TradeConfig из настроек корабля.
  T2. При ВЫРАВНИВАННЫХ входах (трюм 30 т, капитал 10 млн у обоих движков)
      сводка лучшей цепочки (n_legs=3, closed) даёт 276000.0 CR/ч против
      152307.692308 CR/ч лучшей региональной строки: отношение 1.812121x.
      Механизм: цепочка суммирует прибыль ВСЕХ торговых лег, а время каждой
      леги — одно SCO-плечо + 1 посадка (лега возврата часто порожняя, но
      своё время 5 мин несёт); региональная строка платит полное время
      обратного рейса (2 плеча + 3 посадки) за прибыль одной ноги.
  T3. РАСХОЖДЕНИЕ МАСШТАБА FA1 (~9-10x): в живом прогоне FA1 (отчёт
      _expert_reports/night28-06a-FA1.md, F-TR-7) региональная строка
      10.4 ly / 13.0 мин давала 731 031 CR/ч, сводка цепочки — 6 687 180
      CR/ч (отношение ~9.15x). На фикстуре тот же порядок воспроизводится
      при РАЗНЫХ входах двух поверхностей: трюм цепочки 30 т (параметр
      вкладки «Сложные маршруты», дефолт) против трюма корабля 6 т
      (TradeConfig из настроек): 276000.0 / 30461.538462 = 9.060606x.
      Вывод для решения ГЧ: расхождение складывается из (а) модели времени
      на плечо (2.6x), (б) агрегации прибыли по легам vs одной петле
      (1.3x при выравниванных входах) и (в) разных входов трюма/капитала
      UI-поверхностей (до ~5x в живых настройках).

ВОСПРОИЗВОДИМОСТЬ: фикстур — синтетический региональный кэш (3 системы,
товары Gold/Silver), записан в tmp-файл и прочитан обратно; фиксированное
now = 2026-12-28T00:00:00Z, даты данных 2026-12-27T20:00:00Z (возраст 4 ч —
fresh, фильтр max_price_age_h=6 ч проходит). Сеть не используется; ed.db не
открывается (движки чистые); все golden-числа ниже зафиксированы и
детерминированы (round до 6 знаков).
"""
from __future__ import annotations

import json
import math
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# --- golden-числа (замер на фикстуре ниже; менять только вместе с решением
# --- ГЧ о каноничной модели времени — тогда обновить этот блок осознанно) ---
G_LEG_TIME_MIN = 5.0            # лега цепочки, плечо 10 ly (1 хоп, SCO, 1 посадка)
G_REGION_TIME_MIN = 13.0        # петля региональной строки, то же плечо 10 ly
G_TIME_RATIO = 2.6              # 13.0 / 5.0 — модель времени на сопоставимое плечо
G_CHAIN_CR_PER_H = 276000.0     # сводка цепочки n_legs=3 closed (фикстура)
G_REGION_CR_PER_H_C30 = 152307.692308   # строка при трюме 30 т (33000/13*60)
G_REGION_CR_PER_H_C6 = 30461.538462     # строка при трюме 6 т (6600/13*60)
G_RATIO_SAME_INPUTS = 1.812121          # 276000 / 152307.692308 (входы равны)
G_RATIO_FA1_LIKE = 9.060606             # 276000 / 30461.538462 (трюм 30 vs 6)
G_FA1_REAL_RATIO_REF = 9.15             # живой замер FA1: 6687180 / 731031


def _com(symbol, name, buy=0, sell=0):
    # DEF-024 (контракт 04 §2, санкция п.3): buy-строкам supply=1000 —
    # константы G_CHAIN_CR_PER_H/G_REGION_CR_PER_H_* сохраняются (volume
    # ограничен трюмом/капиталом, supply=1000 его не ограничивает)
    return {"symbol": symbol, "name": name, "buy_price": buy,
            "sell_price": sell, "supply": (1000 if buy > 0 else 0),
            "demand": 0}


def _station(sid, name, coms):
    return {"id": sid, "name": name, "landing_pads": None,
            "market_update_time": "2026-12-27T20:00:00Z",
            "data_date": "2026-12-27T20:00:00Z", "commodities": coms}


def _fixture_region() -> dict:
    """Синтетический региональный кэш (схема fetch_region): якорь GoldAnchor
    (0,0,0) покупает Gold по 100; NeighborSys (10,0,0) продаёт Gold по 1200
    и покупает Silver по 200; FarSys (10,10,0) продаёт Silver по 1400.
    Цепочка n_legs=3: A->B (Gold, +33000), B->C (Silver, +36000), C->A
    порожний возврат (0). Региональная петля: только Gold A->B."""
    return {
        "meta": {"source": "golden_fixture",
                 "generated_at": "2026-12-27T20:05:00Z"},
        "anchor": {"name": "GoldAnchor",
                   "coords": {"x": 0.0, "y": 0.0, "z": 0.0}},
        "systems": [
            {"name": "GoldAnchor", "id64": 1001,
             "coords": {"x": 0.0, "y": 0.0, "z": 0.0}, "distance_ly": 0.0,
             "stations": [_station(11, "Anchor Port",
                                   [_com("gold", "Gold", buy=100)])]},
            {"name": "NeighborSys", "id64": 1002,
             "coords": {"x": 10.0, "y": 0.0, "z": 0.0}, "distance_ly": 10.0,
             "stations": [_station(21, "Neighbor Depot", [
                 _com("gold", "Gold", sell=1200),
                 _com("silver", "Silver", buy=200)])]},
            {"name": "FarSys", "id64": 1003,
             "coords": {"x": 10.0, "y": 10.0, "z": 0.0},
             "distance_ly": math.sqrt(200.0),
             "stations": [_station(31, "Far Outpost",
                                   [_com("silver", "Silver", sell=1400)])]},
        ],
    }


def main() -> int:
    checks = 0

    def ok(cond, msg):
        nonlocal checks
        assert cond, "FAIL: %s" % msg
        checks += 1

    def close_enough(a, b, msg, tol=1e-6):
        ok(abs(a - b) <= tol, "%s (получено %r, golden %r)" % (msg, a, b))

    from app.chain_engine import ChainConfig, _time_adapter, build_chains
    from app.trade_engine import (TradeConfig, estimate_time_min,
                                  find_interstellar_offers)

    now = datetime(2026, 12, 28, 0, 0, 0, tzinfo=timezone.utc)

    # фикстура в tmp: запись->чтение через JSON (доказуемая воспроизводимость)
    region = _fixture_region()
    with tempfile.TemporaryDirectory() as td:
        jp = Path(td) / "region_golden_fixture.json"
        jp.write_text(json.dumps(region, ensure_ascii=False), encoding="utf-8")
        region = json.loads(jp.read_text(encoding="utf-8"))

    # ---- T1. время на сопоставимое плечо: одна функция, два вызова ----
    ccfg = ChainConfig(anchor_station_id=11, n_legs=3, closed=True,
                       criterion="cr_per_h", cargo_max_t=30.0,
                       capital_cr=10_000_000.0)
    adapter = _time_adapter(ccfg)
    leg_time = estimate_time_min([10.0], 1, adapter)
    region_time = estimate_time_min([10.0, 10.0], 3,
                                    TradeConfig(ship_name="Golden Test",
                                                cargo_max_t=30,
                                                pad_size="S",
                                                capital_cr=10_000_000))
    close_enough(leg_time, G_LEG_TIME_MIN,
                 "T1: время леги цепочки на плечо 10 ly = %.1f мин" % G_LEG_TIME_MIN)
    close_enough(region_time, G_REGION_TIME_MIN,
                 "T1: время петли региональной строки на то же плечо = %.1f мин"
                 % G_REGION_TIME_MIN)
    close_enough(region_time / leg_time, G_TIME_RATIO,
                 "T1: отношение времён на сопоставимое плечо = %.4fx" % G_TIME_RATIO)

    # ---- цепочка на фикстуре: сводка CR/ч ----
    chains = build_chains(region, ccfg, now)
    ok(len(chains) == 1, "фикстура даёт ровно 1 лучшую цепочку (получено %d)"
       % len(chains))
    ch = chains[0]
    ok([l.profit_cr for l in ch.legs] == [33000, 36000, 0]
       and [l.time_min for l in ch.legs] == [5.0, 5.0, 5.0]
       and ch.legs[-1].note == "порожний возврат",
       "леги цепочки: прибыли [33000, 36000, 0], время [5, 5, 5], возврат порожний")
    close_enough(ch.total_time_min, 15.0, "суммарное время цепочки = 15.0 мин")
    close_enough(ch.cr_per_h, G_CHAIN_CR_PER_H,
                 "GOLDEN: сводка цепочки CR/ч = %.1f" % G_CHAIN_CR_PER_H)

    # ---- T2. выравниванные входы (трюм 30 т у обоих движков) ----
    base = dict(ship_name="Golden Test", pad_size="S", capital_cr=10_000_000)
    offs30 = find_interstellar_offers(
        region, TradeConfig(cargo_max_t=30, **base), now=now)
    ok(len(offs30) == 1, "региональный поиск на фикстуре даёт 1 оффер (Gold A->B)")
    o30 = offs30[0]
    close_enough(o30.time_min, G_REGION_TIME_MIN,
                 "T2: время оффера = %.1f мин" % G_REGION_TIME_MIN)
    close_enough(o30.profit_cr, 33000, "T2: прибыль оффера = 33000 (трюм 30 т)")
    close_enough(o30.cr_per_h, G_REGION_CR_PER_H_C30,
                 "GOLDEN: CR/ч региональной строки (трюм 30) = %.6f"
                 % G_REGION_CR_PER_H_C30)
    close_enough(ch.cr_per_h / o30.cr_per_h, G_RATIO_SAME_INPUTS,
                 "T2: GOLDEN отношение CR/ч цепочки к строке при равных "
                 "входах = %.6fx" % G_RATIO_SAME_INPUTS)

    # ---- T3. расхождение масштаба FA1: трюм цепочки 30 т vs корабля 6 т ----
    offs6 = find_interstellar_offers(
        region, TradeConfig(cargo_max_t=6, **base), now=now)
    o6 = offs6[0]
    close_enough(o6.profit_cr, 6600, "T3: прибыль оффера = 6600 (трюм 6 т)")
    close_enough(o6.cr_per_h, G_REGION_CR_PER_H_C6,
                 "GOLDEN: CR/ч строки (трюм 6) = %.6f" % G_REGION_CR_PER_H_C6)
    ratio_fa1 = ch.cr_per_h / o6.cr_per_h
    close_enough(ratio_fa1, G_RATIO_FA1_LIKE,
                 "T3: GOLDEN отношение CR/ч цепочки к строке при разных "
                 "входах трюма = %.6fx (живой замер FA1 ~%.2fx)"
                 % (ratio_fa1, G_FA1_REAL_RATIO_REF))

    print("OK test_golden_time_model: %d checks" % checks)
    print("GOLDEN CHAIN vs REGION (фикстура): leg %.1f мин vs петля %.1f мин "
          "(%.1fx); цепочка %.1f CR/ч vs строка %.6f CR/ч (входы равны) = "
          "%.6fx; строка при трюме 6 т %.6f CR/ч = %.6fx (FA1 живой ~%.2fx)"
          % (leg_time, region_time, region_time / leg_time,
             ch.cr_per_h, o30.cr_per_h, ch.cr_per_h / o30.cr_per_h,
             o6.cr_per_h, ratio_fa1, G_FA1_REAL_RATIO_REF))
    return 0


if __name__ == "__main__":
    sys.exit(main())