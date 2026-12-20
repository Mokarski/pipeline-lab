#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""common.py — общий слой для раннеров lesson2 (SSH, GitHub API, git, ci.yml).

Зависимости локально: pip install paramiko pillow
Запуск любого задания:
  python taskNN.py --host IP --user root --password SECRET \
      --gh-login ЛОГИН --gh-token ghp_xxx [--repo-dir ~/pipeline-lab-students] [--quiet]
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
from types import SimpleNamespace

try:
    import paramiko
except ImportError:
    sys.exit("Нет модуля paramiko. Установите: pip install paramiko pillow")

try:
    from PIL import Image, ImageDraw, ImageFont
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False

HEARTBEAT_S = 15
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
NOISE_RE = re.compile(
    r"^\s*(Pulling|Waiting|Created|Starting|Running|Error|ok|done)\b|"
    r"^\s*\d+(\.\d+)?[kMGT]?B/?\d+|"
    r"^\s*(Pulling fs layer|Download complete|Extracting|Downloading)"
    r"(\s*\[)?\s*>?\s*={0,40}")


class SSHRunner:
    """SSH-раннер: печать вывода онлайн, heartbeat, лог-файл, снимки терминала."""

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
        self.client, self.user = client, user
        self.sudo = "" if user == "root" else "sudo "
        self.log = open(log_file, "a", encoding="utf-8")
        self.term = deque(maxlen=28)
        self.quiet = quiet

    def run(self, cmd, timeout=600, secrets=()):
        disp = cmd
        for s in secrets:
            if s:
                disp = disp.replace(s, "***")
        head = disp.split("\n")[0][:120]
        self._c("  $ " + head + (" …" if "\n" in cmd else ""))
        self._log("$ " + head + (" …" if "\n" in cmd else ""))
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
                self._c("  … жив, команда выполняется %d с" % int(time.time() - started))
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
        self._c("\n==> [%s] %s" % (dt.datetime.now().strftime("%H:%M:%S"), name))
        self._log("\n===== %s =====" % name)
        t0 = time.time()
        code, out = self.run(cmd, timeout=timeout, secrets=secrets)
        secs = time.time() - t0
        ok = code == 0
        mark = "[OK]" if ok else "[FAIL, exit %d]" % code
        self._c("  %s  (%.1f с)" % (mark, secs))
        self._log("===== %s: %s (%.1f с) ====="
                  % (name, "OK" if ok else "FAIL %d" % code, secs))
        if shot_dir and HAVE_PIL:
            render_terminal(self.term, shot_dir / ("step_%02d_%s.png" % (index, safe(name))), name)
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
    d.text((70, 5), "ssh — %s" % title, fill=(200, 205, 212), font=_font(12))
    font, y = _font(), pad + 26
    for line in lines:
        color = (235, 235, 235) if line.startswith("$ ") else (170, 178, 189)
        d.text((pad, y), ANSI_RE.sub("", line)[:118], fill=color, font=font)
        y += lh
    img.save(path)


