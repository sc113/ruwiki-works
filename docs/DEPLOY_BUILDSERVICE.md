# Запуск ruwiki works через Toolforge Build Service

При развёртывании нужно проверить контейнер, ToolsDB и Wikimedia OAuth. Команды ниже выполняются после создания аккаунта. Репозиторий: https://github.com/sc113/ruwiki-works. `ruwiki-works` как имя инструмента и `s12345` как пользователь базы — примеры: заменить после регистрации Toolforge.

## 1. Публичный репозиторий и заявка

Опубликовать проект как публичный `ruwiki-works` с лицензией MIT. Включить код, тесты, документацию, `requirements.txt`, `Procfile`, `.python-version` и `.env.example`. `.env`, локальная база, `var/`, дампы, BotPassword и файлы сессий в репозиторий не входят.

Создать [Wikimedia developer account](https://toolsadmin.wikimedia.org/register/), затем [подать заявку на членство Toolforge](https://toolsadmin.wikimedia.org/tools/membership/apply). Готовый английский текст — в [TOOLFORGE.md](TOOLFORGE.md). Добавить в него ссылку на репозиторий. После одобрения выйти из Toolsadmin и войти снова, создать tool account и добавить публичный SSH-ключ. [Официальный Quickstart](https://wikitech.wikimedia.org/wiki/Help:Toolforge/Quickstart).

Подключиться из Windows:

```powershell
ssh SHELL_USERNAME@login.toolforge.org
```

Дальнейшие команды — в Linux-терминале Toolforge:

```bash
become ruwiki-works
git clone https://github.com/sc113/ruwiki-works.git "$HOME/ruwiki-works-src"
```

Копия на NFS нужна для документации и манифеста Jobs. Исполняемый контейнер будет собран из публичного репозитория.

## 2. ToolsDB и окружение

Запустить `sql tools`, посмотреть имя пользователя и создать базу с его префиксом:

```sql
SELECT CURRENT_USER();
CREATE DATABASE s12345__ruwiki_works CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
```

Файл `replica.my.cnf` создаёт Toolforge; проект читает его по абсолютному пути. Не копировать его в GitHub. [ToolsDB](https://wikitech.wikimedia.org/wiki/Help:Toolforge/Database).

Задать параметры окружения; имя учётной записи admin ввести через интерактивный запрос:

```bash
toolforge envvars create TOOLFORGE_DATABASE_URL 'mysql+pymysql://@tools.db.svc.wikimedia.cloud/s12345__ruwiki_works?read_default_file=/data/project/ruwiki-works/replica.my.cnf&charset=utf8mb4'
toolforge envvars create TOOLFORGE_PUBLIC_URL 'https://ruwiki-works.toolforge.org'
toolforge envvars create TOOLFORGE_ADMIN_USERNAME
toolforge envvars create TOOLFORGE_TIMEZONE 'Europe/Moscow'
toolforge envvars create TOOLFORGE_WIKI_WRITE 'false'
```

Сгенерировать случайный секрет сессий и ввести его через скрытый запрос:

```bash
toolforge envvars create TOOLFORGE_SECRET_KEY
```

Значение должно сохраняться между перезапусками. Пароли и ключи тоже вводить через интерактивный запрос, без значений в командной строке. CLI может показать введённое значение в результате: такой вывод не публиковать. При передаче значения через stdin не добавлять завершающий перевод строки. [Envvars](https://wikitech.wikimedia.org/wiki/Help:Toolforge/Envvars).

## 3. Сборка и создание таблиц

Сайт, основной и резервный образы фоновых заданий собираются из корня одного репозитория под разными именами. При первой установке выполнить сборки по очереди и сверить ревизии исходников.

```bash
toolforge build start https://github.com/sc113/ruwiki-works.git
toolforge build show
toolforge build start https://github.com/sc113/ruwiki-works.git --image-name workers
toolforge build show
toolforge build start https://github.com/sc113/ruwiki-works.git --image-name workers-reserve
toolforge build show
toolforge build logs
toolforge jobs images
```

После успешной сборки проверить имена образов. Для создания таблиц используется образ сайта.

```bash
toolforge jobs run ruwiki-init --image tool-ruwiki-works/tool-ruwiki-works:latest --command setup-db --mount all --wait
```

`setup-db` задан в `Procfile`; Jobs автоматически добавляет `launcher`. `--mount all` нужен для доступа к `replica.my.cnf`. Отдельное виртуальное окружение на NFS этому варианту не требуется. [Build Service](https://wikitech.wikimedia.org/wiki/Help:Toolforge/Build_Service).

## 4. Сайт, OAuth и фоновые задания

`TOOLFORGE_PUBLIC_URL` указывает на корень сайта. Общие адреса `/oauth/callback` и `/healthz` сохраняются в корне. Интерфейс бота, его отчёты, формы и статика находятся под `/bot-works`. Процессы из `Procfile` запускаются из корня репозитория. Пакет `toolforge_app` подключает модули из подкаталогов `bot-works` и `rules-map`.

```bash
toolforge webservice --mount all --health-check-path /healthz buildservice start
toolforge webservice buildservice logs -f
```

Проверить сайт и `/healthz`. Зарегистрировать на Meta [OAuth 1.0a consumer для входа](https://meta.wikimedia.org/wiki/Special:OAuthConsumerRegistration/propose) с callback `https://ruwiki-works.toolforge.org/oauth/callback`. Отметить «Allow consumer to specify a callback in requests and use callback URL above as a required prefix». Запрашивается только подтверждение личности; править от имени посетителя сайт не должен. Consumer входа и BotPassword исполнителя — разные учётные данные. [Правила OAuth](https://meta.wikimedia.org/wiki/OAuth_app_guidelines).

```bash
toolforge envvars create TOOLFORGE_OAUTH_KEY
toolforge envvars create TOOLFORGE_OAUTH_SECRET
toolforge webservice restart
```

Открыть `/login` напрямую и проверить вход через Wikimedia OAuth для настроенной учётной записи admin. Кнопка входа есть только в каталоге. В разделах доступны прямые адреса `/bot-works/login` и `/rules-map/login`. Войти может только владелец. Публичный пользователь видит отчёты и сокращённые журналы.

После входа открыть `/bot-works/admin`: на странице «Подключения» видны состояние ToolsDB, сигналы монитора и исполнителя, режим записи, проверки BotPassword и OAuth. Отсюда можно открыть страницы регистрации Wikimedia, проверить доступ и заменить учётные данные. Начальный OAuth и разрешённая учётная запись admin задаются на сервере, чтобы первый вход был доступен.

Панель также показывает сайт, очередь и все действия бота. Исполнитель и монитор включаются независимо: выключение приостанавливает действия, сохраняет очередь и оставляет процесс на связи. Пауза, остановка и перезапуск отдельных задач используют те же команды, что их страницы. Сам запуск или восстановление фонового задания Toolforge выполняется средствами Jobs; переключатель разрешает работу уже запущенного процесса. Сайт и базу данных из панели не останавливают.

Переключатель правок ограничен серверной настройкой `TOOLFORGE_WIKI_WRITE`: пока она `false`, сайт не может включить запись. При серверном разрешении admin может выключить правки немедленно либо разрешить их после успешной проверки учётки бота. Изменение режима применяется к новым проходам; запрет дополнительно проверяется перед каждым сохранением, включая уже авторизованную сессию.

Введённые через страницу данные сохраняются в отдельной таблице ToolsDB с шифрованием Fernet и имеют приоритет над окружением. Ключ выводится из `TOOLFORGE_SECRET_KEY`: при восстановлении базы нужен тот же секрет сервера. Пароли не возвращаются в HTML, журнал или cookie. Неверная замена не сохраняется. Сайт использует новые данные при следующем входе, исполнитель — при следующей авторизации; перезапуск не требуется. Проверки подключений никогда не включают запись.

После смены секрета сервера нужно повторно задать учётные данные. Если вход недоступен, команда `python -m toolforge_app clear-connection oauth`, выполненная в окружении приложения, убирает сохранённый через сайт OAuth и возвращает настройки окружения. Аналогично `clear-connection bot` возвращает серверный BotPassword. Режим записи эти команды не меняют.

### Восстановление фоновых заданий

Подготовить [резервную конфигурацию подключения](HEALTH.md#контроль-фоновых-процессов) и установить файлы из корня исходников на NFS. Процесс восстановления использует только стандартную библиотеку Python и запускается независимо от образов приложения.

```bash
python3 deploy/configure_recovery.py
base="$HOME/.config/ruwiki-works"
install -d -m 700 "$base/guard/deploy" "$base/guard/toolforge_app"
install -m 600 deploy/recover_workers.py deploy/check_images.py "$base/guard/deploy/"
install -m 600 toolforge_app/__init__.py toolforge_app/recovery.py "$base/guard/toolforge_app/"
```

В `$base/worker-images.json` записать объект с полями `primary` и `reserve`. Для каждого взять полный адрес из правой колонки `toolforge jobs images`, включая имя реестра, `:latest@sha256:` и все 64 цифры digest. Использовать только пару из одной ревизии Git. Файл заменить атомарно с правами 0600.

При первой установке в `deploy/jobs.buildservice.yaml.example` заменить `TOOL_NAME` на выбранное имя и сохранить как `jobs.yaml` в каталоге инструмента. Три непрерывных задания используют `tool-ruwiki-works/workers:latest`, плановая проверка использует `python3.11`.

```bash
toolforge jobs load jobs.yaml
toolforge jobs list
python3 deploy/check_images.py
toolforge jobs logs ruwiki-executor -f
```

Манифест запускает три непрерывных задания — исполнитель википравок, общий монитор и отдельный исполнитель карты. Для последнего нужен каталог `$TOOL_DATA_DIR/rulesmap` с правами записи. При первом запуске запросить сборку через `/rules-map/admin`. Не нужны отдельные cron-задания на каждую обработку: часы и интервалы берутся из базы. Исполнитель обрабатывает задачи последовательно, включая назначенные на одинаковое время. Health-проверки используют команды `health-executor` и `health-monitor` из `Procfile`; их работу проверить после запуска Jobs.

Время по умолчанию: поиск ОБКАТ каждые 5 минут, обработка через 15 минут без правок, форматирование в последний день месяца в 23:30 МСК. Шаблоны о проблемах, переводы и разделы ставятся в общую очередь на 03:00 МСК и выполняются в этом порядке. Создание категорий назначено на 04:00 ежедневно, проверка оформления — на 04:00 по понедельникам и в последний день месяца. Расписание редактируется в панели admin.

Сначала просмотреть работу в режиме проверки: очередь, счётчики, предлагаемые изменения, полные и публичные журналы. Для проверок остановки и ручного запуска нужен настоящий вход, локальный предпросмотр их не выполняет.

## 5. Включение правок

После проверки пробных результатов настроить BotPassword существующей согласованной учётной записи бота. Нужны редактирование существующих страниц и разрешения, позволяющие использовать её флаг бота. Детали сохранения и ошибок — в [API_SAFETY.md](API_SAFETY.md).

```bash
toolforge envvars create TOOLFORGE_BOT_USERNAME
toolforge envvars create TOOLFORGE_BOT_LOGIN
toolforge envvars create TOOLFORGE_BOT_PASSWORD
toolforge envvars create TOOLFORGE_USER_AGENT 'ruwiki-works/1.0 (https://github.com/sc113/ruwiki-works)'
```

Логин BotPassword имеет вид `BOT_ACCOUNT@PASSWORD_NAME`. После осознанного включения записи изменить `TOOLFORGE_WIKI_WRITE` на `true` через `toolforge envvars create TOOLFORGE_WIKI_WRITE true`, затем перезапустить сайт и задания:

```bash
toolforge webservice restart
toolforge jobs restart ruwiki-executor
toolforge jobs restart ruwiki-monitor
```

Для задач статей проверить «Автосохранение» в параметрах. Выполнить один ручной запуск и сверить реальные изменения, флаги bot/minor и описания правок в Википедии. До этой проверки полное соответствие окружению Toolforge не подтверждено.

## Обновление

Toolforge закрепляет за заданием конкретный digest. После смены тега старый образ может исчезнуть из реестра. Тогда при перезапуске контейнер останется в `ImagePullBackOff`, даже если до этого задание работало. Перезапуск с тем же digest проблему не решит.

1. До и после обновления выполнить на бастионе от имени инструмента `python3 deploy/check_images.py` из каталога исходников. Проверка сверяет четыре Deployment с `toolforge jobs images`. Код 1 означает, что требуется проверить привязки. Оставшийся без тега образ может быть ещё доступен по digest.
2. При изменениях только сайта собирать и обновлять только веб-образ. Сохранять параметры запуска, тома и проверки веб-сервиса.
3. Для фоновых заданий чередовать пары `workers` и `workers-reserve` с `workers-next` и `workers-reserve-next`. Собирать свободную пару, предварительно сверив её с Deployment и настройками резерва. Проверить совпадение ревизий исходников и доступность обоих образов.
4. Сохранить `toolforge jobs dump` и `worker-images.json` для отката. В копии описаний трёх непрерывных заданий изменить только поля `image` на новый основной образ с digest. Обновлять по одному через `toolforge jobs load --job ИМЯ ФАЙЛ`. Дождаться простоя исполнителя и сборщика карты перед их заменой. При замене исполнителя удерживать блокировки `execution` и `dispatcher` до завершения старого контейнера, затем освободить их для нового процесса. Обновить пару в `worker-images.json`. При изменении кода восстановления переустановить его на NFS.
5. Проверить готовность контейнеров, `/healthz/workers/monitor`, `/healthz/workers/executor`, свежесть сигналов, продвижение очереди и очередной опрос. При необходимости вернуть предыдущий образ из сохранённого описания задания, предварительно проверив его доступность.

Очередь и отчёты сохраняются в ToolsDB. Перед изменениями схемы делать резервную копию базы. `init-db` создаёт отсутствующие таблицы и недостающие индексы `runs`, но не меняет существующие колонки. При первом обновлении большой рабочей таблицы индексы можно добавить заранее одним `ALTER TABLE` с `ALGORITHM=INPLACE, LOCK=NONE`.

## Резервные снимки карты

Ежедневная сборка обновляет файл на NFS. Новый ConfigMap для каждой сборки или смены образа не требуется. При обновлении сайта сохранить подключённый резервный снимок.

После выкладки на бастионе выполнить `python3 deploy/archive_maps.py`. Команда показывает, на какие снимки ещё ссылаются шаблоны и контейнеры, включая старые ReplicaSet для отката. Во время простоя между обновлениями команда `python3 deploy/archive_maps.py --archive-unused` переносит только известные снимки без ссылок в закрытый каталог `~/.config/ruwiki-works/map-archive/`. Перед удалением проверяются копия, ссылки, UID и версия объекта. Другие ConfigMap не изменяются.

Для восстановления нужного снимка подставить его имя вместо `NAME` и выполнить `gzip -dc ~/.config/ruwiki-works/map-archive/NAME.json.gz | kubectl create -f -`. Для проверки без создания добавить к `kubectl create` параметр `--dry-run=server`.
