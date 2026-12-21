# agentmd 📋

**Keep `CLAUDE.md`, `AGENTS.md`, Cursor, Copilot and Gemini instructions true, and in sync.**

Coding agents follow their instruction files with complete confidence. Those files rot like any docs:
a script gets renamed, a folder moves, someone switches from npm to pnpm. Then the agent runs
`pnpm test` (gone), opens `src/handlers/` (moved), or follows the old copy of the rules in
`CLAUDE.md` while you've been updating `AGENTS.md`. Nobody notices, because nothing errors. The agent
just does worse work.

`agentmd` checks every agent instruction file in your repo **against the repo itself**:

- **Commands that no longer work**: `npm`/`pnpm`/`yarn`/`bun` scripts missing from `package.json`
  (it follows `cd`, `--filter`, `-C` and workspaces), `make` targets, `just` recipes, and script
  files (`bash scripts/x.sh`, `python tools/y.py`).
- **The wrong package manager**: says `npm run dev`, but the repo uses pnpm.
- **Files and links that don't exist**, with a hint when the file just moved.
- **Copies that drifted apart**: `CLAUDE.md` and `AGENTS.md` that were once the same.
- **Claude Code specifics**: missing `@imports`, and files over the 40,000-character mark where
  Claude Code itself warns.
- **Cursor rules** without the frontmatter Cursor needs to apply them, empty files, and leaked keys.

Then `agentmd sync` makes the problem go away for good. You write **one** `AGENTS.md`, and it
generates everyone else's file from it.

Zero dependencies. Python 3.8+.

## Example

[`examples/demo-repo`](examples/demo-repo) is a small app whose instructions went stale:

```
$ agentmd examples/demo-repo
AGENTS.md  (agents)
  ✖ error   L12    `pnpm test`: no script 'test' in package.json. Did you mean `test:unit`?  [missing-script]
                   → Update the instructions to a script that exists, or add the script.
  ✖ error   L13    `make db-migrate`: Makefile has no target 'db-migrate'.  [missing-make-target]
                   → Update the instructions or add the target.
  ✖ error   L14    `scripts/seed-db.sh` doesn't exist (looked in repo root/)  [missing-script-file]
                   → Fix the path in the instructions or restore the file.
  ✖ error   L19    link to `docs/adr/README.md` is broken.  [broken-link]
                   → Point to the file's new location, or remove it.
  ▲ warning        AGENTS.md and CLAUDE.md are 69% the same but have drifted: 5 line(s) only in AGENTS.md, 3 only in CLAUDE.md  [drift]
                   → Merge them into one file and import it from the other, or run `agentmd sync`.
  ▲ warning L18    `src/handlers/` doesn't exist.  [missing-path]
                   → Point to the file's new location, or remove it.

CLAUDE.md  (claude)
  ✖ error   L12    `pnpm test`: no script 'test' in package.json. Did you mean `test:unit`?  [missing-script]
                   → Update the instructions to a script that exists, or add the script.
  ✖ error   L13    `make db-migrate`: Makefile has no target 'db-migrate'.  [missing-make-target]
                   → Update the instructions or add the target.
  ▲ warning L7     uses `npm`, but this repo uses pnpm (lockfile / packageManager)  [wrong-package-manager]
                   → Replace `npm …` with the pnpm equivalent.

.cursor/rules/style.mdc  (cursor)
  ▲ warning L1     Cursor rule has no frontmatter, so Cursor can't tell when to apply it  [mdc-frontmatter]
                   → Add a frontmatter block at the top with `description:` and `alwaysApply: true`.

3 instruction files checked · 6 errors, 4 warnings, 0 notes
```

Note what it *didn't* flag: `dist/` is git-ignored build output, `pnpm dev` and `make setup` exist, and
`src/api/routes.ts` is really there.

### On real projects

Tested on the instruction files of 10 popular open-source repos (Astro, Biome, Codex, Deno Fresh,
Hono, Pydantic AI, Ruff, Svelte, TypeScript-Go, Vercel AI SDK: 69 files). Most are in good shape. It
found, for example:

