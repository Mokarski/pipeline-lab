#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""task04.py — Lesson2 Task04: починить сломанный пайплайн (broken.yml).

Шаги:
  1. Взять templates/ci-broken.yml из репо курса (локально или raw с GitHub) ->
     положить в .github/workflows/broken.yml -> пуш
  2. Цикл: ждём результат, классифицируем ошибку, применяем патч, пушим (до 6 итераций)
  3. После зелёного прогона — удалить broken.yml и запушить удаление
"""
import sys
import common as C

BROKEN_URL = ("https://raw.githubusercontent.com/Mokarski/pipeline-lab/main/"
              "lesson2/task04-broken-pipeline/templates/ci-broken.yml")


def classify(msg):
    m = msg.lower()
    if "invalid workflow file" in m or "workflow validation" in m or "parsing" in m or "yaml" in m:
        return "yaml"
    if "invalid reference format" in m:
        return "lower"
    if "denied" in m or "unauthenticated" in m or "unauthorized" in m:
        return "login"
    return "unknown"


def get_error(lab, sha, run_id):
    # 1) невалидный workflow виден в check-runs (до запуска джоб)
    st, data = C.gh_api("/repos/%s/%s/commits/%s/check-runs" % (lab.c.owner, lab.c.repo, sha),
                        lab.c.token)
    for cr in data.get("check_runs", []):
        o = cr.get("output", {}) or {}
        title = (o.get("title") or "").lower()
        summary = (o.get("summary") or "")
        if "invalid workflow" in title or "invalid workflow" in summary.lower():
            return "yaml", summary[:600]
    # 2) обычная ошибка — из лога джобы
    jobs = C.run_jobs(lab.c.token, lab.c.owner, lab.c.repo, run_id)
    tail = ""
    for name, secs, jid in jobs:
        st, log = C.fetch_job_log(lab.c.token, lab.c.owner, lab.c.repo, jid)
        if st != 200:
            continue
        for line in reversed(log.splitlines()):
            if "error" in line.lower() or "denied" in line.lower():
                tail = "job '%s': %s" % (name, line.strip()[:220])
                break
        if tail:
            break
    if not tail:
        for name, secs, jid in jobs:
            st, log = C.fetch_job_log(lab.c.token, lab.c.owner, lab.c.repo, jid)
            if st == 200:
                tail = "job '%s': %s" % (name, log.strip().splitlines()[-1][:220] if log.strip() else "(лог пуст)")
                break
    return classify(tail), tail


def main():
    ap = C.build_argparser("Lesson2 Task04: починка сломанного пайплайна")
    args = ap.parse_args()
    r, ctx = C.connect(args, "task04")
    lab = C.Lab(r, ctx)

    st, data = C.gh_api("/user", ctx.token)
    if st != 200:
        print("\n[X] Токен не принят GitHub API (HTTP %s)" % st)
        return C.finish(ctx.results, ctx.log_file)
    print("    Токен работает: %s" % data.get("login"), flush=True)

    already = r.run("test -f %s/.github/workflows/broken.yml && echo yes || echo no" % ctx.R, 30)
    have_local = r.run("test -f %s/lesson2/task04-broken-pipeline/templates/ci-broken.yml && echo yes || echo no" % ctx.R, 30)[1].strip() == "yes"

    if already[1].strip() != "yes":
        src = ("cp %s/lesson2/task04-broken-pipeline/templates/ci-broken.yml %s/.github/workflows/broken.yml"
               if have_local else
               "mkdir -p %s/.github/workflows && curl -fsSL %s -o %s/.github/workflows/broken.yml")
        ok, _ = lab.do("1. Взять ci-broken.yml -> .github/workflows/broken.yml",
                       src % (ctx.R, BROKEN_URL, ctx.R) if not have_local else src % (ctx.R, ctx.R), 120)
        if not ok:
            print("[X] Не удалось получить шаблон — скачайте его вручную и повторите")
            return C.finish(ctx.results, ctx.log_file)
        sha, pushed = lab.commit_push(".github/workflows/broken.yml",
                                      msg="ci: сломанный workflow для отладки (task04)")
    else:
        _, sha_out = r.run("git -C %s rev-parse HEAD" % ctx.R, 30)
        sha = sha_out.strip()
        pushed = False
        print("    broken.yml уже в репозитории — продолжаем цикл отладки", flush=True)
        lab.commit_push(".github/workflows/broken.yml", msg="ci: broken.yml (повторный запуск)")

    errors = []
    concl = None
    for i in range(1, 7):
        concl, verified, run_id = lab.ensure_run(sha, pushed, None, wf="broken.yml")
        if not verified:
            print("[X] Не удалось дождаться прогона")
            return C.finish(ctx.results, ctx.log_file)
        if concl == "success":
            break
        cat, msg = get_error(lab, sha, run_id)
        print("    Ошибка: %s" % msg.replace("\n", " ")[:400], flush=True)
        errors.append((cat, msg[:200]))
        if cat == "yaml":
            ok, _ = C.run_server_py(lab, C.PY_PATCH_TABS, name="fix%d: табы -> пробелы" % i)
            if "tabs fixed: 0" in str(_):
                print("[X] YAML-ошибка не в табах. Текст ошибки выше — правьте broken.yml вручную")
                print("    и запустите: git add broken.yml && git commit && git push, затем перезапустите task04.py")
                return C.finish(ctx.results, ctx.log_file)
        elif cat == "lower":
            ok, _ = C.run_server_py(lab, C.PY_PATCH_LOWER, name="fix%d: lower-case имени образа" % i)
        elif cat == "login":
            ok, _ = C.run_server_py(lab, C.PY_PATCH_LOGIN, name="fix%d: логин + permissions" % i)
        else:
            print("[X] Неизвестная ошибка: %s" % msg)
            print("    Правьте broken.yml вручную, запушьте и перезапустите task04.py")
            return C.finish(ctx.results, ctx.log_file)
        sha, pushed = lab.commit_push(".github/workflows/broken.yml", msg="ci: фикс broken.yml (%s)" % cat)
        if not pushed:
            print("[X] Патч не изменил файл — правьте вручную")
            return C.finish(ctx.results, ctx.log_file)

    if concl != "success":
        print("[X] За 6 итераций не добились успеха — смотрите ошибки выше")
        return C.finish(ctx.results, ctx.log_file)

    # --- удаление broken.yml ---
    ok, _ = lab.do("3. Удалить broken.yml и запушить",
                   "cd %s && git rm .github/workflows/broken.yml" % ctx.R, 60)
    sha_del, pushed = lab.commit_push(".github/workflows/broken.yml",
                                      msg="ci: удалить broken.yml (не дублирует основной пайплайн)")
    concl_del, verified, run_del = lab.ensure_run(sha_del, pushed, "success")

    lines = ["Найденные ошибки и фиксы:"]
    for i, (cat, msg) in enumerate(errors, 1):
        names = {"yaml": "синтаксис YAML", "lower": "имя образа (invalid reference format)",
                 "login": "push без логина (denied)"}
        lines.append("  %d) %s -> фикс: %s" % (i, msg[:120], names.get(cat, cat)))
    lines += [
        "",
        "Итоговый прогон: %s (run=%s)" % (concl, run_id),
        "Удаление broken.yml: прогон=%s (run=%s)" % (concl_del, run_del),
        "Ссылка: https://github.com/%s/%s/actions/runs/%s" % (ctx.owner, ctx.repo, run_id),
    ]
    C.report("ДАННЫЕ ДЛЯ ОТЧЁТА task04 (пришлите этот вывод в чат)", lines)
    return C.finish(ctx.results, ctx.log_file)


if __name__ == "__main__":
    sys.exit(main())
