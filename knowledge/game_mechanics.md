# Игровые механики Elite Dangerous (Deluxe Edition) — сводный источник истины

## 0. Provenance

- **Сборка:** 2026-12-27 из трёх независимых отчётов сабагентов (сверка — главный агент): `_expert_reports/mechanics-A.md` (agent-10), `_expert_reports/mechanics-B.md` (agent-11), `_expert_reports/mechanics-C.md` (agent-12); сверено с `knowledge/GAPS.md` (ED-10, ED-12).
- **Аудит:** 2026-12-27 (ночная сессия) — `_expert_reports/night-01a-audit-part1.md` (§1, §2.1–2.11: 15 позиций таймлайна + 45 механик) и `night-01b-audit-part2.md` (§2.12–2.22, §3–4, ~80 фактов): источники — официальные патчноуты elitedangerous.com/news/updates (14+ страниц, curl 200), CMS JSON:API Frontier, ~45 страниц Fandom через MediaWiki API с датами правок, ed.db. Внесены правки (ниже по тексту), споры ED-12(б,г,д,е,ж,з) закрыты, зарегистрированы новые пробелы (ED-18/ED-19 в GAPS).
- **Версия игры на момент сборки:** Live **4.5.0.2** (Law & Disorder Update 2, 17.12.2026). Издание: Deluxe = база (с Horizons) + Odyssey (ED-1, частично).
- **Маркеры:** `[консенсус]` — подтверждено всеми тремя отчётами; `[спорно]` — агенты разошлись (позиции перечислены, ссылка на ED-12 либо «не зарегистрировано в ED-12»); `[не проверено]` — один отчёт (агент указан) либо нет подтверждения третьим.
- **Легенда источников:** fandom-страницы `Bounty`, `Notoriety`, `Fleet Carrier`, `Mining`, `Trading`, `Community Goal` описывают старые механики (GAP-M12) — по crime/carrier-темам отчёты опирались на официальные патчноуты; newp.io отклонён как ненадёжный (A).
- Файл — источник истины для чтения человеком (db-rules.md, правило 4). Неподтверждённое факт не утверждается — только маркируется.

## 1. Таймлайн версий 2024–2026

Основной источник — официальный таймлайн elitedangerous.com/news/updates (B, C читали лично), SteamDB, форумы. Каркас `[консенсус]`; расхождения в строках.

| Дата | Версия | Обновление / суть |
|---|---|---|
| 22.10.2024 | 4.0.19.0 | Ascendancy — Powerplay 2.0 (правка night-01b: официальные заметки «Available Now» published 2024-10-22; в файле было 31.10.2024 — ошибочно) |
| 12.12.2024 | 4.0.19.03 | Cobra Mk V (night-01a: уточнение даты) |
| 26.02.2025 | 4.1.0.0 | Trailblazers — System Colonisation (бета); дата 26.02 подтверждена официальным листингом (night-01a; «25.02» агента B — расхождение снято) |
| 22.07.2025 | 4.1.3.0 | Panther Clipper Mk II (night-01b: пропуск в §2.18) |
| 29.04.2025 | 4.1.2.0 | Trailblazers Update 3 — рекворк экономики колонизации |
| 19.08.2025 | 4.2.0.0 | Vanguards — rework Squadrons; Javelin-Class Carrier (B; дата 19.08.2025 подтверждена вики W-Javelin-Class Carrier ред. 2026-10-17 — night-01a) |
| 29.09.2025 | 4.2.1.0 | Type-11 Prospector — mining-корабль; деконструкция колоний (B; дата деконструкции 29.09.2025 — НЕ подтверждена, night-01b, ED-19/G-N3; механика подтверждена вики Demolition + офиц. фиксы 4.4.x) |
| 11.11.2025 | 4.2.2.0 | Dodec — полный релиз колонизации; станция Dodec (A/B/C) |
| 02.12.2025 | 4.3.0.0 | Caspian Explorer — исследовательский корабль (B) |
| 24.02.2026 | 4.3.1.0 | Kestrel Mk II — лёгкий истребитель (A/B) |
| 28.04.2026 | 4.3.3.0 | Lynx Highliner (B); «возврат burning stations» — атрибуция СНЯТА (night-01a: в официальных notes 4.3.3.0 отсутствует; burning-station-контент — Operations 4.4.0.0 Firestorm Rescue) |
| 30.06.2026 | 4.4.0.0 | Operations — squad-сценарии; Nomad; дата 30.06.2026 ЗАКРЫТ официально (night-01a/01b; ED-12(б): «01.07» — ошибка, ARX-EA не упомянут) |
| 02.09.2026 | 4.4.1.0 | Rhino SRV — mining-SRV (A/B/C; ARX EA 02.09.2026 → кредиты 03.12.2026 — night-02a) |
| 03.09.2026 | 4.4.1.1 | Хотфик: хранилище Mining Rig 9→12 chunks (night-02a: официальные заметки) |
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
- **SCO (Supercruise Overcharge)** — модуль FSD: скорость суперкруиза ценой тепла. Существование `[консенсус]`; дата ввода: прототип 10.04.3310 (GalNet «New Supercruise Overcharge module enters the market» = реалтайм 2024-04-10; Achilles Aerospace), полный ассортимент — май 3310 (вики W-Frame Shift Drive (SCO), ред. 2026-12-24; night-01a: дата «~июль 2023» из файла НЕ подтверждается, GalNet-ссылка файла — 404; технология — из wreckage титана Taranis, 3308–3309 [не проверено]).
- **Neutron route / jet cone boost** — прыжки через нейтронные звёзды, буст в конусе. `[не проверено]` (A; B — FSD Supercharging)
- **Fuel scooping** — заправка у звёзд (Fuel Scoop). `[не проверено]` (A, C)
- **Supercruise Assist** — автополёт к цели. Существование подтверждено вики (W-Supercruise Assist, ред. 2025-10-08; night-01a — маркер снят). `[консенсус]`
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

