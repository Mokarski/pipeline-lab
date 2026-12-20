#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""task02.py — Lesson2 Task02: версия из git-тега (metadata-action).

Шаги:
  1. ci.yml с metadata-action (type=sha, type=semver, type=raw latest) -> прогон по main
  2. git tag -f v0.1.0 && git push -f origin v0.1.0 -> прогон по тегу
  3. Теги пакета в GHCR через API
  4. (опционально) pull через Artifactory и curl / -> версия 0.1.0
"""
import sys
import common as C


def main():
    ap = C.build_argparser("Lesson2 Task02: версия из git-тега")
    args = ap.parse_args()
    r, ctx = C.connect(args, "task02")
    lab = C.Lab(r, ctx)

    st, data = C.gh_api("/user", ctx.token)
    if st != 200:
        print("\n[X] Токен не принят GitHub API (HTTP %s)" % st)
        return C.finish(ctx.results, ctx.log_file)
    print("    Токен работает: %s" % data.get("login"), flush=True)

    feats = C.detect_features(r, ctx.R) | {"metadata"}
    print("    Фичи ci.yml: %s" % sorted(feats), flush=True)

    # --- 1. ci.yml с metadata-action ---
    ok, _ = lab.do("1a. Запись ci.yml с metadata-action",
                   C.heredoc(ctx.R + "/.github/workflows/ci.yml", C.ci_yaml(feats, C.image_url(ctx))), 120)
    if not ok:
        return C.finish(ctx.results, ctx.log_file)
    sha_main, pushed = lab.commit_push(".github/workflows/ci.yml",
                                       msg="ci: версионирование из git-тегов (metadata-action)")
    concl, verified, run_main = lab.ensure_run(sha_main, pushed, "success")
    main_sha_used = sha_main or "HEAD"

    # --- 2. тег v0.1.0 ---
    ok, _ = lab.do("2a. Тег v0.1.0 -> push",
                   "cd %s && git tag -f v0.1.0 && git push -f origin v0.1.0" % ctx.R,
                   120, secret_extra=(ctx.token,))
    if ok:
        _, sha_out = r.run("git -C %s rev-parse HEAD" % ctx.R, 30)
        sha_tag = sha_out.strip()
        concl_t, verified_t, run_tag = lab.ensure_run(sha_tag, True, "success")
    else:
        sha_tag, run_tag = None, None

    # --- 3. теги пакета в GHCR ---
    pkg_tags = []
    st, pkgs = C.gh_api("/user/packages/container/%s" % ctx.repo, ctx.token)
    if st == 200:
        st2, vers = C.gh_api("/user/packages/container/%s/versions?per_page=5" % ctx.repo, ctx.token)
        if st2 == 200:
            for v in vers[:2]:
                tags = ((v.get("metadata") or {}).get("container") or {}).get("tags", [])
                pkg_tags.append(", ".join(sorted(tags)) or "(без тегов)")

    # --- 4. проверка через Artifactory + curl (не падаем, если JCR выключен) ---
    ok_dep, _ = lab.do(
        "4. Artifactory pull + run + curl /",
        "echo %s | %sdocker login localhost:8081 --username %s --password-stdin 2>/dev/null && "
        "docker rm -f demo-app 2>/dev/null; "
        "%sdocker run -d --name demo-app -p 8080:8000 "
        "localhost:8081/docker/%s/pipeline-lab:0.1.0 && sleep 3 && "
        "echo '--- GET / ---' && curl -s localhost:8080; echo; "
        "echo '--- GET /health ---' && curl -s localhost:8080/health; echo"
        % (C.shq(ctx.jcr_pass), r.sudo, ctx.jcr_user, r.sudo, ctx.login),
        300, secret_extra=(ctx.jcr_pass,))
    curl_out = "\n".join(list(r.term)[-8:])

    lines = [
        "Прогон по main: sha=%s  run=%s" % (sha_main, run_main),
        "Тег: v0.1.0 -> sha=%s  run=%s" % (sha_tag, run_tag),
        "",
        "Теги пакета в GHCR (последние версии):",
    ] + ["  " + t for t in pkg_tags] + [
        "",
        "Вывод curl на сервере:",
    ] + ["  " + l for l in curl_out.splitlines()][-8:] + [
        "",
        "Ссылки на прогоны:",
        "  https://github.com/%s/%s/actions/runs/%s" % (ctx.owner, ctx.repo, run_main),
        "  https://github.com/%s/%s/actions/runs/%s" % (ctx.owner, ctx.repo, run_tag),
    ]
    C.report("ДАННЫЕ ДЛЯ ОТЧЁТА task02 (пришлите этот вывод в чат)", lines)
    return C.finish(ctx.results, ctx.log_file)


if __name__ == "__main__":
    sys.exit(main())
