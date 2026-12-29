"""Тесты «следующей цели» (batch 2026-12-29-major, EXEC-P4): чистая
функция app/route_tracker.next_goal + строка «Дальше: …» оверлея +
гарантии G1–G8 из UX-отчёта _expert_reports/major-ux-2.md. Оконные
гарантии (G1/G2b/G5/G3-рантайм/билдер) живут в test_overlay_integration.py
там же, где паттерн _Ctx.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_overlay_next_goal.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и изолированные
ED_TRADER_USER_DATA/ED_JOURNAL_DIR до импорта PySide6/app — конвенция
test_overlay_window.py:26-44).

Покрытие:
  A. next_goal — контракт и честная деградация (None/нет статуса/позиция
     неизвестна); фазы и остаток тонн (ФАКТ журнала, формула _step2_plan);
     статус позиции («на станции»/«в системе»/None — сегмент опущен);
     нормализация пары (станция, система); stale; детерминизм;
  B. переключение цели событиями журнала через RouteTracker.feed_journal
     (синтетические строки Journal — файлы журнала НЕ нужны): полный цикл
     Docked->MarketBuy->отъезд (частичный шаг 1)->FSDJump->Docked->
     MarketSell (done); негативные случаи (отъезд без покупок ->
     unmatched, чужой товар, продажа вне целевой станции, события до
     started_ts — история);
  C. G4: журнал только на чтение — байты файла идентичны до/после цикла
     poll(); пустой каталог — файл журнала НЕ создаётся; статика: исходный
     текст next_goal без open/socket/urllib/subprocess/QTimer;
  D. G2a/G3 статика: P4-код не зовёт show_overlay(/_ensure_overlay(;
     счётчик QTimer( в overlay_window.py не вырос, в route_tracker.py — 0;
  E. рендер оверлея: формат строки по фазам («осталось N т», статус
     позиции, хвост «, N ly»), done — строка СКРЫТА, unmatched — честная
     строка + фикс B1, гейт overlay_show_route (ГЧ 1), эллипс + тултип +
     «≈N прыжков [ОЦЕНКА]», bold, место СРАЗУ после B1, B2 НЕ скрыт,
     time-строк в цели нет (anti-flicker, предл. 9).

Сеть не используется; реальные журналы/настройки игрока не трогаются.
"""
import inspect
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ROOT_TMP = tempfile.mkdtemp(prefix="ed_goal_p4_")
os.environ.setdefault("ED_TRADER_USER_DATA",
                      str(Path(_ROOT_TMP) / "userdata"))
os.environ.setdefault("ED_JOURNAL_DIR",
                      str(Path(_ROOT_TMP) / "journal_empty"))
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtWidgets import QApplication  # noqa: E402

from app import route_tracker as rt  # noqa: E402
from app.overlay_window import (  # noqa: E402
    GOAL_UNMATCHED_B1, GOAL_UNMATCHED_LINE, OverlaySnapshot, OverlayWindow)
from app.route_tracker import (  # noqa: E402
    GOAL_PHASES, RouteTracker, next_goal)
from app.settings import default_settings  # noqa: E402

QAPP = QApplication.instance() or QApplication([])

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _app_pump(n=3):
    for _ in range(n):
        QAPP.processEvents()


# ---------------------------------------------------------------- фикстуры
def _ev(ts, event, **kw):
    """Синтетическая строка журнала (образец test_route_tracker._ev)."""
    d = {"timestamp": ts, "event": event}
    d.update(kw)
    return json.dumps(d, ensure_ascii=False)


def _goal_state(**over):
    """Валидное состояние маршрута (образец test_route_tracker._state):
    покупка lepidolite 12 т на Hausdorff Holdings (HIP 97950) -> продажа
    на Chamberlain's Rest (Alpha Centauri); старт 2026-12-29T12:00:00Z."""
    s = {
        "version": 1, "started_ts": "2026-12-29T12:00:00Z",
        "symbol": "lepidolite", "commodity_name": "Лепидолит",
        "buy_station": "Hausdorff Holdings", "buy_system": "HIP 97950",
        "buy_market_id": 111,
        "sell_station": "Chamberlain's Rest", "sell_system": "Alpha Centauri",
        "sell_market_id": 222,
        "planned_t": 12, "step": 1, "status": "active",
        "bought_t": 0, "spent_cr": 0, "sold_t": 0, "revenue_cr": 0,
    }
    s.update(over)
    return s


