# tools/sync — скрипты синхронизации данных (Elite Dangerous)

Stdlib-only скрипты загрузки датасетов: статика кораблей и модулей, CSV-реестры ID,
снимки рыночной экономики. Результаты — в `data/`, состояние — `data/sync_state.json`,
журнал — `logs/sync.log`.

**Изоляция путей (вердикт 04 W1-B, инцидент [35]):** при заданном
`ED_TRADER_USER_DATA` ВСЕ рантайм-записи (результаты синка, `sync_state.json`,
`logs/sync.log`, снимки, выходы пересборки `build_db.py`) — под профилем
(`<ED_TRADER_USER_DATA>/data`, `<…>/logs`, `<…>/knowledge`); репозиторий —
только чтение (датасеты читаются из репозиторного `data/`: «сначала профиль,
репозиторий-fallback»). Env не задан (продакшн/дистрибутив) — поведение без
изменений: пути как выше. При активном изоляции в лог пишется строка
«Изоляция профиля активна: записи sync/rebuild — в `<профиль>`».
Контракт и места — `docs/db-rules.md` («Изоляция репозиторных путей»).

## 1. Запуск

```
python tools/sync/run_all.py
```

Из корня проекта. `run_all.py` последовательно вызывает `fetch_ships` →
`fetch_modules` → `fetch_economy`, затем пересобирает БД (см. раздел 6);
каждый синхронизатор можно запустить отдельно:
`python tools/sync/fetch_ships.py`, `fetch_modules.py`, `fetch_economy.py`.

Коды возврата: **0** — всё ok; **1** — есть ошибки (синхронизация упала; для economy —
не загружена ни одна система); **2** — economy partial (часть систем не грузилась).

## 2. Источники

| Источник | URL | Что качает | Куда | Лицензионная оговорка |
|---|---|---|---|---|
| EDCommons | `raw.githubusercontent.com/uruskan/EDCommons/main/facts/ships.json` | 49 кораблей | `data/ed_commons/ships.json` | **LICENSE отсутствует** (ED-6); использовать с осторожностью |
| EDCD/coriolis-data | github.com/EDCD/coriolis-data (ветка develop, zip) | характеристики модулей, слоты кораблей | `data/coriolis/{modules,ships}/` | данные — собственность Frontier Developments (NOASSERTION), права на перераспределение не уточнены (ED-6) |
| EDCD/FDevIDs | `raw.githubusercontent.com/EDCD/FDevIDs/master/` | CSV: outfitting, shipyard, commodity, economy | `data/fdevids/*.csv` | справочник ID↔symbol, без цен и характеристик |
| Spansh API | `https://spansh.co.uk/api` (`/search/systems`, `/dump/{id64}`) | цены/спрос/предложение рынков, фракции, экономика систем | `data/economy/snapshots/<дата>/` | условия использования API не проверены; rate-limit не документирован (ED-8) |

Подробности — `docs/sources.md` (разделы A–C, примечания) и №42 про shipyard/outfitting.

### Синхронизация наличия кораблей и модулей на станциях (по запросу из приложения)

`tools/sync/fetch_equipment.py` **не входит в `run_all.py`**: он вызывается из приложения
(`sync_service.fetch_equipment_data` / воркер вкладок «Где купить» и «Оснащение (фит)»)
под конкретную систему-точку игрока. Источник — Spansh `POST /api/stations/search`
(две серверные фазы `has_outfitting=True` и `has_shipyard=True, has_outfitting=False`,
пауза ≥2 с, пагинация `page=0` размером до 200). Статус пишется в `sync_state.json` под
ключом `equipment_spansh`; приложение сохраняет срез в `local_cache.db` (не в `ed.db`).
Примеры CLI (после завершения сеть из приложения не нужна — поиск идёт по SQLite):

```
python tools/sync/fetch_equipment.py --anchor "HIP 97950" --radius 20
python tools/sync/fetch_equipment.py --anchor "HIP 97950" --only-system --force
```

### Точечная догрузка цен из EDDN (community-архив) — по желанию из приложения

`tools/sync/fetch_eddn.py` **не входит в `run_all.py`**: вызывается из приложения
синхрон-модулем `eddn_prices` (чекбокс «Цены из EDDN (commodity-архив)» в меню
«Синхронизировать…», по умолчанию ВЫКЛ). Источник — сторонний community-архив
edgalaxydata.space (eddn-lookup-v2: `/stations/{name}` + точечные `/events` с
фильтром схемы `commodity/3`); пауза `PAUSE_S=2`, offline-гейт по настройкам.
Запись истории — через существующий `market_store.append_history` (модуль не
правился); статус — `sync_state.json`, ключ `eddn_prices`, статусы
`ok`/`empty`/`partial`/`error`/`skipped` (`empty` — «свежих сообщений по
выбранным станциям нет», легитимный статус, не ошибка). Ограничения стороннего
сервиса (без SLA/rate-limit-документации, неравномерное покрытие станций) —
GAPS ED-38. Пример CLI (после завершения сеть из приложения не нужна):

