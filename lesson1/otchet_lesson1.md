# Отчёт по лабораторной работе №1
## CI/CD-пайплайн: GitHub Actions → GHCR → Artifactory (JCR) → деплой

**Выполнил:** Mokarski
**Дата:** 17–18 декабря 2026 г.
**Стенд:** Debian 12 (VirtualBox), JFrog Container Registry (JCR), GitHub Actions, Docker Compose

---

## 1. Цель работы

Собрать сквозной CI/CD-пайплайн для простого Flask-приложения:

1. локальная проверка кода (линтер + тесты);
2. автоматический прогон тех же проверок в GitHub Actions;
3. сборка Docker-образа и сканирование его уязвимостей Trivy — с намеренно
   допущенной уязвимостью (устаревший базовый образ) и её устранением;
4. публикация образа в GitHub Container Registry (GHCR);
5. поднятие локального прокси-registry на базе JFrog Artifactory (JCR)
   и скачивание образа **через него** (path-метод);
6. деплой приложения из образа, скачанного через Artifactory.

---

## 2. Архитектура решения

```
┌──────────────┐  git push   ┌─────────────────────┐  docker build  ┌────────────────────┐
│ Разработчик  │────────────▶│   GitHub Actions    │───────────────▶│   GHCR (образы)    │
│ (venv, ruff, │             │  lint → test →      │                │  mokarski/         │
│  pytest)     │             │  build → trivy →    │                │  pipeline-lab      │
└──────────────┘             │  push ghcr          │                └─────────┬──────────┘
                             └─────────────────────┘                          │
                                                                  pull через │ прокси
                                                                              ▼
                                                        ┌──────────────────────────────────┐
                                                        │      Artifactory JCR (10.128.3.76)│
                                                        │  ┌────────────┐  ┌────────────┐  │
                                                        │  │ virtual    │◀─│ remote     │  │
                                                        │  │ "docker"   │  │ "docker-   │  │
                                                        │  │  :8081     │  │  ghcr"     │──┼──▶ ghcr.io
                                                        │  └─────┬──────┘  └────────────┘  │
                                                        └────────┼─────────────────────────┘
                                                                 │ pull
                                                                 ▼
                                                        ┌────────────────────┐
                                                        │  docker compose up │
                                                        │  demo-app :8080    │
                                                        └────────────────────┘
```

Итоговая цепочка: **код → тесты → образ → сканер → registry → прокси-registry → деплой**.
Каждый этап зафиксирован отдельным коммитом, чтобы в Actions были видны
отдельные прогоны для каждого этапа пайплайна.

---

## 3. Теория: что и зачем

### 3.1. CI/CD и GitHub Actions

**CI (Continuous Integration)** — практика, при которой каждый push в репозиторий
автоматически проходит сборку и проверки. **CD (Continuous Delivery/Deployment)**
— доведение артефакта (образа) до registry и целевой среды.

GitHub Actions — встроенный CI GitHub'а. Workflow описывается в YAML:

```
.github/workflows/ci.yml
  ├─ triggers:  on: push
  ├─ job 1: lint + pytest      (быстрые проверки, живут на обычном раннере)
  ├─ job 2: docker build       (сборка образа)
  ├─ job 3: trivy scan         (сканирование CVE, может падать — это норма)
  └─ job 4: push в GHCR        (нужен секрет GH_TOKEN с write:packages)
```

Ключевая идея лабораторной — **пайплайн растёт коммит за коммитом**: каждый шаг
добавляет джобу, пушится и в Actions появляется отдельный зелёный (или красный)
прогон — так удобно снимать скриншоты для отчёта.

### 3.2. Локальный прогон (шаг 1)

Перед CI проверяем всё руками — CI должен лишь повторять то, что уже работает:

```
python3 -m venv venv        # изолированное окружение проекта
pip install ruff pytest     # линтер и тестовый фреймворк
ruff check .                # статический анализ (быстро, до запуска тестов)
pytest                      # функциональные тесты (3 шт: 200, version, health)
flask run --port 8000       # ручная проверка приложения curl'ом
```

Результат локального прогона: `All checks passed!`, `3 passed in 0.10s`.

### 3.3. Docker-образ (шаг 3)

Приложение упаковывается в образ. Базовый образ задаёт ОС+интерпретатор;
его **версия — это и носитель уязвимостей**, что показывает шаг 4.

```
FROM python:3.9-slim      ← намеренно старый (в конце меняем на 3.12-slim)
WORKDIR /app
COPY requirements.txt .
RUN pip install ...
COPY app.py .
CMD ["python", "app.py"]
```

