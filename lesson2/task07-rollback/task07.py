#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
task07 (v4): деплой тега demo-app + curl-проверка.
v4: docker login и docker pull с ретраями (слой сохранён — докачаем),
деплой из уже локального образа (compose up -d без --pull always).
"""
import argparse, shlex, time, socket
import paramiko

R = "/home/root/pipeline-lab-students"
DEPLOY = R + "/docker-compose.deploy.yml"
LOG = "/tmp/task07_deploy.log"
PULLLOG = "/tmp/task07_pull.log"


class Conn:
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
                print("  [i] разрыв соединения (%s), попытка %d/%d"
                      % (type(ex).__name__, attempt, retries))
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


def poll_process(conn, log, marker, max_iter, label):
    """Ждать завершения фоновой команды по логу; печатать новые строки."""
    shown = set()
    for i in range(1, max_iter + 1):
        time.sleep(10)
        _, out, _ = conn.run("cat %s 2>/dev/null; echo ===; pgrep -f '%s' >/dev/null && echo BUSY || echo DONE"
                             % (log, marker), 30, show=0)
        log_part, _, state = out.partition("===")
        for n, ln in enumerate([l for l in log_part.strip().splitlines() if l]):
            if n not in shown:
                shown.add(n)
                print("  | " + ln[:180])
        if "DONE" in state:
            return i * 10
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="192.168.28.55")
    ap.add_argument("--user", default="root")
    ap.add_argument("--password", required=True)
    ap.add_argument("--image", required=True)
    ap.add_argument("--expect", default=None)
    ap.add_argument("--registry-login", default=None)
    args = ap.parse_args()

    conn = Conn(args.host, args.user, args.password)
    conn.connect()
    print("Подключение к %s…\n" % args.host)

    # 0. Образ из JCR — реестр локальный, логин/pull не нужны
    is_jcr = (":8082/" in args.image) or (":8081/" in args.image)
    if is_jcr:
        print("==> 0. Образ из JCR — проверяю готовность реестра…")
        ready = False
        for i in range(1, 21):
            _, out, _ = conn.run("curl -s -m 5 -o /dev/null -w '%{http_code}' http://localhost:8082/v2/", 15, show=0)
            if out.strip() in ("200", "401"):
                print("  реестр готов (HTTP %s)" % out.strip()); ready = True; break
            if i == 1:
                conn.run("cd %s && docker compose -f docker-compose.yml up -d" % R, 120, show=3)
            print("  [%02d] реестр стартует…" % i)
            time.sleep(30)
        if not ready:
            print("  [!] реестр не поднялся за 10 минут"); return

    # 1. Логин в сторонний реестр — с ретраями
    if args.registry_login and not is_jcr:
        u, p = args.registry_login.split(":", 1)
        print("==> 0b. docker login ghcr.io (ретраи, до 10 попыток)")
        ok = False
        for i in range(1, 11):
            code, _, _ = conn.run("printf '%s' %s | docker login ghcr.io --username %s --password-stdin"
                                  % (sh(p), sh(p), sh(u)), 60, show=0)
            if code == 0:
                print("  [OK] логин прошёл (попытка %d)" % i); ok = True; break
            print("  [%02d] логин не прошёл — сеть шумит, повтор через 20 с" % i)
            time.sleep(20)
        if not ok:
            print("  [!] логин так и не прошёл — попробуйте позже или проверьте токен")
            return

    # 2. Упорный pull (только для внешних образов; слои докачиваются между попытками)
    if not is_jcr:
        print("==> 0c. docker pull %s (до 12 попыток, слои сохраняются)" % args.image)
        ok = False
        for i in range(1, 13):
            conn.run("rm -f %s; true" % PULLLOG, 10, show=0)
            conn.fire("nohup sh -c 'docker pull %s' > %s 2>&1 &" % (sh(args.image), PULLLOG))
            spent = poll_process(conn, PULLLOG, "docker pull", 30, "pull")
            _, out, _ = conn.run("tail -n 2 %s" % PULLLOG, 15, show=0)
            if "Downloaded newer image" in out or "Image is up to date" in out:
                print("  [OK] образ скачан (попытка %d)" % i); ok = True; break
            if spent is None:
                print("  [%02d] pull не завершился за 5 мин — докачиваем следующей попыткой" % i)
            else:
                print("  [%02d] pull прерван сетью — повтор (уже скачанные слои сохранены)" % i)
            time.sleep(15)
        if not ok:
            print("  [!] образ не удалось скачать за все попытки — сеть до ghcr.io перегружена.")
            print("      Запустите скрипт позже той же командой — начнёт с того места,")
            print("      где остановился (докачка слоёв).")
            return

    # 3. Правка compose
    print("\n==> 1. Правка docker-compose.deploy.yml")
    conn.run("sed -E -i 's#^[[:space:]]*image:.*#    image: %s#' %s" % (sh(args.image), DEPLOY), 20, show=0)
    conn.run("grep -n 'image:' %s" % DEPLOY, 20, show=2)
    _, out, _ = conn.run("docker compose -f %s -p demo-deploy config --quiet && echo YAML_OK" % DEPLOY, 30, show=0)
    if "YAML_OK" not in out:
        print("  [!] YAML невалиден"); return

    # 4. Деплой из уже скачанного образа (без --pull always!)
    print("\n==> 2. Деплой (compose up -d, образ уже локальный)")
    t0 = time.time()
    conn.run("docker rm -f demo-app 2>/dev/null; true", 30, show=0)
    conn.fire("cd %s && nohup sh -c 'docker compose -f %s -p demo-deploy up -d' > %s 2>&1 &"
              % (R, DEPLOY, LOG))
    spent = poll_process(conn, LOG, "docker compose", 12, "deploy")
    _, out, _ = conn.run("tail -n 3 %s" % LOG, 15, show=2)
    dt = time.time() - t0
    _, out, _ = conn.run("docker ps --filter name=demo-app --format '{{.Image}} {{.Status}}'", 30, show=0)
    if "Up" not in out:
        print("  [!] контейнер не поднялся:"); return
    print("  (время деплоя: %.1f с)" % dt)

    # 5. curl-проверка с ретраями
    print("\n==> 3. Проверка curl (до 30 с)")
    body = ""
    for i in range(1, 16):
        code, out, _ = conn.run("curl -sf -m 5 http://localhost:8080/health && echo && "
                                "curl -sf -m 5 http://localhost:8080/", 30, show=0)
        if code == 0:
            body = out.strip(); break
        time.sleep(2)
    if not body:
        print("  [!] сервис не ответил:")
        conn.run("docker ps -a --format 'table {{.Names}}\\t{{.Image}}\\t{{.Status}}'", 30, show=6)
        conn.run("docker logs --tail 20 demo-app 2>&1", 60, show=10)
        return
    print("  --- ответ сервиса ---")
    for ln in body.splitlines()[:6]:
        print("    " + ln[:200])
    if args.expect and args.expect in body:
        print("\n  [OK] в ответе есть ожидаемая версия: %s" % args.expect)
    elif args.expect:
        print("\n  [!] ожидания %s в ответе нет — сверьте вывод вручную" % args.expect)


if __name__ == "__main__":
    main()
