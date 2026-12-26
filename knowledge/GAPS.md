# GAPS — явный список неподтверждённых фактов

Формат записи: `ED-<N> <тема> — что не подтверждено; источник/план проверки; дата`.
Правила: всё, что не удалось подтвердить, попадает сюда и НЕ используется в выводах
как факт. Пробел закрывается записью «закрыт <дата>: <чем подтверждено>».

## Открытые

- ED-1 (частично) Состав Deluxe Edition подтверждён как «база (с Horizons) + Odyssey»
  (Epic-сниппет + Steam DLC-список), но: (а) полная страница Steam через API дала
  `success:false` при личной проверке 2026-12-27 — перепроверить через browser/playwright MCP;
  (б) доп. содержимое (косметика и пр.) не перечислено в источниках. Зафиксировать в
  `knowledge/deluxe_edition.md`.
- ED-3 (частично) EDDN: gateway `:4430/upload/` и схема `commodity/3` подтверждены
  (тестовый POST 200, агент-2); реестр схем `/schemas/` — 403; хостинг
  schemas.eddn.freedesktop.org — DNS не резолвится. Потребитель истории не написан.
- ED-4 Frontier cAPI: DNS-недоступен из окружения; эндпоинты и порядок получения
  OAuth-ключа не проверены.
- ED-5 Inara: 503 из окружения — доступность, формат API и свежесть не исследованы
  (нужен playwright/браузер).
- ED-6 (частично закрыт 2026-12-27) Источники статики найдены и проверены: модули —
  EDCD/coriolis-data + FDevIDs; корабли — EDCommons (49 кораблей лично проверен);
  контрольный источник — Fandom-вики. Остаток: (а) EDCommons без LICENSE (404 лично) —
  условия использования уточнить у автора; (б) coriolis-data — данные собственность
  Frontier (лицензия NOASSERTION) — права на перераспределение уточнить; (в) Almanac-Core
  (лицензия NOASSERTION) — читать ATTRIBUTIONS.md.
- ED-7 Базовые (статические) цены товаров: источник не найден (dat-файлы игры не
  извлечены; community-парсер dat не найден).
- ED-8 (частично закрыт 2026-12-27, night-03) Spansh: rate-limit не документирован и не
  проверен эмпирически — ОТКРЫТ. Свежесть агрегируемых данных: эмпирика одной точки
  (снимок Sol 21:10 UTC): 7/10 станций — возраст 0.5–10.4 ч, system.date на 14 мин новее
  конца sync → агрегация EDDN→Spansh для активных станций — минуты; guidance сообщества —
  порог надёжности ~6 ч (newp.io/trade, sources.md №28). Детали:
  `knowledge/economy_update_cadence.md` §2. Остаток: rate-limit + замеры на нескольких
  системах (после расширения systems.json, задача 06).
- ED-9 (частично закрыт 2026-12-27) Fandom-вики: даты правок установлены лично (RU «Экономика» — 2025-03-02; EN «Market Economy» — 2025-09-28, содержательная 2023-05-31); лицензия страницы не подтверждена (футер предполагает CC BY-NC-SA).
- ED-10 (частично закрыт 2026-12-27, уточнён аудитом agent-20) «Python Mk II»: корабль **существует в игре** — есть в БД
  (id `python_nx`, 67 527 359 CR, Odyssey/Trailblazers; сверено лично agent-12 + БД). Реестры
  coriolis-data/FDevIDs отстают от игры. Уточнение: **Copperhead есть в реестре FDevIDs**
  (fdev_shipyard, id 129051870, MediumSmuggler01 — лично сверено), но без статистики в
  датасетах; **Nomad — SLV** (ship-launched vessel), в shipyard-реестре отсутствовать обязан.
  В БД ships нет: Copperhead (статистики), Nomad (SLV), Rhino SRV (техника), Dodec (станция).
- ED-12 Расхождения между отчётами сабагентов (сверка 2026-12-27, `_expert_reports/mechanics-A/B/C.md`):
  (а) цена Python Mk II — вики 59 255 259 CR (agent-C) vs EDCommons/БД 67 527 359 CR — не решено;
  (б) дата Operations — 30.06.2026 (agent-B/C) vs 01.07.2026 (agent-A) — вероятно ARX EA vs полный релиз, не решено;
  (в) «saga-миссии» — подтверждены agent-B, не найдены agent-C — требует проверки;
  (г) Fleet Carrier — пады 16 (agent-B) vs 20 жёстких точек и 5 млрд CR (agent-C) — разные метрики/конфликт источников, не решено;
  (д) suit-типы Odyssey — 3 типа (agent-A) vs 4 модели (agent-B/C);
  (е) типы SRV — «SCorpion» (agent-C) vs тройка Horizons (agent-A);
  (ж) категории рангов — «Soldier» (agent-A) vs «Mercenary+CQC» (agent-C);
  (з) AX-контент после Второй войны Thargoid — «остаётся» (agent-B) vs «не подтверждено» (agent-A/C).
  (д–ж зарегистрированы при сводке в knowledge/game_mechanics.md, agent-13, 2026-12-27.)
- ED-13 Режимы и стартовая зона (сборка 2026-12-27, `_expert_reports/game-modes.md` + `starting-zone.md`):
  (а) доступность Operations/multicrew/wing/carrier/колонизации по режимам — не проверено;
  (б) распределение игроков по режимам — конфликт источников (Sammarco 2018 «Open большинство» vs wiki 11.2026 «Solo/Group большинство»);
  (в) точный порядок отзыва District Permit и стартовые кредиты — не проверено;
  (г) лимит участников Private Group; патч введения «Report Crimes Against Me» — не проверено;
  (д) прямая проверка GalNet/форума Frontier из окружения невозможна (bot-защита) — цитаты приняты по вики, нужна браузерная сверка.
- ED-14 Майнинг/ресурсы (аудит agent-18, `_expert_reports/mining-audit.md`): нет ни одного специализированного источника по майнингу в sources.md (fandom Miner — wiki-lag); буры/гидравлические буры не найдены нигде (возможно, в ED не существуют — нужен источник); типы ресурсных точек/колец (Resistant/Deep Core) не описаны; детали Rhino SRV + Mining Rig из mechanics-B не сведены в knowledge (12 rig-ов, 6 одновременно); Synthesis-расхождение B/C без GAPS-ID; Pulse Wave Analyser и Mining Rig отсутствуют в реестрах БД; параметры mining-модулей не сведены в сравнительную таблицу.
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

- 2026-12-27: ED-2 (реестр источников) — `docs/sources.md`, 14 записей (агенты 0–3 + личная сверка).
- 2026-12-27: ED-6 частично — найдены и лично проверены источники статики кораблей/модулей
  (EDCommons ships.json 49 кораблей; FDevIDs outfitting.csv; coriolis-data) и экономики
  (Spansh API; EDDN gateway/схема; EDSM economy-поля). См. открытые хвосты ED-6/ED-7/ED-8.