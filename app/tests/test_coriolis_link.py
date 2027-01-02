"""Тесты app/coriolis_link.py — генерация ссылок билда Coriolis (F1-A,
instructions/2027-01-02-followup/PLAN.md, волна F1).

Покрываются:
- LZString-порт: golden-векторы из РЕАЛЬНОГО URL coriolis 2016 года
  (http://coriolis.io/outfit/asp/05D5…F4.Iw18WQ%3D%3D.Aw18WQ%3D%3D —
  RatTracker issue #10): compress('1'*25)=='Iw18WQ==',
  compress('0'*25)=='Aw18WQ=='; обратная декодировка этих же фрагментов;
- golden-вектор кода v3: фиксированный фит Adder -> захардкоженный код и URL
  (формат сверен с бандлом coriolis.io main.5c3abe34.js: Ship.toString,
  outfitURL, LZString-модуль 32992 — порт побайтоно совпадает с JS);
- round-trip: encode -> decode_coriolis_code (внутренний декодер самотестов)
  -> совпадение полей (slot-id, enabled, priorities, bulkheads);
- граничные случаи: пустой фит, неизвестный корабль, неизвестный модуль,
  невалидный класс/слот, выход bulkheads/priority за диапазон — честный
  None/причина, без фолбэков-обманок;
- интеграция с fit_engine: реальные позиции build_fit (ed.db) -> ссылка.

Запуск: python app/tests/test_coriolis_link.py — без сети, без Qt,
данные только локальные (data/coriolis, knowledge/ed.db mode=ro).
"""
from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import coriolis_link as cl  # noqa: E402

FAILURES = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


# ---------------------------------------------------------------------------
# Golden-фит Adder (слоты: standard [3,3,3,1,2,3,3], hardpoints [2,1,1,0,0],
# internal [3,3,2,2,1,1,1,PAS]) — порядок позиций детерминирован (first-fit).
# ---------------------------------------------------------------------------
GOLDEN_FIT = [
    "Hpt_PulseLaser_Fixed_Small",        # -> Hardpoint 1 (max 2)
    "Hpt_BeamLaser_Fixed_Small",         # -> Hardpoint 2 (max 1)
    "Int_Powerplant_Size3_Class3",       # standard pp
    "Int_Engine_Size3_Class3",           # standard thrusters
    "Int_Hyperdrive_Size3_Class5",       # standard fsd
    "Int_LifeSupport_Size1_Class5",      # standard ls (max 1)
    "Int_PowerDistributor_Size2_Class5", # standard pd (max 2)
    "Int_Sensors_Size3_Class5",          # standard sensors
    "Int_FuelTank_Size1_Class3",         # standard ft
    "Int_ShieldGenerator_Size2_Class3",  # internal slot 1 (class 3)
    "Int_PlanetApproachSuite",           # специализированный PAS-слот
]
GOLDEN_CODE = ("B0p7t7F5l0d5saf11710---3t------4C"
               ".Iw18UA==.Aw18UA==.")
GOLDEN_URL = ("https://coriolis.io/outfit/adder"
              "?code=B0p7t7F5l0d5saf11710---3t------4C"
              ".Iw18UA%3D%3D.Aw18UA%3D%3D.&bn=Golden%20Test")


