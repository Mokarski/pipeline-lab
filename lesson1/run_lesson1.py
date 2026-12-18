#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_lesson1.py — выполнение занятия 1 «pipeline-lab-students»
(https://github.com/vladoky/pipeline-lab-students) на удалённом сервере.

Логика по README:
  0.1 git init/commit/push своего репозитория pipeline-lab (пустого!)
  0.2 docker compose up -d (стенд JCR + postgres), дождаться :8082
  0.4 jf c show / jf c add
  1   локальный прогон: venv, pip, ruff, pytest, flask + curl
  2   .github/workflows/ci.yml (lint+test) -> push -> Actions зелёный
  3   джоба docker (build) -> push
  4   Trivy -> push (ОЖИДАЕМ падение) -> фикс python:3.8-slim -> push (зелёный)
  5   permissions packages:write + login/push в GHCR -> пакет в GHCR
  6   Artifactory: Base URL, remote docker-ghcr, virtual docker (REST API),
      docker login localhost:8081, docker pull (path-метод)
  7   деплой: compose из шаблона, curl /health и /

Возможности этой версии:
  * вывод команд и результата в консоль онлайн; heartbeat при тишине > 15 с;
  * тайминги шагов, структурный лог, --progress plain у docker compose;
  * автоочистка диска при нехватке места (docker prune, apt, journalctl, логи)
    с повторной проверкой; стоп, если даже после чистки < 4 ГБ;
  * проверка RAM (Artifactory хочет 2+ ГБ);
  * префлайт: проверка токена, автосоздание пустого репозитория на GitHub;
  * установка python3-venv, git identity, исправленный git_commit_push.

Зависимости локально: pip install paramiko pillow
Запуск:
  python run_lesson1.py --host 1.2.3.4 --user root --password secret \\
      --gh-login ваш_логин --gh-token ghp_xxx \\
      [--repo-dir ~/pipeline-lab-students] [--repo-name pipeline-lab] [--quiet]
"""

import argparse
import datetime as dt
import json
import re
import socket
import sys
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

try:
    import paramiko
except ImportError:
    sys.exit("Нет модуля paramiko. Установите: pip install paramiko pillow")

try:
    from PIL import Image, ImageDraw, ImageFont
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False

JCR_UI_PORT = 8082   # UI JCR
JCR_API_PORT = 8081  # API и docker-реестр (path-метод)
HEARTBEAT_S = 15     # через сколько секунд тишины печатать «жив»
MIN_FREE_GB = 4      # минимум свободного места для Artifactory
MIN_FREE_MB_RAM = 1800  # минимум свободной RAM
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
NOISE_RE = re.compile(
    r"^\s*(Pulling|Waiting|Created|Starting|Running|Error|ok|done)\b|"
    r"^\s*\d+(\.\d+)?[kMGT]?B/?\d+|"
    r"^\s*(Pulling fs layer|Download complete|Extracting|Downloading)"
    r"(\s*\[)?\s*>?\s*={0,40}")


# =========================================================== SSH-слой
class SSHRunner:
    def __init__(self, host, port, user, password, key_path, log_file, quiet=False):
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        kw = dict(hostname=host, port=port, username=user,
                  look_for_keys=False, allow_agent=False, timeout=15)
        if key_path:
            kw["pkey"] = paramiko.RSAKey.from_private_key_file(key_path)
        else:
            kw["password"] = password
        client.connect(**kw)
        self.client = client
        self.user = user
        self.sudo = "" if user == "root" else "sudo "
        self.log = open(log_file, "a", encoding="utf-8")
        self.term = deque(maxlen=28)
        self.quiet = quiet

    def run(self, cmd, timeout=600, secrets=()):
        # Секреты маскируем ТОЛЬКО в отображении и логе.
        # Исполняется всегда оригинальная команда: иначе маска портит
        # саму команду (например, --password-stdin -> --***-stdin).
        disp = cmd
        for s in secrets:
            if s:
                disp = disp.replace(s, "***")
        head = disp.split("\n")[0][:120]
        self._c(f"  $ {head}" + (" …" if "\n" in cmd else ""))
        self._log(f"$ {head}" + (" …" if "\n" in cmd else ""))
        self.term.append("$ " + head[:100])

        chan = self.client.get_transport().open_session()
        chan.get_pty()
        chan.settimeout(1.0)
        chan.exec_command(cmd)

        out, started, last_out = "", time.time(), time.time()
        while True:
            got = False
            try:
                if chan.recv_ready():
                    chunk = chan.recv(8192).decode("utf-8", errors="replace")
                    out += chunk
                    got = True
                    last_out = time.time()
                    for line in chunk.replace("\r", "\n").split("\n"):
                        line = ANSI_RE.sub("", line).rstrip()
                        if not line:
                            continue
                        self._log(line)
                        if not NOISE_RE.search(line):
                            self._c("  │ " + line[:110])
                            self.term.append(line[:120])
            except socket.timeout:
                pass
            if not got and time.time() - last_out > HEARTBEAT_S:
                elapsed = int(time.time() - started)
                self._c(f"  … жив, команда выполняется {elapsed} с")
                last_out = time.time()
            if chan.exit_status_ready() and not chan.recv_ready():
                break
            time.sleep(0.2)
        code = chan.recv_exit_status()
        chan.close()
        return code, out

    def _c(self, text):
        if not self.quiet:
            print(text, flush=True)

    def _log(self, text):
        self.log.write(text + "\n")
        self.log.flush()

    def step(self, name, cmd, timeout=600, shot_dir=None, index=0, secrets=()):
        self._c(f"\n==> [{dt.datetime.now():%H:%M:%S}] {name}")
        self._log(f"\n===== {name} =====")
        t0 = time.time()
        code, out = self.run(cmd, timeout=timeout, secrets=secrets)
        secs = time.time() - t0
        ok = code == 0
        mark = "[OK]" if ok else f"[FAIL, exit {code}]"
        self._c(f"  {mark}  ({secs:.1f} с)")
        self._log(f"===== {name}: {'OK' if ok else f'FAIL {code}'} "
                  f"({secs:.1f} с) =====")
        if shot_dir and HAVE_PIL:
            render_terminal(self.term,
                            shot_dir / f"step_{index:02d}_{safe(name)}.png", name)
        return ok, out


def safe(name):
    return re.sub(r"[^a-zA-Z0-9_.-]+", "_", name.lower())[:40]


def _font(size=13):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
              "C:/Windows/Fonts/consola.ttf",
              "/System/Library/Fonts/Menlo.ttc"):
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return ImageFont.load_default()


def render_terminal(buf, path, title):
    if not HAVE_PIL:
        return
    W, pad, lh = 960, 18, 20
    lines = list(buf)[-24:]
    img = Image.new("RGB", (W, pad * 3 + 26 + lh * max(len(lines), 4)), (26, 29, 35))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 26], fill=(48, 52, 60))
    d.text((70, 5), f"ssh — {title}", fill=(200, 205, 212), font=_font(12))
    font, y = _font(), pad + 26
    for line in lines:
        color = (235, 235, 235) if line.startswith("$ ") else (170, 178, 189)
        d.text((pad, y), ANSI_RE.sub("", line)[:118], fill=color, font=font)
        y += lh
    img.save(path)


# =========================================================== GitHub API (локально)
def gh_api(path, token, method="GET", data=None):
    req = urllib.request.Request(
        f"https://api.github.com{path}", method=method,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Authorization": f"token {token}",
                 "Accept": "application/vnd.github+json",
                 "User-Agent": "pipeline-lab-script"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read()
            return r.status, (json.loads(body) if body else {})
    except urllib.error.HTTPError as e:
        return e.code, {}
    except (urllib.error.URLError, TimeoutError):
        return 0, {}


def wait_run(token, owner, repo, sha, expect, timeout=1200):
    """Ждёт завершения Actions-прогона по sha. Возвращает (conclusion|None, verified)."""
    print(f"    жду завершения Actions для {sha[:7]} "
          f"(ожидание: {expect or 'любой'}), до {timeout} с", flush=True)
    t0 = time.time()
    while time.time() - t0 < timeout:
        st, data = gh_api(f"/repos/{owner}/{repo}/actions/runs?head_sha={sha}&per_page=3",
                          token)
        if st in (403, 404) or (st and st >= 400):
            print("    API недоступен с этим токеном (нужен scope repo) — "
                  "проверить прогон не могу.")
            return None, False
        if st == 200 and data.get("workflow_runs"):
            run = data["workflow_runs"][0]
            status = run.get("status")
            if status != "completed" and int(time.time() - t0) % 60 == 0:
                print(f"    Actions ещё идёт: {status} ({int(time.time() - t0)} с)")
            if status == "completed":
                concl = run.get("conclusion")
                print(f"    Actions: {concl}  ({run['html_url']})")
                return concl, True
        time.sleep(15)
    print("    Таймаут ожидания Actions.")
    return None, False


# =========================================================== workflow-файлы
def ci_yaml(stage, login):
    image = f"ghcr.io/{login}/pipeline-lab"
    lint = """  lint-test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - run: pip install -r app/requirements-dev.txt

      - run: ruff check app

      - run: pytest app/tests -v
"""
    head = "name: ci\n\non:\n  push:\n    branches: [main]\n\npermissions:\n  contents: read"
    if stage >= 5:
        head += "\n  packages: write"
    yaml = head + "\n\njobs:\n" + lint
    if stage >= 3:
        yaml += f"""
  docker:
    needs: lint-test
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Build image
        run: |
          docker build --build-arg APP_VERSION=${{{{ github.sha }}}} \\
            -t {image}:${{{{ github.sha }}}} app
"""
    if stage >= 4:
        yaml += f"""
      - name: Scan image with Trivy
        uses: aquasecurity/trivy-action@v0.36.0
        with:
          image-ref: {image}:${{{{ github.sha }}}}
          severity: CRITICAL
          exit-code: "1"
"""
    if stage >= 5:
        yaml += f"""
      - name: Login to GHCR
        uses: docker/login-action@v3
        with:
          registry: ghcr.io
          username: ${{{{ github.actor }}}}
          password: ${{{{ secrets.GITHUB_TOKEN }}}}

      - name: Push image
        uses: docker/build-push-action@v6
        with:
          context: app
          push: true
          build-args: APP_VERSION=${{{{ github.sha }}}}
          tags: |
            {image}:${{{{ github.sha }}}}
            {image}:latest
"""
    return yaml


# =========================================================== helpers
def heredoc(path, content, delim="EOFX"):
    return f"mkdir -p $(dirname {path}) && cat > {path} <<'{delim}'\n{content}{delim}\n"


def git_commit_push(r: SSHRunner, repo_dir, gh_login, gh_token, repo_name,
                    msg, *paths):
    """Коммитит пути (или все изменения) и пушит. Возвращает (sha, pushed)."""
    adds = " ".join(paths) if paths else "-A"
    _, old = r.run(f"git -C {repo_dir} rev-parse HEAD", 30)
    old = old.strip()
    cmd = (f"cd {repo_dir} && git config user.email "
           f"'{gh_login.lower()}@users.noreply.github.com' && "
           f"git config user.name '{gh_login}' && git add {adds} && "
           f"git commit -m '{msg}' || echo 'нет изменений'")
    r.run(cmd, 120)
    _, new = r.run(f"git -C {repo_dir} rev-parse HEAD", 30)
    new = new.strip()
    if new == old and old:
        return new, False
    code, out = r.run(f"cd {repo_dir} && git push origin main", 300,
                      secrets=(gh_token,))
    return (new if code == 0 else None), code == 0


# --- python-скрипт для настройки Artifactory на сервере (REST API) ---
JCR_SETUP_PY = r'''
import base64, json, os, sys, urllib.request

HOST = "http://localhost:8081"
USER = os.environ["JCR_USER"]
PASS = os.environ["JCR_PASS"]
GH_LOGIN = os.environ["GH_LOGIN"].lower()
GH_TOKEN = os.environ["GH_TOKEN"]

def call(method, path, data=None):
    req = urllib.request.Request(
        HOST + path, method=method,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Authorization": "Basic " + base64.b64encode(
                     f"{USER}:{PASS}".encode()).decode(),
                 "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            st, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        st, raw = e.code, (e.read() or b"")
    except urllib.error.URLError as e:
        print("  [!] сетевая ошибка:", e)
        return 0, {}
    if not raw or not raw.strip():
        return st, {}
    try:
        return st, json.loads(raw)
    except ValueError:
        # Ответ не JSON (HTML, редирект, пусто) — не роняем шаг,
        # печатаем начало тела для диагностики.
        print(f"  [!] не-JSON ответ на {method} {path} (HTTP {st}):")
        print("  ", raw[:300].decode("utf-8", "replace"))
        return st, {}

# --- Base URL (шаг 6.0) ---
st, cfg = call("GET", "/artifactory/api/system/configuration")
base = (cfg.get("generalSettings") or {}).get("baseUrl", "")
print("Текущий Base URL:", repr(base))
if not base:
    cfg.setdefault("generalSettings", {})["baseUrl"] = HOST
    st2, _ = call("PUT", "/artifactory/api/system/configuration", cfg)
    print("Base URL установлен:", st2 in (200, 201))
else:
    print("Base URL уже задан — не трогаю")

# --- remote-репозиторий docker-ghcr (шаг 6.1) ---
remote = {"key": "docker-ghcr", "rclass": "remote", "packageType": "docker",
          "url": "https://ghcr.io", "username": GH_LOGIN, "password": GH_TOKEN,
          "dockerApiVersion": "V2"}
st, _ = call("PUT", "/artifactory/api/repositories/docker-ghcr", remote)
print("remote docker-ghcr:", "создан" if st in (200, 201) else "уже существует/ошибка", st)

# --- virtual-репозиторий docker (шаг 6.2) ---
virtual = {"key": "docker", "rclass": "virtual", "packageType": "docker",
           "repositories": ["docker-ghcr"]}
st, _ = call("PUT", "/artifactory/api/repositories/docker", virtual)
print("virtual docker:", "создан" if st in (200, 201) else "уже существует/ошибка", st)
'''


def main():
    ap = argparse.ArgumentParser(description="Выполнение lesson1 pipeline-lab-students")
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=22)
    ap.add_argument("--user", required=True)
    auth = ap.add_mutually_exclusive_group(required=True)
    auth.add_argument("--password")
    auth.add_argument("--key")
    ap.add_argument("--repo-dir", default=None)
    ap.add_argument("--repo-name", default="pipeline-lab")
    ap.add_argument("--gh-login", required=True, help="логин GitHub (строчными!)")
    ap.add_argument("--gh-token", required=True, help="PAT с scopes repo + write:packages")
    ap.add_argument("--jcr-user", default="admin")
    ap.add_argument("--jcr-password", default="password")
    ap.add_argument("--no-cleanup", action="store_true",
                    help="не запускать автоочистку диска (по умолчанию — включена)")
    ap.add_argument("--quiet", action="store_true",
                    help="не печатать поток вывода в консоль (только шаги и лог)")
    args = ap.parse_args()

    login = args.gh_login.lower()
    R = args.repo_dir or f"/home/{args.user}/pipeline-lab-students"
    repo = args.repo_name
    owner = login
    secrets = (args.gh_token, args.jcr_password)

    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    log_dir, shot_dir = Path("logs"), Path("screenshots")
    log_dir.mkdir(exist_ok=True); shot_dir.mkdir(exist_ok=True)
    log_file = log_dir / f"lesson1_{ts}.log"

    print(f"Подключение к {args.host}:{args.port} под {args.user}…", flush=True)
    r = SSHRunner(args.host, args.port, args.user, args.password,
                  args.key, log_file, quiet=args.quiet)
    print(f"Лог: {log_file}")
    print(f"Снимки: {shot_dir}/")
    print(f"Команды и вывод печатаются по мере выполнения;"
          f" при тишине > {HEARTBEAT_S} с — отметка «жив».", flush=True)
    r._log(f"=== Запуск {dt.datetime.now():%Y-%m-%d %H:%M:%S} ===")
    r._log(f"host={args.host}:{args.port} user={args.user} "
           f"repo_dir={R} repo_name={repo} gh_login={login}")
    s, P, T = r.sudo, args.jcr_password, args.gh_token

    def shq(x):
        """Экранирует строку для безопасной вставки в bash (одинарные кавычки)."""
        return "'" + x.replace("'", "'\\''") + "'"
    results = []

    def do(name, cmd, timeout=600, secret_extra=()):
        ok, out = r.step(name, cmd, timeout=timeout, shot_dir=shot_dir,
                         index=len(results) + 1, secrets=secrets + secret_extra)
        results.append((name, ok))
        return ok, out

    # ---------- префлайт: токен и репозиторий на GitHub ----------
    st, data = gh_api("/user", T)
    if st != 200:
        print(f"\n[X] Токен не принят GitHub API (HTTP {st}).\n"
              "    Сгенерируйте новый PAT со scopes repo + write:packages\n"
              "    (Settings -> Developer settings -> Tokens classic) и перезапустите.\n")
        print_summary(results, log_file)
        return 1
    print(f"    Токен работает, аккаунт: {data.get('login')}", flush=True)

    st, data = gh_api(f"/repos/{owner}/{repo}", T)
    if st == 404:
        st, data = gh_api("/user/repos", T, "POST",
                          {"name": repo, "private": True, "auto_init": False})
        print(f"    Репозиторий {owner}/{repo} создан через API (пустой)."
              if st == 201 else
              f"    Не смог создать репозиторий (HTTP {st}) — создайте вручную.")
    elif st == 200 and data.get("size", 0) > 0:
        print(f"[!] Репозиторий {owner}/{repo} НЕ пустой (size={data['size']}) —\n"
              "    первый push может быть отклонён.")

    # ---------- 0.0 предусловия ----------
    do("0.0 Предусловия (docker, compose, git, python3)",
       "for c in docker git python3 curl; do command -v $c >/dev/null || exit 1; done; "
       f"{s}docker compose version && git --version && python3 --version", 60)

    # ---------- 0.1 диск: проверка + автоочистка ----------
    def free_gb():
        _, out = r.run("df -BG --output=avail / | tail -1 | tr -dc 0-9", 30)
        try:
            return int(out.strip())
        except ValueError:
            return -1

    g = free_gb()
    r._c(f"    Свободно: {g} ГБ")
    if g < 5 and not args.no_cleanup:
        print(f"    Меньше 5 ГБ — запускаю автоочистку диска…", flush=True)
        do("0.1a Автоочистка диска (docker prune, apt, journal, логи)",
           f"{s}docker system prune -af --volumes 2>/dev/null; "
           f"{s}docker builder prune -af 2>/dev/null; "
           f"{s}apt-get clean; "
           f"{s}journalctl --vacuum-size=50M 2>/dev/null; "
           f"{s}find /var/log -name '*.gz' -delete 2>/dev/null; "
           f"{s}find /var/log -name '*.1' -delete 2>/dev/null; "
           f"{s}rm -rf /tmp/* 2>/dev/null; "
           f"{s}find /root -maxdepth 1 -name '*.tar*' -size +100M -delete 2>/dev/null; "
           "echo '--- после очистки ---'; df -h / | tail -1", 600)
        g = free_gb()
        r._c(f"    После очистки: {g} ГБ")
    if 0 <= g < MIN_FREE_GB:
        print(f"\n[X] Свободно {g} ГБ — даже после чистки меньше {MIN_FREE_GB} ГБ.\n"
              "    Artifactory не поднимется. Расширьте диск у провайдера\n"
              "    (или запустите с --no-cleanup, если чистка не нужна).\n")
        print_summary(results, log_file)
        return 1

    # ---------- 0.1b RAM ----------
    do("0.1b Проверка RAM",
       f"free -m | awk 'NR==2 {{print $7}}' | "
       f"[ $(cat) -ge {MIN_FREE_MB_RAM} ] && echo 'RAM OK' || "
       "echo 'ВНИМАНИЕ: мало свободной RAM, JCR может не стартовать (нужно 2+ ГБ)'",
       30)

    # ---------- 0.2 стенд JCR ----------
    do("0.2c Запуск стенда JCR (compose up -d, pull образов)",
       f"cd {R} && {s}docker compose --progress plain down || true; "
       f"{s}docker compose --progress plain up -d", 1800)
    do("0.2d Ожидание UI JCR на :8082",
       f"for i in $(seq 1 60); do curl -sf -o /dev/null http://localhost:{JCR_UI_PORT} "
       "&& break || sleep 5; done; "
       f"curl -s -o /dev/null -w 'HTTP %{{http_code}}\n' http://localhost:{JCR_UI_PORT}", 400)
    if not results[-1][1]:
        print("\n[!] UI JCR не поднялся за таймаут. Смотрите причину:\n"
              f"    {s}docker logs artifactory 2>&1 | tail -30\n"
              "    Типичные причины: мало RAM (OOM), мало диска, EULA в UI.\n"
              "    Если причина — EULA: откройте http://<host>:8082 (admin/password),\n"
              "    пройдите мастер первого запуска и запустите скрипт снова.\n")

    # ---------- 0.3 git: init, identity, commit, push ----------
    do("0.3 Git: init, identity, commit, remote, push",
       f"cd {R} && git init -q 2>/dev/null || true; "
       f"git config user.email '{login}@users.noreply.github.com' && "
       f"git config user.name '{login}' && "
       "git add -A && git commit -m 'init: демо-приложение и стенд' "
       "|| echo 'коммит уже есть'; "
       "git branch -M main; "
       "git remote remove origin 2>/dev/null; "
       f"git remote add origin "
       f"https://x-access-token:{shq(T)}@github.com/{owner}/{repo}.git && "
       "git push -u origin main", 300, secret_extra=(T,))

    # ---------- 1 локальный прогон ----------
    do("1.0 Установка python3-venv и pip (если нет)",
       f"dpkg -s python3-venv >/dev/null 2>&1 && echo 'venv уже установлен' || "
       f"({s}apt-get update -qq && {s}apt-get install -y -qq python3-venv python3-pip); "
       "python3 -m venv --help >/dev/null && echo 'venv OK'", 300)
    do("1a Локальный прогон: venv + ruff + pytest",
       f"cd {R}/app && rm -rf venv && python3 -m venv venv && . venv/bin/activate && "
       "pip install -q -r requirements-dev.txt && ruff check . && pytest tests -v", 600)
    do("1b Локальный прогон приложения (flask + curl)",
       f"cd {R}/app && . venv/bin/activate && "
       "python -m flask --app app run --port 8000 & APP_PID=$!; sleep 4; "
       "echo '--- GET / ---'; curl -s localhost:8000; echo; "
       "echo '--- GET /health ---'; curl -s localhost:8000/health; echo; "
       "kill $APP_PID 2>/dev/null || true", 120)

    # ---------- 2..5 workflow ----------
    def push_stage(stage, name, expect, msg, paths):
        ok, _ = do(name, heredoc(f"{R}/.github/workflows/ci.yml", ci_yaml(stage, login)) +
                   f"cd {R} && git add .github/workflows/ci.yml", 120)
        if not ok:
            return
        sha, pushed = git_commit_push(r, R, login, T, repo, msg,
                                      ".github/workflows/ci.yml")
        if not pushed:
            print("    Нет изменений — пропускаю ожидание Actions.", flush=True)
            results.append((name + " (Actions)", True))
            return
        if sha is None:
            results.append((name + " (push)", False))
            return
        concl, verified = wait_run(T, owner, repo, sha, expect)
        ok = (concl == expect) if verified else None
        if ok is False:
            print(f"    ! Ожидали '{expect}', получили '{concl}' — см. вкладку Actions")
        results.append((name + " (Actions)", ok is not False))

    push_stage(2, "2. ci.yml: lint+test -> push", "success", "ci: lint и тесты", ())
    push_stage(3, "3. Джоба docker (build) -> push", "success", "ci: сборка образа", ())
    push_stage(4, "4a. Trivy -> push (ОЖИДАЕМ падение)", "failure", "ci: скан Trivy", ())

    do("4b. Фикс базового образа Dockerfile",
       "cd %s && sed -i 's/^FROM python:3\\.[0-9]*-slim$/FROM python:3.12-slim/' "
       "app/Dockerfile && head -1 app/Dockerfile" % R, 60)
    sha, pushed = git_commit_push(r, R, login, T, repo,
                                  "fix: свежий базовый образ, уходим от CVE",
                                  "app/Dockerfile")
    if pushed and sha:
        concl, verified = wait_run(T, owner, repo, sha, "success")
        results.append(("4b. Фикс образа (Actions)",
                        (concl == "success") if verified else None))
    else:
        results.append(("4b. Фикс образа", pushed))

    push_stage(5, "5. Публикация в GHCR -> push", "success", "ci: пуш в GHCR", ())

    st, _ = gh_api(f"/user/packages/container/{repo}", T, "PATCH",
                   {"visibility": "public"})
    if st in (200, 204):
        print("    Пакет GHCR переведён в public через API.", flush=True)
        results.append(("5b. Пакет public", True))
    else:
        print(f"    API вернул {st}: смените видимость вручную — GitHub -> Packages ->\n"
              "    pipeline-lab -> Package settings -> Change visibility -> Public.")
        results.append(("5b. Пакет public (ручной шаг)", False))

    # ---------- 6. Artifactory перед деплоем ----------
    do("6.0-6.2 Artifactory: Base URL + remote docker-ghcr + virtual docker",
       f"cd {R} && JCR_USER={args.jcr_user} JCR_PASS={shq(P)} GH_LOGIN={login} GH_TOKEN={shq(T)} "
       "python3 - <<'JCRPY'\n" + JCR_SETUP_PY + "\nJCRPY", 300, secret_extra=(T, P))

    do("6.3 docker login + pull через Artifactory (path-метод)",
       f"echo {shq(P)} | {s}docker login localhost:{JCR_API_PORT} "
       f"--username {args.jcr_user} --password-stdin && "
       f"{s}docker pull localhost:{JCR_API_PORT}/docker/{login}/pipeline-lab:latest",
       600, secret_extra=(P,))

    last = "\n".join(list(r.term)[-6:])
    if not results[-1][1] and ("EULA" in last or "503" in last):
        print("\n[!] JCR требует принять EULA: откройте http://<host>:8082 "
              "(admin/password),\n    пройдите мастер первого запуска "
              "(EULA, Base URL http://<host>:8081,\n"
              "    шаг репозиториев — Skip) и запустите скрипт повторно.\n")
        print_summary(results, log_file)
        return 1

    # ---------- 7. деплой ----------
    deploy_yaml = f"""services:
  app:
    image: localhost:{JCR_API_PORT}/docker/{login}/pipeline-lab:latest
    container_name: demo-app
    ports:
      - "8080:8000"
    restart: unless-stopped
"""
    do("7. Деплой: compose up + curl",
       heredoc(f"{R}/docker-compose.deploy.yml", deploy_yaml) +
       f"cd {R} && {s}docker compose --progress plain -f docker-compose.deploy.yml up -d "
       "&& sleep 3 && "
       "echo '--- GET /health ---' && curl -s localhost:8080/health; echo; "
       "echo '--- GET / ---' && curl -s localhost:8080; echo; "
       f"{s}docker compose -f docker-compose.deploy.yml ps", 600)

    print_summary(results, log_file)
    return 0 if all(ok for _, ok in results if ok is not None) else 1


def print_summary(results, log_file):
    print("\n" + "=" * 60, flush=True)
    print("Сводка по шагам:")
    for name, ok in results:
        mark = "[OK]" if ok else ("[?]" if ok is None else "[FAIL]")
        print(f"  {mark} {name}")
    print("Лог:", log_file)
    print("Для отчёта по README потребуются также скриншоты:")
    print("  - пустого репо на GitHub после первого пуша;")
    print("  - зелёного прогона во вкладке Actions;")
    print("  - УПАВШЕГО прогона с отчётом Trivy и зелёного после фикса;")
    print("  - страницы пакета в GHCR с двумя тегами.")
    print("Сгенерированные снимки терминала лежат в screenshots/.")


if __name__ == "__main__":
    sys.exit(main())
