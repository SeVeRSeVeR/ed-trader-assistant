"""Тесты загрузчика-справочника app/engineering_lookup.py офлайн
(вердикт 07-engineering-consensus §5.1, EXEC-07-UI; P2 OI-6 п.6(ii)).

Сеть не используется; подпроцессы не запускаются. Сетевые точки — падающие
stub'ы (AssertionError при ЛЮБОМ вызове), образец test_economy_modes_offline.py:4-5
«Сеть и подпроцессы — ТОЛЬКО моки». Статическая проверка: справочный модуль
НЕ импортирует fit_engine/jump_range (вердикт 07 §8) и не тянет requests/
urllib/socket/subprocess.

Покрытие (§5.1 «Загрузчик на временных копиях»):
  - валидный датасет (временная копия/синтетика по схеме §3 вердикта) ->
    ожидаемое число записей (строк = сумма grade на blueprint);
  - отсутствующий файл -> dataset_status (False, "file_missing") — честная
    ошибка, НЕ пустой справочник; load_dataset -> None; build_rows -> []
    без исключения наружу (§4.4 вердикта);
  - битый JSON -> (False, "invalid_json");
  - join категорийный (§4.2): алиасы (Shields/FSD/Distributor), ed.db
    modules.name case-insensitive (виртуальная БД во временном каталоге),
    symbol -> i18n.module_name_ru; прямой строковый join fdname↔symbol
    в модуле отсутствует (статическая проверка);
  - сырые пары границ БЕЗ конвертации и БЕЗ сортировки (инвертированная
    пара [0, -0.25] сохраняется дословно — 155 инверсий норма, §3.1);
  - UX-A7 (вердикт 05): сырой issue из meta.known_discrepancies НЕ виден в
    «Заметке» — заметки только через белый список user_note_for
    (ShieldGenerator_Reinforced вне списка -> «Заметка» пустая);
  - реальный датасет data/engineering/engineering_modifications.json —
    если присутствует (EXEC-07-DATA): строки > 0, meta.dataset_date — str;
    если отсутствует — маркер «ОЖИДАЕТ датасета» (тест не падает).

Реальные журналы/настройки игрока не трогаются; ED_TRADER_USER_DATA и
ED_JOURNAL_DIR изолированы во временный каталог.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_TMP = tempfile.TemporaryDirectory(prefix="ed_eng_loader_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "ud")
os.environ["ED_JOURNAL_DIR"] = str(Path(_TMP.name) / "j_empty")
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import engineering_lookup as el  # noqa: E402

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _net_boom(*args, **kwargs):
    raise AssertionError("network call in test")


def _install_net_stubs():
    """Падающие stub'ы сетевых точек на время проверки (моки, не сеть).

    Патчится МЕТОД connect класса socket.socket (класс остаётся классом —
    иначе ленивый импорт ssl/urllib.request внутри stub-контекста упал бы
    на подклассе SSLSocket) + функции create_connection/getaddrinfo."""
    saved = (socket.socket.connect, socket.create_connection,
             socket.getaddrinfo)
    socket.socket.connect = _net_boom
    socket.create_connection = _net_boom
    socket.getaddrinfo = _net_boom
    return saved


def _restore_net_stubs(saved):
    (socket.socket.connect, socket.create_connection,
     socket.getaddrinfo) = saved


def _fake_dataset(tmpdir: Path) -> dict:
    """Синтетический датасет по схеме §3 вердикта 07 (значения тестовые,
    не игровые факты приложения)."""
    return {
        "meta": {
            "schema_version": 1,
            "dataset_kind": "engineering_modifications_reference",
            "personal_use_only": True,
            "dataset_date": "2026-04-24",
            "commit_sha": "25e03553ca3b3f565859afd1cd7c03227793b170",
            "known_discrepancies": [
                {"blueprint": "ShieldGenerator_Reinforced",
                 "issue": "thermres: TEST-DISCREPANCY-MARK",
                 "status": "unresolved"},
                {"blueprint": "*", "issue": "семантика features",
                 "status": "показывать сырые пары"},
            ],
        },
        "blueprints": [
            {"fdname": "ShieldGenerator_Reinforced", "name": "Reinforced",
             "module_names": ["Shield generator", "Shields"],
             "eddb_groups": ["sg"],
             "grades": {
                 "5": {"components": {}, "features": {"thermres": [0.5, 0.4]},
                       "uuid": "g5"},
                 "1": {"components": {},
                       "features": {"thermres": [0, 0.045],
                                    "integrity": [0.6, 0.6]},
                       "uuid": "g1"},
             }},
            {"fdname": "Weapon_RapidFire", "name": "Rapid fire",
             "module_names": ["Weapon"], "eddb_groups": [],
             "grades": {
                 "1": {"components": {},
                       "features": {"reload": [0, -0.25], "rof": [0, -0.08]},
                       "uuid": "w1"},
             }},
            {"fdname": "Armour_HeavyDuty", "name": "Heavy duty",
             "module_names": ["Bulkheads", "Armour"],
             "eddb_groups": ["ship_bulkheads"],
             "grades": {
                 "1": {"components": {}, "features": {"kinres": [0, 0.12]},
                       "uuid": "a1"},
             }},
            {"fdname": "FSD_LongRange", "name": "Increased range",
             "module_names": ["Frame shift drive", "FSD"],
             "eddb_groups": ["fsd"],
             "grades": {
                 "1": {"components": {}, "features": {"optmass": [0.45, 0.55]},
                       "uuid": "f1"},
             }},
        ],
    }


def _fake_edb(tmpdir: Path) -> Path:
    """Виртуальная ed.db (mode=ro чтение): минимальный modules для join."""
    import sqlite3
    dbp = tmpdir / "fake_ed.db"
    con = sqlite3.connect(dbp)
    con.execute("CREATE TABLE modules (name TEXT, symbol TEXT, grp TEXT)")
    con.executemany("INSERT INTO modules VALUES (?, ?, ?)", [
        ("Shield Generator", "Int_ShieldGenerator_Size1_Class1", "sg"),
        ("Frame Shift Drive", "Int_Hyperdrive_Size7_Class1", "fsd"),
        ("Power Distributor", "Int_PowerDistributor_Size8_Class1", "pd"),
    ])
    con.commit()
    con.close()
    return dbp


def test_static_no_forbidden_imports():
    """Статическая проверка исходника модуля (§8 вердикта; P2 OI-6 п.6(ii)):
    БЕЗ fit_engine/jump_range/requests/urllib/socket/subprocess; прямой
    строковый join fdname↔symbol в join-коде отсутствует."""
    src = (ROOT / "app" / "engineering_lookup.py").read_text(encoding="utf-8")
    body = src.split('"""', 2)[-1]  # после module-docstring
    for forbidden in ("fit_engine", "jump_range", "requests", "urllib",
                      "socket", "subprocess"):
        check(forbidden not in body,
              "инженерный модуль не содержит %r (вне docstring)" % forbidden)
    # Join категорийный: в модуле нет строкового равенства fdname==symbol.
    check("fdname ==" not in body and "fdname==" not in body,
          "прямой строковый join fdname↔symbol отсутствует")


