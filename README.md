# EDTraderAssistant — помощник торговца для Elite Dangerous

[![Последний релиз](https://img.shields.io/github/v/release/SeVeRSeVeR/ed-trader-assistant)](https://github.com/SeVeRSeVeR/ed-trader-assistant/releases/latest)
![Платформа](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-blue)
![Python](https://img.shields.io/badge/Python-3.14-yellow)

Торговый помощник для **Elite Dangerous** (Deluxe Edition): локальная база
кораблей, модулей и экономик регионов, поиск межзвёздных и внутрисистемных
торговых маршрутов, синхронизация данных экономики из источников
сообщества, трекер активного маршрута и оверлей поверх игры. После
синхронизации работает офлайн — сетевые действия только синхронизации и
проверка обновлений.

![Главное окно](docs/images/main-window.png)

## Возможности

- **Поиск контрактов**: маршруты «купить в А — продать в В» с ранжированием
  по CR/час; фильтры (корабль, капитал, трюм, маржа, прибыль, возраст
  данных, пала, контрабанда, уровень закона); охваты «от текущей точки»
  (система якоря / радиус / число прыжков) и «в текущей системе».
- **Локальная база данных**: корабли (49 корпусов), модули, инженерный
  справочник (G1–G5), экономики регионов; полная офлайн-пересборка.
- **Синхронизация**: регионы (EDSM/Spansh), корабли и модули
  (EDCommons/coriolis-data), цены сообщества (EDDN); авто-синхронизация по
  расписанию.
- **Маршруты и планирование**: топливо и дальность прыжка на каждое плечо,
  «план сессии», трекер активного маршрута по журналу игры, история цен.
- **Оверлей поверх игры**: маршрут, следующая цель, баланс, топливо и
  позиция; при запуске всегда выключен.
- **Честность данных**: возраст цен показывается всегда; оценки помечены
  [ОЦЕНКА]; источники и их даты указаны.
- **Обновления**: кнопка «Проверить обновления» работает из коробки
  (публичные релизы GitHub).

## Установка

1. Скачайте последний `EDTraderAssistant-Setup-X.Y.Z.exe` со страницы
   [релизов](https://github.com/SeVeRSeVeR/ed-trader-assistant/releases/latest).
2. Запустите инсталлятор (Windows 10/11 x64).
3. Первый запуск: вкладка «Синхронизация» → «Синхронизировать всё»
   (займёт несколько минут).

Подробности — во встроенной «Помощи» и в гайде новичка (меню значка в трее
→ «Открыть гайд»).

## Сборка из исходников

Требования: Python 3.14, PySide6 ( [`app/requirements.txt`](app/requirements.txt) );
для инсталлятора — [Inno Setup](https://jrsoftware.org/isinfo.php).

```bash
pip install -r app/requirements.txt
python app/tests/run_all.py          # тесты (QT_QPA_PLATFORM=offscreen)
python tools/build/make_dist.py      # dist/EDTraderAssistant/
python tools/build/make_installer.py # dist/installer/
```

## Структура проекта

| Путь | Содержимое |
|---|---|
| `app/` | приложение (PySide6), торговый движок, проверка обновлений |
| `tools/sync/` | скрипты синхронизации (EDSM, Spansh, EDCommons, EDDN) |
| `knowledge/` | MD-источники истины (`ed.db` в репозитории не хранится — производный кэш; пересборка — `tools/knowledge/build_db.py`) |
| `data/` | в репозитории не хранится (производные снимки сторонних источников); восстановление — см. ниже |
| `docs/` | changelog, журнал решений, документация MCP и БД |
| `guide/` | гайд новичка (HTML) |

### Развёртывание из чистого клона

Данные не входят в репозиторий (производные и лицензионные оговорки источников —
`knowledge/GAPS.md` ED-6/ED-8). После `git clone` выполните:

1. `python tools/sync/run_all.py` — снимки ships/modules/economy в `data/` и
   пересборка `knowledge/ed.db`.
2. `python tools/knowledge/build_module_ru.py --input <russian_ru.json>` —
   RU-справочник модулей `data/fdevids/module_ru.json` (источник:
   `Cybertveu/ed-localization-fix`, тег v1.2.1, `extracted/russian_ru.json`,
   лицензия GPL-3.0).
3. Инженерный датасет — `tools/build/build_engineering_dataset.py` и
   `tools/build/build_engineering_taxonomy.py` (вход — сырой снимок
   coriolis-data `modifications/`, параметры commit/даты — явные CLI-параметры;
   спецификация — вердикт 07 §3.3).

Снимки экономики (`data/economy/snapshots/`) и справочник символов
`data/fdevids/commodity_ru.json` — закреплённые локальные наборы: штатных
генераторов в проекте нет, они восстанавливаются из рабочего дерева
разработчика (см. журнал решений от 2026-12-30).

## Источники данных и лицензии

Программа использует открытые источники данных сообщества (EDSM, Spansh,
EDCD/coriolis-data, EDCommons, FDevIDs, EDDN) и данные игры в объёме,
допустимом для сторонних помощников. Лицензионные оговорки источников
зафиксированы в [`knowledge/GAPS.md`](knowledge/GAPS.md) (пункты ED-6,
ED-8).

Фанатский проект; не аффилирован с Frontier Developments. Elite Dangerous
— торговая марка Frontier Developments plc.

## Сообщение о проблемах

[Issues](https://github.com/SeVeRSeVeR/ed-trader-assistant/issues) — при
ошибках синхронизации/поиска очень помогает архив с кнопки «Собрать
диагностику…» (вкладка «Синхронизация»); он никуда автоматически не
отправляется.