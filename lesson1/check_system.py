#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
check_system.py — проверка состояния удалённого сервера по SSH:
  1. версия ОС
  2. число запущенных процессов
  3. число запущенных Docker-контейнеров (всего и запущенных)
  4. объём свободной RAM (и swap)
  5. объём свободного места на диске

Все ошибки обрабатываются: вместо трейсбеков — понятные сообщения
и подсказки. Подключение ретраится (--retries попыток с паузами).

Зависимости: pip install paramiko
Запуск:
  python check_system.py --host 1.2.3.4 --user root --password secret
  python check_system.py --host 1.2.3.4 --user ubuntu --key ~/.ssh/id_rsa
Опции:
  --json                 вывод результатов в JSON
  --log FILE             файл лога команд
  --connect-timeout N    таймаут подключения в секундах (по умолчанию 30)
  --retries N            число попыток подключения (по умолчанию 3)
  --retry-delay N        пауза между попытками в секундах (по умолчанию 10)
"""

import argparse
import datetime as dt
import json
import re
import socket
import sys

try:
    import paramiko
except Exception as e:
    sys.exit(f"Не удалось импортировать paramiko: {type(e).__name__}: {e}\n"
             "Проверьте установку: python -m pip install paramiko")

from paramiko.ssh_exception import SSHException, AuthenticationException
try:
    from paramiko.ssh_exception import (
        BadHostKeyException,
        NoValidConnectionsException,
    )
except ImportError:
    # В этой версии paramiko таких классов нет — заглушки, чтобы
    # обработчики except ниже не сломались.
    BadHostKeyException = SSHException
    NoValidConnectionsException = SSHException

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


# =========================================================== исключения
class CheckError(Exception):
    """Ожидаемая ошибка проверки — выводим сообщение без трейсбека."""


# =========================================================== SSH-слой
class SSHRunner:
    """Минималистичный исполнитель команд по SSH с обработкой ошибок."""

    def __init__(self, host, port, user, password=None, key_path=None,
                 log_file=None, connect_timeout=30, retries=3, retry_delay=10):
        self.host = host
        self.user = user
        self.sudo = "" if user == "root" else "sudo "
        self.log = open(log_file, "a", encoding="utf-8") if log_file else None
        self.client = self._connect(host, port, user, password, key_path,
                                    connect_timeout, retries, retry_delay)

    @staticmethod
    def _connect(host, port, user, password, key_path,
                 connect_timeout, retries, retry_delay):
        last_err = None
        for attempt in range(1, retries + 1):
            if attempt > 1:
                print(f"    Попытка {attempt} из {retries} через "
                      f"{retry_delay} с…", flush=True)
                import time
                time.sleep(retry_delay)
            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            kw = dict(hostname=host, port=port, username=user,
                      look_for_keys=False, allow_agent=False,
                      timeout=connect_timeout,
                      banner_timeout=connect_timeout,
                      auth_timeout=connect_timeout)
            if key_path:
                kw["pkey"] = paramiko.RSAKey.from_private_key_file(key_path)
            else:
                kw["password"] = password
            try:
                client.connect(**kw)
                return client
            except AuthenticationException:
                raise CheckError(
                    f"Отказ в авторизации для {user}@{host}.\n"
                    "    Проверьте логин, пароль/ключ и что root не запрещён\n"
                    "    в /etc/ssh/sshd_config (PermitRootLogin).")
            except (socket.timeout, TimeoutError) as e:
                last_err = e
                print(f"    [!] Попытка {attempt}: таймаут при подключении "
                      f"({connect_timeout} с). Сервер может быть перегружен",
                      flush=True)
            except NoValidConnectionsException as e:
                last_err = e
                print(f"    [!] Попытка {attempt}: порт {port} недоступен — "
                      "не отклоняется ли он файрволом?", flush=True)
            except (SSHException, socket.error, OSError) as e:
                # сюда попадает и «Error reading SSH protocol banner»:
                # баннер не пришёл вовремя — часто помогает повтор
                last_err = e
                print(f"    [!] Попытка {attempt}: ошибка SSH-протокола: "
                      f"{e}", flush=True)
        raise CheckError(
            f"Не удалось подключиться к {host}:{port} за {retries} попытки.\n"
            f"    Последняя ошибка: {type(last_err).__name__}: {last_err}\n"
            "    Частые причины: сервер выключен/перегружен, порт закрыт,\n"
            "    fail2ban заблокировал ваш IP после неудачных попыток,\n"
            "    медленный канал (увеличьте --connect-timeout).")

    def run(self, cmd, timeout=60):
        """Возвращает (код возврата, объединённый вывод stdout+stderr)."""
        try:
            _, stdout, stderr = self.client.exec_command(cmd, timeout=timeout)
            out = stdout.read().decode("utf-8", errors="replace")
            err = stderr.read().decode("utf-8", errors="replace")
            code = stdout.channel.recv_exit_status()
        except (SSHException, socket.timeout, TimeoutError) as e:
            # канал умер посреди команды (например, OOM-killer прибил sshd-сессию)
            if self.log:
                self.log.write(f"$ {cmd}\nERROR: {e}\n")
                self.log.flush()
            return -1, f"[ошибка выполнения: {e}]"
        except EOFError:
            return -1, "[соединение разорвано сервером]"
        text = ANSI_RE.sub("", out + err)
        if self.log:
            self.log.write(f"$ {cmd}\n{text}\nexit={code}\n")
            self.log.flush()
        return code, text.strip()

    def close(self):
        try:
            self.client.close()
        except Exception:
            pass  # при закрытии ошибки не важны


# =========================================================== проверки
def check_os(r: SSHRunner):
    """Версия ОС: PRETTY_NAME из /etc/os-release + ядро + архитектура."""
    code, out = r.run(
        ". /etc/os-release 2>/dev/null && echo \"$PRETTY_NAME|$VERSION_ID\"; "
        "uname -r; uname -m"
    )
    if code != 0:
        return {"ok": False, "error": f"exit {code}: {out}"}
    lines = [l for l in out.splitlines() if l.strip()]
    if not lines:
        return {"ok": False, "error": "пустой ответ (нет /etc/os-release?)"}
    parts = lines[0].split("|")
    return {
        "ok": True,
        "os": parts[0] if parts else "?",
        "version": parts[1] if len(parts) > 1 else "?",
        "kernel": lines[1] if len(lines) > 1 else "?",
        "arch": lines[2] if len(lines) > 2 else "?",
    }


def check_processes(r: SSHRunner):
    """Число процессов: всего, в состоянии running, аптайм."""
    code, out = r.run(
        "echo $(ps -eo pid --no-headers 2>/dev/null | wc -l)|"
        "$(ps -eo stat --no-headers 2>/dev/null | grep -c '^[R]')|"
        "$(uptime -p 2>/dev/null || uptime)"
    )
    if code != 0:
        return {"ok": False, "error": f"exit {code}: {out}"}
    try:
        total, running, uptime = out.split("|", 2)
        return {
            "ok": True,
            "total": int(total.strip()),
            "running": int(running.strip()),
            "uptime": uptime.strip(),
        }
    except ValueError:
        return {"ok": False, "error": f"неожиданный формат: {out!r}"}


def check_containers(r: SSHRunner):
    """Число Docker-контейнеров: запущенных и всего. Требует работающий docker."""
    code, out = r.run(
        f"{r.sudo}docker ps -q 2>/dev/null | wc -l; "
        f"{r.sudo}docker ps -aq 2>/dev/null | wc -l"
    )
    if code != 0:
        return {"ok": False,
                "error": f"docker недоступен или не установлен (exit {code})"}
    lines = [l for l in out.splitlines() if l.strip().isdigit()]
    if len(lines) < 2:
        return {"ok": False, "error": f"неожиданный формат: {out!r}"}
    running, total = int(lines[0]), int(lines[1])
    return {
        "ok": True,
        "running": running,
        "total": total,
        "stopped": total - running,
    }


def check_memory(r: SSHRunner):
    """Свободная RAM и swap: available из free -m, в МБ."""
    code, out = r.run(
        "free -m 2>/dev/null | "
        "awk '/^Mem:/{print $2,$3,$4,$7} /^Swap:/{print $2,$3}'"
    )
    if code != 0:
        return {"ok": False, "error": f"exit {code}: {out}"}
    lines = [l for l in out.splitlines() if l.strip()]
    if not lines:
        return {"ok": False, "error": "не удалось получить вывод free"}
    mem = lines[0].split()
    swap = lines[1].split() if len(lines) > 1 else ["0", "0"]
    try:
        return {
            "ok": True,
            "total_mb": int(mem[0]),
            "used_mb": int(mem[1]),
            "free_mb": int(mem[2]),
            "available_mb": int(mem[3]),   # реально доступная (вкл. кэш)
            "swap_total_mb": int(swap[0]),
            "swap_used_mb": int(swap[1]),
        }
    except (ValueError, IndexError):
        return {"ok": False, "error": f"неожиданный формат: {out!r}"}


def check_disk(r: SSHRunner):
    """Свободное место: корень + локальные ФС (в ГБ)."""
    code, out = r.run(
        "df -BG --output=source,size,used,avail,pcent,target "
        "-x tmpfs -x devtmpfs -x squashfs -x overlay 2>/dev/null | tail -n +2"
    )
    if code != 0:
        return {"ok": False, "error": f"exit {code}: {out}"}
    mounts = []
    for line in out.splitlines():
        cols = line.split()
        if len(cols) >= 6:
            mounts.append({
                "fs": cols[0],
                "size_gb": cols[1],
                "used_gb": cols[2],
                "avail_gb": cols[3],
                "use_pcent": cols[4],
                "mount": cols[5],
            })
    if not mounts:
        return {"ok": False, "error": f"не удалось разобрать df: {out!r}"}
    return {"ok": True, "mounts": mounts}


# =========================================================== отчёт
WARN_RAM_MB = 1800   # порог: Artifactory хочет 2+ ГБ
WARN_DISK_GB = 5     # порог для стендов типа JCR


def print_report(data):
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"\n===== Состояние сервера — {now} =====")

    os_ = data["os"]
    if os_["ok"]:
        print(f"\n[1] ОС:        {os_['os']} (версия {os_['version']})")
        print(f"    ядро:      {os_['kernel']}, арх: {os_['arch']}")
    else:
        print(f"\n[1] ОС:        [FAIL] {os_.get('error', '?')}")

    pr = data["processes"]
    if pr["ok"]:
        print(f"\n[2] Процессы:  всего {pr['total']}, "
              f"в состоянии running: {pr['running']}")
        print(f"    аптайм:    {pr['uptime']}")
    else:
        print(f"\n[2] Процессы:  [FAIL] {pr.get('error', '?')}")

    c = data["containers"]
    if c["ok"]:
        print(f"\n[3] Контейнеры: запущено {c['running']}, "
              f"всего {c['total']} (остановлено {c['stopped']})")
    else:
        print(f"\n[3] Контейнеры: [?] {c.get('error', '?')}")

    m = data["memory"]
    if m["ok"]:
        print(f"\n[4] Память:    всего {m['total_mb']} МБ, "
              f"используется {m['used_mb']} МБ, "
              f"свободно {m['free_mb']} МБ, "
              f"доступно {m['available_mb']} МБ")
        if m["swap_total_mb"]:
            print(f"    swap:      {m['swap_used_mb']} / {m['swap_total_mb']} МБ")
        if m["available_mb"] < WARN_RAM_MB:
            print(f"    [!] Доступно меньше {WARN_RAM_MB} МБ — "
                  "стенды вроде Artifactory могут не подняться.")
    else:
        print(f"\n[4] Память:    [FAIL] {m.get('error', '?')}")

    d = data["disk"]
    if d["ok"]:
        print("\n[5] Диск:")
        print(f"    {'ФС':<20} {'размер':>8} {'занято':>8} {'свободно':>9} "
              f"{'загрузка':>9}  точка монтирования")
        for mt in d["mounts"]:
            print(f"    {mt['fs']:<20} {mt['size_gb']:>8} {mt['used_gb']:>8} "
                  f"{mt['avail_gb']:>9} {mt['use_pcent']:>9}  {mt['mount']}")
        root = next((mt for mt in d["mounts"] if mt["mount"] == "/"), None)
        if root:
            try:
                free = int(re.sub(r"[^0-9]", "", root["avail_gb"]))
                if free < WARN_DISK_GB:
                    print(f"    [!] На / свободно меньше {WARN_DISK_GB} ГБ — "
                          "перед docker compose up почистите диск.")
            except ValueError:
                pass
    else:
        print(f"\n[5] Диск:      [FAIL] {d.get('error', '?')}")


# =========================================================== main
def main():
    ap = argparse.ArgumentParser(description="Проверка состояния удалённого сервера")
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=22)
    ap.add_argument("--user", required=True)
    auth = ap.add_mutually_exclusive_group(required=True)
    auth.add_argument("--password")
    auth.add_argument("--key")
    ap.add_argument("--json", action="store_true",
                    help="вывести результат в JSON вместо человекочитаемого отчёта")
    ap.add_argument("--log", default=None,
                    help="путь к файлу лога команд (по умолчанию лог не пишется)")
    ap.add_argument("--connect-timeout", type=int, default=30,
                    help="таймаут подключения в секундах (по умолчанию 30)")
    ap.add_argument("--retries", type=int, default=3,
                    help="число попыток подключения (по умолчанию 3)")
    ap.add_argument("--retry-delay", type=int, default=10,
                    help="пауза между попытками в секундах (по умолчанию 10)")
    args = ap.parse_args()

    print(f"Подключение к {args.host}:{args.port} под {args.user}…", flush=True)

    # --- подключение: все сетевые ошибки уже обработаны внутри SSHRunner ---
    try:
        r = SSHRunner(args.host, args.port, args.user, args.password, args.key,
                      args.log, args.connect_timeout, args.retries,
                      args.retry_delay)
    except CheckError as e:
        print(f"\n[X] Подключение не удалось.\n{e}")
        return 2
    except (KeyboardInterrupt, SystemExit):
        raise
    except Exception as e:   # непредвиденная ошибка — без трейсбека
        print(f"\n[X] Неожиданная ошибка при подключении: "
              f"{type(e).__name__}: {e}")
        return 2

    # --- проверка шелла ---
    try:
        code, _ = r.run("echo ok")
    except (SSHException, socket.error, OSError) as e:
        print(f"\n[X] Сетевая ошибка после подключения: {type(e).__name__}: {e}")
        r.close()
        return 2
    if code != 0:
        print("[X] Подключение установлено, но shell не отвечает.")
        r.close()
        return 2

    # --- проверки: каждая независима, ошибка одной не рушит остальные ---
    data = {
        "timestamp": dt.datetime.now().isoformat(timespec="seconds"),
        "os": check_os(r),
        "processes": check_processes(r),
        "containers": check_containers(r),
        "memory": check_memory(r),
        "disk": check_disk(r),
    }
    r.close()

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print_report(data)

    failed = [k for k in ("os", "processes", "memory", "disk")
              if not data[k]["ok"]]
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n\n[X] Прервано пользователем (Ctrl+C).")
        sys.exit(130)
    except SystemExit:
        raise
    except Exception as e:
        # страховка от любого непойманного исключения — без трейсбека
        print(f"\n[X] Непредвиденная ошибка: {type(e).__name__}: {e}")
        print("    Полный текст сохраните и приложите, если будете "
              "разбираться дальше.")
        sys.exit(2)
