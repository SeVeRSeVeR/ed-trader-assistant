# MCP-серверы проекта EliteDangerous

Документация настроенных MCP-серверов. Дата настройки: 2026-12-27.
Конфигурация: `.kimi-code/mcp.json` (проектный уровень; проект в списке доверенных workspace — `wd_elitedangerous_0a448db4cd3b`).
Назначение: анализ сайтов и парсинг (сайты, JSON, работа с API).

## Состав и конфигурация

Файл `.kimi-code/mcp.json` (актуальное содержимое):

```json
{
  "mcpServers": {
    "playwright": {
      "command": "C:\\Program Files\\nodejs\\node.exe",
      "args": [
        "C:\\Users\\sever\\AppData\\Roaming\\npm\\node_modules\\@playwright\\mcp\\cli.js",
        "--browser", "chromium", "--headless"
      ],
      "deferred": false
    },
    "context7": {
      "command": "C:\\Program Files\\nodejs\\npx.cmd",
      "args": ["-y", "@upstash/context7-mcp"],
      "deferred": false
    },
    "serena": {
      "command": "C:\\Users\\sever\\.local\\bin\\serena.exe",
      "args": [
        "start-mcp-server",
        "--project", "C:\\Users\\sever\\PyCharm\\EliteDangerous",
        "--agent-interface", "tools"
      ],
      "deferred": false
    }
  }
}
```

Все серверы — stdio, объявлены с `"deferred": false`: инструменты сразу попадают в основной список (модель сабагентов `basalt/qwen4` не поддерживает динамическую загрузку инструментов через `select_tools`).

## 1. playwright — `@playwright/mcp`

Запуск: глобально установленный модуль `C:\Users\sever\AppData\Roaming\npm\node_modules\@playwright\mcp\cli.js` через `C:\Program Files\nodejs\node.exe`; chromium, headless (подходит для сабагентов и автономных сессий).

Назначение: анализ сайтов — навигация, рендеринг JS-страниц, скриншоты, перехват сетевых запросов (для изучения JSON/API-эндпоинтов), выполнение JS.

Инструменты (префикс `mcp__playwright__`):

| Инструмент | Назначение |
|---|---|
| `browser_navigate`, `browser_navigate_back`, `browser_tabs` | Навигация, история, вкладки |
| `browser_snapshot`, `browser_find` | Доступное дерево страницы / поиск элементов |
| `browser_click`, `browser_hover`, `browser_type`, `browser_fill_form`, `browser_press_key`, `browser_drag`, `browser_drop`, `browser_file_upload`, `browser_select_option` | Взаимодействие с элементами |
| `browser_evaluate`, `browser_run_code_unsafe` | Выполнение JavaScript на странице (парсинг DOM/данных) |
| `browser_network_requests`, `browser_network_request`, `browser_console_messages` | Сетевые запросы/ответы и консоль — основной способ найти JSON/API-эндпоинты |
| `browser_take_screenshot`, `browser_resize`, `browser_emulate_media` | Скриншоты, размеры вьюпорта, эмуляция носителя |
| `browser_wait_for`, `browser_handle_dialog`, `browser_close` | Ожидания, диалоги, закрытие |

Сценарии проекта: исследование структуры сайта (например, фронтов/маркетов Elite Dangerous), поиск скрытых JSON-эндпоинтов через сетевые запросы, проверка рендера HTML-отчётов.

## 2. context7 — `@upstash/context7-mcp`

Запуск: `npx.cmd -y @upstash/context7-mcp`.

Назначение: актуальная документация библиотек и фреймворков при написании парсеров и работы с API.

Инструменты (префикс `mcp__context7__`):

| Инструмент | Назначение |
|---|---|
| `resolve-library-id` | Поиск ID библиотеки по названию (requests, beautifulsoup4, lxml, httpx и т.п.) |
| `query-docs` | Документация/примеры по ID библиотеки и теме запроса |

Порядок работы: сначала `resolve-library-id`, затем `query-docs` с полученным ID.

## 3. serena — семантическая работа с кодом

Запуск: `C:\Users\sever\.local\bin\serena.exe start-mcp-server --project C:\Users\sever\PyCharm\EliteDangerous --agent-interface tools`.

Назначение: навигация и редактирование кодовой базой проекта (парсеры, скрипты) на уровне символов, а не строк.

Инструменты (префикс `mcp__serena__`):