def gh_api(path, token, method="GET", data=None):
    req = urllib.request.Request(
        "https://api.github.com" + path, method=method,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Authorization": "token " + token,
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


def wait_run(token, owner, repo, sha, timeout=1800):
    """Ждёт завершения прогона по sha. -> (conclusion|None, verified, run_id)."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        st, data = gh_api("/repos/%s/%s/actions/runs?head_sha=%s&per_page=5" % (owner, repo, sha), token)
        if st == 200 and data.get("workflow_runs"):
            run = data["workflow_runs"][0]
            rid = run["id"]
            if run.get("status") == "completed":
                return run.get("conclusion"), True, rid
            if int(time.time() - t0) % 60 < 10:
                print("    Actions ещё идёт: %s (%d с)" % (run.get("status"), int(time.time() - t0)), flush=True)
        time.sleep(10)
    print("    Таймаут ожидания Actions.", flush=True)
    return None, False, None


def run_jobs(token, owner, repo, run_id):
    """Список джоб прогона: [(name, seconds, job_id)]."""
    if not run_id:
        return []
    st, data = gh_api("/repos/%s/%s/actions/runs/%s/jobs?per_page=20" % (owner, repo, run_id), token)
    out = []
    for j in data.get("jobs", []):
        try:
            s = dt.datetime.fromisoformat(j["started_at"].replace("Z", "+00:00"))
            e = dt.datetime.fromisoformat(j["completed_at"].replace("Z", "+00:00"))
            secs = (e - s).total_seconds()
        except (KeyError, ValueError):
            secs = None
        out.append((j.get("name", "?"), secs, j.get("id")))
    return out


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def fetch_job_log(token, owner, repo, job_id):
    """Лог джобы. API отвечает 302 на blob-хранилище; на второй хоп
    заголовок Authorization пересылать нельзя — blob его отвергает."""
    url = "https://api.github.com/repos/%s/%s/actions/jobs/%s/logs" % (owner, repo, job_id)
    req = urllib.request.Request(url, headers={
        "Authorization": "token " + token,
        "User-Agent": "pipeline-lab-script"})
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=60) as r:
            return r.status, ANSI_RE.sub("", r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        loc = e.headers.get("Location") if e.headers else None
        if e.code in (301, 302, 307) and loc:
            try:
                r2 = urllib.request.Request(loc, headers={"User-Agent": "pipeline-lab-script"})
                with urllib.request.urlopen(r2, timeout=120) as rr:
                    return rr.status, ANSI_RE.sub("", rr.read().decode("utf-8", "replace"))
            except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError):
                return 0, ""
        return e.code, ""
    except (urllib.error.URLError, TimeoutError):
        return 0, ""


def dispatch_workflow(token, owner, repo, wf="ci.yml"):
    st, _ = gh_api("/repos/%s/%s/actions/workflows/%s/dispatches" % (owner, repo, wf),
                   token, "POST", {"ref": "main"})
    return st in (204, 200)


# =========================================================== git
def shq(x):
    return "'" + x.replace("'", "'\\''") + "'"


def heredoc(path, content, delim="EOFX"):
    return "mkdir -p $(dirname %s) && cat > %s <<'%s'\n%s%s\n" % (path, path, delim, content, delim)


def git_commit_push(r, repo_dir, gh_login, gh_token, repo_name, msg, *paths):
    """Коммитит пути (или всё) и пушит. -> (sha|None, pushed)."""
    adds = " ".join(paths) if paths else "-A"
    _, old = r.run("git -C %s rev-parse HEAD" % repo_dir, 30)
    old = old.strip()
    cmd = ("cd %s && git config user.email '%s@users.noreply.github.com' && "
           "git config user.name '%s' && git add %s && git commit -m %s || echo 'нет изменений'"
           % (repo_dir, gh_login.lower(), gh_login, adds, shq(msg)))
    r.run(cmd, 120)
    _, new = r.run("git -C %s rev-parse HEAD" % repo_dir, 30)
    new = new.strip()
    if new == old and old:
        return new, False
    code, out = r.run("cd %s && git push origin main" % repo_dir, 300, secrets=(gh_token,))
    if code != 0 and ("fetch first" in out.lower() or "non-fast-forward" in out.lower()):
        # локальная ветка отстала от remote — ребейзим и пушим повторно
        r.run("cd %s && git pull --rebase origin main" % repo_dir, 300, secrets=(gh_token,))
        _, new2 = r.run("git -C %s rev-parse HEAD" % repo_dir, 30)
        if new2.strip():
            new = new2.strip()
        code, out = r.run("cd %s && git push origin main" % repo_dir, 300, secrets=(gh_token,))
    return (new if code == 0 else None), code == 0


# =========================================================== ci.yml (lesson2)
LINT_JOB = """  lint-test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
          cache: pip
          cache-dependency-path: app/requirements-dev.txt

      - run: pip install -r app/requirements-dev.txt
      - run: ruff check app
      - run: pytest app/tests -v
"""

LOGIN_STEP = """      - name: Login to GHCR
        uses: docker/login-action@v3
        with:
          registry: ghcr.io
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}
"""

META_STEP = """      - name: Docker meta
        id: meta
        uses: docker/metadata-action@v5
        with:
          images: __IMAGE__
          tags: |
            type=sha
            type=semver,pattern={{version}}
            type=raw,value=latest,enable={{is_default_branch}}

      - name: Resolve APP_VERSION
        id: ver
        run: echo "value=${GITHUB_REF_NAME#v}" >> "$GITHUB_OUTPUT"

      - name: Build and push
        uses: docker/build-push-action@v6
        with:
          context: app
          push: true
          build-args: APP_VERSION=${{ steps.ver.outputs.value }}
          tags: ${{ steps.meta.outputs.tags }}
          labels: ${{ steps.meta.outputs.labels }}
          cache-from: type=gha
          cache-to: type=gha,mode=max
