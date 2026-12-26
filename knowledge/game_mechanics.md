# Игровые механики Elite Dangerous (Deluxe Edition) — сводный источник истины

## 0. Provenance

- **Сборка:** 2026-12-27 из трёх независимых отчётов сабагентов (сверка — главный агент): `_expert_reports/mechanics-A.md` (agent-10), `_expert_reports/mechanics-B.md` (agent-11), `_expert_reports/mechanics-C.md` (agent-12); сверено с `knowledge/GAPS.md` (ED-10, ED-12).
- **Версия игры на момент сборки:** Live **4.5.0.2** (Law & Disorder Update 2, 17.12.2026). Издание: Deluxe = база (с Horizons) + Odyssey (ED-1, частично).
- **Маркеры:** `[консенсус]` — подтверждено всеми тремя отчётами; `[спорно]` — агенты разошлись (позиции перечислены, ссылка на ED-12 либо «не зарегистрировано в ED-12»); `[не проверено]` — один отчёт (агент указан) либо нет подтверждения третьим.
- **Легенда источников:** fandom-страницы `Bounty`, `Notoriety`, `Fleet Carrier`, `Mining`, `Trading`, `Community Goal` описывают старые механики (GAP-M12) — по crime/carrier-темам отчёты опирались на официальные патчноуты; newp.io отклонён как ненадёжный (A).
- Файл — источник истины для чтения человеком (db-rules.md, правило 4). Неподтверждённое факт не утверждается — только маркируется.

## 1. Таймлайн версий 2024–2026

Основной источник — официальный таймлайн elitedangerous.com/news/updates (B, C читали лично), SteamDB, форумы. Каркас `[консенсус]`; расхождения в строках.

| Дата | Версия | Обновление / суть |
|---|---|---|
| 31.10.2024 | — | Ascendancy — Powerplay 2.0 |
| 26.02.2025 | 4.1.0.0 | Trailblazers — System Colonisation (бета); B даёт 25.02 — мелкое расхождение |
| 29.04.2025 | 4.1.2.0 | Trailblazers Update 3 — рекворк экономики колонизации |
| 19.08.2025 | 4.2.0.0 | Vanguards — rework Squadrons; Javelin-Class Carrier (B) |
| 29.09.2025 | 4.2.1.0 | Type-11 Prospector — mining-корабль; деконструкция колоний (B) |
| 11.11.2025 | 4.2.2.0 | Dodec — полный релиз колонизации; станция Dodec (A/B/C) |
| 02.12.2025 | 4.3.0.0 | Caspian Explorer — исследовательский корабль (B) |
| 24.02.2026 | 4.3.1.0 | Kestrel Mk II — лёгкий истребитель (A/B) |
| 28.04.2026 | 4.3.3.0 | Возврат «burning stations»; Lynx Highliner (B) |
| 30.06.2026 | 4.4.0.0 | Operations — squad-сценарии; Nomad; `[спорно]` дата — ED-12(б): A даёт 30.06/01.07 |
| 02.09.2026 | 4.4.1.0 | Rhino SRV — mining-SRV (A/B/C) |
| 20.10.2026 | 4.4.2.0 | Anaconda Mk II — корабль + Mk II-модули + ребаланс; 4.4.2.1 — 23.10 (A/B/C) |
| 09.12.2026 | 4.5.0.0 | Law & Disorder — реформа преступности/пиратства/контрабанды; Copperhead (A/B/C) |
| 15.12 / 17.12.2026 | 4.5.0.1/.2 | L&D Update 1/2 — хотфиксы; в U2 повышены цены нелегальных товаров на high-sec рынках (B/C) |

- Роадмап 2026: 5 фаз, 6 кораблей (вторичные источники simulationdaily/MassivelyOP 17.02.2026) `[не проверено]` (B).
- Нарратив: Вторая Thargoid-война завершена (титан Cocijo, внутриигровая дата 3310); эпоха колонизации, >100k систем к фев 2026 `[не проверено]` (A, B; C не исследовал — P-9).

## 2. Механики по направлениям

### 2.1. Прогрессия и экономика игрока

- **Кредиты (CR)** — основная валюта (торговля, миссии, bounty, exploration data, добыча, Operations, колонизация-выплаты). `[консенсус]`
- **ARX** — премиум-валюта: косметика, ship kits, paint jobs, именные переименования, бандлы. `[консенсус]`
- **Модель ARX Early Access** — новые объекты сначала за ARX, позже за кредиты/бесплатно (Type-11 29.09.2025; Dodec 11.11.2025; Nomad 30.06→05.11.2026; Copperhead 09.12.2026; Lynx Highliner — бесплатно всем). `[не проверено]` (B)
- **Merc Coins** — валюта Operations-наград; тратится у вендоров (модули — Outfitting, blueprints — у инженеров; gear базового уровня → апгрейд инженерами). `[консенсус]`
- **Insurance/Rebuy** — страховка при уничтожении с удержанием %. `[консенсус]`; **Mitigated Loss** в Operations (bounties/fines/bonds временно хранятся). `[не проверено]` (B, C)
- **Bonds** — миссионные обязательства (историч. Thargoid Orthrus — 30 млн CR, newp.io — ненадёжен). `[не проверено]` (B)
- **Карьеры** (Category:Careers): Assassin, Bounty Hunter, Courier, Exobiologist, Explorer, Infiltrator, Mercenary, Miner, Multicrew, Passenger Liner, Pilot, Pirate, Powerplay, Salvager, Search and Rescue, Smuggler, System Architect, Trader, Xeno Hunter. `[не проверено]` (B)

