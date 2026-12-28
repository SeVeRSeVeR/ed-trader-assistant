"""Тесты схемы ship_bulkheads и колонки ships.heat_capacity (этап 02 P1;
вердикт 01 §10.2 файл 1; решения ГЧ OI-2/OI-7/OI-9).

Запуск из корня проекта:
    python app/tests/test_ship_bulkheads_db.py
(Изоляция: ED_TRADER_USER_DATA/ED_JOURNAL_DIR — выделенный temp-каталог
УСТАНАВЛИВАЕТСЯ ЖЁСТКО до импорта build_db/sync_common; образец
test_build_db_acceptance_robust.py:29-34. Жёстко, а не setdefault: под run_all
общий временный каталог принадлежит другим тестам.)

Покрытие (вердикт 01 §10.2):
  (а) ИДЕМПОТЕНТНОСТЬ — ДВЕ сборки build(skip_fetch=True) в два РАЗНЫХ temp-
      каталога на одних исходных данных -> логическое равенство дампов
      SELECT * FROM ship_bulkheads ORDER BY ship_id, id и
      SELECT id, heat_capacity FROM ships ORDER BY id (побайтовые sha256
      файлов БД как критерий НЕ используются — риск недетерминированности
      VACUUM/порядка страниц, вердикт §14.1);
  (б) старые колонки ships не изменились — дамп ИСХОДНЫХ 32 колонок ships из
      temp-сборки == дамп тех же колонок из ТЕКУЩЕЙ проектной ed.db (mode=ro);
  (в) NULL-гигиена: у всех 247 строк ship_id/name/mass/hullboost/cost_cr/
      source/verified_at NOT NULL; heat_capacity NOT NULL у 49; spot-check'и
      §10.1 (python bO/bP/bQ, adder==5, python=300, adder=170, аномалия DBX
      Mirrored mass=26 КАК ЕСТЬ); покрытие 49 ship_id / 247 строк /
      anaconda2 и explorer_nx по 6; eddbid NULL == 57; symbol == 11;
      PRAGMA foreign_key_check пуст; PRAGMA integrity_check = ok;
  (г) acceptance не снижен: regex n_sol_com >= 500 в исходнике + temp-сборки
      прошли acceptance (build() завершился без исключения);
  кросс-валидация fail-fast (вердикт §6, требование принято): на НЕИЗМЕНЁННЫХ
      копиях источников множество расхождений пусто (проходит); ОДНО
      искусственное расхождение (python base_armour 260->261 в копии) —
      RuntimeError с отчётом (корабль + поле). Механика: sc.DATA подменён
     =temp-копией data/ed_commons/ships.json + data/coriolis/ships/*.json;
      проектные data/ не меняются (sha сверяется);
  P2 (вердикт §12, решение ГЧ OI-10 — ОТДЕЛЬНЫЙ коммит): явный 0.0 массы для
      grp rf/fs вместо NULL — объём РОВНО 60 строк (fs 40/40 + rf 20/20),
      прочие NULL-масс (50, другие grp) НЕ тронуты; acceptance-счётчик
      «NULL mass в rf/fs == 0»; идемпотентность UPDATE (дампы двух сборок);
      регресс-ассерт H5 нейтральности: mass_total_t фита core_mining (Python)
      с rf/fs-модулями НЕ меняется между mass=NULL (до-P2) и mass=0.0 (после)
      — цепочка float(mass or 0.0): data_layer.py:705, fit_engine (позиция и
      mass_core/mass_fit); данные — реальный каталог DataLayer (ed.db mode=ro).

Механика (вердикт §10.2): build_db.py загружается через importlib (образец
test_build_db_region_merge.py:17-23); mod.KNOWLEDGE/mod.DB/mod.DB_TMP — temp-
пути; sc.STATE_FILE — копия проектного sync_state (ИНАЧЕ тест запишет ключ
ed_db в проектный data/sync_state.json); sc.log заглушён (не пишем в
проекный logs/sync.log); mod._rel — fallback для путей вне ROOT (build() в
конце вызывает _rel(DB) в sc.mark/sc.log — smoke-прогон обнаружил ValueError
для temp-пути; production-код не менялся, вердикт §10.2 «механика»,
реестр рисков «подмена констант может не полностью перекрыть запись»).

SMOKE-прогон (ПЕРВЫЙ, до ассертов): sha256 проектного knowledge/ed.db и
data/sync_state.json ДО/ПОСЛЕ сборок — не изменились.
"""
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
_ISO_TMP = tempfile.mkdtemp(prefix="ed_ship_bulkheads_iso_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_ISO_TMP) / "user_data")
_JDIR = Path(_ISO_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(_JDIR)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
PROJ_DB = ROOT / "knowledge" / "ed.db"
PROJ_STATE = ROOT / "data" / "sync_state.json"

# ИСХОДНЫЕ 32 колонки ships (без heat_capacity) — вердикт §10.2 файл 1 (б).
ORIG_COLS = ("id", "journal_symbol", "fdev_id", "name", "manufacturer", "pad_size",
             "hull_mass_t", "base_armour", "base_shield_mj", "hardness",
             "speed_ms", "boost_ms", "pitch_dps", "roll_dps", "yaw_dps", "crew",
             "mass_lock", "retail_cost_cr", "fuel_tank_t", "cargo_max_t",
             "native_sco_optimised", "release_era", "certainty", "slots_summary",
             "core_slots_json", "optional_slots_json", "hardpoints_json",
             "utilities", "quirks_json", "game_version", "source", "verified_at")

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _load_build_db():
    spec = importlib.util.spec_from_file_location(
        "build_db_ship_bulkheads_test",
        ROOT / "tools" / "knowledge" / "build_db.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _dump(db_path, sql):
    con = sqlite3.connect("file:%s?mode=ro" % Path(db_path).as_posix(), uri=True)
    try:
        return [tuple(r) for r in con.execute(sql)]
    finally:
        con.close()


def _scalar(db_path, sql):
    return _dump(db_path, sql)[0][0]


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _run_temp_build(mod, out_dir):
    """Одна build(skip_fetch=True) в out_dir с подменой ВСЕХ проектных записей:
    KNOWNLEDGE/DB/DB_TMP -> temp; sc.STATE_FILE -> копия проектного
    sync_state (mark() пишет только в копию); sc.log -> заглушка; mod._rel ->
    fallback вне ROOT. Globals восстанавливаются в finally."""
    orig = (mod.KNOWLEDGE, mod.DB, mod.DB_TMP,
            mod.sc.STATE_FILE, mod.sc.log, mod._rel)
    state_copy = out_dir.parent / ("sync_state_%s.json" % out_dir.name)
    shutil.copy2(PROJ_STATE, state_copy)
    mod.KNOWLEDGE = out_dir
    mod.DB = out_dir / "ed.db"
    mod.DB_TMP = out_dir / "ed.db.tmp"
    mod.sc.STATE_FILE = state_copy
    mod.sc.log = lambda *a, **k: None
    orig_rel = mod._rel

    def _safe_rel(path):
        try:
            return orig_rel(path)
        except ValueError:
            return str(path)

    mod._rel = _safe_rel
    try:
        return mod.build(skip_fetch=True)
    finally:
        (mod.KNOWLEDGE, mod.DB, mod.DB_TMP,
         mod.sc.STATE_FILE, mod.sc.log, mod._rel) = orig


def main() -> int:
    sha_db_before = hashlib.sha256(PROJ_DB.read_bytes()).hexdigest()
    state_before = PROJ_STATE.read_bytes()

    try:
        mod = _load_build_db()
        with tempfile.TemporaryDirectory(prefix="ed_ship_bulkheads_build_") as td:
            td = Path(td)
            # Две сборки в РАЗНЫЕ temp-каталоги на одних исходных данных.
            _run_temp_build(mod, td / "build1")
            _run_temp_build(mod, td / "build2")

            # SMOKE ПЕРВЫМ ДЕЛОМ: проектные файлы не изменились — только
            # потом ассерты (вердикт §10.2 механика / реестр рисков §14.1).
            check(hashlib.sha256(PROJ_DB.read_bytes()).hexdigest() == sha_db_before,
                  "проекный knowledge/ed.db изменён temp-сборкой (sha256)")
            check(PROJ_STATE.read_bytes() == state_before,
                  "проектный data/sync_state.json изменён temp-сборкой (байты)")

            db1 = td / "build1" / "ed.db"
            db2 = td / "build2" / "ed.db"
            check(db1.is_file() and db2.is_file(), "temp-БД созданы")

            # (а) ИДЕМПОТЕНТНОСТЬ — логическое равенство дампов (не sha файлов).
            check(_dump(db1, "SELECT * FROM ship_bulkheads ORDER BY ship_id, id") ==
                  _dump(db2, "SELECT * FROM ship_bulkheads ORDER BY ship_id, id"),
                  "идемпотентность: дамп ship_bulkheads двух сборок равен")
            check(_dump(db1, "SELECT id, heat_capacity FROM ships ORDER BY id") ==
                  _dump(db2, "SELECT id, heat_capacity FROM ships ORDER BY id"),
                  "идемпотентность: дамп (id, heat_capacity) двух сборок равен")

            # (б) старые колонки ships не изменились (красная линия H5 №2).
            cols = ", ".join(ORIG_COLS)
            check(_dump(db1, "SELECT %s FROM ships ORDER BY id" % cols) ==
                  _dump(PROJ_DB, "SELECT %s FROM ships ORDER BY id" % cols),
                  "ships ИСХОДНЫЕ 32 колонки temp-сборки == проектной ed.db")

            # (в) NULL-гигиена, spot-check'и §10.1, покрытие, PRAGMA.
            n_rows = _scalar(db1, "SELECT COUNT(*) FROM ship_bulkheads")
            check(n_rows == 247, "ship_bulkheads: %d строк, ожидание 247" % n_rows)
            n_ships_bh = _scalar(db1, "SELECT COUNT(DISTINCT ship_id) FROM ship_bulkheads")
            check(n_ships_bh == 49, "ship_bulkheads: %d ship_id, ожидание 49" % n_ships_bh)
            n_null = _scalar(db1,
                "SELECT COUNT(*) FROM ship_bulkheads WHERE ship_id IS NULL OR id IS NULL"
                " OR name IS NULL OR mass IS NULL OR hullboost IS NULL"
                " OR cost_cr IS NULL OR source IS NULL OR verified_at IS NULL")
            check(n_null == 0, "ship_bulkheads: %d строк с NULL в NOT NULL-колонках" % n_null)
            check(_scalar(db1, "SELECT COUNT(*) FROM ship_bulkheads"
                               " WHERE ship_id='adder'") == 5,
                  "spot-check: adder == 5 строк брони")
            check(_scalar(db1, "SELECT COUNT(*) FROM ship_bulkheads"
                               " WHERE ship_id='anaconda2'") == 6,
                  "покрытие: anaconda2 == 6 записей")
            check(_scalar(db1, "SELECT COUNT(*) FROM ship_bulkheads"
                               " WHERE ship_id='explorer_nx'") == 6,
                  "покрытие: explorer_nx == 6 записей")
            check(_scalar(db1, "SELECT COUNT(*) FROM ship_bulkheads"
                               " WHERE eddbid IS NULL") == 57,
                  "нормализация eddbID 0->NULL: 57 NULL из 247")
            check(_scalar(db1, "SELECT COUNT(*) FROM ship_bulkheads"
                               " WHERE symbol IS NOT NULL") == 11,
                  "symbol: 11 заполненных из 247")
            py = {r[0]: r for r in _dump(db1, "SELECT id, mass, hullboost, cost_cr"
                                             " FROM ship_bulkheads"
                                             " WHERE ship_id='python' ORDER BY id")}
            check(py.get("bO") == ("bO", 0, 0.8, 0),
                  "python Lightweight bO: mass=0/hullboost=0.8/cost=0 — %s" % (py.get("bO"),))
            check(py.get("bP") == ("bP", 26, 1.52, 22791271),
                  "python Reinforced bP: 26/1.52 — %s" % (py.get("bP"),))
            check(py.get("bQ") == ("bQ", 53, 2.5, 51280361),
                  "spot-check python bQ: 53/2.5/51280361 — %s" % (py.get("bQ"),))
            check(_scalar(db1, "SELECT COUNT(*) FROM ships WHERE heat_capacity IS NOT NULL")
                  == 49, "heat_capacity IS NOT NULL == 49")
            check(_scalar(db1, "SELECT heat_capacity FROM ships WHERE id='python'") == 300,
                  "heat_capacity('python') == 300")
            check(_scalar(db1, "SELECT heat_capacity FROM ships WHERE id='adder'") == 170,
                  "heat_capacity('adder') == 170")
            # Аномалия OI-9: импортируется КАК ЕСТЬ (не «чинить» 26->47).
            check(_scalar(db1, "SELECT COUNT(*) FROM ship_bulkheads"
                               " WHERE ship_id='diamondback_explorer'"
                               " AND name='Mirrored Surface Composite'"
                               " AND mass=26") == 1,
                  "spot-check OI-9: DBX Mirrored mass=26 == 1 строка")
            # source/verified_at: построчный provenance (вердикт §4.1).
            sources = {r[0] for r in _dump(db1, "SELECT DISTINCT source FROM ship_bulkheads")}
            check(len(sources) == 49 and all(
                re.fullmatch(r"data/coriolis/ships/[a-z0-9_]+\.json", s) for s in sources),
                "source: 49 относительных путей data/coriolis/ships/*.json")
            expected_verified = ""
            try:
                st = json.loads(state_before.decode("utf-8"))
                expected_verified = (st.get("coriolis_modules", {})
                                     .get("last_sync", "") or "")[:10]
            except Exception:
                pass
            verified = {r[0] for r in _dump(db1, "SELECT DISTINCT verified_at FROM ship_bulkheads")}
            check(all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) for v in verified),
                  "verified_at: ISO-дата у всех строк — %s" % (verified,))
            if expected_verified:
                check(verified == {expected_verified},
                      "verified_at == дата синка coriolis-датасета (%s), не дата запуска"
                      % expected_verified)
            check(not _dump(db1, "PRAGMA foreign_key_check"),
                  "PRAGMA foreign_key_check пуст")
            check(_dump(db1, "PRAGMA integrity_check") == [("ok",)],
                  "PRAGMA integrity_check == ok")
            check(_scalar(db1, "SELECT COUNT(*) FROM sqlite_master WHERE type='index'"
                               " AND name='idx_ship_bulkheads_symbol'") == 1,
                  "индекс idx_ship_bulkheads_symbol создан")

            # (г) acceptance не снижен: порог Sol в исходнике + сборки прошли
            # acceptance (build() завершился без исключения — две сборки выше).
            src = (ROOT / "tools" / "knowledge" / "build_db.py").read_text(encoding="utf-8")
            m = re.search(r"n_sol_com >= (\d+)", src)
            check(m is not None, "порог n_sol_com найден в исходнике build_db.py")
            check(int(m.group(1)) >= 500,
                  "порог Sol не снижен: %s >= 500" % (m.group(1) if m else "?",))

            # Кросс-валидация EDCommons <-> coriolis как fail-fast (вердикт §6).
            proj_edc_sha = _sha(ROOT / "data" / "ed_commons" / "ships.json")
            xdata = td / "xval_data"
            (xdata / "ed_commons").mkdir(parents=True)
            (xdata / "coriolis" / "ships").mkdir(parents=True)
            shutil.copy2(ROOT / "data" / "ed_commons" / "ships.json",
                         xdata / "ed_commons" / "ships.json")
            for f in (ROOT / "data" / "coriolis" / "ships").glob("*.json"):
                shutil.copy2(f, xdata / "coriolis" / "ships" / f.name)

            def _xval(mod, data_dir):
                orig_data, orig_log = mod.sc.DATA, mod.sc.log
                mod.sc.DATA = data_dir
                mod.sc.log = lambda *a, **k: None
                try:
                    mod.cross_validate_hulls()
                    return None
                except RuntimeError as e:
                    return e
                finally:
                    mod.sc.DATA, mod.sc.log = orig_data, orig_log

            check(_xval(mod, xdata) is None,
                  "кросс-валидация на неизменённых копиях источников прошла")

            # Одно искусственное расхождение: python base_armour 260 -> 261.
            edc_path = xdata / "ed_commons" / "ships.json"
            edc = json.loads(edc_path.read_text(encoding="utf-8"))
            hit = 0
            for s in edc:
                if s["id"] == "python":
                    s["base_armour"] = 261
                    hit += 1
            check(hit == 1, "искусственное расхождение нанесено (python)")
            edc_path.write_text(json.dumps(edc, ensure_ascii=False), encoding="utf-8")
            err = _xval(mod, xdata)
            check(err is not None,
                  "одно расхождение — кросс-валидация обязана упасть (fail-fast)")
            check(err is not None and "python" in str(err) and "base_armour" in str(err),
                  "отчёт содержит корабль и поле: %s" % (err,))
            check(_sha(ROOT / "data" / "ed_commons" / "ships.json") == proj_edc_sha,
                  "проектный data/ed_commons/ships.json не изменён")

            # === P2 (вердикт 01 §12, решение ГЧ OI-10): явный 0.0 массы grp rf/fs ===
            n_rf_fs = _scalar(db1, "SELECT COUNT(*) FROM modules WHERE grp IN ('rf','fs')")
            check(n_rf_fs == 60,
                  "P2: строк rf/fs == 60 (fs 40 + rf 20), замер %d" % n_rf_fs)
            n_rf_fs_null = _scalar(db1, "SELECT COUNT(*) FROM modules"
                                        " WHERE mass IS NULL AND grp IN ('rf','fs')")
            check(n_rf_fs_null == 0,
                  "P2: NULL mass в rf/fs == 0 (acceptance-счётчик), замер %d" % n_rf_fs_null)
            n_rf_fs_zero = _scalar(db1, "SELECT COUNT(*) FROM modules"
                                        " WHERE grp IN ('rf','fs') AND mass = 0.0")
            check(n_rf_fs_zero == 60,
                  "P2: все 60 строк rf/fs имеют mass=0.0, замер %d" % n_rf_fs_zero)
            n_other_null = _scalar(db1, "SELECT COUNT(*) FROM modules"
                                        " WHERE mass IS NULL AND grp NOT IN ('rf','fs')")
            check(n_other_null == 50,
                  "P2: NULL-массы прочих grp НЕ тронуты == 50, замер %d" % n_other_null)
            check(_dump(db1, "SELECT id, grp, mass FROM modules"
                             " WHERE grp IN ('rf','fs') ORDER BY id") ==
                  _dump(db2, "SELECT id, grp, mass FROM modules"
                             " WHERE grp IN ('rf','fs') ORDER BY id"),
                  "P2: UPDATE идемпотентен — дамп rf/fs двух сборок равен")

            # Регресс-ассерт H5 (вердикт §12): mass_total_t фита с rf/fs-модулями
            # (пресет core_mining, Python) НЕ меняется между «масса=NULL» (до-P2)
            # и «масса=0.0» (после-P2). Основание нейтральности: аудит 04 §5 P2 +
            # арбитраж №3 — массу читают как float(mass or 0.0) (data_layer.py:705;
            # fit_engine._place_spec и mass_core/mass_fit) — NULL и 0.0
            # неразличимы. Данные — реальный каталог DataLayer (проектная ed.db
            # mode=ro); подмена трогает ТОЛЬКО mass записей grp rf/fs.
            from app import fit_engine as fe
            from app.data_layer import DataLayer
            dl = DataLayer()
            try:
                cat = dl.get_equipment_catalog()
                mods = cat["modules"]
                core_mods = cat.get("core_modules") or []
                core_by_sym = cat.get("core_by_symbol") or {}
                ships_cat = {s["id"]: s for s in cat["ships"]}

                def _mine_fit(null_rf_fs):
                    def _swap(m):
                        if m.get("grp") in ("rf", "fs"):
                            m2 = dict(m)
                            m2["mass"] = None if null_rf_fs else 0.0
                            return m2
                        return m
                    return fe.build_fit(
                        "core_mining", ships_cat["python"], [_swap(m) for m in mods],
                        core_modules=[_swap(m) for m in core_mods],
                        core_by_symbol={k: _swap(v) for k, v in core_by_sym.items()})

                f_null = _mine_fit(True)
                f_zero = _mine_fit(False)
                rf_fs_fitted = [p for p in f_null["positions"]
                                if p.get("fitted") and p.get("grp") in ("rf", "fs")]
                check(rf_fs_fitted,
                      "P2-ассерт: фит core_mining (python) содержит rf/fs-модули "
                      "(иначе ассерт пустой)")
                ps_null = f_null.get("power_stats") or {}
                ps_zero = f_zero.get("power_stats") or {}
                check(bool(ps_null) and bool(ps_zero),
                      "P2-ассерт: power_stats вычислены (core_modules переданы)")
                check(ps_null.get("mass_total_t") == ps_zero.get("mass_total_t"),
                      "P2-ассерт H5: mass_total_t не меняется: NULL=%s vs 0.0=%s"
                      % (ps_null.get("mass_total_t"), ps_zero.get("mass_total_t")))
                check(f_null["mass_fit_modules_t"] == f_zero["mass_fit_modules_t"],
                      "P2-ассерт H5: mass_fit_modules_t не меняется")
            finally:
                dl.close()
    finally:
        shutil.rmtree(_ISO_TMP, ignore_errors=True)

    print("OK test_ship_bulkheads_db: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())