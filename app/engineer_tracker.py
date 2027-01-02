"""app/engineer_tracker.py — трекер разблокировки инженеров (заказ F2-A).

«Что делать, чтобы открыть инженера X и получить ранг G5»: статические
требования (расположение, приглашение, unlock-задача, специализации, пороги
грейдов) — из датасета data/engineer_requirements.json (сборка
tools/knowledge/build_engineer_requirements.py; источник истины
knowledge/engineers.md + _expert_reports/night-04a-engineers-mechanics.md);
прогресс — из журнала игрока через app/journal_materials.py (read-only,
импортируются default_journal_dir/newest_journal_path/read_journal_snapshot —
код чтения журнала НЕ дублируется).

ЧЕСТНОСТЬ («неизвестно» ≠ 0):
- журнал недоступен/нет события EngineerProgress → progress.state =
  'no_journal_data' / 'no_engineer_data', материалы — status='unknown';
- инженер не найден в снимке журнала → state='not_in_journal' (статус
  неизвестен; это НЕ «не приглашён»);
- предмет unlock-задачи не резолвится каталогом материалов (коммодити,
  on-foot Assets/Data/Goods, Raw grade 4–5 вне material.csv) → ищется по
  unmatched-токенам снимка (нормализованное сравнение), иначе
  status='not_tracked'/'unknown' — дефицит НЕ заявляется;
- численный ранг/репутация инженера в событии EngineerProgress отсутствует
  (см. доку journal_materials) → rank=None, НЕ выдумывается;
- CR-цены ship-модов по grade'ам в источниках не найдены (GAPS ED-17) —
  в датасете null, порог прибыли G2–G5 помечен [ОЦЕНКА].

Без Qt, без сети. Путь к data/ — через app.paths.project_root() (frozen-safe).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from app import journal_materials
from app.paths import project_root
from app.ui_format import fmt_cr

DATA_RELPATH = ("data", "engineer_requirements.json")

# Значения Progress события EngineerProgress (Journal Manual v18/v31:
# Invited/Acquainted/Unlocked/Barred; плюс 'Known' встречается в старых
# записях/фикстурах) → внутреннее состояние. Неизвестные строки
# сохраняются как есть (state='raw:<строка>'), не гадаем.
_STATE_BY_PROGRESS = {
    "unlocked": "unlocked",
    "invited": "invited",
    "acquainted": "acquainted",
    "barred": "barred",
    "known": "known",
}
_STATE_RU = {
    "unlocked": "открыт (Grade 1 доступен)",
    "invited": "приглашён",
    "acquainted": "знаком (invited/acquainted)",
    "barred": "заблокирован (Barred)",
    "known": "известен",
    "no_journal_data": "нет данных журнала",
    "no_engineer_data": "в журнале нет события EngineerProgress",
    "not_in_journal": "нет записи в журнале — статус неизвестен",
}

_NORM_RE = re.compile(r"[\s_\-]+")


def requirements_path() -> Path:
    """data/engineer_requirements.json через project_root() (frozen-safe)."""
    return project_root().joinpath(*DATA_RELPATH)


def load_requirements(path=None) -> dict:
    """Датасет требований; fail-fast ValueError при отсутствии/битом файле."""
    p = Path(path) if path is not None else requirements_path()
    try:
        data = json.loads(Path(p).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError("датасет инженеров не читается: %s (%s)" % (p, exc)) \
            from exc
    except ValueError as exc:
        raise ValueError("датасет инженеров — битый JSON: %s (%s)"
                         % (p, exc)) from exc
    if not isinstance(data, dict) or not isinstance(
            data.get("engineers"), list) or not data["engineers"]:
        raise ValueError("датасет инженеров неполный: %s (нет списка "
                         "engineers)" % p)
    return data


def _norm_name(name) -> str:
    """Нормализация имени инженера/материала: регистр, кавычки, пробелы/
    дефисы/подчёркивания ('Tod \"The Blaster\" McQuinn' == FDevIDs-вариант)."""
    s = str(name or "").strip().lower()
    s = s.replace("'", '"').replace("“", '"').replace("”", '"')
    return _NORM_RE.sub(" ", s)


def _norm_token(token) -> str:
    """Нормализация для сравнения с unmatched-токенами журнала: все
    разделители убираются (журнал использует 'metaalloys'-подобные токены)."""
    s = str(token or "").strip().lower()
    return _NORM_RE.sub("", s)


def _progress_index(snapshot) -> dict:
    """{нормализованное имя инженера: запись journal_materials} из снимка.
    Пустой словарь, если события EngineerProgress нет."""
    index = {}
    for rec in (snapshot or {}).get("engineers") or []:
        if isinstance(rec, dict) and rec.get("name"):
            index[_norm_name(rec["name"])] = rec
    return index


def _item_status(item, snapshot, kind) -> dict:
    """Статус одного unlock-предмета по последнему снимку Materials.

    'unknown' (снимок недоступен) / 'ok' / 'shortage' (есть в каталоге и
    снимке) / 'approximate' (найден в unmatched-токенах — каталог материал
    не покрыл) / 'not_tracked' (каталог и снимок материал не покрывают —
    дефицит НЕ заявляется)."""
    name = item.get("name")
    need = item.get("count") or 0
    out = {"name": name, "count": need,
           "category": item.get("category") or "Unknown",
           "in_catalog": bool(item.get("in_catalog")),
           "have": None, "deficit": None,
           "status": "unknown", "status_ru": ""}
    if not isinstance(snapshot, dict) or not snapshot.get("available"):
        out["status_ru"] = "неизвестно — снимок Materials недоступен"
        return out
    counts = snapshot.get("counts_by_canonical_name") or {}
    if out["in_catalog"]:
        have = int(counts.get(name, 0))
        out["have"] = have
        if have >= need:
            out["status"] = "ok"
            out["status_ru"] = "есть %d из %d" % (have, need)
        else:
            out["status"] = "shortage"
            out["deficit"] = need - have
            out["status_ru"] = "есть %d из %d — не хватает %d" \
                               % (have, need, need - have)
        return out
    # вне каталога: ищем по unmatched-токенам снимка (нормализация)
    for um in snapshot.get("unmatched") or []:
        if isinstance(um, dict) and _norm_token(um.get("name")) \
                == _norm_token(name):
            have = int(um.get("count") or 0)
            out["have"] = have
            out["status"] = "approximate"
            if have >= need:
                out["status_ru"] = ("есть ~%d из %d (по нераспознанному "
                                    "токену журнала)" % (have, need))
            else:
                out["status"] = "shortage"
                out["deficit"] = need - have
                out["status_ru"] = ("есть ~%d из %d (по нераспознанному "
                                    "токену) — не хватает ~%d"
                                    % (have, need, need - have))
            return out
    out["status"] = "not_tracked"
    if kind == "onfoot":
        out["status_ru"] = ("не отслеживается: on-foot предметы "
                            "(Assets/Data/Goods) не покрыты снимком "
                            "Materials — проверьте вручную")
    else:
        out["status_ru"] = ("не отслеживается снимком Materials (материал "
                            "вне реестра или это коммодити) — проверьте "
                            "вручную")
    return out


def _unlock_overall(materials) -> dict:
    """Сводный статус unlock-материалов инженера: любой unknown/
    not_tracked → 'unknown' (честнее дефицита), иначе shortage/ok."""
    if not materials:
        return {"status": None, "label_ru": "unlock-задача не требует "
                                            "предметов (или нет данных)"}
    statuses = [m["status"] for m in materials]
    if any(s in ("unknown", "not_tracked", "approximate")
           for s in statuses):
        return {"status": "unknown",
                "label_ru": "часть предметов не подтверждена снимком "
                            "журнала — проверьте вручную"}
    if "shortage" in statuses:
        missing = ", ".join("%s — не хватает %d" % (m["name"], m["deficit"])
                            for m in materials if m["status"] == "shortage")
        return {"status": "shortage", "label_ru": "не хватает: %s" % missing}
    return {"status": "ok", "label_ru": "все предметы есть"}


def _fmt_unlock_static(eng) -> str:
    """Человекочитаемая unlock-задача из датасета (статика)."""
    unlock = eng.get("unlock") or {}
    parts = []
    for it in unlock.get("items") or []:
        parts.append("%s ×%d" % (it.get("name"), it.get("count") or 0))
    if unlock.get("credits_cr"):
        kind = {"vouchers": "ваучеры", "credits": "кредиты"}.get(
            unlock.get("kind"), "предметы/кредиты")
        parts.append("%s на %s CR" % (kind, fmt_cr(unlock["credits_cr"])))
    if unlock.get("note_ru"):
        parts.append("(%s)" % unlock["note_ru"])
    return "; ".join(parts) if parts else "не требуется / нет данных в " \
                                          "источнике"


def _next_step_ru(eng, state, materials_overall) -> str:
    """Следующий шаг разблокировки/ранга — по состоянию из журнала и
    статике датасета; без выдуманных фактов."""
    loc = eng.get("location") or {}
    where = "%s (%s %s)" % (loc.get("station"), loc.get("system"),
                            loc.get("body") or "")
    lines = []
    if state == "unlocked":
        if eng.get("kind") == "onfoot":
            lines.append("Инженер открыт. On-foot моды — единственного "
                         "качества: система Grade'ов недоступна, все моды "
                         "предлагаются сразу.")
        else:
            lines.append("Инженер открыт (Grade 1). Далее Grade 2–5 — "
                         "репутация: продавайте exploration data/"
                         "commodities/ваучеры у инженера; ориентиры "
                         "прибыли: G2 — 500 тыс., G3 — 2 млн, G4 — 8 млн, "
                         "G5 — 16 млн CR [ОЦЕНКА, один источник S1].")
            rules = ((eng.get("_dataset") or {}).get("meta") or {}) \
                .get("grade_rules") or {}
            if rules.get("ship_mod_cr_costs") is None:
                lines.append("CR-цены модов по grade'ам в источниках не "
                             "найдены (GAPS ED-17); состав материалов "
                             "grade'ов — см. раздел «Инженерия» по "
                             "конкретному модулю.")
        return " ".join(lines)
    if state == "barred":
        lines.append("По журналу инженер BARRED — контакт закрыт; "
                     "статус разблокировки недоступен.")
        return " ".join(lines)
    if state in ("invited", "acquainted", "known"):
        lines.append("По журналу: %s." % _STATE_RU.get(state, state))
    else:
        lines.append("Статус по журналу неизвестен (%s)."
                     % _STATE_RU.get(state, state))
        if eng.get("known_from_start"):
            if eng.get("kind") == "onfoot":
                lines.append("Инженер известён изначально: доберитесь до "
                             "%s." % where)
            else:
                lines.append("Инженер известён изначально: доберитесь до "
                             "%s (нужен Planetary Approach Suite)." % where)
        elif eng.get("referral_from"):
            lines.append("Нужна реферальная цепочка: сначала узнайте о "
                         "%s от %s." % (eng.get("name"),
                                        ", ".join(eng["referral_from"])))
        else:
            lines.append("Способ узнать об инженере — уточните в "
                         "источниках (в датасете не отмечен).")
    if loc.get("requires_permit"):
        lines.append("Внимание: PERMIT-система (%s)." % loc.get("system"))
    invite = eng.get("invite_requirement_ru")
    lines.append("Условия приглашения: %s." % (invite or "неизвестны"))
    lines.append("Unlock-задача: %s." % _fmt_unlock_static(eng))
    if materials_overall.get("status") in ("ok", "shortage", "unknown"):
        lines.append("Материалы unlock-задачи: %s."
                     % materials_overall["label_ru"])
    return " ".join(lines)


def _progress_for(eng, prog_index, snapshot) -> dict:
    """progress-блок инженера из снимка журнала (или честное 'нет данных')."""
    key = _norm_name(eng.get("name"))
    rec = prog_index.get(key)
    base = {"rank": None,
            "rank_note_ru": "числовой ранг/репутация в событии "
                            "EngineerProgress отсутствует — не выдумывается",
            "timestamp": None, "state": None, "state_ru": None}
    if not isinstance(snapshot, dict):
        base.update(state="no_journal_data",
                    state_ru=_STATE_RU["no_journal_data"])
        return base
    if snapshot.get("source_file_name") is None:
        base.update(state="no_journal_data",
                    state_ru=_STATE_RU["no_journal_data"])
        return base
    if not snapshot.get("has_engineer_progress"):
        base.update(state="no_engineer_data",
                    state_ru=_STATE_RU["no_engineer_data"])
        return base
    if rec is None:
        base.update(state="not_in_journal",
                    state_ru=_STATE_RU["not_in_journal"])
        return base
    raw = str(rec.get("progress") or "")
    state = _STATE_BY_PROGRESS.get(raw.strip().lower())
    if state is None:
        state = ("raw:%s" % raw) if raw else "unknown"
    base.update({
        "state": state,
        "state_ru": _STATE_RU.get(state, "прогресс из журнала: %s" % raw),
        "raw_progress": raw or None,
        "engineer_id_journal": rec.get("engineer_id"),
        "timestamp": rec.get("timestamp"),
    })
    return base


def engineer_entry(eng, dataset, snapshot) -> dict:
    """Полная карточка инженера: статика + прогресс из журнала + материалы
    unlock-задачи (есть/дефицит/честный unknown)."""
    prog_index = _progress_index(snapshot) if snapshot else {}
    progress = _progress_for(eng, prog_index, snapshot)
    materials = [_item_status(it, snapshot, eng.get("kind"))
                 for it in (eng.get("unlock") or {}).get("items") or []]
    overall = _unlock_overall(materials)
    entry = dict(eng)
    entry.pop("_dataset", None)
    entry["progress"] = progress
    entry["unlock_materials"] = materials
    entry["unlock_materials_overall"] = overall
    ctx = dict(eng)
    ctx["_dataset"] = dataset
    entry["next_step_ru"] = _next_step_ru(ctx, progress["state"], overall)
    if eng.get("disputed"):
        entry["disputed_ru"] = "; ".join(eng["disputed"])
    return entry


def _engineer_list(dataset, snapshot, include_onfoot=True):
    out = []
    for eng in dataset["engineers"]:
        if not include_onfoot and eng.get("kind") == "onfoot":
            continue
        out.append(engineer_entry(eng, dataset, snapshot))
    return out


def list_engineers(journal_dir=None, requirements=None,
                   include_onfoot=True) -> list:
    """Список инженеров с прогрессом и следующим шагом.

    journal_dir — папка журнала (None → ED_JOURNAL_DIR/стандартная, через
    journal_materials); requirements — предварительно загруженный датасет
    (None → load_requirements()). Журнал недоступен — не ошибка: у всех
    инженеров прогресс 'no_journal_data', материалы 'unknown'."""
    dataset = requirements if requirements is not None else load_requirements()
    snapshot = journal_materials.read_journal_snapshot(journal_dir)
    return _engineer_list(dataset, snapshot, include_onfoot)


def get_engineer(name_or_id, journal_dir=None, requirements=None):
    """Карточка одного инженера по имени (любимый регистр/кавычки) или
    EngineerID; None если не найден."""
    dataset = requirements if requirements is not None else load_requirements()
    snapshot = journal_materials.read_journal_snapshot(journal_dir)
    target = None
    if isinstance(name_or_id, int) or (isinstance(name_or_id, str)
                                       and name_or_id.isdigit()):
        want_id = int(name_or_id)
        target = next((e for e in dataset["engineers"]
                       if e.get("id") == want_id), None)
    if target is None and isinstance(name_or_id, str):
        want = _norm_name(name_or_id)
        target = next((e for e in dataset["engineers"]
                       if _norm_name(e.get("name")) == want), None)
    if target is None:
        return None
    return engineer_entry(target, dataset, snapshot)


def build_tracker(journal_dir=None, requirements=None) -> dict:
    """Сводка для UI: журнал + все инженеры + глобальные правила грейдов."""
    dataset = requirements if requirements is not None else load_requirements()
    snapshot = journal_materials.read_journal_snapshot(journal_dir)
    engineers = _engineer_list(dataset, snapshot)
    by_state = {}
    for e in engineers:
        st = e["progress"]["state"] or "unknown"
        by_state[st] = by_state.get(st, 0) + 1
    return {
        "journal_available": bool(snapshot.get("available")),
        "journal_unavailable_reason": snapshot.get("unavailable_reason"),
        "has_engineer_progress": bool(snapshot.get("has_engineer_progress")),
        "materials_timestamp": snapshot.get("timestamp"),
        "engineers": engineers,
        "summary_by_state": by_state,
        "grade_rules": (dataset.get("meta") or {}).get("grade_rules"),
        "onfoot_rules": (dataset.get("meta") or {}).get("onfoot_rules"),
        "dataset_verified_at": (dataset.get("meta") or {}).get("verified_at"),
    }