### 2.2. Навигация / FSD / SCO

- **FSD** — варп-прыжки; дальность от массы/модулей; mass lock у крупных тел. **Supercruise** — поиск целей внутри системы. `[консенсус]`
- **SCO (Supercruise Overcharge)** — модуль FSD: скорость суперкруиза ценой тепла. Существование `[консенсус]`; дата ~июль 2023 (Galnet «Achilles Aerospace», elitedangerous.com 13.07.2023) `[не проверено]` (A).
- **Neutron route / jet cone boost** — прыжки через нейтронные звёзды, буст в конусе. `[не проверено]` (A; B — FSD Supercharging)
- **Fuel scooping** — заправка у звёзд (Fuel Scoop). `[не проверено]` (A, C)
- **Supercruise Assist** — автополёт к цели. `[не проверено]` (A)
- **Маршрутизация** — карта с фильтрами; сторонние инструменты Spansh/Inara/EDMC (`docs/sources.md`). `[консенсус]` (A)
- **Глубокий космос** — колонизация «в глубину» (Orion Spur, Colonia, центр). `[консенсус]` (A, C)

### 2.3. Бой космический

- **Core-combat** — щиты/броня/корпус, heat, power distribution, pips, chaff/контрмеры; семейства оружия (lasers, cannons, multicannons, rail guns, plasma, fragment cannons, missile racks, mine launchers) + powerplay-модули (Advanced Plasma Accelerator, Pack-Hound, Prismatic Shield Generator и др.). Ядро `[консенсус]`; полный список power-оружия `[не проверено]` (A, fandom Powerplay 2026-12-01).
- **Bounty hunting** — охота на разыскиваемых, сдача ваучеров. `[консенсус]`; с L&D выкуп через Administrative Contacts / Syndicate Administrators (Station + Fleet Carrier Services). `[не проверено]` (C, notes 4.5.0.0)
- **Conflict Zones (Signal Source)** — бой двух минорных фракций (War/Civil War); тиры Low/Medium/High; сбитые в CZ не дропают материалы. `[консенсус]`
- **Assassination-миссии** — цель с миссионной доски (эскорт, бегство). `[консенсус]`
- **CQC** — арена-режим (TDM/DM/CtF; F63 Condor, Sidewinder, Eagle, Imperial Fighter; свой ранг); текущая живость в 2026 не подтверждена (P-12). `[не проверено]` (B, C)
- **Hazardous RES** — зоны добычи под угрозой пиратов. `[не проверено]` (A)
- **MercGear** — pre-engineered hardpoints/internal и blueprint-модификации за Merc Coin. `[консенсус]` по существованию (A/B/C); детали (A, SteamDB).
- **Combat Bonds** — награды за бой в CZ/миссиях; механика не извлечена. `[не проверено]` (C)

### 2.4. On-foot (Odyssey)

- **On-foot** — управление аватаром от первого лица; с Odyssey 19.05.2021; Atmospheric Landing в атмосферах tenuous/thin. Существование `[консенсус]`; детали landing `[не проверено]` (C).
- **Suits** `[спорно]` (не в ED-12; см. 3.1(д)): A — 3 типа (Dominion, Maverick, Trigger); B — 4 модели; C — 4 модели (Flight Suit + Dominion/Dominator, Maverick, Artemis с Genetic Sampler).
- **Handheld weapons** — 3 производителя: Kinematic Armaments (кинетика), Manticore (плазма), Takada (тепло/лазер); primary/secondary; магазин Pioneer Supplies (недельный refresh, иногда pre-engineered эксклюзивы). `[не проверено]` (C — производители; B+C — Pioneer Supplies)
- **On-foot engineering** — Grade 1→5 у on-foot инженеров (Pilot Equipment Engineers); список не извлечён (P-5). `[не проверено]` (B, C)
- **Settlement activities** — heist, rescue, data retrieval, supply runs, construction-support. `[не проверено]` (A)
- **Synthesis** — B: наземный крафт (Mining Rigs); C: обмен материалов у Material Traders — описания расходятся. `[не проверено]` (B, C)
- **Infiltrator** — карьера проникновения. `[не проверено]` (B)

### 2.5. Техника: SRV / SLF / Nomad

- **SRV типы** `[спорно]` (не в ED-12; 3.1(е)): A — Sentinel, Scarab, Strider (Horizons) + Rhino; C — «SCorpion», Rhino, Nomad (C-версия «Scorpion» расходится с известной тройкой Horizons).
- **Rhino SRV** (02.09.2026, 4.4.1.0) — mining-SRV с Mining Rig. Существование `[консенсус]`; параметры (до 12 rig-ов, 6 одновременно; known issue «9 chunks вместо 12») `[не проверено]` (B, SteamDB 25055764).
- **SLF** — F63 Condor, Gu-97, Taipan, XG7 Trident/XG8 Javelin (Guardian); игрок/NPC/экипаж. `[не проверено]` (C; A — SF в целом)
- **Nomad (SLV, 30.06.2026)** — ship-launched utility vessel: быстрое развёртывание, проходимость, встроенный **Discover Scanner** (биосигналы из кабины — exobiology без высадки); из Mk I/Mk II Vessel Bays; «первый летаемый корабль с интерьером» (B). `[консенсус]`; совместимые корабли и ARX-бандлы (16 520/33 000/60 000 ARX) `[не проверено]` (A, SteamDB).