"""

PLAIN_BUILD_STEP = """      - name: Build and push
        uses: docker/build-push-action@v6
        with:
          context: app
          push: true
          build-args: APP_VERSION=${{ github.sha }}
          tags: |
            __IMAGE__:${{ github.sha }}
            __IMAGE__:latest
          cache-from: type=gha
          cache-to: type=gha,mode=max
"""

SCAN_TAG_STEP = """      - name: Compute scan tag
        id: scand
        run: echo "tag=__IMAGE__:sha-${GITHUB_SHA::7}" >> "$GITHUB_OUTPUT"
"""


def trivy_block(features):
    f = set(features)
    sev = "CRITICAL" if "trivy_sev_critical" in f else "CRITICAL,HIGH"
    s = "\n"
    if "metadata" in f:
        s += SCAN_TAG_STEP.replace("__IMAGE__", "__IMAGE__") + "\n"
        ref = "${{ steps.scand.outputs.tag }}"
    else:
        ref = "__IMAGE__:${{ github.sha }}"
    s += ("      - name: Trivy scan\n"
          "        uses: aquasecurity/trivy-action@v0.36.0\n"
          "        with:\n"
          "          image-ref: %s\n"
          "          format: table\n"
          '          exit-code: "1"\n'
          '          severity: "%s"\n' % (ref, sev))
    if "trivy_ignore_unfixed" in f:
        s += "          ignore-unfixed: true\n"
    if "trivy_ignores" in f:
        s += "          trivyignores: .trivyignore\n"
    return s


def docker_job(features, image):
    f = set(features)
    s = ("  docker:\n    needs: lint-test\n    runs-on: ubuntu-latest\n    steps:\n"
         "      - uses: actions/checkout@v4\n\n"
         "      - name: Set up Buildx\n        uses: docker/setup-buildx-action@v3\n\n"
         + LOGIN_STEP + "\n")
    body = (META_STEP if "metadata" in f else PLAIN_BUILD_STEP)
    body = body.replace("__IMAGE__", image)
    if "metadata" not in f:
        body = body.replace("__IMAGE__", image)
    s += body
    if "trivy" in f:
        s += trivy_block(f).replace("__IMAGE__", image)
    return s


SMOKE_JOB = """

  smoke:
    needs: docker
    runs-on: ubuntu-latest
    steps:
      - name: Login to GHCR
        uses: docker/login-action@v3
        with:
          registry: ghcr.io
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}

      - name: Run and smoke-test container
        run: |
          docker run -d --name demo -p 8000:8000 __IMAGE__:sha-${GITHUB_SHA::7}
          ready=""
          for i in $(seq 1 15); do
            if curl -sf http://localhost:8000/health > /tmp/health.json; then ready=1; break; fi
            echo "attempt $i: service not ready, retry in 2s"
            sleep 2
          done
          if [ -z "$ready" ]; then
            echo "::error::smoke test failed: /health did not become ready"
            docker logs demo 2>&1 | tail -20 || true
            exit 1
          fi
          echo "--- GET /health ---"
          cat /tmp/health.json; echo
          curl -sf http://localhost:8000/ > /tmp/root.json || { echo "::error::GET / failed"; exit 1; }
          echo "--- GET / ---"
          cat /tmp/root.json; echo
          python3 - "${GITHUB_REF_NAME#v}" <<'CHECK'
          import json, sys
          h = json.load(open('/tmp/health.json'))
          r = json.load(open('/tmp/root.json'))
          exp = sys.argv[1]
          assert r.get('version') == exp, f'VERSION MISMATCH: {r.get("version")!r} != {exp!r}'
          print('smoke OK: /health reachable, version=' + exp)
          CHECK
