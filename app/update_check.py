"""app/update_check.py — самопроверка обновлений (фича F1, пакет 2026-12-29).

Сравнивает версию приложения (app.version_info.APP_VERSION) с JSON-метой
последнего релиза по публичному URL из настройки settings.update_check_url.

Формат меты (publish-скрипт tools/publish/publish_update_meta.py):
    {"version": "1.2.0", "url": "...", "published_at": "...", "notes": "...",
     "app_version": "...", "installer_name": "...", "installer_url": "...",
     "date": "..."}
Читаются оба имени полей (version/app_version, url/installer_url,
published_at/date) — достаточно любого.

АДРЕС ПО УМОЛЧАНИЮ — GitHub Releases API проекта (DEFAULT_UPDATE_CHECK_URL:
.../repos/SeVeRSeVeR/ed-trader-assistant/releases/latest). Формат ответа
GitHub (tag_name/assets/html_url/published_at/body) распознаётся в
parse_meta автоматически; настройка update_check_url переопределяет адрес
(пустая настройка = адрес по умолчанию; effective_update_check_url).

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

# Адрес проверки по умолчанию — GitHub Releases API проекта (публичный
# репозиторий SeVeRSeVeR/ed-trader-assistant, релизы = версии). Настройка
# update_check_url переопределяет его (пустая настройка = адрес по
# умолчанию). Лимит API без токена — 60 запросов/час на IP; при исчерпании
# честное сообщение (см. _fetch_bytes).
DEFAULT_UPDATE_CHECK_URL = (
    "https://api.github.com/repos/SeVeRSeVeR/ed-trader-assistant/"
    "releases/latest")


def effective_update_check_url(configured: str) -> str:
    """Эффективный адрес проверки: настроенный (непустой) ИЛИ адрес по
    умолчанию (GitHub Releases API проекта)."""
    url = str(configured or "").strip()
    return url or DEFAULT_UPDATE_CHECK_URL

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
    # Страница релиза (GitHub html_url; для JSON-меты — пусто): кнопка
    # «Открыть страницу релиза» в результате проверки (фикс 2026-12-29).
    release_page: str | None = None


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


def _iso_date_ru(iso: str) -> str:
    """ISO-дата -> «дд.мм.гггг» (иначе — как есть)."""
    s = str(iso or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return "%s.%s.%s" % (m.group(3), m.group(2), m.group(1))
    return s


def _github_notes_brief(body: str) -> str:
    """Тело GitHub-релиза -> одна короткая строка (первая непустая,
    до 200 символов с многоточием) — полное тело длинное, в окно не годится."""
    text = str(body or "").strip()
    if not text:
        return ""
    first = ""
    for line in text.splitlines():
        s = line.strip().lstrip("#").strip()
        if s:
            first = s
            break
    if len(first) > 200:
        first = first[:197].rstrip() + "…"
    return first


def _parse_github_release(data: dict) -> dict:
    """Формат GitHub Releases API (GET /releases/latest): tag_name ->
    версия (префикс 'v' снят), installer-ассет (.exe) -> ссылка загрузки,
    html_url -> ссылка на релиз, published_at -> «дд.мм.гггг», body ->
    краткая заметка."""
    version = str(data.get("tag_name") or "").strip().lstrip("vV").strip()
    if not version:
        raise UpdateCheckError(
            "в ответе GitHub нет тега версии (tag_name) — релиз незаполнен")
    url = ""
    assets = data.get("assets")
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "").lower()
            if name.endswith(".exe"):
                url = _meta_field(asset, "browser_download_url")
                break
    if not url:
        url = _meta_field(data, "html_url")
    return {
        "version": version,
        "url": url,
        "published_at": _iso_date_ru(_meta_field(data, "published_at")),
        "notes": _github_notes_brief(data.get("body") or ""),
        "release_page": _meta_field(data, "html_url"),
    }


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
    # Формат GitHub Releases API (tag_name + assets) — публичные релизы
    # проекта вместо отдельного JSON-файла меты.
    if isinstance(data.get("tag_name"), str) and data["tag_name"].strip():
        return _parse_github_release(data)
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
        "release_page": "",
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
        # GitHub API без токена: 60 запросов/час на IP — 403/429 при
        # исчерпании лимита это НЕ «ошибка сервера».
        if "api.github.com" in (url or "").lower() and exc.code in (403, 429):
            raise UpdateCheckError(
                "GitHub ограничил частоту запросов (лимит без токена — 60 в "
                "час) — повторите проверку позже") from exc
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
        notes=meta["notes"] or None,
        release_page=meta.get("release_page") or None)