### 2.6. Миссии

- **Mission Board** — контракты от Faction Representatives в Starport Services; выбор из трёх наград (CR либо репутация/товары/материалы/influence); часть материалов и инженерных unlock'ов — только как награда; threat level привязан к combat-рангу. `[консенсус]` (детали — C)
- **Типы миссий** — полный список не извлечён (GAP-M3/P-2); massacre-миссии под вопросом. `[не проверено]`
- **Team Missions** — до 4 игроков (или соло): assassination, delivery, massacre, source and return. `[не проверено]` (B, C)
- **Saga-миссии** `[спорно]` — **ED-12(в)**: B подтверждает GalNet-саги (Thargoid Aftermath 2024–…, Lantern Light, март 2025, elitedangerous.com news); C — термин не подтверждён как механика; A — не найден. Состав саг на конец 2026 — G-B3.
- **Trade Dividend** — wing-бонус 5% от прибыли за тонну; сдача в любом starport (Local Security Office); также за Distress Calls. `[не проверено]` (B)
- **Scenario Missions** — «улучшенные» USS: фиксированные рандом-события с направленным gameplay. `[не проверено]` (B)
- **Burning stations** — эвакуация с горящих станций, возвращены 4.3.3.0 (апр 2026). `[не проверено]` (B)
- **Search and Rescue** — legal salvage (escape pods, black boxes) → SAR Agent; эвакуация жертв; SAR Patrols. Существование `[консенсус]` (A: fandom 2026-11-21; B, C); детали `[не проверено]` (B).
- **Wing missions** — групповые миссии крыла. `[не проверено]` (A, B)

### 2.7. Торговля

- **Ядро** — закупка/продажа commodities по спросу/предложению; спреды, эконом-типы систем, trade loops, rare goods; связь с BGS и колонизацией. `[консенсус]` (+ данные проекта: econ-1..3, ed.db — петля драгметаллов подтверждена спредом +18% в Sol)
- **Пассажирские перевозки** — карьера Passenger Liner; Lynx Highliner (апр 2026) — до 225 пассажиров, Mk II-каюты; существование подтверждено в БД проекта. Детали `[не проверено]` (B); каюты — P-6.
- **Колонизация и рынки** — top-2 экономики не «каннибализируются» (упрощение 21.08.2025, A); «Link-экономика» (B — вторичный ed-colonisation-planner). `[не проверено]` по деталям.
- **Лут мегашипов** — Salvager: трюм мегашипов можно грабить. `[не проверено]` (B, C)

### 2.8. Добыча

- **Космический майнинг** — астероидные пояса/кольца; Mining Laser, Abrasion Blaster, Pulse Wave Analyser, Seismic Charge Launcher, Sub-surface Displacement Missile, Collector/Prospector Limpets, Refinery. `[консенсус]` (список модулей — C)
- **Surface mining (Odyssey)** — hotspot-ы + Mining Rig + SRV (Rhino). `[консенсус]` (B/C; A — Rhino)
- **Type-11 Prospector** — 8 hardpoints, 4 — выделенные mining; Vessel Bay под Rhino/SLV. `[не проверено]` по параметрам (B; существование — A, C, БД)
- **Materials с астероидов** — crystalline shards и т.п. (см. 2.12). `[не проверено]` (C)

### 2.9. Пиратство / контрабанда / преступность (Law & Disorder, 4.5.0.0, 09.12.2026)

Источники независимы: A — Dev Log Oct 2026 (cms.zaonce.net); B — MassivelyOP 10.12.2026 + вики; C — update notes 4.5.0.0 (полный текст). Ниже `[консенсус]`, если не указано иное.

