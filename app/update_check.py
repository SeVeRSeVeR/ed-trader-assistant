"""app/update_check.py — самопроверка обновлений (фича F1, пакет 2026-12-29).

Сравнивает версию приложения (app.version_info.APP_VERSION) с JSON-метой
последнего релиза по публичному URL из настройки settings.update_check_url.

Формат меты (publish-скрипт tools/publish/publish_update_meta.py):
    {"version": "1.2.0", "url": "...", "published_at": "...", "notes": "...",
     "app_version": "...", "installer_name": "...", "installer_url": "...",
     "date": "..."}
Читаются оба имени полей (version/app_version, url/installer_url,
published_at/date) — достаточно любого.

Сетевой доступ — ДВУХШАГОВЫЙ для ссылок 1drv.ms (исследование
_expert_reports/feat-f1-url-research.md: одношагового анонимного прямого URL
личного OneDrive нет; рабочий поток — 1drv.ms + cookie jar -> OpenBinaryStream
по GUID, эндпоинт НЕОФИЦИАЛЬНЫЙ) и ОДНОШАГОВЫЙ (обычный GET) для любых других
URL (gist и т.п.). Приложение обязано мягко деградировать: любая сетевая
ошибка/изменившаяся структура -> честное сообщение по-русски, БЕЗ трейсбека.

Модуль НЕ импортирует Qt; сеть — только stdlib urllib с таймаутом.
"""
from __future__ import annotations

import http.cookiejar
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

DEFAULT_TIMEOUT_S = 20.0

# UA браузера — OneDrive/1drv.ms отдают гостевые куки только «браузерным»
# запросам (исследование RESEARCH-F1 §6).
_USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

STATUS_NOT_CONFIGURED = "not_configured"
STATUS_OK = "ok"
STATUS_ERROR = "error"

# UX-29 N4 (UX-1 §1, UX-2 Р-1.1): в пользовательском сообщении — без
# репозиторных путей и сырых переменных (%LOCALAPPDATA%, tools/publish,
# settings.json); полная инструкция — в теме «37. Проверка обновлений».
NOT_CONFIGURED_MESSAGE = (
    "Адрес проверок обновлений не настроен — программа не может проверить "
    "наличие новой версии.\n\n"
    "Как задать адрес — пошагово в теме «37. Проверка обновлений» (вкладка "
    "«Помощь»): там описано, где взять ссылку и в каком файле её указать. "
    "Пустой адрес = проверка выключена.\n\n"
    "Сейчас установлена версия %s — она работает офлайн, проверка обновлений "
    "на остальные функции не влияет."
)


class UpdateCheckError(Exception):
    """Сбой проверки с ЧЕЛОВОВАЧЬИМ сообщением (без трейсбека наружу)."""


@dataclass(frozen=True)
class UpdateCheckResult:
    """Итог проверки: status + готовое сообщение для пользователя."""
    status: str                       # not_configured | ok | error
    message: str
    update_available: bool | None = None
    latest_version: str | None = None
    current_version: str | None = None
    download_url: str | None = None
    published_at: str | None = None
    notes: str | None = None


def parse_version(text) -> tuple[int, ...] | None:
    """«1.2.0» -> (1, 2, 0). Пусто/мусор -> None (сравнение невозможно)."""
    s = str(text or "").strip().lstrip("vV")
    if not s:
        return None
    parts = []
    for chunk in s.split("."):
        chunk = chunk.strip()
        if not chunk.isdigit():
            return None
        parts.append(int(chunk))
    return tuple(parts) if parts else None


def _meta_field(meta: dict, *keys) -> str:
    for key in keys:
        value = meta.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def parse_meta(raw: bytes | str) -> dict:
    """JSON-мета -> нормализованный dict {version, url, published_at, notes}.

    Битый JSON / не-объект / отсутствие версии -> ValueError с русским
    текстом (наружу из check_for_updates превращается в сообщение)."""
    try:
        if isinstance(raw, bytes):
            text = raw.decode("utf-8", errors="replace")
        else:
            text = raw
        data = json.loads(text)
    except (ValueError, UnicodeDecodeError) as exc:
        raise UpdateCheckError(
            "полученные данные не являются корректным JSON (%s)" % exc) from exc
    if not isinstance(data, dict):
        raise UpdateCheckError(
            "ожидался JSON-объект с полем version, получен другой формат")
    version = _meta_field(data, "version", "app_version")
    if not version:
        raise UpdateCheckError(
            "в JSON-мете нет поля version (или app_version) — мета релиза "
            "незаполнена")
    return {
        "version": version,
        "url": _meta_field(data, "url", "installer_url"),
        "published_at": _meta_field(data, "published_at", "date"),
        "notes": _meta_field(data, "notes"),
    }


def _make_opener():
    """Opener urllib с cookie jar и браузерным UA (двухшаговый поток 1drv.ms
    по исследованию RESEARCH-F1: гостевые куки получает шаг 1)."""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = [("User-Agent", _USER_AGENT)]
    return opener


# itemid расшаренного файла в редиректах 1drv.ms: <cid>!s<32hex>
# (URL-энкодинг: %21 = '!') — RESEARCH-F1 §1/§6.
_ITEMID_RE = re.compile(r"(?:id=|resid=)([0-9A-Fa-f]{16,32})%21[sS]([0-9a-fA-F]{32})")


def _itemid_to_guid(hex32: str) -> str:
    h = hex32.lower()
    return "%s-%s-%s-%s-%s" % (h[0:8], h[8:12], h[12:16], h[16:20], h[20:32])


