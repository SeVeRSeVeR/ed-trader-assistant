# Реестр источников (docs/sources.md)

Правило накопления (из PoE2Builds §7): все найденные рабочие методы доступа к ресурсам
(URL/API-эндпоинты, обязательные заголовки, особенности Cloudflare/rate-limit/
авторизации, структура ответа) сразу фиксируются здесь с датой — чтобы следующие сессии
не искали их заново.

Полнота записи: №, дата проверки, ресурс, URL/эндпоинт, метод доступа, что даёт, ограничения.
Проверка: ресёрч-сабагент (agent-0, 2026-12-27) + личная curl-сверка главного агента (2026-12-27).

| № | Дата | Ресурс | URL / эндпоинт | Метод доступа | Что даёт | Ограничения |
|---|---|---|---|---|---|---|
| 1 | 2026-12-27 | EDSM — звёздные системы | `https://www.edsm.net/api-v1/system?systemName=<имя>`; также `/api-v1/systems`, `/sphere-systems` (радиус ≤100 ly), `/cube-systems` (≤200 ly) | публичный JSON API, ключ не нужен (нужен для приватных данных) | системы, координаты, станции, фракции (allegiance/government/faction/factionState через showInformation) | **Проверено: 200, `{"name":"Sol"}`.** Rate-limit: серия быстрых запросов → 503; заголовок X-Rate-Limit; api-logs-v1 — 360 запросов/час. Веб-страница доков `/en/api-v1` — 403 из curl (бот-защита), API работает. Nightly JSON-дампы на edsm.net |
| 2 | 2026-12-27 | Spansh | `https://spansh.co.uk/`; `/routes/api` | публичный сайт/API | маршруты, справочники (кандидат на замену eddb.io/SPAX) | **Проверено: 200.** `/routes/api` — 200 по отчёту эксперта; детали эндпоинтов не исследованы |
| 3 | 2026-12-27 | Официальный журнал игры (Journal Manual) | http://hosting.zaonce.net/community/journal/v18/Journal_Manual_v18.pdf ; доки: https://elite-journal.readthedocs.io/ | PDF/HTML, без ключей | формат Journal*.log (JSON Lines), Status.json, Cargo.json | **Проверено: PDF 200.** Журнал лежит локально: `%USERPROFILE%\Saved Games\Frontier Developments\Elite Dangerous\` |
| 4 | 2026-12-27 | eddb.io | https://eddb.io/ | — | (ранее: API кораблей/модулей/станций) | **Проверено: 410 Gone — сервис закрыт** (анонс закрытия, апрель 2023, forums.frontier.co.uk). НЕ использовать |
| 5 | 2026-12-27 | EDDN | https://eddn.edcd.io/ | релей JSON-событий (EDMC/мосты) | market-события, статус станций (динамические данные) | Корень → 200 («EDDN Monitor»); `/schemas/` → 403, `POST /uploads/` → 404 из этого окружения. **Рабочие URL gateway/схем не подтверждены** (GAPS) |
| 6 | 2026-12-27 | Frontier cAPI (официальный companion API) | api.frontier.co.uk / oauth.frontier.co.uk | OAuth-клиент (ключ Frontier) | данные командира (статус, ранги, кредиты) | **Из этого окружения DNS не резолвится** (curl 000). Факт существования подтверждён (FAQ INARA). Эндпоинты не проверены |
| 7 | 2026-12-27 | Inara | https://inara.cz/ | веб/API сообщества | детализация BGS, данные командиров | **Проверено: 503 из curl** (бот-защита/недоступно из окружения); детали не исследованы |
| 8 | 2026-12-27 | SPAX | spax.occam.su / spax-occam.su | — | — | **НЕ СУЩЕСТВУЕТ**: DNS не резолвится (exit 6), GitHub/веб-поиск — 0 результатов. Вероятно, nhầmчение названия (возможно, Spansh, №2) |

## Состав издания Elite Dangerous: Deluxe Edition

- **Подтверждено несколькими источниками:** Deluxe = базовая игра (содержащая Horizons-контент,
  выданный всем бесплатно с 27.10.2020) + **Odyssey**.
  Источники: Epic Games Store («Includes Elite Dangerous: Odyssey», сниппет 2024-02-28,
  прямое подключение 403 bot-защита); Steam app 359320 (описание через Steam API — по отчёту
  эксперта; **личная повторная проверка API dала `success:false`**, требуется повторная сверка
  через страницу store.steampowered.com/app/359320 или browser MCP); анонс Horizons-free
  (forums.frontier.co.uk, 555392).
- DLC Steam: 1336350 = Elite Dangerous: Odyssey; 1496130 = Odyssey Official Soundtrack.
- Полный состав за пределами «база + Odyssey» (косметика и пр.) — **не подтверждён** (GAPS ED-1).

## Примечания к методам

- EDSM: батчить запросы, соблюдать паузы (rate-limit 503 при серии); для массовых данных
  предпочесть nightly-дампы вместо API-обходов.
- Все curl-пробы 2026-12-27 выполнялись из Git Bash (Windows); для ресурсов с bot-защитой
  (Epic, EDSM-доки, Inara) использовать playwright MCP или браузер пользователя.
- Статика игры (корабли/модули/материалы): eddb.io мёртв; кандидаты — community-датасеты
  (EDCommons github.com/uruskan/EDCommons — не проверялся детально), EDDN-сообщения
  shipyard/outfitting (после подтверждения gateway), Inara (после проверки доступности).