- **Cargo demand (пиратство)** — требование груза у NPC-судна; цель решает подчиниться/сопротивляться (силы, notoriety пирата, «honour»); груз продаётся через Black Markets или открыто в Criminal-системах. `[консенсус]`
- **UCB (Unconfirmed Bounties)** — преступление должно быть засвидетельствовано властями; до подтверждения легально атакуем; уход с места стирает UCB. `[консенсус]` (детали — A, C)
- **Crime Tiers** — эскалация: fines (оплата на месте) → bounties → attack on sight на top tiers; fines не авто-конвертируются; преступления против фракций/Powers трекаются отдельно; юрисдикция — по фракциям/Powers территории. `[консенсус]`
- **Notoriety → корабли** — удалена у пилотов, перенесена на корабли (notorious ship чаще сканируется, но выше шанс успеха пиратства; чистый корабль — маскировка). Снятие — **Record Cleaner** (criminal-порты; заменяет Interstellar Factors). `[консенсус]`
- **Сканирование** — Kill Warrant Scanner удалён; пассивный скан в инстансе; targeted-скан раскрывает пилота + legal status; результат транслируется другим. `[консенсус]` (A, C)
- **Payment** — fines/bounties в любом valid location (Administrative Contacts); Interstellar Factors упразднены; top-2 tiers — только Record Cleaner. `[консенсус]` (A, C; B — Record Cleaner)
- **Anonymous Access удалён** — станции идентифицируют Commander; отказ в посадке / засада на Approach. `[консенсус]` (A, C)
- **Criminal systems** — обжитые anarchy → criminal (тег anarchy за uninhabited); патрули, bounty, enforcers; сдача бounty criminal-фракциям повышает influence. `[консенсус]`
- **PvP / Pilot's Federation Bounties** — убийство игрока авто-репортится; PF bounty крупнее, масштабируется по разнице силы; реакция спецподразделения (ATR); crime reporting отключаем для PvP; disentanglement PvP/PvE от Powerplay. `[консенсус]`
- **Accidental crime** — смягчены наказания (friendly fire, столкновения, loitering у падов); предупреждения; ATC «угоняет» корабль с пада вместо уничтожения; стрельба в NFZ = warning → fines. `[консенсус]` (A, C)
- **Контрабанда** — покупка нелегала в Criminal Markets, продажа через Black Market-контакты в lawful-системах; silent running; risk растёт с прыжками/патрулями/сканами. Существование `[консенсус]`; полный свод правил на 12.2026 — GAP-M8.
- **Новые модули** — Emissions Sink Stabiliser (stealth), Scanner Scrambler, FSD Destabiliser (анти-flee), Manifest Scan Neutraliser (два последних — эксклюзив Copperhead). `[не проверено]` по деталям (C; B — два модуля)
- **ATR (Advanced Tactical Response)** — суть/дата не извлечены. `[не проверено]` (B; G-B5)

### 2.10. Чёрный рынок

- **Black Market** — услуга некоторых станций/Surface Ports: Stolen + Illegal Goods через Contacts; наличие непостоянно; проверка Galaxy Map → Services; легален только при anarchy; иначе риск fine/bounty. `[консенсус]`
- С L&D — **Criminal Markets** (покупка) и открытая продажа в criminal-системах. `[консенсус]`; в 4.5.0.2 повышены цены нелегала на high-sec рынках `[не проверено]` (B, C — заметки 4.5.0.2)
- Powerplay: у Delaine +30% black market profits. `[не проверено]` (A)

### 2.11. Сканирование / исследование / exobiology

- **Сканирование** — FSS, DSS, surface scanning, nav beacons. `[консенсус]`
- **Exploration data** — продажа через Universal Cartographics; first-discoveries (credits + репутация); ранг Explorer; **First Footfall**. `[консенсус]` (A/B/C); точные бонусы — не извлечены.
- **Codex** — трекер находок + лор: статистика, сессионные логи, аудио/текст-логи, Nonhuman Signatures. `[консенсус]`
- **Exobiology (Odyssey)** — Genetic Sampler собирает образцы видов; продажа в **Vista Genomics**; ранг Exobiologist от Organic Data; поиск — DSS; suit — Artemis (B, C; у A suit-данные расходятся — 3.1(д)). Существование `[консенсус]`.
- **Nomad Discover Scanner** — биоскан из кабины (2.5). `[консенсус]`
- **Экспедиции** — community-походы на недели-месяцы; история: Distant Worlds к Beagle Point (14.01–05.06.3302, 1153 участника). `[не проверено]` по истории (C); см. 2.21.

### 2.12. Инженерия

- **Engineers** — секретные NPC в Workshops на планетах; нужен Planetary Approach Suite; вход по приглашению (репутация/условия), иначе trespassing; открывают друг друга по мере репутации; специализации (оружие, щиты, FSD, power, mining, exploration). `[консенсус]`; точный список — GAP-M1 (`data/fdevids/engineers.csv`).
- **Grades 1–5, blueprints, materials** — raw/manufactured/encoded; апгрейд через инженера; обмен у Material Traders; Technology Broker для специальных предметов (Guardian и пр.). `[консенсус]`
- **Pre-engineered** — готовые модули: выдача за события/ранги; ветка MercGear/Merc Coins (2026). `[консенсус]`
- **Engineering rebalance** («Type-8 update (18.08)»: больше материалов с миссий, источники Grade 4/5, точный прогресс вместо рандомных rolls) — дата/год неясны. `[не проверено]` (B; G-B2/G-B11)
- **Guardian-инженер Ram Tah** — технологии Guardian (2.20). `[не проверено]` (A; C — FSD Booster/SLF в списках)

### 2.13. Колонизация / строительство / carriers

