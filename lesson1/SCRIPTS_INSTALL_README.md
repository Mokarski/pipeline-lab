# README — автоматизация лабораторной №1 (pipeline-lab)

Скрипт `run_lesson1_v3.py` поднимает стенд и проводит его через весь сценарий
лабораторной по SSH: локальные проверки → GitHub Actions (lint, test, build,
Trivy, push в GHCR) → настройка Artifactory (JCR) → pull через прокси → деплой.

## 1. Что нужно до запуска

| Требование | Детали |
|---|---|
| VM Debian 12 | доступ по SSH под `root`, свободно ≥ 3 ГБ RAM и ~26 ГБ диска |
| Docker + Compose | установлены на VM (шаг 0.0 проверяет) |
| GitHub PAT | токен со scopes `repo` и `write:packages` |
| Пакеты | репозиторий `pipeline-lab-students` (учебный), репо `pipeline-lab` на GitHub |
| JCR | поднимается скриптом из compose-файла стенда, UI на `:8082`, API на `:8081` |

> **Безопасность:** токен и пароли не должны попадать в логи и скриншоты.
> Скрипт маскирует секреты в выводе. Если токен всё же «утёк» (вставлен в чат,
> скриншот, лог) — отзовите его: GitHub → Settings → Developer settings →
> Tokens и выпустите новый.

## 2. Запуск

```bat
python run_lesson1_v3.py ^
  --host 10.128.3.76 ^
  --user root ^
  --password ПАРОЛЬ_ВМ ^
  --gh-login mokarski ^
  --gh-token ghp_ВАШ_ТОКЕН ^
  --jcr-password ПАРОЛЬ_JCR
```

Запускается с Windows-машины (где есть Paramiko). Все команды исполняются
на VM; консольный вывод дублируется в файл лога, по ходу снимаются скриншоты
терминала.

**Артефакты прогона:**

```
logs/lesson1_<дата_время>.log   — полный лог команд и вывода
screenshots/                    — снимки терминала по каждому шагу
```

## 3. Что делает скрипт по шагам

| Шаг | Что происходит | Ожидаемый результат |
|---|---|---|
| 0.0 | Проверка docker, git, python3, места на диске | OK |
| 0.1b | Проверка RAM (JCR нужно ≥ 2 ГБ) | OK |
| 0.2c | `docker compose up -d` стенда JCR | контейнеры `artifactory` + `artifactory-postgres` подняты |
| 0.2d | Ожидание UI JCR на :8082 (до 5 мин) | `HTTP 200` |
| 0.3 | git init / identity / commit / remote / push | репо на GitHub синхронизировано |
| 1.0 | Установка python3-venv/pip (если нет) | OK |
| 1a | venv + `ruff check` + `pytest` | `All checks passed!`, `3 passed` |
| 1b | Flask на :8000 + curl `/` и `/health` | `{"status":"ok"}` |
| 2 | Пишется `ci.yml` (lint+test), push, ожидание Actions | **success** |
| 3 | Добавляется джоба docker build, push, ожидание | **success** |
| 4a | Добавляется Trivy — **ожидаем failure** | **failure** (скриншот!) |
| 4b | `sed` меняет базовый образ на `python:3.12-slim`, push | **success** |
| 5 | Добавляется джоба push в GHCR, ожидание | **success** |
| 5b | РУЧНОЙ шаг: сменить видимость пакета на Public | см. §5 |
| 6.0–6.2 | Попытка настройки JCR по REST (Base URL, remote, virtual) | в JCR-фри вернёт «Pro-only» — см. §5 |
| 6.3 | `docker login` на :8081 + pull через `localhost:8081/docker/...` | образ скачан |
| 7 | `docker compose up` деплоя + curl на :8080 | `/` и `/health` отвечают |

## 4. Ручные шаги (без них сводка не станет полностью зелёной)

### 4.1. Шаг 5b — сделать пакет public

REST API GHCR не меняет видимость контейнерных пакетов:

1. GitHub → (аватар) → **Your packages** → `pipeline-lab`;
2. **Package settings** → **Change visibility** → **Public** → подтвердить.

### 4.2. Шаг 6 — настроить Artifactory через UI

