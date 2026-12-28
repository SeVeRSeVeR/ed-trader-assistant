# Реестр источников (docs/sources.md)

Правило накопления (из PoE2Builds §7): все найденные рабочие методы доступа к ресурсам
(URL/API-эндпоинты, обязательные заголовки, особенности Cloudflare/rate-limit/
авторизации, структура ответа) сразу фиксируются здесь с датой — чтобы следующие сессии
не искали их заново.

Формат записи: №, дата проверки, ресурс, URL/эндпоинт, метод доступа, что даёт, ограничения.
Проверка: ресёрч-сабагенты (agent-0/1/2/3, 2026-12-27) + личная curl-сверка главного агента (2026-12-27).
Легенда статусов: ✅ лично проверено curl; ⚠️ проверено сабагентом, лично не повторено; ❌ недоступно/мертво.

## A. Системы, станции, фракции

| № | Дата | Ресурс | URL / эндпоинт | Метод доступа | Что даёт | Ограничения |
|---|---|---|---|---|---|---|
| 1 | 2026-12-27 | EDSM | `https://www.edsm.net/api-v1/system?systemName=<имя>[&showInformation=1]`; также `/api-v1/systems`, `/sphere-systems` (≤100 ly), `/cube-systems` (≤200 ly) | публичный JSON API, ключ не нужен | ✅ системы, координаты, станции; с showInformation=1: allegiance/government/faction/factionState/population/security/**economy/secondEconomy** (типы экономики систем)/reserve — **лично проверено** (Sol: Refinery/Service/Common) | Rate-limit: серия быстрых запросов → 503; api-logs-v1 — 360 запросов/час. Веб-доки и nightly-дампы — 403 из curl (бот-защита; один сабагент получил 403 и на API — поведение нестабильно, соблюдать паузы). Это метаданные, НЕ цены рынков |
| 2 | 2026-12-27 | Spansh API | доки `https://docs.spansh.co.uk/` (OpenAPI 3.1, v3.9.4); эндпоинты `/api/stations`, `/api/nearest`, `/api/search`, `/api/dump/{id64}`, торговое: `/api/trade/route` (POST), `/trade/loops`, `/trade/enroute`, `/riches/route`; асинхронные jobs `/api/results/{job}` | публичный JSON REST, без ключа | ✅ **цены рынков станций + готовые торговые маршруты** (основной источник экономики); данные агрегируются из EDSM/EDDN | ✅ доки и /api/stations — 200 лично. Rate-limit в спеке не заявлен — не проверен эмпирически (перед массовыми запросами — паузы); свежесть загрузок (лаг) не проверена |
| 3 | 2026-12-27 | Inara | https://inara.cz/ ; API-доки inara.cz/elite/inara-api/ | JSON API, нужен API-ключ | заявлены рынки и детализация BGS | ❌ 503 из окружения (бот-защита, UA не помог); требуется playwright MCP/браузер пользователя; формат/свежесть не проверены |

## B. Статика: корабли, модули, товары (справочники)

| № | Дата | Ресурс | URL / эндпоинт | Метод доступа | Что даёт | Ограничения |
|---|---|---|---|---|---|---|
| 4 | 2026-12-27 | **EDCD/coriolis-data** (модули) | github.com/EDCD/coriolis-data; JSON: `modules/hardpoints/`, `modules/standard/`, `modules/internal/`, `ships/` (48 файлов) | git/raw GitHub | ✅ полная статика модулей: cost, mass, power, damage, range, integrity, rating, class, mount, symbol, edID; слоты кораблей. Экосистема coriolis.io v4.1.27 (данные 2026-12-21) | ⚠️ ветка develop свежее master (push 2026-10-25 лично / develop 2026-12-27 по отчёту); **лицензия NOASSERTION**: данные — собственность Frontier Developments, код MIT — права на перераспределение уточнить |
| 5 | 2026-12-27 | **EDCD/FDevIDs** (реестры ID) | github.com/EDCD/FDevIDs (ветка **master**); `outfitting.csv`, `shipyard.csv`, `commodity.csv`, `economy.csv`, `engineers.csv` и др. | CSV raw GitHub | ✅ карта «id ↔ symbol ↔ категория ↔ ship ↔ class ↔ rating ↔ entitlement»; колонки outfitting.csv лично проверены (115 КБ, ~1260 строк); push 2026-12-12 | Без характеристик и цен — только справочник соответствий |
| 6 | 2026-12-27 | EDCommons | github.com/uruskan/EDCommons; `facts/ships.json` (лично: 200, 68.5 КБ, **список из 49 кораблей**: id, journal_symbol, fdev_id, name, manufacturer, pad_size, hull_mass_t, base_armour, base_shield_mj, hardness, speed_ms, boost_ms, pitch/roll… + retail_cost_cr, слоты); также modules (939), commodities, engineers, blueprints | JSON + схема + CSV-зеркала + zstd-бандл | ✅ чистый JSON-датасет со всей структурой кораблей; evidence-поля (игра 4.5.x, наблюдение 2026-12-21) | ❌ **LICENSE отсутствует (404 лично)**; репозиторий создан 2026-12-21, 0 звёзд — юридические условия и зрелость не подтверждены; использовать с осторожностью/после уточнения у автора |
| 7 | 2026-12-27 | Elite-Dangerous-Almanac/Almanac-Core | github.com/Elite-Dangerous-Almanac/Almanac-Core; `data/equipment/` (weapons, upgrades, modifications, suits, tools) + SOURCES.md | JSONC, курированные датасеты | provenance-подход с пинами SHA-256 и датами acquisition (образец для нашего db-rules); push 2026-12-26 | ⚠️ лицензия NOASSERTION — читать ATTRIBUTIONS.md перед заимствованием; состав не проверялся лично |
| 8 | 2026-12-27 | EDSY (planer) | edsy.org | SPA; данные в JS-бандлах | Outfitting-планер (сборки, цены модулей/кораблей); last-modified 2026-08-29 | Чистого API/датасета нет; код CC BY-NC 4.0, игровые данные — Frontier |
| 9 | 2026-12-27 | Elite Dangerous Wiki (Fandom) | **elite-dangerous.fandom.com** (с дефисом; слаг без дефиса мёртв); MediaWiki `api.php` | HTML/wikitext, нужен браузерный UA (голый curl → 403) | ✅ (сабагент) страницы Ships/Outfitting/Commodities: таблицы характеристик и цен — контрольный источник для кросс-валидации | Дата обновления контента не извлекалась; лицензия футера (предположительно CC BY-NC-SA) не подтверждена |

## C. Динамика: события, рынки в реальном времени

| № | Дата | Ресурс | URL / эндпоинт | Метод доступа | Что даёт | Ограничения |
|---|---|---|---|---|---|---|
| 10 | 2026-12-27 | **EDDN** (релей сообщений) | корень `https://eddn.edcd.io/` (✅ 200, «gateway running», ~960К сообщений/сутки); схемы: `https://eddn.edcd.io/schemas/commodity/3` (✅ 200 лично), `shipyard/2`, `outfitting/2`, `journal/1`; **gateway загрузки: `https://eddn.edcd.io:4430/upload/`** (порт 4430; путь /upload/ на 443 → 404) | JSON-события от EDMC/мостов; ключ не нужен | market-события (buy/sell цены, спрос/дефицит, stock), shipyard/outfitting-цены станций в реальном времени | **Историю НЕ хранит** (только релей) — нужен свой consumer для накопления; тестовый POST в `commodity/3/test` → 200 (сабагент); хостинг schemas.eddn.freedesktop.org — DNS не резолвится |
| 11 | 2026-12-27 | Игровой журнал (локально) | `%USERPROFILE%\Saved Games\Frontier Developments\Elite Dangerous\` (Journal*.log JSON Lines, Status.json, Cargo.json); Manual: http://hosting.zaonce.net/community/journal/v18/Journal_Manual_v18.pdf (✅ 200 лично); доки: https://elite-journal.readthedocs.io/ | локальные файлы, без ключей | статус/груз/ранги игрока, события сессии | Только для своей игры; парсинг — отдельная задача |
| 12 | 2026-12-27 | Frontier cAPI | api.frontier.co.uk / oauth.frontier.co.uk | OAuth-клиент (ключ Frontier) | данные командира | ❌ DNS не резолвится из окружения; эндпоинты/порядок ключа не проверены |
| 13 | 2026-12-27 | eddb.io | https://eddb.io/ | — | (ранее API кораблей/модулей/станций) | ❌ **410 Gone — сервис закрыт** (апрель 2023). НЕ использовать |
| 14 | 2026-12-27 | SPAX | spax.occam.su | — | — | ❌ **не существует** (DNS/GitHub/веб — 0 результатов); вероятно, nhầmчение Spansh (№2) |

## Состав издания Elite Dangerous: Deluxe Edition

- **Подтверждено несколькими источниками:** Deluxe = базовая игра (содержащая Horizons-контент,
  выданный всем бесплатно с 27.10.2020) + **Odyssey**.
  Источники: Epic Games Store («Includes Elite Dangerous: Odyssey», сниппет 2024-02-28,
  прямое подключение 403 bot-защита); Steam app 359320 (описание через Steam API — по отчёту
  агента-1; **личная проверка API dала `success:false`**, перепроверить через браузер);
  анонс Horizons-free (forums.frontier.co.uk, 555392).
- DLC Steam: 1336350 = Elite Dangerous: Odyssey; 1496130 = Odyssey Official Soundtrack.
- Полный состав за пределами «база + Odyssey» — не подтверждён (GAPS ED-1).

## D. Гайды/вики по экономике (анализ актуальности 2026-12-27, отчёты в `_expert_reports/`)

| № | Дата анализа | Ресурс | Вердикт | Ключевое |
|---|---|---|---|---|
| 15 | 2026-12-27 | Fandom RU «Экономика» (elite-dangerous.fandom.com/ru) | ⚠️ Частично устарело | Последняя правка **2025-03-02** (лично сверено MediaWiki API); шаблон «В работе. Не трогать!»; цен/маршрутов нет — только механики; «15 категорий товаров» подтверждено БД; неполный список экономик (нет Prison/Engineering). Извлекать: типы экономик + концепт цепочек EX→RE→IN/HT→AG, с пометкой «требует сверки». Отчёт: `_expert_reports/econ-1-fandom-ru-ekonomika.md` |
| 16 | 2026-12-27 | Steam-руководство «Торговля. Извлекаем десятки миллионов» (id=2504633959, автор Sledo) | ⚠️ Частично устарел | Дата по отчёту агента: опубликован 01.06.2021, обновлён 18.08.2021 (страница отдаёт даты через JS — лично не подтверждено). Метод внутри-системной петли драгметаллами **подтверждён данными Sol 2026-12-26**: серебро buy 34 476–34 488 → sell 40 686 = +6 210 CR/т (+18%) (лично сверено в ed.db); цены Тип-6 (1 045 945) и Тип-9 (76 555 842) совпали с БД; цифры прибыли гайда — исторические. Извлекать: только метод. Отчёт: `_expert_reports/econ-2-steam-trading.md` |
| 17 | 2026-12-27 | Fandom EN «Market Economy» (pageid 49631) | ⚠️ Условно полезно, свежесть низкая | Последняя правка **2025-09-28** (лично сверено), содержательная — 2023-05-31, ядро — 2021 г.; формул цен нет. Матрица экономик imports/exports частично расходится с данными Sol (Hydrogen Fuel у Refinery — импорт, а не экспорт; Service-станции продают товары). Извлекать: матрицу как qualitative-приор с поправками. Отчёт: `_expert_reports/econ-3-fandom-market-economy.md` |
| 18 | 2026-12-27 | ricardosgaming.com «Trading Guide 2026» | ❌ Не использовать как источник | Даты лично сверены: опубликован 2026-05-26, обновлён 2026-12-05. Конкретных маршрутов нет; трюмы кораблей расходятся с БД (Hauler 22T vs 26T; Cobra III 48T vs 64T; Type-7 200–300T vs 502T); высокодоходные commodities (Gold/Palladium/Silver/Painite) согласуются с ценами Sol. Только как идея для проверки по Spansh/EDDN. Отчёт: `_expert_reports/econ-4-ricardosgaming-2026.md` |
| 19 | 2026-12-27 | Steam «Все об Elite Dangerous (гайд и справочник)» (id=1855453545, автор hrez) | ❌ ОТКЛОНЁН: удалён с площадки | Posted 07.10.2019, Updated 15.11.2020 (лично сверено); серверный баннер «removed from the community… only visible to you» (лично сверено). ~6 лет устарел: Odyssey 0 упоминаний, Таргоиды эпоха Первой войны, маршруты через мёртвый EDDB, эксплойт-контент. Корабли/производители/минералы в тексте совпадают с БД — но цен почти нет, извлекать нечего. Отчёт: `_expert_reports/steam-guide-1855453545.md` |
| 20 | 2026-12-27 | StopGame «Обворожительный космос…» (обзор, автор Rexon) | ❌ ОТКЛОНЁН: обзор-впечатления, устарел | datePublished 2020-11-13, dateModified 2020-11-15 (лично сверено JSON-LD). Версия ~3.8 (2020), Odyssey только анонсирована; числовых данных по механикам нет; все фактические утверждения уже покрыты `game_mechanics.md` по более свежим источникам. Отчёт: `_expert_reports/stopgame-review.md` |
| 21 | 2026-12-27 | Fandom «Pilots' Federation District» (стартовая зона) | ✅ Использовано → `knowledge/starting_zone.md` | Страница проверена лично (MediaWiki API, 2026-12-27): Dromi/permit/Sidewinder/Mawson присутствуют. Отчёт: `_expert_reports/starting-zone.md` (агент-16) |
| 22 | 2026-12-27 | Официальные патчноуты 4.5.0.0 (Law & Disorder) — PvP-механики | ✅ Использовано → `knowledge/game_modes.md` | Упоминания Pilots' Federation Bounty/Notoriety/Record Cleaner лично проверены grep'ом страницы elitedangerous.com/news/updates/4-5-0-0 (200). Отчёт: `_expert_reports/game-modes.md` (агент-17) |
| 23 | 2026-12-27 | playground.ru «Руководство для чайников 2026» | ❌ ОТКЛОНЁН | datePublished/dateModified 13.01.2026 (лично сверено JSON-LD); UGC-портал, ~60% текста — анондо про серверы из РФ; количественных данных нет; единственный пересекающийся факт (Apex Interstellar Transport) уже в game_mechanics.md. Отчёт: `_expert_reports/guide-playground.md` (агент-21) |
| 24 | 2026-12-27 | geekfan.site «Руководство по выживанию 2026» | ❌ ОТКЛОНЁН | published 13.01.2026, не обновлялся; контент-ферма (SEO-заголовок «2026»), ошибок не меньше чем пользы (FSD назван «сканер рамки»; «такси Apex» не подтверждается БД); цифр нет. Отчёт: `_expert_reports/guide-geekfan.md` (агент-22) |
| 25 | 2026-12-27 | ricardosgaming.com «Ship Guide 2026: Best Ships for Every Playstyle» | ⚠️ БРАТЬ как вторичный источник (условно) | Даты лично сверены: published 2026-05-26, modified 2026-12-05. В отличие от прецедента №18 (Trading Guide) — ноль конкретных цифр, чистая playstyle-категоризация 34 кораблей; 20/20 проверяемых качественных утверждений сверено с БД (пады/hardpoints/скорость), расхождений 0. Для тир-листа — только как вход категорий; цифры тир-листа брать из БД. Отчёт: `_expert_reports/guide-ricardos-ship.md` (агент-23) |
| 26 | 2026-12-27 | Steam-хаб гайдов Elite Dangerous (app 359320) | ✅ Инвентаризация → кандидаты на анализ | 514 гайдов всего, 269 english; топ-релевантные 10 отобраны (Money Fast 2026 [3819291956] — 200 лично; Rhino Planetary Mining [3801926135]; System Colonisation [3602991110]; Starting in 2025 [3501779130]; Exploration Guide [2688573419]; Galactic Superpower [3489843602] + 4 запасных). Гайд №19 в листинге отсутствует — отказ подтверждён. Даты/подписчики из листинга не извлекаются (JS). Отчёт: `_expert_reports/steam-guides-hub.md` (агент-24) |

## E. Частота экономики / свежесть данных (ночная сессия 2026-12-27, задача 03)

| № | Дата | Ресурс | URL / эндпоинт | Метод доступа | Что даёт | Ограничения |
|---|---|---|---|---|---|---|
| 27 | 2026-12-27 | edservertick.de — время EDDN-тиков систем (проект EDCAS) | https://edservertick.de/ | веб | время тика каждой системы (~24 ч, дрейф); Sol ~06:00 и ~19:50 UTC | фан-тул (unofficial) — [не проверено] |
| 28 | 2026-12-27 | newp.io/trade — рыночный инструмент сообщества | https://newp.io/trade | веб | guidance свежести: порог надёжности ~6 ч; эвристика demand/supply по возрасту; «max age» у Spansh; миссии каждые 10 мин (Live 4.5.0.2) | практика комьюнити — [консенсус] |
| 29 | 2026-12-27 | Frontier Forums: тик цен и BGS | threads 480409 (Ian Doncaster, 2019), 400292 (Jane Turner/FDev, 2018) | веб (forums.frontier.co.uk) | ~10-мин микро-тики supply/demand; суточный BGS-тик; риск деградации после патчей | источники 2018–2019 — [не проверено на 4.5.0.2] |
| 30 | 2026-12-27 | EDDN Monitor — живая статистика потока | https://eddn.edcd.io/ | curl | ~1.05М сообщений/сутки, ~1955/мин; отправители EDMC/EDDiscovery | только текущий срез, без истории |

## F. Майнинг-гайды и торговые инструменты (ночная сессия 2026-12-27, night-02a/05a)

| № | Дата | Ресурс | URL / эндпоинт | Метод доступа | Что даёт | Ограничения |
|---|---|---|---|---|---|---|
| 31 | 2026-12-27 | Steam-гайд «Rhino Planetary Mining» (Dunn) | steamcommunity.com/workshop/workshoppublishedfiledetails.php?appid=359320&publishedfileid=3801926135 | веб | surface-майнинг: Rhino SRV, Mining Rig (12/6, chunks 12 после хотфик 4.4.1.1), PML, replenishment hotspot'ов | обн. 15.12.2026; гайд сообщества |
| 32 | 2026-12-27 | Атласurface-депозитов | edrhinomining.pages.dev | веб | 1 355 deposits / 11 систем (координаты, типы) | фан-атлас; проверять свежесть |
| 33 | 2026-12-27 | newp.io/mining | newp.io/mining | веб | правила майнинга (окт. 2026) | гайд сообщества |
| 34 | 2026-12-27 | Inara Trade Routes (страницы) | inara.cz/elite/market-traderoutes/ | **FetchURL** (curl — 503) | формат выдачи маршрутов: возраст цен, profit/trip, % маржи, pad-фильтры, дисклеймер | market-commodities — пустое тело (не проверено); API-формат — CLIENT C-2 |
| 35 | 2026-12-27 | edmining.com | edmining.com | веб | — | ❌ ОТКЛОНЁН (устарел, night-02a) |
| 36 | 2026-12-27 | **CMS JSON:API Frontier** — официальный таймлайн патчей с телами заметок | `https://cms.zaonce.net/en-GB/jsonapi/node/game_update` (фильтр field_game.id ED = `59e8f3e9-69a6-4b00-863c-da4bbb3667ac`) | curl/JSON | полный официальный история патчей: даты published, тела заметок — самый чистый способ сверки таймлайна/механик (night-01b лично проверил) | JSON-drilldown по links; дублирует elitedangerous.com/news/updates |

## G. Межзвёздная разведка: граф систем и торговые API (2026-12-27, night-10a/10b/10c; отчёты в `_expert_reports/night-10{a,b,c}-*.md`)

| № | Дата | Ресурс | URL / эндпоинт | Метод доступа | Что даёт | Ограничения |
|---|---|---|---|---|---|---|
| 37 | 2026-12-27 | **Spansh Trade API** — `POST /api/trade/route` (+ `/trade/loops`, `/trade/enroute`; результат — `GET /api/results/{job}`) | https://spansh.co.uk/api (OpenAPI v3.9.4, securitySchemes нет — ключ не нужен) | curl (живой тест: Sol Galileo, 2 hops → готовый маршрут с прибылью) | межзвёздный поиск лучших сделок от станции игрока: `starting_market_id`, `max_cargo`, `max_hop_distance` (=jump range), `max_hops` 1–10, `requires_large_pad`, `max_price_age`; loops — «петли» около станции (`near_market_id`+`within`) | асинхронный job (polling ~7 с); результаты job могут истекать; rate-limit не документирован (ED-8) |
| 38 | 2026-12-27 | **Spansh галактические дампы** | https://downloads.spansh.co.uk/ (13 файлов; пересборка ~03:50–04:51 GMT) | curl/HEAD+Range (ночная сборка не скачивалась) | `galaxy_1day.json.gz` (1.18 ГБ — все системы за 24 ч С полными рынками buy/sell/demand/supply); `galaxy_stations.json.gz` (4.81 ГБ); `systems_1day.json.gz` (2.4 МБ — метаданные активности без рынков); `station_popularity.json.gz` (28.7 МБ, ~30-мин обновлений); схемы — `docs.spansh.co.uk/*.schema.json` (MIT © Gareth Harper) | гигабайтные размеры (трафик/место); ToS-текст не извлечён (JS SPA) → CLIENT C-9; UA-нюанс: night-10b видел 403 на curl-UA (station_popularity), главная сверка 2026-12-27 получила 200 и БЕЗ UA (systems_1day) — причина не установлена; практика: browser-like UA |
| 39 | 2026-12-27 | **EDSM nightly-дампы — прямые URL** | `https://www.edsm.net/dump/systemsPopulated.json.gz` (~524 МиБ gz, Last-Modified 26.12.2026 — сверено лично HEAD 2026-12-27); паттерн `edsm.net/dump/<имя>.json.gz`; также `stations.json.gz`, `powerPlay.json.gz` (~2.3 МБ) | curl HEAD (страница-каталог `/en/nightly-dumps` — 403 бот-защита, но прямые URL отдают 200) | полный построчный gz-JSON каталога заселённых систем (формат подтверждён libs kayahr/edsm; сам файл не скачивался) → ядро локального графа координат | 550 МБ/сутки; «populated» — не все системы; координаты есть не у всех |
| 40 | 2026-12-27 | **EDSM api-v1: соседство и инкремент** | `GET /api-v1/sphere-systems?systemName=X&radius=R&showCoordinates=1` (радиус ≤100 ly; сверено лично: Alpha Centauri r=5 → соседи с `distance`+`coords`); `cube-systems` (≤200 ly); `GET /api-v1/systems?startDateTime=…&endDateTime=…&onlyKnownCoordinates=1` (окно ≤3 дней; живьём 2 мин → 23 системы) | curl | граф соседств без локального дампа (1 запрос на якорь = радиус jump range); инкрементальный добор каталога координат | лимиты api-v1 НЕ документированы (X-RateLimit нет); эмпирика burst→503 (ED-8) → pacing ≥2 с; sphere возвращает все системы в радиусе (фильтрация по distance локальна) |
| 41 | 2026-12-27 | **EDSM api-system-v1: станции/рынки** | `GET /api-system-v1/stations?systemName=Sol` (63 станции: marketId/тип/economy/distanceToArrival); `GET /api-system-v1/stations/market?systemName=…&stationName=…` (41 commodities с buy/sell/demand/stock) | curl (night-10a) | резервный/сверочный канал рынков (основной — Spansh); `distanceToArrival` станций (ls) | несуществующее имя станции → тихий `200 {}`; координат станций нет (только тело); свежесть vs Spansh не проверялась; в api-v1 этих эндпоинтов нет (404) |
| 42 | 2026-12-27 | **Наличие shipyard/outfitting на станциях — Spansh Station Search + EDSM outfitting/shipyard + локальные файлы игры** | `POST https://spansh.co.uk/api/stations/search` (OpenAPI `https://docs.spansh.co.uk/` v3.9.4); EDSM `GET /api-system-v1/stations/outfitting` и `.../stations/shipyard`; `Outfitting.json`/`Shipyard.json` папки журнала | Живые POST/GET 2026-12-27 + чтение реальных файлов игрока (анализ — `docs/equipment_market_and_fits.md`) | Spansh: списки `modules` (`ed_symbol`, `name`, `class`, `rating`, `price` иногда нет) и `ships` (`name` вида `Cobra MkV`, `price`), `outfitting_updated_at`/`shipyard_updated_at`, серверные фильтры `distance`+`reference_coords`, `has_outfitting`, `size=200`, пагинация `page=0`; EDSM: `outfitting`/`ships` и `updateTime.{outfitting,shipyard}`; файлы игры: точные `BuyPrice`/`ShipPrice` и `timestamp` | Краудсорс-репорты игроков (старая дата источника = давность проверки); фильтр `ships` по имени частичный (нужен клиентский точный отбор); EDSM без цен и с запросом на каждую станцию; файлы игры могут быть от разных станций в разное время; в `Outfitting.json` встречается `BuyPrice=0` + `BuyMercCoinsPrice` (продажа за ARX — подставлять каталожные CR запрещено) |

## H. Справка кораблей под направления заработка и ранговые ограничения (вкладка «Оснащение (фит)», проверка 2026-12-27/28)

| № | Дата | Ресурс | URL / путь | Метод доступа | Что даёт | Ограничения |
|---|---|---|---|---|---|---|
| 43 | 2026-12-27 | **Вики infobox `suggestedships`** — Miner, Trader, Explorer, Combat + описания кораблей таблицы Ships у Miner | `https://elite-dangerous.fandom.com/wiki/Miner` (+ `/Trader`, `/Explorer`, `/Combat`) | Зафиксировано в аудите `_expert_reports/night-02a-mining-tierlist.md` (ED-15.1, обращение 27.12.2026); таблица Miner перечитана лично FetchURL 27.12.2026 | Списки рекомендованных корпусов по 4 направлениям (Miner 15, Trader 12, Explorer 11 с Nomad=SLV, Combat 18) и краткие ролевые комментарии Miner | Рекомендации профилей (общие, не узкий пресет); сопоставление имён вики с БД: «Eagle Mk II»=Eagle, «Viper Mk III»=Viper; Nomad (SLV) отсутствует в таблице `ships` из 49 кораблей, как и Copperhead |
| 44 | 2026-12-27 | **Вики Federal Navy / Imperial Navy / Ranks — rank-lock покупки 7 корпусов** + гайд проекта `guide/beginner-guide.html` §9–10 | `https://elite-dangerous.fandom.com/wiki/Federal_Navy`, `/Imperial_Navy`, `/Ranks`; локальный `guide/beginner-guide.html` | Зафиксировано в аудите `_expert_reports/night-02a-mining-tierlist.md` (строки 175–205, сверка цен wiki↔БД 9/11) + локальный проверенный гайд проекта | Точные ранги Navy для 7 корпусов: Federal Dropship 3 Midshipman, Federal Assault Ship 5 Chief Petty Officer, Federal Gunship 7 Ensign, Federal Corvette 12 Rear Admiral; Imperial Courier 3 Master, Imperial Clipper 7 Baron, Imperial Cutter 12 Duke; лестницы кораблей гайда по петлям/галактической торговле/лазерной добыче/экспедициям/бою | Цены берутся только из `ships.retail_cost_cr` (БД verified; расхождение цены Gunship на вики не переносится); рекомендации гайда маркируются как рекомендации, а не официальный рейтинг |

## I. RU-названия модулей (вкладка «Оснащение (фит)», детали позиции; 2026-12-28, этап 03)

| № | Дата | Ресурс | URL / путь | Метод доступа | Что даёт | Ограничения |
|---|---|---|---|---|---|---|
| 45 | 2026-12-28 | **RU-локализация Elite Dangerous из файлов русской версии клиента игры** — репозиторий `Cybertveu/ed-localization-fix`, тег v1.2.1 (sha `9f786319f4003b23d78fcdfadb22294ac9976365`), файл `extracted/russian_ru.json` (27.8 МБ, ~179 949 ключей) | https://github.com/Cybertveu/ed-localization-fix (raw: `extracted/russian_ru.json`); локальная копия снимка `_scratch/night28-03-verify/russian_ru.json` (НЕ коммитится) | Выбор источника подтверждён главным чатом лично (выжимка исследования — `instructions/2026-12-28/reports/03-source-research.md`); генератор `tools/knowledge/build_module_ru.py` сопоставляет `lower(symbol)+'_name'` с каталогом `modules` из `ed.db` (read-only) и разрешает ссылки `$Ключ;` (глубина ≤5, детектор циклов) | Покрытие: 948/958 symbol каталога (99.0%), покупных (cost>0, не плейсхолдеры) 939/940 (99.9%) → `data/fdevids/module_ru.json` (детерминированный вывод, meta: source/tag/sha/license/verified_at/coverage); 10 unmapped — служебные плейсхолдеры `*_Missing_*` (EN «Unrecognised X»), для них в UI fallback на EN | **НЕ официальный перевод Frontier**: строки извлечены сообществом из файлов локализации клиента игры; лицензия GPL-3.0 (атрибуция — «Помощь» §18 и meta JSON); ссылки могут вести на базовое имя ДРУГОГО размера/крепления (в словаре хранится итоговая резолвнутая строка, класс/рейтинг/крепление UI добавляет сам); качество отдельных строк — на совести источника |

## Примечания к методам

- EDSM: батчить запросы, соблюдать паузы (эмпирика burst→503; лимиты api-v1/api-system-v1
  не документированы — уточнение night-10a, 2026-12-27); для массовых данных — nightly-дампы:
  **прямые URL `edsm.net/dump/*.json.gz` отдают 200 из окружения** (сверено лично
  2026-12-27: systemsPopulated.json.gz ~524 МиБ), страница-каталог `/en/nightly-dumps` — 403.
- Spansh-дампы (`downloads.spansh.co.uk`) — публично доступны (№38); использовать
  browser-like User-Agent как страховку (наблюдения по UA расходятся, см. №38).
- Ресурсы с bot-защитой (Epic, EDSM-доки/дампы, Inara, wiki.gg 401, Fandom без UA) —
  использовать playwright MCP или браузер пользователя; Fandom — только с браузерным UA
  и слаг **с дефисом** (elite-dangerous.fandom.com). MediaWiki API Fandom работает через
  `/api.php` **БЕЗ `/w/`** (путь с `/w/` отдаёт 200 с пустым телом) — night-02a, 2026-12-27.
  Inara: страницы (market-traderoutes и т.п.) читаются через **FetchURL** — блокировка
  только на curl/egress (night-05a, 2026-12-27).
- Статика: основной кандидат — coriolis-data (модули, ⚠️ IP Frontier) + FDevIDs (реестры, ✅);
  корабли — EDCommons (✅ структура, ❌ лицензия) с кросс-валидацией по Fandom.
- Экономика: Spansh API (цены+маршруты, ✅) + EDDN (реалтайм-фид, ✅; историю копить самим);
  EDSM — метаданные систем/фракций.
- Базовые (статические) цены товаров: источник не найден (dat-файлы игры не извлечены) — GAPS ED-7.

## I. Проверка актуальности версии игры и пересборка гайда (2026-12-28, этап 09)

| № | Дата | Ресурс | URL / путь | Метод доступа | Что даёт | Ограничения |
|---|---|---|---|---|---|---|
| 46 | 2026-12-28 | **Официальный раздел обновлений elitedangerous.com** — сверка линейки 4.5.x | `https://www.elitedangerous.com/en-US/news/updates` (страницы `/4-5-0-1`, `/4-5-0-2` в выдаче) | WebSearch (один запрос, без стучания по сайту; дата обращения 28.12.2026) | Подтверждено: последний публичный патч на дату сверки — **4.5.0.2** (Law & Disorder Update 2); выдача elitedangerous.com содержит «4.5.0.2 Update Notes … now live»; прежняя фиксация проекта (4.5.0.0 от 09.12.2026 / 4.5.0.2 от 17.12.2026) не противоречит | Косвенная сверка через поисковую выдачу (прямой fetch страницы новостной ленты не выполнялся — вежливая пауза); в шапке гайда формулировка «актуальность версии подтверждена по elitedangerous.com на дату 28.12.2026» |
| 47 | 2026-12-28 | **Локальные данные ed.db для расчётов гайда** — ценовые снимки Sol и HIP 97950 | `knowledge/ed.db` (read-only: `econ_commodities`, `econ_markets`, `ships`, `modules`); скрипт `tools/knowledge/calc_guide_economy.py`; отчёт `instructions/2026-12-28/reports/09-guide-income-calc.md` | SQLite mode=ro из корня проекта, без сети | Цены корпусов/модулей (снимок ships/modules 26.12.2026) и рынков (26–27.12.2026) для ступеней заработка гайда; FIT-трюма через `app.fit_engine`; время цикла — модель `app.trade_engine.estimate_time_min` | Цены «на дату снимка»: BGS-тик ~24 ч и микро-тики спроса двигают рынки (knowledge/economy_update_cadence.md); supply платины Galileo на 27.12 = 0 — наглядный пример устаревания «платиновых» цифр старых гайдов |