```
$ agentmd biome
AGENTS.md  (agents)
  ✖ error   L39    `just gen-grammar <lang>`: justfile has no recipe 'gen-grammar'. Did you mean `just gen-migrate`?  [missing-just-recipe]
                   → Update the instructions or add the recipe.
  ✖ error   L40    `just gen-formatter --allow-dirty`: justfile has no recipe 'gen-formatter'. Did you mean `just gen-migrate`?  [missing-just-recipe]
                   → Update the instructions or add the recipe.

1 instruction file checked · 2 errors, 0 warnings, 0 notes
```

In Pydantic AI it found test files referenced at paths they've since moved from (with the new
location), and three `CLAUDE.md` files of 45,000–106,000 characters.

## Install

```bash
pip install "git+https://github.com/tanch100/vibe-lab#subdirectory=projects/agentmd"
```

## Usage

```bash
agentmd                      # check the repo you're in
agentmd path/to/repo         # check another repo
agentmd -q                   # only show files with problems
agentmd --json               # machine-readable
agentmd --fail-on warning    # exit 1 on warnings too (default: errors only)
agentmd list                 # which instruction files exist, and which agent reads each

agentmd sync                 # generate the other agents' files from AGENTS.md
agentmd sync --check         # CI: fail if any of them is out of date
agentmd sync --from CLAUDE.md --to gemini,copilot
agentmd sync --force         # also replace files you wrote by hand
```

### What `sync` writes

| Target | File | How |
|---|---|---|
| Claude Code | `CLAUDE.md` | a one-line `@AGENTS.md` import, so it can never drift |
| Gemini CLI | `GEMINI.md` | a copy |
| GitHub Copilot | `.github/copilot-instructions.md` | a copy |
| Cursor | `.cursor/rules/agents.mdc` | a copy with `alwaysApply: true` frontmatter |

Every generated file starts with a `Generated by agentmd` comment. `sync` only overwrites files that
carry it, so a hand-written `CLAUDE.md` is left alone (and reported) until you pass `--force`. If your
`CLAUDE.md` already imports `@AGENTS.md`, it's treated as in sync, and you can keep Claude-only tips
under the import. `check` skips generated files (their source is checked) and flags any that are out
of date.

## Files it reads

`AGENTS.md` (at any depth), `CLAUDE.md`, `CLAUDE.local.md`, `GEMINI.md`, `.cursorrules`,
`.cursor/rules/*.mdc`, `.github/copilot-instructions.md`, `.github/instructions/*.instructions.md`,
`.windsurfrules`, `.clinerules`.

## Built to avoid false alarms

- Knows each package manager's built-in commands (`pnpm install`, `yarn add`, `bun test`…), and that
  `pnpm vitest` runs a tool, not a script.
- Follows `cd dir && …` (even across lines of a code block), `--filter`, `-C`/`--dir`, `-r` and
  workspaces. A script that exists only in a sub-package becomes a note, not an error.
- Uses `git check-ignore`, so build output like `dist/` or test baselines isn't reported as missing.
- Ignores code samples in non-shell code blocks, quoted text, URLs, `react/jsx-runtime`-style import
  specifiers, placeholders like `src/<name>.ts`, `file.py:42` and `test.py::test_name` suffixes, and
  `@scope/package` names.
- Checks symlinked files (`CLAUDE.md → AGENTS.md`) once.

**Limits:** a path the instructions mention *as an example of something wrong* will still be flagged
(as a warning). Commands are matched by pattern, not executed.

## Use in CI

```yaml
- uses: actions/setup-python@v5
  with: { python-version: "3.12" }
- run: pip install "git+https://github.com/tanch100/vibe-lab#subdirectory=projects/agentmd"
- run: agentmd --fail-on error && agentmd sync --check
```

## Development

```bash
bash test.sh
```

## License

MIT