def _ov_settings(**over):
    """AppSettings с полями оверлея (образец test_overlay_window._settings)."""
    s = default_settings()
    data = dict(overlay_enabled=False, overlay_click_through=False,
                overlay_show_route=True, overlay_show_status=True,
                overlay_show_cargo=False, overlay_show_age=False,
                overlay_x=None, overlay_y=None, overlay_font_scale_pct=100,
                overlay_transparency_pct=0)
    data.update(over)
    for k, v in data.items():
        setattr(s, k, v)
    return s


_BASE_SNAP = dict(
    built_at=datetime.now(timezone.utc),
    route_active=True, route_step=1, route_status="active",
    route_lines=("Панель: строка.",), commodity_name="Лепидолит",
    buy_station="Hausdorff Holdings", buy_system="HIP 97950",
    sell_station="Chamberlain's Rest", sell_system="Alpha Centauri",
    planned_t=12.0,
    plan_profit_cr=None, plan_margin_pct=None, plan_time_min=None,
    econ_source=None, econ_data_date=None,
    bought_t=5.0, spent_cr=5000, sold_t=0.0, revenue_cr=0,
    cargo_capacity_t=None, cargo_used_t=None,
    balance_cr=None, fuel_main_t=None, fuel_reserve_t=None,
    status_ts=None, position_system=None, position_station=None,
    last_event=None, last_event_ts=None)


def _snap(**over):
    """Снимок с goal-полями по умолчанию (новые поля addition-only —
    дефолты None/False: строка цели скрыта, старые снимки совместимы)."""
    d = dict(_BASE_SNAP)
    d.update(over)
    return OverlaySnapshot(**d)


def _mk_overlay(**settings_over):
    ov = OverlayWindow()
    ov.apply_settings(_ov_settings(**settings_over))
    ov.show_overlay()
    _app_pump(3)
    return ov


# =========================================================================
# A. Контракт next_goal: деградация, фазы, статус позиции, stale
# =========================================================================

def test_next_goal_contract_and_degradation():
    check(next_goal(None, None) is None, "state=None — цели нет")
    check(next_goal({}, None) is None, "статус отсутствует — цели нет")
    check(next_goal("не dict", None) is None, "не-dict — цели нет")
    check(next_goal(_goal_state(status="битый"), None) is None,
          "статус вне VALID_STATUSES — цели нет")
    g = next_goal(_goal_state(status="done"), None)
    check(g["phase"] == "done" and g["action"] is None
          and g["remaining_t"] is None and g["station"] is None,
          "done: терминальная цель без действия/остатка")
    g = next_goal(_goal_state(status="unmatched"), None)
    check(g["phase"] == "unmatched" and g["commodity"] == "Лепидолит"
          and g["remaining_t"] is None,
          "unmatched: честная фаза, товар есть, остатка нет")
    for st in (_goal_state(), _goal_state(step=2, bought_t=5.0),
               _goal_state(status="done"), _goal_state(status="unmatched")):
        g = next_goal(st, {"system": "HIP 97950", "docked": True,
                           "station": "Hausdorff Holdings"})
        check(g["phase"] in GOAL_PHASES,
              "phase %r входит в GOAL_PHASES" % g["phase"])
    # Позиция неизвестна — статус-сегмент опущен, «вы рядом» не утверждаем.
    g = next_goal(_goal_state(), None)
    check(g["position_status"] is None and g["at_target"] is False
          and g["in_same_system"] is False,
          "position=None: сегмент опущен (честная деградация)")
    # Остаток тонн — формула _step2_plan (шаг 2: min(план, куплено) - продано).
    g = next_goal(_goal_state(step=2, bought_t=5.0, sold_t=2.0), None)
    check(g["remaining_t"] == 3.0, "шаг 2: min(12,5)-2 = 3 т, got %r"
          % g["remaining_t"])
    g = next_goal(_goal_state(step=2, bought_t=20.0, sold_t=0.0), None)
    check(g["remaining_t"] == 12.0, "шаг 2 при перегрузе: min(12,20) = 12 т")
    # Детерминизм: два прогона с теми же входами — равные результаты.
    check(next_goal(_goal_state(), None) == next_goal(_goal_state(), None),
          "детерминизм (state-only)")
    pos = {"system": "HIP 97950", "station": "Hausdorff Holdings",
           "docked": True}
    check(next_goal(_goal_state(), pos) == next_goal(_goal_state(), pos),
          "детерминизм (state+position)")


