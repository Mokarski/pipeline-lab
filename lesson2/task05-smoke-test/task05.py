#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""task05.py — Lesson2 Task05: smoke-тест в пайплайне.

Шаги:
  1. ci.yml с джобой smoke -> зелёный прогон (в логе — JSON от /health и /)
  2. Тест честности: ломаем /health (return 500) -> джоба падает -> скриншот красного прогона
  3. Восстанавливаем /health -> зелёный прогон
"""
import sys
import common as C


def main():
    ap = C.build_argparser("Lesson2 Task05: smoke-тест")
    args = ap.parse_args()
    r, ctx = C.connect(args, "task05")
    lab = C.Lab(r, ctx)

    st, data = C.gh_api("/user", ctx.token)
    if st != 200:
        print("\n[X] Токен не принят GitHub API (HTTP %s)" % st)
        return C.finish(ctx.results, ctx.log_file)
    print("    Токен работает: %s" % data.get("login"), flush=True)

    feats = C.detect_features(r, ctx.R) | {"smoke"}
    print("    Фичи ci.yml: %s" % sorted(feats), flush=True)

    # --- 1. зелёный smoke ---
    ok, _ = lab.do("1a. Запись ci.yml с джобой smoke",
                   C.heredoc(ctx.R + "/.github/workflows/ci.yml",
                             C.ci_yaml(feats, C.image_url(ctx))), 120)
    if not ok:
        return C.finish(ctx.results, ctx.log_file)
    sha1, pushed = lab.commit_push(".github/workflows/ci.yml", msg="ci: джоба smoke (health + версия)")
    concl1, verified, run1 = lab.ensure_run(sha1, pushed, "success")
    slog, _ = lab.log_of_job(run1, "smoke")
    smoke_out = [l.strip() for l in slog.splitlines()
                 if "GET /health" in l or "GET /" in l or "smoke OK" in l or l.strip().startswith("{")][-8:]

    # --- 2. честность: ломаем /health ---
    ok, _ = C.run_server_py(lab, C.PY_PATCH_HEALTH_BREAK, name="2a. Ломаем /health (return 500)")
    if ok:
        sha2, pushed2 = lab.commit_push(msg="smoke: ломаем /health для проверки честности (task05)")
        concl2, verified, run2 = lab.ensure_run(sha2, pushed2, "failure")
        blog, _ = lab.log_of_job(run2, "smoke")
        broken_out = [l.strip() for l in blog.splitlines() if "error" in l.lower() or "attempt" in l][-6:]
    else:
        concl2, run2, broken_out = None, None, ["патч не применён — см. вывод шага 2a"]

    # --- 3. восстанавливаем ---
    ok, _ = C.run_server_py(lab, C.PY_PATCH_HEALTH_FIX, name="3a. Восстанавливаем /health")
    sha3, pushed3 = lab.commit_push(msg="smoke: восстановить /health")
    concl3, verified, run3 = lab.ensure_run(sha3, pushed3, "success")

    lines = [
        "Прогон 1 (smoke зелёный): %s  run=%s" % (concl1, run1),
    ] + ["  " + l for l in smoke_out] + [
        "",
        "Прогон 2 (сломанный /health, ОЖИДАЕМ failure): %s  run=%s" % (concl2, run2),
    ] + ["  " + l for l in broken_out] + [
        "",
        "Прогон 3 (восстановлено): %s  run=%s" % (concl3, run3),
        "",
        "Ссылки:",
        "  зелёный: https://github.com/%s/%s/actions/runs/%s" % (ctx.owner, ctx.repo, run1),
        "  красный: https://github.com/%s/%s/actions/runs/%s" % (ctx.owner, ctx.repo, run2),
        "  финал:   https://github.com/%s/%s/actions/runs/%s" % (ctx.owner, ctx.repo, run3),
    ]
    C.report("ДАННЫЕ ДЛЯ ОТЧЁТА task05 (пришлите этот вывод в чат)", lines)
    return C.finish(ctx.results, ctx.log_file)


if __name__ == "__main__":
    sys.exit(main())