def test_loader_offline_synthetic():
    """Валидный датасет на временной копии -> ожидаемое число записей;
    сырые пары дословно; UX-A7: сырой issue не виден в «Заметке» (белый
    список); alias-join; сетевые stub'ы падают при любом вызове (доказательство
    офлайна)."""
    tmpdir = Path(_TMP.name)
    ds_path = tmpdir / "eng_ds.json"
    ds_path.write_text(json.dumps(_fake_dataset(tmpdir), ensure_ascii=False),
                       encoding="utf-8")
    db_path = _fake_edb(tmpdir)
    saved = _install_net_stubs()
    try:
        ok, reason = el.dataset_status(path=ds_path)
        check(ok and reason == "", "валидный датасет: status ok (%r)" % reason)
        ds = el.load_dataset(path=ds_path)
        check(isinstance(ds, dict), "load_dataset -> dict")
        rows = el.build_rows(ds, db_path=db_path)
        # Ожидаемое число записей: 2 + 1 + 1 + 1 grade на blueprint.
        check(len(rows) == 5, "ожидаемое число записей 5 (получено %d)"
              % len(rows))
        # Порядок grade — по возрастанию (grade '5' вошёл ПЕРВЫМ в JSON).
        sg = [r for r in rows if r["fdname"] == "ShieldGenerator_Reinforced"]
        check([r["grade"] for r in sg] == ["1", "5"],
              "grade сортируются по возрастанию: %s"
              % [r["grade"] for r in sg])
        # Сырые пары БЕЗ конвертации и БЕЗ сортировки границ: инвертированная
        # пара [0, -0.25] сохраняется дословно (§3.1, 155 инверсий — норма).
        wf = [r for r in rows if r["fdname"] == "Weapon_RapidFire"][0]
        check("[0, -0.25]" in wf["values"],
              "инвертированная пара дословно без «чинки»: %s" % wf["values"])
        check("[0, -0.08]" in wf["values"], "пара rof дословно: %s"
              % wf["values"])
        # values_full — полный дамп по всем grade (для колонки чекбокса).
        check("G1:" in sg[0]["values_full"] and "G5:" in sg[0]["values_full"],
              "values_full содержит все grade: %r" % sg[0]["values_full"][:60])
        # UX-A7 (вердикт 05): сырой issue из meta.known_discrepancies НЕ
        # виден пользователю — ShieldGenerator_Reinforced вне белого списка,
        # «Заметка» пустая («—» в колонке).
        check(all("TEST-DISCREPANCY-MARK" not in r["note"] for r in sg),
              "UX-A7: сырой issue не попал в «Заметку»")
        check(all(not r["note"].strip() for r in sg),
              "UX-A7: SG вне белого списка -> заметки нет вовсе")
        # Спец-случай «Armour/Bulkheads» (§4.2): RU-имя «—» + заметка.
        arm = [r for r in rows if r["fdname"] == "Armour_HeavyDuty"][0]
        check(arm["name_ru"] == "—", "armour: name_ru «—» (получено %r)"
              % arm["name_ru"])
        check("Тип брони корпуса" in arm["note"],
              "armour: заметка про комбо «Тип брони корпуса»")
        # Alias-join (§4.2): «Shields» -> Shield Generator; «FSD» -> FSD.
        check(sg[0]["category_en"] == "Shield Generator"
              and sg[0]["symbol"] == "Int_ShieldGenerator_Size1_Class1",
              "alias «Shields» -> Shield Generator (%r)" % sg[0]["category_en"])
        fsd = [r for r in rows if r["fdname"] == "FSD_LongRange"][0]
        check(fsd["category_en"] == "Frame Shift Drive",
              "join по «Frame shift drive» case-insensitive (%r)"
              % fsd["category_en"])
        # Weapon — generic: категория как есть, без ложного symbol.
        check(wf["category_en"] == "Weapon" and wf["symbol"] == "",
              "Weapon: generic-категория без symbol")
        # Категории для комбо.
        cats = el.categories_from_rows(rows)
        check(cats == sorted(set(cats)) and "Shield Generator" in cats,
              "categories_from_rows: %s" % cats)
    finally:
        _restore_net_stubs(saved)


