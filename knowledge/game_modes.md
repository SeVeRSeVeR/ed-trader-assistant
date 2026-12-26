# Игровые режимы Elite Dangerous (Solo / Group / Open) — сводка фактов

## Provenance
- Сборка: 2026-12-27, из отчёта `_expert_reports/game-modes.md` (агент-17, сверка главного агента).
- Источники: официальные патчноуты elitedangerous.com/news/updates (4.1.0.0–4.5.0.2; упоминания «Pilots' Federation Bounty», «Notoriety», «Record Cleaner» в 4.5.0.0 лично проверены grep'ом страницы 2026-12-27), официальный Players Guide PDF (устарел в деталях — годится только для определений режимов), Fandom (Game_Mode, Bounty, Law and Crime).
- Маркеры: [консенсус] / [спорно] / [не проверено].

## Режимы (состав на 27.12.2026)

- **Три основных**: Solo, Private Group, Open Play (+ вторичные Arena/CQC и Training). [консенсус отчёта]
- Состав режимов не менялся с 2010-х; в патчах 2025–2026 изменений режимов нет (агент проверил заметки 4.1.0.0–4.5.0.2; в 4.5.0.0 — ноль упоминаний режимов). [агент-17]
- Определения (официальный Players Guide): Solo — «never encounter other human Commanders, but the game simulation will still take into account all other players»; Private Group — «filtered list» приглашённых; Open — «encounter all other Commanders playing the same way». BGS общий во всех трёх режимах.

## Влияние режимов на механики

| Механика | Solo | Private Group | Open |
|---|---|---|---|
| BGS/галактика, миссии, торговля | да, без режимных модификаторов дохода | да | да |
| NPC-криминал/штрафы | те же галактические правила (заметки L&D режимов не различают) | то же | то же |
| PvP / PFB | невозможен | только между участниками | любой игрок |
| Wing (до 4), multicrew | недоступны (нужны игроки) — вывод агента [не проверено] | доступны | доступны |
| Operations, carrier, колонизация по режимам | [не проверено] — отдельных источников нет | | |

## PvP после Law & Disorder (4.5.0.0, 09.12.2026 — официальные заметки)

- Любое преступление игрока против игрока **мгновенно** создаёт Pilots' Federation Bounty (без UCB-подтверждения), galaxy-wide. [официальные заметки; упоминания PFB/Notoriety/Record Cleaner лично проверены на странице 4.5.0.0]
- Исключения: (1) у жертвы отключён «Report Crimes Against Me» (opt-out); (2) uninhabited system; (3) Different Powers в контрольной системе — считается Powerplay «War».
- PFB за murder масштабируется по разнице combat rank и силы кораблей — анти-ganking; корабль атакующего получает max Ship Notoriety; ответ — Pilots' Federation ATR (старые ATR переименованы в Omnipol).
- 4.5.0.1: block игрока из death report (снижение повторных встреч).
- Итог (вывод агента из фактов): ganking-экономика ослаблена, Power-vs-Power легализован.

## Плюсы и минусы (выводы из фактов)

- **Заработок**: PvE-доход (торговля/добыча/миссии) и BGS-вклад одинаковы во всех режимах; Solo исключает rebuy-катастрофы от игроков, но без multicrew-хотспотов; Open — макс. риск потери корабля.
- **Опыт/ранги**: ранги растут PvE-активностями в любом режиме; PvP-контент требует игроков (Open/Group).
- **Безопасность**: Solo — макс.; Open — переменная (хотспоты опаснее); с L&D — защита от сталкеров через block.
- **Сообщество**: распределение игроков — [спорно]: Sammarco 2018 «Open — большинство» vs wiki Pilots Guide (правка 11.2026) «большинство в Solo/Group» (пробел ED-13).

## Пробелы (в `knowledge/GAPS.md` ED-13)
Лимит участников Private Group; доступность Operations/multicrew/wing/carrier/колонизации по режимам; патч введения «Report Crimes Against Me»; количественные данные по доходу/часу; конфликт wiki-страниц «Bounty» (частично до-L&D) и «Law and Crime» (актуально L&D); распределение игроков по режимам.