- **System Colonisation** — бета 26.02.2025 (Trailblazers), полный релиз 11.11.2025 (Dodec). Claim uninhabited-системы (~15 ly от inhabited) у Colonisation Contact; Colonisation Beacon (25 млн CR, 24 ч); Colonisation Ship (megaship, 32 pads); primary port — 4 недели. `[консенсус]` (параметры — A, fandom 2026-11-23)
- **System Architect** — размещение орбитальных/наземных объектов (starports, outposts, installations, settlements, hubs, planetary ports), доставка commodities/materials; construction points (Tier 1/2/3), лимиты строек; еженедельные выплаты; скидка в системе с ≥10 объектов. `[консенсус]` по ядру (A/B/C).
- **Dodec** — крупнейший колонизационный starport; ARX EA с 11.11.2025, «materials since 07.05.2026» (B); construction rights — в внутриигровом магазине (временно убраны 4.5.0.2, баг 94845). `[консенсус]` (P-10 закрыт: A+B)
- **Деконструкция** (29.09.2025) — сносы возвратом construction points (доставленные commodities не возвратны; primary ports не сносятся). `[консенсус]` (A/B)
- **Масштаб (фев 2026, вики)** — 101 862 систем, 175 973 surface facilities; третья метрика B обрезана («307 014», G-B9). Цитируется всеми тремя, не перепроверена (P-8). `[не проверено]` по цифрам.
- **Claim-sniping prevention** — эксклюзивный lock claims (30 мин architect, +23.5 ч squadron). `[не проверено]` (A)
- **Fleet Carrier (Drake-Class)** — личный мега-корабль-база: shipyard, outfitting, bar-миссии, рынки, restock/refuel; jump (500 sv. — B/C); настройка сервисов владельцем; покупка в Carrier Construction Dock; запрещён прыжок в permit-locked системы. Суть `[консенсус]` (A/B/C); метрики `[спорно]` — **ED-12(г)**: B — 16 landing pads; C — 5 млрд CR, 20 жёстких точек, груз 25 000 т, топливо 1000 т; A — ~5 млрд CR (newp.io-25 млрд отклонена).
- **Squadron Carrier (Javelin-Class, Vanguards 19.08.2025)** — carrier сквада: покупка squadron leader'ом из Squadron Bank; shipyard по умолчанию; cargo более чем вдвое больше Drake, 32 pads (B); крупнейший/самый дорогой корабль (B). Существование `[консенсус]` (A/B/C); цена (fandom — 25 млрд) не подтверждена (GAP-M5). С 4.5.0.2 исправлена враждебность к членам squadron'а (B, C); Open services — доступ не-членам при настройках (A).
- **Odyssey settlements/outpost** — типы (outpost/portal/crashed/construction/settlement/base/installation/resource extraction) + активности (heist, rescue, data retrieval, supply, construction), on-foot. `[не проверено]` по типологии (A).
- **Megaships** — нелетающие (Flight Operations Carrier, Bulk Cruiser, Generation Ship); локации миссий/Operations. `[не проверено]` (C)
- **Highway-проекты** (Galatea, Sanguineous Rim, Grand Tiberian) — `[не проверено]` (B; G-B8). **Trailblazers fleet** — megaship fleet, выведена 11.11.2025 `[не проверено]` (A).
- **Связь с BGS/Powerplay** — колонизированные системы участвуют (Unoccupied → Acquisition); колонизация в основном PvE. `[не проверено]` (A; B — расширяет BGS)

### 2.14. BGS

- **Ядро** — серверная симуляция политико-экономических/социальных состояний систем; реагирует на действия всех игроков во всех режимах; параллельно со Stellar Forge. `[консенсус]`
- **Трёхуровневая политика** — Superpowers (Federation/Empire/Alliance) → Powers (лидеры фракций) → Minor factions (контроль объектов). `[консенсус]` (A/C; B — фракции/влияние)
- **System states** — War/Civil War, Boom, Outbreak, Expansion, Retreat, Civil Unrest, Lockdown, Election и пр.; влияние игроков через торговлю/добычу/bounty/миссии/exploration/колонизацию. Существование `[консенсус]`; список и веса — GAP-M6/P-3.
- **Influence/контроль** — influence в процентах; controlling faction — владелец controlling station. `[не проверено]` (C)
- **War/Civil War** — война минорных фракций; порождает космические и наземные CZ. Существование `[консенсус]` (B/C; A ⚠️); Turmoil/Expansion детально — P-3.
- **Criminal systems в BGS** (L&D) — `[консенсус]` (B/C; A).
- **Frontline Solutions / enlisting** и **«Beyond Frontline» penalty** — запись на конфликт с dropship; штраф за линию фронта. Существование `[консенсус]` (A — SteamDB фиксы; B — вики; C — вики CZ On Foot); детали — GAP-M7.
- **Правительства** (dictatorship, patronage, feudal, anarchy, cooperative и пр.) → рынок/законы. `[не проверено]` по списку (A)
- **Stellar Forge** — ~400 млрд систем, 1:1 Млечный Путь. `[не проверено]` (C)

### 2.15. Powerplay (2.0)

