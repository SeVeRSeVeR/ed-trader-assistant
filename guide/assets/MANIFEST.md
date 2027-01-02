# MANIFEST — игровые скриншоты для гайда (`guide/assets/`)

Дата обращения к источникам: **2026-12-27** (ночная сессия night-08a).
Источник: официальная вики **elite-dangerous.fandom.com** (MediaWiki API через `/api.php`, браузерный UA).
Скачивание: `curl` с браузерным User-Agent; большие изображения запросены с `scale-to-width-down/1280|1200`,
мелкие кропы приборов — в оригинальном размере.Wikia отдаёт файлы как WebP при исходном расширении —
локально сконвертированы в честный формат по расширению файла (JPEG для `.jpg`, PNG для `.png`, Pillow 13.0).
Каждый файл визуально проверен (содержание соответствует описанию ниже).

**Лицензия:** футер вики — «Community content is available under CC-BY-SA unless otherwise noted»
(Fandom, CC BY-SA 3.0/4.0 по умолчанию). Отдельных лицензионных пометок на страницах файлов не обнаружено.
Скриншоты — игровые материалы Frontier Developments; для гайда использовать со ссылкой на источник.

Строка «Оригинал» — имя файла на вики; «Страница» — URL страницы-источника (страница файла на вики
всегда валидна; где известна страница обнаружения — указана она).

| Файл | Что изображено | Оригинал на вики | Страница-источник | Размер, px |
|---|---|---|---|---|
| `cockpit-overview.jpg` | Общий вид кабины изнутри: лобовое стекло, станция Mawson Dock (Dromi), полный HUD (индикаторы справа: топливо, mass locked, landing gear, cargo scoop; круглый циферблат; голо-экраны) | `Sidewinder_Mk_I_Cockpit_View.jpg` | https://elite-dangerous.fandom.com/wiki/File:Sidewinder_Mk_I_Cockpit_View.jpg (обнаружен на странице https://elite-dangerous.fandom.com/wiki/Sidewinder) | 3072×1728 |
| `hud-instruments-annotated.jpg` | Аннотированная схема HUD с выносками: Comms, Compass, Target, Target Info, Heat Indicator, Scanner, Speed Indicator, Power Distribution, Signature, Fuel, Misc Indicators | `CenterHUDLayout.jpg` | https://elite-dangerous.fandom.com/wiki/File:CenterHUDLayout.jpg (обнаружена на странице https://elite-dangerous.fandom.com/wiki/HUD/Center) | 1200×556 |
| `hud-pips-energy.png` | Кроп: распределение энергии PIPs — три столбца SYS / ENG / RST / WEP | `Cockpit_Pips.png` | https://elite-dangerous.fandom.com/wiki/File:Cockpit_Pips.png | 178×215 |
| `hud-speed-gauge.png` | Кроп: указатель скорости (цифра «99» и дуга-шкала) | `Cockpit_Speed_Gauge.png` | https://elite-dangerous.fandom.com/wiki/File:Cockpit_Speed_Gauge.png | 132×184 |
| `hud-temperature-gauge.png` | Кроп: указатель температуры («47%» и шкала) | `Cockpit_Temperature_Gauge.png` | https://elite-dangerous.fandom.com/wiki/File:Cockpit_Temperature_Gauge.png | 129×200 |
| `hud-ship-status.png` | Кроп: статус корабля — голо-модель корпуса и кольцо HULL «45%» (щиты/корпус) | `Cockpit_Ship_Status.png` | https://elite-dangerous.fandom.com/wiki/File:Cockpit_Ship_Status.png | 262×252 |
| `hud-target-holo.png` | Кроп: голо-проекция захваченной цели (красный силуэт) в прицеле + кольцо HULL 100% | `Cockpit_Target_Holo.png` | https://elite-dangerous.fandom.com/wiki/File:Cockpit_Target_Holo.png | 273×252 |
| `hud-scanner.png` | Кроп: радар/сканер — концентрические круги, маркеры целей и курса | `Cockpit_Scanner.png` | https://elite-dangerous.fandom.com/wiki/File:Cockpit_Scanner.png | 378×266 |
| `supercruise.png` | Полный HUD в суперкруизе: скорость «22.5c», расход топлива «FUEL 1.1t/h», PIPs, индикаторы mass locked / landing gear / cargo scoop, цель «PRIMARY 1», панель системы Traikeou KG-Y D97 A | `Supercruise.png` | https://elite-dangerous.fandom.com/wiki/File:Supercruise.png | 1280×720 |
| `interdiction.jpg` | Интердикция в суперкруизе: сообщение «INTERDICTION TETHER ESTABLISHED», прицел/ретикл на цели «Juliette Hardy», метка «FSD INTERDICTOR», скорость «20.9c», «SLOW DOWN», полный HUD внизу | `Interdiction01.jpg` | https://elite-dangerous.fandom.com/wiki/File:Interdiction01.jpg | 1280×720 |
| `hud-hardpoints-radar.png` | Коллаж элементов HUD: выбор орудийной точки («HRO PT1 AUTO CANNON A»), радар, компас-полоса, элементы прицела | `Cockpit_HUD.png` | https://elite-dangerous.fandom.com/wiki/File:Cockpit_HUD.png | 560×315 |
| `docking.jpg` | Заход на стыковку: корабль у причального отсека станции (вид сверху/сбоку) | `Docking.jpg` | https://elite-dangerous.fandom.com/wiki/File:Docking.jpg (обнаружен на странице https://elite-dangerous.fandom.com/wiki/Docking) | 1240×850 |
| `docking-request.png` | Меню стыковки: панель contacts с пунктом «REQUEST DOCKING» (Bauman Port, Coriolis Starport) | `Elite-Dangerous-Request-Docking.png` | https://elite-dangerous.fandom.com/wiki/File:Elite-Dangerous-Request-Docking.png (обнаружен на странице https://elite-dangerous.fandom.com/wiki/Docking) | 1280×720 |
| `landing-pads.png` | Диаграмма размеров посадочных площадок станций (128×213 м / 90×150 м / 55×66 м) | `Landing_Pads.png` | https://elite-dangerous.fandom.com/wiki/File:Landing_Pads.png | 1280×628 |
| `cargo.jpg` | Грузовые контейнеры и астероиды в пространствах (визуал темы «груз»; не прибор индикатора) | `Cargo.jpg` | https://elite-dangerous.fandom.com/wiki/File:Cargo.jpg | 1280×720 |
| `flight-assist-off.jpg` | Индикатор «ASSIST OFF» на HUD при выключенном Flight Assist (красная надпись, кромка лобового стекла) | `FlightAssistOff.jpg` | https://elite-dangerous.fandom.com/wiki/Flight_Assist (страница файла FlightAssistOff.jpg) | 550×291 |
| `zero-gravity-flight.png` | Схема манёвров корабля при выключенном Flight Assist («нулевая гравитация»): три панели с номерами позиций 1–4 и стрелками траекторий | `Elite-Dangerous-ship-zero-gravity-flight.png` | https://elite-dangerous.fandom.com/wiki/Flight_Assist | 1280×720 |