- **On-foot** — управление аватаром от первого лица; с Odyssey 19.05.2021 (дата подтверждена вики W-Elite Dangerous: Odyssey, ред. 2026-12-20 — night-01a); Atmospheric Landing в атмосферах tenuous/thin (вики, «only tenuous atmosphere planets unlocked for launch»). Существование `[консенсус]`; детали landing `[не проверено]` (C).
- **Suits** — ЗАКРЫТО (night-01a/02b; вики W-Suits, ред. 2026-10-18): **4 модели** — Flight Suit (Remlok, Basic, бесплатно, 0 primary), Artemis (Supratech, Exploration, Genetic Sampler, 150 000 CR), Dominator (Manticore, Combat, 2 primary, 150 000 CR), Maverick (Remlok, Scavenging, Arc Cutter, 150 000 CR). «Dominion/Trigger» из версии A — ошибочны. ED-12(д)/3.1(д) закрыт.
- **Handheld weapons** — 3 производителя (подтверждено вики W-Odyssey, ред. 2026-12-20): Kinematic Armaments (кинетика — эффективна против брони), Manticore (плазма), Takada (**лазеры** — эффективны против щитов; правка night-01a: «тепло/лазер» — ошибка); список: Karma AR-50/C-44/L-6/P-15, TK Aphelion/Eclipse/Zenith, Manticore Executioner/Intimidator/Oppressor/Tormentor; магазин Pioneer Supplies (Concourse; недельный refresh; иногда pre-engineered эксклюзивы — W-Pioneer Supplies, ред. 2025-08-05). Моды/цены — `knowledge/engineers.md` §4 и ED-16 (закрыт).
- **On-foot engineering** — ПРАВКА (night-04a, S1+S5): 13 Pilot Equipment Engineers; моды скафандров/оружия — **единственного качества** (до 4 слотов, нельзя снять/заменить); Grade 2–5 существуют для **апгрейдов снаряжения по семьям** (Remlok/Supratech/Manticore suits; Kinematic/Manticore/Takada weapons) — не для мод-слотов. Детали — `knowledge/engineers.md` §4. [консенсус S1+S5]
- **Settlement activities** — heist, rescue, data retrieval, supply runs, construction-support. `[не проверено]` (A)
- **Synthesis** — ЗАКРЫТО (night-04a/01a; вики W-Synthesis, ред. 2026-01-21): крафт/восполнение **боеприпасов и ресурсов модулей** из материалов (рецепты Basic/Standard/Premium; через Inventory/Modules tab правого HUD); 30 рецептов в EDCommons (incl. mining_rig, srv_refuel/repair/ammo, fsd_injection, munitions incl. AX/Guardian). Это НЕ «наземный крафт Mining Rigs» (версия B ошибочна) и НЕ обмен материалов — обмен у **Material Traders** — отдельная механика (версия C смешала). ED-12(Synthesis B/C) разрешён.
- **Infiltrator** — карьера проникновения. `[не проверено]` (B)

### 2.5. Техника: SRV / SLF / Nomad

- **SRV типы** — ЗАКРЫТО (night-01a/02b; вики W-Vehicles, ред. 2026-12-10): **3 модели, все Vodel** — Rhino (Miner, 3 места, multicrew, 72 т, 45 m/s, 60 387 CR), Scarab (Exploration, 1 место, 4 т, 38 m/s, 5 270 CR), Scorpion (Combat, 2 места, multicrew, 30 т, 32 m/s, 24 863 CR; с Odyssey Update 9 — W-Scorpion ред. 2026-11-20). Sentinel/Strider в текущем списке вики отсутствуют (версия A устарела); Nomad — НЕ SRV (SLV, см. ниже). ED-12(е)/3.1(е) закрыт. SRV заправляются/пополняются через Synthesis; урон чинится при стыковке в Vehicle Bay; PVH переносится между кораблями, SRV — нет.
- **Rhino SRV** (02.09.2026, 4.4.1.0) — mining-SRV с Mining Rig. `[консенсус]`; параметры ЗАКРЫТЫ (night-02a: вики + официальные патчи): 12 rig-ов на Rhino, 6 одновременно; хранилище 12 chunks (стартовый known issue «9 chunks» исправлен хотфиком 4.4.1.1 от 03.09.2026); развёртывается из Large PVH — 13 кораблей (офиц. список); пополнение rig'а: Synthesis 3 Iron + 2 Nickel + 1 Mechanical Equipment; ARX EA 02.09.2026 → кредиты 03.12.2026.
- **SLF** — ЗАКРЫТО (night-01a; вики W-Ship-Launched Fighters, ред. 2026-10-13): **6 моделей** — F63 Condor (Core Dynamics), Gu-97 (Gutamaya), Taipan (Faulcon DeLacy), XG7 Trident, XG8 Javelin, **XG9 Lance** (все три XG — Ram Tah); управление пилотом/NPC/экипажем через telepresence. В файле был пропуск XG9.
- **Nomad (SLV, 30.06.2026)** — ship-launched utility vessel: быстрое развёртывание, проходимость, встроенный **Discover Scanner** (биосигналы из кабины — exobiology без высадки); из Mk I/Mk II Vessel Bays; «первый летаемый корабль с интерьером» (B). `[консенсус]`; совместимые корабли и ARX-бандлы (16 520/33 000/60 000 ARX) `[не проверено]` (A, SteamDB).

