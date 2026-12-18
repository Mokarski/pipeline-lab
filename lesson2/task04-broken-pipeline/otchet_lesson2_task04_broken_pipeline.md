# Отчёт: Lesson 2 — Task 04. Починка сломанного пайплайна

**Студент:** Mokarski
**Репозиторий:** https://github.com/Mokarski/pipeline-lab (ветка `main`)
**Задание:** `lesson2/task04-broken-pipeline`
**Дата:** 2026-12-18

---

## 1. Цель работы

Отладка «наследованного» workflow (`broken.yml`) с тремя спрятанными
ошибками: научиться читать логи GitHub Actions и чинить пайплайн
итеративно — по одной ошибке за прогон.

---

## 2. Ход выполнения

Workflow фиксировался поэтапно: каждый коммит — одна ошибка, результат —
отдельный прогон. Всего шесть коммитов:

| # | Коммит | Состояние | Прогон | Результат |
|---|---|---|---|---|
| 1 | `dfbbc37` | broken.yml как есть | [50356390049] | **startup_failure** — прогона джоб нет |
| 2 | `07900bd` | + фикс отступа YAML | [50356448139] | failure: Build image |
| 3 | `3333f13` | + lowercase репозитория | [50356993581] | failure: Build image (та же ошибка) |
| 4 | `78491fd` | + GHCR login | [50357146926] | failure: Build image (до логина не дошло) |
| 5 | `0641791` | + полный lowercase env | [50357925959] | **success** |
| 6 | `e30ca02` | удаление broken.yml | — | репозиторий чист |

---

## 3. Три ошибки: что было → как исправили

### Ошибка 1 — невалидный YAML

**Симптом:** прогон создался, но со статусом `startup_failure` — ни одной
джобы, workflow красный в списке ещё до запуска. Причина: шаг `ruff check app`
получил отступ 8 пробелов вместо 6 и вложился внутрь предыдущего шага
(`pip install`), что ломает схему workflow.

**Фикс:** выравнивание на уровень остальных шагов:

```yaml
      - run: pip install -r app/requirements-dev.txt
      - run: ruff check app
```

Вывод: ошибка парсинга YAML видна в списке workflow до запуска джоб —
это первый индикатор при отладке чужого пайплайна.

### Ошибка 2 — uppercase в имени образа

**Симптом:** `ERROR: failed to build: invalid tag "ghcr.io/Mokarski/DEMO-APP:<sha>":
repository name must be lowercase` — docker отвергает тег на шаге Build image.

Ошибка оказалась **двухслойной**:
- литерал `DEMO-APP` в верхнем регистре (исправлено в `3333f13`);
- `ghcr.io/${{ github.repository_owner }}/...` — GitHub возвращает владельца
  как `Mokarski` (с большой буквы), что снова дало `must be lowercase`
  (см. прогоны 50356993581 и 50357146926).

**Фикс:** полный lowercase имени образа:

```yaml
env:
  IMAGE: ghcr.io/mokarski/demo-app
```

Вывод: `github.repository_owner` не гарантирует lowercase — при пушах в GHCR
нельзя строить имя образа напрямую из этого контекста; надёжный вариант —
приведение в run-шаге (`${GITHUB_REPOSITORY_OWNER,,}`) или захардкоженный
lowercase-литерал.

### Ошибка 3 — push без авторизации

**Симптом:** проявилась бы на финальном шаге Push image — `docker/build-push-action`
без предварительного логина в реестр (`denied: unauthenticated`).

**Фикс:** шаг логина перед сборкой:

```yaml
      - name: Login to GHCR
        uses: docker/login-action@v3
        with:
          registry: ghcr.io
          username: \${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}
```

Вывод: перед любым `docker push` (независимо от тулзы — build-push-action
или голый docker) обязательно логин с `secrets.GITHUB_TOKEN`, а workflow
должен иметь `permissions: packages: write`.

---

## 4. Итоговый зелёный прогон

```
Прогон 50357925959: success
  lint-test: success (ruff, pytest)
  docker:    success (Build image -> Trivy scan -> Push image)
```

Образ `ghcr.io/mokarski/demo-app:<sha>` собран, просканирован (по CRITICAL)
и запушен. После подтверждения broken.yml удалён из репозитория —
основной ci.yml не дублируется.

---

## 5. Выводы

1. Отладка workflow — итеративный процесс: логи Actions сообщают точную
   ошибку каждого слоя, но исправлять стоит по одной причине за раз,
   иначе трудно связать эффект с причиной.
2. Связка «GHCR требует lowercase, а `repository_owner` им не является» —
   типичная ловушка шаблонов; ловится только реальным прогоном.
3. Методика чтения ошибок подтверждена на практике: startup_failure →
   смотреть YAML; invalid tag → смотреть имя; denied → смотреть логин.

Ссылки на прогоны:
[50356390049] https://github.com/Mokarski/pipeline-lab/actions/runs/50356390049
[50356448139] https://github.com/Mokarski/pipeline-lab/actions/runs/50356448139
[50356993581] https://github.com/Mokarski/pipeline-lab/actions/runs/50356993581
[50357146926] https://github.com/Mokarski/pipeline-lab/actions/runs/50357146926
[50357925959] https://github.com/Mokarski/pipeline-lab/actions/runs/50357925959
