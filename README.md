# vibe-lab 🧪

**Small, useful tools for people building with AI agents and vibe coding. New projects every week.**

Every project here is:
- **Useful on day one**: it solves a real problem people hit when coding with Claude Code, Cursor, Codex or Copilot.
- **Tested**: it has its own test suite, runs on Linux, macOS and Windows in CI, and was tried on real open-source repos before release.
- **Zero or near-zero dependencies**: clone it and run it.

## Projects

| Project | What it does | Added |
|---|---|---|
| [**fakegreen**](projects/fakegreen) | Catch "all tests pass ✅" when an AI agent bent the tests instead of fixing the code: deleted or skipped tests, `.only`, looser assertions, changed expected answers, `continue-on-error`, lowered coverage. Six languages, a before/after scoreboard, and a Claude Code Stop hook that sends the agent back to fix it. | 2026-12-31 |
| [**trustcheck**](projects/trustcheck) | Before you click "Trust this folder": see everything in a repo that runs by itself or steers your AI agent (Claude Code hooks, VS Code tasks, dev containers, MCP servers, install scripts), sorted by *when* it runs, plus hidden-Unicode instructions **decoded** so you can read them. `--since main` checks a pull request. | 2026-12-28 |
| [**mcpcheck**](projects/mcpcheck) | Check every MCP server in your Claude Code, Claude Desktop, Cursor or VS Code config: does it start, is the config right (wrong key, hard-coded API keys, unset `${VARS}`), are its tools well defined, and **how many tokens of context it costs** before you type anything. | 2026-12-24 |
| [**agentmd**](projects/agentmd) | Keep `CLAUDE.md`, `AGENTS.md`, Cursor, Copilot and Gemini instructions true: finds commands, scripts and files that no longer exist, the wrong package manager and drifted copies. `agentmd sync` generates every agent's file from one `AGENTS.md`. | 2026-12-21 |
| [**skillcheck**](projects/skillcheck) | Lint Agent Skills (`SKILL.md`) for Claude Code, Codex and Cursor: catches YAML that silently fails to load, broken file references, script syntax errors and overlapping skills. `skillcheck match "..."` shows which skill a request would trigger. | 2026-12-17 |
| [**vibecheck**](https://github.com/tanch100/vibecheck) | Catch the mistakes AI coding assistants leave behind: leaked API keys, truncated "rest of the code" blocks, SQL injection, invented packages. Writes a fix-it prompt for your agent. | 2026-12-14 |
| [**ctxpack**](https://github.com/tanch100/ctxpack) | Pack a repo into one LLM-ready file that fits your token budget, with focus ranking, signature outlines for files that don't fit, and secret redaction. | 2026-12-14 |

<!-- new projects are added to the top of this table's body -->

## Using a project

Each folder under [`projects/`](projects) has its own README with install and usage instructions.

## License

MIT, for every project in this repo unless its folder says otherwise.
