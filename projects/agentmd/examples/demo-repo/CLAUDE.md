# Demo app

## Setup

```bash
make setup
npm run dev
```

## Before you finish a task

- Run `pnpm test` and `pnpm lint`.
- Run `make db-migrate` after changing the schema.

## Where things are

- API routes live in `src/api/routes.ts`.
- Read [the architecture notes](docs/architecture.md).
