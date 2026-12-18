FROM python:3.14-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
RUN useradd --create-home app

FROM base AS dev
COPY requirements/ requirements/
RUN pip install -r requirements/dev.txt
COPY . .
USER app

FROM base AS prod
COPY requirements/base.txt requirements/base.txt
RUN pip install -r requirements/base.txt
COPY . .
RUN DJANGO_SECRET_KEY=build DATABASE_URL=sqlite:// REDIS_CACHE_URL=redis:// CELERY_BROKER_URL=redis:// \
    python manage.py collectstatic --noinput --settings=config.settings.prod
USER app
CMD ["gunicorn", "config.wsgi", "--bind", "0.0.0.0:8000", "--workers", "3"]
