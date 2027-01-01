"""app/tray.py — системный трей приложения-помощника (QSystemTrayIcon).

Иконка генерируется программно (QPixmap + QPainter) — внешних файлов нет.
Меню (app-spec §7): статусы sync-модулей (модуль | ok/partial/error |
«N ч назад»), «Синхронизировать…» (диалог выбора модулей),
«Синхронизировать регион…» (решение ГА 2026-12-27: якорь/радиус — из полей
окна, логика в MainWindow.sync_region), «Поиск контрактов» (открывает окно на вкладке «Поиск контрактов», этап 08),
«Открыть гайд» (guide/beginner-guide.html через QDesktopServices; если файла
нет — пункт disabled), «Показать оверлей»/«Скрыть оверлей» (checkable —
вердикт 06-overlay-consensus §12.4/§15.4: состояние актуально при каждом
открытии меню, действие зовёт те же show_overlay()/hide_overlay() через
окно), «Выход».

Balloon-уведомления (S4, FEATURE_SPEC): по завершении sync (sync_finished)
и при нахождении контракта выше порога notify_threshold_cr_per_h.

Трей может быть недоступен (QSystemTrayIcon.isSystemTrayAvailable() == False —
политика/RDP, 06a риск-5): решение о window-only режиме принимает main.py
(запись в logs/app.log); TrayController создаётся только при доступном трее.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from PySide6.QtCore import QUrl, QTimer, Slot
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QApplication, QSystemTrayIcon

from app.window import (MODULE_LABELS, SyncDialog, _parse_iso, fmt_hours,
                        sync_status_label)

log = logging.getLogger("app.tray")

GUIDE_RELPATH = "guide/beginner-guide.html"
TRAY_TOOLTIP = "Помощник торговца — Elite Dangerous"
# T-3 (волна W6-A, P2-3 ревью R2): честный текст offline-гейта трей-пути —
# по образцу MainWindow._start_sync (window.py:11084-11087, вердикт 05
# §4.3 п.2 «offline = 0 сети ВСЕГДА»).
OFFLINE_TRAY_SYNC_TEXT = (
    "Режим «Только сохранённые данные (без сети)»: синхронизация "
    "недоступна — переключите режим экономики в «Настройки» → "
    "«Поиск маршрутов (режим экономики)».")


def make_tray_icon() -> QIcon:
    """Иконка 64×64, рисуется в runtime (внешних файлов нет): тёмно-синий
    фон, золотая окантовка и стилизованная «монета» — намёк на торговлю."""
    pm = QPixmap(64, 64)
    pm.fill(QColor(0, 0, 0, 0))
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    # Фон — круг тёмно-синий с золотой окантовкой.
    painter.setBrush(QColor("#0e2a47"))
    painter.setPen(QPen(QColor("#d4a017"), 4))
    painter.drawEllipse(4, 4, 56, 56)
    # Внутренний символ — «кредит» (кольцо + точка).
    painter.setBrush(QColor(0, 0, 0, 0))
    painter.setPen(QPen(QColor("#d4a017"), 5))
    painter.drawEllipse(18, 18, 28, 28)
    painter.setBrush(QColor("#d4a017"))
    painter.setPen(QPen(QColor(), 0))
    painter.drawEllipse(29, 29, 6, 6)
    painter.end()
    return QIcon(pm)


def _status_age_text(last_sync: str | None) -> str:
    dt = _parse_iso(last_sync)
    if dt is None:
        return "никогда"
    age_h = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 3600.0)
    return fmt_hours(age_h)


class TrayController:
    """Контроллер трея. Связывает bridge (sync_finished) и окно
    (new_offers_found) с balloon-уведомлениями; меню перестраивается
    при каждом открытии (статусы sync меняются)."""

    def __init__(self, app: QApplication, window, bridge, settings) -> None:
        self._app = app
        self._window = window
        self._bridge = bridge
        self._settings = settings
        self._sync_running = False

        self.icon = make_tray_icon()
        self.tray = QSystemTrayIcon(self.icon, app)
        self.tray.setToolTip(TRAY_TOOLTIP)
        self.menu = QMenu()
        self._rebuild_menu()
        self.menu.aboutToShow.connect(self._rebuild_menu)
        self.tray.setContextMenu(self.menu)

        if bridge is not None:
            bridge.sync_started.connect(self._on_sync_started)
            bridge.sync_finished.connect(self._on_sync_finished)
        window.new_offers_found.connect(self._on_new_offers)
        region_msg = getattr(window, "region_tray_message", None)
        if region_msg is not None:
            region_msg.connect(self._on_region_tray_message)
        # Запрос пользователя 2026-12-28: двойной клик по значку — вернуть
        # окно (оно сворачивается в трей при закрытии).
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()
        log.info("Трей создан (иконка сгенерирована в runtime)")

    def _on_tray_activated(self, reason):
        """Активация значка: двойной клик — показать окно.

        DEF-014: сигнал исторически мог нести и enum-член, и raw int —
        reason нормализуется: сравнение enum-члена ИЛИ raw int с guard
        (int(None)/int(enum) не падает наружу)."""
        dc = QSystemTrayIcon.ActivationReason.DoubleClick
        if reason == dc:
            self._show_window()
            return
        try:
            if int(reason) == int(dc.value):
                self._show_window()
        except (TypeError, ValueError):
            pass

    # ----------------------------------------------------------------- menu

    def _rebuild_menu(self):
        """Меню строится заново при каждом открытии: статусы sync актуальны."""
        self.menu.clear()
        from app import sync_service
        state = sync_service.get_status()

        header = self.menu.addAction("Синхронизация данных")
        header.setEnabled(False)
        status_order = ("ed_commons_ships", "coriolis_modules", "fdevids_csv",
                        "spansh_economy", "system_coords", "ed_db")
        for key in status_order:
            entry = state.get(key) or {}
            status = entry.get("status", "нет данных")
            # U10: статусы — «готово / частично / ошибка» (внутренние
            # ok/partial/error — только в коде и логах)
            text = "%s: %s (%s)" % (
                MODULE_LABELS.get(key, key), sync_status_label(status),
                _status_age_text(entry.get("last_sync")))
            action = self.menu.addAction(text)
            action.setEnabled(False)
        self.menu.addSeparator()

        sync_action = self.menu.addAction("Синхронизировать…")
        sync_action.setEnabled(not self._sync_running)
        sync_action.triggered.connect(self._open_sync_dialog)

        # Решение ГА 2026-12-27: синк региона «от текущей точки» (якорь/радиус
        # — из полей окна; логика и подтверждение — в MainWindow.sync_region).
        # В подписи пункта явно видно, КАКОЙ регион будет синхронизирован.
        anchor = ""
        radius = 0.0
        if hasattr(self._window, "region_anchor_combo"):
            anchor = self._window.region_anchor_combo.currentText().strip()
        if not anchor:
            anchor = (self._settings.player_system or "").strip() or "Sol"
        if hasattr(self._window, "region_radius_spin"):
            radius = float(self._window.region_radius_spin.value())
        region_action = self.menu.addAction(
            "Синхронизировать регион «%s» (r=%g ly)…" % (anchor, radius))
        region_action.setToolTip(
            "Синхронизирует регион вокруг системы-якоря и с радиусом из блока "
            "«От текущей точки» (на вкладке «Поиск контрактов»), а не систему "
            "из «Настроек». Результат придёт уведомлением в трее.")
        region_action.triggered.connect(self._sync_region)

        # N-7 (вердикт 08 §7.2): разделитель между блоком синков и блоком
        # окон/оверлея.
        self.menu.addSeparator()

        # UXP-1 (вердикт 08 §4): имя пункта СОХРАНИТЬ; меню-пункт переключает
        # окно на вкладку «Поиск контрактов» (двойной клик — как раньше).
        search_action = self.menu.addAction("Поиск контрактов")
        search_action.setToolTip(
            "Показывает окно помощника и переключает на вкладку "
            "«Поиск контрактов»; сам поиск запускается кнопкой на вкладке.")
        search_action.triggered.connect(
            lambda: self._show_window(switch_to_search=True))

        guide_action = self.menu.addAction("Открыть гайд")
        from app.data_layer import ROOT
        guide_path = ROOT / GUIDE_RELPATH
        if guide_path.exists():
            guide_action.triggered.connect(
                lambda _=False: QDesktopServices.openUrl(
                    QUrl.fromLocalFile(str(guide_path))))
        else:
            guide_action.setEnabled(False)
            guide_action.setText("Открыть гайд (файл не найден)")

        # Оверлей (вердикт 06 §12.4/§15.4): checkable-пункт «Показать
        # оверлей»/«Скрыть оверлей» — состояние всегда актуально (меню
        # перестраивается по aboutToShow); действие зовёт те же
        # show_overlay()/hide_overlay() через окно (_toggle_overlay).
        overlay_visible = self._overlay_visible()
        overlay_action = self.menu.addAction(
            "Скрыть оверлей" if overlay_visible else "Показать оверлей")
        overlay_action.setCheckable(True)
        overlay_action.setChecked(overlay_visible)
        overlay_action.triggered.connect(self._toggle_overlay)

        self.menu.addSeparator()

        quit_action = self.menu.addAction("Выход")
        quit_action.triggered.connect(self._quit)

    def _open_sync_dialog(self):
        # T-3 (волна W6-A, P2-3 ревью R2): offline-гейт ДО диалога — в
        # режиме «Только сохранённые данные (без сети)» синк невозможен,
        # честный баллун вместо диалога-тупика (образец:
        # MainWindow._start_sync, window.py:11083-11091).
        if self._offline_gate():
            return
        dlg = SyncDialog(self._window)
        if dlg.exec() == dlg.DialogCode.Accepted:
            self._launch_modules(dlg.selected())

    def _sync_region(self):
        """Решение ГА 2026-12-27: синк региона «от текущей точки» — вся
        логика (якорь/радиус из UI, подтверждение >60 ly, QThreadPool-воркер,
        статус-обновление) в MainWindow.sync_region(). Offline-гейт у этого
        пути ЕСТЬ внутри sync_region (window.py:6851-6858) — замер
        `_scratch/night30-lab/w6a_t3_offline_measure.py` подтвердил: в
        offline 0 воркеров/спавнов, честное сообщение окна."""
        self._window.sync_region()

    def _offline_gate(self) -> bool:
        """T-3 (волна W6-A, P2-3 ревью R2): offline-гейт трей-синка по
        образцу `MainWindow._start_sync` (window.py:11083-11091, вердикт
        05 §4.3 п.2: «offline = 0 сети ВСЕГДА»). UI-путь был гейтнут, а
        трей-путь («Синхронизировать…» → SyncDialog → _launch_modules →
        bridge.sync → _SyncWorker/run_sync → подпроцесс tools/sync) — нет;
        замер `_scratch/night30-lab/w6a_t3_offline_measure.py` подтвердил
        достижимость bridge.sync в offline. Сбой провайдера режима →
        offline (fail-safe, как SyncBridge._economy_offline, main.py:
        122-134); провайдера нет (фейк-окно тестов) → гейт не срабатывает.
        True — запуск запрещён (баллун показан), False — можно продолжать."""
        mode_fn = getattr(self._window, "_economy_mode", None)
        if not callable(mode_fn):
            return False
        try:
            offline = str(mode_fn() or "hybrid") == "offline"
        except Exception:  # noqa: BLE001 — клик не должен падать наружу
            log.warning("Трей: режим экономики недоступен — синки "
                        "пропущены (гейт offline)", exc_info=True)
            offline = True
        if not offline:
            return False
        log.info("Трей: синки пропущены — режим «Только сохранённые "
                 "данные» (без сети)")
        self.tray.showMessage("Синхронизация", OFFLINE_TRAY_SYNC_TEXT,
                              QSystemTrayIcon.MessageIcon.Warning, 5000)
        return True

    def _on_region_tray_message(self, title: str, text: str):
        """Баллун по сигналу MainWindow.region_tray_message: синк из скрытого
        трея не проходит молча даже при cache_hit (0 с без сети)."""
        self.tray.showMessage(
            title, text, QSystemTrayIcon.MessageIcon.Information, 10000)

    RETRY_DELAY_MS = 30_000  # CR-8: пауза до единого повтора очереди

    def _launch_modules(self, modules: list[str], _retried: bool = False):
        """Запуск выбранных модулей ПОСЛЕДОВАТЕЛЬНО: bridge не допускает
        параллельных синков, следующий модуль ставится на sync_finished.

        CR-8: если bridge занят (идёт фоновый синк) — очередь НЕ теряется молча:
        лог + баллун «синхронизация уже идёт» + ОДИН повтор через 30 с; если
        повтор тоже застал занятый bridge — только баллун (без зацикливания)."""
        if not modules:
            return
        # T-3 (волна W6-A, P2-3 ревью R2): offline-гейт — ЕДИНАЯ точка
        # запуска модульных синков из трея (первичный запуск И повтор
        # CR-8): в offline 0 вызовов bridge.sync → _SyncWorker/run_sync
        # (сеть). Провайдер режима читается вживую — смена режима после
        # диалога тоже отсекается этим гейтом.
        if self._offline_gate():
            return
        module, rest = modules[0], modules[1:]
        if self._bridge is not None and hasattr(self._bridge, "sync"):
            if self._bridge.sync(module):
                if rest:
                    def _next(_result, _rest=rest):
                        try:
                            self._bridge.sync_finished.disconnect(_next)
                        except (RuntimeError, TypeError):
                            pass
                        self._launch_modules(_rest)
                    self._bridge.sync_finished.connect(_next)
            else:
                log.warning("Трей: синхронизация '%s' не запущена — "
                            "синхронизация уже идёт", module)
                self.tray.showMessage(
                    "Синхронизация",
                    "Синхронизация уже идёт — очередь не потеряна, повтор "
                    "через 30 с (или повторите позже).",
                    QSystemTrayIcon.MessageIcon.Warning, 5000)
                if not _retried:
                    QTimer.singleShot(
                        self.RETRY_DELAY_MS,
                        lambda: self._launch_modules(modules, _retried=True))
        else:
            self._window.sync_requested.emit(module)

    def _show_window(self, switch_to_search: bool = False):
        # UXP-1 (вердикт 08 §4): двойной клик по значку зовёт БЕЗ аргумента —
        # возврат окна НА ТЕКУЩЕЙ вкладке (как обещает RELEASE_NOTES);
        # переключение на «Поиск контрактов» — только от меню-пункта.
        self._window.show()
        self._window.raise_()
        self._window.activateWindow()
        if switch_to_search:
            self._window.tabs.setCurrentIndex(0)

    # ------------------------------------------------------------- overlay

    def _overlay_visible(self) -> bool:
        """Текущая видимость оверлея. Единый источник истины — окно оверлея
        (вердикт 06 §6: видимость принадлежит OverlayWindow, а не settings);
        оверлей ещё не создан — значит, скрыт."""
        overlay = getattr(self._window, "_overlay", None)
        if overlay is None:
            return False
        try:
            return bool(overlay.isVisible())
        except (RuntimeError, AttributeError):
            return False

    def _toggle_overlay(self):
        """Пункт «Показать/Скрыть оверлей»: тот же путь видимости через окно
        (вердикт 06 §6/§15.4 — три точки: чекбокс «Настройки», трей и кнопка
        «Скрыть» зовут один и тот же код; emit visibility_changed гасит
        чекбокс окна через blockSignals — петли нет по построению).
        Контракт для MainWindow (OX-3): публичные обёртки show_overlay()/
        hide_overlay() (+ ленивый _ensure_overlay()); если обёртки ещё не
        реализованы — прямой вызов методов объекта оверлея."""
        visible = not self._overlay_visible()
        win = self._window
        method = "show_overlay" if visible else "hide_overlay"
        fn = getattr(win, method, None)
        if callable(fn):
            try:
                fn()
                return
            except (RuntimeError, AttributeError) as exc:
                log.warning("Трей: не удалось %s оверлея через окно: %s",
                            method, exc)
        overlay = getattr(win, "_overlay", None)
        if overlay is None and visible:
            ensure = getattr(win, "_ensure_overlay", None)
            if callable(ensure):
                try:
                    overlay = ensure()
                except (RuntimeError, AttributeError) as exc:
                    log.warning("Трей: не удалось создать оверлей: %s", exc)
        if overlay is None:
            log.warning("Трей: оверлей у окна недоступен (обёртки %s/"
                        "hide_overlay и _ensure_overlay не реализованы) — "
                        "пункт игнорируется", method)
            return
        try:
            if visible:
                overlay.show_overlay()
            else:
                overlay.hide_overlay()
        except (RuntimeError, AttributeError) as exc:
            log.warning("Трей: не удалось %s оверлея: %s", method, exc)

    def _quit(self):
        log.info("Выход из трея")
        self.tray.hide()
        self._app.quit()

    # ------------------------------------------------------------- balloons

    @Slot(str)
    def _on_sync_started(self, module: str):
        self._sync_running = True
        self.tray.showMessage(
            "Синхронизация", "Запущена синхронизация: %s"
            % MODULE_LABELS.get(module, module),
            QSystemTrayIcon.MessageIcon.Information, 3000)

    @Slot(object)
    def _on_sync_finished(self, result):
        self._sync_running = False
        label = MODULE_LABELS.get(result.module, result.module)
        self.tray.showMessage(
            "Синхронизация завершена",
            "Модуль «%s»: статус %s (%.0f с)" % (
                label, sync_status_label(result.status), result.duration_s),
            QSystemTrayIcon.MessageIcon.Information
            if result.status == "ok" else QSystemTrayIcon.MessageIcon.Warning,
            5000)

    @Slot(list)
    def _on_new_offers(self, offers: list):
        """S4: balloon, если найден контракт выше порога пользователя."""
        threshold = getattr(self._settings, "notify_threshold_cr_per_h", None)
        if not threshold or not offers:
            return
        best = max(offers, key=lambda o: o.cr_per_h)
        if best.cr_per_h > threshold:
            self.tray.showMessage(
                "Найден выгодный контракт",
                "%s: %s — %s CR/час (порог %s)" % (
                    best.commodity_name,
                    "%s → %s" % (best.buy_station_name, best.sell_station_name),
                    "{:,.0f}".format(best.cr_per_h).replace(",", " "),
                    "{:,.0f}".format(threshold).replace(",", " ")),
                QSystemTrayIcon.MessageIcon.Information, 8000)