### 2.6. Миссии

- **Mission Board** — контракты от Faction Representatives в Starport Services; выбор из трёх наград (CR либо репутация/товары/материалы/influence); часть материалов и инженерных unlock'ов — только как награда; threat level привязан к combat-рангу. `[консенсус]` (детали — C)
- **Типы миссий** — полный список не извлечён (GAP-M3/P-2); massacre-миссии под вопросом. `[не проверено]`
- **Team Missions** — до 4 игроков (или соло): assassination, delivery, massacre, source and return. `[не проверено]` (B, C)
- **Saga-миссии** — night-02b 2026-12-27: термин/механика «saga-миссии» НЕ подтверждены (0 результатов wiki-поиска и веб-поиска); заявление agent-B отклонено. GalNet-саги как нарратив — отдельный вопрос (G-B3). Статус: [не подтверждено] → ED-12(в) закрыт отрицательно.
- **Trade Dividend** — wing-бонус 5% от прибыли за тонну (формула: Profit Per Ton × Amount Sold × 0.05); сдача в любом starport (Starport Services → Contacts → Local Security Office); также за Distress Calls. Существование подтверждено вики (W-Trade Dividend, ред. 2022-01-09 — страница старая, night-01a: маркер снят; при расхождении с live верить игровому тесту). `[консенсус]` (B)
- **Scenario Missions** — «улучшенные» USS: фиксированные рандом-события с направленным gameplay. `[не проверено]` (B)
- **Burning stations** — эвакуация с горящих станций: контент подтверждён только в **Operations 4.4.0.0 (Firestorm Rescue)**; атрибуция «возвращены 4.3.3.0» СНЯТА (night-01a: в официальных notes 4.3.3.0 отсутствует).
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
- **Type-11 Prospector** — 8 hardpoints (3×Small + 1×Medium combat + 4 restricted mining: 1×S, 2×M, 1×L), первый корабль с restricted hardpoints; Vessel Hangar (Class 5, restricted) для SRV (Rhino); Vessel Bay-совместимость для Nomad (офиц. список 4.4.0.0) — терминологическая правка night-01a. Параметры подтверждены (вики W-Type-11 Prospector, ред. 2026-12-12): стоимость 67 861 850 CR, страховка 3 393 093 CR, 3 места, multicrew; ARX-бандлы Standard 16 520 / Galactic 60 000 / Mining Pack 100 000 ARX (O-4.2.1.0). `[консенсус]` (B→подтверждено night-01a)
- **Materials с астероидов** — crystalline shards и т.п. (используются в инженерии — `knowledge/engineers.md` §3.4; cross-reference «см. 2.12» исправлен night-01a). `[не проверено]` (C)

### 2.9. Пиратство / контрабанда / преступность (Law & Disorder, 4.5.0.0, 09.12.2026)

Источники независимы: A — Dev Log Oct 2026 (cms.zaonce.net); B — MassivelyOP 10.12.2026 + вики; C — update notes 4.5.0.0 (полный текст). Ниже `[консенсус]`, если не указано иное.