| Группа | Инструменты |
|---|---|
| Навигация | `find_symbol`, `find_declaration`, `find_implementations`, `find_referencing_symbols`, `get_symbols_overview`, `find_file`, `list_dir`, `read_file` |
| Редактирование | `create_text_file`, `replace_content`, `replace_in_files`, `replace_symbol_body`, `insert_after_symbol`, `insert_before_symbol`, `rename_symbol`, `safe_delete_symbol` |
| Поиск | `search_for_pattern` |
| Диагностика/конфиг | `get_diagnostics_for_file`, `get_current_config`, `activate_project`, `onboarding`, `initial_instructions` |
| Память проекта | `write_memory`, `read_memory`, `list_memories`, `delete_memory`, `edit_memory` |
| Прочее | `execute_shell_command` |

## Доступ сабагентам

- Сабагенты работают в том же проекте и наследуют его MCP-серверы (набор инструментов `coder` включает `mcp__*`).
- Разрешающие правила в глобальном `~/.kimi-code/config.toml`: `mcp__playwright__*`, `mcp__context7__*`, `mcp__serena__*` (decision = allow).
- При постановке задачи сабагенту указывать в промпте нужные MCP-инструменты (например: «анализ сайта веди через `mcp__playwright__browser_network_requests`»).
- Встроенные `FetchURL`/`WebSearch` покрывают простые GET-запросы (страницы, JSON, API) и доступны и главному агенту, и сабагентам; MCP добавляет рендеринг/скриншоты/сеть и документацию библиотек.

## Обслуживание

- Статус подключений: `/mcp` в TUI; интерактивное добавление/правка серверов: `/mcp-config`.
- Изменения `.kimi-code/mcp.json` подхватываются на лету файловым вотчером (`[watch]` включён по умолчанию).
- Добавление нового сервера: запись в `mcpServers` + при необходимости разрешающее правило в `config.toml`; обновить этот документ и журнал решений в `AGENTS.md`.
- Проверка после настройки: инструменты должны появиться в списке сессии (префиксы `mcp__playwright__`, `mcp__context7__`, `mcp__serena__`).
## Внешние CLI-инструменты OneDrive (не MCP, но для той же задачи)

### rclone (установлен 29.12.2026, winget, v1.76.1)

- Путь: `C:\Users\sever\AppData\Local\Microsoft\WinGet\Packages\Rclone.Rclone_Microsoft.Winget.Source_8wekyb3d8bbwe\rclone-v1.76.1-windows-amd64\rclone.exe`
  (в новых шеллах доступен как `rclone` после перезапуска оболочки).
- Remote `onedrive` (личная учётка Сергея Ларина, drive_id `347e4913371b03eb`):
  конфиг `C:\Users\sever\AppData\Roaming\rclone\rclone.conf`
  (`type = onedrive`, `drive_type = personal`, токен; СЕКРЕТ — в репозиторий не
  копировать, в git не добавлять). Токен обновляется rclone сам (refresh_token).
  Повторная авторизация: `rclone authorize "onedrive"` → открыть выданный
  localhost-URL в браузере (согласие дано 29.12.2026) → токен вставить в
  `rclone config create onedrive onedrive drive_type personal token=<json>`
  (команда сама подтягивает `drive_id`; вручную прописывать не нужно;
  `type = drive` — это Google Drive, не OneDrive!).
- Команды: `rclone lsd/copyto/copymove/deletefile onedrive:...` — загрузка
  установщика на OneDrive заменяет ручное копирование в папку OneDrive.
- Ссылки sharing: `rclone link "onedrive:<путь>"` возвращает 1drv.ms-ссылку
  (существующий шаринг-элемент переиспользуется). ВНИМАНИЕ: для НОВЫХ файлов
  rclone создаёт ссылку с правами по умолчанию (в тесте 29.12.2026 — тип
  `/t/`, «может изменять»; флаг `--onedrive-link-type` работает только для
  OneDrive for Business). Для публичной распространения установщика права
  «только просмотр» выставляются через веб-интерфейс (см. ниже) или вручную
  в OneDrive → «Управление доступом».

### Создание публичной ссылки «только просмотр» через веб (запасной путь, отработан 29.12.2026)

1. Файл должен быть в папке OneDrive (локально) и синхронизирован (зелёная
   галочка).
2. OneDrive web (onedrive.live.com) в браузере пользователя: при редиректе на
   маркетинг-страницу помогает повторный вход через
   `https://onedrive.live.com/about/auth?signin=1` («Something went wrong» —
   временный, повтор через 1–2 минуты).
3. Папка → файл → «Поделиться» → в панели «Параметры ссылки»: «Все» +
   «Другие параметры» → «Может просматривать» → «Применить» → «Копировать
   ссылку» (ссылка в буфере обмена; проверка анонимно: `curl -L` с browser UA
   → HTTP 200).
4. Автоматизация этого пути: Kimi WebBridge (реальный браузер с логин-сессией)
   для навигации и чтения + KimiCU (Computer Use) для координатных кликов в
   кросс-доменном iframe панели sharing — полный сценарий отработан 29.12.2026.
