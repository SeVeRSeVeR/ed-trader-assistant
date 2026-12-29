"""tools/publish/publish_update_meta.py — JSON-мета релиза + команды публикации.

Фича F1 (пакет 2026-12-29). Формирует latest.json из текущей версии
(app/version_info.APP_VERSION) и печатает команды публикации через rclone
(remote `onedrive`, папка `EDTraderAssistant`), чтобы приложение могло
проверять обновления по публичной ссылке.

РЕЖИМЫ:
  --dry-run (ПО УМОЛЧАНИЮ) — только локальный файл + печать команд rclone;
      НИКАКИХ сетевых вызовов. Файл пишется в --out (дефолт:
      _scratch/feat-wave3/latest.json проекта).
  --publish — ЯВНО выполняет rclone copyto + rclone link (сеть! remote
      `onedrive` должен быть настроен в rclone; конфиг/секреты скрипт не
      читает и не хранит — только вызывает rclone с таймаутом).

Формат меты (читает app/update_check.py):
  {"version": "1.2.0", "url": "...", "published_at": "...", "notes": "...",
   "app_version": "...", "installer_name": "...", "installer_url": "...",
   "date": "..."}

Запуск из корня проекта:
    python tools/publish/publish_update_meta.py            # dry-run
    python tools/publish/publish_update_meta.py --publish  # rclone (явно)
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.version_info import APP_VERSION, RELEASE_NOTES  # noqa: E402

RCLONE_REMOTE = "onedrive"
RCLONE_DIR = "EDTraderAssistant"
RCLONE_TIMEOUT_S = 120
DEFAULT_DRYRUN_OUT = ROOT / "_scratch" / "feat-wave3" / "latest.json"


def build_meta(version: str, installer_name: str,
               installer_url: str = "") -> dict:
    """JSON-мета релиза: версия + что читать приложению + человекочитаемо."""
    notes = ""
    if RELEASE_NOTES:
        _ver, _date, bullets = RELEASE_NOTES[-1]
        notes = "; ".join(bullets[:3])
        if len(bullets) > 3:
            notes += "; …"
    return {
        "version": version,
        "app_version": APP_VERSION,
        "installer_name": installer_name,
        "installer_url": installer_url,
        "published_at": datetime.now(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"),
        "date": datetime.now().strftime("%d.%m.%Y"),
        "notes": notes,
    }


def publish_commands(local_path: Path) -> list[str]:
    """Команды rclone для публикации меты и получения публичной ссылки."""
    return [
        "# 1) положить мету в папку OneDrive:",
        'rclone copyto "%s" %s:%s/latest.json'
        % (local_path, RCLONE_REMOTE, RCLONE_DIR),
        "# 2) получить публичную ссылку на файл (её значение — в настройку",
        "#    update_check_url приложения; 1drv.ms-ссылку читает",
        "#    app/update_check.py двухшаговым потоком):",
        "rclone link %s:%s/latest.json" % (RCLONE_REMOTE, RCLONE_DIR),
    ]


def run_publish(local_path: Path) -> int:
    """Явная публикация через rclone (сеть). Таймаут обязателен; вывод — в консоль."""
    cmd_copy = ["rclone", "copyto", str(local_path),
                "%s:%s/latest.json" % (RCLONE_REMOTE, RCLONE_DIR)]
    print(">>>", " ".join(cmd_copy))
    rc = subprocess.run(cmd_copy, timeout=RCLONE_TIMEOUT_S).returncode
    if rc != 0:
        print("rclone copyto: код возврата %d — публикация НЕ выполнена" % rc)
        return rc
    cmd_link = ["rclone", "link",
                "%s:%s/latest.json" % (RCLONE_REMOTE, RCLONE_DIR)]
    print(">>>", " ".join(cmd_link))
    rc = subprocess.run(cmd_link, timeout=RCLONE_TIMEOUT_S).returncode
    if rc != 0:
        print("rclone link: код возврата %d — ссылка не получена" % rc)
        return rc
    print("Мета опубликована. Ссылку 1drv.ms выше запишите в настройку "
          "update_check_url (settings.json).")
    return 0


def main() -> int:
    # Консоль Windows может быть cp1251 — выводим UTF-8 с заменой.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    parser = argparse.ArgumentParser(
        description="JSON-мета обновлений + команды публикации rclone "
                    "(дефолт --dry-run: без сети)")
    parser.add_argument("--version", default=APP_VERSION,
                        help="версия релиза (дефолт APP_VERSION из "
                             "app/version_info.py)")
    parser.add_argument("--installer-name",
                        default="EDTraderAssistant-Setup-%s.exe" % APP_VERSION,
                        help="имя установщика в папке OneDrive")
    parser.add_argument("--installer-url", default="",
                        help="публичная ссылка на установщик (если уже есть)")
    parser.add_argument("--out", default=str(DEFAULT_DRYRUN_OUT),
                        help="куда положить latest.json (дефолт "
                             "%s)" % DEFAULT_DRYRUN_OUT)
    parser.add_argument("--publish", action="store_true",
                        help="ВЫПОЛНИТЬ публикацию через rclone (сеть); "
                             "без флага — только dry-run + печать команд")
    args = parser.parse_args()

    meta = build_meta(args.version.strip(), args.installer_name.strip(),
                      args.installer_url.strip())
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    print("Мета записана: %s" % out)
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    print()
    for line in publish_commands(out):
        print(line)
    if args.publish:
        return run_publish(out)
    print()
    print("DRY-RUN: публикация НЕ выполнялась (сеть не трогалась). "
          "Для явной публикации — флаг --publish.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())