from dataclasses import dataclass


@dataclass(frozen=True)
class Processor:
    slug: str
    title: str
    short_title: str
    description: str
    enabled: bool = False
    nav_title: str = ""


PROCESSORS = (
    Processor("obkat", "Обсуждение категорий", "ОБКАТ", "Структура обсуждений, итоги и открытые номинации", True, "Категории"),
    Processor("maintenance", "Шаблоны о проблемах", "Шаблоны", "Расстановка дат, замена параметров и разворачивание RQ", True),
    Processor("translations", "Плохие и грубые переводы", "Переводы", "Язык оригинала и данные о переводах", True),
    Processor("sections", "Шаблоны разделов", "Разделы", "Взаимная замена шаблонов по содержимому раздела", True),
    Processor("categories", "Категории обслуживания", "Категории", "Создание месячных категорий и проверка оформления", True),
    Processor("projects", "Обсуждение проектов", "Проекты", "Завершённые обсуждения, закрытые годы и оформление номинаций", True, "Проекты"),
    Processor("userscript-stats", "Статистика скриптов", "Скрипты", "Использование личных скриптов рувики и global.js на Мете", True),
)

DISCUSSIONS = Processor("discussions", "Обсуждения и номинации", "Обсуждения",
                        "Зачёркивание завершённых номинаций и оформление обсуждений", True)


@dataclass(frozen=True)
class ProcessorGroup:
    slug: str
    title: str
    processors: tuple[str, ...]

    @property
    def link_slug(self):
        return self.slug


PROCESSOR_GROUPS = (
    ProcessorGroup("discussions", "Обсуждения и номинации", ("obkat", "projects")),
    *(ProcessorGroup(p.slug, p.title, (p.slug,)) for p in PROCESSORS if p.slug not in {"obkat", "projects"}),
)


@dataclass(frozen=True)
class Task:
    slug: str
    processor: str
    title: str
    description: str
    enabled: bool = False
    schedules: tuple[str, ...] = ()
    daily_time: str = "03:00"
    month_end_time: str = "23:30"
    search_minutes: int | None = 360


TASKS = (
    Task("obkat", "obkat", "Зачёркивание и сводка", "Зачёркивает завершённые номинации и обновляет страницу «Текущие обсуждения».", True, ("after_edit", "month_end")),
    Task("maintenance-dates", "maintenance", "Даты в шаблонах о проблемах", "Вставляет дату установки шаблона по истории статьи.", True, ("daily",)),
    Task("maintenance-rq", "maintenance", "Замена параметров RQ", "Заменяет старые параметры RQ шаблонами о проблемах с датами.", True, ("daily",)),
    Task("maintenance-rq-unwrap", "maintenance", "Разворачивание одиночного RQ", "Убирает обёртку RQ, если внутри остался один шаблон о проблеме.", True, ("daily",)),
    Task("translations-categories", "translations", "Через категории", "Заполняет язык и оригинал перевода по комментарию к созданию статьи.", True, ("daily",)),
    Task("translations-talk", "translations", "Со страниц обсуждения", "Заполняет язык и оригинал по шаблону «Переведённая статья» на СО.", True, ("daily",)),
    Task("sections-empty-to-fill", "sections", "Пустой раздел → Дополнить раздел", "Меняет шаблон, если в разделе или его подразделах есть содержимое.", True, ("daily",)),
    Task("sections-fill-to-empty", "sections", "Дополнить раздел → Пустой раздел", "Меняет шаблон, если раздел и его подразделы не содержат текста.", True, ("daily",)),
    Task("categories-create", "categories", "Создание категорий", "Создаёт непустые месячные категории по форматам из вики-таблицы.", True, ("daily",), "04:00"),
    Task("categories-format", "categories", "Проверка оформления", "Исправляет оформление новых категорий; в конце месяца проверяет все.", True, ("weekly", "month_end"), "04:00", "04:00"),
    Task("projects", "projects", "Зачёркивание и оформление", "Зачёркивает завершённые обсуждения проектов, выравнивает оформление и отмечает закрытые годы.", True, ("daily",), "06:00", search_minutes=720),
    Task("userscript-stats", "userscript-stats", "Обновление двух отчётов", "Пересчитывает использование скриптов и обновляет сводку и разбивку по страницам.", True, ("monthly",), "07:00", search_minutes=None),
)


def get_processor(slug):
    if slug == DISCUSSIONS.slug:
        return DISCUSSIONS
    return next((p for p in PROCESSORS if p.slug == slug), None)


def get_task(slug):
    return next((task for task in TASKS if task.slug == slug), None)
