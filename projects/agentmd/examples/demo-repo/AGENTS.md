# Demo app

## Setup

```bash
make setup
pnpm dev
```

## Before you finish a task

- Run `pnpm test` and `pnpm lint`.
- Run `make db-migrate` after changing the schema.
- Seed data with `bash scripts/seed-db.sh`.

## Where things are

- API routes live in `src/api/routes.ts`; handlers are in `src/handlers/`.
- Read [the architecture notes](docs/architecture.md) and [ADRs](docs/adr/README.md).
- Build output goes to `dist/` (never edit it).
