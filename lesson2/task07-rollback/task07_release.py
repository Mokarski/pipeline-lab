#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
task07_release: шаг 1 сценария отката.

1) правит app/app.py: добавляет видимое поле "motd" в ответ GET / (идемпотентно);
2) git add + commit "task07: новая версия 1.1.0";
3) git tag v1.1.0 (если тега ещё нет);
4) git push origin main --tags (GIT_TERMINAL_PROMPT=0);
5) через GitHub API ждёт зелёный прогон по этому коммиту (до ~10 мин);
6) печатает тег образа sha-<7> и готовую команду для шага 2.

Запуск (локально, из каталога репозитория):
  python task07_release.py --token ghp_ВАШ_PAT
"""
import argparse, os, re, subprocess, sys, time, json
from urllib.request import Request, urlopen

APP_FILE = os.path.join("app", "app.py")
MOTD = "task07: новая версия 1.1.0"
COMMIT_MSG = "task07: новая версия 1.1.0 (motd в ответе /)"
TAG = "v1.1.0"


def sh(cmd, timeout=120):
    """Запуск команды в текущем каталоге; печать вывода, возврат кода."""
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"  # запрет интерактивных запросов git
    p = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout, env=env)
    for line in (p.stdout + p.stderr).strip().splitlines():
        print("  | " + line[:200])
    return p.returncode


def gh_api(url, token):
    req = Request(url, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "User-Agent": "task07-release",
    })
    with urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def edit_app_py():
    """Добавляет поле motd в ответ GET /. Идемпотентно."""
    if not os.path.exists(APP_FILE):
        print("[!] не найден %s — запускайте из корня репозитория" % APP_FILE)
        return False
    with open(APP_FILE, encoding="utf-8") as f:
        src = f.read()
    if "motd" in src:
        print("  [i] поле motd уже есть в app.py — правка не требуется")
        return True
    # Основной вариант: заменить "version": APP_VERSION на расширенный dict
    new, n = re.subn(r'"version"\s*:\s*APP_VERSION',
                     '"version": APP_VERSION, "motd": "%s"' % MOTD, src, count=1)
    if n == 0:
        # Запасной вариант: вставить перед закрывающей скобкой первого return {...}
        m = re.search(r'return\s*\{', src)
        if not m:
            print('  [!] не нашёл return {...} в app.py — вставьте вручную строку:')
            print('      "motd": "%s",' % MOTD)
            return False
        pos = m.end()
        new = src[:pos] + '\n        "motd": "%s",' % MOTD + src[pos:]
    with open(APP_FILE, "w", encoding="utf-8") as f:
        f.write(new)
    print('  [OK] app.py обновлён: добавлено поле "motd" в ответ /')
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--token", required=True, help="GitHub PAT для API (ожидание прогона)")
    ap.add_argument("--repo", default="Mokarski/pipeline-lab")
    ap.add_argument("--branch", default="main")
    ap.add_argument("--timeout-min", type=int, default=12)
    args = ap.parse_args()

    print("==> 1. Правка app/app.py")
    if not edit_app_py():
        sys.exit(1)

    # Показать изменение для контроля
    sh('git diff --stat')
    print("\n==> 2. Коммит и тег")
    sh('git add app/app.py')
    # Коммит только если есть изменения
    code = sh('git diff --cached --quiet')
    if code == 0:
        print("  [i] нет staged изменений — коммит не нужен (уже сделан?)")
    else:
        if sh('git commit -m "%s"' % COMMIT_MSG) != 0:
            print("  [!] коммит не прошёл"); sys.exit(1)
    # Тег: если существует — берём как есть
    code = sh('git rev-parse -q --verify refs/tags/%s' % TAG)
    if code == 0:
        print("  [i] тег %s уже существует" % TAG)
    else:
        if sh('git tag %s' % TAG) != 0:
            print("  [!] тег не создан"); sys.exit(1)
        print("  [OK] создан тег %s" % TAG)

    print("\n==> 3. Push (main + теги)")
    if sh('git push origin %s --tags' % args.branch, timeout=300) != 0:
        print("  [!] push не прошёл — проверьте сеть/credentials")
        print("      (см. примечания task05: credential store, повторные попытки)")
        sys.exit(1)

    commit = subprocess.run('git rev-parse HEAD', shell=True, capture_output=True,
                            text=True).stdout.strip()
    short = commit[:7]
    print("  [OK] коммит: %s (sha-%s)" % (commit, short))

    print("\n==> 4. Ожидание зелёного пайплайна (до %d мин)…" % args.timeout_min)
    api = "https://api.github.com/repos/%s/actions/runs?per_page=15" % args.repo
    deadline = time.time() + args.timeout_min * 60
    seen = {}
    while time.time() < deadline:
        try:
            runs = gh_api(api, args.token)["workflow_runs"]
        except Exception as e:
            print("  [i] API: %s — повтор через 20 с" % str(e)[:80])
            time.sleep(20); continue
        for r in runs:
            if r.get("head_sha") != commit:
                continue
            key = r["id"]
            st = r["status"]
            concl = r["conclusion"]
            if seen.get(key) != (st, concl):
                seen[key] = (st, concl)
                print("  прогон %s: %s%s" % (key, st, " / " + concl if concl else ""))
            if st == "completed":
                if concl == "success":
                    print("\n" + "=" * 64)
                    print("ШАГ 1 ВЫПОЛНЕН. Пайплайн зелёный, образ опубликован.")
                    print("-" * 64)
                    print("Тег образа:        sha-%s" % short)
                    print("GHCR-ссылка:       ghcr.io/%s/pipeline-lab:sha-%s"
                          % (args.repo.split("/")[1].lower() and "mokarski/pipeline-lab", short))
                    print("Ожидаемая версия:  1.1.0 (из тега %s)" % TAG)
                    print("=" * 64)
                    print("\nШаг 2 (деплой новой версии):")
                    print('  python task07.py --password 123456AA \\')
                    print('      --image "ghcr.io/mokarski/pipeline-lab:sha-%s" \\'
                          % short)
                    print('      --expect 1.1.0 --registry-login "Mokarski:ВАШ_PAT"')
                    return
                else:
                    print("\n  [!] прогон завершился с ошибкой: %s — смотрите Actions"
                          % concl); sys.exit(1)
        time.sleep(20)
    print("\n  [!] за %d мин прогон не завершился — проверьте Actions вручную"
          % args.timeout_min)


if __name__ == "__main__":
    main()
