FROM python:3.13-slim

# Headless Chromium for stores that build prices with JavaScript (~300 MB download, ~1 GB on disk).
# Build with --build-arg WITH_BROWSER=false for a smaller image without it.
ARG WITH_BROWSER=true

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /build
COPY pyproject.toml README.md ./
COPY src ./src
RUN if [ "$WITH_BROWSER" = "true" ]; then extras="postgres,dashboard,browser"; \
    else extras="postgres,dashboard"; fi \
    && pip install ".[$extras]" \
    && if [ "$WITH_BROWSER" = "true" ]; then \
        # Playwright's own Node runtime needs libatomic before it can install anything.
        apt-get update && apt-get install -y --no-install-recommends libatomic1 \
        && python -m playwright install --with-deps --only-shell chromium \
        && rm -rf /var/lib/apt/lists/*; \
    fi \
    && rm -rf /build

# Where the browser service's Unix socket lives (a volume in compose.yaml): a new volume
# takes this folder's owner, so the service can create its socket there.
RUN useradd --create-home --uid 10001 app \
    && install -d -o app -g app -m 755 /run/browser
USER app
WORKDIR /home/app

ENTRYPOINT ["python", "-m", "price_monitor"]
CMD ["run"]
