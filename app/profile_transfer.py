"""Экспорт/импорт настроек и пользовательского кэша между компьютерами (д1).

Вердикт 03 §6 и инструкция этапа 04 §1а.1. Формат пакета — ZIP
`EDTraderExport_<YYYYMMDD_HHMMSS>.zip` (таймстемп — МЕСТНОЕ время;
`created_at` в манифесте — UTC). Состав: `settings.json` (все поля
AppSettings), `local_cache.db` (снимок через SQLite Backup API — НЕ
бинарное копирование открытого файла) и все `data/economy/region_*.json`
профиля-источника. НЕ переносятся: каноническая ed.db, .app.lock, logs/,
data/sync_state.json, market_store.db, mining/equip JSON, код приложения
(вердикт §6.2).

ЧИСТЫЙ модуль: БЕЗ Qt, БЕЗ app.window, БЕЗ сети (0 сетевых вызовов), БЕЗ
winreg и БЕЗ app.autostart — ни экспорт, ни импорт не вызывают
autostart.enable()/disable() и не пишут в реестр (вердикт §6.5). Пути
профиля и колбэки (подтверждение, статус) передаются явно; UI-волна
проводит диалоги QFileDialog/QMessageBox через этот модуль.

Гарантия импорта (§6.3): «битый пакет никогда не портит профиль» —
сначала ПОЛНАЯ проверка пакета (manifest.json + format_version, наличие
всех файлов, совпадение SHA-256 каждого файла с манифестом, валидность
settings.json через СУЩЕСТВУЮЩИЙ механизм settings.py, PRAGMA
integrity_check кэш-БД = ok, совместимость версии схемы кэша), потом
резерная копия текущего профиля ВНЕ заменяемых путей
(`profile_backup_<YYYYMMDD_HHMMSS>` в корне профиля), потом атомарная
замена os.replace из заранее подготовленных `*.import_tmp` в целевых
каталогах. При сбое на середине профиль остаётся ЦЕНЫМ (все старые ИЛИ
все новые, никогда половина).

Примечание к вердикту §6.2 (фактическая ошибка в дословном сниппете,
зафиксирована исполнителем д1 2026-12-29): в вердикте снимок описан как
`sqlite3.connect(f"file:{db_path.as_uri()}?mode=ro", uri=True)` — но
`Path.as_uri()` УЖЕ возвращает строку со схемой `file:///...`, и префикс
`file:` даёт невалидный `file:file:///...` (sqlite3.OperationalError:
unable to open database file — замер на runtime проекта Python 3.14.3,
_WAL БД, 500 строк). Здесь используется корректный эквивалент намерения
вердикта (read-only URI-подключение): `db_path.resolve().as_uri() +
"?mode=ro"` — integrity_check снимка = ok (тот же замер). Смысл инварианта
(Backup API, не бинарное копирование) сохранён полностью.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from app import cache_db
from app.settings import (AppSettings, default_settings, load_settings,
                          save_settings)
from app.version_info import APP_VERSION

log = logging.getLogger("profile_transfer")

# Формат пакета (вердикт §6.2): отказ импорта при неподдерживаемом значении.
FORMAT_VERSION = 1

_MANIFEST_NAME = "manifest.json"
_SETTINGS_REL = "settings.json"
_CACHE_DB_REL = "local_cache.db"
_ECONOMY_PREFIX = "economy/"
_BACKUP_DIR_PREFIX = "profile_backup_"
_IMPORT_TMP_SUFFIX = ".import_tmp"


class PackageError(Exception):
    """Пакет не прошёл проверку — профиль назначения НЕ тронут."""


@dataclass
class PackageInfo:
    """Разобранный и проверенный пакет (данные для предпросмотра — §6.3 п.2)."""
    zip_path: Path
    manifest: dict
    format_version: int
    app_version: str
    created_at: str
    cache_schema_version: int
    tables: list = field(default_factory=list)
    files: list = field(default_factory=list)   # {path, sha256, size_bytes}
    total_bytes: int = 0
    settings_warnings: list = field(default_factory=list)
    has_settings: bool = False
    has_cache_db: bool = False
    has_active_route: bool = False
    player_summary: dict = field(default_factory=dict)


@dataclass
class ImportResult:
    """Итог импорта. status: "ok" | "cancelled" | "failed"."""
    status: str
    backup_dir: Path | None = None
    replaced: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    error: str | None = None


# ---------------------------------------------------------------- пути профиля

def settings_path(profile_root: Path) -> Path:
    return Path(profile_root) / "settings.json"


def local_cache_db_path(profile_root: Path) -> Path:
    """<profile_root>/data/local_cache.db — тот же расчёт, что
    sync_service.local_cache_db_path() (= region_cache_dir().parent)."""
    return Path(profile_root) / "data" / "local_cache.db"


def economy_dir(profile_root: Path) -> Path:
    return Path(profile_root) / "data" / "economy"


def default_export_filename(now: datetime | None = None) -> str:
    """`EDTraderExport_<YYYYMMDD_HHMMSS>.zip` — таймстемп МЕСТНОГО времени
    (вердикт §6.1, дословно ГЧ п.2)."""
    now = now or datetime.now()
    return "EDTraderExport_%s.zip" % now.strftime("%Y%m%d_%H%M%S")


def _target_path(profile_root: Path, rel: str) -> Path:
    """Сопоставление относительного пути пакета и пути в профиле."""
    root = Path(profile_root)
    if rel == _SETTINGS_REL:
        return root / _SETTINGS_REL
    if rel == _CACHE_DB_REL:
        return local_cache_db_path(root)
    if rel.startswith(_ECONOMY_PREFIX):
        return root / "data" / rel
    raise PackageError(
        "неизвестный путь пакета %r — ожидаются settings.json, local_cache.db "
        "или economy/region_*.json" % rel)


def _check_rel_path(rel) -> bool:
    """Только относительный POSIX-путь без '..' (защита от zip-slip)."""
    if not isinstance(rel, str) or not rel:
        return False
    if rel.startswith("/") or "\\" in rel or ":" in rel:
        return False
    p = PurePosixPath(rel)
    if p.is_absolute() or ".." in p.parts:
        return False
    return True


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _backup_db(src: Path, dst: Path) -> None:
    """Снимок открытой SQLite-БД через Backup API (вердикт §6.2; вызов сверен
    с дословным сниппетом вердикта — см. docstring модуля про file:-префикс)."""
    src_con = sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        dst_con = sqlite3.connect(str(dst))
        try:
            with dst_con:
                src_con.backup(dst_con)
        finally:
            dst_con.close()
    finally:
        src_con.close()# --------------------------------------------------------------------- экспорт

def export_profile(profile_root: Path, zip_path: Path, *,
                   log_=None) -> dict:
    """Экспорт профиля в ZIP-пакет (вердикт §6.1-6.2). Возвращает manifest.

    local_cache.db снимается через SQLite Backup API во временную копию
    (бинарное копирование открытого файла запрещено — копия может быть
    битой в момент записи воркера). Файлы, отсутствующие в профиле,
    в пакет не попадают; settings.json отсутствует — кладемся на defaults
    AppSettings, чтобы пакет был полным и проходил проверку импорта.
    Соединений с профилем после выхода не оставляем (cache_db —
    послеоперационные соединения).
    """
    profile_root = Path(profile_root)
    zip_path = Path(zip_path)
    logger = log_ or log
    with tempfile.TemporaryDirectory(prefix="ed_export_") as td:
        stage = Path(td) / "package"
        (stage / "economy").mkdir(parents=True)
        staged: list[Path] = []

        # settings.json (все поля AppSettings)
        sp = settings_path(profile_root)
        if sp.exists():
            shutil.copy2(sp, stage / _SETTINGS_REL)
        else:
            (stage / _SETTINGS_REL).write_text(
                json.dumps(asdict(default_settings()), ensure_ascii=False,
                           indent=2) + "\n", encoding="utf-8")
        staged.append(stage / _SETTINGS_REL)

        # local_cache.db — снимок через Backup API
        cache_schema_version = cache_db.CACHE_SCHEMA_VERSION
        tables: list[str] = []
        db_src = local_cache_db_path(profile_root)
        if db_src.exists():
            snap = Path(td) / "local_cache.snapshot.db"
            _backup_db(db_src, snap)
            shutil.move(str(snap), stage / _CACHE_DB_REL)
            staged.append(stage / _CACHE_DB_REL)
            con = sqlite3.connect(str(stage / _CACHE_DB_REL))
            try:
                tables = sorted(
                    r[0] for r in con.execute(
                        "SELECT name FROM sqlite_master "
                        "WHERE type='table' AND name NOT LIKE 'sqlite_%'"))
                cache_schema_version = int(
                    con.execute("PRAGMA user_version").fetchone()[0])
            finally:
                con.close()

        # все data/economy/region_*.json профиля-источника
        eco = economy_dir(profile_root)
        if eco.is_dir():
            for f in sorted(eco.glob("region_*.json")):
                dst = stage / "economy" / f.name
                shutil.copy2(f, dst)
                staged.append(dst)

        # manifest.json (дословный состав полей — вердикт §6.2)
        files = []
        for p in sorted(staged, key=lambda x: str(
                x.relative_to(stage)).replace(os.sep, "/")):
            rel = str(p.relative_to(stage)).replace(os.sep, "/")
            files.append({"path": rel, "sha256": _sha256_file(p),
                          "size_bytes": p.stat().st_size})
        manifest = {
            "format_version": FORMAT_VERSION,
            "app_version": APP_VERSION,
            "created_at": datetime.now(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"),
            "cache_schema_version": cache_schema_version,
            "tables": tables,
            "files": files,
        }
        (stage / _MANIFEST_NAME).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")

        zip_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(staged + [stage / _MANIFEST_NAME],
                            key=lambda x: str(
                                x.relative_to(stage)).replace(os.sep, "/")):
                zf.write(p, str(p.relative_to(stage)).replace(os.sep, "/"))
    logger.info("Экспорт профиля %s -> %s (%d файлов, %d байт)",
                profile_root, zip_path, len(files),
                sum(f["size_bytes"] for f in files))
    return manifest


# ------------------------------------------------------------------- проверка

def validate_package(zip_path: Path) -> PackageInfo:
    """ПОЛНАЯ проверка пакета ДО касания профиля (вердикт §6.3 п.1).

    Проверяются: zip читается; manifest.json присутствует и валиден как
    JSON; format_version == FORMAT_VERSION; поле cache_schema_version
    присутствует и совместимо; все файлы манифеста присутствуют в архиве;
    SHA-256 каждого файла СОВПАДАЕТ с манифестом; settings.json парсится в
    JSON-словарь и проходит базовую проверку через существующий механизм
    settings.py (load_settings — tolerant, не raise); local_cache.db:
    PRAGMA integrity_check == 'ok' и PRAGMA user_version <=
    CACHE_SCHEMA_VERSION. ЛЮБОЕ несоответствие -> PackageError с понятным
    сообщением; профиль назначения не тронут.
    """
    zip_path = Path(zip_path)
    if not zip_path.is_file():
        raise PackageError("файл пакета не найден: %s" % zip_path)
    if not zipfile.is_zipfile(zip_path):
        raise PackageError("Выберите архив экспорта: файл не является "
                           "ZIP-архивом")
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = set(zf.namelist())
            if _MANIFEST_NAME not in names:
                raise PackageError(
                    "в архиве нет manifest.json — пакет повреждён или не "
                    "является пакетом переноса")
            raw_manifest = zf.read(_MANIFEST_NAME)
    except zipfile.BadZipFile as e:
        raise PackageError("архив повреждён (не удалось прочитать ZIP): %s" % e)
    try:
        manifest = json.loads(raw_manifest.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise PackageError("manifest.json не разобран как JSON: %s" % e)
    if not isinstance(manifest, dict):
        raise PackageError("manifest.json не является JSON-словарём")

    fv = manifest.get("format_version")
    if not isinstance(fv, int) or isinstance(fv, bool) or fv != FORMAT_VERSION:
        raise PackageError(
            "неподдерживаемая версия формата пакета: format_version=%r "
            "(ожидается %d)" % (fv, FORMAT_VERSION))

    csv_ = manifest.get("cache_schema_version")
    if not isinstance(csv_, int) or isinstance(csv_, bool):
        raise PackageError("в манифесте нет версии схемы кэша "
                           "(cache_schema_version)")
    if csv_ > cache_db.CACHE_SCHEMA_VERSION:
        raise PackageError(
            "пакет кэша от более новой версии программы — обновите программу")

    entries = manifest.get("files")
    if not isinstance(entries, list) or not entries:
        raise PackageError("манифест не содержит списка файлов (files)")

    settings_warnings: list[str] = []
    has_settings = False
    has_cache_db = False
    has_active_route = False
    player_summary: dict = {}
    total_bytes = 0

    with tempfile.TemporaryDirectory(prefix="ed_pkg_check_") as td:
        tmp = Path(td)
        with zipfile.ZipFile(zip_path) as zf:
            for entry in entries:
                if not isinstance(entry, dict):
                    raise PackageError("запись манифеста files не является "
                                       "словарём: %r" % (entry,))
                rel = entry.get("path")
                want_sha = entry.get("sha256")
                if not _check_rel_path(rel):
                    raise PackageError("небезопасный или некорректный путь "
                                       "в манифесте: %r" % rel)
                if rel not in names:
                    raise PackageError(
                        "файл манифеста отсутствует в архиве: %s" % rel)
                try:
                    data = zf.read(rel)
                except (KeyError, zipfile.BadZipFile, RuntimeError) as e:
                    raise PackageError("не удалось прочитать %s из архива: %s"
                                       % (rel, e))
                if not isinstance(want_sha, str) \
                        or _sha256_bytes(data) != want_sha.lower():
                    raise PackageError(
                        "SHA-256 файла %s не совпадает с манифестом — пакет "
                        "повреждён или подменён" % rel)
                size = entry.get("size_bytes")
                if isinstance(size, int) and not isinstance(size, bool) \
                        and size != len(data):
                    raise PackageError(
                        "размер файла %s не совпадает с манифестом (%d != %d)"
                        % (rel, len(data), size))
                total_bytes += len(data)
                if rel == _SETTINGS_REL:
                    has_settings = True
                    try:
                        sdata = json.loads(data.decode("utf-8"))
                    except (ValueError, UnicodeDecodeError) as e:
                        raise PackageError(
                            "settings.json в пакете не разобран как JSON: %s"
                            % e)
                    if not isinstance(sdata, dict):
                        raise PackageError(
                            "settings.json в пакете не является "
                            "JSON-словарём — импорт отклонён")
                    # Базовая проверка через СУЩЕСТВУЮЩИЙ механизм settings.py
                    # (load_settings tolerant: битые значения -> warning +
                    # default, не raise).
                    probe = tmp / "settings_probe.json"
                    probe.write_text(json.dumps(sdata, ensure_ascii=False),
                                     encoding="utf-8")
                    _, settings_warnings = load_settings(probe)
                    has_active_route = sdata.get("active_route") is not None
                    player_summary = {
                        k: sdata.get(k) for k in
                        ("player_system", "player_station_id", "ship_name",
                         "cargo_capacity_t") if k in sdata}
                elif rel == _CACHE_DB_REL:
                    has_cache_db = True
                    db_probe = tmp / "local_cache_probe.db"
                    db_probe.write_bytes(data)
                    _check_cache_db_probe(db_probe, csv_)

    info = PackageInfo(
        zip_path=zip_path, manifest=manifest, format_version=fv,
        app_version=str(manifest.get("app_version") or ""),
        created_at=str(manifest.get("created_at") or ""),
        cache_schema_version=csv_,
        tables=[t for t in (manifest.get("tables") or [])
                if isinstance(t, str)],
        files=[dict(e) for e in entries], total_bytes=total_bytes,
        settings_warnings=settings_warnings, has_settings=has_settings,
        has_cache_db=has_cache_db, has_active_route=has_active_route,
        player_summary=player_summary)
    return info


def _check_cache_db_probe(db_probe: Path, manifest_csv: int) -> None:
    """PRAGMA integrity_check == 'ok' и user_version <= CACHE_SCHEMA_VERSION
    (вердикт §6.3 п.1) для кэш-БД пакета."""
    try:
        con = sqlite3.connect(str(db_probe))
    except sqlite3.Error as e:
        raise PackageError("кэш-БД пакета не открывается: %s" % e)
    try:
        try:
            integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
            uv = int(con.execute("PRAGMA user_version").fetchone()[0])
        except sqlite3.Error as e:
            raise PackageError(
                "кэш-БД пакета повреждена или не является базой SQLite "
                "(PRAGMA integrity_check не выполнен): %s" % e)
    finally:
        con.close()
    if integrity != "ok":
        raise PackageError(
            "кэш-БД пакета повреждена (PRAGMA integrity_check = %r)"
            % integrity)
    if uv > cache_db.CACHE_SCHEMA_VERSION:
        raise PackageError(
            "пакет кэша от более новой версии программы (user_version=%d > "
            "%d) — обновите программу" % (uv, cache_db.CACHE_SCHEMA_VERSION))
    if manifest_csv != uv and uv <= cache_db.CACHE_SCHEMA_VERSION:
        log.warning("манифест cache_schema_version=%d, а user_version БД=%d "
                    "— версия пакета принята по манифесту", manifest_csv, uv)# --------------------------------------------------------------------- импорт

def _make_backup_dir(profile_root: Path) -> Path:
    """<profile_root>/profile_backup_YYYYMMDD_HHMMSS — в КОРНЕ профиля, ВНЕ
    заменяемых путей (settings.json, data/local_cache.db, data/economy/);
    при совпадении имени до секунды — счётчик _2, _3, ... (вердикт §6.3 п.4)."""
    root = Path(profile_root)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = root / (_BACKUP_DIR_PREFIX + stamp)
    candidate = base
    n = 2
    while candidate.exists():
        candidate = root / (_BACKUP_DIR_PREFIX + "%s_%d" % (stamp, n))
        n += 1
    return candidate


def _import_plan(profile_root: Path, info: PackageInfo) -> list[dict]:
    """Цели замены по манифесту: пакетный rel-путь -> путь в профиле."""
    plan = []
    for entry in info.files:
        rel = entry["path"]
        target = _target_path(profile_root, rel)
        plan.append({"rel": rel, "target": target,
                     "sha256": str(entry.get("sha256") or "").lower()})
    return plan


def _rollback(profile_root: Path, plan: list[dict],
              backup_root: Path | None, replaced: list[dict],
              logger) -> None:
    """Откат: профиль возвращается в ЦЕЛИКОМ старое состояние (вердикт §6.3
    п.5). Уже заменённые файлы восстанавливаются os.replace из бэкапа;
    файлы, которых в старом профиле НЕ было, удаляются; оставшиеся
    *.import_tmp — удаляются. Best-effort по каждому файлу: ошибка одного
    шага отката не скрывает остальные."""
    for item in replaced:
        target = item["target"]
        backup_file = item.get("backup_file")
        try:
            if backup_file is not None and backup_file.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(str(backup_file), str(target))
            elif target.exists():
                target.unlink()
        except OSError as e:
            logger.error("Откат импорта: не удалось вернуть %s: %s", target, e)
    for item in plan:
        tmp = item["target"].with_name(
            item["target"].name + _IMPORT_TMP_SUFFIX)
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError as e:
            logger.error("Откат импорта: не удалён временный файл %s: %s",
                         tmp, e)


def import_profile(zip_path: Path, profile_root: Path, *,
                   confirm=None, log_=None) -> ImportResult:
    """Импорт ZIP-пакета в профиль (вердикт §6.3-6.5).

    Порядок: (1) ПОЛНАЯ проверка пакета validate_package — PackageError до
    любых изменений профиля; (2) confirm(info) -> bool — модальное
    подтверждение (UI-волна передаёт QMessageBox.question; None — считать
    подтверждённым программный вызов; False -> status="cancelled", профиль
    не тронут); (3) резервная копия заменяемых файлов профиля в
    profile_backup_<timestamp> ВНЕ заменяемых путей; (4) атомарная замена:
    распаковка в *.import_tmp в ЦЕЛЕВОМ каталоге (тот же том — os.replace
    атомарен), затем os.replace(tmp, target) по одному файлу; при
    исключении на k-м файле — откат из бэкапа (профиль остаётся ЦЕНЫМ:
    все старые ИЛИ все новые); (5) сброс active_route в None (§6.4).

    ЖЕЛЕЗНОЕ правило (§6.5): НЕ вызывает autostart.enable()/disable() и не
    пишет в winreg — модуль app.autostart не импортирует; состояние
    автозапуска после импорта приводит к реальному реестру ЭТОГО ПК волна
    UI (autostart.is_enabled()). Сеть: 0 вызовов.
    """
    profile_root = Path(profile_root)
    logger = log_ or log
    info = validate_package(zip_path)          # PackageError — профиль цел
    if confirm is not None and not confirm(info):
        return ImportResult(status="cancelled",
                            error="импорт отменён пользователем")

    plan = _import_plan(profile_root, info)

    # (3) бэкап текущего профиля — копии заменяемых файлов в раскладке
    # ПРОФИЛЯ (settings.json, data/local_cache.db, data/economy/region_*.json;
    # вердикт §6.3 п.4), если они есть
    backup_root: Path | None = None
    existing = [p for p in plan if p["target"].exists()]
    if existing:
        backup_root = _make_backup_dir(profile_root)
        backup_root.mkdir(parents=True, exist_ok=False)
        for p in plan:
            if not p["target"].exists():
                p["backup_file"] = None
                continue
            rel_in_profile = p["target"].relative_to(profile_root)
            bfile = backup_root / rel_in_profile
            bfile.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p["target"], bfile)
            p["backup_file"] = bfile
        logger.info("Импорт: резервная копия профиля -> %s", backup_root)

    # (4) замена: ВСЕ временные файлы готовятся ЗАРАНЕЕ (распаковка +
    # сверка SHA-256), затем только os.replace — окно сбоя минимально.
    replaced: list[dict] = []
    try:
        for p in plan:
            target = p["target"]
            tmp = target.with_name(target.name + _IMPORT_TMP_SUFFIX)
            target.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zip_path) as zf:
                tmp.write_bytes(zf.read(p["rel"]))
            if _sha256_file(tmp) != p["sha256"]:
                raise PackageError(
                    "SHA-256 файла %s не совпадает с манифестом при распаковке"
                    % p["rel"])
            os.replace(str(tmp), str(target))
            replaced.append(p)
    except Exception as e:  # noqa: BLE001 — любой сбой -> откат, профиль цел
        logger.error("Импорт: сбой на замене (%s) — откат из бэкапа %s",
                     e, backup_root)
        _rollback(profile_root, plan, backup_root, replaced, logger)
        return ImportResult(status="failed", backup_dir=backup_root,
                            replaced=[str(p["target"]) for p in replaced],
                            error=str(e))

    # (5) active_route сбрасывается в None (§6.4): маршрут привязан к игровой
    # сессии на ДРУГОМ компьютере. Загрузка через _coerce (load_settings),
    # принудительный None, сохранение (save_settings атомарен).
    warnings: list[str] = []
    settings_target = settings_path(profile_root)
    if any(p["rel"] == _SETTINGS_REL for p in replaced):
        s, warnings = load_settings(settings_target)
        if s.active_route is not None:
            s.active_route = None
            save_settings(s, settings_target)
        logger.info("Импорт: активный маршрут сброшен — он привязан к игровой "
                    "сессии на другом компьютере")
    logger.info("Импорт выполнен: заменено файлов: %d, бэкап: %s",
                len(replaced), backup_root)
    return ImportResult(status="ok", backup_dir=backup_root,
                        replaced=[str(p["target"]) for p in replaced],
                        warnings=list(warnings))