Прямые URL скачивания (static.wikia.nocookie.net, revision/latest [+ scale-to-width-down]): см. отчёт
`_expert_reports/night-08a-screenshots.md`.## Заметка редакции гайда от 28.12.2026 (этап 09)

Пересборка `guide/beginner-guide.html` (редакция 28.12.2026) использует те же 15
вики-изображений из этой папки — все они остаются лицензиями **CC BY-SA** источника
elite-dangerous.fandom.com (указание источника и лицензии сохранено в подписях
(`figcaption`) каждого снимка в HTML и в таблицах выше — условие лицензии).
Новые assets в этой редакции НЕ добавлялись: скриншоты интерфейса самой программы
(авторские скриншоты проекта, лицензируются как материалы проекта — отдельная
категория от вики-картинок) не съёмались; раздел 17 гайда описывает вкладки/кнопки
текстом по актуальному `app/window.py`. При добавлении снимков программы в
будущем — помечать их в этом манифесте как «авторские скриншоты проекта», отдельно
от вики-лицензий.

## Заметка редакции гайда от 02.01.2027 (ночная сессия night-fit, этапы 7.1+7.4)

Пересборка `guide/beginner-guide.html` (редакция 02.01.2027) добавила ДВА новых
вики-изображения: `flight-assist-off.jpg` и `zero-gravity-flight.png` (§3
«Flight Assist Off/On, хоткеи и группы огня»). Скачивание — `curl` с браузерным
User-Agent: прямой хост static.wikia.nocookie.net отдал 403 (Varnish), поэтому
использован `https://elite-dangerous.fandom.com/wiki/Special:FilePath/<файл>`
(отдаёт WebP); локально сконвертированы в честный формат по расширению
(JPEG для `.jpg`, PNG для `.png`, Pillow 13.0) и визуально проверены
(содержание соответствует описанию в таблице выше). Лицензия — та же
**CC BY-SA** источника elite-dangerous.fandom.com (указание источника и
лицензии сохранено в `figcaption` обоих снимков в HTML). Остальные 15 файлов
редакции не изменены.