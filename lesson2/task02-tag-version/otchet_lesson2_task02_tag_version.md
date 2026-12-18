# Отчёт по заданию 2 (Lesson 2 Task02): Версия образа из git-тега

**Задание:** `lesson2/task02-tag-version` — научить пайплайн реагировать на релизные теги:
push тега `v1.2.3` должен давать образ с тегами `1.2.3` и `latest` в GHCR.

---

## 1. Цель

Связать версионирование docker-образа с релизной практикой git:

- каждый коммит пушится с тегом трассируемости `sha-<хэш>`;
- git-тег вида `v0.1.0` превращается в семверный тег образа `0.1.0` (без префикса `v`);
- `latest` указывает только на состояние ветки по умолчанию (main), а не на любой коммит или тег;
- `APP_VERSION` внутри образа совпадает с релизной версией, которую потом отдаёт `GET /`.

---

## 2. Теория

### 2.1 Триггер workflow по тегам

GitHub Actions различает два вида push-событий: по ветке (`branches: [main]`) и по тегу
(`tags: ['v*']`). Формат `on.push.tags` — это glob-маски:

```
        git push origin main ─────► прогон #1 (branches: [main])
                                        │ теги образа: sha-xxx, latest
                                        ▼
        git push origin v0.1.0 ────► прогон #2 (tags: ['v*'])
                                        │ теги образа: sha-xxx, 0.1.0
                                        ▼
```

Маска `v*` покрывает все релизные теги (`v0.1.0`, `v1.2.3`, `v2.0.0-rc1`) и не срабатывает
на произвольных тегах вроде `build-test`.

### 2.2 docker/metadata-action

metadata-action собирает список тегов образа декларативно — из git-контекста прогона,
по набору правил. Каждое правило либо даёт тег, либо пропускается:

```
┌──────────────────────────────┬───────────────────────┬─────────────────────┐
│ Правило                      │ Что даёт              │ Когда срабатывает   │
├──────────────────────────────┼───────────────────────┼─────────────────────┤
│ type=sha                     │ sha-<короткий хэш>    │ на каждый коммит    │
│ type=semver,pattern=         │ 0.1.0 (без «v»)       │ только на git-теге  │
│   {{version}}                │                       │ вида v<семвер>      │
│ type=raw,value=latest,       │ latest                │ enable-условие:     │
│   enable={{is_default_branch}}│                      │ только ветка main   │
└──────────────────────────────┴───────────────────────┴─────────────────────┘
```

Ключевой нюанс: `{{is_default_branch}}` возвращает `true` только для прогона **по ветке**.
В прогоне **по тегу** он всегда ложный, поэтому релизный прогон добавляет тег `0.1.0`,
но не перетирает `latest` — тот указывает на последний коммит main. Если тег стоит на
последнем коммите main, оба тега указывают на один и тот же образ:

```
        commit a6ef08b (main)          GHCR: ghcr.io/mokarski/pipeline-lab
        ──────┬─────────────           ┌──────────────────────────────┐
              │ прогон по main         │  latest      ──► a6ef08b     │
              │ прогон по тегу v0.1.0  │  0.1.0       ──► a6ef08b     │
              └────────────────────    │  sha-a6ef08b ──► a6ef08b     │
                                       └──────────────────────────────┘
```

### 2.3 APP_VERSION из git-контекста

В прогоне по тегу `github.ref_name` равен `v0.1.0`, а проверка задания требует, чтобы
приложение отвечало версией `0.1.0`. Префикс `v` снимается шеллом:

```
GITHUB_REF_NAME = "v0.1.0"  ──►  ${GITHUB_REF_NAME#v}  ──►  "0.1.0"  ──►  ARG APP_VERSION
```

Для прогона по main ref_name = `main` — получаем валидную «дев-версию».

### 2.4 Решение по пушу

Пуш выполняется внутри `build-push-action` через `push: true` — ручные
`docker tag` / `docker push` убраны. Обоснование: сборка и публикация идут одним шагом
в одном buildx-билдере, теги приходят из `steps.meta.outputs.tags` без рассинхронизации,
а permission `packages: write` уже выдан на уровне джобы. Отдельный ручной push оправдан
только когда публикацию нужно делать условно (например, только для main).

---

## 3. Итоговый workflow

