"""Шаблоны оснащения (фитов) под механики фарма/боя и раскладка по слотам корабля.

Чистый модуль без Qt и без сети. Данные модулей и слотов корабля — из каталога
DataLayer.get_equipment_catalog() (таблицы modules и ships в knowledge/ed.db).

Правила механики слотов Elite (проверены по вики и нашим таблицам 2026-12-27):
- модуль класса (размера) K помещается в опциональный/оружейный слот размера S, если K <= S
  (меньший модуль в больший слот ставится; больше в меньший — нет);
- у контроллеров лимпетов Collector (grp='cc') есть только классы 1, 3, 5, 7;
  у Prospector ('pc') тоже 1, 3, 5, 7, но множитель выхода зависит только от РЕЙТИНГА
  буквы (A = ×3.5, B = ×3.0, C = ×2.5, D = ×2.0, E = ×1.5 — вики Prospector, 2026-12-27),
  а не от класса-размера; поэтому размер-1 контроллер разведки (1A) предпочтителен
  и не съедает большой слот;
- Seismic Charge Launcher ('scl') существует только класса 2 — нужен слот Hardpoint
  размера >= 2;
- Cargo Rack ('cr') есть всех размеров 1..8 рейтинга E, грузоподъёмность cargo_t
  берётся из extra_json.cargo БД (2, 4, 8, 16, 32, 64... т — по факту БД);
- utility-модули в таблице modules имеют class == 0 и отдельные grp ('sb','kw','pwa' и др.).

Шаблоны — БАЗОВЫЕ РЕКОМЕНДАЦИИ, а не «единственная мета» и не учёт инженерии
и энергопотребления в бою. Restricted-слоты кораблей (military, ship-specific
mining-хардпоинты Type-11, limpets/fighter- отсеки) учитываются через
slot_meta корабля в каталоге (FIX-1/FIX-2 вердикта аудита 2026-12-28): в
restricted-слот ставится только группа модуля из eligible-набора слота.
"""
from __future__ import annotations

from collections import Counter

from app import fit_damage_base

