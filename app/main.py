"""app/main.py — точка входа приложения-помощника (PySide6, app-spec §2/§3).

QApplication + singleton через QLockFile (ROOT/.app.lock — второй запуск не
поднимает второе окно), configure_logging() -> logs/app.log, DataLayer +
load_settings(), SyncBridge (QThreadPool/QRunnable вокруг sync_service.run_sync —
UI-поток НЕ блокируется), MainWindow + TrayController.

Фоновая экономика (economy_update_cadence §4: интервал ~12 ч, порог 6 ч):
QTimer(60_000) -> SyncBridge.check_background() -> BackgroundEconomySync.due()
-> запуск sync('economy') через SyncBridge (подпроцесс, не блокируя UI).
F6 (пакет фич 2026-12-29): в режиме «только сохранённые данные» (offline)
фоновый таймер НЕ делает сетевых обращений — гейт по режиму стоит в
SyncBridge.check_background()/background_due() ДО любых сетевых вызовов.

Авто-синхронизация региона (вердикт 03 §3.3): тот же тик check_background —
RegionAutoSyncPlanner.due() (интервал N ч от meta.generated_at кэша якоря,
дефолт ВЫКЛ) -> launch_fn окна _auto_sync_region через существующий механизм
воркеров/подпроцессов (прямой запуск подпроцесса из UI-потока запрещён).

Трей недоступен (QSystemTrayIcon.isSystemTrayAvailable() == False, 06a риск-5)
— window-only режим + запись в logs/app.log.

Headless-safe: запуск с QT_QPA_PLATFORM=offscreen (smoke-тесты); реальный GUI
в тестах не поднимается. Сетевых вызовов в UI-слое НЕТ — вся сеть только в
подпроцессах tools/sync (offline-first, app-spec §1.2).
"""
from __future__ import annotations

import logging
import sys

from PySide6.QtCore import (QObject, QRunnable, QLockFile, QTimer, QThreadPool,
                            Signal, Slot)
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from app import sync_service
from app.data_layer import DataLayer, DataLayerError, ROOT
from app.settings import load_settings
from app.sync_service import (BackgroundEconomySync, RegionAutoSyncPlanner,
                              SyncResult)

log = logging.getLogger("app.main")

LOCK_PATH = ROOT / ".app.lock"


class _SyncWorker(QRunnable, QObject):
    """Один запуск sync-модуля в пуле потоков (UI не блокируется).

    Любое исключение -> SyncResult(status='error'): воркер не «умирает молча».
    data_layer пробрасывается в run_sync — протокол CR-1 (освободить
    соединение ed.db на время пересборки и пересоздать после).
    """

    finished = Signal(object)

    def __init__(self, module: str, data_layer=None):
        super().__init__()
        QObject.__init__(self)  # PySide6 6.12: база QObject инициализировать явно
        self.module = module
        self._data_layer = data_layer

    def run(self):
        try:
            result = sync_service.run_sync(self.module,
                                           data_layer=self._data_layer)
        except Exception as exc:  # noqa: BLE001
            log.exception("SyncWorker: модуль '%s' упал", self.module)
            result = SyncResult(module=self.module, rc=-1, status="error",
                                detail=str(exc), duration_s=0.0)
        self.finished.emit(result)