```
python tools/sync/fetch_eddn.py --anchor "HIP 97950" --max-stations 30
python tools/sync/fetch_eddn.py --system "HIP 97950" --min-date-days 14
```

## 3. Артефакты

- `data/ed_commons/ships.json` — перезаписывается целиком.
- `data/coriolis/{modules,ships}/` — каталог `data/coriolis/` пересоздаётся при каждой
  синхронизации (старое удаляется).
- `data/fdevids/` — `outfitting.csv`, `shipyard.csv`, `commodity.csv`, `economy.csv`.
- `data/economy/systems.json` — JSON-массив имён систем для экономики; создаётся с
  `["Sol"]`. **Расширение:** дописать имена в массив (напр. `["Sol", "Alpha Centauri"]`);
  при некорректном содержимом — fallback на `["Sol"]` с WARN в лог.
- `data/economy/snapshots/<дата UTC>/` — дамп Spansh на систему: `<имя>_<id64>.json`
  (станции, commodities, фракции; поле `date` — свежесть данных). Правила снимков —
  `docs/db-rules.md` §2.
- `data/economy/latest.txt` — макс. `data_date` по системам.
- `data/sync_state.json` — последняя синхронизация каждого источника: `last_sync` (ISO UTC),
  `status` (`ok`/`partial`/`error`) + детали (`ships`, `modules`/`ships`, `files`/`rows`,
  `systems_ok`/`systems_failed`/`snapshot`/`data_date`). Пишется через `sync_common.mark()`.
- `logs/sync.log` — `<timestamp> [уровень] [источник] сообщение`.

## 4. Регулярность

Статика меняется редко — достаточно запуска раз в неделю/по патчу игры. **Экономика
требует частого обновления**: данные Spansh агрегируются из EDSM/EDDN, свежие ~1 сутки;
снимок старше — устаревший.

Паузы: rate-limit Spansh не документирован и не проверен эмпирически (ED-8); в скриптах —
пауза 2 с между системами (`PAUSE_S`) и до 3 повторов с растущей паузой при сбоях
(`sync_common.http_get`). Не уменьшайте паузу и не добавляйте параллелизм без проверки.

Автосохранение/расписание (Windows Task Scheduler и т.п.) НЕ настраивать — по решению
пользователя (2026-12-27, журнал решений docs/decision-log.md): автообновление будет реализовано в
будущем приложении. Сейчас запуск — ручной: `python tools/sync/run_all.py`.

## 5. Проверка после запуска

- `data/sync_state.json`: `status=ok` у всех источников; `last_sync` — свежий.
- `spansh_economy`: `ok` — все системы; `partial` — смотреть `systems_failed`, перезапустить;
  `error` — ни одна система не грузилась.
- `data_date` / `data/economy/latest.txt` — свежесть данных. **Устаревание:** если
  `latest.txt` старше `STALE_DAYS=2` дней — WARN в лог; переснять экономику.
- `logs/sync.log` — ERROR/WARN запуск.

## 6. Локальная БД `knowledge/ed.db`

Пересборка БД встроена в конвейер — два эквивалентных способа полного запуска
(из корня проекта):

```
python tools/knowledge/build_db.py     # sync источников + пересборка ed.db
python tools/sync/run_all.py           # те же три синхронизации + пересборка ed.db
```

- `run_all.py` после успешных синхронизаций вызывает `build_db.build(skip_fetch=True)`
  (данные только что обновлены, повторный sync не нужен). Если синхронизация упала (rc=1),
  пересборка не запускается; economy partial (rc=2) — пересборка по текущим снимкам.
- `build_db.py --skip-fetch` — пропустить sync и собрать БД из текущих `data/`
  (например, после ручной правки датасета или офлайн).
- БД лежит в `knowledge/ed.db` (производный кэш; правило «только полная пересборка» —
  `docs/db-rules.md`). Сборка идемпотентна: при неизменных источниках sha256 файла
  совпадает (пишется в `data/sync_state.json`, запись `ed_db`).
- Acceptance внутри сборки (fail-fast): ships=49; модулей ≥90; outfitting ≥1200;
  commodities Sol ≥900; spot-check 'adder'/'Hpt_BeamLaser_Fixed_Small'/'Gold' в Sol;
  `foreign_key_check` пуст. Провал = exit 1, `ed.db` не тронут.
- Схема, provenance и эталонные SQL — `tools/knowledge/README.md`.

## 7. Ссылки

- `docs/sources.md` — реестр источников, ограничения, проверка доступности.
- `knowledge/GAPS.md` — ED-6 (лицензии), ED-8 (rate-limit Spansh).
- `docs/db-rules.md` — правила снимков и БД; `tools/knowledge/README.md` — схема ed.db.