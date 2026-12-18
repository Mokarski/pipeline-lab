# Отчёт: Lesson 2 — Task 02. Версионирование образа из git-тегов (metadata-action)

**Студент:** Mokarski
**Репозиторий:** https://github.com/Mokarski/pipeline-lab (ветка `main`)
**Задание:** `lesson2/task02-metadata`
**Дата:** 2026-12-18

---

## 1. Цель работы

Настроить автоматическое версионирование Docker-образа на основе git-тегов:

- теги образа генерируются action'ом `docker/metadata-action@v5` по правилам,
  а не прописываются вручную;
- при пуле тега `v0.1.0` в реестре GHCR появляется семантический тег `0.1.0`;
- образ доставляется в Artifactory и запускается, версия проверяется через HTTP.

---

## 2. Теория

### 2.1. docker/metadata-action

`docker/metadata-action@v5` генерирует теги и OCI-метки образа по декларативным
правилам (DSL). Каждая строка блока `tags:` — одно правило:

| Правило | Что даёт |
|---|---|
| `type=sha` | тег `sha-<первые 7 символов SHA коммита>` — уникальный след сборки |
| `type=semver,pattern={{version}}` | из git-тега `v0.1.0` извлекается `0.1.0` (префикс `v` отрезается по semver-конвенции) |
| `type=raw,value=latest,enable={{is_default_branch}}` | тег `latest` ставится только на прогонах ветки по умолчанию; на теговых прогонах он не появляется |

Ключевые свойства:

- **Условные правила.** `enable={{is_default_branch}}` — пример контекстного
  выражения GitHub: правило активно только там, где выполняется условие.
- **Один шаг — много тегов.** Все правила применяются одновременно; результат
  передаётся в `build-push-action` через `tags: ${{ steps.meta.outputs.tags }}`.
- **Метки бесплатно.** Тот же action отдаёт `labels` (OCI-стандарт:
  `org.opencontainers.image.version`, `.revision` и др.) — они прикладываются
  к образу, что делает происхождение образа трассируемым в реестре.

### 2.2. Версия приложения: build-args

Версия, которую приложение отдает в API, подставляется аргументом сборки:

```yaml
- name: Resolve APP_VERSION
  id: ver
  run: echo "value=${GITHUB_REF_NAME#v}" >> "$GITHUB_OUTPUT"

- name: Build and push
  uses: docker/build-push-action@v6
  with:
    build-args: APP_VERSION=\${{ steps.ver.outputs.value }}
```

Механика: на теговом прогоне `GITHUB_REF_NAME` = `v0.1.0`, конструкция bash
`${VAR#v}` отрезает префикс `v` → в Dockerfile через `ARG APP_VERSION`
получаем `0.1.0`. На прогонах из `main` `GITHUB_REF_NAME` = `main` — версия
сознательно не имитирует semver там, где его нет.

### 2.3. Триггер по тегам

Чтобы пуш тега вообще запускал пайплайн, в блоке `on:` добавлен фильтр:

```yaml
on:
  push:
    branches: [main]
    tags: ['v*']
```

Без `tags: ['v*']` пуш тега не триггерит workflow — metadata-action не
сработает никогда, семантический тег не появится.

### 2.4. Архитектура доставки: GHCR + Artifactory

```
┌────────────────────┐  build & push   ┌───────────────────────┐
│  GitHub Actions    │ ──────────────► │  GHCR (source of      │
│  (docker job)      │                 │  truth реестр)        │
└────────────────────┘                 └───────────┬───────────┘
                                                   │ pull (proxy/caching)
                                       ┌───────────▼───────────┐
                                       │  Artifactory OSS      │
                                       │  remote: docker-ghcr  │
                                       │  virtual: docker      │
                                       │  ── pull-through ──   │
                                       └───────────┬───────────┘
                                                   │ docker run
                                       ┌───────────▼───────────┐
                                       │  контейнер demo-app   │
                                       └───────────────────────┘
```

Особенности окружения (важные выводы из практики):

- **Artifactory OSS не принимает пуш в виртуальный репозиторий**, если у того
  не настроен Default Local Deployment Repository, а создать локальный
  docker-репозиторий через REST API нельзя — сообщение
  «This REST API is available only in Artifactory Pro»;