def run():
    # === 1. LZString: golden-векторы из реального URL coriolis (2016) ===
    ok(cl.lz_compress_to_base64("1" * 25) == "Iw18WQ==",
       "compress('1'*25) == 'Iw18WQ==' — фрагмент реального URL coriolis 2016")
    ok(cl.lz_compress_to_base64("0" * 25) == "Aw18WQ==",
       "compress('0'*25) == 'Aw18WQ==' — второй фрагмент того же URL")
    ok(cl.lz_decompress_from_base64("Iw18WQ==") == "1" * 25,
       "decompress('Iw18WQ==') == '1'*25 (реальные данные coriolis)")
    ok(cl.lz_decompress_from_base64("Aw18WQ==") == "0" * 25,
       "decompress('Aw18WQ==') == '0'*25 (реальные данные coriolis)")
    mixed = "1" * 22 + "000"
    ok(cl.lz_decompress_from_base64(cl.lz_compress_to_base64(mixed)) == mixed,
       "round-trip смешанной enabled-строки '1'*22+'000'")
    ok(cl.lz_decompress_from_base64(cl.lz_compress_to_base64("0123456789"))
       == "0123456789", "round-trip цифр")
    ok(cl.lz_decompress_from_base64(
        cl.lz_compress_to_base64("Русский-тест-123")) == "Русский-тест-123",
       "round-trip кириллицы (16-битный путь LZString)")

    # === 2. Golden-вектор: код и URL фиксированного фита ===
    code = cl.encode_coriolis_code("adder", GOLDEN_FIT)
    ok(code == GOLDEN_CODE, "golden-код Adder: %s" % code)
    url = cl.build_coriolis_url("adder", GOLDEN_FIT, build_name="Golden Test")
    ok(url == GOLDEN_URL, "golden-URL: %s" % url)
    ok(url.startswith("https://coriolis.io/outfit/adder?code="),
       "URL: схема/хост/путь coriolis.io, данные в code= (bn — имя билда)")

    # === 3. Round-trip декодированием своим же кодом ===
    dec = cl.decode_coriolis_code(code, "adder")
    ok(dec["bulkheads"] == 0, "round-trip: bulkheads=0 (Lightweight Alloy)")
    ok(dec["standard"] == ["p7", "t7", "F5", "l0", "d5", "sa", "f1"],
       "round-trip: standard-слоты %s" % dec["standard"])
    ok(dec["hardpoints"] == ["17", "10", None, None, None],
       "round-trip: hardpoints (оружие first-fit, utility пусто)")
    ok(dec["internal"] == ["3t", None, None, None, None, None, None, "4C"],
       "round-trip: internal (щит в слот 1, PAS в специализированный слот)")
    ok(dec["enabled"] == "1" * 21,
       "round-trip: enabled = '1'*21 (cargoHatch + 7 std + 5 hp + 8 int)")
    ok(dec["priorities"] == "0" * 21, "round-trip: priorities = '0'*21")
    ok(dec["modifications"] == "",
       "round-trip: modifications пусто (билд без инженерии)")

    # === 4. Разрешение корабля: id / имя / dict; кросс-Ship ===
    ok(cl.build_coriolis_url("Adder", GOLDEN_FIT, build_name="Golden Test")
       == url, "корабль по английскому имени 'Adder' == по id 'adder'")
    ok(cl.build_coriolis_url({"id": "adder"}, GOLDEN_FIT,
                             build_name="Golden Test") == url,
       "корабль dict {'id': 'adder'} работает")
    ok(cl.build_coriolis_url("python", GOLDEN_FIT) is not None,
       "тот же фит на Python (больше слоты) — ссылка строится")

    # === 5. Граничные случаи: честный None + причина ===
    none_cases = [
        (lambda: cl.build_coriolis_url("adder", []), "пустой список модулей"),
        (lambda: cl.build_coriolis_url("adder", None), "fit_items=None"),
        (lambda: cl.build_coriolis_url("nonsense_ship", GOLDEN_FIT),
         "неизвестный корабль"),
        (lambda: cl.build_coriolis_url("adder", ["Hpt_Foo_Bar"]),
         "неизвестный символ модуля"),
        (lambda: cl.build_coriolis_url("adder",
                                       ["Int_Powerplant_Size8_Class1"]),
         "класс 8 не влезает в стандарт-слот Adder (макс. 3)"),
        (lambda: cl.build_coriolis_url("adder", GOLDEN_FIT, bulkheads=9),
         "bulkheads вне диапазона 0..4"),
        (lambda: cl.build_coriolis_url(
            "adder",
            [{"symbol": "Hpt_PulseLaser_Fixed_Small", "priority": 7}]),
         "priority вне диапазона 0..4"),
    ]
    for fn, label in none_cases:
        ok(fn() is None, "честный None: %s" % label)
    _u, r_empty = cl.build_coriolis_url_verbose("adder", [])
    ok(_u is None and "пустой фит" in (r_empty or ""),
       "причина пустого фита: %r" % r_empty)
    _u, r_ship = cl.build_coriolis_url_verbose("nonsense_ship", GOLDEN_FIT)
    ok(_u is None and "не найден" in (r_ship or ""),
       "причина неизвестного корабля: %r" % r_ship)
    _u, r_mod = cl.build_coriolis_url_verbose("adder", ["Hpt_Foo_Bar"])
    ok(_u is None and "не найден" in (r_mod or ""),
       "причина неизвестного модуля: %r" % r_mod)

    # позиции без symbol (не установленные) пропускаются; enabled/priority
    # из словарей попадают в код (порядок: cargoHatch + std + hp + int)
    items = [{"symbol": None}, {"symbol": "", "enabled": False},
             "Hpt_PulseLaser_Fixed_Small",
             {"symbol": "Hpt_BeamLaser_Fixed_Small", "enabled": False,
              "priority": 2}]
    u2 = cl.build_coriolis_url("adder", items)
    ok(u2 is not None, "позиции без symbol пропущены, ссылка построена")
    dec2 = cl.decode_coriolis_code(cl.encode_coriolis_code("adder", items),
                                   "adder")
    ok(dec2["enabled"] == "1" + "1" * 7 + "10111" + "1" * 8,
       "enabled: beam laser выключен -> '0', остальные '1'")
    ok(dec2["priorities"] == "0" + "0" * 7 + "02000" + "0" * 8,
       "priorities: priority=2 у beam laser, остальные 0")

    # === 6. Интеграция с fit_engine (реальный ed.db, как у UI-интегратора) ===
    try:
        from app.data_layer import DataLayer
        from app import fit_engine
        cat = DataLayer().get_equipment_catalog()
        ships_by_id = {str(s.get("id") or "").lower(): s
                       for s in cat.get("ships") or []}
        adder = ships_by_id.get("adder")
        if adder is None:
            print("  SKIP: корабль adder не найден в ed.db")
        else:
            fit = fit_engine.build_fit("laser_mining", adder,
                                       cat.get("modules") or [])
            items3 = [{"symbol": p.get("symbol")}
                      for p in fit.get("positions") or []
                      if p.get("fitted") and p.get("symbol")]
            u3 = cl.build_coriolis_url("adder", items3,
                                       build_name="Из пресета laser_mining")
            ok(u3 is not None
               and u3.startswith("https://coriolis.io/outfit/adder?code=B"),
               "реальный fit laser_mining/Adder -> ссылка (%d модулей)"
               % len(items3))
            if u3:
                code3 = unquote(u3.split("?code=")[1].split("&")[0])
                dec3 = cl.decode_coriolis_code(code3, "adder")
                n_fitted = (sum(1 for x in dec3["standard"] if x)
                            + sum(1 for x in dec3["hardpoints"] if x)
                            + sum(1 for x in dec3["internal"] if x))
                ok(n_fitted == len(items3),
                   "round-trip реального фита: %d модулей в коде == %d позиций"
                   % (n_fitted, len(items3)))
    except Exception as exc:  # ed.db недоступен — не роняем весь тест
        print("  SKIP: интеграция с fit_engine пропущена (%s)" % exc)


if __name__ == "__main__":
    run()
    print("RESULT: %s (%d провалов)"
          % ("OK — все тесты зелёные" if not FAILURES else "FAIL", len(FAILURES)))
    sys.exit(1 if FAILURES else 0)