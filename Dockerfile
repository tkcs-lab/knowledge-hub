# Multi-stage, architecture-neutral image (the release workflow builds linux/arm64 natively and linux/amd64 under QEMU).
# Web application: the reader and admin builds (Node only here, never in the runtime image).
FROM node:22.23-bookworm-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --ignore-scripts
COPY web/ ./
RUN npm run build && npx vite build --mode admin
RUN node scripts/licenses.mjs

FROM python:3.13-slim AS build
WORKDIR /src
RUN python -m pip install --no-cache-dir build
COPY pyproject.toml README.md ./
COPY src ./src
COPY --from=web /web/dist/reader /src/src/knowledge_hub/webui/dist
COPY --from=web /web/dist/admin /src/src/knowledge_hub/panel/webui/dist
RUN python -m build --wheel --outdir /dist

FROM python:3.13-slim
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin kh
COPY --from=build /dist/*.whl /tmp/
RUN python -m pip install --no-cache-dir /tmp/*.whl && rm -f /tmp/*.whl
USER kh
WORKDIR /home/kh
EXPOSE 8080
ENTRYPOINT ["kh"]
CMD ["serve"]