def test_goal_position_normalization_and_stale():
    s = _goal_state()
    # Нормализация: регистр/пробелы — тот же ключ, что у _is_buy_station.
    g = next_goal(s, {"system": " hip 97950 ", "station": "HAUSDORFF HOLDINGS",
                      "docked": True})
    check(g["at_target"] is True and g["phase"] == "buy_docked"
          and g["position_status"] == "на станции",
          "нормализованная пара (станция, система) — at_target")
    # Одноимённая станция в ДРУГОЙ системе не путается (шаг 2).
    s2 = _goal_state(step=2, bought_t=5.0)
    g = next_goal(s2, {"system": "HIP 97950", "station": "Chamberlain's Rest",
                       "docked": True})
    check(g["at_target"] is False and g["in_same_system"] is False
          and g["position_status"] is None,
          "станция цели в другой системе — at_target=False")
    # «в системе»: система цели, но не на станции.
    g = next_goal(s2, {"system": "Alpha Centauri", "station": None,
                       "docked": False})
    check(g["position_status"] == "в системе" and g["at_target"] is False,
          "в системе цели, вне станции — «в системе»")
    # stale — возраст timestamp позиции >= STALE_MINUTES.
    now = datetime(2026, 12, 29, 13, 0, 0, tzinfo=timezone.utc)
    old = next_goal(s, {"system": "HIP 97950", "docked": False,
                        "timestamp": "2026-12-29T12:30:00Z"}, now=now)
    check(old["stale"] is True, "30 мин >= STALE_MINUTES -> stale=True")
    fresh = next_goal(s, {"system": "HIP 97950", "docked": False,
                          "timestamp": "2026-12-29T12:50:00Z"}, now=now)
    check(fresh["stale"] is False, "10 мин < STALE_MINUTES -> stale=False")
    no_ts = next_goal(s, {"system": "HIP 97950", "docked": False})
    check(no_ts["stale"] is False, "timestamp нет — stale=False (не выдумываем)")


# =========================================================================
# B. Переключение цели событиями журнала (синтетические строки)
# =========================================================================