- **Основы** — grand-strategy: Powers — лидеры фракций трёх супердержав; pledge; **merits**; weekly tick (четверг); версия 2.0 — Ascendancy 31.10.2024. `[консенсус]`
- **Этапы** — Preparation → Expansion → Control (Ethos: Acquisition/Reinforcement/Undermining); состояния систем (Uncontrolled, Expansion, Contested, Exploited, Fortified, Stronghold); decay control score (Trailblazers 3.4, июл 2025). `[не проверено]` по деталям (A — fandom 2026-12-01; C — P-4).
- **Активности** — bounty/power kills, holoscreen hacking, datalinks/wakes, sell mined/rare/trade, transport commodities, transfer power data (Odyssey), upload malware (Odyssey), commit crimes, flood markets, aid, retrieve goods, hand-in salvage/cartography/biological; операции Armed Revolt, Crime Sweep, Military Strike, Violent Protest, Resistance Pocket (B). Существование `[консенсус]`; полный список по силам — A.
- **Stronghold Carriers** — «мини-fleet carrier» силы + flotilla-megaship (merits). `[не проверено]` (A)
- **Power benefits** — rebuy-скидки до 100%, power modules (ранги 34+), care packages, уникальные бонусы сил. `[не проверено]` (A)
- **12 powers** (Aisling Duval, Archon Delaine, Arissa Lavigny-Duval, Denton Patreus, Edmund Mahon, Felicia Winters, Jerome Archer, Li Yong-Rui, Nakato Kaine, Pranav Antal, Yuri Grom, Zemina Torval) — `[не проверено]` (A)
- **Operations Powerplay Mode** — undermine выбранной Power (нельзя свою/союзников; unaligned без merits). `[не проверено]` (B, C — заметки 4.4.0.0)
- **L&D × Powerplay** — убийства кораблей вражеской power в активностях — не преступление; «commit crimes» — по обычным NPC; crime-статус согласован с Powers; disentanglement PvP/PvE. `[консенсус]` (A/B/C)

### 2.16. Operations (4.4.0.0, 30.06.2026)

- **Суть** — инстанс-сценарии для сквада 1–4 (можно соло), нужен Odyssey; доступ из Ship Panel на Starports/Outposts/Fleet и Squadron Carriers/Market Planetports; матчмейкинг; транспорт — **Operation Runner** (хаб, Frontline Solutions); мгновенный реджлой после смерти; изолированные инстансы. `[консенсус]` (B, C читали заметки 4.4.0.0 полностью)
- **6 типов** — Terminal Prosecution (2–4, космос+пехота), Tactical Takedown (3–4, абордаж мегашима), Firestorm Rescue (3–4, горящая станция), Rapid Response (3–4, эвакуация с planet port), Reclamation Point (2–4, отбитый мегашим), Biohazard Takedown (2–4, космос); + **Found Adrift** (20.10.2026, A). `[консенсус]`
- **Сложность** — Easy/Hard; gear от «A-rated без инженерии» до «Grade 5». `[не проверено]` (B, C)
- **Режимы** — Mercenary (без powerplay-эффектов) / Powerplay (undermining, Merits). `[не проверено]` (B, C — официальные заметки)
- **Награды** — Credits, Materials, Merc Coins (в PP-режиме — Merits); масштаб от сложности. `[консенсус]` (A/B/C)
- **Дата** `[спорно]` — **ED-12(б)**: 30.06.2026 (B/C, оф. таймлайн) vs 30.06/01.07 (A, SteamDB 24002217); вероятно ARX EA vs полный релиз.

### 2.17. Мультичлен / сквады / социальное

- **Multicrew** — drop-in телепрезенс через Social-таб Comms-панели (голосовой чат); роли Gunner, Fighter Con; до 2 multicrew-SLF; наземная техника ≥2 мест; при хосте в Team — отключается. `[консенсус]` (детали — C)
- **Wings** — группы до ~4 для совместного боя/миссий; Trade Dividend (2.6). Существование `[консенсус]`; текущий статус/лимиты — fandom Wing правка 2021-04-11 `[не проверено]` (A, B).
- **Squadrons** — гильдии/кланы: иерархия, совместные цели (Team Missions, CG), поддержка Minor Faction/Power, лидерборды, координация колонизации, Squadron Bank, логотипы-декалы, перки лидера (напр. mining yield, wing trade bonuses — B), Squadron Carrier; полный rework — Vanguards 19.08.2025 (B). Существование `[консенсус]`; детали rework `[не проверено]` (B).
- **GalNet** — внутриигровые новости/саги. `[консенсус]`; **Holo-Me/Emotes/Livery** `[не проверено]` (B).
- **Сервисы** — Concourse, Pioneer Supplies, Apex Interstellar Transport (шаттл starport↔settlement без корабля), Record Cleaner, Technology Broker, Material Trader, Universal Cartographics, Vista Genomics, Omnipol, SAR Agent. `[не проверено]` (B; Pioneer Supplies — также C)

### 2.18. Корабли / модули / косметика

- **Новые корабли 2025–2026** — существование `[консенсус]` (даты — в таймлайне): Type-11 Prospector (29.09.2025, mining); Caspian Explorer (02.12.2025, exploration); Kestrel Mk II (24.02.2026, истребитель, Mk II Agile Boost Thrusters / Plasma Shock Accelerators — B); Lynx Highliner (28.04.2026, 225 пассажиров; существование подтверждено в БД проекта); Nomad (30.06.2026, SLV — 2.5); Rhino SRV (02.09.2026 — 2.5); Anaconda Mk II (20.10.2026, «modern evolution» Anaconda, мультиролевой, Mk II Vessel Bay, pre-built ARX: Standard 19 020 / Stellar 38 000 — C); Copperhead (09.12.2026 — 2.9); Python Mk II (существование подтверждено: БД проекта, id `python_nx`; ED-10 закрыт частично — реестры coriolis/FDevIDs отстают).
- **Цена Python Mk II** `[спорно]` — **ED-12(а)**: C (fandom) 59 255 259 CR / 16 520 ARX vs EDCommons/БД 67 527 359 CR. Не решено.
- **Copperhead** — Faulcon DeLacy, контрабандный грузовик; ~73 249 729 CR (fandom-инфобокс, не сверено), 3 кресла, multicrew, cargo 88/294 т, reserved 1×Cl.5 + 1×Cl.6 cargo; фичи: Manifest Scan Neutraliser, Emissions Sink Stabiliser, Scanner Scrambler. `[не проверено]` (C; сверить с coriolis-data — P-7)
- **Модули Mk II** — Ablative Armour, Mining Optimised Hardpoints, Biological Scanner, Vessel Bay; на новых кораблях. `[не проверено]` (A — Dev Log; C — Anaconda Mk II)
- **Косметика** — ship kits, paint jobs, decals, decorations (ARX/кредиты; бандлы Nomad Stellar/Galactic с Strider Ship Kit, Signal Blue Holo-Kit Pack и пр.). `[консенсус]` (A/B/C)
- **Outfitting/shipyard** — на станциях + Fleet/Squadron Carrier. `[консенсус]`
- **Упоминаются по вики (не сверялись)**: Corsair (Gutamaya, 08.04.2025 — C, вторичный herzbube), Cobra Mk V, Eagle Mk II, Mamba, Krait MkII, Type-8 Transporter. `[не проверено]` (C, A)
- Точные даты/классы/параметры новых кораблей — GAP-M9, P-7.

