# Multi-tenant E-commerce (Nepal)

A SaaS platform where many Nepali businesses each run their own online store on one shared system.
It is a modular monolith: Django 6.1.4 + DRF API, three React + Vite apps, PostgreSQL with Row-Level Security.

- Product requirements: [`SaaS E-commerce Platform PRD.md`](SaaS%20E-commerce%20Platform%20PRD.md)
- Build log (what was built, decisions, deviations): [`docs/PROGRESS.md`](docs/PROGRESS.md)

## Quick start

Requirements: Docker with Compose v2. Nothing else is needed on the host.

```bash
docker compose up -d --build
curl localhost/health/ready      # {"status": "ok", "checks": {"database": "ok", "cache": "ok", "broker": "ok"}}
```

| URL | What |
| --- | --- |
| http://localhost, http://{slug}.localhost | Storefront app (tenant subdomains resolve to 127.0.0.1 automatically) |
| http://merchant.localhost | Merchant dashboard app |
| http://admin.localhost | Super admin app |
| http://localhost/api/v1/docs/ | Swagger UI for the API |
| http://localhost/django-admin/ | Django admin (`docker compose exec api python manage.py createsuperuser`, run with the owner DB role, see below) |
| http://localhost:9001 | MinIO console (minio / minio-secret) |

Emails (verification, password reset) are printed in the worker log in dev: `docker compose logs -f worker`.

Before anyone can sign up, a super admin must create the subscription plans (no plans are seeded) and mark
one as the trial plan: create a superuser (see below), then go to http://localhost/django-admin/billing/subscriptionplan/.
Then open http://merchant.localhost/signup, create a store, and open http://{your-slug}.localhost.

Invoice PDFs need the platform's seller details in `backend/.env.docker`: `PLATFORM_LEGAL_NAME`,
`PLATFORM_PAN_VAT_NO`, `PLATFORM_ADDRESS`.

After changing frontend dependencies, rebuild with fresh `node_modules` volumes:
`docker compose up -d --build -V storefront merchant admin`.

## Database roles

The app connects as `saas_app`, which has no RLS bypass, so Postgres enforces tenant isolation.
Migrations, tests and admin scripts use the owner role through `MIGRATE_DATABASE_URL`:

```bash
docker compose exec -e DATABASE_URL=postgres://saas:saas@postgres:5432/saas api python manage.py createsuperuser
```

The role is created by `docker/postgres/01-app-role.sql` the first time the Postgres volume is created.
After pulling changes to that script, recreate the volume: `docker compose down -v && docker compose up -d`.

## Checks (same as CI)

```bash
# Backend: lint, types, migrations, schema, tests
docker compose exec -e DJANGO_SETTINGS_MODULE=config.settings.test api sh -c \
  "ruff check . && ruff format --check . && mypy . && python manage.py makemigrations --check --dry-run && pytest --create-db --cov"

# Frontend
cd frontend && npm ci && npm run lint && npm run typecheck && npm test

# After changing any API: regenerate the committed OpenAPI contract and the typed client
docker compose exec api python manage.py spectacular --validate --fail-on-warn --file openapi.yaml
cd frontend && npm run generate -w @saas/api-client
```

Pre-commit hooks (ruff, gitleaks, eslint): `pip install pre-commit && pre-commit install`.

## Layout

```
backend/
  config/            settings (base, dev, test, prod), urls, celery
  core/api/          error format, request id, health checks
  core/tenancy/      TenantOwnedModel, tenant context, middleware, RLS helper, TenantTask
  core/audit/        append-only audit log + audit.record()
  core/nepal/        Nepal helpers (phone normalisation)
  core/money/        integer paisa, 13% VAT, NPR formatting
  apps/accounts/     platform users, JWT sessions, email verification, password reset
  apps/tenants/      tenants, domains, memberships, roles, staff invitations, sign-up, onboarding
  core/permissions/  RBAC permission codes, system roles, HasPermission
  apps/billing/      plans, subscriptions, invoices, limits, renewal jobs
  apps/catalog/      categories, products, variants, images, CSV import/export
  core/storage/      S3/MinIO uploads (presigned POST) and downloads
  tests/             cross-module tests: tenancy, isolation harness, audit
frontend/
  apps/storefront  apps/merchant  apps/admin
  packages/config/   shared tsconfig and Vite config
  packages/api-client/  typed client generated from backend/openapi.yaml
  packages/ui/       shared components
nginx/dev.conf       host-based routing for the dev stack
docker/postgres/     DB init (app role)
```
