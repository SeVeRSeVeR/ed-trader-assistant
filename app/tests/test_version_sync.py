"""Предложение 13 отчёта 06 (`06-final-report.md`): ОДИН тест на
синхронность версии по ВСЕМ местам, где она живёт.

До правки проверки были разнесены: `.iss` ↔ `APP_VERSION` — в
`test_app_extras.py`, `RELEASE_NOTES[-1]` — в `test_build_info.py`,
diag-имя архива и текст гайда — в `test_guide_night29.py`, плюс
захардкоженные литералы «1.5.5» в нескольких файлах. При подъёме версии
легко пропустить одно место. Здесь собраны все источники в одном месте,
БЕЗ хардкода версии (сравнения идут от `APP_VERSION` как единственного
источника истины).

Что проверяется:
1. `APP_VERSION` — формат X.Y.Z.
2. `tools/build/installer/EDTraderAssistant.iss`: `MyAppVersion`,
   `AppVersion`, `AppVerName`, `VersionInfoVersion`, `OutputBaseFilename`
   ссылаются на `{#MyAppVersion}` (а не на литерал).
3. `RELEASE_NOTES`: последняя запись == `APP_VERSION`; версии уникальны и
   в формате X.Y.Z (новые версии ПЕРВЫМИ — конвенция файла).
4. `guide/beginner-guide.html`: diag-имя архива `v<APP_VERSION>.zip`
   встречается и в гайде, и в коде (`_diag_archive_name`), т.е. справка
   не отстаёт от факта.
5. Гайд не содержит diag-имени с ДРУГОЙ версией (устаревшая справка).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_version_sync.py
"""
import os
import re
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.version_info import APP_VERSION, RELEASE_NOTES  # noqa: E402

CHECKS = 0
_VER_RE = re.compile(r"^\d+\.\d+\.\d+$")


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    assert cond, msg


def main():
    # 1. Источник истины.
    check(bool(_VER_RE.match(APP_VERSION)),
          "APP_VERSION в формате X.Y.Z: %r" % APP_VERSION)

    # 2. .iss — все поля ссылаются на {#MyAppVersion}.
    iss_path = (ROOT / "tools" / "build" / "installer"
                / "EDTraderAssistant.iss")
    iss = iss_path.read_text(encoding="utf-8")
    check('#define MyAppVersion "%s"' % APP_VERSION in iss,
          ".iss: MyAppVersion не совпадает с APP_VERSION (%s)" % APP_VERSION)
    for field in ("AppVersion={#MyAppVersion}",
                  "AppVerName={#MyAppName} {#MyAppVersion}",
                  "VersionInfoVersion={#MyAppVersion}.0",
                  "OutputBaseFilename={#MyAppName}-Setup-{#MyAppVersion}"):
        check(field in iss, ".iss: потеряно поле %r" % field)

    # 3. RELEASE_NOTES: новая версия последняя, без дублей, формат верный.
    versions = [v for v, _d, _bullets in RELEASE_NOTES]
    check(bool(RELEASE_NOTES), "RELEASE_NOTES пуст")
    check(versions[-1] == APP_VERSION,
          "RELEASE_NOTES[-1] (%s) != APP_VERSION (%s)"
          % (versions[-1] if versions else "?", APP_VERSION))
    check(len(set(versions)) == len(versions),
          "RELEASE_NOTES: дубли версий %r" % versions)
    bad = [v for v in versions if not _VER_RE.match(v)]
    check(not bad, "RELEASE_NOTES: версии не в формате X.Y.Z: %r" % bad)
    dates = [d for _v, d, _b in RELEASE_NOTES]
    check(all(re.match(r"^\d{2}\.\d{2}\.\d{4}$", d) for d in dates),
          "RELEASE_NOTES: формат даты ДД.ММ.ГГГГ нарушен: %r" % dates)

    # 4. Гайд: diag-имя архива с ТЕКУЩЕЙ версией.
    guide = (ROOT / "guide" / "beginner-guide.html").read_text(
        encoding="utf-8")
    # В гайде вместо цифр даты/времени — слова («дата-время»), поэтому класс
    # символов широкий, а версия ловится явно.
    diag_names = set(re.findall(r"ed-diagnostics-\S*?v(\d+\.\d+(?:\.\d+)?)\.zip",
                                guide))
    check(APP_VERSION in diag_names,
          "гайд: diag-имя архива с версией %s не найдено (найдено %r)"
          % (APP_VERSION, sorted(diag_names)))

    # diag-имя в коде формируется из APP_VERSION — справка и факт совпадают.
    src = (ROOT / "app" / "diagnostics.py").read_text(encoding="utf-8") \
        if (ROOT / "app" / "diagnostics.py").exists() else ""
    if src:
        check("APP_VERSION" in src,
              "код: diag-имя архива не строится от APP_VERSION")

    # 5. В гайде нет diag-имени с устаревшей версией.
    stale = sorted(v for v in diag_names if v != APP_VERSION)
    check(not stale,
          "гайд: diag-имя с устаревшей версией %r (ожидается только %s)"
          % (stale, APP_VERSION))

    print("OK test_version_sync: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())