PRESETS: dict = {
    "laser_mining": {
        "title": "Лазерная добыча (руда, LTD в ледяных кольцах)",
        "fill_cargo_default": True,
        "basis": ("Основано на цикле лазерной добычи (вики Miner/Refinery/Prospector, проверено "
                  "27.12.2026): Mining Laser отбивает фрагменты -> Refinery превращает проценты "
                  "во фракциях в 1 т товара в трюме; Prospector рейтинга A увеличивает выход "
                  "фрагментов в 3.5 раза; Collector собирает фрагменты; DSS нужен для поиска и "
                  "отображения хотспотов минералов кольца."),
        "items": [
            {"key": "pc1", "label": "Геологоразведчик (1A — выход фрагментов ×3.5)", "kind": "internal",
             "grp": "pc", "min_mod_cls": 1, "max_mod_cls": 1, "pref_mod_cls": 1,
             "pref_slot_size": 1, "rating_pref": "A", "default_on": True,
             "why": "Рейтинг A даёт множитель фрагментов 3.5x (вики Prospector); модуль размера 1 занимает маленький слот."},
            {"key": "cc1", "label": "Сборщик (Collector Limpet Controller)", "kind": "internal",
             "grp": "cc", "min_mod_cls": 3, "max_mod_cls": 5, "pref_mod_cls": 5,
             "pref_slot_size": 3, "rating_pref": "A", "default_on": True,
             "why": "Без сборщика осколки собираются вручную ковшом (~15 м/с). Класс 3 ставится в слот 3+, класс 5 в 5+. Класс 1 исключён намеренно: контроллер размера 1 держит максимум 1 активный лимпет — для потока осколков этого недостаточно."},
            {"key": "rf1", "label": "Очиститель (Refinery, много бункеров)", "kind": "internal",
             "grp": "rf", "min_mod_cls": 1, "max_mod_cls": 3, "pref_mod_cls": 3,
             "pref_slot_size": 2, "rating_pref": "C", "default_on": True,
             "why": "Превращает фрагменты в продаваемые тонны. Бункеры: 2C — 4, 3A — 8, 4A — 10. Шаблон берёт 2C под слот размера 2: 4 бункеров достаточно для базовой добычи; класс 4 (4A — 10 бункеров) отсечён намеренно — он занял бы внутренний слот размера 4, который в майнинг-шаблоне отдан под трюм и щит."},
            {"key": "ss1", "label": "Детальный сканер поверхности (DSS — хотспоты)", "kind": "internal",
             "grp": "ss", "min_mod_cls": 1, "max_mod_cls": 1, "pref_mod_cls": 1,
             "pref_slot_size": 1, "rating_pref": "I", "default_on": True,
             "why": "Зонды DSS в кольцо показывают минеральные хотспоты и открывают их локации в навигации. Без DSS можно бурить, но искать зоны сложнее."},
            {"key": "sg1", "label": "Генератор щита (защита от камней/пиратов)", "kind": "internal",
             "grp": "sg", "min_mod_cls": 2, "max_mod_cls": 3, "pref_mod_cls": 2,
             "pref_slot_size": 2, "rating_pref": "E", "default_on": True,
             "why": "Базовая защита при маневрировании между астероидами; рейтинг/класс можно поднять в игре."},
            {"key": "ml1", "label": "Шахтёрский лазер №1 (Mining Laser, Fixed)", "kind": "hardpoint",
             "grp": "ml", "min_mod_cls": 1, "max_mod_cls": 2, "pref_mod_cls": 2,
             "pref_slot_size": 2, "rating_pref": "D", "pref_mount": "F", "default_on": True,
             "why": "Основной инструмент лазерной добычи (предпочтён Fixed перед турелью — дешевле и меньше тепла)."},
            {"key": "ml2", "label": "Шахтёрский лазер №2 (ускорение отбивки)", "kind": "hardpoint",
             "grp": "ml", "min_mod_cls": 1, "max_mod_cls": 2, "pref_mod_cls": 2,
             "pref_slot_size": None, "rating_pref": "D", "default_on": True,
             "why": "Второй лазер ускоряет выбивание осколков; если у корабля один hardpoint — снимите галочку или оставьте как «не влезает»."},
        ],
    },
    "core_mining": {
        "title": "Добыча из ядер (Core: Void Opals, Benitoite, Monazite)",
        "fill_cargo_default": True,
        "basis": ("Ядерные минералы (Void Opals, Benitoite, Monazite и др. — таблица Miner на вики, "
                  "2026-12-27) НЕ добываются одним лазером: нужен Seismic Charge Launcher (только "
                  "класс 2) для взрыва трещин ядра, Abrasion Blaster / Mining Laser для поверхностных "
                  "залежей, Refinery, лимпеты и трюм. Pulse Wave Analyser помогает находить астероиды с ядром."),
        "items": [
            {"key": "scl1", "label": "Пусковая сейсмических зарядов (только класс 2)", "kind": "hardpoint",
             "grp": "scl", "min_mod_cls": 2, "max_mod_cls": 2, "pref_mod_cls": 2,
             "pref_slot_size": 2, "rating_pref": "B", "default_on": True,
             "why": "Без разрыва ядра ядерные кристаллы не получить. Требует Hardpoint размера >=2 (у Hauler его нет!)."},
            {"key": "abl1", "label": "Абразивный бластер (поверхностные залежи)", "kind": "hardpoint",
             "grp": "abl", "min_mod_cls": 1, "max_mod_cls": 1, "pref_mod_cls": 1,
             "pref_slot_size": 1, "rating_pref": "D", "default_on": True,
             "why": "Сбивает внешние отложения на астероиде (класс 1)."},
            {"key": "ml1", "label": "Шахтёрский лазер (доп. обработка)", "kind": "hardpoint",
             "grp": "ml", "min_mod_cls": 1, "max_mod_cls": 1, "pref_mod_cls": 1,
             "pref_slot_size": None, "rating_pref": "D", "default_on": True,
             "why": "Дополнительный инструмент для фрагментов."},
            {"key": "pwa1", "label": "Pulse Wave Analyser (поиск ядерных астероидов, Utility)", "kind": "utility",
             "grp": "pwa", "min_mod_cls": 0, "max_mod_cls": 0, "pref_mod_cls": 0,
             "pref_slot_size": None, "rating_pref": "E", "default_on": True,
             "why": "Импульс подсвечивает перспективные астероиды (в т.ч. с ядром); занимает слот Utility."},
            {"key": "pc1", "label": "Геологоразведчик (Prospector 1A)", "kind": "internal",
             "grp": "pc", "min_mod_cls": 1, "max_mod_cls": 1, "pref_mod_cls": 1,
             "pref_slot_size": 1, "rating_pref": "A", "default_on": True,
             "why": "Показывает наличие и состав, множитель фрагментов ×3.5 при рейтинге A."},
            {"key": "cc1", "label": "Сборщик (Collector LC)", "kind": "internal",
             "grp": "cc", "min_mod_cls": 3, "max_mod_cls": 5, "pref_mod_cls": 5,
             "pref_slot_size": 3, "rating_pref": "A", "default_on": True,
             "why": "После взрыва ядра осколков много — автоматический сбор критичен. Класс 1 исключён: у контроллера размера 1 максимум 1 активный лимпет."},
            {"key": "rf1", "label": "Очиститель (Refinery)", "kind": "internal",
             "grp": "rf", "min_mod_cls": 1, "max_mod_cls": 3, "pref_mod_cls": 3,
             "pref_slot_size": 2, "rating_pref": "C", "default_on": True,
             "why": "Перерабатывает ядерные осколки в товарные тонны. Бункеры: 2C — 4 (слот размера 2), 3A — 8; класс 4 (4A — 10 бункеров) отсечён — большой внутренний слот выгоднее отдать под трюм."},
            {"key": "sg1", "label": "Генератор щита", "kind": "internal",
             "grp": "sg", "min_mod_cls": 2, "max_mod_cls": 3, "pref_mod_cls": 2,
             "pref_slot_size": 2, "rating_pref": "E", "default_on": True,
             "why": "Близко к обломкам взрыва — щит обязателен на практике."},
        ],
    },
    "trade": {
        "title": "Торговля (максимум грузового трюма)",
        "fill_cargo_default": True,
        "basis": ("Для линейной торговли прибыль рейса пропорциональна числу тонн трюма: все "
                  "свободные опциональные слоты занимаются Cargo Rack нужного размера (в каталоге: "
                  "размер 1 = 2 т, 2 = 4 т, 3 = 8 т и т.д.). Остаётся малый щит и по желанию "
                  "топливный ковш для дальних маршрутов."),
        "items": [
            {"key": "sg1", "label": "Генератор щита (компактный, в маленький слот)", "kind": "internal",
             "grp": "sg", "min_mod_cls": 2, "max_mod_cls": 2, "pref_mod_cls": 2,
             "pref_slot_size": 2, "rating_pref": "E", "default_on": True,
             "why": "Защита трюма от пиратов в системах с низкой безопасностью; размер 2 оставляет большие слоты под трюмы."},
            {"key": "fs1", "label": "Топливный ковш (Fuel Scoop — по галочке, для дальних рейсов)", "kind": "internal",
             "grp": "fs", "min_mod_cls": 2, "max_mod_cls": 4, "pref_mod_cls": 2,
             "pref_slot_size": 2, "rating_pref": "A", "default_on": False,
             "why": "Необязателен, но экономит время на дозаправках при перелётах между торговыми системами; занимает слот вместо 1 Cargo Rack."},
        ],
    },
    "combat_pve": {
        "title": "Бой PvE (охота за головами / отбитие пиратов — не AX)",
        "fill_cargo_default": False,
        "fill_hardpoints": True,
        "basis": ("Базовый PvE-шаблон по локальному каталогу модулей: связка оружия Multi-Cannon + "
                  "Beam Laser (разные типы урона щитам/корпусу), щит и пакет усиления корпуса "
                  "в опциональных слотах, Kill Warrant Scanner (сбор взяток за головы) и "
                  "усилитель щита в слотах Utility; свободные хардпоинты добиваются оружием "
                  "тех же групп со смешением ролей (кинетика+термика). Опции выживания "
                  "(Chaff, Heat Sink, Shield Cell Bank) по умолчанию ВЫКЛЮЧЕНЫ — включите "
                  "галочками при необходимости. Это учебно-базовый шаблон, а не мета-сборка: "
                  "без учёта инженерии, энергораспределения в бою и дистрибьютора класса A."),
        "items": [
            {"key": "sg1", "label": "Генератор щита (основная защита)", "kind": "internal",
             "grp": "sg", "min_mod_cls": 2, "max_mod_cls": 4, "pref_mod_cls": 4,
             "pref_slot_size": 4, "rating_pref": "C", "default_on": True,
             "why": "Сильный щит в слот размера 4 (или меньшем доступном при тесном корпусе)."},
            {"key": "hr1", "label": "Пакет усиления корпуса (Hull Reinforcement)", "kind": "internal",
             "grp": "hr", "min_mod_cls": 1, "max_mod_cls": 2, "pref_mod_cls": 2,
             "pref_slot_size": 2, "rating_pref": "E", "default_on": True,
             "why": "Добавляет живучести корпусу, когда щит падает."},
            {"key": "mc1", "label": "Multi-Cannon №1 (урон по корпусу, Fixed)", "kind": "hardpoint",
             "grp": "mc", "min_mod_cls": 1, "max_mod_cls": 2, "pref_mod_cls": 2,
             "pref_slot_size": None, "rating_pref": "C", "pref_mount": "F", "default_on": True,
             "why": "Кинетический урон эффективнее добивает корпус."},
            {"key": "mc2", "label": "Multi-Cannon №2", "kind": "hardpoint",
             "grp": "mc", "min_mod_cls": 1, "max_mod_cls": 2, "pref_mod_cls": 1,
             "pref_slot_size": None, "rating_pref": "C", "default_on": True,
             "why": "Второй кинетический ствол (если не хватает слотов — снимите галочку)."},
            {"key": "bl1", "label": "Beam Laser (сбивание щитов цели, Fixed)", "kind": "hardpoint",
             "grp": "bl", "min_mod_cls": 1, "max_mod_cls": 2, "pref_mod_cls": 1,
             "pref_slot_size": None, "rating_pref": "C", "pref_mount": "F", "default_on": True,
             "why": "Лучевой лазер снимает щиты цели перед кинетическим добиванием."},
            {"key": "kw1", "label": "Сканер взяток (Kill Warrant Scanner, Utility)", "kind": "utility",
             "grp": "kw", "min_mod_cls": 0, "max_mod_cls": 0, "pref_mod_cls": 0,
             "pref_slot_size": None, "rating_pref": "E", "default_on": True,
             "why": "Дополнительные сканы взяток у целей — выплаты за банды/головы выше."},
            {"key": "sb1", "label": "Усилитель щита (Shield Booster, Utility)", "kind": "utility",
             "grp": "sb", "min_mod_cls": 0, "max_mod_cls": 0, "pref_mod_cls": 0,
             "pref_slot_size": None, "rating_pref": "E", "default_on": True,
             "why": "Усиливает максимальный щит; занимает слот Utility."},
            {"key": "ch1", "label": "Глушилка (Chaff Launcher — опция)", "kind": "utility",
             "grp": "ch", "min_mod_cls": 0, "max_mod_cls": 0, "pref_mod_cls": 0,
             "pref_slot_size": None, "rating_pref": "I", "default_on": False,
             "why": ("Опция выживания: глушилка срывает наводки ракет; занимает "
                     "слот Utility (конкурирует с KWS/усилителем щита). В локальном каталоге категория строки — "
                     "артефакт coriolis, поэтому тип задан явно: utility.")},
            {"key": "hs1", "label": "Гранатница (Heat Sink Launcher — опция)", "kind": "utility",
             "grp": "hs", "min_mod_cls": 0, "max_mod_cls": 0, "pref_mod_cls": 0,
             "pref_slot_size": None, "rating_pref": "I", "default_on": False,
             "why": ("Опция выживания: активный сброс тепла при перегреве оружия; "
                     "занимает слот Utility, боезапас ограничен (данные каталога). "
                     "Тип задан явно: utility.")},
            {"key": "scb1", "label": "Блок щитовых ячеек (Shield Cell Bank — опция)", "kind": "internal",
             "grp": "scb", "min_mod_cls": 1, "max_mod_cls": 2, "pref_mod_cls": 1,
             "pref_slot_size": 1, "rating_pref": "E", "default_on": False,
             "why": ("Опция выживания: активные циклы восстановления щита "
                     "(данные каталога); требует свободного внутреннего "
                     "слота и пополнения ячеек.")},
        ],
    },
    "exploration": {
        "title": "Исследование и экспедиции (планеты, DSS, дальность)",
        "fill_cargo_default": False,
        "basis": ("Базовый шаблон исследователя из локального каталога модулей: Fuel Scoop для самостоятельной "
                  "дозаправки у звёзд без рейдеров/заправочных станций, DSS для картографирования "
                  "поверхности планет и колец, AFMU для полевого ремонта модулей в экспедиции "
                  "и малый щит/трюм под мелкие расходники."),
        "items": [
            {"key": "fs1", "label": "Топливный ковш (Fuel Scoop — заправка у звёзд)", "kind": "internal",
             "grp": "fs", "min_mod_cls": 2, "max_mod_cls": 3, "pref_mod_cls": 3,
             "pref_slot_size": 3, "rating_pref": "A", "default_on": True,
             "why": "Позволяет заправляться от звёзд типов O, B, A, F, G, K, M — ключ к автономности вне обитаемого космоса."},
            {"key": "ss1", "label": "Детальный сканер поверхности (DSS)", "kind": "internal",
             "grp": "ss", "min_mod_cls": 1, "max_mod_cls": 1, "pref_mod_cls": 1,
             "pref_slot_size": 1, "rating_pref": "I", "default_on": True,
             "why": "Зонды для детального сканирования и картографирования планет/колец (дополнительные выплаты Universal Cartographics)."},
            {"key": "am1", "label": "Ремкомплект модулей (Auto Field-Maintenance Unit)", "kind": "internal",
             "grp": "am", "min_mod_cls": 1, "max_mod_cls": 2, "pref_mod_cls": 1,
             "pref_slot_size": 1, "rating_pref": "E", "default_on": True,
             "why": "В долгой экспедиции автоматически чинит изношенные модули за счёт собранных ресурсов (Iron, Nickel и др.). Альтернатива — ремонтные лимпеты (группа 'rpl'), но они требуют самому контроллеру-экипировке и расходников; AFMU автономен, поэтому взят в базовый шаблон."},
            {"key": "sg1", "label": "Генератор щита (безопасный пролёт у звёзд/посадка)", "kind": "internal",
             "grp": "sg", "min_mod_cls": 2, "max_mod_cls": 2, "pref_mod_cls": 2,
             "pref_slot_size": 2, "rating_pref": "E", "default_on": True,
             "why": "Компактная защита от столкновений и жара/столкновений при посадках."},
            {"key": "cr1", "label": "Небольшой грузовой трюм (под лимпеты/запасы)", "kind": "internal",
             "grp": "cr", "min_mod_cls": 1, "max_mod_cls": 2, "pref_mod_cls": 1,
             "pref_slot_size": 1, "rating_pref": "E", "default_on": True, "filler": True,
             "why": "Нужен для транспортировки расходных лимпетов и собранных материалов."},
        ],
    },
}

