# syntax=docker/dockerfile:1

# ---------- 前端构建 ----------
FROM node:24-alpine AS web-build
WORKDIR /web
COPY frontends/chart/package.json frontends/chart/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontends/chart/ ./
RUN npm run build

# ---------- 竞技场前端构建 ----------
FROM node:24-alpine AS arena-web-build
WORKDIR /arena-web
COPY frontends/arena/package.json frontends/arena/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontends/arena/ ./
RUN npm run build

# ---------- 后端运行时 ----------
FROM python:3.13-slim AS app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    TZ=UTC

ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
RUN pip install --no-cache-dir --index-url "$PIP_INDEX_URL" uv

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
# 先装第三方依赖（不含项目本身），代码变更时不必重装依赖层
RUN uv sync --frozen --no-dev --no-install-project
COPY src/chart_pattern_recognition ./src/chart_pattern_recognition
RUN uv sync --frozen --no-dev
ENV PATH="/app/.venv/bin:$PATH"

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

EXPOSE 8000
# 默认只跑 API；compose 的 trader/jobs 服务用 command 覆盖
CMD ["uvicorn", "chart_pattern_recognition.server.app:app", "--host", "0.0.0.0", "--port", "8000"]

# ---------- 前端运行时 ----------
FROM nginx:alpine AS web
COPY ops/docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=web-build /web/dist /usr/share/nginx/html
EXPOSE 80

# ---------- 竞技场前端运行时 ----------
FROM nginx:alpine AS arena_web
COPY ops/docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=arena-web-build /arena-web/dist /usr/share/nginx/html
EXPOSE 80
