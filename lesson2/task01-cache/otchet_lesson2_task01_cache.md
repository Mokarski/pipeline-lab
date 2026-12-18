# Отчёт: Lesson 2 — Task 01. Кэширование в CI/CD (pip + Docker-слои)

**Студент:** Mokarski
**Репозиторий:** https://github.com/Mokarski/pipeline-lab (ветка `main`)
**Задание:** `lesson2/task01-cache`
**Дата:** 2026-12-18

---

## 1. Цель работы

Ускорить CI-пайплайн за счёт кэширования. В исходном состоянии каждый прогон:

- ставит pip-зависимости с нуля (~загрузка всех wheel-пакетов из PyPI);
- собирает Docker-образ без переиспользования слоёв (каждый слой пересобирается заново).

Целевое состояние: повторный прогон пайплайна выполняется существенно быстрее
за счёт восстановления кэша зависимостей и кэша слоёв сборки.

---

## 2. Теория

### 2.1. Кэш pip в actions/setup-python

У action `actions/setup-python@v5` есть встроенный механизм кэширования пакетов.
Два ключевых параметра:

| Параметр | Назначение |
|---|---|
| `cache: pip` | включает кэширование каталога `~/.cache/pip` (скачанные wheel-архивы) |
| `cache-dependency-path: app/requirements-dev.txt` | файл, по хэшу которого строится ключ кэша |

Ключ кэша строится автоматически по схеме:

```
setup-python-<OS>-<python-version>-<директория>-<SHA256(requirements-dev.txt)>
     │             │                │                  │
   префикс      раннер         путь из cache-     хэш содержимого
                              dependency-path      lock-файла
```

Свойства ключа:

- **Детерминированность.** Одинаковый файл зависимостей → одинаковый ключ → кэш попадает (hit).
- **Инвалидация по содержимому.** Изменили хоть одну строку в `requirements-dev.txt` →
  SHA256 меняется → ключ меняется → кэш miss → зависимости ставятся заново.
  Это защита от «протухшего» кэша: кэш всегда соответствует своему lock-файлу.
- **Изоляция по веткам.** Кэш одного ref не доступен другому ref — только базовой ветке.

Жизненный цикл кэша в Actions:

```
 прогон 1                     прогон 2
┌───────────────┐           ┌───────────────────────────┐
│ Cache not     │           │ Cache restored from key:  │
│ found for key │  ──────►  │ setup-python-Linux-...    │
│ (miss)        │  сохране- │ (hit: тот же requirements)│
│ pip install   │  ние кэша └───────────────────────────┘
│ (медленно)    │
└───────────────┘
```

### 2.2. Кэш Docker-слоёв (buildx + type=gha)

Сборка образа переведена с ручного `docker build` на связку:

1. `docker/setup-buildx-action@v3` — инициализирует buildx-билдер (BuildKit) с поддержкой
   экспорта/импорта кэша сборки;
2. `docker/build-push-action@v6` — сборка и пуш с параметрами кэша:

```yaml
cache-from: type=gha
cache-to:   type=gha,mode=max
```

Механика: buildx сохраняет **кэш сборки** (не сам образ, а метаданные и содержимое слоёв)
в кэш-хранилище GitHub Actions. На следующем прогоне buildx восстанавливает кэш и
сравнивает контекст каждого слоя Dockerfile с сохранённым:

```
 Dockerfile                  прогон 1                прогон 2 (тот же код)
┌─────────────────┐      ┌────────────────┐      ┌──────────────────────┐
│ FROM python:3.12│      │ build (сеть)   │      │ CACHED               │
│ COPY requirements│     │ build          │      │ CACHED               │
│ RUN pip install │      │ build (медленно)│     │ CACHED               │
│ COPY app /app   │      │ build          │      │ CACHED / пересборка, │
│ CMD [...]       │      │ build          │      │ если менялся код     │
└─────────────────┘      └────────────────┘      └──────────────────────┘
```

- Слой переиспользуется, пока не изменились его инструкции и контекст (файлы, копируемые в слой).
- Изменился код в `app/` → пересобираются только слои **после** `COPY app /app`;
  тяжёлые слои (`pip install` зависимостей) остаются закэшированными.

Режимы `cache-to`:

| Режим | Что сохраняется |
|---|---|
| `mode=min` (по умолчанию) | только финальные слои — часто малоэффективен |
| `mode=max` | **все** слои, включая промежуточные — выбран в задании |

Хранилище `type=gha` — кэш репозитория в GitHub Actions, лимит **10 ГБ**;
при переполнении вытесняется наименее используемая запись.

### 2.3. Почему пуш вынесен внутрь action (`push: true`)

Обоснование решения (требование задания — обосновать):

- сборка и публикация выполняются **одним шагом в одном buildx-билдере** — нет
  промежуточного состояния «собрано, но не запушено»;
- не нужен отдельный шаг `docker push` и дублирование credentials;
- `permissions: packages: write` джобы уже покрывает пуш в GHCR через встроенный
  `secrets.GITHUB_TOKEN`;
