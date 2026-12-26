# Игровые режимы Elite Dangerous (Solo / Group / Open) — сводка фактов

## Provenance
- Сборка: 2026-12-27, из отчёта `_expert_reports/game-modes.md` (агент-17, сверка главного агента);
  аудит 2026-12-27 — `_expert_reports/night-01b-audit-part2.md` §5 (expert night-01b: официальные
  заметки 4.5.0.0/4.5.0.1, вики Game_Mode/Law and Crime/Pilots Guide; файл практически полностью
  подтверждён, дополнения внесены главным агентом).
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

- Любое преступление игрока против игрока **мгновенно** создаёт Pilots' Federation Bounty (без UCB-подтверждения), galaxy-wide. [официальные заметки; упоминания PFB/Notoriety/Record Cleaner лично проверены на странице 4.5.0.0; night-01b подтвердил цитаты]
- Исключения: (1) у жертвы отключён «Report Crimes Against Me» (opt-out); (2) uninhabited system; (3) Different Powers в контрольной системе — считается Powerplay «War». Нюанс (night-01b, вики Law and Crime ред. 2026-12-24): атака нейтральных игроков (non-power) в системе с цивилизацией — исключительная юрисдикция Pilots' Federation.
- PFB за murder масштабируется по разнице combat rank и силы кораблей — анти-ganking; корабль атакующего получает max Ship Notoriety; ответ — Pilots' Federation ATR (старые ATR переименованы в Omnipol). Выплата PFB — при выходе из тюрьмы или у Record Cleaner в high-security criminal system (офиц. 4.5.0.0, добавлено night-01b).
- Notoriety: снятие — ожидание (если у сквада активен perk Crime Decay) или платный Record Cleaner (вики Law and Crime 2026-12-24; добавлено night-01b).
- 4.5.0.1: block игрока из death report (снижение повторных встреч). [офиц. 4.5.0.1, 15.12.2026]
- Итог (вывод агента из фактов): ganking-экономика ослаблена, Power-vs-Power легализован.

## Плюсы и минусы (выводы из фактов)

- **Заработок**: PvE-доход (торговля/добыча/миссии) и BGS-вклад одинаковы во всех режимах; Solo исключает rebuy-катастрофы от игроков, но без multicrew-хотспотов; Open — макс. риск потери корабля.
- **Опыт/ранги**: ранги растут PvE-активностями в любом режиме; PvP-контент требует игроков (Open/Group).
- **Безопасность**: Solo — макс.; Open — переменная (хотспоты опаснее); с L&D — защита от сталкеров через block.
- **Сообщество**: распределение игроков — цитата вики Pilots Guide подтверждена и свежа (ред. 2026-11-28): «The majority of players are in Solo or Private Groups»; Sammarco 2018 «Open большинство» — устарел (исторический контекст); количественных данных нет ни у кого (night-01b; ED-13(б) частично закрыт).

## Пробелы (в `knowledge/GAPS.md` ED-13)
Лимит участников Private Group; доступность Operations/multicrew/wing/carrier/колонизации по режимам; патч введения «Report Crimes Against Me» (механика описана в L&D-заметках); количественные данные по доходу/часу. Уточнение night-01b: конфликт wiki-страниц снят — «Bounty» НЕ устарела (ред. 2026-12-21, пост-L&D: Record Cleaner в criminal systems, «sacrificial Sidewinder no longer works») и «Law and Crime» (ред. 2026-12-24) актуальны и в проверенных фрагментах не противоречат; распределение игроков — частично закрыто (цитата Pilots Guide 2026-11-28 подтверждена).