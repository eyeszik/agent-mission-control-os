# syntax=docker/dockerfile:1
# Production image of the API and the durable worker (docs/production-activation.md §1). The web app is not in it.
# Code is read-only for the service user; everything it writes goes to the /data volume or /tmp.
# Bump the digests deliberately; the tag beside each one says what it is.
FROM node:22-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS node

FROM python:3.11-slim-bookworm@sha256:239247b4474bd06f64928957080b8b3f0e6b889288c1d1c9cbe77ad489628254

# Node runs generated sites through the sandboxed build and browser checks.
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s ../lib/node_modules/corepack/dist/corepack.js /usr/local/bin/corepack

# tini reaps the processes the renderers leave behind; util-linux provides unshare, setpriv and prlimit.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg tini util-linux \
 && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 NEXT_TELEMETRY_DISABLED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers

WORKDIR /app
COPY . .
RUN python -m pip install -e "./services/langgraph[rendering,drive-export]"

# Only the web app's own dependencies: they are the toolchain of the sandboxed page build. The optional Remotion
# renderer is left out because its license does not cover commercial use without a purchase.
RUN export COREPACK_HOME=/tmp/corepack \
 && spec="$(node -p 'require("./package.json").packageManager')" \
 && corepack prepare "$spec" --activate \
 && corepack pnpm install --frozen-lockfile --store-dir /tmp/pnpm-store --filter "@amc/web..." \
 && rm -rf /tmp/corepack /tmp/pnpm-store
RUN apps/web/node_modules/.bin/playwright install --with-deps chromium && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 10001 amc

# Production by default, so a missing setting stops the service instead of falling back to local mode.
ARG AMC_BUILD_COMMIT_SHA=""
ENV AMC_ENV=production AMC_AUTH_MODE=supabase AMC_DATABASE_BACKEND=postgres \
    AMC_PUBLICATION_MODE=disabled AMC_PAID_MEDIA_MODE=disabled \
    AMC_API_HOST=0.0.0.0 PORT=8000 AMC_PYTHON_BIN=/usr/local/bin/python \
    AMC_DATA_ROOT=/data AMC_EXPORT_ROOT=/data/exports AMC_ARTIFACT_ROOT=/data/artifacts \
    AMC_BUILD_COMMIT_SHA=${AMC_BUILD_COMMIT_SHA}
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
  CMD ["python", "-c", "import os,urllib.request as u; u.urlopen('http://127.0.0.1:%s/health' % os.environ['PORT'], timeout=4)"]
ENTRYPOINT ["tini", "-g", "--", "/app/infra/run/amc-container.sh"]
CMD ["all"]
