# GAPS — явный список неподтверждённых фактов

Формат записи: `ED-<N> <тема> — что не подтверждено; источник/план проверки; дата`.
Правила: всё, что не удалось подтвердить, попадает сюда и НЕ используется в выводах
как факт. Пробел закрывается записью «закрыт <дата>: <чем подтверждено>».

## Открытые

- ED-1 (частично закрыт 2026-12-27, night-02b) Состав Deluxe: **ЗАКРЫТ через Wayback-снапшот
  Steam 2026-12-24** — Deluxe = Elite Dangerous (с Horizons-контентом, бесплатно с 27.10.2020)
  + Elite Dangerous: Odyssey; косметика (5 separately-sold внутриигровых товаров) в состав не
  входит. Хвост: названия 5 cosmetic-товаров — CLIENT (JS-рендер Steam, C-5).
  Зафиксировать в `knowledge/deluxe_edition.md` — при интеграции аудита 01.
- ED-3 (частично) EDDN: gateway `:4430/upload/` и схема `commodity/3` подтверждены
  (тестовый POST 200, агент-2); реестр схем `/schemas/` — 403; хостинг
  schemas.eddn.freedesktop.org — DNS не резолвится. Потребитель истории не написан.
  (Доп. 2026-12-29, N7-EXEC: написан точечный потребитель ЧЕРЕЗ сторонний
  community-архив edgalaxydata.space (`tools/sync/fetch_eddn.py`, ключ
  sync_state `eddn_prices`); собственная подписка на gateway не реализована —
  см. ED-38.)
- ED-4 Frontier cAPI: DNS-недоступен из окружения; эндпоинты и порядок получения
  OAuth-ключа не проверены. (Уточнение night-01c: api.frontier.co.uk теперь резолвится,
  но curl → 000 — статус недоступности сохраняется; CLIENT C-3.)
- ED-5 (частично закрыт 2026-12-27, night-05a) Inara: curl из окружения — 503 (bot-защита
  на egress), НО страницы inara.cz отдаются через FetchURL — лично прочитана полная выдача
  inara.cz/elite/market-traderoutes/ (2026-12-27): формат карточек маршрутов (возраст цен
  «Updated X hours ago», profit per unit/trip/hour, % маржи, pad, «Max. price age: 3 days»,
  дисклеймер). market-commodities вернул пустое тело — не проверено. Косвенно (night-03):
  коммодити Inara — near-real-time из EDDN; API-лимит 2 запрос/мин (2022, [не проверено]).
  Остаток: формат API/свежесть через браузер — уточнить при необходимости (CLIENT C-2).
