"""app/tests/test_update_check_github.py — проверка обновлений по GitHub
(фикс 2026-12-29): адрес по умолчанию — GitHub Releases API проекта,
формат ответа GitHub (tag_name/assets/html_url) распознаётся parse_meta
автоматически.

Покрытие:
  (1) parse_meta: формат GitHub (тег + .exe-ассет + тело + дата), GitHub
      без .exe-ассета (ссылка = html_url), пустой tag_name -> ошибка;
      прежний JSON-формат меты не сломан;
  (2) effective_update_check_url: пустая/пробельная настройка -> адрес по
      умолчанию, непустая -> она;
  (3) check_for_updates с МОКами сети (offline): новая версия доступна /
      версия актуальна / лимит GitHub (HTTP 403 на api.github.com) /
      сеть недоступна — статусы и честные сообщения, без трейсбеков;
  (4) форматирование даты («дд.мм.гггг») и краткой заметки (первая строка,
      <=200 символов с многоточием).

Живого сети в тестах НЕТ: все ответы мокаются. Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_update_check_github.py
"""
from __future__ import annotations

import json
import sys
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        raise AssertionError(msg)


def _gh_release(tag="v1.6.0", with_exe=True, body="# Заголовок\n\nТело "
                "релиза — описание изменений.",
                published="2026-12-30T10:00:00Z"):
    assets = []
    if with_exe:
        assets.append({
            "name": "EDTraderAssistant-Setup-1.6.0.exe",
            "browser_download_url":
                "https://github.com/SeVeRSeVeR/ed-trader-assistant/"
                "releases/download/v1.6.0/EDTraderAssistant-Setup-1.6.0.exe"})
    return {
        "tag_name": tag,
        "html_url": "https://github.com/SeVeRSeVeR/ed-trader-assistant/"
                    "releases/tag/v1.6.0",
        "published_at": published,
        "body": body,
        "assets": assets,
    }


# ------------------------------------------------------- (1) parse_meta

def test_parse_meta_github():
    from app.update_check import parse_meta
    meta = parse_meta(json.dumps(_gh_release()))
    check(meta["version"] == "1.6.0", "префикс 'v' снят: %r" % meta["version"])
    check(meta["url"].endswith("EDTraderAssistant-Setup-1.6.0.exe"),
          "ссылка — .exe-ассет: %r" % meta["url"])
    check(meta["published_at"] == "30.12.2026",
          "дата «дд.мм.гггг»: %r" % meta["published_at"])
    check(meta["notes"].startswith("Заголовок"),
          "заметка — первая непустая строка без '#': %r" % meta["notes"])


def test_parse_meta_github_without_exe():
    from app.update_check import parse_meta
    meta = parse_meta(json.dumps(_gh_release(with_exe=False)))
    check("releases/tag/" in meta["url"],
          "без .exe-ассета ссылка = html_url: %r" % meta["url"])


def test_parse_meta_github_empty_tag():
    from app.update_check import parse_meta, UpdateCheckError
    try:
        parse_meta(json.dumps(_gh_release(tag="  ")))
        check(False, "пустой tag_name должен быть ошибкой")
    except UpdateCheckError:
        check(True, "пустой tag_name -> UpdateCheckError")


def test_parse_meta_legacy_format():
    from app.update_check import parse_meta
    legacy = {"version": "1.2.0", "installer_url": "https://example/x.exe",
              "date": "29.12.2026", "notes": "мета"}
    meta = parse_meta(json.dumps(legacy))
    check(meta["version"] == "1.2.0" and meta["url"] == "https://example/x.exe"
          and meta["published_at"] == "29.12.2026",
          "прежний формат не сломан: %r" % meta)


# --------------------------------------------- (2) effective URL

def test_effective_update_check_url():
    from app.update_check import (DEFAULT_UPDATE_CHECK_URL,
                                  effective_update_check_url)
    check(effective_update_check_url("") == DEFAULT_UPDATE_CHECK_URL,
          "пустая настройка -> адрес по умолчанию")
    check(effective_update_check_url("   ") == DEFAULT_UPDATE_CHECK_URL,
          "пробелы -> адрес по умолчанию")
    check(effective_update_check_url("https://example/meta.json")
          == "https://example/meta.json", "свой адрес сохранён")
    check("api.github.com" in DEFAULT_UPDATE_CHECK_URL
          and "releases/latest" in DEFAULT_UPDATE_CHECK_URL,
          "адрес по умолчанию — Releases API проекта")


