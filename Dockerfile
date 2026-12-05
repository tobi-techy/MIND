# Prior API + worker on one machine. The worker imports scripts/ from the
# checkout root, so the image keeps the source tree and installs it editable.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PRIOR_DB=/data/prior.db

RUN useradd --create-home --uid 10001 prior
WORKDIR /app

COPY pyproject.toml README.md LICENSE MANIFEST.in ./
COPY prior ./prior
COPY scripts ./scripts
COPY evals ./evals
COPY contexts ./contexts
COPY episodes ./episodes
COPY deploy/start.sh ./deploy/start.sh

RUN pip install -e . && chmod +x deploy/start.sh && mkdir -p /data && chown -R prior:prior /app /data

USER prior
EXPOSE 8080
CMD ["/app/deploy/start.sh"]
