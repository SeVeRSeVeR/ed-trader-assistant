"""Тесты самопроверки обновлений (фича F1, пакет 2026-12-29).

app/update_check.py на МОК-ответах (сеть НЕ трогается — opener подменяется):
  1) пустой URL -> статус not_configured + честное сообщение «не настроен»;
  2) та же версия -> ok, update_available False, «актуальная»;
  3) новая версия -> update_available True, сообщение со ссылкой;
  4) сетевая ошибка / таймаут / HTTP-ошибка -> status=error, сообщение по-русски,
     БЕЗ трейсбека;
  5) битый JSON / не-объект / мета без version -> status=error;
  6) двухшаговый поток 1drv.ms: cookie-jar opener -> itemid из final URL ->
     GUID в OpenBinaryStream (формат из RESEARCH-F1);
  7) parse_version/parse_meta — юнит-проверки (алиасы app_version/date/url).

Запуск из корня проекта:
    python app/tests/test_update_check.py
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import urllib.error
from pathlib import Path

_UD = tempfile.mkdtemp(prefix="ed_updcheck_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


class FakeResponse:
    def __init__(self, body: bytes, final_url: str):
        self._body = body
        self._url = final_url

    def read(self):
        return self._body

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener:
    """Opener-мок: список (подстрока URL -> тело или исключение)."""

    def __init__(self, routes):
        self.routes = routes          # list[(substr, bytes | Exception)]
        self.calls = []               # все URL, по которым ходили

    def open(self, url, timeout=None):
        self.calls.append(url)
        for substr, value in self.routes:
            if substr in url:
                if isinstance(value, Exception):
                    raise value
                return FakeResponse(value, url)
        raise AssertionError("неожиданный URL: %s" % url)


def _json_meta(version, url="https://example.com/rel", **extra):
    meta = {"version": version, "url": url,
            "published_at": "2026-12-29T00:00:00Z"}
    meta.update(extra)
    return json.dumps(meta, ensure_ascii=False).encode("utf-8")


def test_not_configured():
    from app.update_check import (STATUS_NOT_CONFIGURED,
                                  check_for_updates)
    res = check_for_updates("", "1.1.0")
    check(res.status == STATUS_NOT_CONFIGURED, "пустой URL -> not_configured")
    check("не настроен" in res.message, "сообщение «не настроен»: %s"
          % res.message[:80])
    # UX-29 N4: в popup — отсылка к теме 37, без репозиторных путей/жаргона.
    check("37. Проверка обновлений" in res.message,
          "сообщение отправляет за инструкцией в тему 37")
    check("LOCALAPPDATA" not in res.message
          and "tools/publish" not in res.message
          and "settings.json" not in res.message,
          "сообщение без внутреннего жаргона (пути/файлы)")
    check("1.1.0" in res.message, "сообщение называет текущую версию")


def test_same_version():
    from app.update_check import STATUS_OK, check_for_updates
    opener = FakeOpener([("example.com", _json_meta("1.1.0"))])
    res = check_for_updates("https://example.com/latest.json", "1.1.0",
                            opener=opener)
    check(res.status == STATUS_OK, "успех: %s / %s" % (res.status, res.message))
    check(res.update_available is False, "та же версия — не обновление")
    check("актуальная" in res.message, "«актуальная версия»: %s" % res.message)


def test_newer_version():
    from app.update_check import STATUS_OK, check_for_updates
    body = _json_meta("9.9.9", url="https://example.com/setup.exe",
                      notes="uluchsheniya")
    opener = FakeOpener([("example.com", body)])
    res = check_for_updates("https://example.com/latest.json", "1.1.0",
                            opener=opener)
    check(res.status == STATUS_OK, "успех")
    check(res.update_available is True, "9.9.9 > 1.1.0 -> обновление")
    check("9.9.9" in res.message and "1.1.0" in res.message,
          "сообщение называет обе версии: %s" % res.message)
    check("https://example.com/setup.exe" in res.message,
          "сообщение содержит ссылку")
    check(res.download_url == "https://example.com/setup.exe",
          "download_url в результате")


def test_older_on_server_is_not_update():
    from app.update_check import check_for_updates
    opener = FakeOpener([("example.com", _json_meta("0.9.0"))])
    res = check_for_updates("https://example.com/latest.json", "1.1.0",
                            opener=opener)
    check(res.status == "ok" and res.update_available is False,
          "версия сервера НИЖЕ — «обновления нет»")
    check("Новее не найдено" in res.message,
          "честный текст про версию на сервере: %s" % res.message)


def test_network_error_graceful():
    from app.update_check import STATUS_ERROR, check_for_updates
    err = urllib.error.URLError("нет сети")
    opener = FakeOpener([("example.com", err)])
    res = check_for_updates("https://example.com/latest.json", "1.1.0",
                            opener=opener)
    check(res.status == STATUS_ERROR, "сетевая ошибка -> status=error")
    check("Не удалось проверить обновления" in res.message,
          "честное сообщение: %s" % res.message[:100])
    check("Traceback" not in res.message and len(res.message) < 500,
          "без трейсбека, сообщение короткое (%d симв.)" % len(res.message))
    to = FakeOpener([("example.com", TimeoutError())])
    res2 = check_for_updates("https://example.com/latest.json", "1.1.0",
                             opener=to)
    check(res2.status == STATUS_ERROR and "таймаут" in res2.message.lower(),
          "таймаут -> error с «таймаут»: %s" % res2.message[:100])


def test_broken_meta():
    from app.update_check import STATUS_ERROR, check_for_updates
    cases = [
        (b"{\xcf\xfe not json", "битый JSON"),
        (json.dumps([1, 2]).encode(), "не-объект"),
        (json.dumps({"url": "https://x"}).encode(), "мета без version"),
    ]
    for body, why in cases:
        opener = FakeOpener([("example.com", body)])
        res = check_for_updates("https://example.com/latest.json", "1.1.0",
                                opener=opener)
        check(res.status == STATUS_ERROR,
              "%s -> status=error" % why)
        check("Traceback" not in res.message, "%s: без трейсбека" % why)


def test_1drv_two_step_flow():
    from app.update_check import STATUS_OK, check_for_updates
    cid = "347E4913371B03EB"
    hex32 = "b88f50fa51114b7d95f0e372273f91ea"
    final_url = ("https://onedrive.live.com/:t:/g/personal/%s?cid=%s"
                 "&resid=%s%%21s%s&redeem=abc" % (cid.lower(), cid.lower(),
                                                  cid, hex32))
    body = _json_meta("2.0.0")

    class TwoStepOpener:
        def __init__(self):
            self.calls = []

        def open(self, url, timeout=None):
            self.calls.append(url)
            if "1drv.ms" in url:
                return FakeResponse(b"<html>spa</html>", final_url)
            return FakeResponse(body, url)

    opener = TwoStepOpener()
    res = check_for_updates("https://1drv.ms/t/c/xyz/latest", "1.1.0",
                            opener=opener)
    check(len(opener.calls) == 2, "два шага: %s" % opener.calls)
    api = opener.calls[1]
    check("onedrive.live.com/personal/%s/_api/web/GetFileById" % cid.lower()
          in api, "API-URL с cid: %s" % api)
    check("guid'b88f50fa-5111-4b7d-95f0-e372273f91ea'" in api,
          "itemid -> GUID 8-4-4-4-12: %s" % api)
    check("OpenBinaryStream" in api, "эндпоинт OpenBinaryStream")
    check(res.status == STATUS_OK and res.update_available is True,
          "мета прочитана из потока: %s" % res.message[:80])


def test_1drv_no_itemid():
    from app.update_check import STATUS_ERROR, check_for_updates

    class NoItemOpener:
        def open(self, url, timeout=None):
            return FakeResponse(b"<html>", "https://onedrive.live.com/x")

    res = check_for_updates("https://1drv.ms/t/c/xyz/latest", "1.1.0",
                            opener=NoItemOpener())
    check(res.status == STATUS_ERROR, "нет itemid -> error")
    check("ссылка" in res.message.lower(),
          "честная причина: %s" % res.message[:120])


def test_parse_units():
    from app.update_check import parse_meta, parse_version
    check(parse_version("1.2.0") == (1, 2, 0), "parse_version simple")
    check(parse_version("v1.10") == (1, 10), "parse_version v-префикс")
    check(parse_version("1.2.x") is None, "parse_version мусор -> None")
    check(parse_version("") is None, "parse_version пусто -> None")
    check((1, 2, 0) < (1, 10, 0), "кортежное сравнение версий")
    meta = parse_meta(json.dumps({
        "app_version": "1.2.0", "installer_url": "https://x/s.exe",
        "date": "29.12.2026", "notes": "n"}).encode("utf-8"))
    check(meta["version"] == "1.2.0" and meta["url"] == "https://x/s.exe"
          and meta["published_at"] == "29.12.2026",
          "алиасы app_version/installer_url/date: %s" % meta)


def test_http_error_message():
    from app.update_check import STATUS_ERROR, check_for_updates
    hdrs = {}
    http_err = urllib.error.HTTPError("https://example.com/x", 403,
                                      "Forbidden", hdrs, io.BytesIO(b""))
    opener = FakeOpener([("example.com", http_err)])
    res = check_for_updates("https://example.com/latest.json", "1.1.0",
                            opener=opener)
    check(res.status == STATUS_ERROR and "403" in res.message,
          "HTTP-ошибка с кодом: %s" % res.message[:120])


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    test_not_configured()
    test_same_version()
    test_newer_version()
    test_older_on_server_is_not_update()
    test_network_error_graceful()
    test_broken_meta()
    test_1drv_two_step_flow()
    test_1drv_no_itemid()
    test_parse_units()
    test_http_error_message()
    print("OK test_update_check: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())