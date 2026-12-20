#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
task06: Promotion staging -> release в Artifactory (JFrog JCR).

Всё выполняется по SSH на лабораторном сервере; наружная сеть нужна
только для первичной установки jf CLI (если его нет).

Шаги:
  1. Окружение: docker, jf CLI, docker-compose.deploy.yml
  2. Создание локальных docker-репозиториев (REST API Artifactory)
  3. docker login + pull + tag + push в docker-staging-local
  4. jf rt docker-promote ... --source-tag ... --copy
  5. Проверка docker-release-local (jf rt s + REST)
  6. Переключение docker-compose.deploy.yml на release, деплой, curl
"""
import argparse, shlex, time
import paramiko

R = "/home/root/pipeline-lab-students"
ART = "http://localhost:8081/artifactory"


def run(ssh, cmd, timeout=300, show=12):
    _, o, e = ssh.exec_command(cmd, timeout=timeout)
    out = o.read().decode("utf-8", "replace")
    err = e.read().decode("utf-8", "replace")
    code = o.channel.recv_exit_status()
    if show:
        for ln in (out + err).strip().splitlines()[-show:]:
            print("  | " + ln[:180])
    return code, out, err


def sh(s):
    return shlex.quote(s)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="192.168.28.55")
    ap.add_argument("--user", default="root")
    ap.add_argument("--password", required=True)
    ap.add_argument("--jcr-user", default="admin", help="логин Artifactory")
    ap.add_argument("--jcr-password", required=True)
    ap.add_argument("--gh-login", default="mokarski",
                    help="логин в пути docker/<login>/pipeline-lab")
    ap.add_argument("--src-path", default=None,
                    help="переопределить исходный путь образа в Artifactory")
    ap.add_argument("--version", default="1.0.0", help="версия релиза (тег)")
    args = ap.parse_args()

    ju, jp, ver = sh(args.jcr_user), sh(args.jcr_password), args.version
    src_path = args.src_path or "docker/%s/pipeline-lab" % args.gh_login.lower()
    curl_creds = "-u %s:%s" % (ju, jp)

    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    ssh.connect(args.host, username=args.user, password=args.password, timeout=15)
    print("Подключение к %s:22 под %s…\n" % (args.host, args.user))

    # ---------- 1. Окружение ----------
    print("==> 1. Окружение")
    code, out, _ = run(ssh, "docker --version && docker compose version 2>/dev/null || docker-compose --version", 30, show=3)
    if code != 0:
        print("  [!] docker/compose недоступны — дальше нет смысла")
        ssh.close(); return

    code, out, _ = run(ssh, "which jf && jf --version 2>/dev/null | head -1", 30, show=2)
    if code != 0:
        print("  jf CLI не найден — пробую установить…")
        run(ssh,
            "curl -fL --connect-timeout 20 --max-time 120 "
            "'https://releases.jfrog.io/artifactory/jfrog-cli/v2-jf/[latest]/linux/amd64/jf' "
            "-o /usr/local/bin/jf && chmod +x /usr/local/bin/jf", 180, show=4)
        code, out, _ = run(ssh, "jf --version 2>/dev/null | head -1", 20, show=1)
        if code != 0:
            print("  [!] не удалось установить jf. Скачайте вручную с")
            print("      releases.jfrog.io -> jfrog-cli/v2-jf -> linux/amd64/jf,")
            print("      положите на сервер в /usr/local/bin/jf и перезапустите скрипт.")
            ssh.close(); return
        print("  jf установлен: " + out.strip())

    print("  Ищу docker-compose.deploy.yml…")
    code, out, _ = run(ssh,
        "find %s -maxdepth 3 -name 'docker-compose*.yml' -o -maxdepth 3 -name 'compose*.yml' 2>/dev/null" % R,
        30, show=8)
    files = [l.strip() for l in out.splitlines() if l.strip()]
    deploy = next((f for f in files if "deploy" in f), None)
    if not deploy:
        print("  [!] docker-compose.deploy.yml не найден. Найдены:")
        for f in files: print("      " + f)
        print("      пришлите этот список — уточню путь или сгенерируем файл")
        ssh.close(); return
    print("  файл: " + deploy)

    # ---------- 2. Репозитории ----------
    print("\n==> 2. Локальные docker-репозитории staging/release")
    repos_json = ('{"key":"%s","rclass":"local","packageType":"docker",'
                  '"dockerApiVersion":"V2","description":"task06 %s"}')
    for repo in ("docker-staging-local", "docker-release-local"):
        code, out, _ = run(ssh,
            "curl -s -o /dev/null -w '%%{http_code}' %s %s/api/repositories/%s"
            % (curl_creds, ART, repo), 30, show=0)
        if out.strip() == "200":
            print("  %s: уже существует" % repo)
        else:
            code, out, err = run(ssh,
                "curl -s %s -X PUT -H 'Content-Type: application/json' "
                "-d %s %s/api/repositories/%s" % (curl_creds, sh(repos_json % (repo, repo)), ART, repo),
                30, show=4)
            ok = code == 0 and '"status": 200' not in err
            probe, _, _ = run(ssh,
                "curl -s -o /dev/null -w '%%{http_code}' %s %s/api/repositories/%s" % (curl_creds, ART, repo), 20, show=0)
            print("  %s: %s (probe=%s)" % (repo, "создан" if probe.strip() == "200" else "НЕ создан", probe.strip()))

    # ---------- 3. Образ в staging ----------
    print("\n==> 3. Образ в staging (%s:%s)" % ("docker-staging-local/pipeline-lab", ver))
    code, out, _ = run(ssh,
        "printf '%%s' %s | docker login localhost:8081 --username %s --password-stdin"
        % (sh(args.jcr_password), sh(args.jcr_user)), 60, show=4)
    if code != 0:
        print("  [!] docker login не прошёл — проверьте креды Artifactory")
        ssh.close(); return

    src_ref = "localhost:8081/%s:latest" % src_path
    print("  pull %s" % src_ref)
    code, out, _ = run(ssh, "docker pull %s" % src_ref, 300, show=6)
    if code != 0:
        print("  [!] pull не удался. Смотрю, что есть в реестре…")
        run(ssh, "curl -s %s '%s/api/storage/docker?list&deep=2' | head -40" % (curl_creds, ART), 30, show=8)
        print("      если путь другой — перезапустите с --src-path 'docker/<логин>/pipeline-lab'")
        ssh.close(); return

    code, out, _ = run(ssh, "docker tag %s localhost:8081/docker-staging-local/pipeline-lab:%s" % (src_ref, ver), 30, show=4)
    code, out, _ = run(ssh, "docker push localhost:8081/docker-staging-local/pipeline-lab:%s" % ver, 300, show=8)
    if code != 0:
        print("  [!] push в staging не удался")
        ssh.close(); return

    # ---------- 4. Promotion ----------
    print("\n==> 4. jf rt docker-promote (три аргумента + --source-tag + --copy)")
    run(ssh,
        "jf c add srv --url %s --user %s --password %s --interactive=false --overwrite >/dev/null 2>&1"
        % (ART, ju, jp), 60, show=0)
    promote = ("jf rt docker-promote docker-staging-local docker-release-local pipeline-lab "
               "--source-tag %s --copy --server-id srv 2>&1" % ver)
    code, out, err = run(ssh, promote, 180, show=40)
    print("  === вывод jf rt docker-promote (для отчёта) ===")
    for ln in (out + err).strip().splitlines():
        print("  | " + ln[:180])
    print("  === конец вывода ===")
    if code != 0:
        print("  [!] promote завершился с ошибкой")
        ssh.close(); return

    # ---------- 5. Проверка release ----------
    print("\n==> 5. Содержимое docker-release-local")
    print("  jf rt s:")
    run(ssh, 'jf rt s "docker-release-local/**" --server-id srv 2>&1 | head -30', 60, show=12)
    print("  REST (api/storage):")
    run(ssh, "curl -s %s '%s/api/storage/docker-release-local?list&deep=1' | head -60" % (curl_creds, ART), 30, show=12)

    # ---------- 6. Деплой из release ----------
    print("\n==> 6. Переключение деплоя на release")
    run(ssh, "cp %s/docker-compose.deploy.yml %s/docker-compose.deploy.yml.bak" % (deploy, deploy), 20, show=0)
    patch = ("sed -E -i 's#^[[:space:]]*image:.*#    image: "
             "localhost:8081/docker-release-local/pipeline-lab:%s#' %s/docker-compose.deploy.yml" % (ver, deploy))
    code, out, err = run(ssh, patch, 30, show=0)
    print("  новый image-блок:")
    run(ssh, "grep -n 'image:' %s/docker-compose.deploy.yml" % deploy, 20, show=3)

    print("  деплой…")
    run(ssh, "cd %s && docker compose -f docker-compose.deploy.yml down --remove-orphans 2>/dev/null; "
             "docker compose -f docker-compose.deploy.yml up -d" % deploy if False else
             "cd %s && (docker compose -f docker-compose.deploy.yml down --remove-orphans 2>/dev/null || true); "
             "docker compose -f docker-compose.deploy.yml up -d" % deploy, 300, show=10)

    print("  проверка /health и / …")
    ok = False
    for i in range(1, 16):
        code, out, _ = run(ssh,
            "curl -sf http://localhost:8000/health && echo && curl -sf http://localhost:8000/ && echo", 30, show=0)
        if code == 0:
            print("  /health и / отвечают (попытка %d/15):" % i)
            for ln in out.strip().splitlines()[:4]:
                print("    " + ln[:180])
            ok = True
            break
        time.sleep(2)
    if not ok:
        print("  [!] сервис не поднялся за 30 с — docker logs:")
        run(ssh, "cd %s && docker compose -f docker-compose.deploy.yml logs --tail 20" % deploy, 60, show=10)
        ssh.close(); return
    if ver in out:
        print("  версия в ответе: %s — совпадает с ожидаемой" % ver)
    else:
        print("  [!] ожидаемая версия %s не найдена в ответе — покажите вывод выше" % ver)

    print("\n" + "=" * 62)
    print("ДАННЫЕ ДЛЯ ОТЧЁТА task06")
    print("-" * 62)
    print("  версия релиза:      %s" % ver)
    print("  staging:            docker-staging-local/pipeline-lab:%s" % ver)
    print("  promote:            см. вывод выше (docker-promote ... --copy)")
    print("  release-репозиторий: см. листинг выше (jf rt s / REST)")
    print("  compose:            %s (image -> release:%s), бэкап .bak" % (deploy, ver))
    print("  деплой:             %s" % ("OK, curl прошёл" if ok else "не прошёл"))
    print("=" * 62)
    ssh.close()


if __name__ == "__main__":
    main()