# Шкала рейтингов (FIX-11/D15 вердикта): игровая лестница I/A–E, буквы монтажа
# coriolis F/G, «H» — Guardian-рейтинг (напр. Guardian FSD Booster, реально есть
# в ed.db), «Z» — явный last-resort плейсхолдеров; неизвестный рейтинг получает
# тот же резервный ранг 9 (last-resort).
# W1-J4 (DOD §4.4 п.1): у ОРУЖИЯ буквы 'F'/'G' в rating — вариант монтажа/корпуса
# (Fixed/Gimbal/Turret), а НЕ «хуже E»: в _pick_module они трактуются нейтрально
# (ранг E). Шкала для внутренних модулей A–E не изменена. Факты ed.db (mode=ro,
# 2027-01-02): Multi-Cannon кл.2 — Fixed 'E'/38000, Gimbal 'F'/57000, Turret
# 'F'/1292800; Beam Laser кл.1 — Fixed/Gimbal 'E', Turret 'F'.
_RATING_ORDER = {"I": 0, "A": 1, "B": 2, "C": 3, "D": 4, "E": 5,
                 "F": 6, "G": 7, "H": 8, "Z": 9}

# W1-J4: монтаж кандидата. Колонка modules.mount заполнена только у части
# hardpoint-записей (191 из 1019 строк ed.db: F/G/T); у остальных оружейных
# строк mount пуст — fallback по токенам символа (_Fixed_/_Gimbal_/_Turret_).
_MOUNT_SYMBOL_TOKENS = {"Fixed": "F", "Gimbal": "G", "Turret": "T"}


def _module_mount(m) -> str | None:
    """Монтаж записи каталога: поле mount (приоритет), иначе токен символа, иначе None."""
    mount = str((m or {}).get("mount") or "").strip().upper()
    if mount in ("F", "G", "T"):
        return mount
    for token in str((m or {}).get("symbol") or "").split("_"):
        if token in _MOUNT_SYMBOL_TOKENS:
            return _MOUNT_SYMBOL_TOKENS[token]
    return None


