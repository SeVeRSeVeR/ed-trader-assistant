"""UI-тесты трекера активного маршрута (волна UI-2, EXEC-04-F).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_tracker_ui.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и изолированные
ED_TRADER_USER_DATA/ED_JOURNAL_DIR до импорта PySide6/app).

Покрытие (вердикт 03 §4.4-4.8 критерии 17-19 + инварианты задачи):
  1. панель «Активный маршрут» скрыта в покое (isHidden True); без явного
     действия пользователя трекер ничего не меняет (тики — no-op, список
     офферов не меняется);
  2. пункт контекстного меню «Взять маршрут в работу» в ОБЕИХ таблицах
     (region_table и results_table) — строка берётся ТОЖЕ САМИМ механизмом
     (index.row() + тот же список _region_offers/_offers); тултип пункта —
     дословный; скрытая фильтром строка — пункт не предлагается;
  3. взятие маршрута: панель видима («шаг 1/2», станции, план), состояние
     сохранено в settings.active_route, log.info;
  4. «Заменить активный маршрут…» — QMessageBox.question мокается: «No» →
     замена НЕ начинается; «Yes» → замена + log.info одной строкой;
  5. сброс: кнопка «Сбросить маршрут» → панель скрыта, active_route None;
  6. тик существующего _journal_timer: НОВЫЕ байты журнала засчитываются
     (частичная покупка), dirty → flush состояния; новый таймер НЕ
     заводится; битые строки не роняют окно;
  7. восстановление при старте: журнал подтверждает → «маршрут
     восстановлен»; журнал старше/состояние битое → честная строка +
     кнопка сброса (авто-очистка молча запрещена);
  8. v1-строка: системы резолвятся по id64; нет имени системы — честный
     отказ (модалка мокается, трекер не создан).

Сеть не используется; реальные журналы/настройки игрока не трогаются.
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ROOT_TMP = tempfile.mkdtemp(prefix="ed_tracker_ui_")
os.environ.setdefault("ED_TRADER_USER_DATA",
                      str(Path(_ROOT_TMP) / "userdata"))
os.environ.setdefault("ED_JOURNAL_DIR",
                      str(Path(_ROOT_TMP) / "journal_empty"))
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _fresh_journal_dir():
    d = Path(tempfile.mkdtemp(prefix="journal_", dir=_ROOT_TMP))
    os.environ["ED_JOURNAL_DIR"] = str(d)
    return d


def _now_iso(dt=None):
    dt = dt or datetime.now(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _fake_offer(symbol="Lepidolite", buy=("Hausdorff Holdings", "HIP 97950"),
                sell=("X Station", "Alpha Centauri")):
    """Duck-typed оффер: take_from_offer читает поля по имени."""
    return SimpleNamespace(
        symbol=symbol, commodity_name="Лепидолит",
        buy_station_name=buy[0], buy_system_name=buy[1], buy_station_id=111,
        sell_station_name=sell[0], sell_system_name=sell[1],
        sell_station_id=222)


def _make_window():
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    return MainWindow(FakeDataLayer(), default_settings(), None)


def _take(win, row=0, kind="region"):
    win.search_cargo_spin.setValue(12)
    win._tracker_take_from_row(kind, row)


class _Ctx:
    """Контекст теста: окно + рекордеры save_settings/log.info/модалок."""

    def __enter__(self):
        import app.window as wm
        self.wm = wm
        self.saved = []
        self.logs = []
        self._p_save = mock.patch.object(
            wm, "save_settings", lambda s, path=None: self.saved.append(s))
        self._p_info = mock.patch.object(
            wm.log, "info",
            lambda msg, *a, **k: self.logs.append(msg % a if a else msg))
        self._p_warn_box = mock.patch.object(
            wm.QMessageBox, "warning",
            lambda *a, **k: None)
        self._p_info_box = mock.patch.object(
            wm.QMessageBox, "information", lambda *a, **k: None)
        for p in (self._p_save, self._p_info, self._p_warn_box,
                  self._p_info_box):
            p.start()
        self.win = _make_window()
        return self

    def __exit__(self, *exc):
        self.win.close()
        for p in (self._p_info_box, self._p_warn_box, self._p_info,
                  self._p_save):
            p.stop()
        return False


def test_idle_panel_hidden_and_tick_noop():
    """Пункт 1: в покое панель скрыта; тик без маршрута — no-op."""
    _fresh_journal_dir()
    with _Ctx() as c:
        win = c.win
        check(win.route_panel.isHidden(),
              "панель трекера скрыта в покое (isHidden True)")
        check(win._tracker_menu_title() == "Взять маршрут в работу",
              "заголовок пункта меню в покое")
        offers = [SimpleNamespace(offer=_fake_offer())]
        win._region_offers = offers
        n_timers = len(win.findChildren(
            __import__("PySide6.QtCore", fromlist=["QTimer"]).QTimer))
        win._route_tracker_tick()
        win._poll_journal_location()
        check(win._region_offers == offers and len(offers) == 1,
              "без явного действия список офферов не меняется")
        check(win.route_panel.isHidden(),
              "тик без маршрута панель НЕ показывает")
        check(len(win.findChildren(
            __import__("PySide6.QtCore", fromlist=["QTimer"]).QTimer))
            == n_timers,
              "новый таймер не заводится (трекер переиспользует "
              "_journal_timer)")
        check(win._journal_timer.interval() == 15_000,
              "интервал существующего _journal_timer сохранён (15 с)")


def test_menu_item_both_tables():
    """Пункт 2: пункт «Взять маршрут в работу» в обеих таблицах; тултип
    дословный; скрытая строка — пункт не предлагается.

    Механика моков — по образцу проекта (FakeBox в test_ui_region_chains):
    подмена МОДУЛЬНОГО имени wm.QMenu фейк-классом (атрибутный патч
    shiboken-метода QMenu.exec instance-разрешение обходит) + instance-
    патч indexAt (строка меню = ТОТ ЖЕ механизм index.row())."""
    from PySide6.QtCore import QPoint
    from app.window import TRACKER_MENU_TIP

    _fresh_journal_dir()
    captured = {}
    chosen_text = {"value": "Взять маршрут в работу"}

    class FakeMenu:
        def __init__(self, parent=None):
            self._actions = []

        def addAction(self, text):
            act = SimpleNamespace(text=text, toolTip="")
            act.setToolTip = (lambda t, _a=act: setattr(_a, "toolTip", t))
            self._actions.append(act)
            return act

        def exec(self, pos):
            captured["actions"] = [a.text for a in self._actions]
            captured["tooltips"] = [a.toolTip for a in self._actions]
            return next((a for a in self._actions
                         if a.text == chosen_text["value"]), None)

    class FakeIdx:
        def __init__(self, row):
            self._r = row

        def isValid(self):
            return True

        def row(self):
            return self._r

    import app.window as wm

    with _Ctx() as c:
        win = c.win
        win.region_table.indexAt = lambda pos: FakeIdx(0)
        win.results_table.indexAt = lambda pos: FakeIdx(0)
        win._region_offers = [SimpleNamespace(offer=_fake_offer())]
        win._offers = [_fake_offer(sell=("Y Station", "Beta Centauri"))]
        win.region_table.setRowCount(1)
        win.results_table.setRowCount(1)
        with mock.patch.object(wm, "QMenu", FakeMenu):
            # (а) v2: пункт есть, тултип дословный
            win._on_region_results_context_menu(QPoint(5, 5))
            check("Взять маршрут в работу" in captured["actions"],
                  "region_table: пункт «Взять маршрут в работу» предложен: "
                  "%s" % captured["actions"])
            idx = captured["actions"].index("Взять маршрут в работу")
            check(captured["tooltips"][idx] == TRACKER_MENU_TIP,
                  "region_table: тултип пункта дословный (§4.4)")
            # (а.1) пункт реально сработал — трекер взят из строки v2
            check(win._route_tracker is not None
                  and win._route_tracker.to_dict()["buy_station"]
                  == "Hausdorff Holdings",
                  "пункт меню v2 взял маршрут строки _region_offers[0]")
            # (б) v1: тот же пункт; при активном маршруте — «Заменить…»
            win._on_results_context_menu(QPoint(5, 5))
            check("Заменить активный маршрут…" in captured["actions"],
                  "results_table: при активном маршруте пункт — "
                  "«Заменить активный маршрут…»")
            check(win._route_tracker is not None
                  and win._route_tracker.to_dict()["buy_station"]
                  == "Hausdorff Holdings",
                  "пункт (б) с несовпавшим заголовком ничего не выполнил "
                  "(маршрут (а) цел)")
            # сброс — чтобы (в)/(г) шли от «пусти»
            win._route_tracker = None
            win._settings.active_route = None
            # (в) скрытая фильтром строка — пункт НЕ предлагается
            win.region_table.setRowHidden(0, True)
            win._on_region_results_context_menu(QPoint(5, 5))
            check("Взять маршрут в работу" not in captured["actions"]
                  and "Заменить активный маршрут…" not in captured["actions"],
                  "скрытая строка: пункт трекера не предлагается: %s"
                  % captured["actions"])
            win.region_table.setRowHidden(0, False)
            # (г) при активном маршруте заголовок — «Заменить активный…»
            _take(win, 0, "region")
            win._on_region_results_context_menu(QPoint(5, 5))
            check("Заменить активный маршрут…" in captured["actions"],
                  "активный маршрут: пункт «Заменить активный маршрут…»")
            check("Взять маршрут в работу" not in captured["actions"],
                  "активный маршрут: старый заголовок НЕ предлагается")


def test_take_from_region_row():
    """Пункт 3: взятие из строки region_table — панель, состояние, лог."""
    _fresh_journal_dir()
    with _Ctx() as c:
        win = c.win
        win._region_offers = [SimpleNamespace(offer=_fake_offer())]
        _take(win, 0, "region")
        check(win._route_tracker is not None, "трекер создан")
        state = win._route_tracker.to_dict()
        check(state["symbol"] == "Lepidolite" and state["planned_t"] == 12
              and state["step"] == 1 and state["status"] == "active",
              "состояние: символ/план/шаг/статус: %s" % state)
        check(not win.route_panel.isHidden(),
              "панель видна после взятия")
        txt = win.route_status_label.text()
        check("шаг 1/2" in txt and "12 т" in txt
              and "Hausdorff Holdings" in txt and "HIP 97950" in txt
              and "X Station" in txt,
              "панель: «шаг 1/2», план, станции: %s" % txt)
        check("Куплено: 0 т" in txt, "панель: честное «Куплено: 0 т»")
        check(win._settings.active_route is not None
              and win._settings.active_route["symbol"] == "Lepidolite",
              "состояние сохранено в settings.active_route")
        check(c.saved, "save_settings вызван (персист при взятии)")
        check(any("взят в работу" in m for m in c.logs),
              "log.info о взятии: %s" % c.logs)
        # таймер трекера активен (существующий _journal_timer)
        check(win._journal_timer.isActive(),
              "_journal_timer активен для тиков трекера")


def test_take_from_v1_row():
    """Пункт 8: v1-строка — системы по id64; нет имени — честный отказ."""
    _fresh_journal_dir()
    with _Ctx() as c:
        win = c.win
        v1 = SimpleNamespace(
            symbol="Platinum", commodity_name="Platinum",
            buy_station_name="Alpha Hub", sell_station_name="Beta Port",
            buy_system_id64=100, sell_system_id64=100,
            buy_station_id=1, sell_station_id=2)
        win._offers = [v1]
        _take(win, 0, "v1")
        check(win._route_tracker is not None, "v1: трекер создан")
        st = win._route_tracker.to_dict()
        check(st["buy_system"] == "Sol" and st["sell_system"] == "Sol",
              "v1: системы резолвлены по id64 (FakeDataLayer: 100=Sol)")
        # неизвестный id64 — честный отказ, выдумка системы запрещена
        win._route_tracker = None
        win._settings.active_route = None
        v1_bad = SimpleNamespace(
            symbol="Gold", buy_station_name="A", sell_station_name="B",
            buy_system_id64=999, sell_system_id64=999,
            buy_station_id=3, sell_station_id=4)
        win._offers = [v1_bad]
        _take(win, 0, "v1")
        check(win._route_tracker is None,
              "v1: неизвестная система — трекер НЕ создан (честный отказ)")


def test_replace_confirmation():
    """Пункт 4: замена — «No» НЕ начинает замену; «Yes» — заменяет + лог."""
    from PySide6.QtWidgets import QMessageBox

    _fresh_journal_dir()
    with _Ctx() as c:
        win = c.win
        offer_a = _fake_offer()
        offer_b = _fake_offer(sell=("Z Depot", "Wallis Enterprise"))
        win._region_offers = [SimpleNamespace(offer=offer_a),
                              SimpleNamespace(offer=offer_b)]
        _take(win, 0, "region")
        old_ts = win._route_tracker.to_dict()["started_ts"]
        # (а) «No» — замена НЕ начинается
        with mock.patch.object(
                QMessageBox, "question",
                return_value=QMessageBox.StandardButton.No):
            _take(win, 1, "region")
        check(win._route_tracker.to_dict()["started_ts"] == old_ts
              and win._route_tracker.to_dict()["sell_station"]
              == "X Station",
              "«No» в подтверждении — маршрут НЕ заменён")
        # (б) «Yes» — замена + log.info одной строкой
        c.logs.clear()
        with mock.patch.object(
                QMessageBox, "question",
                return_value=QMessageBox.StandardButton.Yes):
            _take(win, 1, "region")
        st = win._route_tracker.to_dict()
        check(st["sell_station"] == "Z Depot"
              and st["sell_system"] == "Wallis Enterprise",
              "«Yes» — маршрут заменён выбранным: %s" % st)
        repl = [m for m in c.logs if "заменён" in m]
        check(len(repl) == 1,
              "замена записана в лог ОДНОЙ строкой log.info: %s" % c.logs)
        check(win._settings.active_route["sell_station"] == "Z Depot",
              "замена сохранена в settings.active_route")


def test_reset_button():
    """Пункт 5: явный сброс — панель скрыта, active_route None."""
    _fresh_journal_dir()
    with _Ctx() as c:
        win = c.win
        win._region_offers = [SimpleNamespace(offer=_fake_offer())]
        _take(win, 0, "region")
        check(not win.route_panel.isHidden(), "панель видна до сброса")
        win.route_reset_btn.click()
        check(win._route_tracker is None, "трекер сброшен")
        check(win.route_panel.isHidden(), "панель скрыта после сброса")
        check(win._settings.active_route is None,
              "settings.active_route — None после сброса")
        check(c.saved, "сброс сохранён (save_settings вызван)")
        check(win._tracker_menu_title() == "Взять маршрут в работу",
              "после сброса заголовок пункта — прежний")


def test_journal_tick_counts_partial_buy():
    """Пункт 6: тик — только НОВЫЕ байты; частичная покупка; dirty-flush."""
    jdir = _fresh_journal_dir()
    with _Ctx() as c:
        win = c.win
        win._region_offers = [SimpleNamespace(offer=_fake_offer())]
        _take(win, 0, "region")
        started = win._route_tracker.to_dict()["started_ts"]
        # журнал:Docked на станции покупки + MarketBuy 4 т — ПОСЛЕ старта
        future = (datetime.now(timezone.utc) + timedelta(seconds=30))
        ts1 = _now_iso(future)
        ts2 = _now_iso(future + timedelta(seconds=5))
        jfile = jdir / ("Journal.%s.01.log"
                        % future.strftime("%Y-%m-%dT%H%M%S"))
        events = [
            {"timestamp": ts1, "event": "Docked",
             "StarSystem": "HIP 97950",
             "StationName": "Hausdorff Holdings", "MarketID": 111},
            {"timestamp": ts2, "event": "MarketBuy", "MarketID": 111,
             "Type": "Lepidolite", "Count": 4, "BuyPrice": 320,
             "TotalCost": 1280},
        ]
        jfile.write_text(
            "\n".join(json.dumps(e, ensure_ascii=False) for e in events)
            + "\n", encoding="utf-8")
        c.saved.clear()
        win._route_tracker_tick()
        txt = win.route_status_label.text()
        check("Куплено 4 из 12 т" in txt and "1 280 CR" in txt,
              "частичная покупка показана честно: %s" % txt)
        st = win._route_tracker.to_dict()
        check(st["bought_t"] == 4 and st["spent_cr"] == 1280,
              "прогресс в состоянии: bought_t=%s spent_cr=%s"
              % (st["bought_t"], st["spent_cr"]))
        check(win._settings.active_route["bought_t"] == 4,
              "dirty → flush в settings.active_route на тике")
        check(c.saved, "flush вызвал save_settings (не чаще раза на тик)")
        # повторный тик без новизны — без дублей учёта и без flush
        c.saved.clear()
        win._route_tracker_tick()
        st2 = win._route_tracker.to_dict()
        check(st2["bought_t"] == 4 and not c.saved,
              "повторный тик: двойного учёта нет, flush без dirty — нет")
        # битые строки не роняют окно и трекер
        with open(jfile, "a", encoding="utf-8") as fh:
            fh.write('{"timestamp": "%s", "event": "MarketBuy", "Co\n' % ts2)
            fh.write("{битый json}\n")
            fh.write(json.dumps(
                {"timestamp": _now_iso(future + timedelta(seconds=10)),
                 "event": "Scan"}) + "\n")
        win._route_tracker_tick()
        check(win._route_tracker.to_dict()["bought_t"] == 4,
              "битые/посторонние строки пропущены, трекер жив")


def test_journal_timer_reused_when_tracking_off():
    """Пункт 6 (доп.): выключенная галочка авто-слежения позиции НЕ мешает
    тикам трекера; новый таймер не заводится; позиция при этом НЕ
    авто-подставляется (галочка выключена — честное поведение)."""
    jdir = _fresh_journal_dir()
    with _Ctx() as c:
        win = c.win
        n_timers = len(win.findChildren(
            __import__("PySide6.QtCore", fromlist=["QTimer"]).QTimer))
        win.journal_auto_chk.setChecked(False)
        check(not win._journal_timer.isActive(),
              "снятие галочки останавливает таймер (без активного маршрута)")
        win._region_offers = [SimpleNamespace(offer=_fake_offer())]
        _take(win, 0, "region")
        check(win._journal_timer.isActive(),
              "взятие маршрута запускает ТОТ ЖЕ таймер (новый не плодит)")
        check(len(win.findChildren(
            __import__("PySide6.QtCore", fromlist=["QTimer"]).QTimer))
            == n_timers, "число QTimer не изменилось")
        # тик с журналом: трекер ведётся, позиция НЕ авто-подставляется
        future = datetime.now(timezone.utc) + timedelta(seconds=30)
        jfile = jdir / ("Journal.%s.01.log"
                        % future.strftime("%Y-%m-%dT%H%M%S"))
        jfile.write_text(json.dumps(
            {"timestamp": _now_iso(future), "event": "FSDJump",
             "StarSystem": "HIP 97950"}) + "\n", encoding="utf-8")
        win._poll_journal_location()
        check(win._route_tracker is not None
              and win._route_tracker.last_event is not None
              and win._route_tracker.last_event["event"] == "FSDJump",
              "трекер получает тики при выключенной галочке позиции")
        check(win._settings.player_system != "HIP 97950",
              "позиция НЕ авто-подставлена (галочка выключена)")
        # снятие галочки при активном маршруте НЕ останавливает таймер
        win.journal_auto_chk.setChecked(True)   # таймер запущен (галочка вкл)
        win.journal_auto_chk.setChecked(False)  # галочка снята — маршрут активен
        check(win._journal_timer.isActive(),
              "при активном маршруте таймер продолжает тикать "
              "(галочка позиции выключена)")


def test_restore_fresh_journal():
    """Пункт 7: журнал подтверждает маршрут — восстановление."""
    jdir = _fresh_journal_dir()
    today = datetime.now(timezone.utc)
    (jdir / ("Journal.%s.01.log" % today.strftime("%Y-%m-%dT%H%M%S"))
     ).write_text(json.dumps(
         {"timestamp": _now_iso(today), "event": "Location",
          "StarSystem": "Sol", "Docked": True}) + "\n", encoding="utf-8")
    from app.settings import default_settings

    state = {
        "version": 1, "started_ts": _now_iso(today),
        "symbol": "Lepidolite", "commodity_name": "Лепидолит",
        "buy_station": "Hausdorff Holdings", "buy_system": "HIP 97950",
        "sell_station": "X Station", "sell_system": "Alpha Centauri",
        "planned_t": 12, "step": 1, "status": "active",
        "bought_t": 0, "spent_cr": 0, "sold_t": 0, "revenue_cr": 0,
    }
    s = default_settings()
    s.active_route = dict(state)
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    win = MainWindow(FakeDataLayer(), s, None)
    try:
        check(win._route_tracker is not None,
              "маршрут восстановлен при свежем журнале")
        check(not win.route_panel.isHidden(), "панель видна после "
              "восстановления")
        txt = win.route_status_label.text()
        check("маршрут восстановлен" in txt.lower()
              or "восстановлен" in txt,
              "честная строка восстановления: %s" % txt)
        check("шаг 1/2" in txt, "панель показывает шаг после "
              "восстановления")
    finally:
        win.close()


def test_restore_stale_journal_and_broken_state():
    """Пункт 7: журнал старше / состояние битое — честная строка + кнопка
    сброса; авто-очистка settings молча ЗАПРЕЩЕНА."""
    jdir = _fresh_journal_dir()
    yesterday = datetime.now(timezone.utc) - timedelta(days=1)
    (jdir / ("Journal.%s.01.log"
             % yesterday.strftime("%Y-%m-%dT%H%M%S"))).write_text(
        json.dumps({"timestamp": _now_iso(yesterday), "event": "Location",
                    "StarSystem": "Sol", "Docked": True}) + "\n",
        encoding="utf-8")
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    today = datetime.now(timezone.utc)
    state = {
        "version": 1, "started_ts": _now_iso(today),
        "symbol": "Lepidolite", "buy_station": "A", "buy_system": "X",
        "sell_station": "B", "sell_system": "Y",
        "planned_t": 12, "step": 1, "status": "active",
    }
    s = default_settings()
    s.active_route = dict(state)
    win = MainWindow(FakeDataLayer(), s, None)
    try:
        check(win._route_tracker is None,
              "журнал старше старта — трекер НЕ создан")
        check(not win.route_panel.isHidden(),
              "панель показана с честной строкой (кнопка сброса)")
        txt = win.route_status_label.text()
        check("не подтверждён журналом" in txt
              and "начать заново" in txt,
              "честная строка: %s" % txt)
        check(s.active_route == state,
              "settings.active_route НЕ очищен молча (авто-очистка "
              "запрещена)")
        # явный сброс убирает строку
        win.route_reset_btn.click()
        check(win.route_panel.isHidden() and s.active_route is None,
              "явный сброс: панель скрыта, active_route None")
    finally:
        win.close()

    # битая структура состояния — та же честная ветка
    _fresh_journal_dir()
    s2 = default_settings()
    s2.active_route = {"bogus": True}
    win2 = MainWindow(FakeDataLayer(), s2, None)
    try:
        check(win2._route_tracker is None,
              "битое состояние — трекер не создан")
        check(not win2.route_panel.isHidden()
              and "начать заново" in win2.route_status_label.text(),
              "битое состояние — честная строка + кнопка сброса")
    finally:
        win2.close()


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    for t in tests:
        t()
        print("OK: %s" % t.__name__)
    print("RESULT: PASS — %d проверок в %d тестах" % (CHECKS, len(tests)))
    return 0


if __name__ == "__main__":
    sys.exit(main())