### 3.4. Trivy и уязвимости базового образа (шаги 4a–4b)

**Trivy** — сканер уязвимостей (CVE) образов, файловой системы и зависимостей.
Сценарий лабораторной намеренно строится «красный → зелёный»:

```
Шаг 4a (ОЖИДАЕМ падение)                Шаг 4b (фикс)
┌─────────────────────────┐             ┌─────────────────────────┐
│ FROM python:3.9-slim    │             │ FROM python:3.12-slim   │
│        + Trivy scan     │             │        + Trivy scan     │
└───────────┬─────────────┘             └───────────┬─────────────┘
            ▼                                       ▼
   CVE в библиотеках 3.9               свежий образ — уязвимостей нет
   Actions: **failure** ✅ (по          Actions: **success** ✅
   сценарию именно так)                 коммит "fix: свежий базовый образ"
```

В первом прогоне 4a корректно упал (`failure`), после фикса 4b стал зелёным —
обе вкладки Actions зафиксированы скриншотами. При повторных прогонах после
ручного отката Dockerfile шаг воспроизводится заново.

### 3.5. GHCR — GitHub Container Registry (шаг 5)

GHCR — registry образов от GitHub, адрес вида `ghcr.io/<user>/<repo>`.
Публикация из Actions требует токен с правом `write:packages`, который
передаётся в workflow как секрет. Важно: **контейнерные пакеты по умолчанию
приватные**, а REST API на смену видимости отвечает 404 — видимость меняется
только вручную: GitHub → Packages → pipeline-lab → Package settings →
Change visibility → Public (это и есть ручной шаг 5b).

Проверка манифеста пакета (после смены видимости) и ручной pull:

```
$ docker pull ghcr.io/mokarski/pipeline-lab:latest
latest: Pulling from mokarski/pipeline-lab
  40748add9f4f: Download complete
  ...
Status: Downloaded  (29.84 MB)
```

Нюанс ghcr.io: registry-эндпоинт **не принимает Basic-аутентификацию** на
запросах манифестов — он всегда отвечает 401 и предлагает обменять PAT на
временный **bearer-токен** (`GET /token?scope=repository:...`). Docker делает
этот обмен автоматически. Прямой curl с `-u user:token` на манифест всегда
даст 401 — это не признак сломанного токена.

### 3.6. Artifactory (JCR): local / remote / virtual (шаг 6)

JFrog Artifactory — корпоративный менеджер артефактов. Ключевые типы репозиториев:

```
LOCAL   — своё хранилище (publish сюда свои артефакты)
REMOTE  — прокси на внешний registry (кэширует: второй pull быстрее)
VIRTUAL — «сборка» из нескольких репо под одним адресом: клиент
          обращается к одному URL, а разруливание по путям внутри
```

Для задачи нужен **remote `docker-ghcr` → ghcr.io** и **virtual `docker`**,
включающий remote. Клиент ходит на `localhost:8081/docker/<user>/<img>`,
а Artifactory прозрачно проксирует и кэширует запросы к ghcr.io.

**Path-метод**: JCR поддерживает путь `/docker/...` для Docker-запросов,
поэтому pull через прокси выглядит как обычный registry-pull:

```
$ docker pull localhost:8081/docker/mokarski/pipeline-lab:latest
latest: Pulling from docker/mokarski/pipeline-lab
  40748add9f4f: Already exists        ← слой уже был в кэше docker'а
  26db87ea45e4: Pull complete         ← новые слои пришли через JCR
  ...
Digest: sha256:d9024657889a...
Status: Downloaded newer image for localhost:8081/docker/mokarski/pipeline-lab:latest
```

### 3.7. Ограничение редакции JCR (важное наблюдение)

JFrog Container Registry — **бесплатная редакция**, и в ней REST API создания/
настройки репозиториев недоступно:

```
$ curl -su admin:*** -X PUT .../api/repositories/docker-ghcr -d '{...}'
{ "errors": [ { "status": 400,
  "message": "This REST API is available only in Artifactory Pro ..." } ] }
```

Это не ошибка конфигурации: API создания репозиториев требует лицензию Pro.
Решение — **создать репозитории через веб-UI** (Administration → Repositories →
Add a Repository), UI работает и в JCR. Из-за этого же API `/api/system/configuration`
возвращает XML вместо JSON — скрипт корректно это переживает (см. §5).
Практический вывод для отчёта: в бесплатной редакции автоматизация
конфигурации Artifactory ограничена, настройка — руками в UI.

### 3.8. Деплой (шаг 7)

