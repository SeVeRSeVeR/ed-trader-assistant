# Changelog проекта

- 2026-12-27: ревизия пакета ночной сессии — удалён `00-timeplan.md` (почасовая сетка не нужна); в GOAL зафиксировано «качество, а не скорость»; ссылки на timeplan убраны (GOAL, 03).
- 2026-12-27: создан пакет ночной сессии `instructions/2026-12-27/` (GOAL, задачи 01–09); создан `CLIENT_CHECKS.md`.- 2026-12-27 (ночная сессия 2026-12-27, задачи 01–09): аудит и интеграция знаний (01): правки
  knowledge/game_mechanics.md, starting_zone.md, game_modes.md; GAPS ED-13 обновлён, ED-17…ED-20
  добавлены; триаж GAPS (02): ED-16/ED-12(б–з) закрыты, ED-1 частично (хвост C-5), ED-7→CLIENT C-6;
  частота экономики (03): knowledge/economy_update_cadence.md + личный эксперимент снимков Spansh;
  инженеры (04): knowledge/engineers.md; спецификация приложения (05): docs/app-spec.md +
  docs/FEATURE_SPEC.md; реализация приложения (06): app/ (data_layer, trade_engine, sync_service,
  settings, main, tray, window, cli) + tools/sync/fetch_coords.py; тесты 6 файлов; код-ревью
  night-06f (CR-1 BLOCKER исправлен: протокол пересборки ed.db при живом приложении);
  дизайн/UX-цикл (07): 3 раунда, снимки app-01…04 (+v2/v3), правки D1–D19/U1–U18;
  HTML-гайд новичка (08): guide/beginner-guide.html (14 разделов, 15 снимков CC-BY-SA,
  тир-лист «время vs выгода», расчёты дохода механик); гейт 09: reports/09-final-acceptance.md.
- 2026-12-27 (гейт 09 сессии 2026-12-27): валидаторы прогнаны и записаны (reports/09);
  красная метка build_db/run_all (acceptance-порог >= 900 строк vs 685 после перестроения
  списков Spansh) зафиксирована в GAPS ED-21 и CLIENT C-8, НЕ чинилась по железному правилу;
  ed.db — предыдущая сборка (934 строки, 21:41:46Z); DoD-таблица (a)–(i) заполнена.
- 2026-12-27 (сборка дистрибутива по запросу пользователя): tools/build/make_dist.py
  (PyInstaller onedir, данные рядом с exe); app/paths.py (корень проекта от каталога exe
  в frozen-режиме; python для sync-скриптов из PATH); ИСПРАВЛЕН РЕАЛЬНЫЙ БАГ:
  NameError QThreadPool в app/main.py (кнопка синхронизации в GUI падала молча — в
  исходном и в exe режиме; регресс-тест test_sync_bridge_worker добавлен); проверено
  лично: exe запускается, трей/окно/поиск работают, sync ships через UI — ok (0.8 с).
- 2026-12-27 (фикс по запросу пользователя): sync «экономику» в GUI падал с ProgrammingError
  (release/reopen CR-1 из воркер-потока при соединении, созданном в UI-потоке):
  `app/data_layer.py` — `check_same_thread=False` (вся работа под RLock); регресс-тест
  release/reopen из другого потока в `test_data_layer`. Проверено в exe: sync economy —
  fetch ok (934 строк, снимок 27.12 03:35:56Z), автопересборка ed.db ok, статус ok.
  Проектный ed.db пересобран с того же снимка (sha a2de188c); GAPS ED-21 обновлён
  (порог acceptance снова достижим; 685 строк — временный всплеск upstream).
- 2026-12-27 (интеграция разведки night-10a/10b/10c «Лучшие контракты от текущей точки»):
  три эксперта-сабагента разведали источники межзвёздного поиска (отчёты
  `_expert_reports/night-10{a,b,c}-*.md`); личные сверки ГА: EDSM-дамп systemsPopulated
  → 200 (~524 МиБ), sphere-systems → distance+coords, downloads.spansh.co.uk → 200
  (UA-гипотеза не воспроизвелась). `docs/sources.md` — секция G, записи №37–41 (Spansh
  Trade API route/loops/enroute; галактические дампы Spansh; прямые URL EDSM-дампов;
  EDSM sphere/cube/инкремент-окно; EDSM api-system-v1 станции/рынки). `knowledge/GAPS.md` —
  ED-8 уточнён, ED-20(а) обновлён (permits-сид Inara logbook 78774), новые ED-22 (формула
  jump range из coriolis-данных) и ED-23 (лицензия дампов Spansh); CLIENT C-9 (ToS spansh
  через браузер). Создан черновик спеки `docs/interstellar-spec.md` (модель «от текущей
  точки»: on-demand Spansh trade/route + свой расчёт по радиусу + региональный sync;
  4 открытых вопроса). Реализация не начиналась — ждёт решения пользователя.
- 2026-12-27 (решения пользователя по v2): ядро — радиус-поиск с ограничением (фильтр
  радиуса, по умолчанию 2 прыжка, верхняя граница 100 ly, подтверждение >60 ly, кэш TTL 6 ч);
  jump range — калькулятор из coriolis-данных; permits-сид не включаем (решение ГА:
  дисклеймер остаётся). `docs/interstellar-spec.md` обновлена; реализация заказана.
