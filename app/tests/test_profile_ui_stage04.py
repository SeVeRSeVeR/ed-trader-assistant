"""UI-тесты переноса настроек и кэша (волна UI-2, EXEC-04-F; д1).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_profile_ui_stage04.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и изолированные
ED_TRADER_USER_DATA/ED_JOURNAL_DIR до импорта PySide6/app).

Покрытие (инструкция §1а.1; вердикт 03 §6.1/§6.3/§6.5/§6.6; железные
инварианты задачи):
  1. кнопки «Экспорт настроек и кэша…» / «Импорт настроек и кэша…» на
     вкладке «Настройки» — точные подписи, непустые тултипы, группа
     «Перенос настроек и кэша (резервная копия)»;
  2. экспорт: QFileDialog.getSaveFileName мокается (ровно 1 вызов; отмена
     пустым путём → no-op); zip создаётся; индикатор активности
     _activity_start/_activity_finish закрыт в обоих финалах; кнопки
     разблокированы;
  3. ЖЕЛЕЗНОЕ: 0 вызовов autostart.enable()/disable() при экспорте и
     импорте (рекордеры); winreg не импортируется в коде обработчиков
     импорта (проверка исходников); чекбокс автозапуска после импорта
     приведён к is_enabled() (мок), а не к значению пакета;
  4. импорт: при «No» в QMessageBox.question импорт НЕ начинается —
     профиль не изменён НИ ОДНИМ байтом, бэкапа нет;
  5. битый пакет (подменённый файл → несовпадение SHA-256) — отказ ДО
     касания профиля, модалка мокается, профиль не изменён;
  6. валидный импорт: статус «Импорт выполнен. Проверьте позицию и
     корабль.»; бэкап profile_backup_* создан; active_route пакета
     сброшен в None; сеть 0 (сокет заблокирован);
  7. busy: _region_running=True → импорт не запускается (диалог НЕ
     открывается), статус «Сейчас идёт синхронизация…», кнопка неактивна
     + busy-тултип;
  8. не-zip файл → «Выберите архив экспорта».

Сеть не используется (сокет блокируется на время операций); реальные
профили/журналы игрока не трогаются.
"""
import hashlib
import json
import os
import socket
import sys
import tempfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ROOT_TMP = tempfile.mkdtemp(prefix="ed_profile_ui_")
os.environ.setdefault("ED_TRADER_USER_DATA",
                      str(Path(_ROOT_TMP) / "userdata_default"))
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





def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _dir_snapshot(root):
    """Хеши ВСЕХ файлов дерева (для доказательства «ни одним байтом»)."""
    out = {}
    for p in sorted(Path(root).rglob("*")):
        if p.is_file():
            out[str(p.relative_to(root))] = _sha(p)
    return out


def _make_profile(root, player_system="Alpha Source",
                  with_route=True, autostart=True):
    root = Path(root)
    (root / "data" / "economy").mkdir(parents=True, exist_ok=True)
    state = None
    if with_route:
        state = {
            "version": 1, "started_ts": "2026-12-29T00:00:00Z",
            "symbol": "Lepidolite", "buy_station": "A", "buy_system": "X",
            "sell_station": "B", "sell_system": "Y",
            "planned_t": 12, "step": 1, "status": "active",
        }
    settings = {
        "player_system": player_system,
        "player_station_id": 42,
        "ship_name": "Type-6 Transporter",
        "autostart_with_windows": autostart,
        "active_route": state,
    }
    (root / "settings.json").write_text(
        json.dumps(settings, ensure_ascii=False), encoding="utf-8")
    return root


def _make_window():
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    return MainWindow(FakeDataLayer(), default_settings(), None)


def _wait_until(cond, timeout=15.0):
    import time

    from PySide6.QtWidgets import QApplication
    t0 = time.time()
    while not cond() and time.time() - t0 < timeout:
        QApplication.processEvents()
        time.sleep(0.01)
    return cond()