def test_goal_cycle_via_journal():
    tr = RouteTracker(_goal_state())
    # 1. Стыковка на станции покупки — цель: купить, на станции.
    tr.feed_journal([_ev("2026-12-29T12:05:00Z", "Docked",
                         StarSystem="HIP 97950",
                         StationName="Hausdorff Holdings", MarketID=111)])
    g = next_goal(tr.state, tr.position)
    check(g["phase"] == "buy_docked" and g["action"] == "купить"
          and g["remaining_t"] == 12.0, "Docked: buy_docked, остаток 12 т")
    check(g["at_target"] is True and g["position_status"] == "на станции",
          "Docked: at_target, «на станции»")
    # 2. Частичная покупка 5 т — остаток 7 т, фаза та же.
    tr.feed_journal([_ev("2026-12-29T12:10:00Z", "MarketBuy", MarketID=111,
                         Type="lepidolite", Type_Localised="Лепидолит",
                         Count=5, BuyPrice=1000, TotalCost=5000)])
    g = next_goal(tr.state, tr.position)
    check(g["phase"] == "buy_docked" and g["remaining_t"] == 7.0,
          "MarketBuy 5/12: остаток 7 т, got %r" % g["remaining_t"])
    # 3. Отъезд без выкупа плана — шаг 1 зафиксирован частичным; ЦЕЛЬ
    #    ПЕРЕКЛЮЧАЕТСЯ на продажу (план шага 2 = min(12, 5) = 5 т).
    tr.feed_journal([_ev("2026-12-29T12:15:00Z", "Undocked")])
    check(tr.state["step"] == 2, "отъезд: шаг 1 частичный -> step 2")
    g = next_goal(tr.state, tr.position)
    check(g["phase"] == "sell_travel" and g["action"] == "продать"
          and g["remaining_t"] == 5.0,
          "отъезд: sell_travel, остаток 5 т (min(12,5))")
    check(g["position_status"] is None,
          "HIP 97950 != Alpha Centauri — сегмент опущен")
    # 4. Перелёт в систему продажи — «в системе».
    tr.feed_journal([_ev("2026-12-29T12:30:00Z", "FSDJump",
                         StarSystem="Alpha Centauri")])
    g = next_goal(tr.state, tr.position)
    check(g["phase"] == "sell_travel" and g["position_status"] == "в системе"
          and g["remaining_t"] == 5.0, "FSDJump: «в системе», остаток не меняется")
    # 5. Стыковка на целевой станции продажи — «на станции».
    tr.feed_journal([_ev("2026-12-29T12:35:00Z", "Docked",
                         StarSystem="Alpha Centauri",
                         StationName="Chamberlain's Rest", MarketID=222)])
    g = next_goal(tr.state, tr.position)
    check(g["phase"] == "sell_docked" and g["at_target"] is True
          and g["position_status"] == "на станции",
          "Docked на станции продажи: sell_docked")
    # 6. Продажа 5 т — план выполнен, ЦЕЛЬ = done (строка оверлея скроется).
    tr.feed_journal([_ev("2026-12-29T12:40:00Z", "MarketSell", MarketID=222,
                         Type="lepidolite", Type_Localised="Лепидолит",
                         Count=5, SellPrice=1500, TotalSale=7500)])
    check(tr.state["status"] == "done", "MarketSell: статус done")
    g = next_goal(tr.state, tr.position)
    check(g["phase"] == "done" and g["remaining_t"] is None,
          "done: фаза done, остатка нет")


def test_goal_negative_cases():
    # Отъезд от станции покупки БЕЗ покупок — маршрут не засчитан.
    tr = RouteTracker(_goal_state())
    tr.feed_journal([
        _ev("2026-12-29T12:05:00Z", "Docked", StarSystem="HIP 97950",
            StationName="Hausdorff Holdings", MarketID=111),
        _ev("2026-12-29T12:06:00Z", "Undocked"),
    ])
    check(tr.state["status"] == "unmatched", "отъезд без покупок -> unmatched")
    g = next_goal(tr.state, tr.position)
    check(g["phase"] == "unmatched" and g["commodity"] == "Лепидолит"
          and g["station"] is None and g["system"] is None
          and g["remaining_t"] is None,
          "unmatched: честная фаза без адреса/остатка")
    # Чужой товар на станции покупки — ЦЕЛЬ НЕ меняется.
    tr2 = RouteTracker(_goal_state())
    tr2.feed_journal([
        _ev("2026-12-29T12:05:00Z", "Docked", StarSystem="HIP 97950",
            StationName="Hausdorff Holdings", MarketID=111),
        _ev("2026-12-29T12:07:00Z", "MarketBuy", MarketID=111, Type="gold",
            Type_Localised="Золото", Count=5, BuyPrice=100, TotalCost=500),
    ])
    check(tr2.state["bought_t"] == 0, "чужой товар — bought_t не растёт")
    g = next_goal(tr2.state, tr2.position)
    check(g["phase"] == "buy_docked" and g["remaining_t"] == 12.0,
          "чужой товар: цель не меняется")
    # Продажа вне целевой станции (шаг 2) — ЦЕЛЬ НЕ меняется.
    tr3 = RouteTracker(_goal_state(step=2, bought_t=5.0))
    tr3.feed_journal([
        _ev("2026-12-29T12:20:00Z", "Docked", StarSystem="Alpha Centauri",
            StationName="Other Station", MarketID=999),
        _ev("2026-12-29T12:22:00Z", "MarketSell", MarketID=999,
            Type="lepidolite", Type_Localised="Лепидолит",
            Count=5, SellPrice=1500, TotalSale=7500),
    ])
    check(tr3.state["status"] == "active" and tr3.state["sold_t"] == 0.0,
          "продажа вне цели — статус/sold_t не меняются")
    g = next_goal(tr3.state, tr3.position)
    check(g["phase"] == "sell_travel" and g["position_status"] == "в системе"
          and g["remaining_t"] == 5.0,
          "продажа вне цели: цель не меняется («в системе»)")
    # События ДО started_ts — история, цель не перестраивается.
    tr4 = RouteTracker(_goal_state())
    tr4.feed_journal([
        _ev("2026-12-29T11:00:00Z", "Docked", StarSystem="HIP 97950",
            StationName="Hausdorff Holdings", MarketID=111),
        _ev("2026-12-29T11:30:00Z", "MarketBuy", MarketID=111,
            Type="lepidolite", Count=5, BuyPrice=1000, TotalCost=5000),
    ])
    check(tr4.state["bought_t"] == 0, "события < started_ts игнорируются")
    g = next_goal(tr4.state, tr4.position)
    check(g["phase"] == "buy_travel" and g["position_status"] is None,
          "история до старта: цель buy_travel без позиции")


