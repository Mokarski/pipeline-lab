#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
prepare_server.py — подготовка удалённого Linux-сервера к лабам
pipeline-lab-students: git, Docker + compose plugin, Python 3.10+, JFrog CLI.

Возможности:
  * подключение по SSH (пароль или ключ) через paramiko;
  * выполнение шагов подготовки с проверкой того, что уже установлено;
  * полный лог консоли с метками времени  -> logs/prepare_*.log;
  * PNG-снимок терминала после каждого шага -> screenshots/step_XX_*.png.

Зависимости локально:  pip install paramiko pillow
Запуск:
  python prepare_server.py --host 1.2.3.4 --user root --password secret
  python prepare_server.py --host 1.2.3.4 --user ubuntu --key ~/.ssh/id_rsa
Опции: --no-hello  (не запускать проверочный docker run hello-world)
       --repo-dir /opt/lab  (куда клонировать репозиторий, по умолчанию ~)
"""

import argparse
import datetime as dt
import re
import sys
import textwrap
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

REPO_URL = "https://github.com/vladoky/pipeline-lab-students.git"
LINE_COLORS = {
    "ok":    (92, 219, 103),
    "fail":  (240, 113, 120),
    "info":  (96, 165, 250),
    "cmd":   (230, 230, 230),
}
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


# ---------------------------------------------------------------- SSH-слой
class SSHRunner:
    """Выполняет команды на удалённом сервере, пишет лог и держит буфер терминала."""

    def __init__(self, host: str, port: int, user: str,
                 password: str | None, key_path: str | None,
                 log_file: Path):
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        kwargs = dict(hostname=host, port=port, username=user,
                      look_for_keys=False, allow_agent=False, timeout=15)
        if key_path:
            kwargs["pkey"] = paramiko.RSAKey.from_private_key_file(key_path)
        else:
            kwargs["password"] = password
        client.connect(**kwargs)
        self.client = client
        self.user = user
        self.sudo = "" if user == "root" else "sudo "
        self.log = open(log_file, "a", encoding="utf-8")
        self.term_buffer: deque[str] = deque(maxlen=28)

    # --- низкоуровневый запуск с потоковым чтением вывода ---
    def run(self, cmd: str, timeout: int = 600) -> tuple[int, str]:
        stamp = dt.datetime.now().strftime("%H:%M:%S")
        self._log(f"[{stamp}] $ {cmd}")
        self.term_buffer.append(f"$ {cmd}")

        chan = self.client.get_transport().open_session()
        chan.get_pty()                      # pty склеивает stdout и stderr
        chan.settimeout(timeout)
        chan.exec_command(cmd)

        output = ""
        while True:
            if chan.recv_ready():
                chunk = chan.recv(4096).decode("utf-8", errors="replace")
                output += chunk
                self._log(chunk, raw=True)
                for line in chunk.replace("\r", "\n").split("\n"):
                    line = line.strip()
                    if line:
                        self.term_buffer.append(line)
            if chan.exit_status_ready() and not chan.recv_ready():
                break
        code = chan.recv_exit_status()
        chan.close()
        return code, output

    def _log(self, text: str, raw: bool = False) -> None:
        for line in text.replace("\r", "").split("\n"):
            if raw and not line.strip():
                continue
            ts = "" if raw else None
            if ts is None:
                self.log.write(f"{line}\n" if raw else f"{line}\n")
            else:
                self.log.write(f"[{ts}] {line}\n")
        self.log.flush()

    # --- шаг подготовки: заголовок, выполнение, снимок, статус ---
    def step(self, name: str, cmd: str, timeout: int = 600,
             shot_dir: Path | None = None, index: int = 0) -> tuple[bool, str]:
        print(f"\n==> {name}")
        self._log(f"\n===== {name} =====")
        code, out = self.run(cmd, timeout=timeout)
        ok = code == 0
        mark = "[OK]" if ok else f"[FAIL, exit {code}]"
        print(f"    {mark}")
        self._log(f"===== {name}: {mark} =====")
        if shot_dir and HAVE_PIL:
            render_terminal(self.term_buffer, shot_dir / f"step_{index:02d}_{safe(name)}.png", name)
        return ok, out


def safe(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]+", "_", name.lower())[:40]


# ------------------------------------------------------------- PNG-снимок
def _load_font(size: int = 13):
    for p in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/dejavu/DejaVuSansMono.ttf",
        "C:/Windows/Fonts/consola.ttf",
        "/System/Library/Fonts/Menlo.ttc",
    ):
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return ImageFont.load_default()


def render_terminal(buf: deque[str], path: Path, title: str) -> None:
    """Рендерит снимок терминала (последние строки сессии) в PNG."""
    if not HAVE_PIL:
        return
    W, pad, line_h = 960, 18, 20
    lines = list(buf)[-24:]
    height = pad * 3 + 26 + line_h * max(len(lines), 4)
    img = Image.new("RGB", (W, height), (26, 29, 35))
    d = ImageDraw.Draw(img)
    # шапка окна терминала
    d.rectangle([0, 0, W, 26], fill=(48, 52, 60))
    for i, c in enumerate((238, 108, 77, 246, 191, 79, 92, 219, 103)):
        d.ellipse([12 + i * 16, 9, 22 + i * 16, 19], fill=(c, c % 256, c))  # noqa: упрощённые точки
    d.text((70, 5), f"ssh — {title}", fill=(200, 205, 212), font=_load_font(12))
    # тело
    font = _load_font(13)
    y = pad + 26
    for line in lines:
        color = LINE_COLORS["cmd"] if line.startswith("$ ") else (170, 178, 189)
        d.text((pad, y), ANSI_RE.sub("", line)[:120], fill=color, font=font)
        y += line_h
    img.save(path)


# ------------------------------------------------------------ сами шаги
def build_steps(runner: SSHRunner, repo_dir: str, with_hello: bool) -> list[tuple[str, str, int]]:
    s = runner.sudo
    steps = [
        ("Система и дистрибутив",
         "cat /etc/os-release | head -3; uname -m", 30),
        ("Существующие инструменты",
         "for c in git docker python3 pip3 jf; do command -v $c >/dev/null 2>&1 "
         "&& echo \"$c: $($c --version 2>&1 | head -1)\" || echo \"$c: НЕ НАЙДЕН\"; done", 60),
    ]
    steps.append(("Установка/обновление git",
                  f"{s}apt-get install -y git || {s}dnf install -y git", 300))
    steps.append(("Установка Docker (get.docker.com)",
                  f"curl -fsSL https://get.docker.com | {s}sh", 900))
    steps.append(("Запуск Docker-демона",
                  f"{s}systemctl enable --now docker && {s}systemctl is-active docker", 60))
    steps.append(("Права на docker без sudo",
                  f"getent group docker || {s}groupadd docker; "
                  f"{s}usermod -aG docker {runner.user}", 60))
    steps.append(("Проверка Docker",
                  f"{s}docker --version && {s}docker compose version", 60))
    steps.append(("Проверка Python (нужно 3.10+)",
                  "python3 --version", 30))
    steps.append(("Установка JFrog CLI",
                  f"curl -fL https://install-cli.jfrog.io | {s}bash || "
                  f"curl -fL https://getcli.jfrog.io | {s}sh", 300))
    steps.append(("Клонирование репозитория",
                  f"test -d {repo_dir}/.git && cd {repo_dir} && git pull "
                  f"|| git clone {REPO_URL} {repo_dir}", 300))
    if with_hello:
        steps.append(("Пробный запуск контейнера",
                      f"{s}docker run --rm hello-world", 300))
    return steps


def main() -> int:
    ap = argparse.ArgumentParser(description="Подготовка сервера к pipeline-lab-students")
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=22)
    ap.add_argument("--user", required=True)
    auth = ap.add_mutually_exclusive_group(required=True)
    auth.add_argument("--password")
    auth.add_argument("--key")
    ap.add_argument("--repo-dir", default=None, help="куда клонировать репозиторий")
    ap.add_argument("--no-hello", action="store_true", help="пропустить docker run hello-world")
    args = ap.parse_args()

    repo_dir = args.repo_dir or f"/home/{args.user}/pipeline-lab-students"
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    log_dir = Path("logs"); log_dir.mkdir(exist_ok=True)
    shot_dir = Path("screenshots"); shot_dir.mkdir(exist_ok=True)
    log_file = log_dir / f"prepare_{ts}.log"

    print(f"Подключение к {args.host}:{args.port} под {args.user}...")
    runner = SSHRunner(args.host, args.port, args.user, args.password, args.key, log_file)
    print(f"Лог: {log_file}\nСнимки: {shot_dir}/")

    results = []
    for i, (name, cmd, tmo) in enumerate(build_steps(runner, repo_dir, not args.no_hello), 1):
        ok, out = runner.step(name, cmd, timeout=tmo, shot_dir=shot_dir, index=i)
        results.append((name, ok))
        if not ok and name.startswith(("Установка Docker", "Запуск Docker")):
            print("    Docker не поднялся — дальнейшие шаги, скорее всего, тоже упадут.")

    # сводка
    print("\n" + "=" * 60)
    failed = [n for n, ok in results if not ok]
    if failed:
        print(f"Проблемы: {', '.join(failed)}")
        print("Разберите лог:", log_file)
        return 1
    print(f"Готово! Репозиторий: {repo_dir}")
    print("ВАЖНО: чтобы docker работал без sudo, перезайдите на сервер по SSH"
          " (добавление в группу docker применяется при новом входе).")
    print("Дальше по лабе: экспортируйте GH_TOKEN (токен GitHub с правами"
          " read:packages, write:packages) и настройте `jf c add` для Artifactory.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
