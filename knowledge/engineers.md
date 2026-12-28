# Инженерия Elite Dangerous — механика и влияние на заработок

> Создано 2026-12-27 (ночная сессия, задача 04). Основа: `_expert_reports/night-04a-engineers-mechanics.md`
> (механика, список, апгрейды) и `_expert_reports/night-04b-engineers-income.md` (влияние на
> заработок) — эксперты-сабагенты (basalt/qwen4); интеграция и личная сверка — главный агент.
> Маркеры: [консенсус] / [спорно] / [не проверено]; оценки — [ОЦЕНКА] с формулой и основаниями.
> Источники 04a: S1 Fandom EN «Engineers» (правка 2026-10-09); S2 «Materials» (2026-07-27);
> S3 «Synthesis» (rev 2026-01-21); S4 FDevIDs engineers.csv (push 2026-12-12; 38 строк лично
> сверено 2026-12-27); S5 EDCommons facts/engineers.json + blueprints.json (in-game verified
> 4.5.x, наблюдение 2026-12-21; ❌ лицензия — только cross-validation, GAPS ED-6);
> S6 офиц. заметка elitedangerous.com/news/updates/4-0-18-08 (200 лично 2026-12-27).

## 0. Кратко

- 38 инженеров: 25 ship + 13 on-foot (pilot equipment). Список подтверждён ТРЕМЯ источниками
  (S1+S4+S5, имена совпадают полностью). [консенсус]
- Доступ: Planetary Approach Suite → Workshop на поверхности планет → приглашение
  (ранг/фракция/условие) → unlock-задача → Grade 1; репутация инженера открывает Grade 2–5.
- Ребаланс инженерии («Type-8 update (18.08)») = патч **4.0.18.08 от 06.08.2024** («18.08» —
  номер версии, не дата; S6). Rolls — точный прогресс по таблице access(1–5)×grade(1–5)
  (20%→100%). [консенсус S1+S6]

## 1. Общая механика доступа [консенсус S1+S5+S4]

- Инженеры — секретные NPC в **Workshops** на поверхностях планет; доступ только кораблям с
  **Planetary Approach Suite**.
- Часть инженеров известна изначально; остальные — через **реферальную цепочку**: репутация с
  известным инженером → сведения о следующем (рефа допускаются после ~Grade 3 + половины
  прогресса к Grade 4 у «родителя»; иногда нужен перезапуск игры — примечание S1).
- Посадка на варп-базу без приглашения = **trespassing** — атака обороны базы.
- После прибытия — **unlock-задача** (сдать предмет/кредиты/ваучеры). Grade 1 — сразу после.
- 5 инженеров в **permit-системах**: Marco Qwent (Sirius), Colonel Bris Dekker (Sol),
  Bill Turner (Alioth), Lori Jameson (Shinrarta Dezhra), Tiana Fortune (Achenar).
- Remote Workshop: можно закрепить (pin) **один blueprint** и крафтить на любой станции с
  Remote Workshop; удалённый крафт **не даёт репутацию**.
- При Odyssey можно поговорить с инженером в auxiliary workshop у ангара.

## 2. Ship-инженеры (25)

Полная таблица (инженер | база | система/тело | регион | как узнать | приглашение | unlock |
специализация с макс. Grade) — в `_expert_reports/night-04a-engineers-mechanics.md` §1.1
(источник S1; кросс-сверка S5). Ключевые для проекта (заработки):