В бесплатной редакции JCR REST-создание репозиториев недоступно
(`400: This REST API is available only in Artifactory Pro`), поэтому:

**a) Remote-репозиторий `docker-ghcr`:**
`http://10.128.3.76:8082` → Administration → Repositories → Add a Repository →
Remote Repository:

| Поле | Значение |
|---|---|
| Repository Key | `docker-ghcr` |
| URL | `https://ghcr.io` |
| User Name | `mokarski` |
| Password / Access Token | ваш GitHub PAT |
| Docker Settings | API Version V2; «Enable Token Authentication» — вкл.; «Block manifest v2 schema 1» — вкл. |
| Include Patterns | `**/*` |

**b) Virtual-репозиторий `docker`:**
Add a Repository → Virtual → Package Type **Docker** → Key: `docker` →
перенести `docker-ghcr` в Included Repositories → Create.
(Имя `docker` обязательно — его ожидает деплой.)

**c) Base URL:**
Administration → General Management → Settings → Base URL `http://10.128.3.76:8081` → Save.

## 5. Частые проблемы и решения

| Симптом | Причина | Что делать |
|---|---|---|
| `Expecting value` (JSONDecodeError) на шаге 6.0 | JCR отдаёт XML на `/api/system/configuration` | уже исправлено в v3: не-JSON не роняет шаг, печатается начало тела |
| `400 ... only in Artifactory Pro` на шаге 6 | бесплатная редакция без REST-администрирования | норма для JCR: создать репозитории в UI (§4.2) |
| `Repository 'docker' not found` при pull/деплое | virtual `docker` не создан | создать в UI, имя точно `docker` |
| `401` от ghcr.io при проверке curl'ом с `-u` | ghcr.io не принимает Basic на манифестах, нужен bearer | не баг: проверять `docker pull ghcr.io/mokarski/pipeline-lab:latest` |
| `Test` в форме remote падает | пакет приватный или токен без `read:packages` | сделать пакет Public (§4.1), проверить scopes токена |
| `denied` при pull из ghcr.io | токен отозван/не тот пакет | выпустить новый PAT с `write:packages`, сверить имя пакета |
| Actions «ожидали failure, получили success» на 4a | Dockerfile уже на свежем образе после прошлого прогона | вернуть `python:3.9-slim` (см. ниже) и перезапустить |
| «нет изменений» на 4b | фикс уже применён | норма при повторном прогоне без отката |

**Откат Dockerfile для повторного сценария 4a/4b:**

```bash
cd /home/root/pipeline-lab-students
sed -i 's/^FROM python:3\.[0-9]*-slim$/FROM python:3.9-slim/' app/Dockerfile
grep '^FROM' app/Dockerfile
git commit -am 'ci: вернуть старый базовый образ для демо Trivy'
git push origin main
```

## 6. Какие скриншоты нужны для отчёта

1. пустой репозиторий на GitHub после первого пуша;
2. зелёный прогон во вкладке **Actions**;
3. **упавший** прогон с отчётом Trivy и зелёный после фикса;
4. страница пакета в **GHCR** с тегами;
5. список репозиториев Artifactory (remote `docker-ghcr`, virtual `docker`);
6. вывод pull через `localhost:8081` и `curl :8080/health`.

Скрипт сам снимает терминал в `screenshots/`; скриншоты вкладки GitHub
(Actions, Packages) снимаются вручную из браузера.

## 7. Полезные команды для самопроверки

```bash
# список репозиториев JCR
curl -su admin:ПАРОЛЬ http://localhost:8081/artifactory/api/repositories

# pull через прокси
docker pull localhost:8081/docker/mokarski/pipeline-lab:latest

# деплой и проверка
cd /home/root/pipeline-lab-students && docker compose -f docker-compose.deploy.yml up -d
curl http://localhost:8080/
curl http://localhost:8080/health
```

## 8. Переменные запуска (полный список аргументов)

```
--host          IP VM (SSH)
--user          SSH-пользователь (root)
--password      SSH-пароль
--gh-login      логин GitHub
--gh-token      GitHub PAT (repo + write:packages)
--jcr-password  пароль admin Artifactory
```
