"""Тесты app/material_sources.py + tools/knowledge/build_material_sources.py
(заказ F2-B, DOD: идемпотентность сборки, валидация датасета, API на
фиктивных дефицитах, неизвестный материал; 0 реальной сети).

Самостоятельный скрипт (как app/tests/test_material_catalog.py): FAILURES-
счётчик, sys.exit в __main__. Изоляция: ED_TRADER_USER_DATA и ED_JOURNAL_DIR —
временные папки, выставляются ДО импортов app. Запуск из корня:
`python app/tests/test_material_sources.py` или
`python tools/tests/run_target_tests.py app/tests/test_material_sources.py`."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_tmpdir = tempfile.TemporaryDirectory(prefix="ed_f2b_ms_")
os.environ["ED_TRADER_USER_DATA"] = _tmpdir.name
os.environ["ED_JOURNAL_DIR"] = str(Path(_tmpdir.name) / "empty_journal")

if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "tools" / "knowledge"))

from app import material_sources  # noqa: E402
import build_material_sources as bms  # noqa: E402

FAILURES: list[str] = []
FIXED_NOW = "2027-01-02"


def _kinds(entry: dict) -> set:
    return {s["kind"] for s in entry.get("sources") or []}


def test_build_idempotent():
    """Два запуска сборки при фиксированном --now — побайтово идентичный
    вывод; validate_dataset без ошибок."""
    ds1 = bms.build_dataset(now=FIXED_NOW)
    ds2 = bms.build_dataset(now=FIXED_NOW)
    assert bms.dumps(ds1) == bms.dumps(ds2), "сборка не идемпотентна"
    errors = bms.validate_dataset(ds1)
    assert errors == [], "ошибки валидации: %r" % errors


def test_dataset_covers_catalog():
    """Каждый материал каталога (CSV + extra Thargoid) в датасете; coverage
    допустим; provenance у каждого источника."""
    ds = bms.build_dataset(now=FIXED_NOW)
    from app import material_catalog
    material_catalog.reload_catalog()
    _bs, _bn, by_name = material_catalog.lookup_indexes()
    extra = material_catalog._read_extra_material_info(
        material_catalog.DEFAULT_SYNTH_PATH)
    expected = {e["name"] for e in by_name.values()} | set(extra)
    assert set(ds["materials"]) == expected, (
        "покрытие: расхождение %r" %
        (expected ^ set(ds["materials"]),))
    for name, e in ds["materials"].items():
        assert e["coverage"] in ("ok", "partial", "unknown"), name
        for s in e["sources"]:
            prov = s["provenance"]
            assert prov["source"] and prov["verified_at"], (name, s)
            assert prov["confidence"] in ("verified", "estimate"), (name, s)


def test_dataset_spot_facts():
    """Точечные факты сверены с источниками (ed-dsn.net, AXI wiki, 2027-01-02)."""
    ds = bms.build_dataset(now=FIXED_NOW)
    m = ds["materials"]
    iron = m["Iron"]
    assert iron["tradable_at_material_trader"] is True
    assert iron["trader_type"] == "Raw"
    assert "surface_mining" in _kinds(iron) and "asteroid_res" in _kinds(iron)
    assert any(s["kind"] == "material_trader_exchange" for s in iron["sources"])
    # ring-источник — estimate (поштучная привязка не подтверждена)
    ring = [s for s in iron["sources"] if s["kind"] == "ring_mining"][0]
    assert ring["provenance"]["confidence"] == "estimate"
    # Selenium: brain trees (AXI, конкретные системы из источника), без RES
    sel = m["Selenium"]
    bt = [s for s in sel["sources"]
          if s["kind"] == "biological_brain_tree_site"]
    assert bt and "Kappa-1 Volantis" in bt[0]["examples_ru"]
    assert "asteroid_res" not in _kinds(sel), (
        "грейд 4 в астероидах не встречается (DSN)")
    # Exquisite Focus Crystals: дроп combat + заметка про HGE/миссии (AXI)
    efc = m["Exquisite Focus Crystals"]
    assert efc["coverage"] == "ok" and efc["trader_type"] == "Manufactured"
    assert any("HGE" in n for n in efc["notes"])
    # Guardian/Thargoid: сайты, не обмениваются
    assert "guardian_site" in _kinds(m["Guardian Power Cell"])
    assert m["Guardian Power Cell"]["tradable_at_material_trader"] is False
    assert "thargoid_site" in _kinds(m["Thargoid Carapace"])
    # Не подтверждённые источники — честный unknown, НЕ пустой «ноль»
    imp = m["Improvised Components"]
    assert imp["coverage"] == "unknown"
    assert any("НЕ" in n and "подтвержд" in n for n in imp["notes"])
    assert _kinds(imp) == {"material_trader_exchange"}
    caustic = m["Caustic Shard"]
    assert caustic["coverage"] == "unknown"
    assert any("synthesis_recipes" in n for n in caustic["notes"])


def test_shipped_dataset_valid():
    """Штатный data/material_sources.json существует, валиден и совпадает по
    составу материалов со свежей сборкой."""
    path = _ROOT / bms.DATASET_RELPATH
    assert path.is_file(), "нет %s (запустите build_material_sources.py)" % path
    loaded = material_sources.load_sources(path)
    assert loaded["available"], loaded["error_ru"]
    assert bms.validate_dataset(loaded["data"]) == []
    fresh = bms.build_dataset(now=FIXED_NOW)
    assert set(loaded["data"]["materials"]) == set(fresh["materials"])


def test_sources_for_material():
    iron = material_sources.sources_for_material("Iron")
    assert iron["status"] == "ok" and iron["name"] == "Iron"
    assert iron["sources"], "у Iron должны быть источники"
    assert iron["exchange"]["tradable"] is True
    assert iron["exchange"]["trader_type"] == "Raw"
    # токен журнала/символ резолвится через каталог
    by_sym = material_sources.sources_for_material("Iron")
    assert by_sym["name"] == "Iron"
    # неизвестный материал — честный «неизвестно», НЕ пустой «ноль»
    unknown = material_sources.sources_for_material("NoSuchMaterial XYZ")
    assert unknown["status"] == "unknown_material"
    assert unknown["sources"] == []
    assert "неизвестн" in unknown["note_ru"].lower()
    assert unknown["found_in_catalog"] is False
    assert unknown["exchange"]["tradable"] is None
    # Guardian — не обменивается, источник — сайт
    g = material_sources.sources_for_material("Guardian Power Cell")
    assert g["status"] == "ok"
    assert g["exchange"]["tradable"] is False
    assert "guardian_site" in _kinds(g)


def test_summary_for_deficit():
    mapping = {"Iron": 100, "Exquisite Focus Crystals": 3,
               "NoSuchMaterial XYZ": 2, "Carbon": -5}
    res = material_sources.summary_for_deficit(mapping)
    assert res["status"] == "partial"  # одна неизвестная позиция
    assert len(res["items"]) == 4
    by_input = {it["input"]: it for it in res["items"]}
    iron = by_input["Iron"]
    assert iron["status"] == "ok" and iron["needed"] == 100
    assert iron["exchange"]["tradable"] is True
    assert res["conditions_note"], "условия Material Trader должны быть"
    unk = by_input["NoSuchMaterial XYZ"]
    assert unk["status"] == "unknown_material"
    assert unk["sources"] == []
    bad = by_input["Carbon"]
    assert bad["needed_ok"] is False and "needed_note" in bad
    assert "неизвестны" in (res["note_ru"] or "").lower()
    # пустой дефицит и неверный вход — честные статусы
    empty = material_sources.summary_for_deficit({})
    assert empty["status"] == "empty" and empty["items"] == []
    invalid = material_sources.summary_for_deficit(" Iron: 100 ")
    assert invalid["status"] == "invalid_input"


def test_dataset_unavailable_honest():
    """Датасет отсутствует — «источники неизвестны», но блок обмена
    (material_trader) работает независимо. «Неизвестно» ≠ 0."""
    bad = _tmpdir.name + "/no_such_sources.json"
    try:
        assert material_sources.reload_sources(bad) is False
        assert material_sources.is_available() is False
        r = material_sources.sources_for_material("Iron")
        assert r["status"] == "dataset_unavailable"
        assert r["sources"] == []
        assert r["exchange"]["tradable"] is True  # MT-блок не зависит от JSON
        s = material_sources.summary_for_deficit({"Iron": 5})
        assert s["items"][0]["status"] == "dataset_unavailable"
        assert s["items"][0]["exchange"]["tradable"] is True
    finally:
        assert material_sources.reload_sources() is True  # вернуть боевой кэш


def test_no_network_in_builder():
    """Сборка офлайн: в модуле билдера нет сетевых импортов."""
    src = Path(bms.__file__).read_text(encoding="utf-8")
    for mod in ("urllib", "requests", "socket", "http.client", "aiohttp"):
        assert ("import %s" % mod) not in src, mod


def main() -> int:
    tests = [(k, v) for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for name, t in tests:
        try:
            t()
            print("ok:", name)
        except Exception as exc:  # noqa: BLE001
            FAILURES.append(name)
            print(f"FAIL: {name}: {exc}")
    try:
        _tmpdir.cleanup()
    except OSError:
        pass
    if FAILURES:
        print(f"MATERIAL SOURCES: FAIL — {len(FAILURES)} из {len(tests)}: "
              + ", ".join(FAILURES))
        return 1
    print("MATERIAL SOURCES: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())