| Инженер | Специализация (макс. Grade) | Почему важен для заработков |
|---|---|---|
| Felicity Farseer (Deciat 6a) | FSD G5; DSS/Sensors/Thrusters G3 | дальность прыжка — галактическая торговля/экспедиции |
| Elvira Martuuk (Khun 5) | FSD G5; Shield G3; Thrusters G2 | FSD G5 (альтернатива Farseer) |
| Selene Jean (Kuk B 3) | Armour G5, HRP G5 | бой/байнти |
| The Dweller (Wyrd A 2) | Power Distributor G5; Pulse Laser G4 | energia-менеджмент, laser-бой |
| Lei Cheung (Laksak A 1) | Shield Generator/DSS/Sensors G5 | щиты — выживаемость в боях |
| Professor Palin (Arque 4e) | Thrusters G5; FSD G3 | манёвренность, ускорение |
| Mel Brandon (Luchtaine A 1c, Colonia) | Thrusters/Beam/Burst/Pulse/Shield/FSD G5 | массовый G5-пакет для торговый/бой кораблей |
| Marsha Hicks (Tir A 2, Colonia) | Multi-cannon/Cannon/Fragment/Fuel Scoop/Refinery/LC G5 | **майнинг** (refinery, collector LC), топливо |
| Etienne Dorn (Los A 2b, Colonia) | 55 blueprint-ов: сканеры, plasma, power, rail gun G5 | сканирование/миссии, универсал |
| Ram Tah (Meene AB 5d) | Chaff/ECM/Heat Sink/Point Defence G5; Guardian LC | защита, Guardian-технологии |
| Tiana Fortune (Achenar 4a, PERMIT) | сканеры + все Limpet Controllers G5 | миссии/контрабанда (limpets) |

Реферальные цепочки (S5, in-game verified; совпадают со «Learned from» S1):
`McQuinn → Selene Jean, Petra Olmanova`; `Selene Jean → Bill Turner, Didi Vatermann`;
`Farseer → Juri Ishmaak`; `Ishmaak → Bris Dekker, The Sarge`; `Ryder → Hera Tani, Etienne Dorn`;
`Hera Tani → Broo Tarquin, Tiana Fortune`; `Martuuk → Marco Qwent, Mel Brandon, Zacariah Nemo`;
`Qwent → Professor Palin, Chloe Sedesi, Lori Jameson`; `Dweller → Lei Cheung, Marsha Hicks`;
`Lei Cheung → Ram Tah`. [консенсус]

Спорное (minor): Chloe Sedesi — регион Witch Head (S1) vs Bubble (S5, упрощённая классификация);
Mel Brandon Shield Cell Bank — G4 (детальная таблица S1) vs G5 (сводная S1). [спорно]

## 3. Механика апгрейдов ship-модулей

### 3.1 Grades и репутация [консенсус S1, где не иное]

- Grade 1 — после unlock-задачи; репутация инженера — 5 тиров; каждый купленный мод даёт
  репутацию (low-grade — меньше). У некоторых инженеров репутация растёт также сдачей
  commodities/exploration data/bounty vouchers.
- Пороги «Required Profit» (продажа data/commodities у инженера): G2 — 500 тыс. CR;
  G3 — 2 млн; G4 — 8 млн; G5 — 16 млн. [не проверено] — один источник (S1).
- Grade'ы проходятся последовательно, но зачеканчивать каждый целиком не обязательно: при
  открытии следующего grade предыдущий автозаполняется. [не проверено] (S1 + reddit-тред).
- У каждого blueprint-а свой max_grade у каждого инженера (S5: 909 записей — G5: 387, G4: 37,
  G3: 186, G2: 20, G1: 28). [консенсус по факту ограничения S1+S5]
- На модуль — **один мод**; новый перезаписывает старый безвозвратно (исключение —
  pre-engineered с двумя модами). [консенсус S1]
- Legacy-моды (до 3.0) конвертируются со снижением на один grade. [не проверено] (S1).

### 3.2 Rolls — прогресс модификации (ребаланс 4.0.18.08, 06.08.2024)

Точное количество прогресса зависит от access level (тир репутации 1–5) и grade
(S1; факт ребаланса — S6 офиц. заметки):

| Grade \ Access | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| 1 | 20% | 25% | 34% | 50% | 100% |
| 2 | X | 20% | 25% | 34% | 50% |
| 3 | X | X | 20% | 25% | 34% |
| 4 | X | X | X | 20% | 25% |
| 5 | X | X | X | X | 20% |

