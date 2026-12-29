# ruwiki works

[Проекты для русской Википедии на Toolforge](https://ruwiki-works.toolforge.org/)

| Проект | Назначение | Исходники |
| --- | --- | --- |
| [Ботоработы](https://ruwiki-works.toolforge.org/bot-works) | Обработка страниц, расписание бота, отчёты и история запусков | [bot-works](bot-works/) |
| [Карта правил](https://ruwiki-works.toolforge.org/rules-map) | Правила, руководства, соглашения проектов и связи между ними | [rules-map](rules-map/) |
| [Картотека](https://ruwiki-works.toolforge.org/kartoteka) | Проверка шаблонов-карточек, редактор TemplateData и подбор свойств Викиданных | [kartoteka](kartoteka/) |

В [toolforge_app](toolforge_app/) находятся каталог, общая сессия Wikimedia OAuth, планировщик, монитор и хранилище. Старые адреса отчётов и `/rulesmap` перенаправляются в соответствующий раздел. Вход доступен только владельцу. Кнопка входа находится в каталоге. Прямые адреса `/bot-works/login` и `/rules-map/login` возвращают в выбранный раздел. Выход завершает общую сессию.

ОБКАТ и карта используют один опрос недавних изменений. В [панели боторабот](https://ruwiki-works.toolforge.org/bot-works/admin#changes) можно изменить общий интервал и запросить проверку. Владелец управляет ежедневной сборкой в разделе «Настройки и задания» на карте. Пауза карты не затрагивает ботоработы. Общий выключатель монитора приостанавливает и сбор изменений, и сборку карты.

## Устройство

- Flask: HTML-интерфейс, отчёты, история запусков и Wikimedia OAuth.
- SQLAlchemy: SQLite для локальной работы, MariaDB ToolsDB для Toolforge.
- Общий исполнитель и независимый монитор; настройки, очередь и журналы хранятся в базе.
- MediaWiki API для чтения и записи.

## Локальный запуск

В сборке используется Python 3.13.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
.venv\Scripts\python.exe -m toolforge_app init-db
.venv\Scripts\python.exe -m toolforge_app serve
```

Сайт доступен по адресу `http://127.0.0.1:5000/`. Настройки берутся из переменных окружения или приватного `.env`. По умолчанию запись в Википедию выключена, доступ admin не назначен. Сайт можно просматривать без фоновых процессов. Для локальной карты [собрать снимок](rules-map/README.md#локальная-сборка). Без снимка локальная плитка ведёт на опубликованную карту.

Исполнитель и монитор запускаются в отдельных терминалах:

```powershell
.venv\Scripts\python.exe -m toolforge_app worker --task all
.venv\Scripts\python.exe -m toolforge_app worker --task monitor
```

Проверки:

```powershell
.venv\Scripts\python.exe -m pytest -q
node --test kartoteka/tests/*.test.mjs
```

## Документация

- [Регистрация и развёртывание на Toolforge](docs/TOOLFORGE.md)
- [Запуск через Build Service](docs/DEPLOY_BUILDSERVICE.md)
- [Архитектура и очередь](docs/ARCHITECTURE.md)
- [Флаги правок, ограничения и обработка ошибок](docs/API_SAFETY.md)
- [Категории обслуживания](docs/CATEGORIES.md)
- [Шаблоны о проблемах](docs/MAINTENANCE.md), [переводы](docs/TRANSLATIONS.md), [шаблоны разделов](docs/SECTIONS.md)
- [Обсуждения категорий](docs/OBKAT.md), [обсуждения проектов](docs/PROJECTS.md), [состояния процессов](docs/HEALTH.md)
- [Хранение журналов и отчётов](docs/STORAGE.md)

## Лицензия

[MIT](LICENSE). Для карты также действуют [условия использования библиотек и материалов Википедии](rules-map/README.md#источники-и-лицензии). Заставка «Картотеки» использует [Paper Shaders под Apache 2.0](kartoteka/static/vendor/paper-shaders/LICENSE). Учётные данные, локальная база, снимки и рабочие журналы исключены из репозитория.