# =========================================================================
# C. G4: журнал только на чтение; статика next_goal
# =========================================================================

def test_journal_bytes_unchanged_after_goal_cycle():
    jd = Path(tempfile.mkdtemp(prefix="goal_jr_", dir=_ROOT_TMP))
    f = jd / "Journal.2026-12-29T120000.01.log"
    f.write_text("\n".join([
        _ev("2026-12-29T12:05:00Z", "Docked", StarSystem="HIP 97950",
            StationName="Hausdorff Holdings", MarketID=111),
        _ev("2026-12-29T12:10:00Z", "MarketBuy", MarketID=111,
            Type="lepidolite", Count=5, BuyPrice=1000, TotalCost=5000),
        _ev("2026-12-29T12:15:00Z", "Undocked"),
    ]), encoding="utf-8")
    before = f.read_bytes()
    names_before = sorted(p.name for p in jd.iterdir())
    tr = RouteTracker(_goal_state(), journal_dir=str(jd))
    n = tr.poll()
    check(n >= 2, "poll обработал события журнала (%d)" % n)
    check(f.read_bytes() == before, "G4: байты файла журнала идентичны")
    check(sorted(p.name for p in jd.iterdir()) == names_before,
          "G4: в каталоге журнала нет новых файлов")
    # Пустой каталог — poll НЕ создаёт файл журнала.
    jd2 = Path(tempfile.mkdtemp(prefix="goal_jr2_", dir=_ROOT_TMP))
    tr2 = RouteTracker(_goal_state(), journal_dir=str(jd2))
    check(tr2.poll() == 0, "пустой журнал — 0 событий")
    check(list(jd2.iterdir()) == [], "G4: пустой каталог остался пустым")


def test_next_goal_source_static():
    src = inspect.getsource(rt.next_goal)
    for bad in ("open(", "socket", "urllib", "subprocess", "QTimer",
                "requests"):
        check(bad not in src, "исходный текст next_goal не содержит %r" % bad)


# =========================================================================
# D. G2a/G3 статика: активация оверлея только существующими путями
# =========================================================================

def test_p4_code_no_show_calls_and_timer_count():
    ovl_src = (ROOT / "app" / "overlay_window.py").read_text(encoding="utf-8")
    for fn in (OverlayWindow._goal_text, OverlayWindow._render_blocks):
        src = inspect.getsource(fn)
        check("show_overlay(" not in src and "_ensure_overlay(" not in src,
              "%s: нет вызовов show_overlay(/_ensure_overlay(" % fn.__name__)
    wsrc = (ROOT / "app" / "window.py").read_text(encoding="utf-8")
    builder = wsrc.split("def _build_overlay_snapshot", 1)[1] \
                   .split("def _prime_overlay_snapshot", 1)[0]
    helpers = wsrc.split("def _system_xyz", 1)[1] \
                  .split("def _build_overlay_snapshot", 1)[0]
    for name, seg in (("_build_overlay_snapshot", builder),
                      ("_system_xyz/_goal_distance_ly", helpers)):
        check("show_overlay(" not in seg and "_ensure_overlay(" not in seg,
              "%s: нет вызовов активации оверлея" % name)
        check("QTimer(" not in seg, "%s: новых таймеров нет" % name)
    # G3 статика: счётчик QTimer( в изменённых P4 файлах не вырос.
    check(ovl_src.count("QTimer(") == 1,
          "overlay_window.py: QTimer( == 1 (только repaint-таймер), got %d"
          % ovl_src.count("QTimer("))
    rt_src = (ROOT / "app" / "route_tracker.py").read_text(encoding="utf-8")
    check("QTimer(" not in rt_src, "route_tracker.py: QTimer отсутствует")