class _Ctx:
    """Окно + рекордеры модалок/файлового диалога/автозапуска/сохранений."""

    def __enter__(self):
        import app.window as wm
        import app.autostart as autostart_mod
        self.wm = wm
        self.autostart_mod = autostart_mod
        self.boxes = {"info": [], "question": [], "warning": []}
        self.dialog_calls = {"save": [], "open": []}
        self.enable_calls = []
        self.disable_calls = []
        self.enabled_value = {"value": False}

        def fake_info(parent, title, text, *a, **k):
            self.boxes["info"].append((title, text))

        def fake_question(parent, title, text, *a, **k):
            self.boxes["question"].append((title, text))
            return self._question_answer

        def fake_warning(parent, title, text, *a, **k):
            self.boxes["warning"].append((title, text))

        def fake_save(parent, caption, default, filter_str):
            self.dialog_calls["save"].append((caption, default, filter_str))
            return self._save_result

        def fake_open(parent, caption, directory, filter_str):
            self.dialog_calls["open"].append((caption, directory,
                                             filter_str))
            return self._open_result

        self._question_answer = None
        self._save_result = ("", "")
        self._open_result = ("", "")
        self._patches = [
            mock.patch.object(wm.QMessageBox, "information", fake_info),
            mock.patch.object(wm.QMessageBox, "question", fake_question),
            mock.patch.object(wm.QMessageBox, "warning", fake_warning),
            mock.patch.object(wm.QFileDialog, "getSaveFileName", fake_save),
            mock.patch.object(wm.QFileDialog, "getOpenFileName", fake_open),
            mock.patch.object(autostart_mod, "enable",
                              lambda *a, **k: self.enable_calls.append(1)),
            mock.patch.object(autostart_mod, "disable",
                              lambda *a, **k: self.disable_calls.append(1)),
            mock.patch.object(autostart_mod, "is_enabled",
                              lambda *a, **k: self.enabled_value["value"]),
        ]
        for p in self._patches:
            p.start()
        self.win = _make_window()
        return self

    def __exit__(self, *exc):
        self.win.close()
        for p in reversed(self._patches):
            p.stop()
        return False


def _block_network():
    """Счётчик-блокировка: любой сокет — ошибка (перенос сети не делает)."""

    class _NetDenied(Exception):
        pass

    def blocked(*a, **k):
        raise _NetDenied("сеть в переносе профиля запрещена")

    return blocked


def test_buttons_and_group():
    """Пункт 1: кнопки, тултипы, группа — точные подписи."""
    from PySide6.QtWidgets import QGroupBox, QPushButton

    with _Ctx() as c:
        win = c.win
        check(win.profile_export_btn.text() == "Экспорт настроек и кэша…",
              "точная подпись кнопки экспорта: «%s»"
              % win.profile_export_btn.text())
        check(win.profile_import_btn.text() == "Импорт настроек и кэша…",
              "точная подпись кнопки импорта: «%s»"
              % win.profile_import_btn.text())
        check(win.profile_export_btn.toolTip().strip()
              and win.profile_import_btn.toolTip().strip(),
              "тултипы кнопок непусты")
        titles = [g.title() for g in win.findChildren(QGroupBox)]
        check("Перенос настроек и кэша (резервная копия)" in titles,
              "группа «Перенос настроек и кэша (резервная копия)» есть: %s"
              % titles)
        # существующие секции не переименованы (хрупкий тест §9.3 п.4)
        for t in ("Игрок", "Корабль и капитал", "Уведомления",
                  "Запрещённые товары", "Программа"):
            check(t in titles, "секция «%s» на месте" % t)
        # все кнопки окна — с тултипами (хрупкий тест §9.3 п.2)
        missing = [b.text() for b in win.findChildren(QPushButton)
                   if not (b.toolTip() or "").strip()]
        check(not missing, "все кнопки с тултипами: без тултипа %s" % missing)


