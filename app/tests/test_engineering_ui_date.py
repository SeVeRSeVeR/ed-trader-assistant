"""UI-тесты подвкладки «4. Инженерия (справка)» (вердикт 07 §5.1, EXEC-07-UI).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_engineering_ui_date.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и изолированные
ED_TRADER_USER_DATA/ED_JOURNAL_DIR до импорта PySide6/app — образец
test_tracker_ui.py:41-47).

Сеть не используется; реальные журналы/настройки игрока не трогаются;
save_settings мокается (запись в профиль не производится).

Покрытие (§5.1, строка test_engineering_ui_date.py):
  (а) плашка-источник содержит meta.dataset_date датасета ДОСЛОВНО +
      короткий коммит + обязательные фразы «односторонний справочник» /
      «на итоги фита не влияют» (OI-5 — обязательность пометки как
      тестовое требование);
  (б) без датасета (load_dataset замокан в None) — честный fallback-текст
      §4.4 дословно, таблица пуста (ноль чисел), чекбокс скрыт;
  (в) регрессия оговорок: дословные фразы «Инженерия и питание/тепло в
      бою не моделируются.» (app/fit_engine.py:694) и «инженерия и питание
      в бою не моделируются» (тултип fit-таблицы app/window.py) НЕ
      удалены — оговорки дополняются, а не заменяются (OI-6);
  (г) итоговые характеристики базового фита не изменились после операций
      с чекбоксом (пересчёта нет — инвариант по определению, OI-6):
      ft_summary_label/ft_power_label/ft_comp_label не меняются,
      чекбокс добавляет/скрывает лишь колонку справочной таблицы;
  доп.: подвкладка №4 создана (4-я, дословное имя), тема помощи №36
      существует с дословным заголовком, 36 в _HELP_SECTIONS, указатель
      в теме №36/№16 addition-only.

Статус датасета: если data/engineering/engineering_modifications.json ещё
не создан (EXEC-07-DATA) — часть (а) помечается «ОЖИДАЕТ датасета» и не
падает; остальные проверки выполняются всегда.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ROOT_TMP = tempfile.mkdtemp(prefix="ed_eng_ui_date_")
os.environ.setdefault("ED_TRADER_USER_DATA",
                      str(Path(_ROOT_TMP) / "userdata"))
os.environ.setdefault("ED_JOURNAL_DIR",
                      str(Path(_ROOT_TMP) / "journal_empty"))
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _make_window():
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    return MainWindow(FakeDataLayer(), default_settings(), None)


def _real_dataset_meta():
    """meta реального датасета или None (датасет ещё не создан)."""
    from app import engineering_lookup as el
    p = el.dataset_path()
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    meta = data.get("meta") if isinstance(data, dict) else None
    return meta if isinstance(meta, dict) else None


def test_subtab_created_and_topic36():
    """Подвкладка «4. Инженерия (справка)» — 4-я в ft_subtabs; тема №36 в
    _help_topics с дословным заголовком (§4.5); 36 в _HELP_SECTIONS."""
    win = _make_window()
    try:
        # N6 (вечерний batch 2026-12-29): добавлена 5-я подвкладка
        # «5. Инженерия-расчёт [ОЦЕНКА]» — имена 1-4 НЕ сдвинуты.
        # night-fit W2 (2027-01-02): 6-я подвкладка «6. Тиры по цели» в конец
        # (WAVE-2.md §4.1) — индексы 0–4 прежних подвкладок не сдвинуты.
        # night-fit W3 (2027-01-02): 7-я подвкладка «7. Синтез и ресурсы» в конец
        # (WAVE-3.md §4.3) — прежние индексы по-прежнему не сдвинуты.
        check(win.ft_subtabs.count() == 7,
              "ft_subtabs: 7 подвкладок (получено %d)" % win.ft_subtabs.count())
        check(win.ft_subtabs.tabText(3) == "4. Инженерия (справка)",
              "имя 4-й подвкладки дословно: %r" % win.ft_subtabs.tabText(3))
        check(win.ft_subtabs.tabText(4) == "5. Инженерия-расчёт [ОЦЕНКА]",
              "имя 5-й подвкладки дословно (N6): %r" % win.ft_subtabs.tabText(4))
        titles = [t for t, _x in win._help_topics]
        t36 = [t for t in titles if t.startswith("36.")]
        check(len(t36) == 1, "тема №36 ровно одна: %s" % t36)
        check(t36[0] == ("36. «Инженерия (справка)» — что показывает "
                         "подвкладка и почему итоги фита не меняются"),
              "заголовок темы №36 дословно (§4.5): %r" % t36[0])
        body = dict(win._help_topics)[t36[0]]
        for frag in ("1. Где: вкладка «Оснащение (фит)»",
                     "2. Что в таблице",
                     "3. Это СПРАВОЧНИК",
                     "4. Существующие оговорки дополняются, а не заменяются",
                     "5. Данные: источник и дата снимка",
                     "6. Галочка «Показывать «с инженерией» в таблице "
                     "[ОЦЕНКА]»",
                     "7. Если файл данных отсутствует"):
            check(frag in body, "теза №36 fragment: %r" % frag[:40])
        sec_nums = dict(win._HELP_SECTIONS)
        union = {n for nums in sec_nums.values() for n in nums}
        check(36 in union, "36 присутствует в _HELP_SECTIONS")
        # Addition-only указатель в теме про фит (№16).
        t16 = [t for t in titles if t.startswith("16.")][0]
        body16 = dict(win._help_topics)[t16]
        check("подвкладка «4. Инженерия (справка)»" in body16,
              "тема №16 дополнена указателем на подвкладку (addition-only)")
        check("Не моделируются инженерия и питание/тепло в бою." in body16,
              "исходная оговорка темы №16 НЕ заменена")
    finally:
        win.close()


def test_plate_dataset_date():
    """(а) Плашка содержит meta.dataset_date из датасета ДОСЛОВНО +
    короткий коммит + обязательные фразы (OI-5). Если датасет ещё не
    создан — «ОЖИДАЕТ датасета» (тест не падает)."""
    meta = _real_dataset_meta()
    if meta is None:
        print("ОЖИДАЕТ датасета: data/engineering/"
              "engineering_modifications.json не найден (EXEC-07-DATA)")
        return
    date = str(meta.get("dataset_date") or "")
    sha = str(meta.get("commit_sha") or "")
    check(bool(date), "meta.dataset_date непустой в датасете")
    win = _make_window()
    try:
        plate = win.ft_eng_source_label.text()
        check(date in plate,
              "плашка содержит dataset_date дословно %r: %r" % (date, plate))
        check(sha[:7] in plate,
              "плашка содержит короткий коммит %r: %r" % (sha[:7], plate))
        for frag in ("Данные инженерии: источник от",
                     "coriolis-data blueprints",
                     "личное справочное извлечение",
                     "односторонний справочник",
                     "на итоги фита не влияют"):
            check(frag in plate, "плашка §4.4 fragment: %r" % frag)
        # Строка > 0 при наличии датасета (справочник работает).
        check(win.ft_eng_table.rowCount() > 0,
              "таблица непуста при наличии датасета (%d строк)"
              % win.ft_eng_table.rowCount())
    finally:
        win.close()


def test_plate_fallback_without_dataset():
    """(б) Без датасета: честный fallback-текст §4.4 дословно, таблица
    пуста (ноль чисел), чекбокс скрыт; исключение НЕ пробрасывается."""
    import app.engineering_lookup as el
    with mock.patch.object(el, "load_dataset", lambda *a, **k: None):
        win = _make_window()
    try:
        expected = ("Справочник инженерии недоступен: файл данных не найден "
                    "или повреждён. Инженерные модификации в расчётах фита "
                    "не моделируются — подробнее: «Помощь», тема "
                    "«Инженерия…». Остальные экраны фита не меняются.")
        plate = win.ft_eng_source_label.text()
        check(plate == expected,
              "fallback-плашка дословно (§4.4): %r" % plate)
        check(win.ft_eng_table.rowCount() == 0,
              "без датасета таблица пуста (ноль чисел): %d строк"
              % win.ft_eng_table.rowCount())
        check(win.ft_eng_apply_chk.isHidden(),
              "чекбокс скрыт при отсутствии датасета (§4.4)")
    finally:
        win.close()


def test_regressions_caveats_not_replaced():
    """(в) Дословные оговорки НЕ удалены (OI-6): fit_engine.py:694 и
    тултип fit-таблицы window.py; плюс addition-only указатель в
    заметках fit_engine."""
    fe_src = (ROOT / "app" / "fit_engine.py").read_text(encoding="utf-8")
    check("Инженерия и питание/тепло в бою не моделируются." in fe_src,
          "оговорка fit_engine.py:694 на месте (дословно)")
    # Указатель добавлен в ТОТ ЖЕ notes-элемент (фрагмент внутри одного
    # строкового литерала — в исходнике текст разбит на склейки).
    check("«4. Инженерия (справка)» на вкладке «Оснащение (фит)»." in fe_src,
          "fit_engine дополнен указателем на подвкладку (addition-only)")
    win_src = (ROOT / "app" / "window.py").read_text(encoding="utf-8")
    check("инженерия и питание в бою не моделируются" in win_src,
          "тултип fit-таблицы (window.py ~11497) НЕ заменён")


def test_totals_unchanged_by_checkbox():
    """(г) Операции с чекбоксом НЕ меняют итоговые характеристики фита
    (пересчёта нет — инвариант OI-6): ft_summary_label/ft_power_label/
    ft_comp_label идентичны до и после; чекбокс добавляет/скрывает лишь
    колонку справочной таблицы; состояние уходит в settings."""
    import app.window as wm
    saved = []
    with mock.patch.object(wm, "save_settings",
                           lambda s, path=None: saved.append(s)):
        win = _make_window()
    try:
        summary_before = win.ft_summary_label.text()
        power_before = win.ft_power_label.text()
        comp_before = win.ft_comp_label.text()
        check(bool(summary_before),
              "базовый фит посчитан (ft_summary_label непустой)")
        chk = win.ft_eng_apply_chk
        if chk.isHidden():
            # Датасета нет — проверка инварианта на скрытом чекбоксе.
            print("ОЖИДАЕТ датасета: чекбокс скрыт (fallback), инвариант "
                  "итогов тривиален")
        else:
            chk.setChecked(True)
            check(win.ft_eng_table.columnCount() == 7,
                  "чекбокс ВКЛ: 7 колонок (получено %d)"
                  % win.ft_eng_table.columnCount())
            check(win.ft_eng_table.horizontalHeaderItem(6) is not None
                  and win.ft_eng_table.horizontalHeaderItem(6).text()
                  == "С инженерией (значения по grade)",
                  "заголовок 7-й колонки дословно (§4.3)")
            chk.setChecked(False)
            check(win.ft_eng_table.columnCount() == 6,
                  "чекбокс ВЫКЛ: 6 колонок (получено %d)"
                  % win.ft_eng_table.columnCount())
        check(win.ft_summary_label.text() == summary_before,
              "ft_summary_label НЕ изменился (OI-6: пересчёта нет)")
        check(win.ft_power_label.text() == power_before,
              "ft_power_label НЕ изменился (энергобаланс не тронут)")
        check(win.ft_comp_label.text() == comp_before,
              "ft_comp_label НЕ изменился")
        if saved:
            check(saved[-1].engineering_show_mods is False,
                  "settings.engineering_show_mods сохранён (False после "
                  "снятия галочки)")
    finally:
        win.close()


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    for t in tests:
        t()
        print("OK: %s" % t.__name__)
    print("RESULT: PASS — %d проверок в %d тестах" % (CHECKS, len(tests)))
    return 0


if __name__ == "__main__":
    sys.exit(main())