def _is_placeholder(m) -> bool:
    """Плейсхолдер исходного каталога — НЕ покупаемый модуль игры, в подбор не входит.

    Факты ed.db (mode=ro, 2027-01-02): symbol '..._Missing_...' (Hpt_Missing_Utility
    имеет rating 'I', а не 'Z'!), name 'Unrecognised%', rating 'Z'
    (Hpt_Missing_Hardpoint и Int_Missing_*), служебная группа 'mh'."""
    sym = str((m or {}).get("symbol") or "").lower()
    name = str((m or {}).get("name") or "").strip().lower()
    rating = str((m or {}).get("rating") or "").strip().upper()
    return ("_missing_" in sym or name.startswith("unrecognised")
            or rating == "Z" or str((m or {}).get("grp") or "") == "mh")


def preset_choices_meta() -> list[tuple[str, str]]:
    return [(k, v["title"]) for k, v in PRESETS.items()]


def _main_name_by_grp(catalog_modules: list) -> dict:
    counts = {}
    for m in catalog_modules:
        g = m.get("grp")
        if not g or not m.get("name"):
            continue
        counts.setdefault(g, Counter())[m["name"]] += 1
    return {g: cnt.most_common(1)[0][0] for g, cnt in counts.items()}


def _pick_slot(free_slots: list, pref_slot_size, min_sz: int):
    cands = [s for s in free_slots if s["size"] >= min_sz]
    if not cands:
        return None
    if pref_slot_size == "largest":
        return max(cands, key=lambda s: s["size"])
    if isinstance(pref_slot_size, int):
        exact = [s for s in cands if s["size"] == pref_slot_size]
        if exact:
            return exact[0]
        above = sorted([s for s in cands if s["size"] > pref_slot_size], key=lambda s: s["size"])
        if above:
            return above[0]
        below = sorted([s for s in cands if s["size"] < pref_slot_size], key=lambda s: -s["size"])
        return below[0] if below else None
    return min(cands, key=lambda s: s["size"])


def _pick_module(cands: list, spec: dict, slot_size: int,
                 preferred_mount: str | None = None,
                 avoid_damage_types: set | None = None):
    """Выбор модуля позиции из кандидатов.

    preferred_mount ('F'/'G'/'T', W1-J4) — явное предпочтение монтажа из публичного
    параметра build_fit; при наличии варианта в наборе он выбирается ВСЕГДА
    (элемент ранжирования первый), иначе честный fallback на доступный монтаж.
    avoid_damage_types — типы урона, уже выбранные другим оружием фита
    (prefer_damage_diversity): кандидат с каналом НОВОГО типа предпочтён
    при близкой рейтинговой/ценовой эффективности.
    Blanket-штраф «mount == 'T' в конец списка» УБРАН (W1-J4, DOD п.1): турель
    больше не штрафуется дважды — ни за монтаж, ни за букву 'F'/'G' в rating
    (у оружия это вариант монтажа, а не шкала качества «хуже E»)."""
    is_utility = spec["kind"] == "utility"
    min_c = 0 if is_utility else int(spec.get("min_mod_cls") or 1)
    max_c = 0 if is_utility else int(spec.get("max_mod_cls") or slot_size)
    cap = min(int(slot_size), max_c)
    cands = [m for m in cands if not _is_placeholder(m)]
    avail_cls = sorted({int(m["cls"]) for m in cands if min_c <= int(m["cls"]) <= cap})
    if not avail_cls:
        return None
    pref_c = spec.get("pref_mod_cls")
    if spec.get("filler"):
        target_cls = max(avail_cls)
    elif pref_c is not None:
        le = [c for c in avail_cls if c <= int(pref_c)]
        target_cls = max(le) if le else avail_cls[0]
    else:
        target_cls = max(avail_cls)
    rows = [m for m in cands if int(m["cls"]) == target_cls]
    rating_pref = spec.get("rating_pref")
    pref_mount = str(spec.get("pref_mount") or "")

    def _r_rank(letter: str, is_weapon: bool) -> int:
        # W1-J4: у оружия 'F'/'G' в rating — вариант монтажа, нейтральный ранг E;
        # у модулей без монтажа (внутренние/утилитарные) шкала прежняя (F/G — ниже E).
        if is_weapon and letter in ("F", "G"):
            return _RATING_ORDER.get("E", 5)
        return _RATING_ORDER.get(letter, 9)

    def _diversity_rank(m) -> int:
        if avoid_damage_types is None:
            return 0
        dd = (m.get("extra") or {}).get("damagedist") or {}
        keys = {str(k) for k, v in dd.items() if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0}
        return 0 if (keys - set(avoid_damage_types)) else 1

    def _rank(m):
        r = str(m.get("rating") or "")
        mnt = _module_mount(m)
        is_weap = mnt in ("F", "G", "T")
        rd_rating = (abs(_r_rank(r, is_weap) - _r_rank(rating_pref or r, is_weap))
                     if rating_pref else 0)
        if preferred_mount:
            # Явное предпочтение монтажа (параметр build_fit) — главный критерий.
            return (0 if mnt == preferred_mount else 1,
                    0 if rating_pref and r == rating_pref else 1,
                    rd_rating, _diversity_rank(m), int(m.get("cost") or 0))
        # FIX-17 (D23): позиция обещает конкретный монтаж (pref_mount, напр. «Fixed») —
        # несовпадение mount штрафуется ДО цены (иначе Gimbal мог побеждать по цене/порядку).
        return (0 if rating_pref and r == rating_pref else 1,
                rd_rating,
                0 if (not pref_mount or mnt == pref_mount) else 1,
                _diversity_rank(m), int(m.get("cost") or 0))

    rows.sort(key=_rank)
    return rows[0]


# Порядок подтверждён реальным событием Loadout Hauler игрока (2026-12-27):
# ships.core_slots_json содержит 7 значений [pp, thrusters, fsd, ls, pd, sensors,
# fueltank] (у Hauler [2,2,2,1,1,1,2] совпало с размерами Item из Loadout 1 в 1).
# CORE_SLOT_ORDER намеренно содержит только 6 групп, участвующих в расчёте
# мощности/массы: топливный бак (7-я запись) НЕ включён — в ed.db у Fuel Tank
# power=None (0 MW), а масса в источнике отсутствует (coriolis internal_fuel_tank:
# поля mass нет; сверка F2-r1 §2.8 вердикта), поэтому его исключение численно
# безвредно для энергобаланса и mass_core (FIX-16/D21).
CORE_SLOT_ORDER = (
    ("pp", "Power Plant"),
    ("t", "Thrusters"),
    ("fsd", "Frame Shift Drive"),
    ("ls", "Life Support"),
    ("pd", "Power Distributor"),
    ("s", "Sensors"),
)
_CORE_RATING_ORDER = ("E", "D", "C", "B", "A")


def _find_core_by_class(core_modules: list, grp: str, std_name: str, size: int, rating: str):
    rows = [m for m in core_modules
            if m.get("grp") == grp and m.get("name") == std_name and int(m.get("cls") or 0) == int(size)]
    if not rows:
        return None
    exact = [m for m in rows if str(m.get("rating")) == rating]
    if exact:
        return sorted(exact, key=lambda m: m.get("cost") or 0)[0]
    order = {r: i for i, r in enumerate(_CORE_RATING_ORDER)}
    want_i = order.get(rating, 2)
    rows.sort(key=lambda m: (abs(order.get(str(m.get("rating")), 2) - want_i), m.get("cost") or 0))
    return rows[0]