```yaml
name: CI

on:
  push:
    branches: [main]
    tags: ['v*']              # <-- ВПИШИТЕ маску релизных тегов
  workflow_dispatch:

jobs:
  lint-test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.12'
          cache: pip
          cache-dependency-path: app/requirements-dev.txt

      - name: Install deps
        run: pip install -r app/requirements-dev.txt

      - name: Lint (ruff)
        run: ruff check app/

      - name: Tests (pytest)
        run: pytest app/tests -v

  docker:
    needs: lint-test
    runs-on: ubuntu-latest
    permissions:
      contents: read
      packages: write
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

      # Часть задания: metadata-action собирает теги образа
      - name: Docker meta
        id: meta
        uses: docker/metadata-action@v5
        with:
          images: ghcr.io/mokarski/pipeline-lab
          tags: |
            type=sha
            type=semver,pattern={{version}}
            type=raw,value=latest,enable={{is_default_branch}}

      # APP_VERSION: снимаем префикс "v" с имени git-тега
      - name: Resolve APP_VERSION
        id: ver
        run: echo "value=${GITHUB_REF_NAME#v}" >> "$GITHUB_OUTPUT"

      - name: Build and push
        uses: docker/build-push-action@v6
        with:
          context: app
          push: true
          build-args: APP_VERSION=${{ steps.ver.outputs.value }}
          tags: ${{ steps.meta.outputs.tags }}
          labels: ${{ steps.meta.outputs.labels }}
          cache-from: type=gha
          cache-to: type=gha,mode=max
```

---

## 4. Ход выполнения

| Шаг | Действие | Ожидаемый результат |
|-----|----------|---------------------|
| 1 | Обновить `.github/workflows/ci.yml` (секции `on.push.tags`, `Docker meta`, `Resolve APP_VERSION`, `Build and push`) | Файл изменён |
| 2 | `git commit -m 'ci: versioning from git tags via metadata-action' && git push origin main` | Прогон по main: теги `latest`, `sha-…` |
| 3 | `git tag v0.1.0 && git push origin v0.1.0` | Прогон по тегу: тег `0.1.0` |
| 4 | Проверить теги пакета в GHCR (Packages → pipeline-lab) | Три тега: `0.1.0`, `latest`, `sha-…` |
| 5 | `docker pull localhost:8081/docker/mokarski/pipeline-lab:0.1.0` | Образ скачан через Artifactory |
| 6 | `docker run -d --name demo-app -p 8080:8080 …:0.1.0` и `curl localhost:8080` | В ответе `version: 0.1.0` |

В логах прогонов видно, каким правилом собран какой тег:
в шаге **Docker meta** печатается список tags для текущего прогона — в прогоне по main
это `sha-…, latest`, в прогоне по тегу — `sha-…, 0.1.0` (без latest).

---

## 5. Проверка

```bash
docker pull localhost:8081/docker/mokarski/pipeline-lab:0.1.0

docker rm -f demo-app 2>/dev/null
docker run -d --name demo-app -p 8080:8080 \
  localhost:8081/docker/mokarski/pipeline-lab:0.1.0

sleep 2 && curl -s localhost:8080 && echo && curl -s localhost:8080/health
```

Ожидаемый вывод curl:

```
{"service":"demo-app","version":"0.1.0"}
{"status":"ok"}
```

> **Примечание.** Если curl показывает не ту версию — вероятнее всего, запущен старый
> контейнер: `docker inspect demo-app | grep APP_VERSION` должен показывать `0.1.0`.

---

## 6. Результаты

| Параметр | Значение |
|----------|----------|
| Git-тег | `v0.1.0` |
| Коммит | `__` |
| Теги образа в GHCR | `0.1.0`, `latest`, `sha-…` |
| Ответ `GET /` | `__` |

Скриншоты:
- [ ] список тегов пакета в GHCR (GitHub → Packages → pipeline-lab);
- [ ] вывод `curl localhost:8080` с версией из тега;
- [ ] лог прогона по тегу (шаг Docker meta со списком тегов).

---

## 7. Вывод (для отчёта)

*«metadata-action собирает список тегов образа декларативно из git-контекста: sha-тег
даёт трассируемость каждого коммита, semver — релизную версию без префикса v, а latest
благодаря условию `is_default_branch` указывает только на стабильную ветку и не
перетирается прегонами по тегам. Версия приложения при этом берётся из того же
git-тега (ref_name с отсечённым префиксом), поэтому артефакт в GHCR, его теги и
текущая версия сервиса всегда согласованы».*

Дополнительные наблюдения:
- маска `tags: ['v*']` защищает от запуска релизного прогона произвольными тегами;
- `{{version}}` в семверном правиле сам отсекает префикс `v` — второй раз его снимать
  нужно только для APP_VERSION;
- тегирование через metadata-action убирает целый класс ошибок ручного `docker tag`
  (забытый latest, опечатка в версии, рассинхронизация тегов между шагами).