### 2.19. Ранги / разрешения / репутация

- **Категории progression-рангов** `[спорно]` (не в ED-12; 3.1(ж)): A — Combat, Trade, Explore, Soldier (on-foot), Exobiologist; C — Combat, Trade, Exploration, Mercenary, Exobiologist, CQC; B — 6 категорий + Federal/Imperial Navy (состав не извлечён). Шкала Harmless → Elite V; Triple Elite = Elite в Combat+Trade+Exploration (уникальный декал — C).
- **Ранги сверхдержав** (Federation/Empire/Alliance; Federal/Imperial Navy) — за миссии; permit-зоны, уникальные корабли/оружие, бенефиты. `[консенсус]`
- **Powerplay-ранги** — за merits; power modules/rewards. `[не проверено]` по деталям (A)
- **Permits** — вход в permit-locked системы/планеты; выдаёт Pilots Federation (за ранги/услуги/фракции); постоянные или временные; Fleet Carriers запрещены; проверка в Status tab. `[консенсус]`
- **Репутация с фракциями** — от миссий/bounty-ваучеров в юрисдикции; нужна для инвайтов инженеров. `[консенсус]`; таблицы — не извлечены (C)
- Список рангов/permits и пороги — GAP-M10, G-B1.

### 2.20. Thargoid / Guardian-наследие

- **Вторая Thargoid-война завершена** — титан Cocijo уничтожен (3310; B: 18.12.3310, в Sol); Maelstroms/титаны/войновые системы убраны. `[не проверено]` (A — fandom Thargoid 2026-11-09; B — newp.io, комьюнити; C не исследовал — P-9)
- **Первая война** (3125–3151, mycoid bio-weapon) — историческая справка. `[не проверено]` (A)
- **Guardian** — древняя цивилизация; технологии/модули (FSD Booster, оружие/броня, SLF XG7/XG8), инженер Ram Tah, обелиски/артефакты как материалы, caustic-материалы. `[не проверено]` (A — fandom Guardian 2026-11-09; C — в списках)
- **AX-контент после войны** `[спорно]` (не в ED-12; 3.1(з)): B — остаётся контентом (гайды AX Combat; Anti-Xeno Initiative, баг «No-Fire» март 2026, комьюнити-источник); A — статус incursions/AX CZ неизвестен (GAP-M4); C — не исследовал (P-9).
- **Исторические механики** — Interdiction/Hyperdiction, 5 BGS-состояний war map, Orthrus (30 млн bonds). `[не проверено]` (B, newp.io)

### 2.21. Сообщество / события

- **Community Goals** — глобальные кооперативные цели (доставка/бой/сбор) с наградами и нарративом; активные — elitedangerous.com/community/goals. Существование `[консенсус]`; детали — P-11 (fandom-страница устарела).
- **Экспедиции** — Distant Worlds (история — C, 2.11); «Distant Worlds 3 Community Logo Decal» в SteamDB → DW3 в 2026. `[не проверено]` по DW3 (A; GAP-M11); официальные expedition-события — G-B4.
- **Trailblazers** — апдейты 2025 (Update 3/3.4) + megaship fleet, выведена 11.11.2025. `[не проверено]` (A)
- **Dev Logs / Galnet** — основной канал анонсов механик. `[консенсус]` (A/B/C)
- **Нарратив 2026** — эпоха колонизации; Brewer Corporation «jump satellites» для carriers в системах без тел (Galnet Oct 3312). `[не проверено]` (A)
- **Roleplay-событы** — «Roleplay in unscripted events». `[не проверено]` (C)

### 2.22. Режимы игры и платформа

- **Game modes** — Solo / Private Group / Open; BGS реагирует на действия во всех режимах. `[консенсус]` (A/B/C)
- **Платформа** — активно обновляется только PC (4.5.x); консоли — «Legacy» с 2022; Odyssey — PC-эксклюзив; март 2026 — миграция Epic Games Store-аккаунтов; май 2026 — возврат в Xbox Game Pass. `[не проверено]` (B — вторичные источники goha.ru/MassivelyOP/Inara; G-B10)

