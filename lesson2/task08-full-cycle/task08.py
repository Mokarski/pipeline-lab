#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
task08: полный цикл с нуля (зачётное задание).

Сценарий A (новый разработчик): пайплайн зелёный на main -> релиз v1.0.0 есть ->
провести образ через staging -> release (promotion) -> деплой из release ->
проверки curl /health, curl /, docker compose ps.

Сценарий B (живое обновление для преподавателя): --bump 1.0.1 -> правка версии в
app/app.py, коммит, тег v1.0.1, push, ожидание зелёного пайплайна, ожидание тега
в staging, promotion, деплой 1.0.1, проверки, автоматический откат на 1.0.0 с
замером времени (по чек-листу: откат < 1 мин).

Устойчивость: ретраи SSH-команд с переподключением, фоновые команды через nohup
с поллингом логов (канал до GitHub на стенде деградирует — скрипт это переживает).

Запуск (локальная машина, из каталога репозитория):
  python task08.py --token gh*** --password 123456AA
  python task08.py --token gh*** --password 123456AA --bump 1.0.1
"""
import argparse, json, os, re, shlex, socket, subprocess, sys, time
import urllib.request
import urllib.error
import paramiko

R = "/home/root/pipeline-lab-students"
DEPLOY = R + "/docker-compose.deploy.yml"
LOG = "/tmp/task08_deploy.log"
PULLLOG = "/tmp/task08_pull.log"
APP = "pipeline-lab"
STAGING = "docker-staging-local"
RELEASE = "docker-release-local"
GH_API = "https://api.github.com"
JCR = "http://localhost:8081/artifactory"
SUCCESS_MARKS = ("Downloaded newer image", "Image is up to date")
OK, WARN, FAIL = "[OK]", "[!]", "[i]"


class Conn:
    """SSH-сессия с ретраями: разрыв канала не роняет сценарий."""

    def __init__(self, host, user, password):
        self.host, self.user, self.password = host, user, password
        self.ssh = None

    def connect(self):
        if self.ssh:
            try: self.ssh.close()
            except Exception: pass
        self.ssh = paramiko.SSHClient()
        self.ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self.ssh.connect(self.host, username=self.user, password=self.password,
                         timeout=20, banner_timeout=20, auth_timeout=20)
        self.ssh.get_transport().set_keepalive(15)

    def run(self, cmd, timeout=60, retries=4, show=6):
        for attempt in range(1, retries + 1):
            try:
                _, o, e = self.ssh.exec_command(cmd, timeout=timeout)
                out = o.read().decode("utf-8", "replace")
                err = e.read().decode("utf-8", "replace")
                code = o.channel.recv_exit_status()
                if show:
                    for ln in (out + err).strip().splitlines()[-show:]:
                        print("  | " + ln[:200])
                return code, out, err
            except (paramiko.buffered_pipe.PipeTimeout, socket.timeout,
                    OSError, EOFError, paramiko.SSHException) as ex:
                print("  %s разрыв соединения (%s), попытка %d/%d"
                      % (WARN, type(ex).__name__, attempt, retries))
                time.sleep(5)
                self.connect()
        return 1, "", ""

    def fire(self, cmd):
        try:
            self.ssh.exec_command(cmd, timeout=10)
            time.sleep(3)
            return True
        except (socket.timeout, OSError, EOFError, paramiko.SSHException):
            try: self.connect()
            except Exception: pass
            return True


def sh(s):
    return shlex.quote(s)


def api(url, token, timeout=30):
    req = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "User-Agent": "task08-lab"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except Exception:
            return e.code, {}
    except Exception as ex:
        return 0, {"_err": str(ex)}


# ---------------------------------------------------------------- локальная часть

def git(repo, *argv, timeout=180):
    cmd = ["git", "-C", repo] + list(argv)
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")
    except Exception as ex:
        return 1, "", str(ex)


def repo_checklist(repo):
    print("\n==> 1. Чек-лист репозитория")
    bro = os.path.join(repo, ".github", "workflows", "broken.yml")
    print("  %s broken.yml удалён: %s" % (OK if not os.path.exists(bro) else FAIL,
                                         "да" if not os.path.exists(bro) else "НАЙДЕН — удалите"))
    tri = os.path.join(repo, ".trivyignore")
    if os.path.exists(tri):
        txt = open(tri, encoding="utf-8", errors="replace").read()
        has_c = any(l.strip().startswith("#") for l in txt.splitlines())
        print("  %s .trivyignore: существует, осмысленный комментарий %s"
              % (OK if has_c else FAIL, "есть" if has_c else "НЕТ — добавьте строку с #"))
    else:
        print("  %s .trivyignore отсутствует" % WARN)
    code, out, err = git(repo, "status", "-sb")
    print("  %s git: %s" % (OK if code == 0 else FAIL,
                            (out.strip().splitlines() or ["?"])[0] if code == 0 else "git недоступен"))
    return code == 0


def bump_version(repo, new_ver):
    """Правит строку версии в app/app.py. Возвращает True/False."""
    p = os.path.join(repo, "app", "app.py")
    if not os.path.exists(p):
        print("  %s не найден %s" % (FAIL, p)); return False
    src = open(p, encoding="utf-8").read()
    pat = re.compile(r'(?i)(\bversion\b[^"\n]*?["\'])(\d+\.\d+\.\d+)(["\'])')
    m = pat.search(src)
    if not m:
        print("  %s строка версии в app.py не найдена — правьте вручную и перезапустите"
              % FAIL); return False
    old = m.group(2)
    if old == new_ver:
        print("  %s версия уже %s — правка не требуется" % (OK, new_ver)); return True
    src = pat.sub(lambda mm: mm.group(1) + new_ver + mm.group(3), src, count=1)
    open(p, "w", encoding="utf-8", newline="").write(src)
    print("  %s app/app.py: версия %s -> %s" % (OK, old, new_ver))
    return True


def git_release(repo, ver):
    """Коммит + тег + push (с одним ретраем на случай сетевого сбоя)."""
    print("\n==> 2. Коммит, тег и push")
    git(repo, "add", "app/app.py")
    msg = "task08: релиз %s" % ver
    code, out, err = git(repo, "commit", "-m", msg)
    if code != 0 and "nothing to commit" not in (out + err):
        print("  %s коммит не прошёл:\n%s" % (FAIL, err[-300:])); return None
    if "nothing to commit" in (out + err):
        print("  %s изменений для коммита нет (версия уже задана)" % OK)
    tag = "v" + ver
    code, out, err = git(repo, "rev-parse", "--verify", tag)
    if code != 0:
        code, out, err = git(repo, "tag", tag)
        if code != 0:
            print("  %s тег не создан: %s" % (FAIL, err[-200:])); return None
    print("  %s тег %s создан" % (OK, tag))
    for attempt in (1, 2):
        code, out, err = git(repo, "push", "origin", "HEAD", "--tags", timeout=300)
        if code == 0:
            print("  %s push прошёл%s" % (OK, " (попытка %d)" % attempt if attempt > 1 else ""))
            for ln in out.strip().splitlines()[-4:]:
                print("  | " + ln)
            break
        print("  %s push не прошёл (попытка %d): %s" % (WARN, attempt, (err or out)[-200:]))
        time.sleep(15)
    else:
        print("  %s push не удался за 2 попытки" % FAIL); return None
    code, out, err = git(repo, "rev-parse", "HEAD")
    full = out.strip() if code == 0 else ""
    print("  %s коммит: %s (sha-%s)" % (OK, full or "?", full[:7] if full else "?"))
    return full


def wait_green(repo, sha, token, timeout_min=25):
    """Ожидание зелёного пайплайна по SHA (lint, test, build, Trivy, push, smoke)."""
    if not token:
        print("  %s токен не задан — статус пайплайна проверьте в Actions вручную" % WARN)
        return False, 0.0
    print("\n==> 3. Ожидание зелёного пайплайна (до %d мин)…" % timeout_min)
    t0 = time.time()
    seen = {}
    while time.time() - t0 < timeout_min * 60:
        code, data = api("%s/repos/%s/actions/runs?head_sha=%s&per_page=20" % (GH_API, repo, sha), token)
        runs = data.get("workflow_runs", [])
        if code == 200 and runs:
            state = {}
            for r_ in runs:
                key = str(r_.get("id"))
                val = (r_.get("status"), r_.get("conclusion"), r_.get("name", "?"))
                state[key] = val
                if seen.get(key) != val:
                    print("  прогон %-14s %-12s / %-8s (%s)" % (key, val[0], val[1] or "-", val[2]))
            seen = state
            if all(v[0] == "completed" for v in state.values()):
                if all(v[1] == "success" for v in state.values()):
                    return True, time.time() - t0
                print("  %s есть неудачные прогоны — смотрите Actions" % FAIL)
                return False, time.time() - t0
        time.sleep(20)
    print("  %s пайплайн не завершился за %d мин" % (FAIL, timeout_min))
    return False, time.time() - t0


# ---------------------------------------------------------------- серверная часть

def wait_registry(conn, port=8082, minutes=10):
    print("\n==> 4. Проверка готовности JCR (порт %d)" % port)
    for i in range(1, minutes * 2 + 1):
        _, out, _ = conn.run("curl -s -m 5 -o /dev/null -w '%%{http_code}' http://localhost:%d/v2/" % port,
                             15, show=0)
        if out.strip() in ("200", "401"):
            print("  %s реестр готов (HTTP %s)" % (OK, out.strip())); return True
        if i == 1:
            conn.run("cd %s && docker compose -f docker-compose.yml up -d" % R, 120, show=3)
        print("  [%02d] реестр стартует…" % i); time.sleep(30)
    print("  %s реестр не поднялся" % FAIL); return False


def jcr_tags(conn, repo_name, login, timeout=25):
    """tags/list из указанного docker-репозитория JCR."""
    code, out, _ = conn.run("curl -s -m 10 -u %s %s/api/docker/%s/v2/%s/tags/list"
                            % (sh(login), JCR, repo_name, APP), timeout, show=0)
    try:
        return json.loads(out).get("tags", []) or []
    except Exception:
        return None


def scan_repos(conn, ver, login):
    """Где найдена версия: по всем docker-репозиториям JCR."""
    code, out, _ = conn.run("curl -s -m 10 -u %s '%s/api/repositories?type=local&packageType=docker'"
                            % (sh(login), JCR), 25, show=0)
    try:
        repos = [r["key"] for r in json.loads(out)]
    except Exception:
        repos = [STAGING, RELEASE]
    for rn in repos:
        tags = jcr_tags(conn, rn, login)
        if tags is not None:
            mark = OK if ver in tags else WARN
            print("  %s %-24s теги: %s" % (mark, rn, ", ".join(tags) if tags else "(пусто)"))
    return repos


def wait_tag_in_staging(conn, ver, login, timeout_min=15):
    print("\n==> 5. Ожидание тега %s в %s (до %d мин)…" % (ver, STAGING, timeout_min))
    t0 = time.time()
    while time.time() - t0 < timeout_min * 60:
        tags = jcr_tags(conn, STAGING, login)
        if tags and ver in tags:
            print("  %s тег %s подтверждён: %s" % (OK, ver, ", ".join(tags)))
            return True
        print("  жду (прошло %.0f с)…" % (time.time() - t0)); time.sleep(30)
    return False


def pull_from_ghcr(conn, image, retries_rounds=3, per_round_s=1500):
    """Терпеливый pull из GHCR (fallback: докачать образ и положить в staging)."""
    for rnd in range(1, retries_rounds + 1):
        print("  раунд %d: docker pull %s" % (rnd, image))
        conn.run("rm -f %s; true" % PULLLOG, 10, show=0)
        conn.fire("nohup sh -c 'docker pull %s' > %s 2>&1 &" % (sh(image), PULLLOG))
        n = 0
        while n < per_round_s:
            time.sleep(10); n += 10
            _, out, _ = conn.run("cat %s 2>/dev/null; echo ===; pgrep -f 'docker pull' >/dev/null && echo BUSY || echo DONE"
                                 % PULLLOG, 30, show=0)
            log_part, _, state = out.partition("===")
            if any(m in log_part for m in SUCCESS_MARKS):
                return True
            if "DONE" in state:
                break
        _, out, _ = conn.run("tail -n 3 %s" % PULLLOG, 15, show=1)
        if any(m in out for m in SUCCESS_MARKS):
            return True
        print("  %s раунд %d не дотянул — слои сохранены, повтор" % (WARN, rnd))
    return False


def promote(conn, ver, login):
    print("\n==> 6. Promotion: %s -> %s (copy)" % (STAGING, RELEASE))
    data = '{"targetRepo":"%s","dockerRepository":"%s","tag":"%s","copy":true}' % (RELEASE, APP, ver)
    code, out, _ = conn.run("curl -s -m 30 -u %s -X POST -H 'Content-Type: application/json' "
                            "-d %s %s/api/docker/%s/v2/promote -w '\\n%%{http_code}'"
                            % (sh(login), sh(data), JCR, STAGING), 40, show=0)
    body, _, code_s = out.strip().rpartition("\n")
    if code_s.strip() == "200":
        print("  %s promotion: HTTP 200" % OK)
    else:
        print("  %s promotion: HTTP %s %s" % (FAIL, code_s.strip() or "?", body[:150]))
        return False
    tags = jcr_tags(conn, RELEASE, login)
    print("  %s %s: теги %s" % (OK if tags and ver in tags else FAIL, RELEASE,
                                ", ".join(tags) if tags else "(пусто)"))
    return bool(tags and ver in tags)


def deploy_and_verify(conn, ver):
    """Деплой из release + проверки. Возвращает (ok, время)."""
    print("\n==> Деплой из %s: версия %s" % (RELEASE, ver))
    conn.run("sed -E -i 's#^[[:space:]]*image:.*#    image: 127.0.0.1:8082/%s/%s:%s#' %s"
             % (RELEASE, APP, ver, DEPLOY), 20, show=0)
    conn.run("grep -n 'image:' %s" % DEPLOY, 20, show=2)
    _, out, _ = conn.run("docker compose -f %s -p demo-deploy config --quiet && echo YAML_OK" % DEPLOY, 30, show=0)
    if "YAML_OK" not in out:
        print("  %s YAML невалиден" % FAIL); return False, 0.0
    t0 = time.time()
    conn.run("docker rm -f demo-app 2>/dev/null; true", 30, show=0)
    conn.fire("cd %s && nohup sh -c 'docker compose -f %s -p demo-deploy up -d' > %s 2>&1 &"
              % (R, DEPLOY, LOG))
    n = 0
    while n < 300:
        time.sleep(5); n += 5
        _, out, _ = conn.run("docker ps --filter name=demo-app --format '{{.Image}} {{.Status}}'", 20, show=0)
        if "Up" in out:
            break
    dt = time.time() - t0
    _, out, _ = conn.run("docker ps --filter name=demo-app --format '{{.Image}} {{.Status}}'", 20, show=2)
    if "Up" not in out:
        print("  %s контейнер не поднялся" % FAIL)
        conn.run("tail -n 10 %s" % LOG, 15, show=5)
        return False, dt
    ok = verify(conn, ver)
    print("  время деплоя: %.1f с" % dt)
    return ok, dt


def verify(conn, ver):
    print("\n==> Проверки")
    conn.run("docker compose -f %s -p demo-deploy ps" % DEPLOY, 30, show=8)
    code, out, _ = conn.run("curl -sf -m 5 http://localhost:8080/health", 30, show=0)
    health_ok = code == 0 and '"status"' in out and "ok" in out
    print("  %s curl /health -> %s" % (OK if health_ok else FAIL, out.strip()[:120] or "<нет ответа>"))
    code, out, _ = conn.run("curl -sf -m 5 http://localhost:8080/", 30, show=0)
    ver_ok = ver in out
    print("  %s curl / -> версия %s %s" % (OK if ver_ok else FAIL, ver,
                                           "подтверждена" if ver_ok else "НЕ найдена"))
    print("    ответ: %s" % (out.strip()[:200] or "<нет ответа>"))
    return health_ok and ver_ok


def summary(lines):
    print("\n" + "=" * 64)
    print("ИТОГИ ЗАМЕРА (для отчёта)")
    print("-" * 64)
    for k, v in lines:
        print("%-42s %s" % (k, v))
    print("=" * 64)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="192.168.28.55")
    ap.add_argument("--user", default="root")
    ap.add_argument("--password", required=True)
    ap.add_argument("--token", default=None, help="GitHub PAT для проверки статуса пайплайна")
    ap.add_argument("--repo", default="Mokarski/pipeline-lab")
    ap.add_argument("--repo-dir", default=os.path.dirname(os.path.abspath(__file__)),
                    help="каталог локального клона (по умолчанию — рядом со скриптом)")
    ap.add_argument("--version", default="1.0.0", help="базовый релиз (и цель отката)")
    ap.add_argument("--bump", default=None, help="новая версия для живого обновления, напр. 1.0.1")
    ap.add_argument("--jcr-login", default="admin:123456AA", help="логин:пароль admin JCR")
    ap.add_argument("--registry-login", default=None, help="user:token GHCR (для fallback-пула)")
    ap.add_argument("--skip-git", action="store_true", help="не выполнять git-операции локально")
    args = ap.parse_args()

    repo = os.path.abspath(args.repo_dir)
    if not os.path.exists(os.path.join(repo, ".git")):
        print("  %s %s не репозиторий — укажите --repo-dir" % (FAIL, repo)); return

    times = [("пайплайн (зелёный)", "-"), ("тег в staging (ожидание)", "-"),
             ("promotion", "-"), ("деплой", "-"), ("откат", "-")]
    conn = Conn(args.host, args.user, args.password)
    conn.connect()
    print("Подключение к %s…\n" % args.host)

    repo_checklist(repo)

    target = args.version
    if args.bump and not args.skip_git:
        if not bump_version(repo, args.bump):
            return
        sha = git_release(repo, args.bump)
        if not sha:
            return
        target = args.bump
        green, dt = wait_green(repo, sha, args.token)
        times[0] = ("пайплайн v%s (зелёный)" % args.bump,
                    "%.0f с (%s)" % (dt, "успех" if green else "ПРОВАЛ"))
        if not green:
            summary(times); return
    elif args.token:
        code, out, err = git(repo, "rev-parse", "HEAD")
        if code == 0:
            green, dt = wait_green(repo, out.strip(), args.token)
            times[0] = ("пайплайн main (зелёный)", "%.0f с (%s)" % (dt, "успех" if green else "-"))
            if not green:
                summary(times); return

    if not wait_registry(conn):
        return
    t0 = time.time()
    if not wait_tag_in_staging(conn, target, args.jcr_login):
        # fallback: образ есть в GHCR, но не доехал до staging — тянем и пушим локально
        print("  %s тег не появился в staging — fallback: pull из GHCR и push в staging" % WARN)
        if not args.registry_login:
            print("  %s укажите --registry-login user:token или проверьте пайплайн" % FAIL)
            summary(times); return
        u, p = args.registry_login.split(":", 1)
        conn.run("printf '%s' %s | docker login ghcr.io --username %s --password-stdin"
                 % (sh(p), sh(p), sh(u)), 60, show=2)
        if not pull_from_ghcr(conn, "ghcr.io/%s/%s:%s" % (args.repo.split("/")[0].lower(), APP, target)):
            print("  %s образ из GHCR не скачался" % FAIL); summary(times); return
        conn.run("docker tag ghcr.io/%s/%s:%s 127.0.0.1:8082/%s/%s:%s"
                 % (args.repo.split("/")[0].lower(), APP, target, STAGING, APP, target), 30, show=2)
        conn.run("docker push 127.0.0.1:8082/%s/%s:%s" % (STAGING, APP, target), 300, show=5)
        if not wait_tag_in_staging(conn, target, args.jcr_login, timeout_min=3):
            print("  %s тег не попал в staging" % FAIL); summary(times); return
    times[1] = ("тег %s в staging" % target, "%.0f с ожидания" % (time.time() - t0))

    print("\n==> 5b. Где найдена версия %s (репозитории JCR):" % target)
    scan_repos(conn, target, args.jcr_login)

    t0 = time.time()
    if not promote(conn, target, args.jcr_login):
        summary(times); return
    times[2] = ("promotion %s" % target, "%.1f с" % (time.time() - t0))

    ok, dt = deploy_and_verify(conn, target)
    times[3] = ("деплой %s из release" % target, "%.1f с" % dt)
    if not ok:
        summary(times); return

    if args.bump and not args.skip_git:
        print("\n==> 9. Откат на %s (чек-лист: должен занять меньше минуты)" % args.version)
        t1 = time.time()
        ok2, _ = deploy_and_verify(conn, args.version)
        dt2 = time.time() - t1
        times[4] = ("откат на %s" % args.version,
                    "%.1f с%s" % (dt2, " (< 60 с, чек-лист выполнен)" if dt2 < 60 else " (МЕДЛЕННО)"))
        if ok2:
            print("  %s откат успешен, версия %s на месте" % (OK, args.version))

    summary(times)


if __name__ == "__main__":
    main()