- **Cargo demand (пиратство)** — требование груза у NPC-судна; цель решает подчиниться/сопротивляться (силы, notoriety пирата, «honour»); груз продаётся через Black Markets или открыто в Criminal-системах. `[консенсус]`
- **UCB (Unconfirmed Bounties)** — преступление должно быть засвидетельствовано властями; до подтверждения легально атакуем; уход с места стирает UCB. `[консенсус]` (детали — A, C)
- **Crime Tiers** — эскалация: fines (оплата на месте) → bounties → attack on sight на top tiers; fines не авто-конвертируются; преступления против фракций/Powers трекаются отдельно; юрисдикция — по фракциям/Powers территории. `[консенсус]`
- **Notoriety → корабли** — удалена у пилотов, перенесена на корабли (notorious ship чаще сканируется, но выше шанс успеха пиратства; чистый корабль — маскировка). Снятие — **Record Cleaner** (criminal-порты; заменяет Interstellar Factors). `[консенсус]`
- **Сканирование** — Kill Warrant Scanner удалён; пассивный скан в инстансе; targeted-скан раскрывает пилота + legal status; результат транслируется другим. `[консенсус]` (A, C)
- **Payment** — fines/bounties в любом valid location (Administrative Contacts); Interstellar Factors упразднены. Оплата по тирам (правка night-01a по офиц. notes 4.5.0.0): T1–T2 — Administrative Contact; T3 — сдача/тюрьма или Record Cleaner. `[консенсус]` (A, C; B — Record Cleaner)
- **Anonymous Access удалён** — станции идентифицируют Commander; отказ в посадке / засада на Approach. `[консенсус]` (A, C)
- **Criminal systems** — обжитые anarchy → criminal (тег anarchy за uninhabited); патрули, bounty, enforcers; сдача бounty criminal-фракциям повышает influence. `[консенсус]`
- **PvP / Pilot's Federation Bounties** — убийство игрока авто-репортится (мгновенный PFB, galaxy-wide); PF bounty крупнее, масштабируется по разнице combat rank и силы кораблей; реакция — Pilots' Federation ATR; disentanglement PvP/PvE от Powerplay. «crime reporting отключаем для PvP» — в офиц. notes 4.5.0.0 НЕ найдено (night-01a) `[не проверено]`, не удалять без проверки. `[консенсус]`
- **Accidental crime** — смягчены наказания (friendly fire, столкновения, loitering у падов); предупреждения; стрельба в NFZ = warning → fines. «ATC угоняет корабль с пада вместо уничтожения» — в офиц. notes 4.5.0.0 НЕ найдено (night-01a) `[не проверено]`. `[консенсус]` (A, C)
- **Контрабанда** — покупка нелегала в Criminal Markets, продажа через Black Market-контакты в lawful-системах; silent running; risk растёт с прыжками/патрулями/сканами. Существование `[консенсус]`; полный свод правил на 12.2026 — GAP-M8.
- **Новые модули** — Emissions Sink Stabiliser*, Scanner Scrambler, FSD Destabiliser, Manifest Scan Neutraliser*. ПРАВКА (night-01a/01b по офиц. notes 4.5.0.0): эксклюзивны Copperhead — **Emissions Sink Stabiliser и Manifest Scan Neutraliser** (сноски * в официальных заметках); Scanner Scrambler и FSD Destabiliser — новые ОБЩИЕ модули L&D (не эксклюзив). Детали — `[не проверено]` (C; B — два модуля)
- **ATR (Advanced Tactical Response)** — суть извлечена из офиц. notes 4.5.0.0 (night-01a, закрывает G-B5): организация ATR переименована в **Omnipol**; «ATR» теперь — силовой ответ Pilots' Federation на Commander'а с PFB (Pilots' Federation ATR). `[консенсус]`

### 2.10. Чёрный рынок

- **Black Market** — услуга некоторых станций/Surface Ports: Stolen + Illegal Goods через Contacts; наличие непостоянно (зависит от правительства минорной фракции и BGS); проверка Galaxy Map → Services; легален только при anarchy-правительстве; иначе риск fine/bounty. Оговорка (night-01a): вики-страница W-Black Market датирована ДО L&D (ред. 2026-03-26); после реклассификации inhabited anarchy → criminal (4.5.0.0) формулировку «легален только при anarchy» проверить в live. Lockdown отключает рынок. `[консенсус]`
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
- **Engineering rebalance** («Type-8 update (18.08)») — ЗАКРЫТО (night-04a/01b): это патч **4.0.18.08 от 06.08.2024** («18.08» = номер версии, не дата; офиц. заметка elitedangerous.com/news/updates/4-0-18-08 — 200 лично; CMS API). Изменения: фиксированные rolls вместо случайных % (зависят от access level и grade — таблица в `knowledge/engineers.md` §3.2); больше материалов с миссий (до 24); усилены источники Grade 4/5. G-B2/G-B11 закрыты. `[консенсус]`
- **Guardian-инженер Ram Tah** — технологии Guardian (2.20). `[не проверено]` (A; C — FSD Booster/SLF в списках)
- **Полная механика и список 38 инженеров** — `knowledge/engineers.md` (ночная сессия 2026-12-27, отчёты night-04a/04b).

### 2.13. Колонизация / строительство / carriers

- **System Colonisation** — бета 26.02.2025 (Trailblazers), полный релиз 11.11.2025 (Dodec). Claim uninhabited-системы (~15 ly от inhabited) у Colonisation Contact; Colonisation Beacon (25 млн CR, 24 ч); Colonisation Ship (megaship, 32 pads); primary port — 4 недели. `[консенсус]` (параметры — A, fandom 2026-11-23)
- **System Architect** — размещение орбитальных/наземных объектов (starports, outposts, installations, settlements, hubs, planetary ports), доставка commodities/materials; construction points (Tier 1/2/3), лимиты строек; еженедельные выплаты; скидка в системе с ≥10 объектов. `[консенсус]` по ядру (A/B/C).
- **Dodec** — колонизационный starport; ARX EA с 11.11.2025; construction rights — в внутриигровом магазине (временно убраны 4.5.0.2, баг 94845; офиц. заметки: «still available via colonisation UI or webstore» — night-01b). «Крупнейший колонизационный starport» — прямого подтверждения нет (night-01b; GalNet-заголовок цитируется вики) [не проверено, ED-19/G-N7]; «materials since 07.05.2026» — НЕ найдено (night-01b, ED-19/G-N8).
- **Деконструкция** — сносы возвратом construction points (доставленные commodities не возвратны; primary ports не сносятся). Механика подтверждена (вики W-Colonisation Demolition + офиц. фиксы 4.4.x «refunded correctly»); дата «29.09.2025» НЕ подтверждена (night-01b) [не проверено, ED-19/G-N3].
- **Масштаб (фев 2026, вики)** — 101 862 систем, 175 973 surface facilities; третья метрика B «307 014» — РАЗОБРАНА (night-01b): = space facilities (вики W-System Colonisation, ред. 2026-11-23); G-B9 закрыт. Сами цифры 101 862/175 973 цитируются всеми тремя, не пересчитана (P-8). `[не проверено]` по цифрам.
- **Claim-sniping prevention** — эксклюзивный lock claims существует (вики W-Colonisation: Type-11 Prospector Update 2, «enforced for a short period»; 4.2.1.2 = 16.10.2025); точные длительности «30 мин architect / +23.5 ч squadron» НЕ подтверждены (night-01b) [не проверено, ED-19/G-N2].
- **Fleet Carrier (Drake-Class)** — личный мега-корабль-база: shipyard, outfitting, bar-миссии, рынки, restock/refuel; jump 500 sv; настройка сервисов владельцем; покупка в Carrier Construction Dock; запрещён прыжок в permit-locked системы. Суть `[консенсус]` (A/B/C); метрики ED-12(г) ЗАКРЫТЫ (night-02b/01b: разные поля одной карточки — 16 landing pads (8L/4M/4S) И 20 оборонительных турелей; 5 млрд CR; 25 000 т; 1 000 т Tritium; 500 sv — вики Drake-Class, 2026-08-15; конфликта нет).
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
- **Правительства** (dictatorship, patronage, feudal, cooperative и пр.) → рынок/законы. ПРАВКА (night-01b, офиц. 4.5.0.0): **Anarchy Government → Criminal Government**; Anarchy Security Level для uninhabited → Un-Policed; security-уровни расширены состояниями Criminal (Low/Medium/High Criminal). `[консенсус]` (правка по офиц. заметкам)
- **Stellar Forge** — ~400 млрд систем, 1:1 Млечный Путь. `[не проверено]` (C)

### 2.15. Powerplay (2.0)

- **Основы** — grand-strategy: Powers — лидеры фракций трёх супердержав; pledge; **merits**; weekly tick (четверг — вики W-Powerplay ред. 2026-12-01, night-01b); версия 2.0 — Ascendancy **22.10.2024** (правка night-01b: офиц. CMS «Available Now» published 2024-10-22; в файле было 31.10.2024 — ошибочно). `[консенсус]`
- **Cooldown смены power-pledge** — 3 дня / 1 неделя (офиц. 4.5.0.1; добавлено night-01b). `[консенсус]`
- **Этапы** — Preparation → Expansion → Control (Ethos: Acquisition/Reinforcement/Undermining); состояния систем (Uncontrolled, Expansion, Contested, Exploited, Fortified, Stronghold); decay control score (Trailblazers 3.4, июл 2025). `[не проверено]` по деталям (A — fandom 2026-12-01; C — P-4).
- **Активности** — bounty/power kills, holoscreen hacking, datalinks/wakes, sell mined/rare/trade, transport commodities, transfer power data (Odyssey), upload malware (Odyssey), commit crimes, flood markets, aid, retrieve goods, hand-in salvage/cartography/biological; операции Armed Revolt, Crime Sweep, Military Strike, Violent Protest, Resistance Pocket (B). Существование `[консенсус]`; полный список по силам — A.
- **Stronghold Carriers** — «мини-fleet carrier» силы + flotilla-megaship (merits). `[не проверено]` (A)
- **Power benefits** — rebuy-скидки до 100%, power modules (ранги 34+), care packages, уникальные бонусы сил. `[не проверено]` (A)
- **12 powers** (Aisling Duval, Archon Delaine, Arissa Lavigny-Duval, Denton Patreus, Edmund Mahon, Felicia Winters, Jerome Archer, Li Yong-Rui, Nakato Kaine, Pranav Antal, Yuri Grom, Zemina Torval) — `[не проверено]` (A)
- **Operations Powerplay Mode** — undermine выбранной Power (нельзя свою/союзников; unaligned без merits). `[не проверено]` (B, C — заметки 4.4.0.0)
- **L&D × Powerplay** — убийства кораблей вражеской power в активностях — не преступление; «commit crimes» — по обычным NPC; crime-статус согласован с Powers; disentanglement PvP/PvE. `[консенсус]` (A/B/C)

### 2.16. Operations (4.4.0.0, 30.06.2026)

- **Суть** — инстанс-сценарии для сквада 1–4 (можно соло), нужен Odyssey (явного требования в заметках не найдено — night-01b, ED-19/G-N1; косвенно — on-foot-сценарии); доступ из Ship Panel на Starports/Outposts/Fleet и Squadron Carriers/Market Planetports; матчмейкинг; транспорт — **Operation Runner** (специализированное судно развёртывания, «central hub for each mission» — офиц. 4.4.0.0; атрибуция «Frontline Solutions» СНЯТА — night-01a/01b: в контексте Operations не упоминается); мгновенный реджлой после смерти; изолированные инстансы. `[консенсус]` (B, C читали заметки 4.4.0.0 полностью)
- **6 типов** — Terminal Prosecution (2–4, космос+пехота), Tactical Takedown (3–4, абордаж мегашима), Firestorm Rescue (3–4, горящая станция), Rapid Response (3–4, эвакуация с planet port), Reclamation Point (2–4, отбитый мегашим), Biohazard Takedown (2–4, космос); + **Found Adrift** (20.10.2026, A). `[консенсус]`
- **Сложность** — Easy/Hard; gear от «A-rated без инженерии» до «Grade 5». `[не проверено]` (B, C)
- **Режимы** — Mercenary (без powerplay-эффектов) / Powerplay (undermining, Merits). `[не проверено]` (B, C — официальные заметки)
- **Награды** — Credits, Materials, Merc Coins (в PP-режиме — Merits); масштаб от сложности. `[консенсус]` (A/B/C)
- **Дата** — ЗАКРЫТА (night-01a/01b, ED-12(б)): **30.06.2026** (офиц. таймлайн/CMS 4.4.0.0 «Available Now»); «01.07» (A, SteamDB) — ошибка; ARX-EA для Operations не упомянут.
- **Дополнено из офиц. 4.4.0.0** (night-01b, предложение §8.3): Mitigated Loss (временное хранение bounties/fines/bonds — см. также 2.1) и Networking & Balancing Beta.

### 2.17. Мультичлен / сквады / социальное

- **Multicrew** — drop-in телепрезенс через Social-таб Comms-панели (голосовой чат); роли Gunner, Fighter Con; до 2 multicrew-SLF; наземная техника ≥2 мест; при хосте в Team — отключается. `[консенсус]` (детали — C)
- **Wings** — группы до ~4 для совместного боя/миссий; Trade Dividend (2.6). Существование `[консенсус]`; текущий статус/лимиты — fandom Wing правка 2021-04-11 `[не проверено]` (A, B).
- **Squadrons** — гильдии/кланы: иерархия, совместные цели (Team Missions, CG), поддержка Minor Faction/Power, лидерборды, координация колонизации, Squadron Bank, логотипы-декалы, перки лидера (напр. mining yield, wing trade bonuses — B), Squadron Carrier; полный rework — Vanguards 19.08.2025 (B). Существование `[консенсус]`; детали rework `[не проверено]` (B).
- **GalNet** — внутриигровые новости/саги. `[консенсус]`; **Holo-Me/Emotes/Livery** `[не проверено]` (B).
- **Сервисы** — Concourse, Pioneer Supplies, Apex Interstellar Transport (шаттл starport↔settlement без корабля), Record Cleaner, Technology Broker, Material Trader, Universal Cartographics, Vista Genomics, Omnipol, SAR Agent. `[не проверено]` (B; Pioneer Supplies — также C)

### 2.18. Корабли / модули / косметика

- **Новые корабли 2025–2026** — существование `[консенсус]` (даты — в таймлайне): Type-11 Prospector (29.09.2025, mining); Caspian Explorer (02.12.2025, exploration); Kestrel Mk II (24.02.2026, истребитель, Mk II Agile Boost Thrusters / Plasma Shock Accelerators — B); Lynx Highliner (28.04.2026, 225 пассажиров — подтверждено офиц. заметками night-01a; существование в БД проекта); Nomad (30.06.2026, SLV — 2.5); Rhino SRV (02.09.2026 — 2.5); Anaconda Mk II (20.10.2026, «modern evolution» Anaconda, мультиролевой, Mk II Vessel Bay, pre-built ARX: Standard 19 020 / Stellar 38 000 / **Galactic 69 000 ARX — 384 958 850 CR** (добавлено night-01b) — C); Copperhead (09.12.2026 — 2.9; ARX-релиз 09.12.2026 + GalNet-анонс 08.12.3312 — night-01b); Python Mk II (существование подтверждено: БД проекта, id `python_nx`; shipyard stock с 4.0.18.08 от 06.08.2024 — night-01b; ED-10 закрыт частично — реестры coriolis/FDevIDs отстают); **Panther Clipper Mk II** (4.1.3.0, 22.07.2025) и **Cobra Mk V** (4.0.19.03, 12.12.2024), **Mandalay** (ARX EA в Ascendancy 22.10.2024, позже за кредиты; Odyssey) — добавлены night-01b (пропуски).
- **Цена Python Mk II** — РЕШЕНИЕ (night-02b/01a, ED-12(а) частично закрыто): принята цифра EDCommons/БД **67 527 359 CR** (evidence in_game_verified, наблюдение 2026-12-21, v4.5.x — лично сверено в data/ed_commons/ships.json 2026-12-27); вики-значение 59 255 259 CR / 16 520 ARX (ред. 2026-10-16) — вероятно устарело; аргумент против вики: её ARX 16 520 дословно совпадает с Kestrel Mk.II Standard и Copperhead — похоже на ошибку копипаста. Остаток: третьей сверки нет (Inara 503) — [спорно] сохранён частично.
- **Copperhead** — Faulcon DeLacy, контрабандный грузовик; ~73 249 729 CR (вики-инфобокс, ред. 2026-12-22 — night-01b подтвердил), 3 кресла, multicrew, cargo 88/294 т, reserved 1×Cl.5 + 1×Cl.6 cargo; фичи: Manifest Scan Neutraliser*, Emissions Sink Stabiliser* (* — эксклюзивы, night-01a; Scanner Scrambler и FSD Destabiliser — общие модули L&D, см. 2.9). `[консенсус]` по вики+офиц.; сверить с coriolis-data — P-7.
- **Модули Mk II** — ПРАВКА (night-01b по офиц. заметкам 4.4.2.0/4.4.0.0): подтверждены **Ablative Armour, Mining Volley Repeater, Cargo Racks, Biological Scanner**; «Mining Optimised Hardpoints» и «Mk II Vessel Bay» как модули Mk II НЕ найдены (ED-19/G-N4); Vessel Bay — Mk I-подстройка (офиц. 4.4.0.0) + vessel hangar у Anaconda Mk II.
- **Косметика** — ship kits, paint jobs, decals, decorations (ARX/кредиты; бандлы Nomad Stellar/Galactic с Strider Ship Kit, Signal Blue Holo-Kit Pack и пр.). `[консенсус]` (A/B/C)
- **Outfitting/shipyard** — на станциях + Fleet/Squadron Carrier. `[консенсус]`
- **Упоминаются по вики (не сверялись)**: Corsair (Gutamaya, 08.04.2025 — C, вторичный herzbube), Cobra Mk V, Eagle Mk II, Mamba, Krait MkII, Type-8 Transporter. `[не проверено]` (C, A)
- Точные даты/классы/параметры новых кораблей — GAP-M9, P-7.

### 2.19. Ранги / разрешения / репутация

- **Категории progression-рангов** — ЗАКРЫТО (night-02b/01b; вики W-Ranks, ред. 2026-09-21): **6 категорий Pilots Federation** — Combat, Trade, Exploration, Mercenary, Exobiology, CQC; «Soldier» НЕ существует (версия A ошибочна). Шкала Harmless → Elite V; Triple Elite = Elite в Combat+Trade+Exploration (уникальный декал — C, подтверждено night-01b). ED-12(ж)/3.1(ж) закрыт в пользу C.
- **Ранги сверхдержав** — за миссии; permit-зоны, уникальные корабли/оружие, бенефиты. Уточнение (night-01b): вики приписывает ранги **Federal/Imperial Navy** (по 14 рангов: Recruit → Admiral / Outsider → King — night-02a); Alliance Navy — в цитате вики не видно [не проверено]. `[консенсус]` по ядру
- **Powerplay-ранги** — за merits; power modules/rewards. `[не проверено]` по деталям (A)
- **Permits** — вход в permit-locked системы/планеты; выдаёт Pilots Federation (за ранги/услуги/фракции); постоянные или временные; Fleet Carriers запрещены; проверка в Status tab. `[консенсус]`
- **Репутация с фракциями** — от миссий/bounty-ваучеров в юрисдикции; нужна для инвайтов инженеров. `[консенсус]`; таблицы — не извлечены (C)
- Список рангов/permits и пороги — GAP-M10, G-B1.

### 2.20. Thargoid / Guardian-наследие

- **Вторая Thargoid-война завершена** — титан Cocijo уничтожен (3310; B: 18.12.3310, в Sol); Maelstroms/титаны/войновые системы убраны. `[не проверено]` (A — fandom Thargoid 2026-11-09; B — newp.io, комьюнити; C не исследовал — P-9)
- **Первая война** (3125–3151, mycoid bio-weapon) — историческая справка. `[не проверено]` (A)
- **Guardian** — древняя цивилизация; технологии/модули (FSD Booster через Technology Brokers — 28.06.3304, оружие/броня: Plasma Charger/Shard Cannon/Hybrid PD, SLF **XG7 Trident / XG8 Javelin / XG9 Lance** — три модели, 28.08.3304; night-01a/01b: XG9 добавлен), инженер Ram Tah, обелиски = codex, Guardians (Homo Custos, вымерли 1–2 млн лет назад); caustic-материалы — в цитатах не видно [не проверено]. `[не проверено]` частично снято (вики W-Guardian, ред. 2026-11-09)
- **AX-контент после войны** — ЗАКРЫТО (night-02b; ED-12(з)/3.1(з)): **остаётся** — NHSS/hyperdictions, AX Conflict Zones в California Nebula, статичные точки, Titan wrecks (newp.io/axcombat, 2026-12-27; outfitting.csv содержит AX-модули — лично в БД); agent-B прав.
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
- **Платформа** — активно обновляется только PC (4.5.x); Odyssey — PC-эксклюзив (согласуется: консоли только Legacy 3.8 — night-01b). Консоли — «Legacy Horizons 3.8» (разработка остановлена в 2022); возврат в Xbox Game Pass ~12.05.2026 — подтверждено ТОЛЬКО вторичными источниками (форумы 06.05.2026: forums.frontier.co.uk thread 647062, forum.playday.one/t/23913) [спорно/вторичные, ED-19/G-N5]; «март 2026 — миграция Epic Games Store-аккаунтов» — подтверждений НЕ найдено (night-01b) [не проверено, ED-19/G-N5]. (B — вторичные источники goha.ru/MassivelyOP/Inara; G-B10 частично закрыт)

## 3. Расхождения и пробелы

### 3.1. Расхождения агентов (не использовать как факт до сверки)

Из GAPS ED-12 — СТАТУСЫ ПОСЛЕ АУДИТА/РЕСЁРЧА (ночная сессия 2026-12-27):
- **(а)** Цена Python Mk II — ЧАСТИЧНО: принята EDCommons 67 527 359 CR (in-game 2026-12-21, лично сверено); вики-цифра сомнительна (ARX-дубль Kestrel/Copperhead); третьей сверки нет.
- **(б)** Дата Operations — ЗАКРЫТА: 30.06.2026 (офиц. CMS/таймлайн); «01.07» — ошибка.
- **(в)** «Saga-миссии» — ЗАКРЫТО отрицательно: термин/механика не подтверждены (0 результатов wiki+web, night-02b); GalNet-саги как нарратив — отдельный вопрос (G-B3).
- **(г)** Fleet Carrier метрики — ЗАКРЫТО: разные поля одной карточки (16 падов + 20 турелей; 5 млрд CR; 25 000 т; 1000 т; 500 sv) — конфликта нет (night-02b/01b).
- **(д)** Suit-типы — ЗАКРЫТО: 4 модели (Flight Suit/Artemis/Dominator/Maverick); «Dominion/Trigger» — ошибки A (night-02b/01a).
- **(е)** SRV-типы — ЗАКРЫТО: Rhino/Scarab/Scorpion (Vodel); Nomad — не SRV (night-01a/02b).
- **(ж)** Категории рангов — ЗАКРЫТО: 6 категорий PF (Combat/Trade/Exploration/Mercenary/Exobiology/CQC); «Soldier» не существует (night-02b/01b).
- **(з)** AX-после-войны — ЗАКРЫТО: остаётся (night-02b).

Новые пробелы аудита зарегистрированы в `knowledge/GAPS.md` как **ED-18** (попутные расхождения night-02a: цены Federal Gunship/Kestrel, PWA integrity/category/name NULL, off-by-one Explorer_NX/Corsair, Rhino cargo 72 vs 24 т, replenishment hotspot'ов) и **ED-19** (G-N1…G-N8 night-01b: требование Odyssey для Operations, claim-lock таймеры, дата деконструкции, «Mining Optimised Hardpoints»/«Mk II Vessel Bay», миграция Epic/Game Pass, beacon 24 ч, «крупнейший starport Dodec», «materials 07.05.2026»).

### 3.2. Пробелы (схлопнуты; исходные ID: GAP-M*, G-B*, P-*) — СТАТУСЫ после ночного аудита 2026-12-27

- **Инженеры:** список — ЗАКРЫТ: `knowledge/engineers.md` (38 инженеров: 25 ship + 13 on-foot; GAP-M1/P-5 закрыты); дата rebalance — ЗАКРЫТА: 4.0.18.08, 06.08.2024 (G-B2/G-B11); остаток: CR-цены ship-модов, on-foot-исполнитель (ED-17/C-7).
- **Odyssey:** suit-модули/оружие — ЗАКРЫТО (ED-16: 4 suit-модели, 11 handheld, цены — night-02b; GAP-M2 закрыт).
- **Миссии:** полный список типов (Bulletin_Board/Types) — GAP-M3/P-2 (открыт); saga/GalNet-саги — G-B3/P-1 (сaga-миссии закрыты отрицательно, night-02b); Team Missions — G-B7 (открыт).
- **Thargoid/Guardian:** статус incursions/AX CZ — GAP-M4/P-9 ЧАСТИЧНО (AX CZ в California Nebula подтверждены, night-02b; остальные incursions — открыты); список guardian-модулей — частично (PLasma Charger/Shard Cannon/Hybrid PD, XG7/8/9 — night-01b).
- **Carriers:** цены Fleet/Squadron Carrier — GAP-M5 ЧАСТИЧНО (Drake 5 млрд CR — вики 2020; Javelin 25 млрд — вики ред. 2025-10-05, офиц. не подтверждено — night-01b); ED-12(г) закрыт; список сервисов — открыт.
- **BGS:** состояния и веса активностей — GAP-M6/P-3 (открыт; состав состояний подтверждён); Turmoil/Expansion — P-3; Frontline Solutions/Beyond Frontline — GAP-M7 (существование подтверждено); ATR — G-B5 ЗАКРЫТ (night-01a: Omnipol/PF ATR).
- **Контрабанда:** полный свод правил на 12.2026 — GAP-M8 (открыт).
- **Корабли:** даты/классы/параметры новых — GAP-M9/P-7 ЧАСТИЧНО (Type-11, Copperhead, Anaconda Mk II, Rhino — подтверждены night-01a/02a; реестры отстают — ED-10); rank-lock 7 кораблей и Vessel Hangar 14 кораблей — закрыты night-02a (ED-15).
- **Ранги/permits:** список и пороги — GAP-M10/G-B1 ЧАСТИЧНО (6 категорий PF закрыты night-02b; Navy 14+14 рангов night-02a; пороги — открыты).
- **Экспедиции:** DW3 — GAP-M11 (открыт); официальные события — G-B4 (открыт); Distant Worlds история — подтверждена (вики ред. 2026-10-22, night-01a).
- **Wiki-lag:** GAP-M12 ПЕРЕСОБРАН (night-01b): Bounty НЕ устарела (ред. 2026-12-21, пост-L&D: Record Cleaner, «sacrificial Sidewinder no longer works»); устарели: Fleet Carrier/Drake-Class (2020-04-02), Community Goal (2015-07-26), Game_Mode (2021-06-30), Squadron (2024-06-06 — до Vanguards), LHS 3447/Asellus Primus (2021-05-29), elite-factions BGS (эпоха 3.x); актуальны: Law and Crime (2026-12-24), Ranks (2026-09-21), Vehicles (2026-12-10), Suits (2026-10-18), Engineers (2026-10-09), PFD (2026-09-15).
- **Колонизация:** метрика «307 014» — G-B9 ЗАКРЫТ (space facilities, night-01b); статистика 101 862/175 973 не пересчитана — P-8 (открыт); highway-проекты — G-B8 (открыт).
- **Платформа:** Console Legacy + Game Pass — G-B10 ЧАСТИЧНО (вторичные источники форумы 06.05.2026; миграция Epic — не найдено, ED-19/G-N5).
- **Роадмап 2026:** 2-е судно «фазы 3» — G-B12 (открыт).
- **Не извлечено:** Passenger-каюты — P-6; Powerplay merits/preparation детально — P-4; CG/Wings/Station services — P-11; CQC актуальность — P-12 (состав подтверждён вики ред. 2026-04-26, night-01a); Combat Bonds — C; beacon-таймер 24 ч — ED-19/G-N6.

## 4. Что НЕ брать в этот документ

Проактивные находки и данные без подтверждения — трассировка сохранена, в механики не включены как факт:

- **newp.io** — отклонён агентом A как ненадёжный («suit upgrades randomly generated», carrier 25 млрд); точечно как комьюнити-справка (thargoidmaelstrom, engineering guide) с пометкой.
- **Вторичные источники B, требующие сверки:** goha.ru (Console/Game Pass — G-B10), siriuscorp.cc (burning stations/Robigo), ed-colonisation-planner (Link-экономика), herzbube.ch (Corsair), simulationdaily/worthplaying/iXBT/MMORPG.com (роадмапы).
- **Bartender / Assets** — off-the-books механика (бартер Assets за Credits); дата и механика не подтверждены (G-B6).
- **Apex Interstellar Transport** — шаттл-сервис (B).
- **Federal Grand Lottery, Bank of Zaonce** — легаси-сервисы, актуальность не проверена (B).
- **CQC** — режим описан (B/C), текущая живость не проверена (P-12).
- **Engineering rebalance «Type-8 (18.08)»** — дата РАЗОБРАНА (night-01a/04a): патч 4.0.18.08 от 06.08.2024 (офиц. заметка); позиция снята из «не брать» — перенесена в §2.12 как факт.
- **Combat Bonds / Bonds (Orthrus 30 млн)** — детали не извлечены; источник newp.io ненадёжен.
- **ricardosgaming.com «Trading Guide 2026»** — отклонён как источник ранее (GAPS ED-11/заметка; `_expert_reports/econ-4-ricardosgaming-2026.md`).

---
*Свод собран 2026-12-27 по отчётам `_expert_reports/mechanics-A.md`, `_expert_reports/mechanics-B.md`, `_expert_reports/mechanics-C.md`. Расхождения и пробелы — раздел 3 и `knowledge/GAPS.md`.*