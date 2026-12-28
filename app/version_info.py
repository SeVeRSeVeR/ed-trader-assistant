"""app/version_info.py — версия приложения, список изменений и метка сборки.

APP_VERSION держится синхронно с tools/build/installer/EDTraderAssistant.iss
(#define MyAppVersion) — при смене версии править оба файла. Вкладка
«Помощь» показывает APP_VERSION и RELEASE_NOTES (последняя версия —
первой).

Метка сборки BUILD_INFO (вердикт 03 §8.6, этап 04):
- compute_sources_sha256() — детерминированный SHA-256 исходников сборки
  (список BUILD_SOURCES); ЕДИНАЯ общая реализация, её импортирует
  tools/build/make_dist.py при записи BUILD_INFO.json;
- read_build_info() — чистое чтение BUILD_INFO.json (в рантайме — НИКАКИХ
  сеть/subprocess/git), всегда возвращает dict с явным признаком отсутствия.
Модуль НЕ импортирует Qt — только hashlib/json/pathlib (+ app.paths для
пути маркера по умолчанию).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

APP_VERSION = "1.0.0"

# Исходники сборки для sources_sha256 (вердикт 03 §8.6 Б). ФИКСИРОВАННЫЙ
# порядок; расширение списка — только явной правкой этой константы с bump
# format_version в BUILD_INFO.json.
BUILD_SOURCES = ("app/window.py", "app/trade_engine.py")

BUILD_MARKER_NAME = "BUILD_INFO.json"

# (версия, дата, [пункты]) — пользовательский язык, без внутреннего жаргона
# и ссылок на внутренние документы.
RELEASE_NOTES = [
    ("1.0.0", "28.12.2026", [
        "Закрытие окна сворачивает помощника в системный трей "
        "(переключатель в «Настройках», по умолчанию включено).",
        "Запуск вместе с Windows — переключатель в «Настройках», "
        "по умолчанию выключено.",
        "Уведомление в трее, когда долгий поиск завершён.",
        "Двойной клик по значку трея возвращает окно.",
        "Индикатор прогресса в нижнем статус-баре с оценкой времени "
        "для всех длительных операций (синхронизации, поиск, пересчёт).",
        "Полоса прогресса и статус на вкладке «Синхронизация».",
        "Синхронизации работают тихо — без лишних консольных окон.",
        "Причина ошибки синхронизации видна в колонке «Детали».",
        "Исправлен статус «База данных: ошибка» после синхронизаций.",
        "Выбор брони корпуса на вкладке «Оснащение (фит)»: комбо «Тип брони "
        "корпуса» с EN-названиями из локального каталога; «не выбрана» — "
        "голый корпус (прежнее поведение расчёта).",
        "Выбранная броня учитывается в массе фита и дальности прыжка (масса "
        "добавляется один раз); итоговая броня показывается с источником "
        "формулы (EDCD/coriolis Calculations.js, сверка 2026-12-29; игровая "
        "сверка не выполнена).",
        "Теплоёмкость корпуса показана как условная единица из данных "
        "Coriolis (локальный каталог EDCD/coriolis-data); физические "
        "единицы и модель нагрева не подтверждены.",
        "В «Маршруте поездок» добавлена оговорка: дальность прыжка — оценка "
        "по голому корпусу, броня не учтена.",
        "Быстрый фильтр по товару в таблицах результатов: Ctrl+F — фокус в "
        "поле фильтра, Esc — очистить; показывается счётчик «Показано X из "
        "Y», сам поиск при этом не перезапускается.",
        "Авто-синхронизация региона по расписанию — переключатель в "
        "«Настройках» (по умолчанию выключена); работает, пока программа "
        "запущена, в том числе свёрнутой в трей.",
        "Трекер активного маршрута: правый клик по строке таблицы "
        "результатов → «Взять маршрут в работу» — программа ведёт "
        "фактические покупки и продажи по журналу игры, без сети.",
        "Перенос настроек и кэша между компьютерами: кнопки «Экспорт "
        "настроек и кэша…» и «Импорт настроек и кэша…» в «Настройках»; "
        "перед импортом создаётся резервная копия текущего профиля.",
        "Тема «32. О программе» показывает метку сборки: коммит и время "
        "сборки программы.",
        "Уведомления о завершении долгого поиска уточнены: приходят и в "
        "офлайн-режиме, и только для последнего запущенного поиска.",
        "Синхронизация стала честнее: сбой модуля больше не выдаётся за "
        "успех, а причина ошибки видна в «Деталях» вкладки "
        "«Синхронизация» одной понятной строкой.",
        "Кнопка «Быстро обновить цены (у якоря)» на вкладке "
        "«Синхронизация» — ручное быстрое обновление лучших предложений "
        "рядом с текущей точкой; в режиме «Только сохранённые данные» "
        "все кнопки с сетью заблокированы.",
        "Кнопка «Собрать диагностику…» на вкладке «Синхронизация» "
        "сохраняет архив с логами и состоянием в выбранную папку — "
        "перешлите его при обращении; архив никуда сам не отправляется.",
        "Настройки имеют резервную копию settings.json.bak: при "
        "повреждении основного файла программа восстанавливает "
        "последние сохранённые настройки и спокойно сообщает об этом.",
        "Возраст цен показан честно: подсказки разделяют «время снимка "
        "данных» и «время синхронизации», баннер экономики указывает "
        "дату снимка цен.",
        "Оверлей поверх игры: небольшое окно с маршрутом, планом, балансом, "
        "топливом и позицией показывается поверх игрового окна. Включается "
        "галочкой «Показывать оверлей поверх игры» в «Настройках» или пунктом "
        "«Показать оверлей» в меню трея; при запуске программы всегда выключен. "
        "Скрыть: пункт «Скрыть оверлей» в трее, кнопка «×» на оверлее или "
        "галочка в «Настройках».",
        "Настройки оверлея: прозрачность подложки (0–25 %), размер шрифта "
        "(80–150 %), перетаскивание за заголовок с запоминанием позиции, режим "
        "«Пропускать клики мыши сквозь оверлей» и переключатели строк (маршрут, "
        "статус и позиция, трюм, возраст цен).",
        "Оверлей показывает только локальные данные программы с честным "
        "возрастом («N назад», «снимок Status.json», дата снимка цен) и сам "
        "без сети; в полноэкранном монопольном режиме игры оверлей может быть "
        "не виден — переключите игру в Borderless или Windowed (Options → "
        "Graphics → Display), подробности — в «Помощи», тема «Оверлей поверх "
        "игры».",
    ]),
]


def compute_sources_sha256(repo_root: Path) -> str:
    """Детерминированный SHA-256 исходников сборки (вердикт 03 §8.6 Б, дословно):

        sources_sha256 =
          sha256(
            b"app/window.py:"       + sha256(window.py bytes).hexdigest()      + b"\\n" +
            b"app/trade_engine.py:" + sha256(trade_engine.py bytes).hexdigest() + b"\\n"
          ).hexdigest()

    Обобщено по BUILD_SOURCES с идентичной раскладкой байт: на каждый файл
    «<rel-путь>:» + hex-дайджест SHA-256 содержимого (строчные) + "\\n";
    конкатенация хешируется один раз. Файл отсутствует в дереве сборки →
    FileNotFoundError (make_dist.py падает явно).
    """
    outer = hashlib.sha256()
    for rel in BUILD_SOURCES:
        data = (Path(repo_root) / rel).read_bytes()
        outer.update(rel.encode("ascii") + b":")
        outer.update(hashlib.sha256(data).hexdigest().encode("ascii"))
        outer.update(b"\n")
    return outer.hexdigest()


def _marker_path(path: str | Path | None) -> Path:
    """Путь к BUILD_INFO.json: явный параметр (файл или каталог) либо
    project_root()/BUILD_INFO.json (frozen — каталог exe, там маркер лежит;
    исходники — корень репозитория, там маркера обычно НЕТ → честный
    результат «отсутствует»)."""
    if path is not None:
        p = Path(path)
        if p.is_dir():
            return p / BUILD_MARKER_NAME
        return p
    from app.paths import project_root  # в app.paths нет Qt
    return project_root() / BUILD_MARKER_NAME


def read_build_info(path: str | Path | None = None) -> dict:
    """Чистое чтение маркера сборки (вердикт 03 §8.6 Г). Контракт: ВСЕГДА
    dict, НИКОГДА не бросает исключений; рантайм-запреты: НИКАКИХ
    сеть/subprocess/git — только чтение файла.

    - успех: {"present": True, "format_version": int, "git_head": str,
      "built_at_utc": str, "sources_sha256": str, "git_error": None | str};
    - неудача: {"present": False, "reason": <enum>}, где reason ∈
      "file_missing" | "unreadable" | "invalid_json" | "not_a_dict" |
      "wrong_types" (ASCII-enum — используется в строке лога BUILD_INFO:).
    "wrong_types" — любой обязательный ключ отсутствует или имеет неверный
    тип (format_version не int, git_head/built_at_utc/sources_sha256 не str);
    git_error необязателен (присутствует только при сбое git).
    """
    try:
        p = _marker_path(path)
    except Exception:  # контракт «никогда не бросает» — даже сбой пути
        return {"present": False, "reason": "unreadable"}
    try:
        raw = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"present": False, "reason": "file_missing"}
    except UnicodeDecodeError:
        # битый UTF-8 — контент не читается как JSON
        return {"present": False, "reason": "invalid_json"}
    except OSError:
        return {"present": False, "reason": "unreadable"}
    try:
        data = json.loads(raw)  # json.JSONDecodeError — подкласс ValueError
    except ValueError:
        return {"present": False, "reason": "invalid_json"}
    if not isinstance(data, dict):
        return {"present": False, "reason": "not_a_dict"}
    for key in ("format_version", "git_head", "built_at_utc", "sources_sha256"):
        if key not in data:
            return {"present": False, "reason": "wrong_types"}
    fv = data["format_version"]
    if isinstance(fv, bool) or not isinstance(fv, int):
        return {"present": False, "reason": "wrong_types"}
    for key in ("git_head", "built_at_utc", "sources_sha256"):
        if not isinstance(data[key], str):
            return {"present": False, "reason": "wrong_types"}
    git_error = data.get("git_error")
    if git_error is not None and not isinstance(git_error, str):
        return {"present": False, "reason": "wrong_types"}
    return {
        "present": True,
        "format_version": fv,
        "git_head": data["git_head"],
        "built_at_utc": data["built_at_utc"],
        "sources_sha256": data["sources_sha256"],
        "git_error": git_error,
    }