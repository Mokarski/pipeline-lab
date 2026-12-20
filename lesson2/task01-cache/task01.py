#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""task01.py — Lesson2 Task01: кэш pip и кэш docker-слоёв (buildx type=gha).

Шаги:
  1a. Пишем ci.yml с кэшами (cache: pip + cache-from/to: type=gha) -> коммит -> прогон 1
  2a. Пустое касание README -> коммит -> прогон 2
  3.  Сверяем время docker-джобы и наличие Cache restored / CACHED в логах

Данные для отчёта печатаются в конце (время джобы docker обоих прогонов, sha, ссылки на прогоны).
"""
import sys
import common as C


def main():
    ap = C.build_argparser("Lesson2 Task01: кэши pip и docker-слоёв")
    args = ap.parse_args()
    r, ctx = C.connect(args, "task01")
    lab = C.Lab(r, ctx)

    st, data = C.gh_api("/user", ctx.token)
    if st != 200:
        print("\n[X] Токен не принят GitHub API (HTTP %s)" % st)
        return C.finish(ctx.results, ctx.log_file)
    print("    Токен работает: %s" % data.get("login"), flush=True)

    feats = C.detect_features(r, ctx.R) | {"cache"}
    print("    Фичи ci.yml: %s" % sorted(feats), flush=True)

    # --- Прогон 1: ci.yml с кэшами ---
    ok, _ = lab.do("1a. Запись ci.yml с кэшами",
                   C.heredoc(ctx.R + "/.github/workflows/ci.yml", C.ci_yaml(feats, C.image_url(ctx))), 120)
    if not ok:
        return C.finish(ctx.results, ctx.log_file)
    sha1, pushed = lab.commit_push(".github/workflows/ci.yml", msg="ci: кэш pip и docker-слоёв (buildx gha)")
    concl1, verified, run1 = lab.ensure_run(sha1, pushed, "success")
    jobs1 = C.run_jobs(ctx.token, ctx.owner, ctx.repo, run1)
    t_docker_1 = next((s for n, s, _ in jobs1 if "docker" in n.lower()), None)

    # --- Прогон 2: пустое касание README ---
    ok, _ = lab.do("2a. Пустое касание README",
                   "cd %s && echo 'lesson2: cache demo' >> README.md" % ctx.R, 30)
    sha2, pushed2 = lab.commit_push("README.md", msg="docs: касание README для теста кэша")
    concl2, verified, run2 = lab.ensure_run(sha2, pushed2, "success")
    jobs2 = C.run_jobs(ctx.token, ctx.owner, ctx.repo, run2)
    t_docker_2 = next((s for n, s, _ in jobs2 if "docker" in n.lower()), None)

    # --- Доказательства кэша из логов ---
    cache_lint = ""
    cache_docker = ""
    for label, rid in (("Прогон 2", run2), ("Прогон 1", run1)):
        llog, _ = lab.log_of_job(rid, "lint")
        dlog, _ = lab.log_of_job(rid, "docker")
        for line in llog.splitlines():
            if "Cache restored from key" in line or "Cache not found" in line:
                cache_lint = line.strip()[:120]
        for line in dlog.splitlines():
            if line.strip().startswith("#") and "CACHED" in line:
                cache_docker = line.strip()[:120]
                break

    lines = [
        "Прогон 1: sha=%s  run=%s" % (sha1, run1),
        "  время docker-джобы: %s" % (("%.0f с" % t_docker_1) if t_docker_1 else "н/д"),
        "Прогон 2: sha=%s  run=%s" % (sha2, run2),
        "  время docker-джобы: %s" % (("%.0f с" % t_docker_2) if t_docker_2 else "н/д"),
        "Экономия: %s" % (("%.0f с" % (t_docker_1 - t_docker_2))
                          if (t_docker_1 and t_docker_2 and t_docker_1 > t_docker_2) else "сравните сами"),
        "",
        "Доказательства кэша (строки из логов):",
        "  lint-test:  %s" % cache_lint,
        "  docker:     %s" % cache_docker,
        "",
        "Ссылки на прогоны:",
        "  https://github.com/%s/%s/actions/runs/%s" % (ctx.owner, ctx.repo, run1),
        "  https://github.com/%s/%s/actions/runs/%s" % (ctx.owner, ctx.repo, run2),
    ]
    C.report("ДАННЫЕ ДЛЯ ОТЧЁТА task01 (пришлите этот вывод в чат)", lines)
    return C.finish(ctx.results, ctx.log_file)


if __name__ == "__main__":
    sys.exit(main())