def test_loader_missing_and_broken():
    """Отсутствующий файл -> честная ошибка (НЕ пустой справочник молча);
    битый JSON -> invalid_json; исключений наружу нет (§4.4)."""
    tmpdir = Path(_TMP.name)
    saved = _install_net_stubs()
    try:
        ok, reason = el.dataset_status(path=tmpdir / "no_such.json")
        check(not ok and reason == "file_missing",
              "отсутствующий файл: (False, file_missing), получено %r"
              % ((ok, reason),))
        check(el.load_dataset(path=tmpdir / "no_such.json") is None,
              "load_dataset отсутствующего -> None")
        check(el.build_rows(None) == [], "build_rows(None) -> []")
        broken = tmpdir / "broken.json"
        broken.write_text("{not json,,,", encoding="utf-8")
        ok2, reason2 = el.dataset_status(path=broken)
        check(not ok2 and reason2 == "invalid_json",
              "битый JSON: (False, invalid_json), получено %r"
              % ((ok2, reason2),))
        # Битый файл — НЕ «успешно пустой»: статус честно сообщает причину.
        check(el.load_dataset(path=broken) is None,
              "load_dataset битого -> None")
    finally:
        _restore_net_stubs(saved)


def test_loader_real_dataset_or_expected_marker():
    """Реальный датасет data/engineering/engineering_modifications.json
    (создаёт EXEC-07-DATA): если присутствует — строки и provenance;
    если ещё нет — маркер «ОЖИДАЕТ датасета» (тест не падает)."""
    p = el.dataset_path()
    if not p.is_file():
        print("ОЖИДАЕТ датасета: %s не найден (EXEC-07-DATA)" % p)
        return
    saved = _install_net_stubs()
    try:
        ok, reason = el.dataset_status()
        check(ok, "реальный датасет валиден: %r" % reason)
        ds = el.load_dataset()
        meta = ds.get("meta") or {}
        check(isinstance(meta.get("dataset_date"), str)
              and meta.get("dataset_date"),
              "meta.dataset_date — непустая str: %r"
              % meta.get("dataset_date"))
        check(meta.get("personal_use_only") is True,
              "meta.personal_use_only is True (схема (a), §2 вердикта)")
        rows = el.build_rows(ds)
        check(len(rows) > 0, "реальный датасет: строк > 0 (получено %d)"
              % len(rows))
        bps = {r["fdname"] for r in rows}
        check("ShieldGenerator_Reinforced" in bps,
              "SG Reinforced присутствует в строках")
        # UX-A7 (вердикт 05): ShieldGenerator_Reinforced вне белого списка
        # пользовательских заметок — сырой issue (coriolis vs EDCommons)
        # остаётся только в датасете, «Заметка» пустая («—»).
        sg_notes = [r["note"] for r in rows
                    if r["fdname"] == "ShieldGenerator_Reinforced"]
        check(all(not n.strip() for n in sg_notes),
              "SG Reinforced: заметок пользователю нет (UX-A7): %r"
              % [n[:60] for n in sg_notes])
        wo_notes = [r["note"] for r in rows
                    if r["fdname"] == "Weapon_Overcharged"]
        check(wo_notes and all(
                n == el.user_note_for("Weapon_Overcharged")
                for n in wo_notes),
              "Weapon_Overcharged: заметка белого списка во всех строках "
              "(UX-A7)")
    finally:
        _restore_net_stubs(saved)


def test_no_network_imports_in_self():
    """Сам тест-файл: сетевых клиентских импортов (requests/urllib) нет —
    socket импортирован ТОЛЬКО для падающих stub'ов (моки)."""
    src = Path(__file__).read_text(encoding="utf-8")
    # Строки собираются конкатенацией — иначе эта проверка нашла бы себя.
    bad_imp = "import " + "requests"
    bad_imp2 = "import " + "urllib"
    check(bad_imp not in src and bad_imp2 not in src,
          "в тесте нет импортов requests/urllib (socket — только для stub'ов)")
    check("raise AssertionError" in src,
          "сетевые stub'ы падают при любом вызове")


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("OK: %s" % t.__name__)
    print("RESULT: PASS — %d проверок в %d тестах" % (CHECKS, len(tests)))
    return 0


if __name__ == "__main__":
    sys.exit(main())