# Posterra Platform API with the Posterra Admin Console built in.
# Build from the repository root:
#   docker build -f platform-api/Dockerfile -t ghcr.io/capacityspclst/posterra/platform-api:0.7.2 .

FROM docker.io/library/node:22.21.1-alpine AS console
WORKDIR /src
COPY portal/package.json portal/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY portal/ ./
RUN npm run build

FROM docker.io/library/python:3.13.9-slim AS api-build
ENV UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY platform-api/pyproject.toml platform-api/uv.lock ./
COPY platform-api/posterra_platform ./posterra_platform
RUN --mount=from=ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f,source=/uv,target=/bin/uv \
    uv sync --locked --no-dev --no-editable

FROM docker.io/library/python:3.13.9-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ENV PATH="/app/.venv/bin:$PATH"
WORKDIR /app
COPY --from=api-build /app/.venv /app/.venv
COPY --from=console /src/dist /app/console
# Release notes for the console's Releases page (GET /api/releases)
COPY CHANGELOG.md /app/CHANGELOG.md
RUN useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin posterra
USER 10001
EXPOSE 8080
ENTRYPOINT ["posterra-platform"]
CMD ["serve"]