# =========================================================================
# E. Рендер строки цели в оверлее
# =========================================================================

def test_goal_line_format_by_phase():
    ov = _mk_overlay()
    try:
        # travel, другая система, дистанция + оценка прыжков.
        ov.refresh_from_snapshot(_snap(
            route_step=2, goal_phase="sell_travel", goal_action="продать",
            goal_commodity="Лепидолит", goal_station="Chamberlain's Rest",
            goal_system="Alpha Centauri", goal_remaining_t=5.0,
            goal_distance_ly=25.1, goal_jumps_est=2))
        _app_pump(3)
        full = ov._full_text[ov._goal_label]
        check(full == ("Дальше: продать «Лепидолит» — осталось 5 т "
                       "— на «Chamberlain's Rest» (Alpha Centauri), "
                       "25,1 ly"),
              "строка travel: %r" % full)
        check(ov._goal_label.toolTip()
              == full + "\n≈2 прыжков [ОЦЕНКА]",
              "тултип: полная строка + «≈N прыжков [ОЦЕНКА]»")
        # at_target — «на станции» (адрес цели не дублируется — есть в B2).
        ov.refresh_from_snapshot(_snap(
            goal_phase="buy_docked", goal_action="купить",
            goal_commodity="Лепидолит", goal_remaining_t=7.0,
            goal_at_target=True, goal_position_status="на станции"))
        _app_pump(3)
        check(ov._full_text[ov._goal_label]
              == "Дальше: купить «Лепидолит» — осталось 7 т — на станции",
              "строка docked: %r" % ov._full_text[ov._goal_label])
        # «в системе» — статус позиции + станция цели.
        ov.refresh_from_snapshot(_snap(
            route_step=2, goal_phase="sell_travel", goal_action="продать",
            goal_commodity="Лепидолит", goal_station="Chamberlain's Rest",
            goal_remaining_t=5.0, goal_position_status="в системе"))
        _app_pump(3)
        check(ov._full_text[ov._goal_label]
              == ("Дальше: продать «Лепидолит» — осталось 5 т — в системе, "
                  "на «Chamberlain's Rest»"),
              "строка «в системе»: %r" % ov._full_text[ov._goal_label])
        ov.hide_overlay()
    finally:
        ov.deleteLater()


def test_goal_done_hidden_unmatched_and_b1_fix():
    ov = _mk_overlay()
    try:
        # done — строка цели СКРЫТА (B1 уже «Маршрут выполнен» — дубля нет).
        ov.refresh_from_snapshot(_snap(route_status="done",
                                       goal_phase="done"))
        _app_pump(3)
        check(not ov._goal_label.isVisible(), "done: строка цели скрыта")
        check(ov._step_label.text() == "Маршрут выполнен", "done: B1")
        # unmatched — честная строка цели из ЕДИНОГО источника; фикс B1:
        # «Шаг 1/2 — …» при unmatched БОЛЬШЕ НЕ рисуется (ГЧ 6).
        ov.refresh_from_snapshot(_snap(route_status="unmatched",
                                       route_step=1, goal_phase="unmatched",
                                       goal_commodity="Лепидолит"))
        _app_pump(3)
        check(ov._full_text[ov._goal_label] == GOAL_UNMATCHED_LINE,
              "unmatched: строка цели == GOAL_UNMATCHED_LINE")
        check(ov._goal_label.toolTip() == GOAL_UNMATCHED_LINE,
              "unmatched: тултип == строке цели")
        check("не засчитан" in ov._step_label.text()
              and "Шаг 1/2" not in ov._step_label.text(),
              "unmatched: B1 без «Шаг 1/2» — %r" % ov._step_label.text())
        check(GOAL_UNMATCHED_B1 in ov._full_text.get(ov._step_label, ""),
              "unmatched: полный текст B1 == GOAL_UNMATCHED_B1")
        # unmatched при шаге 2 — та же честная строка (не «Шаг 2/2»).
        ov.refresh_from_snapshot(_snap(route_status="unmatched",
                                       route_step=2, goal_phase="unmatched"))
        _app_pump(3)
        check("Шаг 2/2" not in ov._step_label.text(),
              "unmatched+step2: B1 без «Шаг 2/2»")
        ov.hide_overlay()
    finally:
        ov.deleteLater()