def test_export_flow():
    """Пункт 2: экспорт через мок-диалог — zip, статус, индикатор закрыт."""
    profile_a = Path(_ROOT_TMP) / "profile_a"
    _make_profile(profile_a)
    out_zip = Path(_ROOT_TMP) / "out" / "EDTraderExport_test.zip"
    os.environ["ED_TRADER_USER_DATA"] = str(profile_a)
    blocked = _block_network()
    with mock.patch.object(socket, "socket", blocked), \
         mock.patch.object(socket, "create_connection", blocked):
        with _Ctx() as c:
            win = c.win
            c._save_result = (str(out_zip), "*.zip")
            win._on_profile_export_clicked()
            check(len(c.dialog_calls["save"]) == 1,
                  "getSaveFileName вызван РОВНО 1 раз")
            caption, default, filt = c.dialog_calls["save"][0]
            check(caption == "Сохранить настройки и кэш…",
                  "дословный заголовок диалога: %s" % caption)
            check(filt == "Архив (*.zip)",
                  "дословный фильтр «Архив (*.zip)»: %s" % filt)
            check(default.endswith("EDTraderExport_")
                  or "EDTraderExport_" in default,
                  "дефолтное имя EDTraderExport_<ts>.zip: %s" % default)
            ok = _wait_until(lambda: out_zip.exists())
            check(ok, "zip-пакет создан воркером")
            ok = _wait_until(lambda: win.profile_transfer_status.text()
                             .startswith("Экспорт готов"))
            check(ok, "статус «Экспорт готов: <путь>»: %s"
                  % win.profile_transfer_status.text())
            check(str(out_zip) in win.profile_transfer_status.text(),
                  "статус содержит путь пакета")
            # индикатор активности закрыт в финале (успех)
            check("profile_transfer" not in win._activities,
                  "_activity_finish вызван в финале успеха")
            check(win.profile_export_btn.isEnabled()
                  and win.profile_import_btn.isEnabled(),
                  "кнопки разблокированы в финале")
            # ЖЕЛЕЗНОЕ: 0 autostart-вызовов при экспорте
            check(not c.enable_calls and not c.disable_calls,
                  "0 вызовов autostart.enable/disable при экспорте")
    os.environ["ED_TRADER_USER_DATA"] = str(
        Path(_ROOT_TMP) / "userdata_default")


def test_export_cancelled():
    """Пункт 2 (отмена): пустой путь = no-op, статус не меняется."""
    profile_a = Path(_ROOT_TMP) / "profile_a2"
    _make_profile(profile_a)
    os.environ["ED_TRADER_USER_DATA"] = str(profile_a)
    with _Ctx() as c:
        win = c.win
        c._save_result = ("", "")
        win._on_profile_export_clicked()
        check(len(c.dialog_calls["save"]) == 1, "диалог открыт")
        check(win.profile_transfer_status.text() == "",
              "отмена — статус-метка группы НЕ меняется (no-op)")
        check("profile_transfer" not in win._activities,
              "воркер не запущен — индикатор не занят")
        check(win.profile_export_btn.isEnabled(), "кнопка активна")
    os.environ["ED_TRADER_USER_DATA"] = str(
        Path(_ROOT_TMP) / "userdata_default")


def _export_package(c, profile_a, out_zip):
    """Вспомогательный экспорт (через обработчик окна) — для импорта."""
    win = c.win
    os.environ["ED_TRADER_USER_DATA"] = str(profile_a)
    c._save_result = (str(out_zip), "*.zip")
    win._on_profile_export_clicked()
    assert _wait_until(lambda: out_zip.exists()), "экспорт не состоялся"
    assert _wait_until(lambda: win.profile_transfer_status.text()
                       .startswith("Экспорт готов")), "статус не готов"
    os.environ["ED_TRADER_USER_DATA"] = str(
        Path(_ROOT_TMP) / "userdata_default")


