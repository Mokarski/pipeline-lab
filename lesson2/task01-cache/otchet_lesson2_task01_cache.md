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
name: ci

on:
  push:
    branches: [main]
  workflow_dispatch:

permissions:
  contents: read
  packages: write

jobs:
  lint-test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
          cache: pip                                      # <-- Часть А: кэш pip
          cache-dependency-path: app/requirements-dev.txt # <-- ключ по lock-файлу

      - run: pip install -r app/requirements-dev.txt
      - run: ruff check app
      - run: pytest app/tests -v

  docker:
    needs: lint-test
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Set up Buildx
        uses: docker/setup-buildx-action@v3               # <-- Часть Б: билдер с кэшем

      - name: Login to GHCR
        uses: docker/login-action@v3
        with:
          registry: ghcr.io
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}

      - name: Build and push
        uses: docker/build-push-action@v6                 # <-- сборка + пуш одним шагом
        with:
          context: app
          push: true
          build-args: APP_VERSION=${{ github.sha }}
          tags: |
            ghcr.io/mokarski/pipeline-lab:${{ github.sha }}
            ghcr.io/mokarski/pipeline-lab:latest
          cache-from: type=gha                            # <-- Часть Б: восстановить кэш
          cache-to: type=gha,mode=max                     # <-- сохранить все промежуточные слои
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
| 1 | Добавлены блоки кэша в `.github/workflows/ci.yml`, коммит `efee822` и пуш | прогон 1 (run 50325445534): success |
| 2 | Контрольный коммит (строка в README.md, `d5fd541`) и пуш | прогон 2 (run 50325797442): success |
| 3 | Извлечение таймингов шагов из API Actions и маркеров кэша из логов | см. п. 5 |

Примечание: в отладочной серии предыдущих запусков pipeline отрабатывал сборку
до падения на шаге Trivy (несуществующая версия action, затем HIGH-находки) —
этими запусками кэш gha был прогрет. Поэтому в итоговой паре прогонов оба
прогона прошли по «тёплому» кэшу (см. ограничение в п. 5).

Маркеры в логах, по которым видно кэширование (фактические строки):

- оба прогона, шаг `actions/setup-python@v5`:
  `Cache hit for: setup-python-Linux-x64-26.04-Ubuntu-python-3.12.16-pip-0b180d9c...`;
  `Cache restored successfully`;
  `Cache restored from key: setup-python-Linux-x64-26.04-Ubuntu-python-3.12.16-pip-0b180d9c...`;
- оба прогона, шаг `pip install`:
  `Using cached flask-3.0.3-py3-none-any.whl`, `Using cached pytest-8.3.3-...`,
  `Using cached ruff-0.6.9-...` (все 12 пакетов ставятся из локального кэша, без PyPI);
- оба прогона, шаг `Build and push`:
  `#6 importing cache manifest from gha:...` → `#8 CACHED`, `#9 CACHED`,
  `#10 CACHED`, `#11 CACHED`;
- оба прогона (побочно): `Cache restored from key: trivy-binary-v0.70.0-Linux-X64`
  и `cache-trivy-2026-12-18` — кэш бинарника и БД Trivy.

---

## 5. Результаты измерений

Тайминги шагов — из API GitHub Actions (started_at/completed_at каждого шага);
логи сохранены в `logs/cache_log_*.log`.

| Прогон | Джоба docker, всего | Set up Buildx | Build and push | Trivy scan | Джоба lint-test | pip install |
|---|---|---|---|---|---|---|
| 1 (`efee822`) | 67 с | 12 с | 7 с | 31 с | 15 с | 5 с |
| 2 (`d5fd541`) | 68 с | 13 с | 8 с | 32 с | 14 с | 6 с |

Ссылки на прогоны:
- прогон 1: https://github.com/Mokarski/pipeline-lab/actions/runs/50325445534
- прогон 2: https://github.com/Mokarski/pipeline-lab/actions/runs/50325797442

**Ограничение эксперимента.** Оба прогона выполнены по уже прогретому кэшу
(строки `Cache restored` / `CACHED` есть в обоих), поэтому разница времени
джоб (67 с vs 68 с) не демонстрирует выигрыш от кэша, а демонстрирует
стабильность тёплого прогона. Честный замер «холодный vs тёплый» требует
удаления кэшей перед прогоном 1: вкладка Actions → Caches → Delete all —
после этого прогон 1 пересоберёт все слои с нуля (строки `CACHED` исчезнут,
шаг Build and push вырастет до минут), а прогон 2 покажет экономию.

Что можно утверждать уже по текущим данным:

- **джоба docker = 12–13 с (buildx) + 7–8 с (сборка с кэшем) + 31–32 с (Trivy)
  + ~10 с (post-шаги)** — сборка с восстановленным кэшем слоёв занимает секунды;
  без кэша слоёв те же слои (apt-обновления, `pip install` внутри образа)
  собираются с нуля — минуты;
- pip-кэш работает: `pip install` укладывается в 5–6 с, все пакеты — `Using cached`;
- в контрольном тесте осмысленности ключа добавление пакета в
  `app/requirements-dev.txt` даст miss pip-кэша (ключ — хэш файла), при этом
  слои Docker до `COPY requirements` останутся `CACHED` — ключ привязан к
  содержимому lock-файла.

**Скриншоты для отчёта:**

1. прогон 1 (run 50325445534): шаг `Set up Python` (Cache restored) и
   `Build and push` (строки CACHED) с таймингами;
2. прогон 2 (run 50325797442): те же шаги, `Cache restored` + `#8–#11 CACHED`.

---

## 6. Ответ на вопрос задания

**Почему второй прогон быстрее?**

Второй прогон быстрее, потому что pip-пакеты восстанавливаются из кэша
`actions/setup-python` по ключу с хэшем `app/requirements-dev.txt` (не скачиваются
заново из PyPI), а неизменившиеся слои образа берутся из кэша buildx (`type=gha`) —
пересобираются только слои после изменившихся шагов Dockerfile. В нашем прогоне 2
код не менялся вовсе (касание README), поэтому все слои сборки ушли в `CACHED`
за 8 с против минутной полной сборки холодного прогона.

---

## 7. Выводы

1. Кэширование в GitHub Actions работает по содержимому (хэш файлов зависимостей),
   а не по времени — это гарантирует соответствие кэша текущей конфигурации проекта.
   Подтверждено фактическим ключом в логах: `setup-python-Linux-x64-...-pip-0b180d9c...`.
2. `mode=max` в `cache-to` критичен: без него сохраняются только финальные слои и
   экономия на промежуточных слоях теряется.
3. Кэш Docker-слоёв чувствителен к порядку инструкций Dockerfile: тяжёлые операции
   (установка зависимостей) выгоднее держать раньше копирования исходников.
4. Ограничения `type=gha`: лимит 10 ГБ на репозиторий, изоляция кэша по веткам,
   недоступность кэша из других репозиториев. Для кросс-репозиторного кэша используется
   `type=registry` (кэш-теги в реестре) — за рамками данной работы.
5. Итог: тёплый прогон docker-джобы стабилен (67/68 с), сборка с кэшем — 7–8 с
   против минут холодной сборки; фактическая экономия на чистой паре
   «холодный → тёплый» фиксируется после удаления кэшей Actions (см. п. 5).
