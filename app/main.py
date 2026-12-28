"""app/main.py — точка входа приложения-помощника (PySide6, app-spec §2/§3).

QApplication + singleton через QLockFile (ROOT/.app.lock — второй запуск не
поднимает второе окно), configure_logging() -> logs/app.log, DataLayer +
load_settings(), SyncBridge (QThreadPool/QRunnable вокруг sync_service.run_sync —
UI-поток НЕ блокируется), MainWindow + TrayController.

Фоновая экономика (economy_update_cadence §4: интервал ~12 ч, порог 6 ч):
QTimer(60_000) -> SyncBridge.check_background() -> BackgroundEconomySync.due()
-> запуск sync('economy') через SyncBridge (подпроцесс, не блокируя UI).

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
from app.sync_service import BackgroundEconomySync, SyncResult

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

    @property
    def is_busy(self) -> bool:
        return self._busy

    def attach_background(self, scheduler: BackgroundEconomySync) -> None:
        self._bg = scheduler

    def attach_data_layer(self, data_layer) -> None:
        """CR-1: мост пробрасывает DataLayer в run_sync — соединение ed.db
        освобождается на время пересборки и пересоздаётся после."""
        self._data_layer = data_layer

    def sync(self, module: str, background: bool = False) -> bool:
        """Запуск модуля в пуле потоков. False если предыдущий синк ещё идёт
        (защита от параллельных подпроцессов tools/sync)."""
        if self._busy:
            log.warning("Синхронизация '%s' пропущена: предыдущая ещё идёт",
                        module)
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
        return self._bg is not None and self._bg.due()

    def background_info(self) -> dict:
        return {"due": self.background_due(), "running": self._busy}

    def check_background(self) -> bool:
        """QTimer(60_000): due() -> запуск 'economy' через SyncBridge.
        Учёт момента запуска — note_launch() планировщика (мин. интервал 6 ч
        защищает от дублей при неудачном синке)."""
        if self._bg is None or not self._bg.due() or self._busy:
            return False
        return self.sync("economy", background=True)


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
    if data is not None:
        bridge.attach_data_layer(data)

    from app.window import MainWindow
    window = MainWindow(data, settings, bridge)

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