"""


def ci_yaml(features, image):
    f = set(features)
    s = "name: ci\n\non:\n  push:\n    branches: [main]\n"
    if "metadata" in f:
        s += "    tags: ['v*']\n"
    s += "  workflow_dispatch:\n\npermissions:\n  contents: read\n  packages: write\n\njobs:\n"
    s += LINT_JOB + "\n" + docker_job(f, image)
    if "smoke" in f:
        s += SMOKE_JOB
    return s.replace("__IMAGE__", image)


def image_url(ctx):
    return "ghcr.io/%s/pipeline-lab" % ctx.login


def detect_features(r, R):
    code, out = r.run("cat %s/.github/workflows/ci.yml 2>/dev/null" % R, 30)
    f = set()
    if code == 0 and "jobs:" in out:
        if "cache: pip" in out:
            f.add("cache")
        if "metadata-action" in out:
            f.add("metadata")
        if "trivy-action" in out:
            f.add("trivy")
        if "ignore-unfixed: true" in out:
            f.add("trivy_ignore_unfixed")
        if "trivyignores" in out:
            f.add("trivy_ignores")
        if "\n  smoke:" in out:
            f.add("smoke")
    return f


# =========================================================== каркас раннера
def build_argparser(desc):
    ap = argparse.ArgumentParser(description=desc)
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=22)
    ap.add_argument("--user", required=True)
    auth = ap.add_mutually_exclusive_group(required=True)
    auth.add_argument("--password")
    auth.add_argument("--key")
    ap.add_argument("--repo-dir", default=None)
    ap.add_argument("--repo-name", default="pipeline-lab")
    ap.add_argument("--gh-login", required=True, help="логин GitHub (строчными!)")
    ap.add_argument("--gh-token", required=True, help="PAT: repo + write:packages")
    ap.add_argument("--jcr-user", default="admin")
    ap.add_argument("--jcr-password", default="password")
    ap.add_argument("--quiet", action="store_true")
    return ap


def connect(args, tag):
    login = args.gh_login.lower()
    R = args.repo_dir or "/home/%s/pipeline-lab-students" % args.user
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    Path("logs").mkdir(exist_ok=True)
    Path("screenshots").mkdir(exist_ok=True)
    log_file = Path("logs") / ("lesson2_%s_%s.log" % (tag, ts))
    print("Подключение к %s:%s под %s…" % (args.host, args.port, args.user), flush=True)
    r = SSHRunner(args.host, args.port, args.user, args.password, args.key,
                  log_file, quiet=args.quiet)
    ctx = SimpleNamespace(host=args.host, user=args.user, login=login, owner=login,
                          R=R, repo=args.repo_name, token=args.gh_token,
                          jcr_user=args.jcr_user, jcr_pass=args.jcr_password,
                          log_file=log_file, shot_dir=Path("screenshots"), results=[])
    r._log("=== Запуск %s ===" % dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    r._log("host=%s:%s user=%s repo_dir=%s task=%s" % (args.host, args.port, args.user, R, tag))
    print("Лог: %s" % log_file, flush=True)
    print("Снимки: screenshots/", flush=True)
    return r, ctx


class Lab:
    def __init__(self, r, ctx):
        self.r, self.c = r, ctx

    def do(self, name, cmd, timeout=600, secret_extra=()):
        ok, out = self.r.step(name, cmd, timeout=timeout, shot_dir=self.c.shot_dir,
                              index=len(self.c.results) + 1,
                              secrets=(self.c.token,) + secret_extra)
        self.c.results.append((name, ok))
        return ok, out

    def commit_push(self, *paths, msg):
        return git_commit_push(self.r, self.c.R, self.c.login, self.c.token,
                               self.c.repo, msg, *paths)

    def ensure_run(self, sha, pushed, expect, wf="ci.yml", timeout=1800):
        """Дожидается прогона: по sha после пуша или через workflow_dispatch."""
        if pushed and sha:
            concl, verified, run_id = wait_run(self.c.token, self.c.owner, self.c.repo, sha, timeout=timeout)
        else:
            print("    Нет изменений в коммите — запускаю прогон через workflow_dispatch", flush=True)
            if not dispatch_workflow(self.c.token, self.c.owner, self.c.repo, wf):
                print("    [!] dispatch не удался — запустите прогон вручную", flush=True)
                return None, False, None
            _, sha_out = self.r.run("git -C %s rev-parse HEAD" % self.c.R, 30)
            sha = sha_out.strip()
            concl, verified, run_id = wait_run(self.c.token, self.c.owner, self.c.repo, sha, timeout=timeout)
        if verified:
            self.r._c("    Actions: %s  (https://github.com/%s/%s/actions/runs/%s)"
                      % (concl, self.c.owner, self.c.repo, run_id))
        if verified and expect and concl != expect:
            print("    ! Ожидали '%s', получили '%s'" % (expect, concl), flush=True)
        return concl, verified, run_id

    def log_of_job(self, run_id, name_sub):
        jobs = run_jobs(self.c.token, self.c.owner, self.c.repo, run_id)
        for name, secs, jid in jobs:
            if name_sub.lower() in name.lower():
                st, log = fetch_job_log(self.c.token, self.c.owner, self.c.repo, jid)
                if st == 200:
                    return log, secs
        return "", None


def print_summary(results, log_file):
    print("\n" + "=" * 60, flush=True)
    print("Сводка по шагам:")
    for name, ok in results:
        mark = "[OK]" if ok else ("[?]" if ok is None else "[FAIL]")
        print("  %s %s" % (mark, name))
    print("Лог:", log_file)


def finish(results, log_file):
    print_summary(results, log_file)
    return 0 if all(ok for _, ok in results if ok is not None) else 1


def shq_arg(x):
    return "'" + x.replace("'", "'\\''") + "'"


def run_server_py(lab, code, *argv, name="патч на сервере"):
    args = (" " + " ".join(shq_arg(a) for a in argv)) if argv else ""
    cmd = "cd %s && python3 - <<'PATCHPY'%s\n%s\nPATCHPY" % (lab.c.R, args, code)
    return lab.do(name, cmd, 120)


def report(title, lines):
    print("\n" + "=" * 62, flush=True)
    print(title)
    print("-" * 62)
    for line in lines:
        print(line)
    print("=" * 62, flush=True)


# =========================================================== разбор Trivy-таблицы
CVE_RE = re.compile(r"CVE-\d{4}-\d{4,7}")
VER_RE = re.compile(r"^\d[:.][\w.+~:=-]*$|^\d[\w.+~:=-]*$")


def parse_trivy_table(log_text):
    """Разбор таблицы Trivy из лога Actions.

    Реальный формат строки:
      2026-...Z │ pkg │ CVE-... │ SEV │ status │ installed │ fixed │ title
    (pkg/sev/status могут быть пустыми; на строках-продолжениях pkg
    наследуется с предыдущей строки)."""
    rows, seen = [], set()
    last_pkg = ""
    for raw in log_text.splitlines():
        if "│" not in raw:
            continue
        if not CVE_RE.search(raw):
            continue
        seg = raw[raw.index("│"):]
        cells = [c.strip() for c in seg.split("│")]
        if cells and cells[0] == "":
            cells = cells[1:]
        ci = next((i for i, c in enumerate(cells)
                   if re.fullmatch(r"CVE-\d{4}-\d{4,7}", c)), None)
        if ci is None:
            continue
        pkg = cells[0] if (ci >= 1 and cells[0]) else last_pkg
        last_pkg = pkg
        cve = cells[ci]
        tail = cells[ci + 1:]
        status = ""
        for c in tail:
            if c.lower() in ("fixed", "will_not_fix", "waiting",
                             "under_review", "unknown", "not_affected"):
                status = c.lower()
        vers = [c for c in tail if VER_RE.match(c)]
        inst = vers[0] if len(vers) >= 2 else ""
        fixed = vers[-1] if vers else ""
        key = (cve, pkg)
        if key in seen:
            continue
        seen.add(key)
        rows.append({"cve": cve, "pkg": pkg, "inst": inst,
                     "fixed": fixed, "status": status})
    return rows


def is_deb(pkg, inst):
    """True для deb/os-пакетов — их можно пиновать: apt install pkg=версия."""
    if pkg.startswith("lib") or pkg in ("openssl", "curl", "tar", "git", "zlib1g",
                                        "xz-utils", "libc6", "expat", "sqlite3",
                                        "login.defs", "passwd"):
        return True
    return ("deb" in inst) or (":" in inst and inst.split(":")[0].isdigit())


# =========================================================== серверные патчи
PY_PATCH_TABS = r"""
import sys
p = ".github/workflows/broken.yml"
s = open(p, encoding="utf-8").read()
n = s.count("\t")
s = s.replace("\t", "  ")
open(p, "w", encoding="utf-8").write(s)
print("tabs fixed:", n)
"""

PY_PATCH_LOWER = r"""
import re, sys
p = ".github/workflows/broken.yml"
s = open(p, encoding="utf-8").read()
s2 = re.sub(r"ghcr\.io/[^\s\"\n]+", lambda m: m.group(0).lower(), s)
n = 0 if s == s2 else 1
open(p, "w", encoding="utf-8").write(s2)
print("lowercase fixed:", n)
"""

PY_PATCH_LOGIN = r"""
import re, sys
p = ".github/workflows/broken.yml"
s = open(p, encoding="utf-8").read()
if "packages: write" not in s and "jobs:" in s:
    s = s.replace("jobs:", "permissions:\n  contents: read\n  packages: write\n\njobs:", 1)
    print("permissions добавлены")
