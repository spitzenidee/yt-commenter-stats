# yt-commenter-stats
# python:3.12-slim → venv → pip install (lockfile + project) → copy site/ → entrypoint = CLI.
#
#   docker build -t yt-commenter-stats .
#   docker run --rm -v "$PWD/out:/out" -e YOUTUBE_API_KEY=… yt-commenter-stats <video_url> -o /out
#
# The API key is read from the environment (or a mounted .env via the
# entrypoint's python-dotenv load). It is never baked into the image.
#
# Runs as the non-root user `ytcs` (uid/gid 1000). For a bind-mounted output
# dir, make it writable by uid 1000 (e.g. `chown 1000:1000 out/`); a named
# volume (-v outdata:/out) is owned by ytcs automatically.

FROM python:3.12-slim

# Patch OS packages at build time — the floating base's debian snapshot lags
# security updates, so upgrade in-image to minimize base-image CVEs.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

# Isolation: venv-based install.
RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Pinned, hash-verified dependency lockfile (reproducible builds + supply-chain integrity).
# Regenerate with:  uv pip compile pyproject.toml --generate-hashes -o requirements.lock
COPY requirements.lock ./
RUN pip install --require-hashes -r requirements.lock

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
# Runtime deps come from the lockfile above; install the project itself without re-resolving deps.
RUN pip install . --no-deps

COPY site ./site
ENV YTCS_SITE_DIR=/app/site

# Non-root user (hardening). uid/gid 1000 matches the typical host user so
# bind-mounted output dirs are writable without extra steps.
RUN groupadd --gid 1000 ytcs \
    && useradd --uid 1000 --gid 1000 --shell /usr/sbin/nologin ytcs \
    && mkdir -p /out \
    && chown -R ytcs:ytcs /app /out
USER ytcs

ENTRYPOINT ["yt-commenter-stats"]