- ED-6 (частично закрыт 2026-12-27) Источники статики найдены и проверены: модули —
  EDCD/coriolis-data + FDevIDs; корабли — EDCommons (49 кораблей лично проверен);
  контрольный источник — Fandom-вики. Остаток: (а) EDCommons без LICENSE (404 лично) —
  условия использования уточнить у автора; (б) coriolis-data — данные собственность
  Frontier (лицензия NOASSERTION) — права на перераспределение уточнить; (в) Almanac-Core
  (лицензия NOASSERTION) — читать ATTRIBUTIONS.md.
  ОБНОВЛЕНИЕ 2026-12-29 (ночная сессия night29, этап 01, вердикт
  `instructions/2026-12-29/reports/01-hull-db-consensus.md` §14.2 п.6/§14.3, решение ГЧ
  OI-8 вариант A) — итоги лицензий: coriolis-data LICENSE.md (raw
  github.com/EDCD/coriolis-data/master/LICENSE.md, дата обращения 2026-12-29): "All Data
  and associated JSON files are intellectual property and copyright of Frontier
  Developments plc ('Frontier', 'Frontier Developments') and are subject to their terms
  and conditions"; код (Javascript/CSS/HTML/SVG only) — MIT, Copyright (c) 2015
  Coriolis.io, Colin McLeod; ДАННЫЕ (включая ships/*.json) — НЕ под MIT. EDCommons:
  LICENSE отсутствует (лично, GitHub API 2026-12-29: license=null, 0 упоминаний
  лицензии/условий/Frontier в README.md/CONTRIBUTING.md); отсутствие лицензии НЕ делает
  данные «свободными» — это те же игровые статданные, заявленные IP Frontier.
  russian_ru.json (RU-локализация) — GPL-3.0, Cybertveu/ed-localization-fix (подробнее —
  ED-27; покрытие 252/252 armor-символов подтверждено H4 r2/H5 М4). Расхождения
  EDCommons↔coriolis — 0 на 49 кораблях (масса/броня; main-verification §6). Детали
  дублированы в `docs/sources.md` №4/№6 (дополнения 2026-12-29). КРАСНАЯ ЛИНИЯ:
  ПУБЛИЧНАЯ выкладка installer/репозитория с `data/coriolis` + ed.db — запрещена до
  закрытия ED-6 (писменное разрешение/лицензия Frontier); личная сборка на ПК
  пользователя — допустимый риск статус-кво (те же данные уже в dist как сырые JSON).
- ED-7 (открыт → CLIENT, night-02b 2026-12-27) Базовые (статические) цены товаров: источник
  не найден — проверены вики (Commodities — цены динамические), FDevIDs, Almanac-Core,
  GitHub-поиск dat-парсеров. Путь только извлечение dat-файлов игры на машине пользователя
  → CLIENT_CHECKS C-6.
- ED-8 (частично закрыт 2026-12-27, night-03 + night-02b) Spansh: rate-limit НЕ
  документирован ни в одном доступном источнике (OpenAPI v3.9.4 — 0 упоминаний rate/429/quota;
  GitHub issues — 0; сайт — SPA без static-правил) → считать строгим, рекомендация:
  conservative pacing (пауза 1–2 с + backoff на 429/5xx) — принято в practice tools/sync.
  Свежесть агрегируемых данных: эмпирика одной точки (снимок Sol 21:10 UTC): 7/10 станций —
  возраст 0.5–10.4 ч, system.date на 14 мин новее конца sync → агрегация EDDN→Spansh для
  активных станций — минуты; guidance сообщества — порог надёжности ~6 ч (newp.io/trade,
  sources.md №28). Детали: `knowledge/economy_update_cadence.md` §2. Остаток: замеры на
  нескольких системах (после расширения systems.json, задача 06).
  УТОЧНЕНИЕ 2026-12-27 (night-10b + личная сверка ГА): прежнее «downloads.spansh.co.uk — 403»
  НЕ подтверждается: хост публичен (night-10b: 403 был на дефолтном curl-UA одного файла;
  личная сверка ГА 2026-12-27: systems_1day.json.gz → 200 и с UA, и БЕЗ UA). Причина 403
  не установлена (вероятно per-file/временное); практика — browser-like UA. Rate-limit
  по-прежнему не документирован и не замерен (abuse-поведение неизвестно) — pacing ≥2 с
  сохраняется. См. sources.md №38.
- ED-9 (частично закрыт 2026-12-27) Fandom-вики: даты правок установлены лично (RU «Экономика» — 2025-03-02; EN «Market Economy» — 2025-09-28, содержательная 2023-05-31); лицензия страницы не подтверждена (футер предполагает CC BY-NC-SA).
- ED-10 (частично закрыт 2026-12-27, уточнён аудитом agent-20) «Python Mk II»: корабль **существует в игре** — есть в БД
  (id `python_nx`, 67 527 359 CR, Odyssey/Trailblazers; сверено лично agent-12 + БД). Реестры
  coriolis-data/FDevIDs отстают от игры. Уточнение: **Copperhead есть в реестре FDevIDs**
  (fdev_shipyard, id 129051870, MediumSmuggler01 — лично сверено), но без статистики в
  датасетах; **Nomad — SLV** (ship-launched vessel), в shipyard-реестре отсутствовать обязан.
  В БД ships нет: Copperhead (статистики), Nomad (SLV), Rhino SRV (техника), Dodec (станция).
- ED-12 (частично закрыт 2026-12-27, night-02b + night-04a) Расхождения между отчётами
  сабагентов — статусы (сверка 2026-12-27, `_expert_reports/mechanics-A/B/C.md`;
  разрешения — `_expert_reports/night-02b-suits-discrepancies.md`, `night-04a-engineers-mechanics.md`):
  (а) цена Python Mk II — ЧАСТИЧНО: принята EDCommons **67 527 359 CR** (evidence
  `in_game_verified`, v4.5.x, наблюдение 2026-12-21; лично сверено в data/ed_commons/
  ships.json 2026-12-27); вики-значение 59 255 259 — вероятно устарело, НЕ использовать;
  третьей сверки нет (Inara 503). Остаток: перепроверить при доступе к Inara/игре.
  (б)–(з) ЗАКРЫТЫ 2026-12-27 (перенесены в «Закрытые» ниже).
- ED-16 (закрыт 2026-12-27, night-02b) Скафандры/оружие персонажа — см. «Закрытые».
- ED-17 (открыт, night-04a 2026-12-27) Инженерия — остатки: (а) CR-стоимость ship-модов по
  grade не найдена ни в вики, ни в EDCommons (путь: in-game/Almanac-Core); grade материалов
  инженерных модификаций также не подтверждён источником — в датасет вердикта 07 они не
  входят (`_expert_reports/night29-07-signoff-p2.md`, 2026-12-29); (б) кто выполняет
  on-foot upgrades (NPC/игрок) — не найдено; (в) даты патчей 2.1/3.0/3.2/Odyssey U8 (rolls
 -история) — не найдены. Источник механик: `_expert_reports/night-04a-engineers-mechanics.md`.
- ED-20 (открыт, night-07b UX-ревью 2026-12-27) Данные для фильтров/маркеров поиска, которых
  НЕТ в проекте: (а) permits станций (доступ по разрешению) — ни в EDCommons ships.json, ни
  в FDevIDs, ни в Spansh-снимке экономики не найдено; (б) требования репутации/ранга
  фракции для покупки/продажи товаров. Следствие: приложение НЕ проверяет permits/репутацию
  и показывает явный дисклеймер в UI; пробел остаётся открытым (путь: игровые реестры/
  EDMC-плагины, не проверено в автономной сессии). Источник замечания:
  `_expert_reports/night-07b-ux.md` (U3).
  ОБНОВЛЕНИЕ 2026-12-27 (night-10c): по (а) найден единственный бесплатный источник —
  community-таблица permits на Inara logbook 78774 (https://inara.cz/elite/logbook/78774/,
  «система → условие → выгода»; таблицу ведёт сообщество, свежесть НЕ проверена; API
  permits у Inara не реализован; публичных GitHub/JSON-реестров не найдено). Путь для
  v2: статический сид-файл с пометкой «возможно устарело» + дата; динамической проверки нет.
  По (б) публичного структурированного источника не найдено (личная проверка night-10c:
  поиск inara/forum) — остаётся открытым. Отчёт: `_expert_reports/night-10c-graph-model.md`.
- ED-21 (открыт, гейт 09 сессии 2026-12-27) Acceptance-порог `build_db.py` («экономика Sol:
  >= 900 строк commodities») стал недостижим после перестроения списков upstream: снимок
  Spansh 23:12:54Z содержит 685 строк (Daedalus 355→101 уникальных символов, M.Gorbachev
  41→46; остальные 8 станций не изменились — не обрезка fetch). По железному правилу гейта
  красная метка НЕ «чинилась»: порог не тронут, ed.db не пересобирался (fail-fast до
  os.replace; рабочий ed.db — предыдущая сборка, 934 строки, data_date 21:41:46Z).
  Открытые вопросы: (а) какой список Daedalus авторитетен (355 или 101) — нужна игровая
  проверка/сверка с другим агрегатором → CLIENT C-8; (б) пересмотреть порог acceptance
  после ответа (не в этой сессии); (в) попутно зафиксировано расхождение отображения при
  блокированной пересборке: возраст строк таблицы берётся из ed.db (21:41Z, «1.5 ч»), а
  футер/метка экономики CLI и UI — из sync_state/снимка (23:12Z, «0.0 ч») — два источника
  возраста в одном экране; устранить после пересборки ed.db (или свести к одному источнику).
  ОБНОВЛЕНИЕ 2026-12-27 03:42Z: снимок Spansh 2026-12-27T03:35:56Z снова содержит 934
  строки (список Daedalus длинный) — порог acceptance ОПЯТЬ достижим; снимок 685 строк
  (26.12 23:12:54Z) был временным всплеском upstream. ed.db пересобран (проект и
  дистрибутив, sha a2de188c…, data_date 03:35:56Z) — валидатор зелёный на текущих данных.
  Вопрос (а) остаётся (какой список авторитетен при плавании upstream), приоритет снижен;
  п. (в) остаётся открытым как кодовый (два источника возраста), сейчас не наблюдаемый.
- ED-22 (открыт, night-10c 2026-12-27) Формула дальности прыжка и дефолтные дальности
  кораблей — в `knowledge/` нет (только качественное описание game_mechanics §2.2). Источник
  ВОССТАНОВИМ без интернета: формула coriolis `jumpRange = (fuel/fuelmul)^(1/fuelpower) ×
  optmass/mass + Σ jumpBoost` (EDCD/coriolis `Calculations.js`, сверено night-10c живьём) +
  все поля уже в `data/coriolis/modules/standard/frame_shift_drive.json` (74 FSD, incl. SCO);
  masses — `data/ed_commons/ships.json`. Нужен КОД (калькулятор), не запись в знание.
  Хвосты: (а) временные константы прыжка (зарядка ~15 с, safety-кодаун 10 с, цикл ~43.6 с) —
  форумы 2016–2018, на 4.5.0.2 НЕ проверены; (б) дефолтные дальности «из коробки» — либо
  вики-таблица 12 SCO-кораблей (night-10c F10), либо расчёт по defaults coriolis (маппинг
  слотов не доведён); (в) скорости суперкруза по кораблям для t_intra — не найдены.
  Отчёт: `_expert_reports/night-10c-graph-model.md`.
- ED-23 (открыт, night-10b 2026-12-27) Лицензия/перераспределение данных Spansh: игровые
  данные (цены/дампы) — вклад игроков, copyright Gareth Harper (футер сайта); схемы дампов —
  MIT (github.com/spansh/elite_dangerous_schemas); текст ToS извлечь не удалось (JS SPA,
  Wayback пуст) → CLIENT C-9 (браузер: spansh.co.uk/terms, цитаты про bulk/attribution).
  До прояснения: кэшировать дампы у себя — юридический вопрос открыт (аналогия ED-6
  coriolis-data NOASSERTION); on-demand API-запросы (trade/route, /dump) — штатное
  использование сервиса, риск низкий.
- ED-19 (открыт, night-01b 2026-12-27) Новые пробелы аудита game_mechanics (детали —
  `_expert_reports/night-01b-audit-part2.md` §7):
  G-N1 Operations: явное требование Odyssey в заметках не найдено (проверить June Dev Log);
  G-N2 Claim-sniping lock: длительности «30 мин / +23.5 ч» не подтверждены (вики — «short
  period», 4.2.1.2 = 16.10.2025); G-N3 Деконструкция facilities: дата «29.09.2025» не
  подтверждена (механика — вики Demolition + офиц. фиксы 4.4.x); G-N4 «Mining Optimised
  Hardpoints» и «Mk II Vessel Bay» как модули Mk II не найдены (офиц. список Mk II-модулей:
  Ablative Armour, Mining Volley Repeater, Cargo Racks, Biological Scanner); G-N5 Платформа:
  «миграция Epic Games Store-аккаунтов, март 2026» — подтверждений нет; Game Pass/консоли
  Legacy — только вторичные источники (форумы 06.05.2026); G-N6 Beacon-таймер «24 ч»
  (§2.13) — в источниках не найден; G-N7 «Dodec — крупнейший колонизационный starport» —
  прямого подтверждения нет (GalNet-заголовок цитируется вики); G-N8 «materials since
  07.05.2026» (Dodec) — не найдено ни в заметках, ни в вики.
- ED-13 Режимы и стартовая зона (сборка 2026-12-27; частично закрыт night-01b 2026-12-27):
  (а) доступность Operations/multicrew/wing/carrier/колонизации по режимам — не проверено (ОТКРЫТ);
  (б) распределение игроков по режимам — ЧАСТИЧНО: цитата вики Pilots Guide «The majority of
  players are in Solo or Private Groups» подтверждена и свежа (ред. 2026-11-28, night-01b);
  Sammarco 2018 — устарел (исторический контекст); количественных данных нет ни у кого;
  (в) точный порядок отзыва District Permit — ЗАКРЫТ (вики Permits/Region: «permanently
  revoked after gaining any PF rank and docking outside the District»; graduation-миссия при
  первом ранге Combat/Trade/Exploration — PFD-страница); остаток: стартовые кредиты — ОТКРЫТ;
  (г) лимит участников Private Group; патч введения «Report Crimes Against Me» — не проверено
  (механика описана в L&D-заметках; ОТКРЫТ);
  (д) прямая проверка GalNet/форума Frontier из окружения невозможна (bot-защита) — цитаты
  приняты по вики, нужна браузерная сверка (CLIENT C-4).
- ED-14 (частично закрыт 2026-12-27, night-02a) Майнинг/ресурсы — отчёт
  `_expert_reports/night-02a-mining-tierlist.md` (46.8 КБ, источники+даты):
  ЗАКРЫТО: (14.1) найдено 11 специализированных источников по майнингу (Steam 3801926135
  «Rhino Planetary Mining» Dunn обн. 15.12.2026; edrhinomining.pages.dev — атлас
  1 355 deposits/11 систем; newp.io/mining окт. 2026; вики Miner/Mining Rig/Rhino;
  офиц. патчи 4.4.1.0/4.4.1.1; edmining.com ❌ отклонён — устарел); (14.2) буры/
  гидравлические буры в ED НЕ СУЩЕСТВУЮТ (0 результатов вики-поиска и веб-поиска; SSDM
  «drill on the end of a missile» — метафора); (14.3) типы точек закрыты — космос:
  belts/rings/RES, качество Pristine→Depleted (5 ступеней), состав Rocky/Metal Rich/
  Metallic/Icy × депозиты core/surface/sub-surface (матрица 34 commodities на вики),
  RES-бонус 25–100% в 20 км; поверхность — PML (DSS с орбиты), 5 типов тел, Amount
  High→Depleted, Density → эффективность rig'ов; «Resistant» НЕ найдено нигде
  (вероятно, путаница); Deep Core подтверждён; (14.4) Rhino SRV: Vodel, 3 места, 45 м/с,
  груз 72 т, 60 387 CR, ARX EA 02.09.2026 → кредиты 03.12.2026 (офиц. патч 4.4.1.0),
  развёртывается из Large PVH — 13 кораблей (офиц. список); Mining Rig: 12 на Rhino,
  6 одновременно (подтверждено mechanics-B), хранилище 12 chunks (хотфик 4.4.1.1 от
  03.09.2026 поднял с 9); пополнение rig'а: Synthesis 3 Iron + 2 Nickel + 1 Mechanical
  Equipment; (14.5) Pulse Wave Analyser ПРИСУТСТВУЕТ в ed.db (Hpt_MRAScanner_Size0_
  Class1–5; сверка с вики: цены ±5 CR, mass/power совпадают) — утверждение аудита
  agent-18 «отсутствует» было неверно (иск по %pulse%analyser% пропустил); Mining Rig/Rhino
  в реестрах отсутствуют ОЖИДАЕМО (vehicles вне покрытия coriolis/FDevIDs).
  ОСТАТОК: [не проверено] — инженерия mining-модулей вики не подтверждает (night-04b);
  CR/ч майнинга не посчитан (нет данных вне Sol — ED-11); name NULL у PWA Class1–4
  (дефект сборки — см. ED-18(в)); параметры mining-модулей не сведены в сравнительную
  таблицу (кандидат в knowledge при интеграции 01).
- ED-15 (частично закрыт 2026-12-27, night-02a) Корабли/тир-лист:
  ЗАКРЫТО: (15.2) rank-lock — 7 кораблей с ранговыми ограничениями (Federal Navy:
  Dropship 3.Midshipman, Assault Ship 5.CPO, Gunship 7.Ensign, Corvette 12.Rear Admiral;
  Imperial: Courier 3.Master, Clipper 7.Baron, Cutter 12.Duke — вики Navy-страницы;
  в FDevIDs RANK-энтайтлментов нет); (15.3) fighter-слоты — «Fighter Hangar» переименован
  в **Vessel Hangar** (SLF+SLV); совместим 14 кораблей (вики-таблица 13 + Anaconda Mk II),
  ровно совпадает с coriolis fighterHangars=true; FDL/Mamba/Krait Phantom — No.
  ЧАСТИЧНО: (15.1) тир-листы — входы собраны (вики-рекомендации Miner/Explorer/Trader;
  Steam-гайды; ricardosgaming ⚠️), сам тир-лист НЕ собран — решение главного агента:
  сборка в задаче 08 (гайд) на данных ed.db + этих входах; (15.4) join-рассинхрон
  ship_slots.ship — диагностика точная: 21 ключ совпадает с ships.id напрямую + 28 =
  lower(fdev-символ); джойн через ships.fdev_id = fdev_shipyard.id покрывает 47/49;
  off-by-one у Explorer_NX и Corsair (EDCommons/coriolis edID = FDevIDs id + 1); план
  сверки: колонка slots_key/маппинг в build_db.py + джойн по name, не по числовому id.
- ED-18 (открыт, night-02a 2026-12-27) Попутные расхождения (сверка wiki↔БД↔гайды,
  отчёт `_expert_reports/night-02a-mining-tierlist.md` §«Побочные находки»):
  (а) replenishment surface-hotspot'ов: «~2 недели» (вики Miner/Reddit 19.09.2026) vs
  «таймер неизвестен, 169+ ч» (Dunn, 15.12.2026) — [спорно];
  (б) цены Federal Gunship (вики +155 913 CR выше БД) и Kestrel Mk II (вики −1.75 млн CR
  ниже БД) — сверка wiki Navy ↔ ed.db 9/11 совпало, 2 расхождения — [спорно];
  (в) PWA integrity E: вики 32 vs БД 24; category: modules=hardpoint vs fdev_outfitting=
  utility; name NULL у Class1–4 — дефект сборки build_db (заполнять из FDevIDs);
  (г) off-by-one fdev id Explorer_NX/Corsair (см. ED-15(15.4));
  (д) Rhino cargo: 72 т общий vs «24-ton cargo capacity» для refined ore (вики Miner) —
  вероятно, разные сущности (SRV-трюм vs рафинированная руда в rig-контейнере) — уточнить.
- ED-16 Скафандры/оружие персонажа (аудит agent-19, `_expert_reports/suits-weapons-audit.md`): ED-12(д) не снят (3 vs 4 suit-модели; имена расходятся: Trigger у A — вероятно ошибка); характеристик скафандров и моделей handheld-оружия нет нигде (цены ~50–175 тыс. CR только в mechanics-C); on-foot-контента в БД/датасетах нет; Almanac-Core data/equipment/ (suits/weapons/tools) не извлечён локально (лицензия NOASSERTION — читать ATTRIBUTIONS.md); даты правок wiki Suits/Handheld_Weapon/Pioneer Supplies не извлекались.
- ED-11 Галактическая проверка торговых методов/цифр гайдов невозможна по одному Sol —
  нужны снимки нескольких Refinery/Extraction-систем (Spansh API; помнить ED-8 про rate-limit).
- ED-24 (открыт, анализ контрабанды ГА 2026-12-27 — `knowledge/contraband_smuggling.md` §4.2)
  Данные для торговли контрабандой в базе/кэшах и приложении: (а) поле `prohibited_commodities`
  в региональном кэше есть только у Spansh-станций, у EDSM и импорта `game_Market.json` —
  `None` (ответ EDSM `/stations/market` не содержит списка запрещённых товаров, замер
  2026-12-27); (б) `prohibited_commodities` и `services` (признак `'Black Market'`) теряются
  при сборке `econ_markets` в `ed.db` и не используются `trade_engine`/`chain_engine` — на
  замере кэша Sol r=30 из 590 станций 415 имеют список запрещённых, и найдена 1 станция
  (`Franklin Ring`, Groombridge 1618), где `Landmines` есть и в строках рынка (`sell_price=4621`,
  `demand=76`), и в списке запрещённых; (в) признак наличия Black Market в сыром дампе Spansh
  не сохраняется в кэш, а поле `controllingFactionState` в снимке Sol `null` у всех станций
  (Lockdown по дампу не проверить); наиболее свежий доступный индикатор открытого чёрного
  рынка — строка `'blackmarket'` в `StationServices` события `Docked` журнала игрока (у
  Chamberlain's Rest в HIP 97950 подтверждено на 2026-12-27T08:15:49Z); (г) цен сделки именно
  через Black Market Contacts внешние Spansh/EDSM/Market.json не содержат — считать прибыль
  чёрного рынка по `sell_price` обычного рынка нельзя. Не закрыто — реализация защиты/
  хранения списков в приложении предложена отдельно после согласования с пользователем.
- ED-25 (открыт, анализ контрабанды ГА 2026-12-27 — замена мёртвой ссылки «GAP-M8» в
  `game_mechanics.md` §2.9 и §«Пробелы»): правила и экономика контрабанды/чёрного рынка на
  версии 4.5.x (после L&D 4.5.0.0 от 09.12.2026): (а) вики-страница Black Market (ред.
  2026-03-26) дореформенная — фразы «легален только при anarchy» и «вне anarchy — риск
  fine/bounty» не перепроверены живьём на 4.5.x; (б) точная сумма/процент штрафа за единицу
  запрещённого товара и порог сканирования манифеста на 4.5.x в проверенных источниках не
  зафиксированы — численно не приводить; (в) повышение цен нелегала на high-sec рынках в
  патче 4.5.0.2 (17.12.2026) и «Delaine +30% black market profits» в `game_mechanics.md`
  помечены `[не проверено]` — нет проверенного первоисточника с точным множителем и областью
  действия; (г) фактические внутриигровые параметры модулей L&D Scanner Scrambler, FSD
  Destabiliser, Emissions Sink Stabiliser, Manifest Scan Neutraliser в БД не сведены
  (подтверждена только принадлежность общие vs эксклюзив Copperhead).
- ED-26 (открыт, проверка пермитов ГА 2026-12-27) Признак разрешения на вход в систему
  (permit) отсутствует в локальных таблицах (`econ_systems` — колонок permit нет, проверено
  PRAGMA `knowledge/ed.db` 2026-12-27) и в схеме регионального кэша (ключи `sysrec`:
  `name, id64, coords, distance_ly, fetched_at`). В сыром ответе источника EDSM
  `GET https://www.edsm.net/api-v1/sphere-systems?systemName=HIP%2097950&radius=5&showCoordinates=1`
  (запрос ГА 2026-12-27, 4 системы) ключи объектов системы — только `bodyCount`, `coords`,
  `coordsLocked`, `distance`, `name`; поля permit там нет. Поэтому маршруты приложения НЕ
  проверяют системы с разрешением (permit) — в деталях контрактов показано честное
  предупреждение «не проверяется»; данные не выдумываются. Для закрытия нужен отдельный
  проверенный источник списка permit-систем (напр. реестр EDSM/вики permit locks) с лицензией.
- ED-27 (открыт, этап 03 RU-названия модулей 2026-12-28) Лицензия/перераспределение
  RU-локализации модулей: `data/fdevids/module_ru.json` собран из `russian_ru.json`
  репозитория `Cybertveu/ed-localization-fix` (тег v1.2.1, sha 9f786319..., GPL-3.0) —
  строки ИЗВЛЕЧЕНЫ СООБЩЕСТВОМ из файлов русской локализации клиента игры Elite
  Dangerous; сама репозиторная лицензия GPL-3.0 покрывает производный JSON, но права
  Frontier на исходные строки локализации клиента не прояснены (аналогия ED-6: данные
  игры/локализации — читать/использовать локально можно, публичное перераспределение —
  открытый вопрос). Пометки уже проставлены: meta JSON (source/license), `docs/sources.md`
  №45, «Помощь» §18 в UI («не официальный перевод Frontier»). Для закрытия — лицензия/
  разрешение на строки локализации от Frontier либо подтверждение допустимости
  извлечённых строк сообществом.
- ED-28 (открыт, night29-01/02 2026-12-29 — вердикт
  `instructions/2026-12-29/reports/01-hull-db-consensus.md` §14.2 п.1, решение ГЧ OI-9)
  Аномалия diamondback_explorer: **Mirrored Surface Composite mass=26 т при
  Military/Reactive=47 т** (hullboost 2.5 у всех трёх). Аномалия присутствует в upstream
  EDCD/coriolis-data master (raw fetch 2026-12-29; у остальных 48 кораблей Mirrored ==
  Military == Reactive по массе — замер H5 М1: аномалия одиночна); импортирована в
  `ship_bulkheads` КАК ЕСТЬ (БД — зеркало источника; provenance честно указывает
  `data/coriolis/ships/diamondback_explorer.json`); «чинить» 26→47 ЗАПРЕЩЕНО (выдуманное
  число; источник говорит 26); значение 26 случайно совпадает с массой Reinforced у Python
  — наблюдение, НЕ основание для правки. Игровая сверка — CLIENT_CHECKS C-11 (этап 02/12);
  acceptance spot-check `mass==26` — легитимное исправление апстрима должно быть видно
  как изменение, а не «пропало молча». Замеры: H1/H2 r2 OI-9, main-verification §10.
- ED-29 (открыт, night29-01 2026-12-29 — вердикт §14.2 п.2) Mk II Ablative
  (anaconda2/explorer_nx, по 6 записей у каждого; eddbID key-absent) — семантика
  mass/hullboost не сверена с игрой [не проверено]; граница ГЧ (main-verification
  «Итог шага B»). Игровая сверка — CLIENT_CHECKS C-12 (этап 02/12).
- ED-30 (открыт, night29-01 2026-12-29 — вердикт §14.2 п.4) T&C frontierstore.net —
  юридическая сила не проверена [не проверено — страница не отдала текст, SPA/защита,
  2026-12-29] (h3-r2 OI-8 п.5). Путь проверки — браузер/игрок. Смежное: ED-6 (корпусные
  данные), ED-23/CLIENT C-9 (T&C Spansh).
- ED-31 (открыт, night29-01 2026-12-29 — вердикт §14.2 п.7) Расхождение 252
  `*_Armour_*` символов `data/fdevids/outfitting.csv` ↔ 247 записей bulkheads coriolis
  (5 записей) — природа [не проверена, не установлена]; влияет на колонку `symbol` /
  RU-join (тест покрытия писать data-driven, не хардкодить 247/252). Замеры: H4 r2,
  H5 М4. Зона: исполнитель этапа 02.
- Заметка: ricardosgaming.com «Trading Guide 2026» проверен и **отклонён** как источник
  (расхождения трюмов с БД, маршруты отсутствуют) — 2026-12-27, отчёт
  `_expert_reports/econ-4-ricardosgaming-2026.md`.
- ~~SPAX~~ Источник «SPAX» не существует (DNS/GitHub/веб — 0 результатов); вероятно,
  nhầmчение названия Spansh. Удалено из планирования 2026-12-27.

## Закрытые

- 2026-12-27: ED-16 — Скафандры/оружие персонажа (night-02b, отчёт
  `_expert_reports/night-02b-suits-discrepancies.md`): suit-моделей 4 — Flight Suit (free, не
  апгрейдится) + Artemis (Supratech, Genetic Sampler), Dominator (Manticore, 2 primary),
  Maverick (Remlok, Arc Cutter) по 150 000 CR (wiki Suits, правка 2026-10-18); «Trigger» —
  ошибка agent-A (0 результатов поиска), «Dominion» → Dominator. Handheld: 11 моделей, цены
  50–175 тыс. CR подтверждены (wiki Handheld_Weapon, правка 2026-07-27 + Almanac-Core
  weapons.jsonc; Karma/kinetic, Takada/thermal, Manticore/plasma). Характеристики suits и
  оружия — Almanac-Core `data/equipment/` (in-game observation 2026-08/09; лицензия: MIT своё,
  upstream non-commercial — перераспределение под вопросом). Pioneer Supplies: еженедельный
  ресток (четверг), premium Grade 2–5 уникальны.
- 2026-12-27: ED-12(б)–(з) — расхождения (night-02b, отчёт
  `_expert_reports/night-02b-suits-discrepancies.md`):
  (б) Operations 4.4.0.0 — **30.06.2026** (официальный список обновлений elitedangerous.com;
  «01.07» — ошибка; ARX-EA для Operations не упомянут);
  (в) «saga-миссии» — НЕ СУЩЕСТВУЮТ (0 результатов wiki-поиска и веб-поиска; agent-B отклонён);
  (г) Fleet Carrier (Drake-Class) — 5 млрд CR; 16 падов (8L/4M/4S) И 20 оборонительных турелей
  (оба агента правы — разные метрики); 25 000 т; 1 000 т Tritium; 500 ly (wiki, 2026-08-15);
  (д) suit-типы — 4 модели (см. ED-16);
  (е) SRV — Scarab (Horizons), Scorpion + Rhino (Odyssey); Nomad — SLV («тройка Horizons»
  неверна);
  (ж) ранги — 6 категорий Powerplay (Combat, CQC, Exobiologist, Explorer, Mercenary, Trader)
  + Federal/Imperial Navy по 14 рангов; «Soldier» не существует (wiki Ranks, 2026-09-21);
  (з) AX-контент после Второй войны Thargoid — ОСТАЁТСЯ (NHSS/hyperdictions, AX Conflict
  Zones в California Nebula, статичные точки, Titan wrecks; newp.io/axcombat 2026-12-27;
  outfitting.csv содержит AX-модули; agent-B прав).
- 2026-12-27: ED-1 (основная часть) — Состав Deluxe (night-02b): Wayback-снапшот Steam
  (store.steampowered.com/app/359320, снапшот 2026-12-24): «Deluxe Edition includes: Elite
  Dangerous, Elite Dangerous: Odyssey»; Horizons в базе бесплатно с 27.10.2020; косметика —
  5 separately-sold товаров, в состав не входит. Хвост (имена cosmetic-товаров) — CLIENT C-5.
- 2026-12-27: ED-2 (реестр источников) — `docs/sources.md`, 14 записей (агенты 0–3 + личная сверка).
- 2026-12-27: ED-6 частично — найдены и лично проверены источники статики кораблей/модулей
  (EDCommons ships.json 49 кораблей; FDevIDs outfitting.csv; coriolis-data) и экономики
  (Spansh API; EDDN gateway/схема; EDSM economy-поля). См. открытые хвосты ED-6/ED-7/ED-8.- 2026-12-28: QA-раунд 09 (ночная сессия) — в ed.db зафиксировано расхождение источников hardpoints: ship_slots/coriolis-совместимые данные vs ships.hardpoints_json (EDCommons-импорт, class-0 у части кораблей, в т.ч. Python/Anaconda). На расчёты фита не влияет (fit_engine использует слоты), в гайде добавлено примечание (§6). Источник: _expert_reports/night28-09-guide-GE1-r1.md (N-2).

- 2026-12-29 (ночная сессия, этап 06 — вердикт 06 §18.2, дословно O3 r2):
- ED-RU-TERMS [не проверено]: точные русские строки внутриигрового меню режимов
  отображения Elite Dangerous (Options → Graphics → Display) по источникам не
  найдены. RU-локализация игры подтверждена Steam API 2026-12-29; EN-термины
  Fullscreen/Windowed/Borderless и путь меню подтверждены (ed-chat README,
  PCGamingWiki, 2026-12-29). В UI/«Помощи» использовать подпись
  RU(пояснение)+EN(термин игры) — см. финальные тексты O3 r2; выдуманный
  игровой RU-термин не фиксировать.
- ED-JOURNAL-POLICY [не проверено]: явного письменного разрешения Frontier на
  read-only инструменты, читающие Journal/Status, не найдено; консервативная
  позиция принята по классу EDMC (документированная практика) и ограничениям
  EULA §3(b)-(e): только свои локальные файлы, только чтение, без сети при
  чтении, без инъекций/хуков/эмуляции ввода. Источники — docs/sources.md.
- ED-32 (открыт, night29-07 этап 07 2026-12-29 — вердикт P3 r2 `_expert_reports/
  night29-07-p3-r2.md`; внесено ГЧ после 5 подписей) Датасет инженерных модификаций
  `data/engineering/engineering_modifications.json`: минимальный производный
  справочный срез из EDCD/coriolis-data `modifications/*.json` — данные IP Frontier
  Developments plc (LICENSE.md coriolis-data, GitHub-статус NOASSERTION), права на
  перераспределение не подтверждены — наследуется КРАСНАЯ ЛИНИЯ ED-6. Допущено:
  ЛИЧНАЯ сборка на ПК пользователя (статус-кво) и показ в UI с подписью источника
  и даты снимка. Запрещено: публичная выкладка installer/репозитория и любые
  инженерные числа в публичной сборке — до писменного разрешения Frontier.
  Техническая защита dist: ignore-паттерн `engineering` в `tools/build/make_dist.py`
  (исключение `data/engineering/` из бандла) + тест-ловушка регрессии. Хвост
  устаревания (слияние с P5 r1 §4 по решению ГЧ): патчи игры меняют значения
  (прецедент ребаланса 4.0.18.08 от 06.08.2024 — `knowledge/engineers.md:19-21`);
  закрытие устаревания — ТОЛЬКО in-game spot-check CLIENT_CHECKS C-14 (запись C-14
  вносится ГЧ на финальном этапе); после каждого крупного патча — пересборка
  датасета и повторная сверка. Хвост закрытия: только писменное разрешение Frontier
  (как ED-6) либо полный отказ от датасета (ветвь B). Смежное: ED-6 (корпусные
  данные), ED-23 (данные Spansh), ED-27 (RU-локализация), ED-17 (CR-цены/grade
  материалов).
- ED-33 (закрыт 2026-12-29, пакет F1–F9 волна 1; был открыт night29-09 этап 09 ревью 2026-12-29 — R9-1/N-2, вердикт ГЧ
  `_expert_reports/night29-09-main-review-verdicts.md`) Параллельные пересборки
  `knowledge/ed.db` разными путями без межпроцессной блокировки: `build_db.py`
  использует фиксированный `ed.db.tmp` + `os.replace`; авто-пересборка после
  эконом-синка (`tools/sync/sync_service.py:791-797`) и `DbRebuildWorker`
  (`app/window.py`) могут наложиться (узкое окно; паттерн существовал до среза
  night29). Защита есть: acceptance fail-fast до публикации tmp, худший исход —
  ложный error в логе + отложенная повторная пересборка. Предложение: lockfile
  build_db или window-level guard, общий для обоих путей. ЗАКРЫТ 2026-12-29
  (пакет F1–F9, волна 1, agent-306): межпроцессный lockfile реализован в
  `tools/knowledge/build_db.py` (stdlib: O_CREAT|O_EXCL, JSON {pid,token,started_at},
  stale-detection по PID (Win32 OpenProcess/GetExitCodeProcess / POSIX os.kill) и
  возрасту >3600с, DbLockBusyError, весь build() под `with db_lock():`); тест
  `app/tests/test_build_db_lock.py` (24 проверки); `knowledge/ed.db.lock` добавлен
  в `.gitignore`. Отчёт: `_expert_reports/feat-f5-db-lock.md`.
- ED-34 (открыт, night29-09 ревью 2026-12-29 — R9-2/N-1) `choose_eddb`
  (`tools/build/make_dist.py:109-133`) выбирает ed.db только по
  (COUNT(econ_markets), MAX(data_date)) — без сверки схемы (ship_bulkheads/
  heat_capacity). Текущее состояние безопасно (корень и dist идентичны). Критерий
  подписан вердиктом 03 §8.1 Г — правка (схема как тай-брейк 2-го уровня) только
  через шаг D (00-rules §6 п.4).
- ED-35 (закрыт 2026-12-29, пакет F1–F9 волна 1; был открыт night29-09 ревью 2026-12-29 — R9-2/N-2) Дубль fdname
  `Weapon_Overcharged` в `data/engineering/engineering_modifications.json`
  (81 blueprint, 80 уникальных fdname; отличие — фича "clip"; uuid разные). В
  `meta.known_discrepancies` дубль не отражён; UI-справка покажет обе записи.
  Правка датасета изменила бы sha256, зафиксированный на этапе 07 — дедупликация
  или запись в known_discrepancies при следующем пересчёте через
  `tools/build/build_engineering_dataset.py`. ЗАКРЫТ 2026-12-29 (пакет F1–F9,
  волна 1, agent-305): дедуп отклонён по фактам — coriolis-датасет содержит ДВЕ
  разные модификации с fdname `Weapon_Overcharged` (MC_Overcharged Multi-cannon
  с clip-штрафом и каноническую); сверка с EDCommons подтвердила clip только у
  Multi-cannon. Решение: явная запись в `meta.known_discrepancies` + лог дублей в
  `tools/build/build_engineering_dataset.py`; датасет пересобран, sha256
  `f91747808511afb96831049444350a18fd0ee1cc724429c680edc4f58c424048`; тест
  `test_engineering_dataset_integrity.py` расширен (38/0).
  Отчёт: `_expert_reports/feat-f3-dedup.md`.
- ED-36 (закрыт 2026-12-29, пакет F1–F9 F4; был открыт night29-09 ревью 2026-12-29 — R9-3/N-3) Спин «Радиус»
  задизейблен галочкой «Только система якоря» безусловно
  (`window.py:_on_search_only_anchor_toggled`), в том числе в режимах
  radius/jumps, где значение спина всё же используется. Поведение задокументировано
  вердиктом 03 §8.1 В (подписано) — правка (включать спин в режимах radius/jumps)
  только через шаг D с панелью 03/04.
  ЗАКРЫТ 2026-12-29 (пакет F1–F9, F4, agent-310, коммит 7178161): чистая
  функция `_radius_spin_enabled(area_mode, only_anchor)` (app/window.py:369) —
  спин гасится галочкой только в охватах anchor/system, в radius/jumps активен
  (факт: ключ кэша региона при only_anchor радиуса не содержит); тест
  `app/tests/test_radius_spin_gate.py` (34 проверки); QA-раунды 1–2 F-пакета
  подтвердили. Отчёт: `_expert_reports/feat-f2-f4-f6-f7-window.md`.
- ED-37 (открыт, вечерний batch 2026-12-29, N6-анализ agent-321 §6 п.1 +
  статус N6-EXEC agent-326) Срез coriolis-data для инженерии: таксономия
  применения модификаций (`modifications/modifications.json`, 59 записей
  type×method) ПЕРСИСТЕНТИЗИРОВАНА — `data/engineering/modifications_taxonomy.json`
  (сборщик `tools/build/build_engineering_taxonomy.py`, sha256 b3fed130…,
  лицензионная схема ED-32 personal_use_only, dist-игнор `engineering` действует).
  НЕ персистентизирован срез `modules.json` (инженеры по grade) — вне
  минимального плана N6; решение за отдельной волной. [не проверено]: состав
  среза modules.json. Источник: дампы `_scratch/night29-07-p2/` (временные,
  могут быть удалены).
- ED-38 (открыт, вечерний batch 2026-12-29, N7-EXEC agent-327; источник —
  отчёт `_expert_reports/evening-n7-analysis.md` §3.3) Сторонний сервис
  edgalaxydata.space (community-архив EDDN, используется `fetch_eddn.py`):
  [не проверено] SLA, rate-limit-документация, ретенция и полнота покрытия
  станций (по live-наблюдению agent-327 покрытие неравномерное — часть станций
  в архиве отсутствует, «пусто» — легитимный статус, не ошибка). Оператор
  сервиса и условия использования не установлены; при недоступности или
  смене домена модуль `eddn_prices` деградирует со статусом error/skipped,
  основная синка региона это не затрагивает. Решение: использовать только как
  ДОПОЛНИТЕЛЬНЫЙ источник (чекбокс в SyncDialog по умолчанию ВЫКЛ); при
  обнаружении официального EDDN-архива с документированным API — мигрировать.
- ED-39 (открыт, крупный batch 2026-12-29, ANALYSIS-P2 agent-329 §8 а/в/г;
  личный SQL-замер ГЧ 2026-12-29 подтвердил пустоту данных) Полные официальные
  enum-токены security-статей систем, состояний станций и состояний фракций
  (BGS) НЕ подтверждены источниками сессии: в ed.db наблюдено только security
  'High' (1/325 систем), station_state 'UnderRepairs'/'None'/NULL (9/681),
  faction state 'None' (6 строк, Sol). Источники для закрытия: офиц. заметки
  4.5.0.0 (elitedangerous.com — списка токенов не содержит), EDSM-доки
  (Cloudflare 403 для curl), live-дамп Spansh /api/dump/{id64} по системе с
  известным низким законом. Влияние: нормализация в app/risk.py обязана быть
  tolerant (unknown → «н/д»), иначе часть систем получит неверный класс риска.
- ED-40 (открыт, крупный batch 2026-12-29, ANALYSIS-P2 agent-329 §8 б;
  решение ГЧ 2026-12-29) В ed.db/кэшах региона security/factions/station_state
  пусты для EDSM-систем (324/325, 672/681, 311/325 без фракций) — поля
  приходят только из дампов Spansh (systems.json=["Sol"]). Кандидаты
  обогащения: EDSM api-system-v1/factions (существует, живой замер 2026-12-29;
  state станций EDSM НЕ отдаёт) и Spansh /api/dump/{id64} (полный набор, но
  ~325 вызовов). РЕШЕНИЕ ГЧ: обогащение ВНЕ рамок batch P1–P4 (меняет
  стоимость/контракты синка); отдельная задача после решения по объёму.
- ED-41 (открыт, крупный batch 2026-12-29, ANALYSIS-P2 agent-329 §8 д)
  RU-словарь подписей security/состояний BGS отсутствует (app/i18n.py покрывает
  только товары/модули). До появления словаря — EN-токены в RU-пояснениях
  (паттерн проекта). Кандидат: маленький словарь по образцу module_ru.json
  (источник — RU-локализация клиента; лицензионная красная линия ED-27/ED-32:
  personal_use_only, НЕ публиковать в dist без проверки).
- ED-42 (открыт, крупный batch 2026-12-29, ANALYSIS-P2 agent-329 §8 е)
  Признак «чёрный рынок доступен» в данных отсутствует (Spansh-дампы: поля
  blackMarket НЕТ — живой замер 2026-12-29; EDSM stations: нет; в ed.db не
  хранится). Единственный источник — журнал игры (app/game_session.py
  read_blackmarket_stations). В UI не обещать наличие/отсутствие чёрного рынка
  по синхронизированным данным.
- ED-43 (открыт, крупный batch 2026-12-29, ANALYSIS-P3 agent-331 §спорные п.1;
  решение ГЧ 2026-12-29) Автопрогон EDDN-цен (P3) берёт ПЕРВЫЕ ≤25 станций в
  порядке region-кэша (DEFAULT_MAX_STATIONS=25 в tools/sync/fetch_eddn.py) —
  при регионе >25 станций остальные в автопрогонах не покрываются. принято как
  ограничение v1 (задача P3 — замкнуть N7 в расписание, не расширять fetch_eddn);
  в помощи честно «до 25 станций за прогон». Расширение (ротация станций
  между прогонами / повышение лимита) — отдельная задача.
- ED-44 (открыт, крупный batch 2026-12-29, EXEC-P1 agent-334 §оговорки;
  личный замер QA-3 cross-B agent-324) Планировщик сессии (P1): (а) цены
  топлива в игре (CR/т) — источника нет, топливо считается только в тоннах
  с пометкой [ОЦЕНКА]; CR-стоимость появляется лишь при явно заданной
  пользователем цене fuel_price_cr_per_t. (б) дальности регионов r=60–100 ly
  не замерены (замерены r=30: план 12 шагов за 0.58 с на region_sol_30.json,
  289 систем/590 станций; без age-фильтра 1.26 с — QA-3 cross-B). Источник
  для (а): игровая сводка/документация FDev или замеры сообщества — отдельная
  задача; до этого цена топлива остаётся [ОЦЕНКА]/пустой.