## 3. Расхождения и пробелы

### 3.1. Расхождения агентов (не использовать как факт до сверки)

Из GAPS ED-12 (сверка 2026-12-27):
- **(а)** Цена Python Mk II — 59 255 259 CR (C) vs 67 527 359 CR (EDCommons/БД). Не решено.
- **(б)** Дата Operations — 30.06.2026 (B/C) vs 30.06/01.07.2026 (A); вероятно ARX EA vs полный релиз. Не решено.
- **(в)** «Saga-миссии» — подтверждены как GalNet-саги (B); не найдены как термин (A, C). Требует проверки.
- **(г)** Fleet Carrier метрики — 16 pads (B) vs 20 жёстких точек / 5 млрд CR / 25 000 т (C). Не решено.

Новые при сводке (предложение: зарегистрировать в ED-12):
- **(д)** Suit-типы Odyssey — A: 3 типа (Dominion/Maverick/Trigger); B: 4 модели; C: 4 модели (Flight Suit/Dominator/Maverick/Artemis).
- **(е)** SRV-типы — A: Sentinel/Scarab/Strider + Rhino; C: «SCorpion»/Rhino/Nomad.
- **(ж)** Категории progression-рангов — A: …Soldier…; C: …Mercenary + CQC; B: состав не извлечён.
- **(з)** AX-контент после войны — B: остаётся; A/C: не подтверждено.

### 3.2. Пробелы (схлопнуты; исходные ID: GAP-M*, G-B*, P-*)

- **Инженеры:** список инженеров/специализаций — GAP-M1 (`data/fdevids/engineers.csv`); on-foot инженеры — P-5; дата rebalance «Type-8 (18.08)» — G-B2/G-B11.
- **Odyssey:** suit-модули/оружие/типы — GAP-M2 (+ 3.1(д)).
- **Миссии:** полный список типов (Bulletin_Board/Types) — GAP-M3/P-2; состав saga/GalNet-саг — G-B3/P-1; Team Missions — G-B7.
- **Thargoid/Guardian:** статус incursions/AX CZ — GAP-M4/P-9; список guardian-модулей — A ❓.
- **Carriers:** цены Fleet/Squadron Carrier и список сервисов — GAP-M5 (+ ED-12(г)).
- **BGS:** состояния и веса активностей — GAP-M6/P-3; Turmoil/Expansion — P-3; Frontline Solutions/Beyond Frontline — GAP-M7; ATR — G-B5.
- **Контрабанда:** полный свод правил на 12.2026 — GAP-M8.
- **Корабли:** даты/классы/параметры новых — GAP-M9/P-7 (реестры отстают — ED-10).
- **Ранги/permits:** список и пороги — GAP-M10/G-B1.
- **Экспедиции:** DW3 — GAP-M11; официальные события — G-B4.
- **Wiki-lag:** устаревшие fandom-страницы (Bounty, Notoriety, Fleet Carrier, Odyssey, Trading, Mining, Smuggling, Community Goal) — GAP-M12: опираться на официальные патчноуты.
- **Колонизация:** метрика «307 014» — G-B9; статистика 101 862/175 973 не пересчитана — P-8; highway-проекты — G-B8.
- **Платформа:** Console Legacy + Game Pass — вторичные источники — G-B10.
- **Роадмап 2026:** 2-е судно «фазы 3» — G-B12.
- **Не извлечено:** Passenger-каюты — P-6; Powerplay merits/preparation детально — P-4; CG/Wings/Station services — P-11; CQC актуальность — P-12; Combat Bonds — C.

## 4. Что НЕ брать в этот документ

Проактивные находки и данные без подтверждения — трассировка сохранена, в механики не включены как факт:

- **newp.io** — отклонён агентом A как ненадёжный («suit upgrades randomly generated», carrier 25 млрд); точечно как комьюнити-справка (thargoidmaelstrom, engineering guide) с пометкой.
- **Вторичные источники B, требующие сверки:** goha.ru (Console/Game Pass — G-B10), siriuscorp.cc (burning stations/Robigo), ed-colonisation-planner (Link-экономика), herzbube.ch (Corsair), simulationdaily/worthplaying/iXBT/MMORPG.com (роадмапы).
- **Bartender / Assets** — off-the-books механика (бартер Assets за Credits); дата и механика не подтверждены (G-B6).
- **Apex Interstellar Transport** — шаттл-сервис (B).
- **Federal Grand Lottery, Bank of Zaonce** — легаси-сервисы, актуальность не проверена (B).
- **CQC** — режим описан (B/C), текущая живость не проверена (P-12).
- **Engineering rebalance «Type-8 (18.08)»** — дата неясна (G-B2/G-B11).
- **Combat Bonds / Bonds (Orthrus 30 млн)** — детали не извлечены; источник newp.io ненадёжен.
- **ricardosgaming.com «Trading Guide 2026»** — отклонён как источник ранее (GAPS ED-11/заметка; `_expert_reports/econ-4-ricardosgaming-2026.md`).

---
*Свод собран 2026-12-27 по отчётам `_expert_reports/mechanics-A.md`, `_expert_reports/mechanics-B.md`, `_expert_reports/mechanics-C.md`. Расхождения и пробелы — раздел 3 и `knowledge/GAPS.md`.*