class SyncBridge(QObject):
    """Qt-мост к sync_service: сигналы sync_started(module) /
    sync_finished(SyncResult); запуски — через QThreadPool.

    Кроме того, держит планировщик фоновой экономики (attach_background):
    background_due()/background_info() — для статусов UI; check_background() —
    решение о фоновом запуске (вызывается QTimer'ом из main()).
    """

    sync_started = Signal(str)
    sync_finished = Signal(object)   # SyncResult

    def __init__(self, parent=None):
        super().__init__(parent)
        self._busy = False
        self._bg: BackgroundEconomySync | None = None
        self._data_layer = None
        self.last_sync_background = False   # CR-9: путь последнего синка
        self._workers: list = []  # ссылки держат воркеры живыми до завершения
        # F6 (пакет фич 2026-12-29): провайдер ТЕКУЩЕГО режима экономики для
        # offline-гейта фонового таймера (см. set_economy_mode_provider).
        self._mode_provider = None
        # Авто-синк региона (вердикт 03 §3.3): планировщик + колбэки окна.
        self._region_planner: RegionAutoSyncPlanner | None = None
        self._region_busy_fn = None
        self._region_launch_fn = None

    @property
    def is_busy(self) -> bool:
        return self._busy

    @property
    def region_planner(self) -> RegionAutoSyncPlanner | None:
        """Планировщик авто-синка региона — окно пушит его контекст
        (configure: якорь/радиус/only_anchor/economy_mode) из UI-событий."""
        return self._region_planner

    def attach_background(self, scheduler: BackgroundEconomySync) -> None:
        self._bg = scheduler

    def set_economy_mode_provider(self, fn) -> None:
        """F6 (пакет фич 2026-12-29): источник ТЕКУЩЕГО режима экономики для
        offline-гейта фонового таймера. Окно мутирует ТОТ ЖЕ объект settings
        (вкладка «Настройки» -> combo режима), поэтому провайдер читает режим
        вживую — без кэша и без подписок. Без провайдера гейт не срабатывает
        (standalone-сценарии и тесты: поведение как раньше)."""
        self._mode_provider = fn

    def _economy_offline(self) -> bool:
        """True в режиме «только сохранённые данные» (offline): фоновый
        таймер НЕ делает сетевых обращений (гейт по режиму ДО вызова сети).
        Сбой провайдера трактуем как offline — обещание «0 сети» важнее
        одного пропущенного тика (следующий тик через 60 с проверит снова)."""
        if self._mode_provider is None:
            return False
        try:
            return str(self._mode_provider() or "hybrid") == "offline"
        except Exception:  # noqa: BLE001 — тик не должен падать
            log.warning("Режим экономики недоступен — фоновый синк пропущен "
                        "(гейт offline)", exc_info=True)
            return True

    def attach_region_planner(self, planner: RegionAutoSyncPlanner,
                              busy_fn=None, launch_fn=None) -> None:
        """Планировщик авто-синка региона и колбэки окна (вердикт 03 §3.3):
        busy_fn — занятость окна (_region_running/_region_sync_running;
        занятость bridge проверяется в check_background отдельно),
        launch_fn — запуск через механизм окна (_auto_sync_region: воркеры/
        подпроцессы сервиса). Вызывается из main.py после создания окна."""
        self._region_planner = planner
        self._region_busy_fn = busy_fn
        self._region_launch_fn = launch_fn

    def attach_data_layer(self, data_layer) -> None:
        """CR-1: мост пробрасывает DataLayer в run_sync — соединение ed.db
        освобождается на время пересборки и пересоздаётся после."""
        self._data_layer = data_layer

    def sync(self, module: str, background: bool = False) -> bool:
        """Запуск модуля в пуле потоков. False если предыдущий синк ещё идёт
        (защита от параллельных подпроцессов tools/sync) ИЛИ если режим
        экономики — «только сохранённые данные (без сети)».

        Defense-in-depth (предложение 8 отчёта 06): обещание «offline = 0
        сети ВСЕГДА» держится на гейтах в ДВУХ вызывающих путях — UI
        (`MainWindow._start_sync`) и трей (`TrayController._offline_gate`).
        Этот третий слой страхует любой новый вызывающий `sync` (в том числе
        фоновый таймер и будущие кнопки): сетевой модуль в offline не
        запускается вовсе. Провайдера режима нет (standalone-тесты,
        фейковые окна) — гейт не срабатывает, поведение как раньше; сбой
        провайдера трактуется как offline (fail-safe, как
        `_economy_offline`)."""
        if self._busy:
            log.warning("Синхронизация '%s' пропущена: предыдущая ещё идёт",
                        module)
            return False
        if self._economy_offline():
            log.warning("Синхронизация '%s' пропущена: режим «Только "
                        "сохранённые данные (без сети)» — 0 сети", module)
            return False
        if background and self._bg is not None:
            self._bg.note_launch()
        self.last_sync_background = background  # CR-9: окно различает фон/пользователя
        self._busy = True
        self.sync_started.emit(module)
        worker = _SyncWorker(module, self._data_layer)
        self._workers.append(worker)
        worker.finished.connect(self._on_done)
        worker.finished.connect(lambda _: self._discard(worker))
        QThreadPool.globalInstance().start(worker)
        return True

    def _discard(self, worker):
        try:
            self._workers.remove(worker)
        except ValueError:
            pass

    @Slot(object)
    def _on_done(self, result):
        self._busy = False
        self.sync_finished.emit(result)

    def background_due(self) -> bool:
        """Фон «требуется» для статусов UI: в offline-режиме False — запуск
        всё равно заблокирован гейтом, показывать «скоро начнётся» нельзя."""
        if self._economy_offline():
            return False
        return self._bg is not None and self._bg.due()

    def background_info(self) -> dict:
        return {"due": self.background_due(), "running": self._busy}

    def check_background(self) -> bool:
        """QTimer(60_000): due() экономики -> запуск 'economy' через SyncBridge
        (учёт момента запуска — note_launch(), мин. интервал 6 ч защищает от
        дублей при неудачном синке). Затем — авто-синк региона (вердикт
        03 §3.3): планировщик.due() и не занято (bridge + busy_fn окна) ->
        launch_fn(). Дочерний процесс из UI-потока НЕ запускается — launch_fn
        это механизм воркеров/подпроцессов окна. При любом занятом условии —
        ПРОПУСК без очереди: следующий тик (через 60 с) проверит снова.

        F6 (пакет фич 2026-12-29): в режиме «только сохранённые данные»
        (offline) таймер выходит РАНЬШЕ любых сетевых вызовов — ни фоновая
        экономика, ни авто-синк региона не запускаются (гейт по режиму до
        сети; у планировщика региона свой offline-гейт в due())."""
        if self._economy_offline():
            return False
        if self._bg is not None and self._bg.due() and not self._busy:
            if self.sync("economy", background=True):
                return True
        planner = self._region_planner
        if planner is None or not planner.due() or self._busy:
            return False
        if self._region_busy_fn is not None and self._region_busy_fn():
            return False
        if self._region_launch_fn is None:
            return False
        return bool(self._region_launch_fn())