def compute_power_stats(ship: dict, positions: list, core_modules: list,
                        core_by_symbol: dict, *, pp_rating: str = "A",
                        installed_items: list | None = None,
                        comparison_active: bool = False,
                        bulkhead_mass_t: float = 0.0) -> dict:
    """Расчёт энергобаланса и массы по данным каталога ed.db (без эмпирических констант).

    Что берётся фактически из таблицы modules (проверено 2026-12-27):
    - энергоблок grp='pp' стандартного названия 'Power Plant': extra_json.pgen (MW).
      Модели 'Guardian Hybrid Power Plant' (с тем же class/rating, но другим pgen)
      НЕ подменяют стандартный PP — отсекаются по имени 'Power Plant';
    - потребление модулей фита — колонка modules.power (MW, None = 0 MW для пассивных
      вроде Cargo Rack);
    - потребление базовых систем — колонка power для core-слотов двигателей (t),
      ФСД (fsd), жизнеобеспечения (ls), распределителя (pd) и сенсоров (s).
      Если фит построен на текущий корабль игрока и Loadout доступен — берутся
      ТОЧНЫЕ установленные экземпляры этих систем из Loadout (по символу Item).
      Иначе — стандартные модули заводского рейтинга E той же размерности;
    - выработка PP считается по ВЫБРАННОМУ в интерфейсе рейтингу pp_rating для
      класса из core_slots[0] (даже если на корабле сейчас стоит другой — чтобы
      можно было проверить апгрейд генератора).

    bulkhead_mass_t — сырая масса установленной брони корпуса (тонны,
    ship_bulkheads.mass; вердикт 01 §7.1 — единая точка прибавки). По умолчанию
    0.0: стоковый расчёт по голому корпусу не меняется."""
    core_slots = [int(x) for x in ship.get("core_slots") or []]
    pp_size = core_slots[0] if core_slots else 2
    pp_rec = _find_core_by_class(core_modules, "pp", "Power Plant", pp_size, pp_rating)
    if pp_rec is None:
        pp_size_fallback = 2
        pp_rec = _find_core_by_class(core_modules, "pp", "Power Plant", pp_size_fallback, pp_rating)
    pp_gen = float((pp_rec or {}).get("extra", {}).get("pgen") or 0.0)

    used_core = {}
    used_syms = {}
    base_from_loadout = []
    for idx, (grp, std_name) in enumerate(CORE_SLOT_ORDER):
        size = core_slots[idx] if idx < len(core_slots) else 1
        chosen = None
        if grp == "pp":
            # Генератор всегда по выбранному рейтингу интерфейса
            chosen = pp_rec
        elif comparison_active and installed_items:
            for raw_sym in installed_items:
                rec = core_by_symbol.get(str(raw_sym).lower())
                if rec is not None and rec.get("grp") == grp and rec not in used_core.values():
                    chosen = rec
                    base_from_loadout.append(std_name)
                    break
        if chosen is None:
            chosen = _find_core_by_class(core_modules, grp, std_name, size, "E")
        if chosen is not None:
            used_core[grp] = chosen
            used_syms[grp] = chosen.get("symbol")

    base_draw = sum(float(r.get("power") or 0.0) for g, r in used_core.items() if g != "pp")
    fitted = [p for p in positions or [] if p.get("fitted") and p.get("module")]
    fit_draw = sum(float((p["module"] or {}).get("power") or 0.0) for p in fitted)
    total_draw = base_draw + fit_draw
    balance = pp_gen - total_draw
    power_ok = balance >= -1e-6

    consumers = []
    for p in fitted:
        mw = float((p["module"] or {}).get("power") or 0.0)
        if mw > 0:
            consumers.append((self_label_safe(p, mw), mw))
    consumers.sort(key=lambda t: -t[1])

    # Минимальный достаточный рейтинг PP того же класса под текущий total_draw
    rec_pp = None
    for r_try in _CORE_RATING_ORDER:
        cand = _find_core_by_class(core_modules, "pp", "Power Plant", int((pp_rec or {}).get("cls") or pp_size), r_try)
        if cand is not None and float(cand.get("extra", {}).get("pgen") or 0.0) + 1e-6 >= total_draw:
            rec_pp = str(cand.get("rating"))
            break

    # Масса (корпус + броня bulkhead + базовые модули с учётом выбранного PP +
    # модули фита; топливо не учитывается). ЕДИНСТВЕННАЯ точка прибавки массы
    # брони (вердикт 01 §7.1): масса bulkhead передаётся снаружи сырым значением
    # (ship_bulkheads.mass); внутри движка больше нигде не прибавляется — иначе
    # двойной счёт с mass_override_t в jump_range.py. По умолчанию 0.0 —
    # стоковый расчёт (голый корпус) не меняется; семантика ships.hull_mass_t
    # НЕ изменилась.
    mass_hull = float(ship.get("hull_mass_t") or 0.0)
    mass_bulkhead = float(bulkhead_mass_t or 0.0)
    mass_core = sum(float(r.get("mass") or 0.0) for r in used_core.values())
    mass_fit = sum(float(p.get("mass") or 0.0) for p in fitted)
    mass_total = mass_hull + mass_bulkhead + mass_core + mass_fit
    tr = used_core.get("t") or {}
    opt_mass = (tr.get("extra") or {}).get("optmass")
    opt_mass_f = float(opt_mass) if isinstance(opt_mass, (int, float)) and opt_mass > 0 else None

    pd_rec = used_core.get("pd") or {}
    pd_ex = pd_rec.get("extra") or {}
    pd_info = {
        "cls": pd_rec.get("cls"), "rating": pd_rec.get("rating"),
        "weprate": pd_ex.get("weprate"), "wepcap": pd_ex.get("wepcap"),
        "engrate": pd_ex.get("engrate"), "engcap": pd_ex.get("engcap"),
        "sysrate": pd_ex.get("sysrate"), "syscap": pd_ex.get("syscap"),
    } if pd_rec else None

    if comparison_active and base_from_loadout:
        base_source = "по вашему Loadout (установленные базовые модули); энергоблок — выбранного вами рейтинга"
    else:
        base_source = "базовые системы по заводскому рейтингу E из каталога (энергоблок — выбранного рейтинга)"

    assumptions = [
        "Источник чисел: локальный каталог модулей (мощность генерации энергоблока, потребление энергии, масса, дополнительные параметры массы/распределителя); масса корпуса — из каталога кораблей.",
        "Потребление посчитано для ВСЕХ включённых одновременно модулей фита и базовых систем (в реальном полёте у оружия/сканеров/щитов есть циклы и приоритеты — здесь худший спокойный случай «всё включено»).",
        "Не моделируются нагрев/тепло, отдача энергии в щит/пушки распределителем (показаны только её характеристики из каталога), инженерные модификации и гибридные Guardian-модули энергоблока (выбран стандартный 'Power Plant').",
        "Масса указана без топлива в баках и без покупных лимпетов (1 лимпет = 1 т груза); масса установленного энергоблока взята по выбранному вами рейтингу (напр. A легче E).",
    ]
    return {
        "pp_class": int((pp_rec or {}).get("cls") or pp_size),
        "pp_rating": str((pp_rec or {}).get("rating") or pp_rating),
        "pp_gen_mw": round(pp_gen, 3),
        "base_draw_mw": round(base_draw, 3),
        "fit_draw_mw": round(fit_draw, 3),
        "total_draw_mw": round(total_draw, 3),
        "balance_mw": round(balance, 3),
        "power_ok": bool(power_ok),
        "recommended_pp_rating": rec_pp,
        "base_source": base_source,
        "used_core": {g: {"name": r.get("name"), "cls": r.get("cls"), "rating": r.get("rating"),
                          "power": r.get("power"), "symbol": used_syms.get(g)} for g, r in used_core.items()},
        "top_consumers": consumers[:6],
        "mass_hull_t": round(mass_hull, 2), "mass_core_t": round(mass_core, 2),
        "mass_fit_t": round(mass_fit, 2), "mass_total_t": round(mass_total, 2),
        "engines_opt_mass_t": opt_mass_f,
        "mass_above_opt_t": (round(mass_total - opt_mass_f, 2) if opt_mass_f is not None else None),
        "pd_info": pd_info,
        "assumptions": assumptions,
    }