def test_import_yes_full_flow():
    """Пункты 3/6: валидный импорт — статус, бэкап, active_route None,
    чекбокс автозапуска = is_enabled(), 0 autostart-записей, сеть 0."""
    from PySide6.QtWidgets import QMessageBox

    profile_a = Path(_ROOT_TMP) / "profile_a3"
    profile_b = Path(_ROOT_TMP) / "profile_b3"
    _make_profile(profile_a, player_system="Alpha Source",
                  with_route=True, autostart=True)
    _make_profile(profile_b, player_system="Beta Target",
                  with_route=False, autostart=False)
    out_zip = Path(_ROOT_TMP) / "out3.zip"
    blocked = _block_network()
    with mock.patch.object(socket, "socket", blocked), \
         mock.patch.object(socket, "create_connection", blocked):
        with _Ctx() as c:
            win = c.win
            _export_package(c, profile_a, out_zip)
            c._open_result = (str(out_zip), "*.zip")
            c._question_answer = QMessageBox.StandardButton.Yes
            c.enabled_value["value"] = False  # реестр этого ПК: автозапуск ВЫКЛ
            os.environ["ED_TRADER_USER_DATA"] = str(profile_b)
            win._on_profile_import_clicked()
            check(len(c.dialog_calls["open"]) == 1,
                  "getOpenFileName вызван РОВНО 1 раз")
            caption, _d, filt = c.dialog_calls["open"][0]
            check(caption == "Выберите файл переноса…",
                  "дословный заголовок: %s" % caption)
            check("Архив (*.zip)" in filt, "фильтр «Архив (*.zip)»: %s"
                  % filt)
            ok = _wait_until(
                lambda: win.profile_transfer_status.text()
                .startswith("Импорт выполнен"))
            check(ok, "статус «Импорт выполнен. Проверьте позицию и "
                  "корабль.»: %s" % win.profile_transfer_status.text())
            check("проверьте позицию" in
                  win.profile_transfer_status.text().lower()
                  or "Проверьте позицию" in
                  win.profile_transfer_status.text(),
                  "статус предупреждает проверить позицию")
            # предпросмотр + подтверждение — по одному вызову
            check(len(c.boxes["info"]) == 1,
                  "предпросмотр-диалог показан (1 раз)")
            check(len(c.boxes["question"]) == 1,
                  "подтверждение QMessageBox.question (1 раз)")
            preview = c.boxes["info"][0][1]
            check("Активный маршрут не переносится" in preview,
                  "предпросмотр: строка про активный маршрут (§6.4)")
            check("проверьте положение корабля и трюм" in preview.lower()
                  or "проверьте" in preview.lower(),
                  "предпросмотр: честное предупреждение о позиции")
            # профиль B заменён данными A
            imported = json.loads(
                (profile_b / "settings.json").read_text(encoding="utf-8"))
            check(imported["player_system"] == "Alpha Source",
                  "настройки заменены пакетом: %s"
                  % imported.get("player_system"))
            check(imported.get("active_route") is None,
                  "active_route пакета сброшен в None (§6.4)")
            # бэкап создан и содержит ИСХОДНЫЕ файлы B
            backups = list(profile_b.glob("profile_backup_*"))
            check(len(backups) == 1, "бэкап profile_backup_* создан: %s"
                  % backups)
            bak_settings = backups[0] / "settings.json"
            check(bak_settings.exists()
                  and json.loads(bak_settings.read_text(
                      encoding="utf-8"))["player_system"] == "Beta Target",
                  "бэкап содержит исходный settings.json профиля B")
            # чекбокс автозапуска — РЕАЛЬНЫЙ реестр этого ПК (False),
            # а не значение пакета (True); 0 записей в реестр
            check(win.set_autostart_chk.isChecked() is False,
                  "чекбокс автозапуска = is_enabled() (False), не пакету")
            check(win._settings.autostart_with_windows is False,
                  "поле настроек приведено к реестру")
            check(not c.enable_calls and not c.disable_calls,
                  "ЖЕЛЕЗНОЕ: 0 вызовов autostart.enable/disable при импорте")
            check("управляется локально в Настройках"
                  in win.profile_transfer_status.text(),
                  "статус: автозапуск управляется локально (§6.5)")
            # индикатор закрыт; кнопки разблокированы; трекер сброшен
            check("profile_transfer" not in win._activities,
                  "_activity_finish в обоих финалах импорта")
            check(win.profile_export_btn.isEnabled()
                  and win.profile_import_btn.isEnabled(),
                  "кнопки разблокированы")
            check(win._route_tracker is None and win.route_panel.isHidden(),
                  "трекер сброшен после импорта (§6.4)")
    os.environ["ED_TRADER_USER_DATA"] = str(
        Path(_ROOT_TMP) / "userdata_default")