def _fetch_bytes(url: str, timeout: float, opener=None) -> bytes:
    """Один GET с таймаутом; HTTP-ошибки/таймауты -> UpdateCheckError."""
    opener = opener or _make_opener()
    try:
        with opener.open(url, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        raise UpdateCheckError(
            "сервер ответил HTTP %s (%s)" % (exc.code, exc.reason)) from exc
    except urllib.error.URLError as exc:
        raise UpdateCheckError(
            "сеть недоступна или сервер не отвечает (%s)"
            % getattr(exc, "reason", exc)) from exc
    except (TimeoutError, OSError) as exc:
        raise UpdateCheckError("превышен таймаут запроса (%.0f с)" % timeout) \
            from exc


def fetch_meta_1drv(url: str, timeout: float, opener=None) -> dict:
    """Двухшаговый поток личного OneDrive (RESEARCH-F1):
    шаг 1 — GET 1drv.ms-ссылки с cookie jar (редиректы выдают гостевые куки и
    itemid в final URL); шаг 2 — OpenBinaryStream по GUID с теми же куками.
    Эндпоинт НЕОФИЦИАЛЬНЫЙ: при его изменении деградация в честное сообщение.
    """
    opener = opener or _make_opener()
    try:
        with opener.open(url, timeout=timeout) as resp:
            final_url = resp.geturl()
    except urllib.error.HTTPError as exc:
        raise UpdateCheckError(
            "ссылка на файл не открылась: HTTP %s" % exc.code) from exc
    except urllib.error.URLError as exc:
        raise UpdateCheckError(
            "сеть недоступна при открытии ссылки (%s)"
            % getattr(exc, "reason", exc)) from exc
    except (TimeoutError, OSError) as exc:
        raise UpdateCheckError("превышен таймаут запроса ссылки") from exc
    match = _ITEMID_RE.search(final_url or "")
    if not match:
        raise UpdateCheckError(
            "не удалось определить файл по ссылке OneDrive — ссылка могла "
            "изменить или истечь (обновьте адрес проверок)")
    guid = _itemid_to_guid(match.group(2))
    # cid из itemid — первый блок до '!' в plain-виде; в URL он percent-
    # закодирован как часть id=; берём из match.group(1)
    cid = match.group(1).lower()
    api_url = ("https://onedrive.live.com/personal/%s/_api/web/"
               "GetFileById(guid'%s')/OpenBinaryStream" % (cid, guid))
    body = _fetch_bytes(api_url, timeout, opener=opener)
    return parse_meta(body)


def fetch_meta(url: str, timeout: float = DEFAULT_TIMEOUT_S,
               opener=None) -> dict:
    """Мета релиза по URL: 1drv.ms -> двухшаговый поток, иначе прямой GET."""
    url = (url or "").strip()
    if not url:
        raise UpdateCheckError("адрес не задан")
    if "1drv.ms" in url.lower():
        return fetch_meta_1drv(url, timeout, opener=opener)
    body = _fetch_bytes(url, timeout, opener=opener)
    return parse_meta(body)


def check_for_updates(url: str, current_version: str,
                      timeout: float = DEFAULT_TIMEOUT_S,
                      opener=None) -> UpdateCheckResult:
    """Полная проверка: мета + сравнение с APP_VERSION. НИКОГДА не бросает —
    любой сбой превращается в status=error с честным сообщением."""
    from app.version_info import APP_VERSION
    current = current_version or APP_VERSION
    url = (url or "").strip()
    if not url:
        return UpdateCheckResult(
            status=STATUS_NOT_CONFIGURED,
            message=NOT_CONFIGURED_MESSAGE % current,
            update_available=None, current_version=current)
    try:
        meta = fetch_meta(url, timeout, opener=opener)
    except UpdateCheckError as exc:
        return UpdateCheckResult(
            status=STATUS_ERROR,
            message=("Не удалось проверить обновления: %s. Программа работает "
                     "дальше как обычно (проверка ничего не ломает)." % exc),
            update_available=None, current_version=current,
            download_url=url or None)
    except Exception as exc:  # noqa: BLE001 — мягкая деградация, без трейсбека
        return UpdateCheckResult(
            status=STATUS_ERROR,
            message=("Не удалось проверить обновления: %s. Программа работает "
                     "дальше как обычно." % exc),
            update_available=None, current_version=current,
            download_url=url or None)
    latest = meta["version"]
    latest_t = parse_version(latest)
    current_t = parse_version(current)
    if latest_t is not None and current_t is not None:
        available = latest_t > current_t
    else:
        available = latest != current
    lines = []
    if available:
        lines.append("Доступна новая версия %s (у вас %s)." % (latest, current))
    elif latest == current:
        lines.append("У вас актуальная версия %s — обновляться не нужно."
                     % current)
    else:
        lines.append("Новее не найдено: на сервере версия %s, у вас %s."
                     % (latest, current))
    if meta["published_at"]:
        lines.append("Дата публикации: %s." % meta["published_at"])
    if meta["url"]:
        lines.append("Ссылка на релиз: %s" % meta["url"])
    if meta["notes"]:
        lines.append("Примечание: %s" % meta["notes"])
    return UpdateCheckResult(
        status=STATUS_OK, message="\n".join(lines),
        update_available=available, latest_version=latest,
        current_version=current, download_url=meta["url"] or None,
        published_at=meta["published_at"] or None,
        notes=meta["notes"] or None)