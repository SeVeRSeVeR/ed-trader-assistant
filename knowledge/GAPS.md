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
- ED-4 Frontier cAPI: DNS-недоступен из окружения; эндпоинты и порядок получения
  OAuth-ключа не проверены. (Уточнение night-01c: api.frontier.co.uk теперь резолвится,
  но curl → 000 — статус недоступности сохраняется; CLIENT C-3.)
- ED-5 Inara: 503 из окружения — доступность, формат API и свежесть не исследованы
  (нужен playwright/браузер). Косвенно (night-03): коммодити Inara — near-real-time из EDDN;
  API-лимит 2 запрос/мин (2022, [не проверено]).
- ED-6 (частично закрыт 2026-12-27) Источники статики найдены и проверены: модули —
  EDCD/coriolis-data + FDevIDs; корабли — EDCommons (49 кораблей лично проверен);
  контрольный источник — Fandom-вики. Остаток: (а) EDCommons без LICENSE (404 лично) —
  условия использования уточнить у автора; (б) coriolis-data — данные собственность
  Frontier (лицензия NOASSERTION) — права на перераспределение уточнить; (в) Almanac-Core
  (лицензия NOASSERTION) — читать ATTRIBUTIONS.md.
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
  нескольких системах (после расширения systems.json, задача 06); downloads.spansh.co.uk — 403.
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
  grade не найдена ни в вики, ни в EDCommons (путь: in-game/Almanac-Core); (б) кто выполняет
  on-foot upgrades (NPC/игрок) — не найдено; (в) даты патчей 2.1/3.0/3.2/Odyssey U8 (rolls
 -история) — не найдены. Источник механик: `_expert_reports/night-04a-engineers-mechanics.md`.
- ED-13 Режимы и стартовая зона (сборка 2026-12-27, `_expert_reports/game-modes.md` + `starting-zone.md`):
  (а) доступность Operations/multicrew/wing/carrier/колонизации по режимам — не проверено;
  (б) распределение игроков по режимам — конфликт источников (Sammarco 2018 «Open большинство» vs wiki 11.2026 «Solo/Group большинство»);
  (в) точный порядок отзыва District Permit и стартовые кредиты — не проверено;
  (г) лимит участников Private Group; патч введения «Report Crimes Against Me» — не проверено;
  (д) прямая проверка GalNet/форума Frontier из окружения невозможна (bot-защита) — цитаты приняты по вики, нужна браузерная сверка.
- ED-14 Майнинг/ресурсы (аудит agent-18, `_expert_reports/mining-audit.md`): нет ни одного специализированного источника по майнингу в sources.md (fandom Miner — wiki-lag); буры/гидравлические буры не найдены нигде (возможно, в ED не существуют — нужен источник); типы ресурсных точек/колец (Resistant/Deep Core) не описаны; детали Rhino SRV + Mining Rig из mechanics-B не сведены в knowledge (12 rig-ов, 6 одновременно); Synthesis-расхождение B/C — РАЗРЕШЕНО night-04a 2026-12-27 (Synthesis = крафт боеприпасов/расходников из материалов; «обмен» — отдельная функция Material Traders; B прав, C смешал); Pulse Wave Analyser и Mining Rig отсутствуют в реестрах БД; параметры mining-модулей не сведены в сравнительную таблицу. ДОПОЛНИТЕЛЬНО (night-04b 2026-12-27): инженерия mining-модулей (Mining Laser, Abrasion Blaster) вики НЕ подтверждает (PWA `engineering=No`; у Mining Laser/Abrasion секции Engineering нет) — [не проверено]; CR/ч майнинга по данным проекта не посчитан (добытые commodities отсутствуют в снимке Sol — нужны Extraction/Mineral-системы, см. ED-11). Статус ресёрча night-02a — в `_expert_reports/night-02a-mining-tierlist.md` (когда будет готов).
- ED-15 Корабли/тир-лист (аудит agent-20, `_expert_reports/ships-tierlist-audit.md`): тир-лист по направлениям НЕ зафиксирован нигде (есть только вики-рекомендации в mechanics-C: Miner/Explorer/Trader, без Combat); join-рассинхрон ship_slots.ship (fdev-символы vs ships.id — совпадений 21/49); coriolis-поля heatCapacity/fighterHangars/pipSpeed/minthrust не загружены в БД; покоробельных описаний в knowledge/ нет; rank-lock и fighter-слоты не моделируются.
- ED-16 Скафандры/оружие персонажа (аудит agent-19, `_expert_reports/suits-weapons-audit.md`): ED-12(д) не снят (3 vs 4 suit-модели; имена расходятся: Trigger у A — вероятно ошибка); характеристик скафандров и моделей handheld-оружия нет нигде (цены ~50–175 тыс. CR только в mechanics-C); on-foot-контента в БД/датасетах нет; Almanac-Core data/equipment/ (suits/weapons/tools) не извлечён локально (лицензия NOASSERTION — читать ATTRIBUTIONS.md); даты правок wiki Suits/Handheld_Weapon/Pioneer Supplies не извлекались.
- ED-11 Галактическая проверка торговых методов/цифр гайдов невозможна по одному Sol —
  нужны снимки нескольких Refinery/Extraction-систем (Spansh API; помнить ED-8 про rate-limit).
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
  (Spansh API; EDDN gateway/схема; EDSM economy-поля). См. открытые хвосты ED-6/ED-7/ED-8.