def test_import_no_cancelled():
    """Пункт 4: «No» в подтверждении — импорт НЕ начинается, профиль цел."""
    from PySide6.QtWidgets import QMessageBox

    profile_a = Path(_ROOT_TMP) / "profile_a4"
    profile_b = Path(_ROOT_TMP) / "profile_b4"
    _make_profile(profile_a)
    _make_profile(profile_b, player_system="Beta Target")
    out_zip = Path(_ROOT_TMP) / "out4.zip"
    with _Ctx() as c:
        win = c.win
        _export_package(c, profile_a, out_zip)
        c._open_result = (str(out_zip), "*.zip")
        c._question_answer = QMessageBox.StandardButton.No
        os.environ["ED_TRADER_USER_DATA"] = str(profile_b)
        before = _dir_snapshot(profile_b)
        win._on_profile_import_clicked()
        ok = _wait_until(lambda: win.profile_transfer_status.text()
                         .startswith("Импорт отменён"), timeout=8.0)
        check(ok, "статус «Импорт отменён — профиль не изменён»: %s"
              % win.profile_transfer_status.text())
        after = _dir_snapshot(profile_b)
        check(before == after,
              "профиль не изменён НИ ОДНИМ байтом при «No»")
        check(not list(profile_b.glob("profile_backup_*")),
              "бэкап при отмене НЕ создан")
        check(len(c.boxes["question"]) == 1,
              "подтверждение спрошено (1 раз)")
    os.environ["ED_TRADER_USER_DATA"] = str(
        Path(_ROOT_TMP) / "userdata_default")


def test_import_broken_package():
    """Пункт 5: битый пакет — отказ ДО касания профиля, модалка мокается."""
    from PySide6.QtWidgets import QMessageBox

    profile_a = Path(_ROOT_TMP) / "profile_a5"
    profile_b = Path(_ROOT_TMP) / "profile_b5"
    _make_profile(profile_a)
    _make_profile(profile_b, player_system="Beta Target")
    out_zip = Path(_ROOT_TMP) / "out5.zip"
    with _Ctx() as c:
        win = c.win
        _export_package(c, profile_a, out_zip)
        # подмена файла внутри пакета → SHA-256 не совпадёт с манифестом
        import zipfile
        with zipfile.ZipFile(out_zip) as zf:
            names = zf.namelist()
            data = {n: zf.read(n) for n in names}
        data["settings.json"] = json.dumps(
            {"player_system": "Подмена"}, ensure_ascii=False
        ).encode("utf-8")
        broken = Path(_ROOT_TMP) / "broken5.zip"
        with zipfile.ZipFile(broken, "w", zipfile.ZIP_DEFLATED) as zf:
            for n, b in data.items():
                zf.writestr(n, b)
        c._open_result = (str(broken), "*.zip")
        c._question_answer = QMessageBox.StandardButton.Yes
        os.environ["ED_TRADER_USER_DATA"] = str(profile_b)
        before = _dir_snapshot(profile_b)
        win._on_profile_import_clicked()
        ok = _wait_until(lambda: len(c.boxes["warning"]) >= 1, timeout=8.0)
        check(ok, "модалка отказа показана (warning)")
        check("не прошёл проверку" in c.boxes["warning"][0][1]
              or "отклонён" in win.profile_transfer_status.text(),
              "сообщение отказа понятное: %s / %s"
              % (c.boxes["warning"][0][1][:160],
                 win.profile_transfer_status.text()))
        after = _dir_snapshot(profile_b)
        check(before == after,
              "битый пакет НЕ изменил профиль ни одним байтом")
        check(not list(profile_b.glob("profile_backup_*")),
              "бэкап при отказе НЕ создан")
        check(len(c.boxes["question"]) == 0,
              "подтверждение НЕ спросилось (отказ ДО подтверждения)")
        check("profile_transfer" not in win._activities,
              "индикатор закрыт в финале ошибки")
        check(win.profile_export_btn.isEnabled()
              and win.profile_import_btn.isEnabled(),
              "кнопки работоспособны после отказа")
    os.environ["ED_TRADER_USER_DATA"] = str(
        Path(_ROOT_TMP) / "userdata_default")