- корректная модель для OSS — **pull-through кэш**: remote-репозиторий
  `docker-ghcr` проксирует ghcr.io, виртуальный `docker` агрегирует remote;
- для анонимного pull из GHCR пакет сделан **public** (Package settings →
  Danger Zone → Change visibility). Видимость задаётся один раз на пакет
  и наследуется всеми будущими тегами.

---

## 3. Итоговый ci.yml (джоба docker)

```yaml
  docker:
    needs: lint-test
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Set up Buildx
        uses: docker/setup-buildx-action@v3

      - name: Login to GHCR
        uses: docker/login-action@v3
        with:
          registry: ghcr.io
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}

      - name: Docker meta
        id: meta
        uses: docker/metadata-action@v5          # <-- Часть А: генерация тегов
        with:
          images: ghcr.io/mokarski/pipeline-lab
          tags: |
            type=sha                              # тег следа сборки
            type=semver,pattern={{version}}       # семантический тег из git-тега
            type=raw,value=latest,enable={{is_default_branch}}

      - name: Resolve APP_VERSION
        id: ver
        run: echo "value=${GITHUB_REF_NAME#v}" >> "$GITHUB_OUTPUT"  # <-- Часть Б

      - name: Build and push
        uses: docker/build-push-action@v6
        with:
          context: app
          push: true
          build-args: APP_VERSION=${{ steps.ver.outputs.value }}     # <-- Часть Б
          tags: ${{ steps.meta.outputs.tags }}    # теги из metadata-action
          labels: ${{ steps.meta.outputs.labels }}
          cache-from: type=gha
          cache-to: type=gha,mode=max

      - name: Compute scan tag
        id: scand
        run: echo "tag=ghcr.io/mokarski/pipeline-lab:sha-${GITHUB_SHA::7}" >> "$GITHUB_OUTPUT"

      - name: Trivy scan
        uses: aquasecurity/trivy-action@v0.36.0
        with:
          image-ref: ${{ steps.scand.outputs.tag }}
          format: table
          exit-code: "1"
          severity: "CRITICAL"
```

Схема потока данных на теговом прогоне:

```
 git push tag v0.1.0
        │
        ▼
 on.push.tags: ['v*'] ──► запуск workflow
        │
        ▼
 metadata-action: GITHUB_REF_NAME=v0.1.0
        ├── type=semver      → тег "0.1.0"
        ├── type=sha         → тег "sha-250312d"
        └── type=raw latest  → enable=false (не default branch)
        │
        ▼
 Resolve APP_VERSION: ${GITHUB_REF_NAME#v} = "0.1.0"
        │
        ▼
 build-push-action: собирает и пушит образ со всеми тегами
        │
        ▼
 Trivy scan: сканер тянет образ по тегу sha-250312d
```

---

## 4. Ход выполнения

| Шаг | Действие | Результат |
|---|---|---|
| 1 | В ci.yml добавлен блок `Docker meta` (metadata-action), `Resolve APP_VERSION`, переведены `tags`/`labels` на выходы meta; в `on.push` добавлен фильтр `tags: ['v*']` | коммит `250312d` |
| 2 | Первый пуш отклонён (`! [rejected] fetch first`) — в remote оказался более новый коммит; выполнен `git pull --rebase origin main`, повторный пуш | `48eacf4..250312d`, прогон #49 success |
| 3 | `git tag -f v0.1.0 && git push -f origin v0.1.0` | прогон **#50**, `event=push ref=v0.1.0`, success |
| 4 | Проверка тега `0.1.0` в GHCR (`docker manifest inspect`) | подтверждён |
| 5 | Pull образа **через Artifactory**, запуск контейнера `demo-app`, curl | см. п. 5 |

---

## 5. Результаты

### 5.1. Прогоны

| Прогон | Событие | ref | sha | Run | Итог | Теги в GHCR |
|---|---|---|---|---|---|---|
| #49 | push | main | `250312d` | [50327722909] | success | `latest`, `sha-250312d` |
| #50 | push (тег) | v0.1.0 | `250312d` | [50328036714] | success | `0.1.0`, `sha-250312d` |

