# ВНИМАНИЕ: базовый образ устарел специально — на занятии Trivy покажет,
# чем это грозит, и мы починим его вместе с преподавателем (занятие 1, шаг 4).
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libc-bin=2.41-12+deb13u6 libssl3t64=3.5.10-1~deb13u1 libzstd1=1.5.7+dfsg-1+deb13u1 login.defs=1:4.17.5-0+deb13u1 openssl=3.5.10-1~deb13u1 passwd=1:4.17.5-0+deb13u1 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}

EXPOSE 8000
CMD ["python", "-m", "flask", "--app", "app", "run", "--host", "0.0.0.0", "--port", "8000"]
