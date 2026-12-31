"""Тесты UI-частей B и D: радиус-поиск «От текущей точки» (v2) и «Сложные
маршруты» (цепочки лег). Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_ui_region_chains.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen до импорта PySide6).

Покрытие (night-15, задачи B/D):
  B: sync_service — региональный блок (slug/путь кэша, TTL 6 ч, оценка
     загрузки, fetch_region_data с фейковым подпроцессом — БЕЗ сети);
     блок «От текущей точки» на вкладке поиска (якорь, радиус 1..100,
     дефолт 2×jump_range, подсказка «≈ N прыжков», settings.region_radius_ly);
     воркер RegionWorker с мок- fetch_region_data; диалог подтверждения
     радиуса >60 ly (Q4b: Yes — догрузка, No — отказ).
  D: ChainDialog — параметры по спеке §2/§3.2 (дефолты, диапазон лег 2–10,
     критерий, бюджет, оценка ограничения N·r vs радиус, шаблон-prefill);
     ChainWorker на синтетическом кэше (якорь по имени, build_chains,
     ошибка «якорь не найден»); вкладка «Сложные маршруты» (строка старта,
     лега возврата «(возврат)», возраст цепочки, итоговая панель);
     D3 — нет кэша -> предложение синка + автопостроение после регион-
     поиска; D5 — шаблоны в settings.saved_searches (round-trip).

Регрессии правок после ревью night-16 (исполнение night-17):
  BD-1 pending-цепочка после ПУСТОГО результата регион-поиска;
  BD-6 fallback якоря — чужая одноимённая станция не подставляется;
  BD-3 нейтральное начальное состояние вкладки «Сложные маршруты»;
  BD-4 лёгкая оценка кэша по голове файла (region_cache_head/
       region_cache_fresh — UI-поток не парсит полный JSON);
  BD-5 in-memory кэш региона — TTL 6 ч;
  решения ГА 2026-12-27: строка edsm_region на вкладке «Синхронизация» +
  sync_region (пункт меню трея «Синхронизировать регион…»);
  prune — newest-5 region_*.json (protect — только что записанный).

Данные — синтетический региональный кэш (схема fetch_region) + FakeDataLayer
из test_ui_smoke. Живых HTTP-запросов нет: fetch_region_data и подпроцесс
--fake'ятся; sync_service.ROOT подменяется на временный каталог.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def wait_until(cond, timeout=10.0):
    """Прокачиваем событийный цикл до cond или таймаута (воркеры в пуле)."""
    from PySide6.QtWidgets import QApplication
    t0 = time.time()
    while not cond() and time.time() - t0 < timeout:
        QApplication.processEvents()
        time.sleep(0.01)
    return cond()


# Зонд покрытия радиуса (спека §6.3, night-18): по умолчанию БЕЗ сети —
# пустой список систем => сводка нулевая => кэш не читается и диалог
# покрытия не показывается (поисковые тесты идут прежнее поведение).
# Тест зонда (test_region_coverage_probe) подменяет синглтоны точечно.
from app import sync_service as _ss_region_mod  # noqa: E402

_ss_region_mod.sphere_systems = lambda anchor, radius_ly, **kw: []


# --- синтетический региональный кэш (схема tools/sync/fetch_region.py) ---

_ISO_FMT = "%Y-%m-%dT%H:%M:%SZ"


def _com(symbol, name, buy=0, sell=0, supply=0, demand=0):
    return {"symbol": symbol, "name": name, "category": "Metals",
            "buy_price": buy, "sell_price": sell,
            # позиции с ценой покупки в фикстуре задуманы как в наличии на складе
            "supply": (500 if buy and buy > 0 and not supply else supply),
            "demand": demand}


def _pads():
    return {"large": True, "medium": True, "small": True}


def synth_cache(age_h: float = 1.0) -> dict:
    """Кэш «Sol r=30»: якорь Abraham Station (покупка Platinum 30000,
    Silver 10000/продажа 12500, Gold 5000); Alpha Centauri 4.4 ly —
    Daedalus (продажа Platinum 40000/Silver 12000/Gold 6500, покупка
    Silver 10500 для обратного плеча петли)."""
    date = (datetime.now(timezone.utc)
            - timedelta(hours=age_h)).strftime(_ISO_FMT)
    return {
        "meta": {"anchor": "Sol", "radius_ly": 30.0, "generated_at": date,
                 "source": "edsm",
                 "stats": {"systems_total": 2, "systems_ok": 2}},
        "anchor": {"name": "Sol",
                   "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                   "distance_ly": 0.0},
        "systems": [
            {"name": "Sol", "id64": None,
             "coords": {"x": 0.0, "y": 0.0, "z": 0.0}, "distance_ly": 0.0,
             "stations": [{"id": 1, "name": "Abraham Station",
                           "type": "Orbis", "landing_pads": _pads(),
                           "market_update_time": date, "data_date": date,
                           "commodities": [_com("platinum", "Platinum",
                                                buy=30000),
                                           _com("silver", "Silver",
                                                buy=10000, sell=12500),
                                           _com("gold", "Gold", buy=5000)]}]},
            {"name": "Alpha Centauri", "id64": None,
             "coords": {"x": 4.4, "y": 0.0, "z": 0.0},
             "distance_ly": 4.4,
             "stations": [{"id": 2, "name": "Daedalus",
                           "type": "Coriolis", "landing_pads": _pads(),
                           "market_update_time": date, "data_date": date,
                           "commodities": [
                               _com("platinum", "Platinum",
                                    sell=40000, demand=100),
                               _com("silver", "Silver", buy=10500,
                                    sell=12000, demand=100),
                               _com("gold", "Gold", sell=6500, demand=50)]}]},
        ],
    }


# ------------------------------------------------------- B: sync_service


def test_region_cache_helpers():
    from app import sync_service
    with tempfile.TemporaryDirectory() as td:
        orig_root = sync_service.ROOT
        sync_service.ROOT = Path(td)
        try:
            p = sync_service.region_cache_path("Alpha Centauri", 30.0)
            check(p == Path(td) / "data" / "economy"
                  / "region_alpha_centauri_30.json",
                  "путь кэша: slug + радиус: %s" % p.name)
            check(sync_service.load_region_cache("Alpha Centauri", 30.0)
                  is None, "кэша нет -> None")
            now = datetime.now(timezone.utc)
            cache = {"meta": {"anchor": "Alpha Centauri", "radius_ly": 30.0,
                              "generated_at": now.strftime(_ISO_FMT),
                              "stats": {"systems_total": 123}},
                     "systems": []}
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(cache), encoding="utf-8")
            check(sync_service.load_region_cache("Alpha Centauri", 30.0)
                  is not None, "свежий кэш (<6 ч) прочитан")
            check(sync_service.load_region_cache("Alpha Centauri", 25.0)
                  is None, "другой радиус -> None")
            check(sync_service.load_region_cache("Sol", 30.0) is None,
                  "другой якорь -> None")
            # BD-4: ЛЁГКАЯ оценка — голова файла (regex по meta), без полного
            # парсинга JSON; те же условия свежести, что у load_region_cache
            head = sync_service.region_cache_head("Alpha Centauri", 30.0)
            check(head is not None
                  and head["anchor"] == "Alpha Centauri"
                  and head["radius_ly"] == 30.0
                  and head["generated_at"]
                  and head["systems_total"] == 123,
                  "region_cache_head: поля meta из головы файла: %s" % head)
            check(sync_service.region_cache_head("Sol", 30.0) is None,
                  "BD-4: файла кэша нет -> голова None")
            check(sync_service.region_cache_fresh("Alpha Centauri", 30.0)
                  is True, "BD-4: свежий кэш — голова говорит «fresh»")
            check(sync_service.region_cache_fresh("Alpha Centauri", 25.0)
                  is False, "BD-4: другой радиус — не fresh")
            check(sync_service.region_cache_fresh("Sol", 30.0) is False,
                  "BD-4: кэша нет — не fresh")
            cache["meta"]["generated_at"] = (now - timedelta(hours=7)) \
                .strftime(_ISO_FMT)
            p.write_text(json.dumps(cache), encoding="utf-8")
            check(sync_service.load_region_cache("Alpha Centauri", 30.0)
                  is None, "устарел (7 ч > TTL 6 ч) -> None")
            check(sync_service.region_cache_fresh("Alpha Centauri", 30.0)
                  is False, "BD-4: устаревший кэш (7 ч) — голова: не fresh")
            n, sec = sync_service.estimate_region_load("Alpha Centauri", 30.0)
            check(n == 123
                  and abs(sec - 123 * sync_service.REGION_SEC_PER_SYSTEM)
                  < 1e-9,
                  "оценка из stats кэша: %d систем, %.0f с" % (n, sec))
            p.unlink()
            n, _ = sync_service.estimate_region_load("X", 25.0)
            check(n == 177, "плотностная оценка r=25 -> 177 систем")
            n, _ = sync_service.estimate_region_load("X", 50.0)
            check(n == int(round(177 * (50.0 / 25.0) ** 3)),
                  "плотностная оценка r=50 -> 177*(50/25)^3 = %d" % n)
        finally:
            sync_service.ROOT = orig_root


def test_fetch_region_data_mocked():
    """fetch_region_data: свежий кэш — без подпроцесса; иначе подпроцесс
    (фейк subprocess.run пишет кэш); rc=1 -> error; пустой якорь -> error."""
    from app import sync_service
    calls = []

    class FakeSubprocessModule:
        rc = 0
        TimeoutExpired = subprocess.TimeoutExpired

        @staticmethod
        def run(cmd, **kw):
            calls.append(list(cmd))
            anchor = cmd[cmd.index("--anchor") + 1]
            radius = float(cmd[cmd.index("--radius-ly") + 1])
            now = datetime.now(timezone.utc)
            cache = {"meta": {"anchor": anchor, "radius_ly": radius,
                              "generated_at": now.strftime(_ISO_FMT),
                              "stats": {"systems_total": 5}},
                     "anchor": {"name": anchor, "coords": None,
                                "distance_ly": 0.0},
                     "systems": []}
            path = sync_service.region_cache_path(anchor, radius)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(cache), encoding="utf-8")

            class P:
                returncode = FakeSubprocessModule.rc
                stdout = ""
                stderr = ""
            return P()

    with tempfile.TemporaryDirectory() as td:
        orig_root = sync_service.ROOT
        orig_sub = sync_service.subprocess
        sync_service.ROOT = Path(td)
        sync_service.subprocess = FakeSubprocessModule
        # GA-2: prune перехватываем — проверяем вызов после успешных прогонов
        prune_calls = []
        orig_prune = sync_service.prune_region_caches
        sync_service.prune_region_caches = \
            lambda *a, **k: prune_calls.append((a, k)) or 0
        try:
            res = sync_service.fetch_region_data("Sol", 30.0)
            check(res["status"] == "ok" and res["cache"] is not None,
                  "прогон без кэша -> ok: %s" % res["status"])
            check(len(calls) == 1 and "--anchor" in calls[0]
                  and "Sol" in calls[0],
                  "подпроцесс вызван с --anchor/--radius-ly: %s" % calls)
            res2 = sync_service.fetch_region_data("Sol", 30.0)
            check(res2["status"] == "cache_hit" and len(calls) == 1,
                  "свежий кэш -> cache_hit, подпроцесс НЕ вызван")
            # устаревший кэш -> новый прогон
            p = sync_service.region_cache_path("Sirius", 30.0)
            old = (datetime.now(timezone.utc)
                   - timedelta(hours=8)).strftime(_ISO_FMT)
            p.write_text(json.dumps({"meta": {"anchor": "Sirius",
                                              "radius_ly": 30.0,
                                              "generated_at": old}}),
                         encoding="utf-8")
            FakeSubprocessModule.rc = 2
            res3 = sync_service.fetch_region_data("Sirius", 30.0)
            check(res3["status"] == "partial" and res3["cache"] is not None
                  and len(calls) == 2,
                  "устаревший кэш перезаписан; rc=2 -> partial")
            FakeSubprocessModule.rc = 1
            res4 = sync_service.fetch_region_data("Hyades", 30.0)
            check(res4["status"] == "error" and res4["cache"] is None,
                  "rc=1 -> error")
            res5 = sync_service.fetch_region_data("", 30.0)
            check(res5["status"] == "error", "пустой якорь -> error")
            # GA-2: prune вызван после успешных прогонов (Sol ok, Sirius
            # partial); на error-прогонах (rc=1, пустой якорь) — НЕ вызван
            check(len(prune_calls) == 2,
                  "GA-2: prune после ok/partial прогонов: %d вызов(ов)"
                  % len(prune_calls))
            protects = [kw.get("protect") for _, kw in prune_calls]
            check(protects[0] == sync_service.region_cache_path("Sol", 30.0)
                  and protects[1]
                  == sync_service.region_cache_path("Sirius", 30.0),
                  "GA-2: protect = путь только что записанного кэша: %s"
                  % protects)
        finally:
            sync_service.prune_region_caches = orig_prune
            sync_service.subprocess = orig_sub
            sync_service.ROOT = orig_root


def test_settings_region_field():
    from app.settings import default_settings, load_settings
    s = default_settings()
    check(s.region_radius_ly is None,
          "дефолт region_radius_ly = None (= 2×jump_range)")
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        p.write_text(json.dumps({"region_radius_ly": 25}), encoding="utf-8")
        s, warns = load_settings(p)
        check(s.region_radius_ly == 25 and not warns,
              "typed-мап: int принят: %r" % s.region_radius_ly)
        p.write_text(json.dumps({"region_radius_ly": "много"}),
                     encoding="utf-8")
        s, warns = load_settings(p)
        check(s.region_radius_ly is None and warns,
              "typed-мап: строка -> default None + warning")
        p.write_text(json.dumps({"region_radius_ly": None}),
                     encoding="utf-8")
        s, warns = load_settings(p)
        check(s.region_radius_ly is None and not warns,
              "null легален (_NULLABLE_FIELDS)")


# ------------------------------------------------------- B: UI-блок и воркер


def test_ui_region_block(bridge):
    from app import sync_service
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    settings = default_settings()
    # §1.12 (план E1-r2 §7): точечная параметризация режимом — сценарии
    # клика поиска этого теста ждут традиционный путь fetch_region
    # (sync_first); дефолтный hybrid проверяет test_ui_economy_modes.py
    settings.economy_mode = "sync_first"
    win = MainWindow(FakeDataLayer(), settings, bridge)
    # B1: блок «От текущей точки»
    check(win.region_anchor_combo.currentText() == "Sol",
          "якорь дефолт — player_system: %s" % win.region_anchor_combo.currentText())
    check([win.region_anchor_combo.itemText(i)
           for i in range(win.region_anchor_combo.count())] == ["Sol"],
          "якорь — синхронизированные системы")
    check(win.region_radius_spin.minimum() == 1
          and win.region_radius_spin.maximum() == 100,
          "радиус 1..100 ly (лимит источника)")
    check(win.region_radius_spin.value() == 30,
          "радиус дефолт = 2×jump_range(15) = 30: %d"
          % win.region_radius_spin.value())
    check("2 прыжка" in win.region_radius_hint.text()
          and "15.0 ly" in win.region_radius_hint.text(),
          "подсказка «≈ N прыжков»: %s" % win.region_radius_hint.text())
    check(win.region_search_btn.text() == "Лучшие контракты отсюда",
          "кнопка «Лучшие контракты отсюда»")
    check(win.search_btn.text() == "Найти контракты",
          "кнопка поиска v1 не тронута")
    # Дефолты радиуса: settings.region_radius_ly — override; jump_range — 2×
    win_s2 = MainWindow(FakeDataLayer(), _with_region_radius(25), bridge)
    check(win_s2.region_radius_spin.value() == 25,
          "settings.region_radius_ly=25 -> спинбокс 25")
    win_s3 = MainWindow(FakeDataLayer(), _with_jump_range(20.0), bridge)
    check(win_s3.region_radius_spin.value() == 40
          and "2 прыжка" in win_s3.region_radius_hint.text(),
          "jump_range=20 -> радиус 40, подсказка 2 прыжка")
    win_s2.close()
    win_s3.close()

    # B3: воркер-контракт с мок- fetch_region_data (БЕЗ сети)
    captured = {}
    orig_fetch = sync_service.fetch_region_data

    def fake_fetch(anchor, radius_ly,
                   timeout_s=sync_service.REGION_TIMEOUT_S):
        captured["anchor"] = anchor
        captured["radius"] = radius_ly
        return {"status": "ok", "cache": synth_cache(), "detail": "",
                "duration_s": 0.0}

    sync_service.fetch_region_data = fake_fetch
    try:
        win.show()
        check(wait_until(lambda: not win._search_running),
              "первичный поиск v1 завершился")
        win.run_region_search()
        check(wait_until(lambda: not win._region_running),
              "региональный поиск в QThreadPool завершился")
        check(captured == {"anchor": "Sol", "radius": 30.0},
              "воркер вызван с якорем/радиусом формы: %s" % captured)
        check(win.states.currentWidget() is win._region_results_page,
              "страница результатов v2")
        check(win.region_table.rowCount() == 3,
              "3 межзвёздных контракта: %d" % win.region_table.rowCount())
        check(win.region_table.item(0, 0).text() == "Alpha Centauri",
              "ранжир CR/час: Platinum-пара первая (система): %s"
              % win.region_table.item(0, 0).text())
        check(win.region_table.item(0, 1).text() == "Daedalus",
              "станция продажи: %s" % win.region_table.item(0, 1).text())
        check("Platinum" in win.region_table.item(0, 2).text(),
              "товар: %s" % win.region_table.item(0, 2).text())
        check(win.region_table.item(0, 3).text() == "30 000",
              "цена покупки из кэша: %s" % win.region_table.item(0, 3).text())
        check(win.region_table.item(0, 4).text() == "40 000",
              "цена продажи из кэша: %s" % win.region_table.item(0, 4).text())
        check(win.region_table.item(0, 5).text() == "33,3",
              "маржа в процентах (колонка 5): %s" % win.region_table.item(0, 5).text())
        check(win.region_table.item(0, 8).text() == "1",
              "хопы = ceil(4.4/15) = 1: %s" % win.region_table.item(0, 8).text())
        check("свежие" in win.region_table.item(0, 12).text(),
              "возраст данных fresh (1 ч): %s"
              % win.region_table.item(0, 12).text())
        check(win._last_region is not None
              and win._last_region["cache"] is not None,
              "кэш региона сохранён для цепочек")
        check(win._last_region_params == ("Sol", 30.0),
              "параметры региона сохранены: %s" % (win._last_region_params,))

        # B2: радиус > 60 ly — QDialog-question с оценкой (Q4b)
        box_calls = []
        fetch_calls = []

        class FakeBox:
            class StandardButton:
                Yes = 1
                No = 0
            answer = 0

            @staticmethod
            def question(parent, title, text, buttons=None, default=None):
                box_calls.append((title, text))
                return FakeBox.answer

            @staticmethod
            def warning(*a, **k):
                box_calls.append(("warning", a))

            @staticmethod
            def information(*a, **k):
                pass

        def fake_fetch2(anchor, radius_ly,
                        timeout_s=sync_service.REGION_TIMEOUT_S):
            fetch_calls.append((anchor, radius_ly))
            return {"status": "cache_hit", "cache": synth_cache(),
                    "detail": "", "duration_s": 0.0}

        import app.window as window_module
        orig_box = window_module.QMessageBox
        orig_fresh = sync_service.region_cache_fresh
        orig_save = window_module.save_settings
        window_module.QMessageBox = FakeBox
        # BD-8 persist: setValue в spin -> save_settings; реальный
        # app/settings.json тесты НЕ трогают
        window_module.save_settings = lambda s, path=None: None
        sync_service.fetch_region_data = fake_fetch2
        # BD-4: подтверждение >60 ly опирается на ЛЁГКУЮ проверку головы
        # кэша (region_cache_fresh), а не на полный парсинг load_region_cache
        sync_service.region_cache_fresh = lambda *a, **k: False  # кэш не свежий
        try:
            win.region_radius_spin.setValue(70)
            FakeBox.answer = FakeBox.StandardButton.No
            win.run_region_search()
            check(len(box_calls) == 1 and not fetch_calls
                  and not win._region_running,
                  "r=70, ответ «Нет» — догрузки нет")
            check("систем" in box_calls[0][1] and "мин" in box_calls[0][1],
                  "диалог содержит оценку (системы/минуты): %s"
                  % box_calls[0][1][:120])
            box_calls.clear()
            FakeBox.answer = FakeBox.StandardButton.Yes
            win.run_region_search()
            check(wait_until(lambda: not win._region_running),
                  "r=70, «Да» — поиск завершился")
            check(len(box_calls) == 1 and fetch_calls == [("Sol", 70.0)],
                  "«Да» — догрузка выполнена: %s" % fetch_calls)
            # Радиус <= 60 — подтверждение НЕ показывается
            box_calls.clear()
            fetch_calls.clear()
            win.region_radius_spin.setValue(30)
            win.run_region_search()
            check(wait_until(lambda: not win._region_running)
                  and not box_calls and fetch_calls == [("Sol", 30.0)],
                  "r=30 <= 60 — без диалога подтверждения")
        finally:
            window_module.QMessageBox = orig_box
            window_module.save_settings = orig_save
            sync_service.region_cache_fresh = orig_fresh
    finally:
        sync_service.fetch_region_data = orig_fetch
    win.close()


def _with_region_radius(value):
    from app.settings import default_settings
    s = default_settings()
    s.region_radius_ly = value
    return s


def _with_jump_range(value):
    from app.settings import default_settings
    s = default_settings()
    s.jump_range_ly = value
    return s


# ------------------------------------------------------- D: диалог/воркер


def test_chain_dialog():
    from app.chain_engine import ChainConfig
    from app.window import ChainDialog

    dlg = ChainDialog(None, "Sol", "Abraham Station", 15.0, 30.0,
                      "Adder (трюм 30 т)", "1 000 000 CR")
    check(dlg.n_legs_spin.value() == 2, "N лег дефолт 2 (решение 1)")
    check(dlg.n_legs_spin.minimum() == 2 and dlg.n_legs_spin.maximum() == 10,
          "диапазон лег 2–10")
    check(dlg.closed_btn.isChecked() and not dlg.open_btn.isChecked(),
          "завершение дефолт — петля (решение 2)")
    check(dlg.criterion_combo.currentData() == "cr_per_h",
          "критерий дефолт — CR/час (решение 4)")
    check(not dlg.budget_spin.isEnabled(),
          "бюджет неактивен, пока критерий не «Бюджет времени»")
    check(not dlg.age_check.isChecked(),
          "чекбокс «фильтровать по возрасту» выкл (как v1)")
    check(not dlg.continue_best_check.isChecked(),
          "чекбокс «продолжать с лучшим доступным» выкл (решение 7)")
    check("Внимание" not in dlg.limit_label.text(),
          "2 лега × 15 ly = 30 <= радиус 30 — предупреждения нет")
    p = dlg.chain_params()
    check(p["n_legs"] == 2 and p["closed"] is True
          and p["criterion"] == "cr_per_h" and p["time_budget_min"] is None,
          "chain_params дефолты: %s" % p)
    # Оценка ограничения N·r (spec §3.2): 3 лега × 15 = 45 > 30 — внимание
    dlg.n_legs_spin.setValue(3)
    check("Внимание" in dlg.limit_label.text(),
          "N·r > радиуса — предупреждение: %s" % dlg.limit_label.text()[:80])
    # Бюджет времени
    dlg.criterion_combo.setCurrentIndex(
        dlg.criterion_combo.findData("time_budget"))
    check(dlg.budget_spin.isEnabled(), "бюджет активирован выбором критерия")
    dlg.budget_spin.setValue(90)
    p = dlg.chain_params()
    check(p["criterion"] == "time_budget" and p["time_budget_min"] == 90.0,
          "budget-параметры: %s" % p)
    cfg = ChainConfig(anchor_station_id=1, n_legs=p["n_legs"],
                      closed=p["closed"], criterion=p["criterion"],
                      time_budget_min=p["time_budget_min"])
    check(cfg.n_legs == 3 and cfg.criterion == "time_budget",
          "параметры диалога валидны для ChainConfig")
    # Шаблон-prefill (решение 8)
    tpl = {"n_legs": 5, "closed": False, "criterion": "profit",
           "time_budget_min": None, "pad_size": "M", "age_filter": True,
           "age_h": 12, "continue_with_best": True}
    dlg2 = ChainDialog(None, "Sol", "X Station", 15.0, 30.0, "s", "c",
                       template=tpl)
    check(dlg2.n_legs_spin.value() == 5
          and not dlg2.closed_btn.isChecked(),
          "шаблон: N=5, открытая цепочка")
    check(dlg2.criterion_combo.currentData() == "profit", "шаблон: критерий")
    check(dlg2.pad_combo.currentData() == "M", "шаблон: палы")
    check(dlg2.age_check.isChecked() and dlg2.age_spin.value() == 12,
          "шаблон: возраст-фильтр")
    check(dlg2.continue_best_check.isChecked(), "шаблон: лучший доступный")


def test_chain_worker():
    from app.window import ChainWorker, _resolve_anchor_station_id
    from app.chain_engine import ChainConfig

    cache = synth_cache()
    check(_resolve_anchor_station_id(cache, "Sol", "Abraham Station") == 1,
          "якорь резолвится по имени в кэше")
    check(_resolve_anchor_station_id(cache, "Sol", "Нет Такого") is None,
          "нет станции -> None")
    # BD-6 (ревью night-16): тихая подмена ЧУЖОЙ станции запрещена
    cache_dup = {"meta": {}, "systems": [
        {"name": "Sol", "stations": [{"id": 1, "name": "Abraham Station"}]},
        {"name": "Alpha Centauri",
         "stations": [{"id": 2, "name": "Ocellus Starport"}]},
        {"name": "Sirius",
         "stations": [{"id": 3, "name": "Ocellus Starport"}]}]}
    check(_resolve_anchor_station_id(cache_dup, "Alpha Centauri",
                                     "Abraham Station") is None,
          "BD-6: система якоря в кэше, станции там нет -> None "
          "(одноимённая из чужой системы НЕ берётся)")
    check(_resolve_anchor_station_id(cache_dup, "Hip 11831",
                                     "Ocellus Starport") is None,
          "BD-6: системы нет в кэше, одноимённые станции в ДВУХ системах -> None")
    cache_uniq = {"meta": {}, "systems": [
        {"name": "Alpha Centauri",
         "stations": [{"id": 2, "name": "Daedalus"}]}]}
    check(_resolve_anchor_station_id(cache_uniq, "Hip 11831", "Daedalus") == 2,
          "BD-6: системы нет в кэше, имя станции УНИКАЛЬНО по карте -> id взят")
    cfg = ChainConfig(anchor_station_id=0, n_legs=2, closed=True,
                      criterion="cr_per_h", cargo_max_t=30.0,
                      capital_cr=1_000_000.0, jump_range_ly=15.0)
    got = []
    w = ChainWorker(cache, cfg, "Sol", "Abraham Station", {"n_legs": 2})
    w.finished.connect(got.append)
    w.run()
    check(len(got) == 1 and got[0]["error"] == "",
          "ChainWorker: цепочки построены без ошибки: %s" % got[0]["error"])
    chains = got[0]["chains"]
    check(chains, "цепочки найдены")
    best = chains[0]
    check(best.finished_at_anchor, "петля замкнута в якорь")
    check(best.legs[-1].station_name == "Abraham Station"
          and best.legs[-1].system_name == "Sol",
          "последняя лега — возврат в якорь")
    check(best.total_profit_cr > 0 and best.total_time_min > 0
          and best.cr_per_h > 0,
          "итог: %d CR / %.0f мин" % (best.total_profit_cr,
                                      best.total_time_min))
    check(got[0]["anchor"] == ("Sol", "Abraham Station")
          and got[0]["params"] == {"n_legs": 2},
          "сигнал несёт якорь и параметры")
    # Якорь не найден в кэше — ошибка, не падение
    got2 = []
    w2 = ChainWorker(cache, cfg, "Sol", "Нет Такого", {"n_legs": 2})
    w2.finished.connect(got2.append)
    w2.run()
    check(got2[0]["error"] and not got2[0]["chains"],
          "якорь не найден -> error-текст: %s" % got2[0]["error"][:80])


# ------------------------------------------------- D: вкладка и шаблоны


def test_chains_tab(bridge):
    from app import sync_service
    from app.settings import default_settings
    from app.window import CHAIN_COLUMNS, MainWindow
    from test_ui_smoke import FakeDataLayer

    settings = default_settings()
    # §1.12 (план E1-r2 §7): клик поиска ждёт традиционный путь fetch_region
    settings.economy_mode = "sync_first"
    win = MainWindow(FakeDataLayer(), settings, bridge)
    check(win.tabs.tabText(3) == "Сложные маршруты",
          "4-я вкладка «Сложные маршруты»")
    check(win.chain_table.columnCount() == len(CHAIN_COLUMNS),
          "таблица лег: %d колонок" % win.chain_table.columnCount())
    check(win.chain_template_combo.count() == 0,
          "список шаблонов пуст на старте")
    # BD-3 (ревью night-16): ПЕРВОЕ открытие вкладки — нейтральное empty
    # с подсказкой; busy «Строим цепочку лег…» — только во время построения
    check(win.chain_states.currentWidget() is win._chain_empty_page,
          "BD-3: начальное состояние вкладки — empty (не busy)")
    check("Построить сложный маршрут" in win._chain_empty_label.text(),
          "BD-3: empty-страница содержит подсказку запуска: %s"
          % win._chain_empty_label.text()[:80])
    win.show()
    check(wait_until(lambda: not win._search_running), "поиск v1 завершился")

    # D3: кэша региона нет — предложение синка + params запоминаются
    params = {"n_legs": 2, "closed": True, "criterion": "cr_per_h",
              "time_budget_min": None, "pad_size": None, "age_filter": False,
              "age_h": None, "continue_with_best": False,
              "anchor_system": "Sol", "anchor_station": "Abraham Station",
              "anchor_station_id": None, "cargo_max_t": 30,
              "capital_cr": 1_000_000}
    win._last_region = None
    win._last_region_params = None
    win._start_chain_build(dict(params))
    check(win.chain_states.currentWidget() is win._chain_error_page,
          "нет кэша -> error-состояние с предложением синка")
    check("Синхронизируйте регион" in win._chain_error_label.text(),
          "текст предлагает синк региона")
    check(win._pending_chain == params, "параметры цепочки запомнены")

    # Регион-синк (мок) — цепочки строятся АВТОМАТИЧЕСКИ после поиска
    orig_fetch = sync_service.fetch_region_data
    sync_service.fetch_region_data = \
        lambda anchor, radius_ly, timeout_s=sync_service.REGION_TIMEOUT_S: {
            "status": "ok", "cache": synth_cache(), "detail": "",
            "duration_s": 0.0}
    try:
        win.run_region_search()
        check(wait_until(lambda: not win._region_running
                         and not win._chain_running),
              "регион-синк + автопостроение цепочек завершились")
        check(win.chain_states.currentWidget() is win._chain_results_page,
              "страница результатов цепочек")
        best = win._chains[0]
        check(win.chain_table.rowCount() == 1 + len(best.legs),
              "таблица: строка старта + леги (%d)"
              % win.chain_table.rowCount())
        check(win.chain_table.item(0, 0).text() == "Старт",
              "первая строка — станция старта (без сделки)")
        check(win.chain_table.item(0, 2).text() == "Abraham Station",
              "стартовая строка — якорная станция")
        last = win.chain_table.rowCount() - 1
        check("(возврат)" in win.chain_table.item(last, 0).text(),
              "лега возврата помечена «(возврат)» (closed)")
        summary = win.chain_summary.text()
        check("Суммарная прибыль" in summary
              and "лучший одиночный контракт" in summary,
              "итоговая панель: прибыль + сравнение CR/час")
        check("петля" in summary.lower() or "возвращает" in summary,
              "петля отражена в сводке: %s" % summary[:120])
        check("Возраст цепочки" in win.chain_age_label.text(),
              "возраст цепочки (худшая лега): %s"
              % win.chain_age_label.text())
        check(best.total_profit_cr > 0, "прибыль цепочки > 0")

        # N5 (волна C): колонка «Топливо, т» (индекс 11), сводка
        # топлива [ОЦЕНКА] и пометка динамической дальности по кораблю.
        # EXEC-P2 (major batch 2026-12-29): после неё В КОНЕЦ добавлена
        # «Риск» (индекс 12) — индексы 0–11 не сдвинуты.
        fuel_col = CHAIN_COLUMNS.index("Топливо, т")
        check(fuel_col == 11 and CHAIN_COLUMNS[fuel_col] == "Топливо, т",
              "N5: колонка «Топливо, т» — индекс 11: %s" % (CHAIN_COLUMNS,))
        hdr = win.chain_table.horizontalHeaderItem(fuel_col)
        check(hdr is not None and "ОЦЕНКА" in (hdr.toolTip() or ""),
              "N5: тултип колонки — [ОЦЕНКА] с оговорками: %s"
              % (hdr.toolTip() if hdr else None)[:80])
        check(win.chain_table.item(0, fuel_col).text() == "—",
              "N5: строка старта — «—» (сделки нет)")
        for r in range(1, win.chain_table.rowCount()):
            cell = win.chain_table.item(r, fuel_col).text()
            try:
                fuel_val = float(cell)
            except ValueError:
                fuel_val = -1.0
            leg_r = best.legs[r - 1]
            if leg_r.distance_ly is None or leg_r.hops <= 0:
                check(cell == "—",
                      "N5: intra-лега — «—»: %s" % cell)
            else:
                check(fuel_val > 0,
                      "N5: межсистемная лега — топливо > 0 (ряд %d): %s"
                      % (r, cell))
        check("Топливо всего" in summary and "[ОЦЕНКА]" in summary,
              "N5: сводка — топливо всего [ОЦЕНКА]: %s"
              % summary[summary.find("Топливо"):][:120])
        check("Дальность прыжка" in summary and "Adder" in summary,
              "N5: пометка динамической дальности по кораблю: %s"
              % summary[:200])
        check(win._last_chain_cfg.ship == "Adder"
              and win._last_chain_cfg.mass_empty_t is None,
              "N5: cfg.nesёт корабль (масса — оценка coriolis, фита нет)")

        # D5: шаблон — сохранение в settings.saved_searches + round-trip
        import app.window as window_module
        saved = {}
        orig_save = window_module.save_settings
        window_module.save_settings = \
            lambda s, path=None: saved.update(searches=dict(s.saved_searches))
        try:
            win._save_chain_template()
        finally:
            window_module.save_settings = orig_save
        check(saved.get("searches"), "шаблон сохранён в saved_searches")
        name = next(iter(saved["searches"]))
        check(name.startswith("Abraham Station — 2 лег"),
              "имя шаблона (якорь+N+тип+критерий): %s" % name)
        tpl = saved["searches"][name]
        check(tpl["anchor_station"] == "Abraham Station"
              and tpl["anchor_system"] == "Sol" and tpl["n_legs"] == 2
              and tpl["closed"] is True and tpl["criterion"] == "cr_per_h",
              "состав шаблона (решение 8): %s" % tpl)
        with tempfile.TemporaryDirectory() as td:
            from app.settings import load_settings, save_settings
            p = Path(td) / "settings.json"
            s = default_settings()
            s.saved_searches = saved["searches"]
            save_settings(s, p)
            s2, warns = load_settings(p)
            check(s2.saved_searches == saved["searches"] and not warns,
                  "шаблон round-trip через settings.json")

        # Применение шаблона — диалог замокан (модальный exec не гоняем)
        opened = {}

        class FakeDlg:
            def __init__(self, parent, anchor_system, anchor_station,
                         jump_range, region_radius, ship_label, capital_label,
                         template=None):
                opened["anchor"] = (anchor_system, anchor_station)
                opened["template"] = template

            def exec(self):
                from PySide6.QtWidgets import QDialog
                return int(QDialog.DialogCode.Rejected)

        win.chain_template_combo.addItem(name)
        orig_dlg = window_module.ChainDialog
        window_module.ChainDialog = FakeDlg
        try:
            win._apply_chain_template()
        finally:
            window_module.ChainDialog = orig_dlg
        check(opened.get("anchor") == ("Sol", "Abraham Station"),
              "шаблон -> якорь диалога: %r" % (opened.get("anchor"),))
        check(isinstance(opened.get("template"), dict)
              and opened["template"]["n_legs"] == 2,
              "шаблон передан в диалог")
    finally:
        sync_service.fetch_region_data = orig_fetch
    win.close()


def test_chains_fuel_fallback_no_ship_data(bridge):
    """N5 (волна C): данные корабля недоступны (в комбо корабль не выбран,
    в настройках пусто) — честный фолбэк: дальность из настроек без пометки,
    топливо «н/д» (НЕ ноль), cfg.ship=None."""
    from app import sync_service
    from app.settings import default_settings
    from app.window import CHAIN_COLUMNS, MainWindow
    import app.window as window_module
    from test_ui_smoke import FakeDataLayer

    settings = default_settings()
    settings.economy_mode = "sync_first"
    settings.ship_name = ""
    win = MainWindow(FakeDataLayer(), settings, bridge)
    win.show()
    check(wait_until(lambda: not win._search_running), "поиск v1 завершился")
    orig_save = window_module.save_settings
    orig_fetch = sync_service.fetch_region_data
    window_module.save_settings = lambda s, path=None: None
    sync_service.fetch_region_data = \
        lambda anchor, radius_ly, timeout_s=sync_service.REGION_TIMEOUT_S: {
            "status": "ok", "cache": synth_cache(), "detail": "",
            "duration_s": 0.0}
    try:
        win.ship_combo.setCurrentIndex(-1)   # корабль не выбран
        params = _chain_params()
        win._last_region = {"anchor": "Sol", "radius": 30.0,
                            "cache": synth_cache(age_h=1.0)}
        win._last_region_params = ("Sol", 30.0)
        win._start_chain_build(dict(params))
        check(wait_until(lambda: not win._chain_running),
              "построение цепочек завершилось")
        check(win.chain_states.currentWidget() is win._chain_results_page,
              "страница результатов цепочек")
        summary = win.chain_summary.text()
        check("Топливо всего: н/д" in summary,
              "N5: топливо «н/д» (данные корабля недоступны), не ноль: %s"
              % summary)
        check("Дальность прыжка" not in summary,
              "N5: пометки дальности по кораблю нет (тихий фолбэк на настройку)")
        # EXEC-P2 (major batch 2026-12-29): «Топливо, т» — индекс 11 (не
        # последняя: в конце добавлена «Риск», индекс 12)
        fuel_col = CHAIN_COLUMNS.index("Топливо, т")
        for r in range(1, win.chain_table.rowCount()):
            cell = win.chain_table.item(r, fuel_col).text()
            leg_r = win._chains[0].legs[r - 1]
            expect = "—" if (leg_r.distance_ly is None or leg_r.hops <= 0) \
                else "н/д"
            check(cell == expect,
                  "N5: ячейка леги %d — %s (ожидалось %s)" % (r, cell, expect))
        check(win._last_chain_cfg.ship is None,
              "N5: cfg.ship = None (топливо не оценивается)")
    finally:
        sync_service.fetch_region_data = orig_fetch
        window_module.save_settings = orig_save
    win.close()


def _chain_params(anchor_station: str = "Abraham Station",
                  anchor_system: str = "Sol") -> dict:
    """Параметры диалога цепочки (как ChainDialog.chain_params + якорь)."""
    return {"n_legs": 2, "closed": True, "criterion": "cr_per_h",
            "time_budget_min": None, "pad_size": None, "age_filter": False,
            "age_h": None, "continue_with_best": False,
            "anchor_system": anchor_system, "anchor_station": anchor_station,
            "anchor_station_id": None, "cargo_max_t": 30,
            "capital_cr": 1_000_000}


def test_pending_chain_after_empty_region(bridge):
    """BD-1 (ревью night-16, регресс): регион-поиск вернул ПУСТОЙ результат
    (одиночных контрактов нет) + есть pending-цепочка — цепочки ВСЁ РАВНО
    строятся автоматически: критерии цепочки ≠ критерии одиночного поиска,
    свежий кэш для цепочек пригоден."""
    from app import sync_service
    from app.settings import default_settings
    from app.window import MainWindow
    import app.window as window_module
    from test_ui_smoke import FakeDataLayer

    settings = default_settings()
    # §1.12 (план E1-r2 §7): клик поиска ждёт традиционный путь fetch_region
    settings.economy_mode = "sync_first"
    win = MainWindow(FakeDataLayer(), settings, bridge)
    win.show()
    check(wait_until(lambda: not win._search_running), "поиск v1 завершился")
    # Кэша нет: запрос сохранён как pending (error-страница обещает автопостроение)
    params = _chain_params()
    win._last_region = None
    win._last_region_params = None
    win._start_chain_build(dict(params))
    check(win._pending_chain == params
          and win.chain_states.currentWidget() is win._chain_error_page,
          "нет кэша -> pending сохранён, error-страница")

    orig_fetch = sync_service.fetch_region_data
    orig_find = window_module.find_interstellar_offers
    sync_service.fetch_region_data = \
        lambda anchor, radius_ly, timeout_s=sync_service.REGION_TIMEOUT_S: {
            "status": "ok", "cache": synth_cache(), "detail": "",
            "duration_s": 0.0}
    # Одиночный поиск пуст (фильтры/радиус) — но кэш региона свежий.
    # now — обязательная часть сигнатуры find_interstellar_offers (WM-D/D-2:
    # _compute_region_offers пробрасывает now в движок), лямбда-дубль обязан
    # её принимать, иначе вызов падает TypeError и pending-цепочка зависает.
    window_module.find_interstellar_offers = \
        lambda cache, cfg, on_warning=None, include_intra=False, now=None: []
    try:
        win.run_region_search()
        check(wait_until(lambda: not win._region_running
                         and not win._chain_running),
              "регион-поиск (пустой) + автопостроение цепочек завершились")
        check(win._pending_chain is None,
              "BD-1: pending-цепочка обработан (не завис)")
        check(win.chain_states.currentWidget() is win._chain_results_page,
              "BD-1: цепочки построены после ПУСТОГО результата поиска")
        check(win.states.currentWidget() is win._empty_page,
              "вкладка поиска — empty-состояние (0 одиночных контрактов)")
        check(len(win._region_offers) == 0, "одиночных контрактов нет")
    finally:
        sync_service.fetch_region_data = orig_fetch
        window_module.find_interstellar_offers = orig_find
    win.close()


def test_stale_memory_cache_not_used(bridge):
    """BD-5 (ревью night-16): in-memory кэш региона старше TTL 6 ч — НЕ
    передаётся цепочкам (та же проверка, что у disk-кэша)."""
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    win = MainWindow(FakeDataLayer(), default_settings(), bridge)
    win.show()
    check(wait_until(lambda: not win._search_running), "поиск v1 завершился")
    params = _chain_params()
    # Устаревший in-memory кэш (7 ч > TTL 6 ч), disk-параметров нет
    win._last_region = {"anchor": "Sol", "radius": 30.0,
                        "cache": synth_cache(age_h=7.0)}
    win._last_region_params = None
    win._start_chain_build(dict(params))
    check(win.chain_states.currentWidget() is win._chain_error_page
          and win._pending_chain == params,
          "BD-5: устаревший in-memory кэш не используется (pending/error)")
    # Свежий in-memory кэш — цепочки строятся
    win._pending_chain = None
    win._last_region = {"anchor": "Sol", "radius": 30.0,
                        "cache": synth_cache(age_h=1.0)}
    win._start_chain_build(dict(params))
    check(wait_until(lambda: not win._chain_running),
          "свежий кэш — цепочки построены")
    check(win.chain_states.currentWidget() is win._chain_results_page,
          "BD-5: свежий in-memory кэш допущен")
    win.close()


def test_prune_region_caches():
    """Решение ГА 2026-12-27: хранятся НОВЕЙШИЕ 5 region_*.json (по mtime);
    только что записанный файл (protect) не удаляется; чужие файлы не трогаются."""
    from app import sync_service
    with tempfile.TemporaryDirectory() as td:
        orig_root = sync_service.ROOT
        sync_service.ROOT = Path(td)
        eco = Path(td) / "data" / "economy"
        eco.mkdir(parents=True)
        try:
            names = ["region_a_30.json", "region_b_30.json", "region_c_30.json",
                     "region_d_30.json", "region_e_30.json", "region_f_30.json",
                     "region_g_30.json"]
            for i, name in enumerate(names):
                p = eco / name
                p.write_text("{}", encoding="utf-8")
                os.utime(p, (1_000_000 + i, 1_000_000 + i))  # a самый старый
            other = eco / "systems.json"
            other.write_text("{}", encoding="utf-8")
            removed = sync_service.prune_region_caches()
            check(removed == 2,
                  "7 файлов, keep newest 5 -> удалено 2: %d" % removed)
            left = sorted(p.name for p in eco.glob("region_*.json"))
            check(left == ["region_c_30.json", "region_d_30.json",
                           "region_e_30.json", "region_f_30.json",
                           "region_g_30.json"],
                  "сохранены newest-5 по mtime: %s" % left)
            check(other.exists(), "файлы вне region_*.json не тронуты")
            # protect: только что записанный файл переживает устаревший mtime
            a = eco / "region_a_30.json"
            a.write_text("{}", encoding="utf-8")
            os.utime(a, (1_000_000, 1_000_000))   # аномалия часов: mtime старый
            removed2 = sync_service.prune_region_caches(protect=a)
            check(removed2 == 0 and a.exists(),
                  "GA-2: protect-файл не удалён даже при старом mtime")
            # Меньше keep-лимита — ничего не удаляется
            removed3 = sync_service.prune_region_caches(keep=10)
            check(removed3 == 0, "keep=10 > числа файлов — удаление не требуется")
        finally:
            sync_service.ROOT = orig_root


def test_sync_tab_edsm_region_row(bridge):
    """Решение ГА 2026-12-27 (вопрос 1): строка edsm_region на вкладке
    «Синхронизация» — статус/время из sync_state, человеческие детали."""
    from app import sync_service
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    last = datetime.now(timezone.utc).strftime(_ISO_FMT)
    orig_get = sync_service.get_status
    sync_service.get_status = lambda: {
        "edsm_region": {"status": "ok", "last_sync": last, "anchor": "Sol",
                        "radius_ly": 30.0, "systems_ok": 12}}
    try:
        win = MainWindow(FakeDataLayer(), default_settings(), bridge)
        row = None
        for r in range(win.sync_table.rowCount()):
            if win.sync_table.item(r, 0).text() == "Регион «от текущей точки»":
                row = r
                break
        check(row is not None,
              "строка edsm_region на вкладке «Синхронизация» присутствует")
        check(win.sync_table.item(row, 1).text() == "готово",
              "статус человеческий: %s" % win.sync_table.item(row, 1).text())
        check("<1" in win.sync_table.item(row, 2).text(),
              "время последней синхронизации: %s"
              % win.sync_table.item(row, 2).text())
        detail = win.sync_table.item(row, 3).text()
        check("Sol" in detail and "30 ly" in detail and "12 систем" in detail,
              "детали — якорь/радиус/число систем: %s" % detail)
    finally:
        sync_service.get_status = orig_get
    win.close()


def test_window_sync_region(bridge):
    """Решение ГА 2026-12-27 (вопрос 1): sync_region окна — якорь/радиус из
    UI-полей (fallback — player_system/Sol), подтверждение >REGION_CONFIRM_LY
    (та же логика Q4b, что у поиска), fetch_region_data — QThreadPool-воркер.
    Живых HTTP-запросов нет (fetch_region_data замокан)."""
    from app import sync_service
    from app.settings import default_settings
    from app.window import MainWindow
    import app.window as window_module
    from test_ui_smoke import FakeDataLayer

    calls = []
    orig_fetch = sync_service.fetch_region_data

    def fake_fetch(anchor, radius_ly,
                   timeout_s=sync_service.REGION_TIMEOUT_S):
        calls.append((anchor, radius_ly))
        return {"status": "ok", "cache": synth_cache(), "detail": "",
                "duration_s": 0.1}

    win = MainWindow(FakeDataLayer(), default_settings(), bridge)
    win.show()
    check(wait_until(lambda: not win._search_running), "поиск v1 завершился")
    orig_save = window_module.save_settings
    window_module.save_settings = lambda s, path=None: None  # BD-8 persist
    sync_service.fetch_region_data = fake_fetch
    try:
        # Якорь — из комбо, радиус — из спинбокса
        win.region_anchor_combo.setCurrentText("Alpha Centauri")
        win.region_radius_spin.setValue(25)
        check(win.sync_region() is True, "sync_region запущен")
        check(wait_until(lambda: not win._region_sync_running),
              "RegionSyncWorker завершился")
        check(calls == [("Alpha Centauri", 25.0)],
              "воркер вызван с полями UI: %s" % calls)
        # Пустой якорь -> player_system (Sol)
        calls.clear()
        win.region_anchor_combo.setCurrentText("")
        win.sync_region()
        check(wait_until(lambda: not win._region_sync_running),
              "синк с fallback-якорем завершился")
        check(calls == [("Sol", 25.0)],
              "пустой якорь -> player_system: %s" % calls)
        # r > 60 ly — подтверждение с оценкой (логика блока B)
        calls.clear()
        win.region_radius_spin.setValue(70)
        box_calls = []

        class FakeBox:
            class StandardButton:
                Yes = 1
                No = 0
            answer = 0

            @staticmethod
            def question(parent, title, text, buttons=None, default=None):
                box_calls.append(text)
                return FakeBox.answer

            @staticmethod
            def warning(*a, **k):
                box_calls.append(("warning", a))

        orig_box = window_module.QMessageBox
        orig_fresh = sync_service.region_cache_fresh
        window_module.QMessageBox = FakeBox
        sync_service.region_cache_fresh = lambda *a, **k: False
        try:
            FakeBox.answer = FakeBox.StandardButton.No
            check(win.sync_region() is False and not calls,
                  "r=70, «Нет» — синк НЕ запущен")
            check(box_calls and "систем" in box_calls[0]
                  and "мин" in box_calls[0],
                  "диалог содержит оценку (системы/минуты): %s"
                  % box_calls[0][:120])
            box_calls.clear()
            FakeBox.answer = FakeBox.StandardButton.Yes
            check(win.sync_region() is True, "r=70, «Да» — синк запущен")
            check(wait_until(lambda: not win._region_sync_running),
              "синк r=70 завершился")
            check(calls == [("Sol", 70.0)],
                  "«Да» — fetch с r=70: %s" % calls)
        finally:
            window_module.QMessageBox = orig_box
            sync_service.region_cache_fresh = orig_fresh
    finally:
        window_module.save_settings = orig_save
        sync_service.fetch_region_data = orig_fetch
    win.close()


def test_tray_region_sync_builds_pending_chain(bridge):
    """Согласованность GA-1 с D3: pending-цепочка + «Синхронизировать
    регион…» (трея) — после успешного синка цепочки строятся АВТОМАТИЧЕСКИ
    (обещание D3 не зависит от пути синка)."""
    from app import sync_service
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    win = MainWindow(FakeDataLayer(), default_settings(), bridge)
    win.show()
    check(wait_until(lambda: not win._search_running), "поиск v1 завершился")
    params = _chain_params()
    win._last_region = None
    win._last_region_params = None
    win._start_chain_build(dict(params))
    check(win._pending_chain == params, "pending-цепочка сохранена")

    orig_fetch = sync_service.fetch_region_data
    import app.window as window_module
    orig_save = window_module.save_settings
    window_module.save_settings = lambda s, path=None: None  # BD-8 persist
    sync_service.fetch_region_data = \
        lambda anchor, radius_ly, timeout_s=sync_service.REGION_TIMEOUT_S: {
            "status": "ok", "cache": synth_cache(), "detail": "",
            "duration_s": 0.0}
    try:
        check(win.sync_region() is True, "синк региона из трея запущен")
        check(wait_until(lambda: not win._region_sync_running
                         and not win._chain_running),
              "синк региона + автопостроение цепочек завершились")
        check(win._pending_chain is None, "pending-цепочка обработан")
        check(win.chain_states.currentWidget() is win._chain_results_page,
              "цепочки построены после синка из трея")
    finally:
        sync_service.fetch_region_data = orig_fetch
        window_module.save_settings = orig_save
    win.close()


def test_region_coverage_probe(bridge):
    """§6.3 (night-18): зонд покрытия перед поиском — воркер (подпроцесс
    фетчится моком), диалог ТОЛЬКО при stale/missing; кнопки
    [Синхронизировать регион] / [Всё равно искать]. Живых HTTP-запросов нет."""
    from app import sync_service
    from app.settings import default_settings
    from app.window import MainWindow
    import app.window as window_module
    from test_ui_smoke import FakeDataLayer

    settings = default_settings()
    # §1.12 (план E1-r2 §7): зонд покрытия — путь sync_first (гибрид зонд
    # пропускает, N-10); сценарий проверяет именно зонд+Q4b-модалки
    settings.economy_mode = "sync_first"
    win = MainWindow(FakeDataLayer(), settings, bridge)
    win.show()
    check(wait_until(lambda: not win._search_running), "поиск v1 завершился")

    proceeded = []
    synced = []
    win._proceed_region_search = lambda: proceeded.append("search")
    win.sync_region = lambda: (synced.append("sync"), True)[1]

    class Btn:
        pass

    class FakeCovBox:
        answer = "search"
        created = []

        class Icon:            # window.py: QMessageBox.Icon.Warning
            Warning = 4

        class ButtonRole:      # window.py: QMessageBox.ButtonRole.Accept/Reject
            AcceptRole = 1
            RejectRole = 2

        def __init__(self, parent=None):
            self._sync_btn = Btn()
            self._other_btn = Btn()
            FakeCovBox.created.append(self)
            self.text = ""

        def setIcon(self, icon):
            pass

        def setWindowTitle(self, t):
            pass

        def setText(self, t):
            self.text = t

        def addButton(self, text, role):
            return (self._sync_btn if "Синхронизировать" in text
                    else self._other_btn)

        def clickedButton(self):
            if FakeCovBox.answer == "sync":
                return self._sync_btn
            if FakeCovBox.answer == "search":
                return self._other_btn
            return None

        def exec(self):
            return 0

    def iso(h):
        return (datetime.now(timezone.utc) - timedelta(hours=h)) \
            .strftime("%Y-%m-%dT%H:%M:%SZ")

    orig_sphere = sync_service.sphere_systems
    orig_cache_any = sync_service.load_region_cache_any
    orig_box = window_module.QMessageBox
    window_module.QMessageBox = FakeCovBox   # диалог покрытия — фейк (без модального exec)
    try:
        # (а) всё свежее (Sol — ed.db, DATA_DATE ~2 ч) — диалога НЕТ,
        #     поиск запускается сразу
        sync_service.sphere_systems = \
            lambda anchor, radius_ly, **kw: [{"name": "Sol",
                                              "distance_ly": 0.0}]
        sync_service.load_region_cache_any = lambda anchor, radius_ly: None
        win._region_running = False  # тестовый proceed не сбрасывает флаг
        win.run_region_search()
        check(wait_until(lambda: proceeded == ["search"]
                         and not win._coverage_running),
              "(а) всё свежее -> поиск запущен без диалога покрытия")
        check(not FakeCovBox.created, "(а) диалог покрытия НЕ показан")

        # (б) aged (6–24 ч) без stale/missing — диалога НЕТ (ищем сразу)
        sync_service.sphere_systems = \
            lambda anchor, radius_ly, **kw: [{"name": "Hip 10559"}]
        sync_service.load_region_cache_any = \
            lambda anchor, radius_ly: {
                "meta": {"generated_at": iso(12)},
                "systems": [{"name": "Hip 10559", "fetched_at": iso(10),
                             "stations": []}]}
        proceeded.clear()
        win._region_running = False  # тестовый proceed не сбрасывает флаг
        win.run_region_search()
        check(wait_until(lambda: proceeded == ["search"]),
              "(б) aged без stale/missing -> диалога нет, поиск идёт")
        check(len(FakeCovBox.created) == 0, "(б) диалог не показан")

        # (в) есть missing -> диалог; «Всё равно искать» -> поиск
        sync_service.sphere_systems = \
            lambda anchor, radius_ly, **kw: [{"name": "New System"}]
        sync_service.load_region_cache_any = lambda anchor, radius_ly: None
        proceeded.clear()
        FakeCovBox.answer = "search"
        win._region_running = False  # тестовый proceed не сбрасывает флаг
        win.run_region_search()
        check(wait_until(lambda: len(FakeCovBox.created) == 1
                         and proceeded == ["search"]),
              "(в) missing -> диалог + «Всё равно искать» -> поиск")
        check("без данных" in FakeCovBox.created[0].text,
              "(в) текст сводки: %s" % FakeCovBox.created[0].text[:160])

        # (г) stale -> диалог; «Синхронизировать регион» -> sync_region
        sync_service.sphere_systems = \
            lambda anchor, radius_ly, **kw: [{"name": "Old System"}]
        sync_service.load_region_cache_any = \
            lambda anchor, radius_ly: {
                "meta": {"generated_at": iso(30)},
                "systems": [{"name": "Old System", "fetched_at": iso(30),
                             "stations": []}]}
        proceeded.clear()
        synced.clear()
        FakeCovBox.answer = "sync"
        win._region_running = False  # тестовый proceed не сбрасывает флаг
        win.run_region_search()
        check(wait_until(lambda: synced == ["sync"]
                         and not win._coverage_running),
              "(г) stale -> [Синхронизировать регион] -> sync_region")
        check(proceeded == [], "(г) поиск НЕ запущен после выбора синка")

        # (д) сбой зонда (sphere -> None) — поиск НЕ блокируется
        sync_service.sphere_systems = \
            lambda anchor, radius_ly, **kw: None
        proceeded.clear()
        win._region_running = False  # тестовый proceed не сбрасывает флаг
        win.run_region_search()
        check(wait_until(lambda: proceeded == ["search"]
                         and not win._coverage_running),
              "(д) сбой зонда -> поиск продолжается (не блокируется)")
        check(len(FakeCovBox.created) == 2,
              "(д) сбой зонда — без НОВОГО диалога покрытия (создано %d: "
              "(в)+(г))" % len(FakeCovBox.created))
    finally:
        sync_service.sphere_systems = orig_sphere
        sync_service.load_region_cache_any = orig_cache_any
        window_module.QMessageBox = orig_box
    win.close()


def test_region_cache_label(bridge):
    """§6.4 п. «г»: возраст кэша региона в блоке «От текущей точки» —
    per-system «кэш скачан за последние 6 ч для X из N систем» (in-memory
    кэш; UX-A4 вердикт 05 §2а — время синка названо явно) / голова файла
    (лента). Пин синхронно переведён с формулировки «X из N систем свежи»
    (ренейм метки — вердикт 05 §2а UX-A4)."""
    from app import sync_service
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    win = MainWindow(FakeDataLayer(), default_settings(), bridge)
    try:
        # кэша нет — лёгкое чтение головы (реальный data/economy может
        # содержать region_sol_30.json — текст допустим любой из веток)
        win._update_region_cache_label()
        check("Кэш региона" in win.region_cache_label.text(),
              "нет кэша: подпись о загрузке: %s"
              % win.region_cache_label.text())
        # in-memory кэш того же якоря/радиуса: per-system счётчик
        now = datetime.now(timezone.utc)
        iso = lambda h: (now - timedelta(hours=h)).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
        cache = {"meta": {"anchor": "Sol", "radius_ly": 30.0,
                          "generated_at": iso(7)},
                 "systems": [{"name": "Sol", "fetched_at": iso(1),
                              "stations": []},
                             {"name": "Beta", "fetched_at": iso(30),
                              "stations": []},
                             {"name": "Gamma", "stations": []}]}
        win._last_region = {"anchor": "Sol", "radius": 30.0, "cache": cache}
        win._update_region_cache_label()
        check("кэш скачан за последние 6 ч для 1 из 3 систем"
              in win.region_cache_label.text(),
              "per-system возраст (UX-A4: время синка названо): %s"
              % win.region_cache_label.text())
        # кэш ДРУГОГО якоря — не показывается как текущий
        win._last_region = {"anchor": "Sirius", "radius": 30.0,
                            "cache": cache}
        win._update_region_cache_label()
        check("Sirius" not in win.region_cache_label.text(),
              "чужой якорь: подпись не о нём: %s"
              % win.region_cache_label.text())
    finally:
        win.close()


def test_ux_a4_coverage_plate_wording(bridge):
    """UX-A4 (вердикт 05 §2а): плашка покрытия называет популяцию
    знаменателя — «системы ПРОДАЖИ охвата» (а не «все системы»), числа и
    хвост «; N … старее» сохранены (пины WM6 «1 из N систем» живут)."""
    from app.settings import default_settings
    from app.window import MainWindow, _RegionRow
    from test_ui_smoke import FakeDataLayer

    class _O:
        pass

    def row(sell_sys: str, age_h: float):
        o = _O()
        o.commodity_name = "Gold"
        o.symbol = "gold"
        o.category = "Metals"
        o.contraband = "ok"
        o.buy_system_name = "BuySys"
        o.buy_station_name = "Gentle Platform"
        o.sell_system_name = sell_sys
        o.sell_station_name = "Barreiros Depot"
        o.margin_pct = 30.0
        o.volume_t = 2
        o.profit_cr = 1000
        o.hops = 1
        o.distance_ly = 2.6
        o.time_min = 5.0
        o.cr_per_h = 12000.0
        o.data_age_h = age_h
        o.age_flag = "fresh" if age_h < 6.0 else "stale"
        return _RegionRow(o, 100, 200)

    win = MainWindow(FakeDataLayer(), default_settings(), bridge)
    try:
        win._populate_region_results([row("S1", 1.0), row("S2", 10.0)])
        text = win.region_coverage_label.text()
        check("1 из 2 систем продажи охвата" in text,
              "UX-A4: популяция «системы продажи охвата»: %r" % text)
        check("со свежими ценами (<6 ч)" in text,
              "UX-A4: порог 6 ч назван: %r" % text)
        check("; 1 система старее" in text,
              "UX-A4: хвост «старее» сохранён: %r" % text)
    finally:
        win.close()


def test_ux_a3_error_plate_human_text(bridge):
    """UX-A3 (вердикт 05 §2а): видимый текст ошибки НЕ содержит сырых строк
    источника («fetch_region_data», «rc=N»); формат — «Не удалось получить
    данные региона: <причина словами>» + «Что можно сделать»."""
    import re
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    raw_variants = (
        "fetch_region_data: таймаут 10800 с",
        "подпроцесс завершился с rc=-1",
        "имитация ошибки источника (rc=1)",
        "fetch_region_data: ошибка запуска подпроцесса: [WinError 2]",
    )
    rc_pat = re.compile(r"\brc\s*=\s*-?\d")
    win = MainWindow(FakeDataLayer(), default_settings(), bridge)
    try:
        for raw in raw_variants:
            result = {
                "status": "error", "offers": [], "error": raw,
                "stale_hint": 0, "warnings": [], "cache": None,
                "anchor": "Sol", "radius_ly": 30.0, "only_anchor": False,
                "area_mode": "anchor", "area_jumps": 3,
                "intra_fallback": False, "intra_hidden": 0,
                "buy_point": None, "fast_local": False, "age_hidden": None,
            }
            win._region_running = False
            win._quick_running = False
            win.region_search_btn.setEnabled(True)
            win._on_region_search_finished(result)
            text = win._error_label.text()
            check("fetch_region_data" not in text,
                  "UX-A3: сырое имя функции не на плашке (%r): %s"
                  % (raw, text[:160]))
            check(rc_pat.search(text) is None,
                  "UX-A3: сырой rc-паттерн не на плашке (%r): %s"
                  % (raw, text[:160]))
            check("Не удалось получить данные региона" in text,
                  "UX-A3: формат «Не удалось получить данные региона»: %s"
                  % text[:160])
            check("Что можно сделать" in text,
                  "UX-A3: совет «что делать» есть: %s" % text[:200])
    finally:
        win.close()


def test_area_coords_missing_warning():
    """Вердикт 05 §2(б) кол.1 п.4 (волна WM-UX-A): система БЕЗ coords входит
    в охват radius/jumps по distance_ly, но межзвёздные пары с ней молча
    отсеивались. Явный warning «нет координат в кэше региона» делает это
    видимым. Warning говорит о КООРДИНАТАХ СИСТЕМЫ — тема отделена от
    станционного предупреждения о палах (посадка станции). В охвате
    «system» межзвёздных пар нет вовсе — warning не выдаётся."""
    from datetime import datetime, timedelta, timezone
    from app.trade_engine import TradeConfig, find_area_offers

    now = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)
    fresh = (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def st(sid, name, coms):
        return {"id": sid, "name": name, "type": "Orbis Starport",
                "landing_pads": {"large": True, "medium": True,
                                 "small": True},
                "commodities": coms, "data_date": fresh,
                "market_update_time": fresh}

    def com(buy, sell):
        return {"symbol": "gold", "name": "Gold", "category": "Metals",
                "buy_price": buy, "sell_price": sell,
                "supply": 100 if buy else 0,
                "demand": 100 if sell else 0}

    cfg = TradeConfig(ship_name="Hauler", cargo_max_t=10, pad_size="S",
                      capital_cr=100_000, jump_range_ly=15.0,
                      max_price_age_h=None, strict_stock=True,
                      strict_demand=False, horizon_radius_ly=50.0)

    def build(beta_coords=None, with_gamma=False):
        beta = {"name": "Beta", "id64": 200, "distance_ly": 20.0,
                "stations": [st(22, "BetaSell", [com(0, 1500)])]}
        if beta_coords is not None:
            beta["coords"] = dict(beta_coords)
        systems = [{"name": "Alpha", "id64": 100,
                    "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                    "distance_ly": 0.0,
                    "stations": [st(11, "AlphaBuy", [com(1000, 0)])]}]
        if with_gamma:
            systems.append({"name": "Gamma", "id64": 300,
                            "distance_ly": 25.0,
                            "stations": [st(32, "GammaSell",
                                            [com(0, 1600)])]})
        systems.append(beta)
        return {"meta": {"anchor": "Alpha", "radius_ly": 50.0,
                         "source": "cache", "generated_at": fresh},
                "anchor": {"name": "Alpha",
                           "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                           "distance_ly": 0.0},
                "systems": systems}

    # 1) radius: система без coords в охвате — warning виден, пары всё ещё
    #    отсеиваются (warning аддитивен, поведение выдачи не изменилось).
    warns: list[str] = []
    offers = find_area_offers(build(), cfg, area_mode="radius", now=now,
                              on_warning=warns.append)
    coords_warns = [w for w in warns if "нет координат в кэше региона" in w]
    check(len(coords_warns) == 1,
          "coords: radius — ровно один warning о coords: %r" % warns)
    w = coords_warns[0] if coords_warns else ""
    check("Система «Beta»" in w,
          "coords: имя системы в warning: %r" % w)
    check("с ней не считались" in w,
          "coords: ед. число «ней»: %r" % w)
    check("синхронизируйте" in w,
          "coords: совет «синхронизируйте регион»: %r" % w)
    check(not any(o.buy_system_name == "Alpha"
                  and o.sell_system_name == "Beta" for o in offers),
          "coords: пара без coords по-прежнему не выдаётся: %r"
          % [(o.buy_system_name, o.sell_system_name) for o in offers])

    # 2) jumps: тот же warning (охват по прыжкам — через distance_ly).
    warns2: list[str] = []
    find_area_offers(build(), cfg, area_mode="jumps", area_jumps=2,
                     now=now, on_warning=warns2.append)
    check(any("нет координат в кэше региона" in w for w in warns2),
          "coords: jumps — warning есть: %r" % warns2)

    # 3) system: межзвёздных пар нет — warning НЕ нужен.
    warns3: list[str] = []
    find_area_offers(build(), cfg, area_mode="system", now=now,
                     on_warning=warns3.append)
    check(not any("нет координат" in w for w in warns3),
          "coords: system — warning не выдаётся: %r" % warns3)

    # 4) координаты есть — warning нет, пара Alpha→Beta выдаётся (кейс
    #    неvacuous: без coords та же пара молча пропадала).
    warns4: list[str] = []
    offers4 = find_area_offers(build(beta_coords={"x": 20.0, "y": 0.0,
                                                  "z": 0.0}),
                               cfg, area_mode="radius", now=now,
                               on_warning=warns4.append)
    check(not any("нет координат" in w for w in warns4),
          "coords: с coords warning не выдаётся: %r" % warns4)
    check(any(o.buy_system_name == "Alpha" and o.sell_system_name == "Beta"
              for o in offers4),
          "coords: пара Alpha→Beta с coords выдаётся: %r"
          % [(o.buy_system_name, o.sell_system_name) for o in offers4])

    # 5) две системы без coords — «(и ещё 1)» + мн. число «ними».
    warns5: list[str] = []
    find_area_offers(build(with_gamma=True), cfg, area_mode="radius",
                     now=now, on_warning=warns5.append)
    coords5 = [w for w in warns5
               if "нет координат в кэше региона" in w]
    check(len(coords5) == 1 and "(и ещё 1)" in coords5[0]
          and "с ними не считались" in coords5[0],
          "coords: две системы — сводка «(и ещё 1)» + «ними»: %r" % warns5)


def test_ux_c1_ttl_expansion(bridge):
    """WM-UX-C1 P2-3 (находка UX-1 F2): аббревиатура «TTL» без расшифровки —
    экранная метка «свежий (TTL 6 ч)» и тема 4 «Помощи»; добавлена
    человеческая расшифровка («обновлялся менее 6 ч назад» / «срок жизни»).
    Красный до: оба текста содержали «TTL»."""
    from app import sync_service
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    win = MainWindow(FakeDataLayer(), default_settings(), bridge)
    try:
        # Метка: ветка головы файла (in-memory кэша нет) + свежий.
        orig_head = sync_service.region_cache_head
        orig_fresh = sync_service.region_cache_fresh
        try:
            sync_service.region_cache_head = lambda *a, **k: {
                "generated_at": "2026-12-30T08:00:00Z"}
            sync_service.region_cache_fresh = lambda *a, **k: True
            win._last_region = None
            win._update_region_cache_label()
            text = win.region_cache_label.text()
            check("TTL" not in text,
                  "WM-UX-C1 P2-3: метка — без аббревиатуры «TTL»: %r" % text)
            check("свежий (обновлялся менее 6 ч назад)" in text,
                  "WM-UX-C1 P2-3: расшифровка в метке: %r" % text)
        finally:
            sync_service.region_cache_head = orig_head
            sync_service.region_cache_fresh = orig_fresh
        # Тема 4 «Помощи».
        body4 = win._help_topics[3][1]
        check("TTL" not in body4,
              "WM-UX-C1 P2-3: тема 4 — без «TTL»: %r" % body4[:120])
        check("срок жизни" in body4,
              "WM-UX-C1 P2-3: расшифровка «срок жизни» в теме 4: %r"
              % body4[:120])
    finally:
        win.close()


def test_settings_station_combo_region_cache(bridge):
    """Настройки → станция игрока: система вне ed.db (только Sol там), но есть
    в кэше региона — дропдаун заполняется станциями кэша, выбор сохраняется."""
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    sync_service = _ss_region_mod
    orig = sync_service.stations_from_region_caches
    calls = []

    def fake_lookup(name):
        calls.append(name)
        if (name or "").strip().lower() == "hip 97950":
            return [{"id": 501, "name": "Stellar Dock"},
                    {"id": 502, "name": "Orbital Hub"}]
        return []

    sync_service.stations_from_region_caches = fake_lookup
    win = MainWindow(FakeDataLayer(), default_settings(), bridge)
    try:
        win.set_system_edit.setText("HIP 97950")
        win._refresh_station_combo(502)
        items = [win.set_station_combo.itemText(i)
                 for i in range(win.set_station_combo.count())]
        check(items == ["не задана", "Stellar Dock", "Orbital Hub"],
              "комбо станций заполнено из кэша региона: %s" % items)
        check(win.set_station_combo.currentData() == 502,
              "select_id выбирает нужную станцию кэша")
        check("кэша региона" in win.set_station_hint.text()
              and "не синхронизирована" not in win.set_station_hint.text(),
              "подсказка про кэш региона без ошибки: %s"
              % win.set_station_hint.text())

        win.set_system_edit.setText("No Such System XYZ")
        win._refresh_station_combo(None)
        check(win.set_station_combo.count() == 0
              and "не синхронизирована" in win.set_station_hint.text(),
              "отсутствующая везде система — честное сообщение")
        check(calls[-1] == "No Such System XYZ", "lookup вызван с текстом поля")
    finally:
        sync_service.stations_from_region_caches = orig
        win.close()


def test_region_sync_tray_balloons(bridge):
    """Трей-синк не молчит: cache_hit (0 с без сети) -> баллун «уже
    синхронизирован», повторный клик во время синка -> баллун «уже идёт»."""
    from datetime import datetime, timezone
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    win = MainWindow(FakeDataLayer(), default_settings(), bridge)
    msgs = []
    win.region_tray_message.connect(lambda t, m: msgs.append((t, m)))
    try:
        gen = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        win._region_sync_running = True
        assert not win.sync_region(), "повторный синк во время работы -> False"
        check(len(msgs) == 1 and "уже идёт" in msgs[0][1],
              "баллун при повторном клике во время синка: %s" % msgs)
        win._region_sync_running = False

        msgs.clear()
        win._on_region_sync_finished({
            "status": "cache_hit", "duration_s": 0.0,
            "cache": {"meta": {"generated_at": gen}, "systems": []},
            "anchor": "Sol", "radius_ly": 1.0})
        check(len(msgs) == 1
              and "Регион уже синхронизирован" in msgs[0][0]
              and "срок жизни кэша 6 ч" in msgs[0][1],
              "баллун на cache_hit объясняет отсутствие сети: %s" % msgs)
    finally:
        win._region_sync_running = False
        win.close()


def test_region_use_player_system_anchor(bridge):
    """«Система игрока» из настроек без ручного ввода: доступна в списке якоря
    (хотя её нет в ed.db) и подставляется кнопкой «Система игрока»."""
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    import app.window as window_module
    orig_save = window_module.save_settings
    window_module.save_settings = lambda s_, path=None: None
    s = default_settings()
    s.player_system = "HIP 97950"
    win = MainWindow(FakeDataLayer(), s, bridge)
    try:
        items = [win.region_anchor_combo.itemText(i)
                 for i in range(win.region_anchor_combo.count())]
        check("HIP 97950" in items,
              "player_system присутствует в списке якоря даже без ed.db: %s" % items)
        check(win.region_anchor_combo.currentText() == "HIP 97950",
              "якорь по умолчанию = player_system из настроек")
        win.region_anchor_combo.setCurrentText("Sol")
        check(win.region_anchor_combo.currentText() == "Sol", "якорь сменился")
        win.region_use_player_btn.click()
        check(win.region_anchor_combo.currentText() == "HIP 97950",
              "клик «Система игрока» подставляет player_system без ввода")
        win._coverage_debounce.stop()

        # Сохранение новой «Системы игрока» в настройках обновляет и якорь
        win.set_system_edit.setText("Dromi")
        win.set_station_combo.clear()
        win._save_settings()
        win._coverage_debounce.stop()
        check(win._settings.player_system == "Dromi"
              and win.region_anchor_combo.currentText() == "Dromi",
              "после сохранения настроек якорь следует за новым player_system")
        win._coverage_debounce.stop()
    finally:
        window_module.save_settings = orig_save
        win._coverage_debounce.stop()
        win.close()


def test_sync_tab_region_sync_button(bridge):
    """Вкладка «Синхронизация»: блок «Регион «от текущей точки»» — выбор якоря
    из списка и кнопка «Синхронизировать регион» идут через общий sync_region,
    синхронизируя главный блок, с блокировкой кнопки на время работы."""
    from app.settings import default_settings
    from app.window import MainWindow
    import app.window as window_module
    from test_ui_smoke import FakeDataLayer

    s = default_settings()
    s.player_system = "HIP 97950"
    sync_service = _ss_region_mod
    orig_save = window_module.save_settings
    orig_fetch = sync_service.fetch_region_data
    window_module.save_settings = lambda s_, path=None: None
    calls = []

    def fake_fetch(anchor, radius_ly, timeout_s=sync_service.REGION_TIMEOUT_S):
        calls.append((anchor, radius_ly))
        return {"status": "ok", "cache": synth_cache(), "detail": "",
                "duration_s": 0.2}

    sync_service.fetch_region_data = fake_fetch
    win = MainWindow(FakeDataLayer(), s, bridge)
    try:
        items = [win.sync_region_anchor_combo.itemText(i)
                 for i in range(win.sync_region_anchor_combo.count())]
        check("HIP 97950" in items and "Sol" in items,
              "на вкладке синхронизации список якорей общий: %s" % items)
        check(win.sync_region_anchor_combo.currentText() == "HIP 97950"
              and win.sync_region_radius_spin.value() == win.region_radius_spin.value(),
              "поля блока синхронизации инициализированы из общего блока")
        win.sync_region_anchor_combo.setCurrentText("Sol")
        win.sync_region_radius_spin.setValue(12)
        win.sync_region_tab_btn.click()
        check(win.region_anchor_combo.currentText() == "Sol"
              and win.region_radius_spin.value() == 12,
              "якорь и радиус перенесены в общий блок")
        check(not win.sync_region_tab_btn.isEnabled(),
              "кнопка отключена на время синка региона")
        check(wait_until(lambda: not win._region_sync_running
                         and win.sync_region_tab_btn.isEnabled()),
              "синк завершён и кнопка снова активна")
        check(calls == [("Sol", 12.0)], "fetch_region вызван с выбранными параметрами: %s" % calls)
    finally:
        sync_service.fetch_region_data = orig_fetch
        window_module.save_settings = orig_save
        win.close()


def test_only_anchor_sync_mode(bridge):
    """Галочка «Только система якоря» гасит спинбокс радиуса и запускает
    sync_region с only_anchor=True (не путая с общим радиус-кэшем)."""
    from app.settings import default_settings
    from app.window import MainWindow
    import app.window as window_module
    from test_ui_smoke import FakeDataLayer

    sync_service = _ss_region_mod
    orig_save = window_module.save_settings
    orig_fetch = sync_service.fetch_region_data
    window_module.save_settings = lambda s_, path=None: None
    calls = []

    def fake_fetch(anchor, radius_ly, timeout_s=sync_service.REGION_TIMEOUT_S,
                   only_anchor=False):
        calls.append((anchor, radius_ly, only_anchor))
        return {"status": "ok", "cache": synth_cache(), "detail": "",
                "duration_s": 0.1}

    sync_service.fetch_region_data = fake_fetch
    win = MainWindow(FakeDataLayer(), default_settings(), bridge)
    try:
        check(not win.region_only_anchor_chk.isChecked()
              and win.region_radius_spin.isEnabled(),
              "по умолчанию режим only_anchor выключен, радиус активен")
        win.region_only_anchor_chk.setChecked(True)
        check(not win.region_radius_spin.isEnabled(),
              "галочка отключает спинбокс радиуса")
        win.region_anchor_combo.setCurrentText("HIP 97950")
        check(win.sync_region() is True, "only_anchor sync запущен")
        check(wait_until(lambda: not win._region_sync_running),
              "only_anchor синк завершился")
        check(calls and calls[-1][0] == "HIP 97950" and calls[-1][2] is True,
              "fetch_region_data получил only_anchor=True: %s" % calls)
        win.region_only_anchor_chk.setChecked(False)
        check(win.region_radius_spin.isEnabled(), "снятие галочки вернуло радиус")
        win._show_region_empty({"anchor": "HIP 97950", "radius_ly": 5.0,
                                "only_anchor": True})
        txt = win._empty_label.text()
        check("Внутрисистемных контрактов" in txt
              and "попробуйте другой радиус" not in txt,
              "пустой экран для only_anchor без совета менять радиус: %s" % txt)
    finally:
        sync_service.fetch_region_data = orig_fetch
        window_module.save_settings = orig_save
        win.close()


def test_db_rebuild_after_region_sync(bridge):
    """После синка региона ed.db пересобирается фоном: _schedule_db_rebuild
    вызывает rebuild_db(data_layer=...) с release/reopen-протоколом и мягко
    дополняет списки систем без сброса выбранного якоря."""
    from types import SimpleNamespace
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    from app.data_layer import SystemInfo

    sync_service = _ss_region_mod

    class RebuildableFakeData(FakeDataLayer):
        def __init__(self):
            super().__init__()
            self.released = 0

        def release(self):
            self.released += 1

        def reopen(self):
            pass

        def get_systems(self):
            return super().get_systems() + [
                SystemInfo(999, "NewMergedSys", 1.0, 2.0, 3.0, None, "d",
                           "region_cache", "2026-12-27")]

    orig_rebuild = sync_service.rebuild_db
    rebuild_calls = []

    def fake_rebuild(timeout_s=300, data_layer=None):
        rebuild_calls.append(data_layer)
        return SimpleNamespace(status="ok", detail="")

    sync_service.rebuild_db = fake_rebuild
    data = RebuildableFakeData()
    win = MainWindow(data, default_settings(), bridge)
    try:
        # Коалесцирование: пока идёт пересборка — новый запрос помечает pending
        win._db_rebuild_running = True
        check(win._schedule_db_rebuild("busy") is False
              and win._db_rebuild_pending is True,
              "параллельный вызов не запускает второй build_db, а ставит pending")
        win._db_rebuild_running = False
        win._db_rebuild_pending = False

        win.region_anchor_combo.setCurrentText("Sol")
        check(win._schedule_db_rebuild("test") is True, "пересборка запущена")
        check(wait_until(lambda: not win._db_rebuild_running),
              "пересборка завершилась")
        check(rebuild_calls and rebuild_calls[0] is data,
              "rebuild_db получил DataLayer приложения для CR-1")
        items = [win.region_anchor_combo.itemText(i)
                 for i in range(win.region_anchor_combo.count())]
        check("NewMergedSys" in items
              and win.region_anchor_combo.currentText() == "Sol",
              "новые системы добавлены в список, текущий выбор сохранён: %s" % items)
    finally:
        sync_service.rebuild_db = orig_rebuild
        win.close()


def test_force_refresh_button(bridge):
    """Кнопка «Обновить принудительно»: в режиме «Только система якоря» шлёт
    force=True (полная перезагрузка одной системы), для радиуса — refresh=True
    (инкремент без общего TTL cache_hit)."""
    from app.settings import default_settings
    from app.window import MainWindow
    import app.window as window_module
    from test_ui_smoke import FakeDataLayer

    sync_service = _ss_region_mod
    orig_save = window_module.save_settings
    orig_fetch = sync_service.fetch_region_data
    window_module.save_settings = lambda s_, path=None: None
    calls = []

    def fake_fetch(anchor, radius_ly, timeout_s=sync_service.REGION_TIMEOUT_S,
                   **kw):
        calls.append((anchor, kw))
        return {"status": "ok", "cache": synth_cache(), "detail": "",
                "duration_s": 0.05}

    sync_service.fetch_region_data = fake_fetch
    win = MainWindow(FakeDataLayer(), default_settings(), bridge)
    try:
        win.sync_region_anchor_combo.setCurrentText("HIP 97950")
        win.sync_region_only_anchor_chk.setChecked(True)
        win.sync_region_refresh_btn.click()
        check(wait_until(lambda: not win._region_sync_running and calls),
              "принудительный синк only_anchor завершён")
        check(calls[-1] == ("HIP 97950", {"only_anchor": True, "force": True}),
              "only_anchor + принудительно -> force=True: %s" % (calls[-1],))

        win.sync_region_anchor_combo.setCurrentText("Sol")
        win.sync_region_only_anchor_chk.setChecked(False)
        win.sync_region_radius_spin.setValue(12)
        win.sync_region_refresh_btn.click()
        check(wait_until(lambda: not win._region_sync_running
                         and len(calls) >= 2),
              "принудительный синк радиуса завершён")
        check(calls[-1][0] == "Sol" and calls[-1][1].get("refresh") is True
              and "force" not in calls[-1][1],
              "регион + принудительно -> refresh=True (инкремент): %s"
              % (calls[-1],))
    finally:
        sync_service.fetch_region_data = orig_fetch
        window_module.save_settings = orig_save
        win.close()


def test_journal_position_apply(bridge):
    """Кнопка «Из игры» и авто-слежение: позиция из журнала ставит систему игрока,
    якорь и станцию (по имени в списке станций); модальный зонд не всплывает."""
    from app import journal_tracker as jt
    from app.settings import default_settings
    from app.window import MainWindow
    import app.window as window_module
    from test_ui_smoke import FakeDataLayer

    s = default_settings()
    orig_save = window_module.save_settings
    orig_read = jt.read_current_location
    window_module.save_settings = lambda s_, path=None: None
    loc = {"system": "Sol", "station": None, "docked": False,
           "event": "FSDJump", "timestamp": "2026-12-27T08:30:00Z",
           "journal_file": "test.log"}
    jt.read_current_location = lambda journal_dir=None: dict(loc)

    win = MainWindow(FakeDataLayer(), s, bridge)
    try:
        win.region_from_journal_btn.click()
        check(win._settings.player_system == "Sol"
              and win.region_anchor_combo.currentText() == "Sol",
              "кнопка «Из игры» поставила систему из журнала в якорь")
        check("Sol" in win.game_pos_label.text(),
              "индикатор позиции игры обновлён: %s" % win.game_pos_label.text())

        # смена позиции в журнале -> авто-таймер (_poll_journal_location)
        # (галочка по умолчанию включена — снимаем и включаем для проверки toggled)
        win.journal_auto_chk.setChecked(False)
        loc.update({"system": "HIP 97950", "station": None, "docked": False})
        win.journal_auto_chk.setChecked(True)
        check(win._journal_timer.isActive(),
              "галочка авто-слежения запускает таймер")
        check(win.region_anchor_combo.currentText() == "HIP 97950",
              "авто-слежение обновило якорь при смене системы в игре")
        loc.update({"station": "Station That Is Not In Db"})
        win._poll_journal_location()
        # станции нет в кэше/БД — дропдаун пуст, но система корректна и ошибка честная
        check(win._settings.player_system == "HIP 97950",
              "система остаётся из журнала даже если станция не синхронизирована")
        win.journal_auto_chk.setChecked(False)
        check(not win._journal_timer.isActive(),
              "снятие галочки останавливает таймер журнала")
    finally:
        jt.read_current_location = orig_read
        window_module.save_settings = orig_save
        win.close()


def test_ship_from_settings_and_no_label_overlap(bridge):
    """Регресс: корабль из настроек выбирался findData(строка) против itemData
    ShipInfo (всегда idx=-1 -> корабль по умолчанию); _load_filters дублировал
    пункты; сохранение с вкладки Настройки не пересчитывало поиск; метки
    game_pos_label и region_cache_label стояли в одной ячейке сетки."""
    from PySide6.QtWidgets import QApplication
    from app.settings import default_settings
    from app.window import MainWindow
    import app.window as window_module
    from test_ui_smoke import FakeDataLayer

    s = default_settings()
    s.ship_name = "Type-6 Transporter"
    s.capital_cr = 555_000_000
    orig_save = window_module.save_settings
    window_module.save_settings = lambda s_, path=None: None
    win = MainWindow(FakeDataLayer(), s, bridge)
    try:
        check(win.ship_combo.currentText() == "Type-6 Transporter"
              and win.ship_combo.currentData().cargo_max_t == 34,
              "корабль на вкладке поиска взят из настроек: %s"
              % win.ship_combo.currentText())
        check(win.capital_edit.text() == "555000000",
              "капитал на вкладке поиска взят из настроек: %s" % win.capital_edit.text())

        n_ships = win.ship_combo.count()
        n_sys = win.system_combo.count()
        win._load_filters()
        check(win.ship_combo.count() == n_ships and win.system_combo.count() == n_sys,
              "повторный _load_filters не дублирует списки кораблей и систем")

        win.tabs.setCurrentWidget(win.settings_tab)
        win.set_ship_combo.setCurrentText("Adder")
        win.set_capital_edit.setText("123456789")
        win._save_settings()
        check(wait_until(lambda: not win._search_running), "фоновый поиск после сохранения завершён")
        check(win.ship_combo.currentText() == "Adder"
              and win.capital_edit.text() == "123456789",
              "после сохранения в настройках поисковые поля корабля и капитала обновились: "
              "%s / %s" % (win.ship_combo.currentText(), win.capital_edit.text()))

        win.show()
        parent = win.game_pos_label.parentWidget()
        parent.layout().activate()
        QApplication.processEvents()
        g_cache = win.region_cache_label.geometry()
        g_game = win.game_pos_label.geometry()
        check(not g_cache.intersects(g_game) and g_game.y() >= g_cache.y(),
              "метки кэша региона и позиции игры идут друг под другом без наложения: "
              "%s vs %s" % (g_cache, g_game))
    finally:
        window_module.save_settings = orig_save
        win.close()


def test_intra_fallback_when_only_anchor_system_in_cache(bridge):
    """В кэше только система якоря, а галочка only_anchor снята — поиск v2
    показывает внутрисистемные сделки (intra_fallback) и плашку на странице
    результатов вместо пустого экрана (случай после «Рынок из игры»)."""
    from app.settings import default_settings
    from app.window import MainWindow, RegionWorker
    from test_ui_smoke import FakeDataLayer
    from app.trade_engine import TradeConfig

    c1 = synth_cache()
    c1["systems"] = c1["systems"][:1]  # оставляем только систему Sol (якорь кэша)
    # в одной системе для intra-сделки нужны ДВЕ разные станции (купить на одной,
    # продать на другой): добавляем вторую станцию скупающую Platinum 40000
    st2 = {"id": 99, "name": "Second Port", "type": "Orbis", "landing_pads": _pads(),
           "market_update_time": c1["meta"]["generated_at"],
           "data_date": c1["meta"]["generated_at"],
           "commodities": [_com("platinum", "Platinum", sell=40000, demand=100)]}
    c1["systems"][0]["stations"].append(st2)
    orig_fetch = _ss_region_mod.fetch_region_data
    _ss_region_mod.fetch_region_data = \
        lambda anchor, radius_ly, timeout_s=0, **kw: {
            "status": "cache_hit", "cache": c1, "duration_s": 0.0, "detail": ""}
    got = []
    cfg = TradeConfig(ship_name="Adder", cargo_max_t=30, pad_size="S",
                      capital_cr=10**7, max_price_age_h=None)
    worker = RegionWorker("Sol", 5.0, cfg, only_anchor=False)
    worker.finished.connect(lambda d: got.append(d))
    try:
        worker.run()
        check(bool(got) and got[0]["intra_fallback"] is True
              and len(got[0]["offers"]) > 0,
              "RegionWorker: кэш из 1 системы -> фолбэк с intra-сделками")
        win = MainWindow(FakeDataLayer(), default_settings(), bridge)
        try:
            win._region_running = True
            win._on_region_search_finished(got[0])
            check(win.states.currentWidget() is win._region_results_page
                  and win.region_note_label.isVisibleTo(win)
                  and "внутрисистемные сделки" in win.region_note_label.text(),
                  "UI: открыта страница результатов с плашкой внутрисистемного фолбэка")
        finally:
            win.close()
    finally:
        _ss_region_mod.fetch_region_data = orig_fetch


def test_econ_from_current_position_button(bridge):
    """Кнопка «Экономика от текущей точки» на вкладке «Синхронизация»: якорь
    берётся из журнала игры (не Sol и не старый якорь), запускается региональный
    синк с авто-обновлением полей; без журнала — fallback на якорь/настройки."""
    from app import journal_tracker as jt
    from app.settings import default_settings
    from app.window import MainWindow
    import app.window as window_module
    from test_ui_smoke import FakeDataLayer

    s = default_settings()
    s.player_system = "BackupSys"
    orig_save = window_module.save_settings
    orig_fetch = _ss_region_mod.fetch_region_data
    orig_read = jt.read_current_location
    window_module.save_settings = lambda s_, path=None: None
    calls = []

    def fake_fetch(anchor, radius_ly, timeout_s=_ss_region_mod.REGION_TIMEOUT_S,
                   **kw):
        calls.append((anchor, radius_ly, kw))
        return {"status": "ok", "cache": synth_cache(), "detail": "",
                "duration_s": 0.05}

    _ss_region_mod.fetch_region_data = fake_fetch
    jt.read_current_location = lambda journal_dir=None: {
        "system": "JournalCurrent", "station": "Port X", "timestamp": "x"}
    win = MainWindow(FakeDataLayer(), s, bridge)
    try:
        win.sync_region_anchor_combo.setCurrentText("OldAnchor")
        win.sync_region_radius_spin.setValue(12)
        win.sync_region_only_anchor_chk.setChecked(False)
        win.econ_from_pos_btn.click()
        check(wait_until(lambda: not win._region_sync_running and calls),
              "синк от текущей точки завершился")
        check(calls[0][0] == "JournalCurrent"
              and win.region_anchor_combo.currentText() == "JournalCurrent",
              "якорь взят из журнала игры, общие поля обновлены: %s" % (calls[0],))
        check("region_anchor_combo" not in "" and "only_anchor" not in calls[0][2]
              and "force" not in calls[0][2] and "refresh" not in calls[0][2],
              "региональный синк идёт обычным путём (TTL/склад), без force: %s"
              % (calls[0][2],))

        # без журнала — используется система из настроек, когда поле якоря пусто
        calls.clear()
        jt.read_current_location = lambda journal_dir=None: None
        win._settings.player_system = "BackupSys"   # авто-поллинг при старте обновил player_system по журналу
        win.sync_region_anchor_combo.setCurrentText("")
        win.sync_region_from_current_position()
        check(wait_until(lambda: not win._region_sync_running
                         and bool(calls)), "fallback без журнала завершился")
        check(calls[0][0] == "BackupSys", "fallback якорь = player_system: %s" % (calls[0],))
    finally:
        _ss_region_mod.fetch_region_data = orig_fetch
        jt.read_current_location = orig_read
        window_module.save_settings = orig_save
        win.close()


def test_age_banner_levels_do_not_crash(bridge):
    """Регресс KeyError 'marker'/'warning' в _update_age_banner: баннер обязан
    корректно строиться и для возраста базы 7 ч (уровень marker) и 25 ч (warning)."""
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    win = MainWindow(FakeDataLayer(), default_settings(), bridge)
    orig_age = _ss_region_mod.economy_age_hours
    try:
        for age_h, expect_warn_bar in ((None, False), (5.0, False), (7.0, False),
                                       (25.0, True), (48.0, True)):
            _ss_region_mod.economy_age_hours = lambda _v=age_h: _v
            win._update_age_banner()
            check((not win._econ_warn_bar.isHidden()) == expect_warn_bar
                  and ("color:" in win._age_banner.styleSheet() if age_h and age_h >= 6
                       else True),
                  "баннер строится без KeyError при возрасте %s ч" % age_h)
    finally:
        _ss_region_mod.economy_age_hours = orig_age
        win.close()


# ------------------------------------------------------------------ запуск


def main():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])

    test_region_cache_helpers()
    test_fetch_region_data_mocked()
    test_settings_region_field()
    test_prune_region_caches()

    from app.main import SyncBridge
    bridge = SyncBridge(app)
    test_ui_region_block(bridge)
    test_chain_dialog()
    test_chain_worker()
    test_chains_tab(bridge)
    # N5 (волна C 2026-12-29): топливо лега + фолбэк без данных корабля
    test_chains_fuel_fallback_no_ship_data(bridge)
    # Правки после ревью night-16 (BD-1/BD-3/BD-5/BD-6 + решения ГА)
    test_pending_chain_after_empty_region(bridge)
    test_stale_memory_cache_not_used(bridge)
    test_sync_tab_edsm_region_row(bridge)
    test_window_sync_region(bridge)
    test_tray_region_sync_builds_pending_chain(bridge)
    # Свежесть экономики (спека interstellar §6, night-18)
    test_region_coverage_probe(bridge)
    test_region_cache_label(bridge)
    # Волна WM-UX-A (вердикт 05 §2а): UX-A4 wording + UX-A3 error plate
    test_ux_a4_coverage_plate_wording(bridge)
    test_ux_a3_error_plate_human_text(bridge)
    # Волна WM-UX-A (вердикт 05 §2(б) кол.1 п.4): coords-warning охвата
    test_area_coords_missing_warning()
    # Волна WM-UX-C1 (находка UX-1 F2): расшифровка «TTL» на месте
    test_ux_c1_ttl_expansion(bridge)
    test_settings_station_combo_region_cache(bridge)
    test_region_sync_tray_balloons(bridge)
    test_region_use_player_system_anchor(bridge)
    test_sync_tab_region_sync_button(bridge)
    test_only_anchor_sync_mode(bridge)
    test_db_rebuild_after_region_sync(bridge)
    test_force_refresh_button(bridge)
    test_journal_position_apply(bridge)
    test_ship_from_settings_and_no_label_overlap(bridge)
    test_intra_fallback_when_only_anchor_system_in_cache(bridge)
    test_econ_from_current_position_button(bridge)
    test_age_banner_levels_do_not_crash(bridge)

    # offline-first: в UI/мост-файлах нет сетевых импортов (сеть — только
    # в подпроцессах tools/sync)
    for name in ("window.py", "sync_service.py"):
        src = (ROOT / "app" / name).read_text(encoding="utf-8")
        for banned in ("import urllib", "import requests", "import socket",
                       "import http.client"):
            check(banned not in src,
                  "%s: нет «%s» (offline-first)" % (name, banned))

    print("OK test_ui_region_chains: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())