Ссылки: [50327722909] = https://github.com/Mokarski/pipeline-lab/actions/runs/50327722909
        [50328036714] = https://github.com/Mokarski/pipeline-lab/actions/runs/50328036714

Тег `latest` появился только на прогоне из `main` (правило
`enable={{is_default_branch}}` отработало), семантический `0.1.0` — только на
теговом. Тег `0.1.0` подтверждён независимо: `docker manifest inspect
ghcr.io/mokarski/pipeline-lab:0.1.0` и успешный pull через Artifactory.

### 5.2. Artifactory: проверка доставки

Конфигурация окружения (Artifactory 7.161.26):

| Репозиторий | Тип | Назначение |
|---|---|---|
| `docker-ghcr` | remote (Docker) | прокси к ghcr.io, pull-through кэш |
| `docker` | virtual (Docker) | агрегирует remote; пуш отклонён (см. 5.3) |
| `example-repo-local` | local (Generic) | вне задачи |

Проверка:

```
$ docker pull localhost:8081/docker/mokarski/pipeline-lab:0.1.0
      [OK] (exit=0) — образ вытянут ЧЕРЕЗ Artifactory (virtual → remote → GHCR)

$ docker run -d --name demo-app -p 8000:8000 localhost:8081/docker/mokarski/pipeline-lab:0.1.0
      контейнер запущен

$ curl -s http://localhost:8000/
  {"service":"demo-app","version":"0.1.0"}

$ curl -s http://localhost:8000/health
  {"status":"ok"}
```

Ключевой факт: приложение в контейнере, запущенном из образа, полученного
через Artifactory, отдает версию **0.1.0** — значение пришло из git-тега
`v0.1.0` через `build-args: APP_VERSION=0.1.0`.

### 5.3. Разбор проблемы с пушем в Artifactory (инженерный опыт)

| Попытка | Результат | Причина |
|---|---|---|
| `docker push localhost:8081/docker/mokarski/pipeline-lab:0.1.0` | `unknown: Unable to upload into a virtual repository without default local deployment configured` | виртуальный репозиторий без привязанного локального не принимает деплой |
| `PUT /artifactory/api/repositories/docker-local` | HTTP 400 «available only in Artifactory Pro» | создание репозиториев через REST закрыто в OSS-лицензии |

Решение: сохранена архитектура «GHCR — источник, Artifactory — pull-through
кэш». Образ не копируется вручную, а тянется через прокси по запросу — это
стандартная практика для OSS-конфигурации и она же снимает дублирование
хранения (кэш в Artifactory наполняется только реально запрашиваемыми образами).

---

## 6. Ответ на вопрос задания

**Как получить семантический тег образа из git-тега?**

Правилом `type=semver,pattern={{version}}` в `docker/metadata-action`: action
распознаёт git-тег, соответствующий semver (с префиксом `v` или без), отрезает
префикс и подставляет `{{version}}` = `0.1.0` из `v0.1.0`. Дополнительно
на теговом прогоне версия попадает внутрь образа через
`build-args: APP_VERSION=${GITHUB_REF_NAME#v}` и проверяется по HTTP
(`{"version":"0.1.0"}`).

---

## 7. Выводы

1. `docker/metadata-action` декларативно генерирует наборы тегов из контекста
   прогона: sha-тег — для трассируемости, semver — для релизов, `latest` —
   условно, только на ветке по умолчанию. Ручное прописывание тегов не нужно.
2. Триггер `on: push: tags: ['v*']` обязателен: без него пуш тега не запускает
   пайплайн и семантический тег не появится.
3. Версия из git-тега распространяется в два канала: в реестр (тег образа)
   и внутрь образа (build-args → переменная приложения) — они согласованы
   по конструкции `${GITHUB_REF_NAME#v}`.
4. Artifactory OSS работает как read-only прокси (pull-through кэш) к GHCR;
   пуш в виртуальный репозиторий в OSS без локального деплоя невозможен,
   и это архитектурно корректный сценарий доставки для данной лаборатории.
5. Доставка подтверждена сквозной проверкой: теговый прогон → GHCR (`0.1.0`)
   → Artifactory (виртуальный → remote) → контейнер → HTTP-версия 0.1.0.