if "docker login" not in s:
    lines = s.split("\n")
    done = False
    for i, l in enumerate(lines):
        if "docker push" in l and "docker login" not in l:
            indent = re.match(r"\s*", l).group(0)
            lines.insert(i, indent + "echo ${{ secrets.GITHUB_TOKEN }} | "
                                    "docker login ghcr.io -u ${{ github.actor }} --password-stdin")
            done = True
            break
    if not done:
        for i, l in enumerate(lines):
            if "build-push-action" in l and "uses:" in l:
                indent = re.match(r"\s*- ", l).group(0)
                block = (indent + "name: Login to GHCR\n"
                         indent + "  uses: docker/login-action@v3\n"
                         indent + "  with:\n"
                         indent + "    registry: ghcr.io\n"
                         indent + "    username: ${{ github.actor }}\n"
                         indent + "    password: ${{ secrets.GITHUB_TOKEN }}")
                lines.insert(i, block)
                done = True
                break
    s = "\n".join(lines)
    print("login вставлен" if done else "login НЕ вставлен — правьте вручную")
open(p, "w", encoding="utf-8").write(s)
"""

PY_PATCH_HEALTH_BREAK = r"""
import glob, re, sys
ins = 'return {"service": "demo-app", "status": "error"}, 500'
done = False
target = None
for f in glob.glob("app/*.py") + glob.glob("*.py"):
    try:
        lines = open(f, encoding="utf-8").read().split("\n")
    except Exception:
        continue
    if "/health" not in "\n".join(lines):
        continue
    for i, l in enumerate(lines):
        if "health" in l and "route(" in l:
            j = i
            while j + 1 < len(lines) and not lines[j + 1].lstrip().startswith("def "):
                j += 1
            if j + 1 < len(lines):
                d = len(lines[j + 1]) - len(lines[j + 1].lstrip())
                lines.insert(j + 2, " " * d + ins)
                done = True
                target = f
                break
    if done:
        break