def self_label_safe(p: dict, mw: float) -> str:
    m = p.get("module") or {}
    return "%s [%s %s]" % (m.get("name") or p.get("label") or "модуль", p.get("cls"), p.get("rating"))


def build_fit(preset_key: str, ship: dict, catalog_modules: list,
              installed_items: list[str] | None = None,
              player_ship_id: str | None = None,
              player_ship_label: str | None = None,
              include_keys: set[str] | None = None,
              fill_cargo: bool | None = None, pp_rating: str = "A",
              core_modules: list | None = None,
              core_by_symbol: dict | None = None,
              preferred_mount: str | None = None,
              prefer_damage_diversity: bool = False) -> dict:
    """Раскладка шаблона по реальным слотам корабля из БД.

    installed_items — мультимножество Item из Loadout текущего корабля игрока;
    совпадение сравнивается по LOWER(symbol) и расходуется (Counter), чтобы 2
    одинаковых Cargo Rack в Loadout засчитывались за 2 позиции, а не за все.

    preferred_mount (W1-J4, DOD §4.4 п.1) — явное предпочтение монтажа оружия:
    None/'any' (без принудительного выбора — старое поведение), 'F' (Fixed),
    'G' (Gimbal), 'T' (Turret). При наличии варианта монтажа в каталоге для
    класса позиции выбирается именно он; если варианта нет (напр. турели класса
    4 у стандартного оружия не существует) — честный fallback на доступный
    монтаж с заметкой в notes (молчаливой подмены нет). Значение перекрывает
    pref_mount отдельных позиций пресета.

    prefer_damage_diversity (W1-J4, DOD п.2) — при близкой рейтинговой/ценовой
    эффективности отдавать предпочтение оружию, добавляющему НОВЫЙ тип урона к
    уже выбранным. По умолчанию False — поведение подбора не меняется; пресет
    combat_pve и так смешивает K (Multi-Cannon) и T (Beam Laser) группами."""
    spec_preset = PRESETS.get(preset_key)
    if spec_preset is None:
        raise ValueError("неизвестный пресет фита: %s" % preset_key)
    pm = str(preferred_mount or "").strip().upper()
    if pm in ("", "ANY"):
        pm = None
    if pm not in (None, "F", "G", "T"):
        raise ValueError("preferred_mount: допустимы None/'any'/'F'/'G'/'T' (получено: %r)"
                         % (preferred_mount,))
    ship_id = str(ship.get("id") or "")
    comparison_active = bool(installed_items is not None and player_ship_id
                             and player_ship_id.lower() == ship_id.lower())
    if comparison_active:
        installed_counter = Counter(str(s).lower() for s in installed_items)
        comp_note = ("Сверено с последним Loadout текущего корабля (%s): позиции, помеченные "
                     "«Уже стоит», физически присутствуют на корабле (каждый установленный модуль "
                     "засчитан один раз). Стоимость покупки — только на недостающие." % (player_ship_label or ship_id))
    else:
        installed_counter = None
        if player_ship_id and player_ship_id.lower() != ship_id.lower():
            comp_note = ("Ваш текущий корабль по журналу — %s (%s), а выбран для фита — %s. "
                         "Сверка «уже стоит» не применяется, все позиции считаются к покупке."
                         % (player_ship_label or "без имени", player_ship_id, ship.get("name")))
        else:
            comp_note = "Loadout игрока в хвосте журнала не найден — показана стоимость полного комплекта."

    opt_sizes = [int(s) for s in ship.get("optional_slots") or []]
    hp_sizes = [int(s) for s in ship.get("hardpoints") or []]
    util_n = int(ship.get("utilities") or 0)
    # FIX-1/FIX-2 (D1/D2): метаданные restricted-слотов из каталога корабля
    # (slot_meta: internal без PAS и hardpoints без класса 0, в порядке coriolis;
    # размерности сверены 1:1 с ships.*_slots_json в data_layer). Если meta нет
    # или не совпала — слоты без ограничений (старое поведение).
    slot_meta = ship.get("slot_meta") if isinstance(ship.get("slot_meta"), dict) else {}
    meta_int = slot_meta.get("internal") or []
    meta_hp = slot_meta.get("hardpoints") or []
    if len(meta_int) != len(opt_sizes):
        meta_int = []
    if len(meta_hp) != len(hp_sizes):
        meta_hp = []

    def _mk_slots(sizes, meta, kind, prefix):
        order = sorted(range(len(sizes)), key=lambda i: -int(sizes[i]))
        out = []
        for i in order:
            m = meta[i] if i < len(meta) else None
            el = (m or {}).get("eligible")
            out.append({"kind": kind, "size": int(sizes[i]),
                        "label": "%s %d (разм. %d)" % (prefix, len(out) + 1, int(sizes[i])),
                        "used": False,
                        "eligible": set(el) if el else None,
                        "slot_name": str((m or {}).get("name") or "")})
        return out

    internal_slots = _mk_slots(opt_sizes, meta_int, "internal", "Opt")
    hp_slots = _mk_slots(hp_sizes, meta_hp, "hardpoint", "HP")
    utility_slots = [{"kind": "utility", "size": 0, "label": "Utility %d" % (i + 1), "used": False}
                     for i in range(util_n)]

    main_names = _main_name_by_grp(catalog_modules)
    all_specs = list(spec_preset["items"])
    positions = []
    # W1-J4: типы урона уже выбранного оружия (prefer_damage_diversity) и
    # честные fallback-слоты при явном preferred_mount.
    chosen_types: set = set()
    mount_fallback_slots: list = []

    def _consume_installed(sym):
        if installed_counter is None or sym is None:
            return None
        k = sym.lower()
        if installed_counter.get(k, 0) > 0:
            installed_counter[k] -= 1
            return True
        return False

    def _slot_ok(slot, grp):
        """FIX-1/FIX-2: restricted-слот принимает только группы из eligible-набора."""
        el = slot.get("eligible")
        return (not el) or (grp in el)

    def _place_spec(sp, is_filler=False, custom_slot=None):
        kind = sp["kind"]
        pool = utility_slots if kind == "utility" else (hp_slots if kind == "hardpoint" else internal_slots)
        free = [s for s in pool if not s["used"]]
        free_elig = [s for s in free if _slot_ok(s, sp["grp"])]
        min_sz = 0 if kind == "utility" else int(sp.get("min_mod_cls") or 1)
        # W1-J4: плейсхолдеры каталога (Hpt_Missing_*/'Unrecognised%'/rating Z/grp 'mh')
        # исключаются из кандидатов подбора.
        cands_grp = [m for m in catalog_modules if m.get("grp") == sp["grp"] and m.get("name")
                     and not _is_placeholder(m)]
        main_nm = main_names.get(sp["grp"])
        cands_main = [m for m in cands_grp if m["name"] == main_nm] or cands_grp
        pick_kwargs = {}
        if kind == "hardpoint":
            if pm:
                pick_kwargs["preferred_mount"] = pm
            if prefer_damage_diversity:
                pick_kwargs["avoid_damage_types"] = set(chosen_types)
        restricted_note = ""
        if custom_slot is not None:
            chosen_slot = custom_slot if _slot_ok(custom_slot, sp["grp"]) else None
            if chosen_slot is None:
                restricted_note = ("Слот %s ограничен для группы %s (набор допустимых групп — из данных корабля)"
                                   % (custom_slot.get("label"), sp["grp"]))
        else:
            chosen_slot = _pick_slot(free_elig, sp.get("pref_slot_size"), min_sz)
            if chosen_slot is None and free and not free_elig:
                restricted_note = ("Все свободные слоты размера >= %s ограничены для группы %s "
                                   "(restricted-слоты корабля)" % (min_sz, sp["grp"]))
        chosen_mod = _pick_module(cands_main, {**sp, "filler": is_filler or sp.get("filler", False)},
                                  chosen_slot["size"], **pick_kwargs) if chosen_slot is not None else None
        # В случае если модели main-имени нет нужного класса — берём из полного пула grp
        if chosen_slot is not None and chosen_mod is None and cands_main is not cands_grp:
            chosen_mod = _pick_module(cands_grp, {**sp, "filler": is_filler or sp.get("filler", False)},
                                      chosen_slot["size"], **pick_kwargs)
        label = sp["label"]
        if chosen_slot is not None and chosen_mod is not None:
            chosen_slot["used"] = True
            sym = chosen_mod["symbol"]
            inst = _consume_installed(sym) if comparison_active else None
            if kind == "hardpoint":
                if prefer_damage_diversity:
                    dd = (chosen_mod.get("extra") or {}).get("damagedist") or {}
                    for k, v in dd.items():
                        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
                            chosen_types.add(str(k))
                if pm and _module_mount(chosen_mod) != pm:
                    mount_fallback_slots.append((chosen_slot["label"], int(chosen_mod["cls"])))
            positions.append({
                "key": sp["key"], "label": label, "kind": kind, "grp": sp["grp"],
                "fitted": True, "reason": "", "slot_label": chosen_slot["label"],
                "slot_name": chosen_slot.get("slot_name") or "",
                "slot_size": chosen_slot["size"], "module": chosen_mod,
                "symbol": sym, "cls": chosen_mod["cls"], "rating": chosen_mod["rating"],
                "cost": int(chosen_mod.get("cost") or 0), "mass": float(chosen_mod.get("mass") or 0.0),
                "cargo_t": chosen_mod.get("cargo_t") or 0, "installed": inst,
                "cost_is_est": False, "is_filler": is_filler, "why": sp.get("why") or "",
            })
        else:
            # Оценка бюджета невлезшего модуля — по наименьшему классу позиции из каталога
            cls_vals = sorted({int(m["cls"]) for m in cands_main
                               if int(m["cls"]) >= max(0, int(sp.get("min_mod_cls") or 0))})
            est_cost = None
            est_mass = 0.0
            if cls_vals:
                small_cls = cls_vals[0]
                alt_rows = [m for m in cands_main if int(m["cls"]) == small_cls]
                alt_rows.sort(key=lambda m: int(m.get("cost") or 0))
                if alt_rows:
                    est_cost = int(alt_rows[0].get("cost") or 0)
                    est_mass = float(alt_rows[0].get("mass") or 0.0)
            reason = (restricted_note
                      or ("В локальном каталоге не найден подходящий модуль группы «%s»." % sp["grp"]
                          if chosen_slot is not None
                          else "Нет свободного слота %s размера >= %s под позицию"
                          % ("Utility" if kind == "utility" else ("Hardpoint" if kind == "hardpoint" else "внутр."),
                             min_sz)))
            positions.append({
                "key": sp["key"], "label": label, "kind": kind, "grp": sp["grp"],
                "fitted": False, "reason": reason, "slot_label": "—", "slot_size": None,
                "module": None, "symbol": None, "cls": None, "rating": None,
                "cost": est_cost or 0, "mass": est_mass, "cargo_t": 0, "installed": None,
                "cost_is_est": True, "is_filler": is_filler, "why": sp.get("why") or "",
            })

    for sp in all_specs:
        want = ((include_keys is None and sp.get("default_on", True))
                or (include_keys is not None and sp["key"] in include_keys))
        if want:
            _place_spec(sp, is_filler=False)

    # FIX-7 (D8): добивка ВСЕХ свободных хардпоинтов оружием из пула пресета
    # (combat_pve: fill_hardpoints=True). Правила вердикта §3 / F4 §2.5:
    # (а) ранжирование по рейтингу/цене, сравнение урона между типами НЕ
    # выполняется (damage у лучей = DPS, у кинетики = урон/выстрел — ловушка D7);
    # (б) смешение ролей: группы оружия пресета чередуются (кинетика+термика),
    # а не N одинаковых стволов; (в) класс модуля <= размера слота сохраняется
    # (filler берёт наибольший доступный класс в пуле группы); общий _pick_slot
    # не ломается (filler работает через _place_spec с явным слотом).
    if spec_preset.get("fill_hardpoints"):
        weapon_specs = [sp for sp in all_specs
                        if sp["kind"] == "hardpoint" and sp.get("default_on", True)
                        and (include_keys is None or sp["key"] in include_keys)]
        w_grps = []
        for sp in weapon_specs:
            if sp["grp"] not in w_grps:
                w_grps.append(sp["grp"])
        w_rating = weapon_specs[0].get("rating_pref") if weapon_specs else None
        wfill_n = 0
        for n, slot in enumerate([s for s in hp_slots if not s["used"]]):
            grp = None
            if w_grps:
                for k in range(len(w_grps)):
                    cand = w_grps[(n + k) % len(w_grps)]
                    if _slot_ok(slot, cand):
                        grp = cand
                        break
            if grp is None:
                continue  # restricted-слот не под оружие пресета — останется пустым (заметка ниже)
            wfill_n += 1
            sp = {"key": "wfill_%d" % wfill_n,
                  "label": "Орудие (добивка хардпоинта)", "kind": "hardpoint", "grp": grp,
                  "min_mod_cls": 1, "max_mod_cls": None,
                  "pref_mod_cls": None, "pref_slot_size": None,
                  "rating_pref": w_rating, "filler": True,
                  "why": "Свободный хардпоинт добит оружием из пула пресета (группа %s); класс — наибольший, влезает в слот." % grp}
            _place_spec(sp, is_filler=True, custom_slot=slot)

    fc = spec_preset.get("fill_cargo_default", False) if fill_cargo is None else bool(fill_cargo)
    if fc:
        cr_counter = [0]
        # FIX-1: restricted-слоты (military и т.п.) под Cargo Rack не отдаются
        for slot in sorted([s for s in internal_slots if not s["used"] and not s.get("eligible")],
                           key=lambda s: s["size"]):
            cr_counter[0] += 1
            sp = {"key": "cr_fill_%d" % cr_counter[0],
                  "label": "Грузовой трюм (заполнение слота)", "kind": "internal", "grp": "cr",
                  "min_mod_cls": slot["size"], "max_mod_cls": slot["size"],
                  "pref_mod_cls": slot["size"], "pref_slot_size": slot["size"],
                  "rating_pref": "E", "filler": True, "why": "Оставшийся слот отдан под грузовой трюм по размеру слота."}
            _place_spec(sp, is_filler=True, custom_slot=slot)

    fitted_positions = [p for p in positions if p["fitted"]]
    cost_total = sum(p["cost"] for p in fitted_positions)
    cost_unplaced_est = sum(p["cost"] for p in positions if not p["fitted"])
    if comparison_active:
        cost_to_buy = sum(p["cost"] for p in fitted_positions if not p["installed"]) + cost_unplaced_est
    else:
        cost_to_buy = cost_total + cost_unplaced_est
    mass_fit_modules = sum(p["mass"] for p in fitted_positions)
    cargo_added = sum(p["cargo_t"] for p in fitted_positions)
    notes = [
        "Порядок Opt N — по убыванию размера слота, это НЕ номер Slot01.. игры.",
        "Раскладка учитывает размеры слотов из локального каталога, правило «модуль <= слота» и "
        "restricted-слоты корабля (military/ship-specific) из данных каталога, "
        "когда они доступны. "
        "Инженерия и питание/тепло в бою не моделируются. Справочный просмотр "
        "инженерных модификаций (без влияния на расчёт) — подвкладка "
        "«4. Инженерия (справка)» на вкладке «Оснащение (фит)».",
        "Стоимость — каталожная (без скидок); в стоимость не входят покупные лимпеты (по 101 CR, 1 т трюма каждый).",
    ]
    # FIX-1/FIX-2 (D1/D2): честный отчёт о пустых restricted-слотах и о позициях,
    # где класс модуля заметно меньше размера слота (формально легально).
    restricted_unused = [s for s in internal_slots + hp_slots if s.get("eligible") and not s["used"]]
    if restricted_unused:
        notes.append("У корабля %d ограниченных слот(ов) осталось пустыми: %s — в них ставятся только "
                     "допустимые группы модулей (набор берётся из данных корабля)."
                     % (len(restricted_unused),
                        "; ".join("%s «%s» разм. %d" % (s["label"], s["slot_name"] or "restricted", s["size"])
                                  for s in restricted_unused)))
    oversized = [p for p in positions if p["fitted"] and p["kind"] == "hardpoint"
                 and p.get("slot_size") and p.get("cls") is not None
                 and int(p["slot_size"]) > int(p["cls"]) + 1]
    if oversized:
        notes.append("Класс орудия заметно меньше размера слота (формально «модуль <= слота» соблюдено, "
                     "но в игре в этот слот встал бы более крупный класс): "
                     + "; ".join("%s — класс %s в слоте разм. %s" % (p["label"], p["cls"], p["slot_size"])
                                 for p in oversized))
    if preset_key == "core_mining" and (not hp_sizes or max(hp_sizes) < 2):
        notes.append("Внимание: у этого корабля нет Hardpoint размера 2 — для ядерной добычи нужен корабль с хотя бы одним средним/крупным слотом (Adder, Cobra Mk III, Cobra Mk V, Asp Explorer, Python, Krait Mk II — имена из каталога кораблей).")
    # W1-J4 (DOD п.1): честный fallback явного preferred_mount — без молчаливой подмены.
    if pm and mount_fallback_slots:
        _pm_ru = {"F": "Fixed (фиксированное)", "G": "Gimbal (подвесное наведение)", "T": "Turret (турель)"}
        notes.append("preferred_mount='%s': в слотах %s каталог не содержит варианта монтажа %s "
                     "нужного класса — установлен лучший доступный монтаж (честный fallback)."
                     % (pm, ", ".join("%s (кл.%d)" % (lbl, c) for lbl, c in mount_fallback_slots),
                        _pm_ru[pm]))

    # W1-J4 (DOD п.2): сводка типов урона fitted-оружия (единый источник —
    # fit_damage_base.aggregate_damage_base) и флаг монотипности боевого урона.
    dmg = fit_damage_base.aggregate_damage_base(positions)
    base_pos = [t for t in ("T", "K", "E") if float(dmg.per_type.get(t) or 0) > 0]
    mono = bool(dmg.per_weapon) and len(base_pos) == 1
    fit_warnings = list(dmg.warnings)
    if mono:
        fit_warnings.append("Урон только одного типа (%s): против некоторых броней/щитов "
                            "будет просадка; рекомендуется разнообразие типов."
                            % fit_damage_base.DAMAGE_TYPE_RU[base_pos[0]])

    power_stats = None
    if core_modules is not None and core_by_symbol is not None:
        power_stats = compute_power_stats(
            ship, positions, core_modules, core_by_symbol,
            pp_rating=pp_rating, installed_items=installed_items,
            comparison_active=comparison_active)

    return {
        "power_stats": power_stats,
        "preset_key": preset_key, "preset_title": spec_preset["title"],
        "basis": spec_preset["basis"], "ship_id": ship_id, "ship_name": ship.get("name"),
        "pad_size": ship.get("pad_size"), "positions": positions,
        "unplaced_count": sum(1 for p in positions if not p["fitted"]),
        "cost_total_cr": cost_total, "cost_unplaced_est_cr": cost_unplaced_est,
        "cost_to_buy_cr": cost_to_buy,
        # FIX-10 (D14): имя поля однозначно семантично — масса ТОЛЬКО fitted-модулей
        # шаблона (не hull+core+fit; это power_stats.mass_total_t). Временный алиас
        # mass_total_t удалён после переключения window.py на это имя (04-B, §4.1
        # отчёта 04-implementation-A.md).
        "mass_fit_modules_t": round(mass_fit_modules, 2),
        "cargo_added_t": cargo_added, "comparison_active": comparison_active,
        "comparison_note": comp_note, "notes": notes,
        # W1-J4 (DOD п.2): сводка типов урона и предупреждения фита.
        "damage_summary": {
            "per_type": dmg.per_type,
            "total_base_dps": dmg.total_base_dps,
            "x_component_dps": dmg.x_component_dps,
            "weapons_count": len(dmg.per_weapon),
            "single_damage_type": base_pos[0] if mono else None,
            "single_damage_type_warning": bool(mono),
            "note": dmg.note,
        },
        "warnings": fit_warnings,
    }