(X = grade недоступен при таком access level.) Ребаланс также: больше материалов с миссий,
больше источников на Grade 4/5 локациях. [консенсус S1+S6]

### 3.3 Blueprints и Merc Coins

- После 3.0 blueprint-и не являются предметами: доступ к grade'ам открывается репутацией
  инженера. Отдельной статьи «Blueprints» на EN-вики нет. [консенсус S1]
- S5 blueprints.json: 190 ship blueprints; больше всего у Etienne Dorn (55), Mel Brandon (46),
  Petra Olmanova/Marsha Hicks (по 42). [консенсус S5]
- **Merc Coins (Operations, 4.4.0.0)**: 29 blueprint-ов помечены is_merc (MercGear-варианты);
  в grade-строках поле merc_coins (5–10 за grade). Механика: Merc Coins покупают у вендоров
  ship modules, blueprint-ы — у инженеров (офиц. заметки Operations). Детали цен —
  [не проверено]. [консенсус S5 + mechanics-B]

### 3.4 Материалы [консенсус S2+S5]

- Три типа: **Raw** (элементы; добыча/SRV-проспектинг; 4 grade, 7 категорий),
  **Manufactured** (искусственные компоненты; salvage/утилизация; 5 grade, 11 секций +
  Meta-Alloys из Thargoid Barnacles), **Encoded** (данные/сканы; 5 grade, 6 секций).
- Хранение: G1 — 300, G2 — 250, G3 — 200, G4 — 150, G5 — 100 ед. Материалы не занимают cargo,
  не влияют на массу, не теряются при redeployment.
- Источники: уничтоженные корабли, награды миссий, ship/wake-сканы, signal sources, майнинг,
  поверхностные ресурсы планет.
- **Material Traders** — обмен одного типа материала на количество другого (в рамках категорий).
- **Technology Broker** — разблокировка спец. предметов: 61 запись (Human 31 / Guardian 30).
- **Synthesis — РАЗРЕШЕНО (закрывает расхождение ED-12 B/C)**: Synthesis = крафт/восполнение
  боеприпасов и расходников из материалов (рецепты Basic/Standard/Premium; 30 рецептов S5, incl.
  mining_rig, srv_refuel/repair/ammo, fsd_injection, chaff, heat_sinks, limpets, munitions incl.
  AX/Guardian). «Обмен материалов» — отдельная функция Material Traders. B прав, C смешал.
  [консенсус S3+S5]

### 3.5 Experimental Effects и pre-engineered [консенсус S1+S5]

- Experimental effect — дополнительный effect поверх мода; **только в Workshops** инженеров
  (нельзя удалённо); один на модуль. S5: 85 experimentals. У pre-engineered без инженерных
  опций (Guardian, mining tools) недоступны.
- Pre-engineered модули (награды CG/лимит-ивенты; ~20 модулей — таблица S1): несут **две
  модификации** одновременно, в т.ч. уникальные; иногда позже у Technology Broker.
  Механика MercGear/Merc Coins (2026) — см. 3.3.

### 3.6 Стоимость [частично найдено]

- **CR-цены ship-модов по grade — НЕ НАЙДЕНЫ** ни в S1, ни в S5 (credits-полей у ship
  blueprints нет). Путь: CLIENT (in-game) / dat-файлы / Almanac-Core — GAPS ED-17(a), CLIENT C-7.
- Известны «входные» costs: The Dweller unlock — 500 тыс. CR; Bris Dekker — combat bonds на
  1 млн CR (S5: или 10 млн); McQuinn/Hicks/Brandon — ваучеры на 100 тыс. CR. [консенсус]
