# tools/knowledge — пересборка локальной БД (Elite Dangerous)

## 1. Запуск

```
python tools/knowledge/build_db.py              # полный конвейер: sync источников + пересборка БД
python tools/knowledge/build_db.py --skip-fetch # без sync: сборка из текущих data/
```

Из корня проекта. Один конвейер = один запуск: сначала обновляются датасеты
(переиспользуются модули `tools/sync`: ships → modules+fdevids → economy), затем
полная пересборка `knowledge/ed.db`:

`knowledge/ed.db.tmp` → `PRAGMA foreign_keys=ON` → вставки → `PRAGMA foreign_key_check`
(должен быть пуст) → acceptance-набор (fail-fast) → `VACUUM` → атомарный `os.replace`
в `knowledge/ed.db`. При падении целевой файл не повреждается.

Эквивалентный полный запуск: `python tools/sync/run_all.py` — три синхронизации +
пересборка БД (вызывает `build_db.build(skip_fetch=True)`).

Коды возврата: 0 — успех; 1 — сбой синхронизации или acceptance.
Журнал и статус: `logs/sync.log`, запись `ed_db` в `data/sync_state.json`
(`sha256`, число строк по таблицам).

## 2. Схема (11 таблиц)

| Таблица | Источник | Ключ / ключевые колонки |
|---|---|---|
| `ships` | `data/ed_commons/ships.json` (49) | PK `id` ('adder'); name, manufacturer, pad_size, hull_mass_t, base_armour/shield, speed, retail_cost_cr, слоты (`*_json`), `game_version` (из evidence) |
| `modules` | `data/coriolis/modules/{hardpoints,standard,internal}/*.json` (1019) | PK `(category, grp, id)`; symbol (индекс, НЕ уникален — 61 дубль), name, class, rating, mount, cost, mass, power, integrity, damage, rng, falloff, `extra_json` (прочие поля варианта) |
| `ship_slots` | `data/coriolis/ships/ship-slots.json` (1388) | PK `(ship, slot_category, slot_index)`; slot_name, slot_class, `eligible_json` |
| `fdev_outfitting` | `data/fdevids/outfitting.csv` (1260) | PK `id`; symbol (индекс), category, name, ship (имя корабля; '' = доступен всем), class, rating |
| `fdev_shipyard` | `data/fdevids/shipyard.csv` (50) | PK `id`; symbol, name |
| `fdev_commodity` | `data/fdevids/commodity.csv` (270) | PK `id`; symbol, category, name |
| `fdev_economy` | `data/fdevids/economy.csv` (17) | PK `id` ('$economy_Agri;' и т.п.); name |
| `econ_systems` | снимки Spansh (самый свежий дамп на систему) | PK `id64`; name, координаты, allegiance/government, primary/secondary_economy, security, population, `data_date` |
| `econ_factions` | там же | PK `(system_id64, name)`; influence, state |
| `econ_markets` | там же (станции) | PK `(system_id64, station_id)`; station_name/type, pads, `economies_json`, `market_update_time`, `data_date` |
| `econ_commodities` | там же (`market.commodities[]`) | PK `(system_id64, station_id, symbol)`; buy_price, sell_price, demand, supply, `data_date`; FK → `econ_markets` |

Provenance везде: `source` — путь к датасету (для модулей — конкретный файл);
`verified_at` — для статики дата последней синхронизации источника
(`data/sync_state.json`), для экономики — поле `date` дампа Spansh (не дата запуска).

Не тащим в БД (правило 4 db-rules): описания модулей (`ukDiscript`/`info` — проза),
`bodies` дампа (транзиентные координаты светил), списки `services`/`shipyard`/
`outfitting` станций (переснимаются каждый цикл; при надобности — отдельная задача),
bulkheads/defaults из `data/coriolis/ships/*.json` (статика кораблей закрыта таблицей
`ships` из EDCommons; кросс-валидация coriolis-пропертей — возможная будущая задача).

## 3. Acceptance (fail-fast, внутри сборки)

ships = 49; модулей ≥ 90; ship_slots ≥ 1000 (у adder = 22); fdev_outfitting ≥ 1200;
shipyard ≥ 49; commodity ≥ 250; economy ≥ 17; систем ≥ 1; commodities Sol ≥ 900;
spot-check: корабль 'adder' с retail_cost_cr > 0; модуль 'Hpt_BeamLaser_Fixed_Small'
с cost > 0; 'Gold' в Sol с buy_price > 0 и sell_price > 0; `foreign_key_check` пуст.
Расхождение = стоп и доклад (правило 6), `ed.db` при этом не тронут.

## 4. Эталонные SQL-запросы (правило 5 db-rules)

```sql
-- Топ-5 кораблей по цене:
SELECT id, name, retail_cost_cr FROM ships ORDER BY retail_cost_cr DESC LIMIT 5;

-- Все фиксированные Beam-лазеры (урон/дистанция/цена); специфичные поля — через JSON1:
-- mount: 'F' = Fixed, 'G' = Gimbal, 'T' = Turret.
SELECT symbol, name, damage, falloff, cost,
       json_extract(extra_json, '$.clip') AS clip
FROM modules WHERE symbol LIKE 'Hpt_BeamLaser%' AND mount = 'F';

-- Совместимые с корабём модули (через реестр FDevIDs):
SELECT o.symbol, o.name, o.class, o.rating, m.cost, m.mass
FROM fdev_outfitting o LEFT JOIN modules m ON m.symbol = o.symbol
WHERE o.ship = 'Sidewinder' OR o.ship = ''
ORDER BY o.category, o.class;

-- Слоты корабля:
SELECT slot_category, slot_index, slot_name, slot_class, eligible_json
FROM ship_slots WHERE ship = 'adder' ORDER BY slot_category, slot_index;

-- Лучшая цена продажи Gold в Sol (маржа к buy в той же станции):
SELECT m.station_name, c.buy_price, c.sell_price, c.sell_price - c.buy_price AS margin
FROM econ_commodities c JOIN econ_markets m
  ON m.system_id64 = c.system_id64 AND m.station_id = c.station_id
JOIN econ_systems s ON s.id64 = c.system_id64
WHERE s.name = 'Sol' AND c.symbol = 'Gold' AND c.buy_price > 0
ORDER BY margin DESC;

-- Свежесть экономики:
SELECT name, data_date, source, verified_at FROM econ_systems;
```

## 5. Проверка после пересборки

- `data/sync_state.json`: `ed_db.status = ok`, `sha256` записан.
- `logs/sync.log`: нет ERROR; WARN про дубли symbol модулей — ожидаемый (данные coriolis).
- Повторный запуск при неизменных источниках даёт побитово идентичный `ed.db`
  (сверка: `sha256sum knowledge/ed.db` до и после).