def test_goal_gate_and_no_goal_fields():
    # Гейт overlay_show_route (ГЧ 1 — нового поля настроек нет): выключен —
    # строка цели скрыта вместе с маршрутным блоком.
    ov = _mk_overlay(overlay_show_route=False)
    try:
        ov.refresh_from_snapshot(_snap(
            goal_phase="buy_travel", goal_action="купить",
            goal_commodity="Лепидолит", goal_remaining_t=7.0))
        _app_pump(3)
        check(not ov._goal_label.isVisible(),
              "overlay_show_route=False: строка цели скрыта")
        ov.hide_overlay()
    finally:
        ov.deleteLater()
    # Нет маршрута (route_active=False) — строка цели скрыта.
    ov2 = _mk_overlay()
    try:
        ov2.refresh_from_snapshot(_snap(route_active=False,
                                        goal_phase="buy_travel"))
        _app_pump(3)
        check(not ov2._goal_label.isVisible(),
              "route_active=False: строка цели скрыта")
        # Снимок БЕЗ goal-полей (дефолты None) — строка скрыта
        # (обратная совместимость старых снимков).
        ov2.refresh_from_snapshot(_snap(route_active=True))
        _app_pump(3)
        check(not ov2._goal_label.isVisible(),
              "goal_phase=None: строка цели скрыта")
        ov2.hide_overlay()
    finally:
        ov2.deleteLater()


def test_goal_elide_tooltip_bold_order_and_b2():
    ov = OverlayWindow()
    try:
        ov.setFixedWidth(280)   # минимальная ширина вердикта §10.1
        ov.apply_settings(_ov_settings())
        ov.show_overlay()
        _app_pump(3)
        ov.refresh_from_snapshot(_snap(
            route_step=2, goal_phase="sell_travel", goal_action="продать",
            goal_commodity="Лепидолит",
            goal_station="Chamberlain's Rest Ultimate Engineering",
            goal_system="Alpha Centauri", goal_remaining_t=5.0,
            goal_distance_ly=25.1, goal_jumps_est=2))
        _app_pump(5)
        full = ov._full_text[ov._goal_label]
        fm = ov._goal_label.fontMetrics()
        avail = ov._goal_label.width()
        check(fm.horizontalAdvance(full) > avail,
              "полный текст цели шире метки (%d > %d)"
              % (fm.horizontalAdvance(full), avail))
        check(ov._goal_label.text() != full
              and fm.horizontalAdvance(ov._goal_label.text()) <= avail,
              "отображение — эллипс в ширину метки")
        check(ov._goal_label.toolTip().startswith(full),
              "тултип начинается с полного текста")
        check("≈2 прыжков [ОЦЕНКА]" in ov._goal_label.toolTip(),
              "тултип содержит оценку прыжков")
        # bold (ГЧ 4 / ux-1 предл. 2: K-A запрещает ВТОРОЙ ЦВЕТ, не начертание).
        check(ov._goal_label.font().bold(), "строка цели — bold")
        # Место: строка цели СРАЗУ после B1; B2 НЕ скрыт (ux-1 Q3).
        lay = ov.layout()
        check(lay.indexOf(ov._goal_label)
              == lay.indexOf(ov._step_label) + 1,
              "строка цели сразу после B1")
        check(ov._buy_label.isVisible() and ov._sell_label.isVisible(),
              "B2 не скрыт строкой цели")
        # Anti-flicker (ux-1 предл. 9): в цели нет time-зависимых строк.
        check("назад" not in full,
              "в строке цели нет «N назад» (anti-flicker)")
        ov.hide_overlay()
    finally:
        ov.deleteLater()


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