#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""task03.py — Lesson2 Task03: HIGH-находки и осознанный .trivyignore.

Шаги:
  1. Trivy с severity CRITICAL,HIGH (без ignore-unfixed) -> ОЖИДАЕМ падение -> разбор таблицы
  2. + ignore-unfixed: true -> разбор оставшихся находок
  3. Решение: deb-пакет с фиксом -> починка в Dockerfile; иначе .trivyignore с обоснованием
  4. Финальный прогон -> зелёный (критерий приёмки)
"""
import sys
import common as C

IGNORE_TEMPLATE = """# Подавленные находки Trivy. Формат: CVE с обоснованием и датой пересмотра.
# Пересмотр: {exp} — когда базовый образ подхватит фикс.
{cves}
"""


def main():
    ap = C.build_argparser("Lesson2 Task03: Trivy HIGH и осознанный ignore")
    args = ap.parse_args()
    r, ctx = C.connect(args, "task03")
    lab = C.Lab(r, ctx)

    st, data = C.gh_api("/user", ctx.token)
    if st != 200:
        print("\n[X] Токен не принят GitHub API (HTTP %s)" % st)
        return C.finish(ctx.results, ctx.log_file)
    print("    Токен работает: %s" % data.get("login"), flush=True)

    base = C.detect_features(r, ctx.R) | {"trivy", "trivy_sev_critical"}
    if "trivy_sev_critical" in base:
        base.discard("trivy_sev_critical")
    if "trivy_ignore_unfixed" in base:
        base.discard("trivy_ignore_unfixed")  # шаг 1 — красный прогон со ВСЕМИ HIGH
    feats = base  # CRITICAL,HIGH уже в trivy_block; ignore-unfixed добавит шаг 2
    print("    Фичи ci.yml: %s" % sorted(feats), flush=True)

    # --- Шаг 1: пайплайн падает на HIGH ---
    ok, _ = lab.do("1a. ci.yml с Trivy severity=CRITICAL,HIGH",
                   C.heredoc(ctx.R + "/.github/workflows/ci.yml",
                             C.ci_yaml(feats, C.image_url(ctx))), 120)
    if not ok:
        return C.finish(ctx.results, ctx.log_file)
    sha1, pushed = lab.commit_push(".github/workflows/ci.yml", msg="ci: Trivy с severity CRITICAL,HIGH")
    concl1, verified, run1 = lab.ensure_run(sha1, pushed, "failure")
    log1, _ = lab.log_of_job(run1, "docker")
    rows1 = C.parse_trivy_table(log1)
    n_waiting = sum(1 for x in rows1 if x["status"] in ("waiting", "will_not_fix"))
    n_fixed = sum(1 for x in rows1 if x["status"] == "fixed")

    # --- Шаг 2: ignore-unfixed ---
    feats2 = feats | {"trivy_ignore_unfixed"}
    ok, _ = lab.do("2a. ci.yml с ignore-unfixed: true",
                   C.heredoc(ctx.R + "/.github/workflows/ci.yml",
                             C.ci_yaml(feats2, C.image_url(ctx))), 120)
    sha2, pushed2 = lab.commit_push(".github/workflows/ci.yml", msg="ci: Trivy ignore-unfixed")
    concl2, verified, run2 = lab.ensure_run(sha2, pushed2, None)
    log2, _ = lab.log_of_job(run2, "docker")
    rows2 = C.parse_trivy_table(log2)

    report = ["Шаг 1 (без ignore-unfixed): прогон=%s, находок=%d "
              "(waiting/will_not_fix=%d, fixed=%d)" % (concl1, len(rows1), n_waiting, n_fixed)]
    for x in rows1[:8]:
        report.append("  %s  %-22s inst=%-20s fixed=%-24s %s" % (x["cve"], x["pkg"], x["inst"], x["fixed"], x["status"]))

    deb_fix, ignore_cves, cmds = [], [], []
    for x in rows2:
        if x["fixed"] and x["fixed"] != "-" and C.is_deb(x["pkg"], x["inst"]):
            deb_fix.append("%s=%s" % (x["pkg"], x["fixed"]))
        else:
            ignore_cves.append(x)

    # --- Шаг 3: решение ---
    solution_desc = []
    if deb_fix:
        ok3, _ = C.run_server_py(lab, C.PY_PATCH_DOCKERFILE, *deb_fix, name="3a. Починка в Dockerfile")
        solution_desc.append("Починка в Dockerfile: %s" % " ".join(deb_fix))
    if ignore_cves:
        import datetime as _dt
        exp = (_dt.datetime.now() + _dt.timedelta(days=90)).strftime("%Y-%m-%d")
        content = IGNORE_TEMPLATE.format(exp=exp,
                                         cves="\n".join(
                                             "# %s — %s (установлена %s, фикс %s): обоснование впишите/уточните в чате\n%s"
                                             % (x["cve"], x["pkg"], x["inst"], x["fixed"] or "нет", x["cve"])
                                             for x in ignore_cves))
        cmds.append(C.heredoc(ctx.R + "/.trivyignore", content))
        solution_desc.append("Подавление в .trivyignore: %s" % ", ".join(x["cve"] for x in ignore_cves))
    if cmds:
        feats3 = set(feats2) | ({"trivy_ignores"} if ignore_cves else set())
        ok, _ = lab.do("3b. Запись ci.yml с итоговыми фичами (%s)"
                       % ",".join(sorted(feats3)),
                       C.heredoc(ctx.R + "/.github/workflows/ci.yml",
                                 C.ci_yaml(feats3, C.image_url(ctx))), 120)
        paths = []
        if deb_fix:
            paths.append("app/Dockerfile")
        if ignore_cves:
            paths.append(".trivyignore")
        paths.append(".github/workflows/ci.yml")
        sha3, pushed3 = lab.commit_push(*paths, msg="ci: работа с HIGH-находками (починка/подавление)")
        concl3, verified, run3 = lab.ensure_run(sha3, pushed3, "success")
        solution_desc.append("Финальный прогон: %s (run=%s)" % (concl3, run3))
    else:
        concl3, run3 = concl2, run2
        solution_desc.append("Оставшихся находок нет — финальный прогон: %s" % concl2)

    report += ["", "Шаг 2 (ignore-unfixed): прогон=%s, осталось находок=%d" % (concl2, len(rows2))]
    for x in rows2[:8]:
        report.append("  %s  %-22s inst=%-20s fixed=%-24s %s" % (x["cve"], x["pkg"], x["inst"], x["fixed"], x["status"]))
    report += ["", "Принятое решение:"] + ["  " + s for s in solution_desc]

    C.report("ДАННЫЕ ДЛЯ ОТЧЁТА task03 (пришлите этот вывод в чат)", report)
    return C.finish(ctx.results, ctx.log_file)


if __name__ == "__main__":
    sys.exit(main())