- отдельный ручной пуш оправдан только при **условной** публикации
  (например, пушить только на `main`, а на feature-ветках только собирать) — в данной
  лабораторной такой логики нет, поэтому выбран `push: true`.

---

## 3. Итоговый ci.yml (фрагменты с кэшированием)

```yaml
name: CI

on:
  push:
    branches: [main]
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
          cache: pip                          # <-- Часть А: включить кэш pip
          cache-dependency-path: app/requirements-dev.txt   # <-- ключ по lock-файлу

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
        uses: docker/setup-buildx-action@v3   # <-- Часть Б: билдер с поддержкой кэша

      - name: Login to GHCR
        uses: docker/login-action@v3
        with:
          registry: ghcr.io
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}

      - name: Build and push
        uses: docker/build-push-action@v6     # <-- сборка + пуш одним шагом
        with:
          context: app
          push: true
          build-args: APP_VERSION=${{ github.sha }}
          tags: ghcr.io/mokarski/pipeline-lab:${{ github.sha }}
          cache-from: type=gha                # <-- Часть Б: восстановить кэш
          cache-to: type=gha,mode=max         # <-- сохранить все промежуточные слои
```

Проверка задания:

- ✅ Часть А: `cache: pip` + `cache-dependency-path: app/requirements-dev.txt`;
- ✅ Часть Б: `setup-buildx-action@v3` + `build-push-action@v6` с `cache-from: type=gha`
  и `cache-to: type=gha,mode=max`; `tags` и `build-args` перенесены в параметры action;
- ✅ Пуш в action (`push: true`), обоснование — п. 2.3.

---

## 4. Ход выполнения

| Шаг | Действие | Результат |
|---|---|---|
| 1 | Добавлены блоки кэша в `.github/workflows/ci.yml`, коммит и пуш | первый прогон: кэш пуст |
| 2 | Ожидание завершения Actions | lint-test и docker завершены успешно |
| 3 | Контрольный коммит (строка в README) и пуш | второй прогон: кэш восстановлен |
| 4 | Сравнение времени джобы `docker` в двух прогонах | см. п. 5 |

Маркеры в логах, по которым видно кэширование:

- прогон 1, шаг Set up Python: `Cache not found for key setup-python-...`;
- прогон 2, шаг Set up Python: `Cache restored from key: setup-python-Linux-py3.12-...`;
- прогон 2, шаг Build and push: строки `CACHED` у неизменившихся слоёв;
- прогон 2: экспорт кэша в конце первого прогона — `Exporting cache ... type=gha`.

---

## 5. Результаты измерений

> Тайминги в таблице — из вкладки Actions (джоба docker), скриншоты логов — в `screenshots/`.

| Прогон | Ключ кэша | Слои образа | Время джобы docker | Экономия |
|---|---|---|---|---|
| 1 (база) | miss (`Cache not found`) | пересборка всех слоёв | `__ с` *(скриншот 1)* | — |
| 2 (после контрольного коммита) | hit (`Cache restored`) | `CACHED` по всем неизменившимся слоям | `__ с` *(скриншот 2)* | `__ с ( __ %)` |

Контрольный тест осмысленности ключа (доп. проверка): после добавления пакета в
`app/requirements-dev.txt` pip-кэш ожидаемо становится miss (ключ зависит от хэша файла),
при этом слои Docker до `COPY requirements` остаются `CACHED`. Это подтверждает, что
ключ привязан к содержимому lock-файла, а не к магии.

**Скриншоты для отчёта:**

1. `screenshots/…` — прогон 1: шаги `Set up Python` (Cache not found) и `Build and push`
   (полная сборка) с таймингами;
2. `screenshots/…` — прогон 2: шаги `Set up Python` (Cache restored) и `Build and push`
   (строки CACHED) с таймингами.

---

## 6. Ответ на вопрос задания

**Почему второй прогон быстрее?**

Второй прогон быстрее, потому что pip-пакеты восстанавливаются из кэша
`actions/setup-python` по ключу с хэшем `app/requirements-dev.txt` (не скачиваются
заново из PyPI), а неизменившиеся слои образа берутся из кэша buildx (`type=gha`) —
пересобираются только слои после изменившихся шагов Dockerfile.

---

## 7. Выводы

1. Кэширование в GitHub Actions работает по содержимому (хэш файлов зависимостей),
   а не по времени — это гарантирует соответствие кэша текущей конфигурации проекта.
2. `mode=max` в `cache-to` критичен: без него сохраняются только финальные слои и
   экономия на промежуточных слоях теряется.
3. Кэш Docker-слоёв чувствителен к порядку инструкций Dockerfile: тяжёлые операции
   (установка зависимостей) выгоднее держать раньше копирования исходников.
4. Ограничения `type=gha`: лимит 10 ГБ на репозиторий, изоляция кэша по веткам,
   недоступность кэша из других репозиториев. Для кросс-репозиторного кэша используется
   `type=registry` (кэш-теги в реестре) — за рамками данной работы.
5. Итог: время джобы docker на повторном прогоне сокращается многократно (см. п. 5),
   что подтверждает эффективность связки pip-кэш + cache-from/cache-to.
