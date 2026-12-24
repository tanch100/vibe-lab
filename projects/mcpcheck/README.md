# mcpcheck

**Check your MCP servers before your AI app does.** It starts every server in your config, the way
Claude Code, Claude Desktop, Cursor or VS Code would, and tells you:

- **does it start?** If not, it shows the real error from the server's own output
- **is the config right?** Wrong key for the app, a one-line `"command"`, a hard-coded API key,
  `${VARS}` that aren't set, plain `http://` URLs
- **are its tools well defined?** Broken JSON Schemas, duplicate or invalid names, empty
  descriptions, junk printed to stdout
- **what does it cost?** How many tokens of context every tool definition eats before you've typed
  anything, and which tools are the heaviest

Zero dependencies (Python 3.8+ standard library). Runs on Linux, macOS and Windows.

## Why

MCP servers are the most popular way to give an agent new powers. Lists of "awesome MCP servers"
are among the most-starred repos on GitHub, and people install them by pasting JSON into a config file.
When one is broken, the app usually just shows a red dot or quietly leaves its tools out. And nobody
tells you that adding five servers costs 25,000 tokens in *every* conversation.

The official [MCP Inspector](https://github.com/modelcontextprotocol/inspector) is great for poking
at one server by hand in a browser. mcpcheck is different:

- it reads the config files you already have
- it checks every server at once, from the terminal or CI
- it lints what it finds, instead of only showing it
- it adds up the context cost

## Example: nine popular servers

A `.mcp.json` with nine of the most-installed servers: the reference servers, Playwright, Context7,
Chrome DevTools, and the Python time/fetch/git servers. This is the real output:

```
$ mcpcheck
.mcp.json  (9 servers)
  ℹ info  9 servers run a package without a fixed version (everything, filesystem, memory, playwright, context7, chrome-devtools, time, fetch, git), so a new release can change them without you noticing  [unpinned]
     fix: Pin versions (e.g. pkg@1.2.3 or pkg==1.2.3) where you want repeatable behaviour.
  everything  npx -y @modelcontextprotocol/server-everything
    ✔ started in 0.69s · mcp-servers/everything 1.0.0 · 13 tools, 4 prompts, 7 resources
    context cost: ~1,372 tokens
    ℹ info  1 parameter(s) have no description: get-resource-reference.resourceType  [param-description]
       fix: Describe each parameter so the model fills it in correctly.
  filesystem  npx -y @modelcontextprotocol/server-filesystem .
    ✔ started in 0.74s · secure-filesystem-server 1.0.0 · 14 tools
    context cost: ~2,238 tokens
    ℹ info  18 parameter(s) have no description: read_file.path, read_text_file.path, read_media_file.path, write_file.path, write_file.content and 13 more  [param-description]
       fix: Describe each parameter so the model fills it in correctly.
  memory  npx -y @modelcontextprotocol/server-memory
    ✔ started in 0.72s · memory-server 1.0.0 · 9 tools, 1 resource
    context cost: ~1,228 tokens
    ℹ info  4 parameter(s) have no description: create_entities.entities, create_relations.relations, add_observations.observations, delete_observations.deletions  [param-description]
       fix: Describe each parameter so the model fills it in correctly.
  playwright  npx -y @playwright/mcp@latest
    ✔ started in 0.84s · Playwright 1.67.0-alpha-2026-12-17 · 25 tools
    context cost: ~5,320 tokens
  context7  npx -y @upstash/context7-mcp
    ✔ started in 0.89s · Context7 4.9.19 · 2 tools, 1 resource
    context cost: ~1,539 tokens
  chrome-devtools  npx -y chrome-devtools-mcp@latest
    ✔ started in 0.74s · chrome_devtools 1.17.0 · 38 tools
    context cost: ~9,957 tokens
  time  uvx mcp-server-time
    ✔ started in 0.64s · mcp-time 2026.12.18 · 3 tools
    context cost: ~682 tokens
  fetch  uvx mcp-server-fetch
    ✔ started in 0.73s · mcp-fetch 2026.11.11 · 1 tool, 1 prompt
    context cost: ~374 tokens
  git  uvx mcp-server-git
    ✔ started in 0.73s · mcp-git 2026.12.18 · 15 tools, 2 prompts
    context cost: ~2,555 tokens

Biggest tools: query-docs (context7) ~774, resolve-library-id (context7) ~765, emulate (chrome-devtools) ~673, get_css_styles (chrome-devtools) ~586, set_logpoints (chrome-devtools) ~583
9 server(s), 9 started · 120 tools · ~25,265 tokens of context before you type anything · 0 error(s), 0 warning(s), 4 note(s)
```

All nine start and none has a broken schema. The useful part is the last line: before you've typed
anything, **these nine servers put ~25,000 tokens into every conversation**, and 10,000 of those
come from Chrome DevTools alone. See which tools are the heaviest with `--tools`:

```
$ mcpcheck run --tools -- npx -y chrome-devtools-mcp@latest
command line  (1 server)
  chrome-devtools-mcp  npx -y chrome-devtools-mcp@latest
    ✔ started in 0.74s · chrome_devtools 1.17.0 · 38 tools
    context cost: ~9,957 tokens
         673  emulate
         586  get_css_styles
         583  set_logpoints
         559  evaluate_script
         ...
```

## Example: a broken config

Without starting anything (`--no-start`), mcpcheck still catches config mistakes. This is a real run on a
test config; the token is fake:

```
$ mcpcheck --no-start
.mcp.json  (7 servers)
  ℹ info  2 servers run a package without a fixed version (github, github-ok), so a new release can change them without you noticing  [unpinned]
     fix: Pin versions (e.g. pkg@1.2.3 or pkg==1.2.3) where you want repeatable behaviour.
  github  npx -y @modelcontextprotocol/server-github
    not started (--no-start)
    ✖ error  env.GITHUB_PERSONAL_ACCESS_TOKEN has what looks like a real secret (ghp_…(44 chars)) written into the config file  [secret]
       fix: Move it to an environment variable and reference it, e.g. "GITHUB_PERSONAL_ACCESS_TOKEN": "${GITHUB_PERSONAL_ACCESS_TOKEN}" — and rotate the key if this file was ever committed or shared.
  github-ok  npx -y @modelcontextprotocol/server-github
    not started (--no-start)
  linear  http http://mcp.example.com/mcp
    remote server: config checked, not connected
    ⚠ warning  connects to mcp.example.com over plain http  [insecure-url]
       fix: Use https:// so tokens and data aren't sent in the clear.
  old  sse https://mcp.example.com/sse
    remote server: config checked, not connected
    ℹ info  uses the old "sse" transport  [sse-deprecated]
       fix: If the server supports it, switch to "http" (Streamable HTTP).
  oneliner  npx -y some-mcp-server
    not started (--no-start)
    ✖ error  command 'npx -y some-mcp-server' has spaces in it  [config-command]
       fix: Put the program in "command" and the rest in "args": "command": "npx", "args": ["-y", "some-mcp-server"]
  noop  ? x
    not started (--no-start)
    ✖ error  has no command  [config-command]
       fix: Add "command" (and "args"), or "url" for a remote server.
  off  nonexistent-thing
    not started (--no-start)
    ℹ info  is disabled in this file  [disabled]

7 server(s), 0 started · 0 tools · ~0 tokens of context before you type anything · 3 error(s), 1 warning(s), 3 note(s)
```

The secret is never printed in full. Only the first four characters and the length are shown.

## Example: a badly-behaved server

[`tests/fixtures/fake_server.py`](tests/fixtures/fake_server.py) is a small test server that gets
everything wrong on purpose:

```
$ mcpcheck run -- python3 tests/fixtures/fake_server.py bad
command line  (1 server)
  fake_server  python3 tests/fixtures/fake_server.py bad
    ✔ started in 0.02s · fake 1.0 · 5 tools
    context cost: ~209 tokens
    ✖ error  `prompts/list` failed: prompts are broken (code -32603)  [list-failed]
    ✖ error  tool 'has space': isn't a valid tool name (use letters, digits, _ - . and at most 128 characters)  [tool-name]
    ✖ error  tool 'has space': has no inputSchema (the spec requires one, even if empty)  [schema-missing]
       fix: Use {"type": "object", "properties": {}} for a tool without arguments.
    ✖ error  tool 'lookup': inputSchema type is 'array'; it must be "object"  [schema-root]
    ✖ error  tool 'lookup': inputSchema.items: $ref #/$defs/missing points to nothing  [schema-ref]
    ✖ error  tool 'lookup': outputSchema must be a JSON Schema with type "object"  [output-schema]
    ✖ error  tool 'search': inputSchema.required lists 'limit', which is not a property  [schema-required]
       fix: Remove it from required or add the property.
    ✖ error  tool 'search': inputSchema.q: unknown JSON Schema type 'str'  [schema-type]
       fix: Use one of: array, boolean, integer, null, number, object, string.
    ✖ error  tool 'search': is listed 2 times  [tool-duplicate]
    ⚠ warning  printed 1 non-JSON line(s) to stdout (first: 'Starting fake server v1...'); strict clients will drop the connection  [stdout-noise]
       fix: Log to stderr; stdout is reserved for protocol messages.
    ⚠ warning  tool 'files.write': has a '.' or is over 64 characters, but the Claude API only accepts names made of letters, digits, _ and -  [tool-name-claude]
       fix: Rename it with _ or - so every client can call it.
    ⚠ warning  tool 'search': description 'Search' says almost nothing beyond the name  [tool-description]
       fix: Models choose tools by description; say what it does and when to use it.
    ℹ info  3 parameter(s) have no description: search.q, files.write.path, files.write.text  [param-description]
       fix: Describe each parameter so the model fills it in correctly.
    ℹ info  tool 'files.write': looks like it changes things, but has no annotations  [annotations]
       fix: Add annotations (readOnlyHint / destructiveHint) so clients know when to ask before running it.

1 server(s), 1 started · 5 tools · ~209 tokens of context before you type anything · 9 error(s), 3 warning(s), 2 note(s)
```

## Install

```bash
pip install "git+https://github.com/tanch100/vibe-lab.git#subdirectory=projects/mcpcheck"
```

Or without installing, from a clone of this repo:

```bash
PYTHONPATH=projects/mcpcheck python3 -m mcpcheck
```

## Usage

```bash
mcpcheck                     # every MCP config in this folder
mcpcheck --user              # also your app-wide configs (Claude Desktop, Claude Code, Cursor, Gemini, Windsurf)
mcpcheck path/to/mcp.json    # one file
mcpcheck --no-start          # check config files only; don't run any server
mcpcheck --tools             # list every tool with its token cost
mcpcheck --json              # for scripts and CI
mcpcheck --fail-on warning   # exit 1 on warnings too (default: errors only)
mcpcheck run -- npx -y @modelcontextprotocol/server-memory   # test one server, no config needed
```

It looks for these project files: `.mcp.json` (Claude Code), `.cursor/mcp.json`, `.vscode/mcp.json`
(which uses `"servers"` and allows comments), `.gemini/settings.json`, `.roo/mcp.json` and `mcp.json`.
With `--user` it also reads `~/.claude.json`, including the servers stored for the current project,
plus Claude Desktop's `claude_desktop_config.json`, `~/.cursor/mcp.json`, `~/.gemini/settings.json`
and Windsurf's `mcp_config.json`.

Exit code: `0` if fine, `1` if there's an issue at or above `--fail-on`, `2` for bad arguments.

### In CI

```yaml
- run: pip install "git+https://github.com/tanch100/vibe-lab.git#subdirectory=projects/mcpcheck"
- run: mcpcheck --no-start      # config checks only; drop --no-start to also start the servers
```

## What it checks

| Rule | Level | What it means |
|---|---|---|
| `start-failed` | error | The server crashed, exited or didn't answer `initialize` in time. Shows the last lines of its stderr. |
| `config-json` / `config-jsonc` | error / warning | The file isn't valid JSON, or has comments and trailing commas that strict readers reject (fine in `.vscode/`). |
| `config-key` | error | `"servers"` vs `"mcpServers"`: the wrong one for that app means **no servers load at all**. |
| `config-command` | error | No command, a whole command line in `"command"`, or a program that isn't installed. |
| `secret` | error | A real-looking API key or token is written in the file (`env`, `headers` or `args`). |
| `env-missing` | warning | `${VAR}` is used but not set. Built-ins like `${workspaceFolder}` and `${VAR:-default}` are fine. |
| `insecure-url` / `sse-deprecated` | warning / info | Remote server over plain `http://` (except localhost), or the old SSE transport. |
| `unpinned` | info | `npx pkg` / `uvx pkg` without a version, so updates arrive silently. |
| `schema-*` | error | A tool's `inputSchema` isn't an object, uses an unknown type, has `required` names that don't exist, or a `$ref` that points to nothing. |
| `tool-name` / `tool-duplicate` | error | A name the spec doesn't allow, or two tools with the same name. |
| `tool-name-claude` | warning | Has a `.` or is over 64 characters: allowed by MCP, but rejected by the Claude API. |
| `tool-clash` | warning | Two servers in one file offer a tool with the same name. |
| `stdout-noise` | warning | The server printed log lines to stdout, where only protocol messages belong. |
| `tool-description` | warning | Missing, or says almost nothing beyond the name. |
| `param-description` | info | Parameters without a description. |
| `annotations` | info | A tool named like `delete_*`, `run_*` or `write_*` has no `readOnlyHint`/`destructiveHint`. |
| `tool-cost` / `server-cost` | info / warning | One tool over ~1,000 tokens, or one server over ~10,000. |
| `list-failed` | error | `tools/list`, `prompts/list` or `resources/list` returned an error. |

## How it works

- `client.py` is a small MCP client for stdio, about 200 lines. It starts the command with the env you
  configured, sends `initialize`, then `notifications/initialized`, then lists tools, prompts and
  resources (following `nextCursor` pages). It answers the server's `ping` requests, then closes stdin
  and stops the process. Non-JSON lines on stdout are collected as noise. The last lines of stderr
  go into error messages.
- `config.py` finds and reads config files, including JSONC for VS Code. It checks each server
  without running anything.
- `lint.py` checks what the server returned. **Context cost** is the JSON of each tool's name,
  description and input schema at ~3.6 characters per token. That's roughly what an app sends the
  model for each tool. Apps add some wrapping of their own, so treat the numbers as estimates (±20%).
- Totals are counted **per file**, because each app reads its own file. Two apps with the same
  server don't add up.

## Limits

- **It runs the commands in your config**, just as your AI app would. Only run it on configs you'd
  trust your app with, or use `--no-start`.
- Remote (`http` / `sse`) servers get their config checked but aren't connected to, because most
  need OAuth sign-in.
- It doesn't call tools. It only checks that they're well defined.
- Token counts are estimates (see above), not exact numbers from a specific model's tokenizer.

## Tests

```bash
./test.sh     # 35 tests; uses a fake MCP server, so no network needed
```
