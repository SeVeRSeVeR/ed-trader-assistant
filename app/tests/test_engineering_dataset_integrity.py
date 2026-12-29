# -*- coding: utf-8 -*-
"""Тест структурной целостности датасета data/engineering/engineering_modifications.json.

Вердикт 07 §5.1 (instructions/2026-12-29/reports/07-engineering-consensus.md):
  - eddb_groups ссылаются на modules.grp ed.db (строго mode=ro) ЛИБО запись
    помечена универсальной ("generic_weapon": true) ЛИБО special-case
    "ship_bulkheads" (таблица ed.db, не modules.grp — вердикт §3.1);
  - конечность границ (math.isfinite), длина пары = 2;
  - grade — целое 1-5; «нет дублей (symbol, grade)» из вердикта реализовано
    как уникальность триплета (fdname, grade, uuid) — аномалии источника
    (дубль fdname Weapon_Overcharged, переиспользование uuid у родственных
    blueprint'ов) сохранены дословно; дубль Weapon_Overcharged задокументирован
    в meta.known_discrepancies (GAPS ED-35, решение EXEC-F3 2026-12-29: две
    РАЗНЫЕ игровые модификации — Multi-cannon с clip vs общий вариант, сверка
    EDCommons meta.cross_check; дедупликация отклонена как потеря данных);
  - CJK-скан [\\u3400-\\u9fff] датасета;
  - presence provenance-метаданных (meta по схеме вердикта §3).

ПОРЯДОК ГРАНИЦ ПАР НЕ ПРОВЕРЯЕТСЯ и данные НЕ «чинятся» сортировкой: 155
инверсий из 81 blueprint — замер P5 2026-12-29, это НОРМА (вердикт §3.1
OI-3). Ассертов вида «thermres >= 0» НЕ должно быть: структура != истинность
как игровой факт (вердикт §5.1, P5 OI-2).

Сеть не используется: только локальный JSON датасета и knowledge/ed.db
(sqlite3.connect mode=ro uri, соединение закрывается).

Запуск: python app/tests/test_engineering_dataset_integrity.py — exit 0/1.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "data" / "engineering" / "engineering_modifications.json"
EDDB = ROOT / "knowledge" / "ed.db"
CJK_RE = re.compile("[\u3400-\u9fff]")

CHECKS = 0
FAILED = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global CHECKS, FAILED
    CHECKS += 1
    if cond:
        print("  OK   %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s %s" % (name, detail))


def main() -> int:
    if not DATASET.is_file():
        print("FAIL: нет датасета %s (запустите tools/build/"
              "build_engineering_dataset.py)" % DATASET)
        return 1
    raw = DATASET.read_text(encoding="utf-8")
    data = json.loads(raw)

    # 1. Provenance-метаданные (meta, вердикт §3).
    meta = data.get("meta", {})
    for key in ("schema_version", "dataset_kind", "purpose", "personal_use_only",
                "source_repo", "source_url", "source_license",
                "source_license_url", "dataset_date", "commit_sha",
                "fetched_at", "input_sha256", "input_files", "scope",
                "single_source_notice", "cross_check", "known_discrepancies",
                "builder", "generated_at"):
        check("meta.%s присутствует" % key, key in meta)
    check("meta.personal_use_only is True", meta.get("personal_use_only") is True)
    check("meta.schema_version == 1", meta.get("schema_version") == 1)
    check("meta.dataset_kind == engineering_modifications_reference",
          meta.get("dataset_kind") == "engineering_modifications_reference")
    check("meta.source_license содержит 'Frontier Developments plc'",
          "Frontier Developments plc" in str(meta.get("source_license", "")))
    check("meta.commit_sha — 40 hex", bool(re.fullmatch(
        r"[0-9a-f]{40}", str(meta.get("commit_sha", "")))))
    check("meta.input_sha256 — список 64-hex",
          isinstance(meta.get("input_sha256"), list) and len(meta["input_sha256"]) >= 1
          and all(re.fullmatch(r"[0-9a-f]{64}", s) for s in meta["input_sha256"]))
    check("meta.fetched_at/dataset_date/generated_at непустые",
          all(str(meta.get(k, "")).strip() for k in
              ("fetched_at", "dataset_date", "generated_at")))
    cc = meta.get("cross_check", {})
    check("meta.cross_check — dict с ключами source/commit_sha/date/"
          "input_sha256/role/coverage",
          isinstance(cc, dict) and all(k in cc for k in
              ("source", "commit_sha", "date", "input_sha256", "role", "coverage")))
    kd = meta.get("known_discrepancies", [])
    check("meta.known_discrepancies содержит ShieldGenerator_Reinforced (OI-2)",
          isinstance(kd, list) and any(
              isinstance(e, dict) and e.get("blueprint") == "ShieldGenerator_Reinforced"
              for e in kd))
    # ED-35 (EXEC-F3 2026-12-29): дубль fdname Weapon_Overcharged — решение
    # «запись в known_discrepancies, БЕЗ дедупликации»: источник содержит две
    # разные игровые модификации с общим journal-символом (MC_Overcharged id 88
    # — Multi-cannon с clip -0.03..-0.15; Weapon_Overcharged id 103 — общий
    # вариант без clip; сверка EDCommons: Clip Size только у Multi-cannon).
    check("meta.known_discrepancies содержит Weapon_Overcharged (ED-35: дубль "
          "fdname сохранён намеренно, дедупликация отклонена)",
          isinstance(kd, list) and any(
              isinstance(e, dict) and e.get("blueprint") == "Weapon_Overcharged"
              and isinstance(e.get("issue"), str) and e.get("issue").strip()
              for e in kd))

    # 2. CJK-скан датасета (иероглифы запрещены, сессионное правило).
    m = CJK_RE.search(raw)
    check("CJK-скан: [\\u3400-\\u9fff] в датасете отсутствуют", m is None,
          "найдено %r поз.%d" % (m.group(0), m.start()) if m else "")

    # 3. Структура blueprints[].
    bps = data.get("blueprints")
    check("blueprints — непустой список", isinstance(bps, list) and len(bps) > 0)
    if not isinstance(bps, list):
        return 1

    con = sqlite3.connect("file:%s?mode=ro" % EDDB.as_posix(), uri=True)
    try:
        grp_set = {r[0] for r in con.execute(
            "SELECT DISTINCT grp FROM modules WHERE grp IS NOT NULL")}
        has_bulkheads_table = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='ship_bulkheads'").fetchone() is not None
    finally:
        con.close()
    check("ed.db: таблица ship_bulkheads существует (special-case §3.1)",
          has_bulkheads_table)

    # Аномалия ИСТОЧНИКА (замер 2026-12-29): ключ MC_Overcharged (id 88) имеет
    # поле fdname "Weapon_Overcharged" — дословно сохранено (§3.1 «не
    # исправлять в данных») и задокументировано в meta.known_discrepancies
    # (ED-35 / EXEC-F3: две РАЗНЫЕ игровые модификации с общим journal-символом,
    # дедупликация отклонена — потеряла бы Multi-cannon clip или навязала бы
    # его всему оружию). Проверка «нет дублей (symbol, grade)» из §5.1
    # реализована как «нет дублей (fdname, grade, uuid) и нет дублей uuid»:
    # это ловит настоящие дубли, не падая на аномалии источника.
    seen_triples = set()
    seen_uuids = set()
    fd_counts = {}
    bad_grp = []
    bad_pair = []
    bad_grade = []
    nonfinite = []
    for bp in bps:
        fd = bp.get("fdname")
        fd_counts[fd] = fd_counts.get(fd, 0) + 1
        mn = bp.get("module_names")
        if not (isinstance(mn, list) and mn and all(isinstance(x, str) for x in mn)):
            bad_pair.append("%s: module_names не массив строк" % fd)
        # eddb_groups: grp существует в modules.grp ЛИБО универсальная пометка
        # ЛИБО ship_bulkheads (проверено выше как таблица ed.db).
        groups = bp.get("eddb_groups")
        generic = bp.get("generic_weapon") is True
        if not isinstance(groups, list):
            bad_grp.append("%s: eddb_groups не список" % fd)
        else:
            for g in groups:
                if generic or g == "ship_bulkheads" or g in grp_set:
                    continue
                bad_grp.append("%s: grp %r не найден в modules.grp" % (fd, g))
        grades = bp.get("grades")
        if not isinstance(grades, dict) or not grades:
            bad_grade.append("%s: grades не dict" % fd)
            continue
        for gk, gv in grades.items():
            try:
                n = int(gk)
            except (TypeError, ValueError):
                bad_grade.append("%s: ключ grade %r не целое" % (fd, gk))
                continue
            if not 1 <= n <= 5:
                bad_grade.append("%s: grade %r вне 1-5" % (fd, gk))
            if not isinstance(gv, dict) or not isinstance(gv.get("uuid"), str):
                bad_grade.append("%s g%s: нет uuid" % (fd, gk))
                continue
            triple = (fd, gk, gv["uuid"])
            if triple in seen_triples:
                bad_pair.append("дубль (fdname, grade, uuid) %r" % (triple,))
            seen_triples.add(triple)
            seen_uuids.add(gv["uuid"])
            feats = gv.get("features")
            if not isinstance(feats, dict):
                bad_grade.append("%s g%s: features не dict" % (fd, gk))
                continue
            for fname, fval in feats.items():
                # ПРАВИЛО (§3.1 OI-3): длина пары = 2, значения конечны.
                # Порядок границ НЕ проверяется (155 инверсий — норма).
                if not (isinstance(fval, list) and len(fval) == 2):
                    bad_pair.append("%s g%s %s: длина пары != 2" % (fd, gk, fname))
                    continue
                for x in fval:
                    if isinstance(x, bool) or not isinstance(x, (int, float)) \
                            or not math.isfinite(x):
                        nonfinite.append("%s g%s %s: %r" % (fd, gk, fname, x))
    check("eddb_groups: все grp в modules.grp / универсальные / ship_bulkheads",
          not bad_grp, str(bad_grp[:5]))
    check("пары границ: длина = 2, без дублей (fdname, grade, uuid)",
          not bad_pair, str(bad_pair[:5]))
    check("grade — целые 1-5, uuid присутствует", not bad_grade, str(bad_grade[:5]))
    check("значения features конечны (math.isfinite)", not nonfinite,
          str(nonfinite[:5]))
    # Аномалии источника (замер 2026-12-29, сохранены дословно — §3.1):
    # 1) дубль fdname: ключ MC_Overcharged (id 88) имеет поле fdname
    #    "Weapon_Overcharged" (второй record, id 103) — НАМЕРЕННО сохранён,
    #    запись в meta.known_discrepancies проверена выше (ED-35/EXEC-F3);
    # 2) uuid грейдов переиспользуются между родственных blueprint'ов
    #    (12 групп, напр. все *_LightWeight g1-g5) — поэтому uuid НЕ
    #    проверяется на глобальную уникальность, уникален триплет
    #    (fdname, grade, uuid).
    dup_fd = {k: v for k, v in fd_counts.items() if v > 1}
    print("  INFO дубли fdname (сохранены дословно, задокументированы в "
          "meta.known_discrepancies): %r" % dup_fd)
    print("  INFO uuid во всём датасете: %d уникальных из %d грейд-записей "
          "(переиспользование — норма источника)"
          % (len(seen_uuids), sum(len(bp.get("grades", {})) for bp in bps
                                  if isinstance(bp.get("grades"), dict))))

    # 4. Статическая офлайн-проверка собственного исходника (§5.4 п.1).
    own = Path(__file__).read_text(encoding="utf-8")
    banned = re.findall(r"^\s*(?:import|from)\s+(requests|socket|urllib)\b",
                        own, re.M)
    check("сам тест-файл не импортирует requests/socket/urllib", not banned,
          str(banned))
    # Токен собирается фрагментами, чтобы статическая проверка не ловила
    # собственную строку-декларацию.
    net_token = "url" + "open"
    check("в тест-файле нет сетевых вызовов", net_token not in own)

    print("test_engineering_dataset_integrity: %d checks, %d провалов"
          % (CHECKS, FAILED))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())