def _build_info_log_line(info: dict) -> str:
    """Одна PURE ASCII строка лога BUILD_INFO: при старте (вердикт 03 §8.6 Д).

    Контракт info — read_build_info (app/version_info.py, вердикт 03 §8.6 Г):
    {"present": True, "git_head": str, "built_at_utc": str,
    "sources_sha256": str, ...} либо {"present": False, "reason": <enum>}."""
    if isinstance(info, dict) and info.get("present"):
        return ("BUILD_INFO: present=1 git_head=%s built_at_utc=%s "
                "sources_sha256=%s"
                % (info.get("git_head"), info.get("built_at_utc"),
                   info.get("sources_sha256")))
    reason = info.get("reason") if isinstance(info, dict) else None
    if not isinstance(reason, str) or not reason:
        reason = "file_missing"
    return "BUILD_INFO: present=0 reason=%s" % reason


def _log_build_info() -> None:
    """Ровно ОДНА строка лога с префиксом BUILD_INFO: (вердикт 03 §8.6 Д).

    read_build_info принадлежит волне сборки (app/version_info.py) — импорт
    ОБОРОНЧИВЫЙ ленивый: если функция недоступна, честный fallback «без файла
    метки сборки» + log.warning (строка BUILD_INFO: при этом пишется с
    reason=file_missing — предупреждение несёт точную причину)."""
    info = None
    try:
        from app.version_info import read_build_info
        info = read_build_info()
    except ImportError:
        log.warning("app/version_info.py: read_build_info недоступна — "
                    "без файла метки сборки")
    except Exception as exc:  # noqa: BLE001
        log.warning("read_build_info: сбой чтения — %s (без файла метки "
                    "сборки)", exc)
    if not isinstance(info, dict):
        info = {"present": False, "reason": "file_missing"}
    try:
        log.info(_build_info_log_line(info))
    except Exception:  # noqa: BLE001
        log.warning("BUILD_INFO: строка лога не сформирована")