- **On-foot моды**: 500 тыс. / 750 тыс. / 1 млн CR по модификациям (S5 odyssey_mods.credits_cost,
  in-game verified 2026-12-21). [консенсус S5]## 4. Инженерия on-foot (Odyssey): скафандры и handheld-оружие [консенсус S1+S5]

- 13 on-foot инженеров (полная таблица локаций/условий/специализаций — отчёт 04a §3.1;
  Bubble 9 + Colonia 4). Реферальная сеть: `Domino Green → Kit Fowler → Yarden Bond`;
  `Hero Ferrari → Wellington Beck → Uma Laszlo`; `Jude Navarro → Terra Velasquez → Oden Geiger`;
  `Baltanos + Eleanor Bresa + Rosa Dayette → Yi Shen`.
- Все скафандры и handheld-оружия могут иметь **до 4 мод-слотов**.
- Моды on-foot — **единственного качества (не Grades 1–5)**; после установки мод **нельзя
  снять или заменить**. Grade'ы G2–G5 существуют для **апгрейдов снаряжения по семьям**
  (Suit-семьи Remlok/Supratech/Manticore; Weapon-семьи Kinematic Armaments/Manticore/Takada;
  S5 odyssey_upgrades, in-game verified 2026-12-21). Это уточняет game_mechanics.md §2.4
  («Grade 1→5 у on-foot инженеров» — по отчётам B/C): grade'ы не для мод-слотов. [разрешено
  в пользу S1+S5; правка game_mechanics.md — при интеграции аудита 01]
- Скафандр/оружие должны быть grade 2+, чтобы модифицироваться (S1 + ссылка на Frontier
  forums). [не проверено]
- Материалы on-foot — 3 категории: **Assets, Data, Goods**.
- On-foot инженеры **НЕ используют систему репутации-анлоков**: все моды предлагают сразу
  после условий встречи.
- Альтернатива инженерии — premium-снаряжение с предустановленными модами в магазинах
  **Pioneer Supplies** (Concourse): лимитированный сток, еженедельный restock (обычно
  четверг); S1 называет «быстрее и проще» гринда. [не проверено]
- Стоимость on-foot модов: 500 тыс. / 750 тыс. / 1 млн CR (S5 credits_cost, in-game
  verified 2026-12-21). Кто выполняет апгрейды снаряжения (G2–G5) — в источниках не
  указано: [не проверено], CLIENT (GAPS ED-17(б), C-7).
- В S5 odyssey_mods есть повторяющиеся имена модов с разными составами (вероятно, варианты
  под типы оружия; не размечены): [спорно].

## 5. Влияние инженерии на заработок по направлениям

Основа: `_expert_reports/night-04b-engineers-income.md` (факты — Fandom-вики с датами
правок, ed.db Sol 2026-12-26T20:56:29Z). Числовые «до/после» — [ОЦЕНКА] с формулой.

### 5.1 Торговля

- **FSD-инженерия: +60%+ дальности прыжка** (стр. FSD wiki, правка 2026-02-25;
  Increased Range G5: Optimal Mass +45–55%). Влияние на галактическую торговлю: больше
  систем в петлю за сессию, меньше fuel-stopов. [консенсус по viки-данным]
- Прямой рычаг времени внутри системы — **SCO (Supercruise Override)**: суперкруиз до 100×c;
  короткие перелёты ≤1/10 времени; грав-колодец 1–3 мин → ~3 с (стр. SCO wiki, 2026-12-24).
  SCO не инженерный, но критичен для частоты ходок петли.