# ------------------------------------- (3) check_for_updates (мок сети)

def test_check_update_available():
    from app import update_check as uc
    payload = json.dumps(_gh_release(tag="v9.0.0")).encode("utf-8")
    with mock.patch.object(uc, "_fetch_bytes",
                           lambda url, timeout, opener=None: payload):
        res = uc.check_for_updates(uc.DEFAULT_UPDATE_CHECK_URL, "1.5.0")
    check(res.status == uc.STATUS_OK, "status ok: %r" % res)
    check(res.update_available is True, "новая версия доступна")
    check("9.0.0" in res.message and "1.5.0" in res.message,
          "сообщение о новой версии: %r" % res.message)
    check(res.download_url and res.download_url.endswith(".exe"),
          "ссылка загрузки — .exe: %r" % res.download_url)


def test_check_up_to_date():
    from app import update_check as uc
    payload = json.dumps(_gh_release(tag="v1.5.0")).encode("utf-8")
    with mock.patch.object(uc, "_fetch_bytes",
                           lambda url, timeout, opener=None: payload):
        res = uc.check_for_updates(uc.DEFAULT_UPDATE_CHECK_URL, "1.5.0")
    check(res.status == uc.STATUS_OK and res.update_available is False,
          "актуальная версия: %r" % res)
    check("актуальная версия" in res.message, "сообщение: %r" % res.message)


def test_check_github_rate_limit_message():
    """HTTP 403/429 на api.github.com — «лимит запросов», а не «ошибка
    сервера»."""
    from app import update_check as uc

    class _Opener403:
        def open(self, url, timeout=None):
            raise urllib.error.HTTPError(url, 403, "rate limited", {}, None)

    res = uc.check_for_updates(uc.DEFAULT_UPDATE_CHECK_URL, "1.5.0",
                               opener=_Opener403())
    check(res.status == uc.STATUS_ERROR, "status error: %r" % res)
    check("лимит" in res.message.lower() or "ограничил" in res.message,
          "честное сообщение про лимит GitHub: %r" % res.message)
    check("Traceback" not in res.message, "без трейсбека в сообщении")


def test_check_network_error_message():
    from app import update_check as uc

    class _OpenerDown:
        def open(self, url, timeout=None):
            raise urllib.error.URLError("connection refused")

    res = uc.check_for_updates(uc.DEFAULT_UPDATE_CHECK_URL, "1.5.0",
                               opener=_OpenerDown())
    check(res.status == uc.STATUS_ERROR, "status error: %r" % res)
    check("сеть недоступна" in res.message,
          "сообщение про сеть: %r" % res.message)


# ------------------------------------------------ (4) форматирование

def test_formatting_helpers():
    from app.update_check import _github_notes_brief, _iso_date_ru
    check(_iso_date_ru("2026-12-29T13:02:42Z") == "29.12.2026",
          "ISO -> дд.мм.гггг")
    check(_iso_date_ru("мусор") == "мусор", "нераспознанная дата как есть")
    long_body = "первая строка " + "х" * 300
    brief = _github_notes_brief(long_body)
    check(len(brief) <= 201 and brief.endswith("…"),
          "длинная заметка обрезана с многоточием (len=%d)" % len(brief))
    check(_github_notes_brief("") == "", "пустое тело -> пустая заметка")


try:  # pytest-запуск
    import pytest

    @pytest.fixture(autouse=True)
    def _noop():
        pass
except ImportError:
    pass


def main() -> int:
    test_parse_meta_github()
    test_parse_meta_github_without_exe()
    test_parse_meta_github_empty_tag()
    test_parse_meta_legacy_format()
    test_effective_update_check_url()
    test_check_update_available()
    test_check_up_to_date()
    test_check_github_rate_limit_message()
    test_check_network_error_message()
    test_formatting_helpers()
    print("OK test_update_check_github: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())