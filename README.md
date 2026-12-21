# 🚀 Лабораторная: сквозной пайплайн — от коммита до деплоя

![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-pipeline-2088FF?logo=githubactions&logoColor=white)
![GHCR](https://img.shields.io/badge/Registry-GHCR-24292F?logo=github&logoColor=white)
![Trivy](https://img.shields.io/badge/Security-Trivy-00A86B)
![Docker Compose](https://img.shields.io/badge/Docker-compose-2496ED?logo=docker&logoColor=white)
![JFrog Artifactory](https://img.shields.io/badge/JFrog-Artifactory%20JCR-00A86B?logo=jfrog&logoColor=white)
![Kubernetes](https://img.shields.io/badge/Kubernetes-нет%20по%20замыслу-lightgrey)

**Что делаем:** связываем всё, что изучили раньше (Git, Docker,
CI/CD, Artifactory), в одну рабочую цепочку и добавляем к ней
сканирование уязвимостей:

```
git push
   │
   ▼
GitHub Actions: lint → test → build → Trivy → push в GHCR
   │
   ▼
Artifactory (кэширует GHCR, staging → release)
   │
   ▼
docker compose pull → up → smoke-проверка
```

Без Kubernetes: деплоим локально через docker compose.

## 📑 Содержание

1. [О проекте](#о-проекте)
2. [Как работать](#как-работать)
3. [Подготовка](#подготовка)
4. [Карта заданий](#карта-заданий)
5. [Отчёты и результаты работы](#-отчёты-и-результаты-работы)
6. [Оценка](#оценка)
7. [Про Jenkins](#про-jenkins)
8. [Что сдаём](#-что-сдаём)
9. [Что есть в этом репозитории](#что-есть-в-этом-репозитории)

---

## О проекте

Лабораторная состоит из двух занятий:

- **Занятие 1** — подъём стенда и первая сборка всей цепочки под руководством
  преподавателя: SSH на виртуальную машину, Docker + Compose, запуск локального
  Artifactory (JCR), первый прогон CI-пайплайна на GitHub Actions.
- **Занятие 2** — восемь самостоятельных заданий (`task01`…`task08`), которые
  по шагам прокачивают пайплайн: кэширование, версионирование, триаж уязвимостей,
  починка сломанного пайплайна, smoke-тесты, promotion, rollback и полный цикл.

Каждое занятие и каждое задание закрыты отчётом — все отчёты собраны
в разделе [«Отчёты и результаты работы»](#-отчёты-и-результаты-работы).

## Как работать

1. **Занятие 1** — папка `lesson1/`. Занятие вместе с преподавателем:
   он показывает шаг на экране, вы повторяете у себя. К концу
   занятия у каждого должна работать вся цепочка.
2. **Занятие 2** — папка `lesson2/`, задания `task01`…`task08` по порядку.
   Выполняете самостоятельно; после каждого блока преподаватель
   показывает эталонное решение и разбирает типичные ошибки.
3. В заданиях встречаются пропуски `____` и пометки `<ВПИШИТЕ ...>` —
   подставьте свои значения.
4. `templates/` — заготовки и сломанный workflow для задания 4.
5. В конце каждого README — что сдать в отчёт.
6. `slides.html` — презентация с теорией и схемой пайплайна
   (открыть в браузере).

## Подготовка

Нужно заранее:

- аккаунт на GitHub и персональный токен (classic) с правами
  `read:packages`, `write:packages` — создаём на занятии 1, шаг 0;
- Docker (Docker Desktop или colima);
- Python 3.10+ и `make`-подобный терминал;
- jfrog CLI — настроен ещё в artifactory-lab (`jf c show`).

## Карта заданий

| Папка | Тема | Баллы |
|---|---|---|
| `task01-cache` | Кэширование в CI/CD (pip + Docker-слои) | 2 |
| `task02-tag-version` | Версионирование тегов образа | 2 |
| `task03-trivyignore` | Триаж уязвимостей образа (Trivy) | 4 |
| `task04-broken-pipeline` | Починка сломанного пайплайна | 5 |
| `task05-smoke-test` | Smoke-проверка после деплоя | 6 |
| `task06-promotion` | Контейнерный реестр (JCR) и деплой из него | 7 |
| `task07-rollback` | Откат на предыдущую версию | 8 |
| `task08-full-cycle` | Полный цикл: от коммита до прод-деплоя | 9 |

Lesson 1 и Lesson 2 выполнены полностью — **10 баллов**.

---

## 📚 Отчёты и результаты работы

Все результаты прохождения курса собраны в репозитории. Сводный отчёт —
в корне (PDF), отчёты по отдельным заданиям — в папках (Markdown).

### Сводный отчёт (PDF)


-  📕  [ЛАБОРАТОРНАЯ РАБОТА _уроки_1_и_2_pipeline_lab.pdf](ЛАБОРАТОРНАЯ%20РАБОТА%20_уроки_1_и_2_pipeline_lab.pdf)  —

  итоговый отчёт по занятиям 1–2 / заданиям 01–08: теория, схемы, артефакты,
  скриншоты всех ключевых шагов пайплайна.

### Отчёт по занятию 1

| Документ | Содержимое |
|---|---|
| [lesson1/otchet_lesson1.md](lesson1/otchet_lesson1.md) | Отчёт по занятию 1: стенд, подготовка сервера, первый прогон пайплайна |
| [lesson1/SCRIPTS_INSTALL_README.md](lesson1/SCRIPTS_INSTALL_README.md) | Автоматизация занятия 1: запуск стенда и сценарий по SSH (`run_lesson1_v3.py`) |

### Отчёты по занятию 2 — по каждому заданию

| Задание | Тема отчёта | Файл |
|---|---|---|
| `task01-cache` | Кэширование в CI/CD (pip + Docker-слои) | [отчёт](lesson2/task01-cache/otchet_lesson2_task01_cache.md) |
| `task02-tag-version` | Версионирование тегов образа | [отчёт](lesson2/task02-tag-version/otchet_lesson2_task02_tag_version.md) |
| `task03-trivyignore` | Триаж и уязвимости образа (Trivy) | [отчёт](lesson2/task03-trivyignore/otchet_lesson2_task03_trivyignore.md) |
| `task04-broken-pipeline` | Сломанный пайплайн и его починка | [отчёт](lesson2/task04-broken-pipeline/otchet_lesson2_task04_broken_pipeline.md) |
| `task05-smoke-test` | Smoke-проверка после деплоя | [отчёт](lesson2/task05-smoke-test/otchet_lesson2_task05_smoke_test.md) |
| `task06-promotion` | Контейнерный реестр (JCR) и деплой из него | [отчёт](lesson2/task06-promotion/otchet_lesson2_task06_promotion.md) |
| `task07-rollback` | Откат на предыдущую версию | [отчёт](lesson2/task07-rollback/otchet_lesson2_task07_rollback.md) |
| `task08-full-cycle` | Полный цикл пайплайна | [отчёт](lesson2/task08-full-cycle/otchet_lesson2_task08_fullcycle.md) |

### Скриншоты

Папка [`screenshots/`](screenshots/) — снимки ключевых шагов всех занятий:
артефакты Artifactory, пакеты, активность пайплайна, диаграммы последовательности
и поэтапные скриншоты CI-заданий (`step_01_…` — `step_04_…`).

---

## Оценка

| Задание (lesson 2) | Баллы |
|---|---|
| 1 и 2 | 2 |
| 3 | 4 |
| 4 | 5 |
| 5 | 6 |
| 6 | 7 |
| 7 | 8 |
| 8 | 9 |

Lesson 1 и Lesson 2 выполнены полностью — **10**.

## Про Jenkins

В пайплайне используем GitHub Actions. Аналог того же пайплайна
на Jenkins лежит в `jenkins-demo/` — преподаватель кратко покажет
его в конце занятия 1. Подробно Jenkins разбираем отдельно —
**на семинаре наставника**.

## ✍️ Что сдаём

Один отчёт: по занятию 1 — скриншоты из шагов ([отчёт](lesson1/otchet_lesson1.md)),
по занятию 2 — артефакты из каждого задания (см. раздел «В отчёт» в каждом README).

Отчёты по всем заданиям уже собраны в репозитории — см.
[«Отчёты и результаты работы»](#-отчёты-и-результаты-работы).

## Что есть в этом репозитории

| Путь | Что лежит |
|---|---|
| `lesson1/` | Материалы занятия 1: автоматизация (`run_lesson1_v3.py`, `prepare_server.py`, `check_system.py`), [отчёт](lesson1/otchet_lesson1.md), [инструкция по установке](lesson1/SCRIPTS_INSTALL_README.md) |
| `lesson2/task01`…`task08` | Восемь заданий: в каждой папке `README.md`, скрипт автоматизации `taskXX.py` и [отчёт](#-отчёты-и-результаты-работы) |
| `templates/` | Заготовки и сломанный workflow для задания 4 |
| `jenkins-demo/` | Аналог пайплайна на Jenkins (демонстрация) |
| `.github/workflows/` | CI-пайплайны GitHub Actions |
| `app/`, `Dockerfile`, `docker-compose*.yml` | Приложение и его развёртывание |
| `slides.html` | Презентация с теорией и схемой пайплайна |
| `screenshots/` | Скриншоты всех шагов лабораторных |
| [`ЛАБОРАТОРНАЯ РАБОТА_уроки_1_и_2_pipeline_lab.pdf`](ЛАБОРАТОРНАЯ%20РАБОТА_уроки_1_и_2_pipeline_lab.pdf) | Сводный PDF-отчёт по обоим занятиям |

Родственная лабораторная: менеджер артефактов JFrog Artifactory
отдельно разбираемся в репозитории
[IPR2026-artifactory-lab-students](https://github.com/Mokarski/IPR2026-artifactory-lab-students) —
этот пайплайн на неё опирается.