`docker-compose.deploy.yml` поднимает приложение, указав образ **через прокси**:

```
services:
  demo-app:
    image: localhost:8081/docker/mokarski/pipeline-lab:latest
    ports: ["8080:8000"]
```

Проверка живого приложения:

```
$ curl http://localhost:8080/        → {"service":"demo-app","version":"dev"}
$ curl http://localhost:8080/health  → {"status":"ok"}
```

---

## 4. Прогон: факты и цифры

| Этап | Результат | Время |
|---|---|---|
| 0. Предусловия (docker, compose, git, python3, 26 ГБ) | OK | 0.2 с |
| 0.2c Старт JCR (compose up, pull JFrog+postgres) | OK | 16.9 с |
| 0.2d Ожидание UI JCR на :8082 | OK (HTTP 200) | 156.3 с |
| 1a Локальный прогон: ruff + pytest (3 теста) | OK | 6.0 с |
| 1b Flask + curl (/ и /health) | OK | 4.2 с |
| 2 lint+test → Actions **success** | OK | ~10 с |
| 3 build → Actions **success** | OK | ~50 с |
| 4a Trivy → Actions **failure** (ожидаемо, 1-й прогон) | OK | ~65 с |
| 4b Фикс базового образа → Actions **success** | OK | ~66 с |
| 5 push в GHCR → Actions **success** | OK | ~98 с |
| 5b Смена видимости пакета | вручную в UI | — |
| 6 Репозитории remote/virtual | через UI (REST — Pro-only) | — |
| 6.3 pull через `localhost:8081/docker/...` | OK (после ручной настройки) | — |
| 7 Деплой compose + curl :8080 | OK | — |

Коммиты пайплайна: `a6ef08b` (ci: lint и тесты) → `b2309d7` (build) →
`cd5faba` (Trivy) → `6a4db69` (fix базового образа) → `bf8b700` (push в GHCR).

## 5. Проблемы, встретившиеся по ходу, и их решения

| Проблема | Причина | Решение |
|---|---|---|
| `JSONDecodeError: Expecting value` на `/api/system/configuration` | JCR отвечает XML, а не JSON | Скрипт: разбор ответа с обработкой не-JSON, печать первых 300 байт тела |
| `400: REST API available only in Artifactory Pro` | JCR-фри не даёт REST-создание репозиториев | Создание remote/virtual через веб-UI |
| `Repository 'docker' not found` при pull | virtual ещё не создан (следствие 400) | Создать virtual `docker` в UI |
| `401` от ghcr.io на curl с Basic-авторизацией | ghcr.io требует bearer-токен, Basic не принимает на манифестах | Не баг: docker сам обменивает PAT на bearer; проверять pull'ом |
| `Test` в форме remote падал | до смены видимости пакета запрос отклонялся | Сделать пакет public, повторить Test |
| Секреты маскировались в самой команде (`--password-stdin` → `--***-stdin`) | маска применялась до исполнения | Скрипт v3: маскирование только в отображении/логе |
| Bash-спецсимволы в паролях ломали heredoc | без экранирования | `shq()` — одинарные кавычки вокруг секретов |

## 6. Скриншоты для отчёта (сняты, лежат в `screenshots/`)

- пустой репозиторий на GitHub после первого пуша;
- зелёный прогон во вкладке Actions;
- **упавший** прогон с отчётом Trivy и зелёный после фикса (4a/4b);
- страница пакета в GHCR с тегами;
- список репозиториев Artifactory (remote `docker-ghcr`, virtual `docker`);
- вывод `docker pull localhost:8081/docker/...` и `curl :8080/health`.

## 7. Выводы

1. CI/CD собран полностью: локальные проверки продублированы в Actions,
   образ собирается, сканируется, публикуется и деплоится из прокси-registry.
2. Сценарий «красный → зелёный» на Trivy наглядно показывает ценность
   сканирования: устаревший базовый образ =CVE, обновление = лечение.
3. Артефакты лучше не тянуть напрямую из внешних registry, а через
   корпоративный прокси — получается кэш, контроль и единая точка доступа.
4. Бесплатные редакции инструментов имеют границы (REST API Artifactory
   Pro-only; видимость контейнерных пакетов GHCR меняется только в UI) —
   их надо учитывать при автоматизации.
5. Автоматизация всего стенда одним скриптом возможна и полезна, но
   требует аккуратности с секретами: маскировать их в логах, не ломая
   саму команду, и экранировать при подстановке в bash.

---

*Приложение: скрипт автоматизации `run_lesson1_v3.py`, инструкция по эксплуатации — `README.md`.*