- Ёмкость: pre-engineered трюмы — Extended Cargo Rack Cl.5/6: трюм 32/64 т, цена 550
  Merc Coins (валюта Operations; НЕ тоннаж — [исправлено 2026-12-28 по QA-раунду
  этапа 09: прежнее «Expanded Capacity G5 / Extended MercCoin — 550 т; в ed.db» было
  неверным прочтением поля extra_json.mercCoin; проверено SQL по ed.db: max cargo
  среди всех модулей = 384 т, MkII Cargo Rack Cl.8 D); Expanded Capacity Cargo Rack
  G5: 32/64 т; MkII racks 96/192/384 т.
- [ОЦЕНКА] Потолок доходности петли (данные Sol 2026-12-26, формула econ-2: маржа×трюм×
  ходки/ч, 6 ходок/ч): Platinum Daedalus→Abraham Lincoln +17 861 CR/т (+48.7%, demand
  134 тыс. т): Type-9 (790 т) ≈ 14.1 млн CR/ходку → **~84.7 млн CR/ч потолок**;
  Python (294 т) ≈ 5.25 млн/ходку → **~31.5 млн CR/ч**. Серебро (+18%, demand 1.87 млн т):
  Type-9 ≈ 29.4 млн CR/ч. Оговорки: теоретический потолок; «10 мин/ходка» — из гайда 2021
  (econ-2), требует проверки на 4.5.0.2; SCO может сжать плечо (до ~×1.5–1.8 — не измерено).

### 5.2 Майнинг

- **Инженерия mining-модулей вики НЕ подтверждает**: Pulse Wave Analyser `engineering=No`;
  у Mining Laser / Abrasion Blaster секции Engineering отсутствуют (вики, 2026-12-27).
  Расхождение с постановкой задачи зафиксировано — GAPS ED-14 (доп.), [не проверено].
- Рычаг эффективности — класс/число модулей (ed.db): Mining Laser C1→C2 damage 2.0→4.0;
  Abrasion Blaster C1 = 4.0; Seismic Impact Launcher C2 = 15.0.
- CR/ч майнинга по данным проекта НЕ посчитан: добытые commodities отсутствуют в снимке Sol
  (нужны Extraction/Mineral-системы — GAPS ED-11/ED-14, расширение systems.json в задаче 06).

### 5.3 Бой (байнти, миссии,цикл убийства) [факты wiki, Grade 5]

- Overcharged Weapon: **до +70% урона**; High Capacity: +50–100% боезапаса;
  Reinforced Shield: +30%; Heavy Duty Armour: +30%; Dirty Thrusters: +40% скорости;
  Overcharged Power Distributor: +40%.
- Влияние на заработок (качественно): быстрее убийство → больше байнти/час и меньше
  расходом/риск; больше боезапаса → longer engagements без стыковки. Количественных
  «CR/ч до/после» в источниках нет — [ОЦЕНКА] невозможна без in-game данных.

### 5.4 Экспедиции / сканирование

- +60%+ range (FSD G5), FSD Injection (+25/50/100% jump range, Synthesis-рецепты),
  supercharge ×1.25/×4; Engineered FSD V1 — ~2–3 св. лет дальше 5A+Mass Manager (оценка
  вики-сообщества). Fuel Scoop — инженерия только Shielded-варианта.
- Влияние: больше систем за сессию → выше доход first-footfall/scan-ценных; меньше fuel-stopов.

### 5.5 On-foot

- 13 Pilot Equipment Engineers, 25 модов (wiki Engineers, 2026-10-09); числовых данных о
  влиянии на доход нет нигде — [НЕ НАЙДЕНО] (GAPS ED-16/17).

### 5.6 Связка с экономикой: как инженерия меняет CR/ч

- Качественно: инженерия — множитель эффективности корабля (дальность→частота ходок;
  урон→скорость цикла; ёмкость→объём за ходку). Прямых численных «CR/ч с инженерией vs без»
  в источниках НЕ найдено; все количественные ориентиры выше — [ОЦЕНКА] с формулами из
  ed.db Sol и гайда econ-2 (2021) — для гайда 08 использовать только с пометками.
- Для приложения (задача 05/06): расчёт CR/час строится на марже×объёме÷времени прыжков/
  ходок; инженерные бонусы (jump range, cargo) — входные параметры корабля из ed.db, а не
  гарантированные множители (честное ограничение в UI/README).