def acquire_singleton() -> QLockFile | None:
    """QLockFile(ROOT/.app.lock): None если экземпляр уже запущен."""
    lock = QLockFile(str(LOCK_PATH))
    lock.setStaleLockTime(0)
    if not lock.tryLock(200):
        log.error("Экземпляр приложения уже запущен (lock %s) — выход", LOCK_PATH)
        return None
    return lock


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    # QApplication до создания виджетов; offscreen-платформа — для тестов.
    app = QApplication(list(argv))
    app.setApplicationName("ed-trade-helper")
    app.setOrganizationName("EliteDangerous-helper")

    # Логирование — ДО проверки singleton'а: отказ из-за захваченного лока
    # не должен завершать приложение молча (инцидент packaged-сборки: чужой
    # .app.lock завершал exe с кодом 1 без единой строки в logs/app.log).
    sync_service.configure_logging()

    lock = acquire_singleton()
    if lock is None:
        log.error("Другой экземпляр уже запущен (лок %s) — выход", LOCK_PATH)
        return 1

    log.info("Приложение запускается")
    # Вердикт 03 §8.6 Д: ровно одна строка BUILD_INFO: — до load_settings().
    _log_build_info()

    settings, warnings = load_settings()
    for warning in warnings:
        log.warning("settings: %s", warning)

    data = None
    try:
        data = DataLayer()
    except DataLayerError as exc:
        log.error("DataLayer недоступен: %s", exc)

    bridge = SyncBridge(app)
    # CR-11: планировщик — базовый BackgroundEconomySync (note_launch в базе);
    # CR-1: мост получает DataLayer — соединение ed.db освобождается на время
    # пересборки и пересоздаётся после (при ошибке — работа на старой БД).
    bridge.attach_background(BackgroundEconomySync())
    # F6 (пакет фич 2026-12-29): offline-гейт фонового таймера — режим
    # экономики читается из ТОГО ЖЕ объекта settings вживую (окно мутирует
    # его при смене режима на вкладке «Настройки» -> combo «Режим экономики»).
    bridge.set_economy_mode_provider(
        lambda: getattr(settings, "economy_mode", "hybrid"))
    if data is not None:
        bridge.attach_data_layer(data)

    from app.window import MainWindow
    window = MainWindow(data, settings, bridge)

    # Вердикт 05 §7.4: UX-трек восстановления из settings.json.bak —
    # не-модальная строка в statusBar (log.warning всех warns выше остаётся
    # как есть; QMessageBox на старте ЗАПРЕЩЁН).
    window.show_settings_warnings(warnings)

    # Авто-синк региона (вердикт 03 §3.3): дефолт ВЫКЛ — поле настроек
    # region_auto_sync_interval_h (владелец — волна настроек; чтение
    # ОБОРОНЧИВОЕ через getattr). Начальный контекст — из настроек; окно
    # обновляет его вживую через bridge.region_planner.configure(...)
    # (якорь/радиус/only_anchor/economy_mode). Тик — SyncBridge.
    # check_background (QTimer 60 с): запуск через window._auto_sync_region
    # — существующий механизм воркеров/подпроцессов, НЕ напрямую из UI-потока.
    region_planner = RegionAutoSyncPlanner()
    _auto_radius = settings.region_radius_ly
    if _auto_radius is None:
        _auto_radius = int(round(2 * float(settings.jump_range_ly)))
    region_planner.configure(
        interval_h=getattr(settings, "region_auto_sync_interval_h", 0),
        anchor=(settings.player_system or "").strip() or "Sol",
        radius_ly=max(1, min(int(sync_service.REGION_MAX_RADIUS_LY),
                             int(_auto_radius))),
        only_anchor=False,
        economy_mode=getattr(settings, "economy_mode", "hybrid"))

    def _region_auto_busy() -> bool:
        return bool(getattr(window, "_region_running", False)
                    or getattr(window, "_region_sync_running", False)
                    or bridge.is_busy)

    def _region_auto_launch() -> bool:
        fn = getattr(window, "_auto_sync_region", None)
        if fn is None:
            log.warning("Авто-синк региона: window._auto_sync_region "
                        "недоступен — пропуск")
            return False
        return bool(fn())

    bridge.attach_region_planner(region_planner, _region_auto_busy,
                                 _region_auto_launch)

    tray = None
    if QSystemTrayIcon.isSystemTrayAvailable():
        from app.tray import TrayController
        tray = TrayController(app, window, bridge, settings)
    else:
        log.warning("Системный трей недоступен — window-only режим "
                    "(06a риск-5: политика/RDP-сессия)")

    # Фоновая экономика: QTimer ~раз в минуту -> check_background (due ~12 ч).
    bg_timer = QTimer(app)
    bg_timer.setInterval(60_000)
    bg_timer.timeout.connect(bridge.check_background)
    bg_timer.start()

    window.show()
    rc = app.exec()

    bg_timer.stop()
    if data is not None:
        data.close()
    if lock is not None:
        lock.unlock()
    log.info("Приложение завершено (rc=%d)", rc)
    return rc


if __name__ == "__main__":
    sys.exit(main())