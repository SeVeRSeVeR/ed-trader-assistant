# tools/tests/ — запуск тестов проекта

## run_target_tests.py — целевой запуск и smoke-гейт

Быстрый gate для рабочих сессий (выбор smoke-набора:
`_expert_reports/20270102-fit-night/final-tests-optimization.md` §5.1):

```
python tools/tests/run_target_tests.py            # smoke-набор: 17 файлов, ~6–7 с
python tools/tests/run_target_tests.py app/tests/test_fit_engine.py [...]  # только указанные
```

Изоляция как у `app/tests/run_all.py`: отдельный подпроцесс на файл, cwd=корень
репозитория, `QT_QPA_PLATFORM=offscreen`, `PYTHONIOENCODING=utf-8`, `QT_QPA_FONTDIR`
снимается, временные `ED_TRADER_USER_DATA` и пустая `ED_JOURNAL_DIR`.

Smoke-набор покрывает контракты ядра (фит/экономика/трейд/данные/тиры), рендер и
состояния UI (рендер/трей/вкладки/loading-error-empty, тиры, оверлей, поиск модулей),
изоляцию профиля/репозитория и консистентность версий. Тяжёлые GUI-сценарии и
timing-тесты исключены.

**Регламент:** быстрый gate — smoke-набор (или целевые файлы задачи); полный
`python app/tests/run_all.py` — только ГЧ на закрытие волны/пакета.

## run_all.py (в app/tests/) — параллелизация с 2027-01-02

Пул воркеров (по умолчанию min(8, CPU), переопределение `RUN_ALL_JOBS`), свой
временный профиль на каждый тест-файл; timing-чувствительные тесты
(`test_build_db_lock`, `test_rebuild_serial_guard`, `test_sync_terminate`,
`test_wm_d1_*`, `test_wm_d2_*`) — последовательная дорожка до параллельной фазы.
Полный прогон: 201 файл, ~45–60 с (было ~180 с последовательно).