def test_import_busy_and_non_zip():
    """Пункты 7/8: busy — импорт не запускается; не-zip — честная ошибка."""
    with _Ctx() as c:
        win = c.win
        # (а) busy: _region_running=True → диалог НЕ открывается
        win._region_running = True
        win._update_profile_import_enabled()
        check(not win.profile_import_btn.isEnabled(),
              "кнопка импорта недоступна при идущей синхронизации")
        check("дождитесь её окончания" in win.profile_import_btn.toolTip(),
              "busy-тултип: «%s»" % win.profile_import_btn.toolTip())
        c._open_result = (str(Path(_ROOT_TMP) / "never.zip"), "*.zip")
        win._on_profile_import_clicked()
        check(len(c.dialog_calls["open"]) == 0,
              "busy: файл-диалог НЕ открыт (импорт не начинается)")
        check(win.profile_transfer_status.text()
              == "Сейчас идёт синхронизация — дождитесь её окончания и "
                 "повторите импорт.",
              "busy-статус дословный: %s"
              % win.profile_transfer_status.text())
        win._region_running = False
        win._update_profile_import_enabled()
        check(win.profile_import_btn.isEnabled(),
              "после освобождения кнопка снова активна")
        # (б) не-zip файл → «Выберите архив экспорта»
        txt_file = Path(_ROOT_TMP) / "not_archive.txt"
        txt_file.write_text("не архив", encoding="utf-8")
        c._open_result = (str(txt_file), "*.zip")
        win._on_profile_import_clicked()
        check(len(c.dialog_calls["open"]) == 1, "диалог открыт")
        check(len(c.boxes["warning"]) == 1
              and "Выберите архив экспорта" in c.boxes["warning"][0][1],
              "не-zip: «Выберите архив экспорта»: %s"
              % (c.boxes["warning"][0][1][:120] if c.boxes["warning"]
                 else "—"))
        check("Выберите архив экспорта"
              in win.profile_transfer_status.text(),
              "статус содержит «Выберите архив экспорта»")
        check(win.profile_import_btn.isEnabled(),
              "кнопка активна после не-zip отказа")


def test_import_code_no_registry_writes():
    """Пункт 3 (статическая проверка): в коде обработчиков импорта/экспорта
    НЕТ вызовов autostart.enable/disable и импорта winreg (инвариант
    §1а.1: winreg не импортируется в коде записи импорта). Проверка
    AST-ная: реальные вызовы и импорты ловятся, упоминания API в
    документных строках/комментариях — ложное срабатывание, не считается."""
    import ast
    import inspect
    import textwrap

    import app.window as wm

    for name in ("_on_profile_export_clicked", "_on_profile_import_clicked",
                 "_on_profile_transfer_finished", "_confirm_transfer_import",
                 "_start_profile_import", "_apply_profile_import",
                 "_update_profile_import_enabled"):
        src = textwrap.dedent(inspect.getsource(getattr(wm.MainWindow, name)))
        tree = ast.parse(src)
        calls = set()
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func,
                                                        ast.Attribute):
                val = node.func.value
                if isinstance(val, ast.Attribute):
                    calls.add("%s.%s" % (val.attr, node.func.attr))
                elif isinstance(val, ast.Name):
                    calls.add("%s.%s" % (val.id, node.func.attr))
            elif isinstance(node, ast.Import):
                imports.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module)
        check("autostart.enable" not in calls,
              "%s: нет вызова autostart.enable(): %s" % (name, sorted(calls)))
        check("autostart.disable" not in calls,
              "%s: нет вызова autostart.disable(): %s" % (name, sorted(calls)))
        check(not any("winreg" in m for m in imports),
              "%s: winreg не импортируется: %s" % (name, sorted(imports)))
    # модуль переноса (волна д1) — без winreg/autostart (проверка импортов)
    import ast

    tree = ast.parse(
        (ROOT / "app" / "profile_transfer.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    check("winreg" not in imported and "app.autostart" not in imported,
          "profile_transfer: winreg/autostart не импортируются: %s"
          % sorted(imported))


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