if not done:
    for f in glob.glob("app/*.py"):
        lines = open(f, encoding="utf-8").read().split("\n")
        for i, l in enumerate(lines):
            if "def health" in l:
                d = len(l) - len(l.lstrip())
                lines.insert(i + 1, " " * d + ins)
                done = True
                target = f
                break
        if done:
            break
if not done:
    print("НЕ НАЙДЕН /health — пришлите вывод: ls app; cat app/*.py")
    sys.exit(3)
open(target, "w", encoding="utf-8").write("\n".join(lines))
print("сломано:", target)
"""

PY_PATCH_HEALTH_FIX = r"""
import glob, sys
needle = 'return {"service": "demo-app", "status": "error"}, 500'
done = False
for f in glob.glob("app/*.py") + glob.glob("*.py"):
    s = open(f, encoding="utf-8").read()
    if needle in s:
        s = s.replace(needle + "\n", "").replace(needle, "")
        open(f, "w", encoding="utf-8").write(s)
        print("восстановлено:", f)
        done = True
if not done:
    print("вставленная строка не найдена — возможно, уже восстановлено")
"""

PY_PATCH_DOCKERFILE = r"""
import sys
p = "app/Dockerfile"
s = open(p, encoding="utf-8").read()
pkgs = sys.argv[1:]
lines = s.split("\n")
from_idx = [i for i, l in enumerate(lines) if l.strip().startswith("FROM")]
if not from_idx:
    print("FROM не найден"); sys.exit(2)
run_line = ("RUN apt-get update && apt-get install -y --no-install-recommends "
            + " ".join(pkgs) + " && rm -rf /var/lib/apt/lists/*")
lines.insert(from_idx[-1] + 1, run_line)
open(p, "w", encoding="utf-8").write("\n".join(lines))
print("Dockerfile обновлён:", run_line)
"""
