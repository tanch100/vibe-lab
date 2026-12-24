"""mcpcheck command line."""
import argparse
import json
import os
import re
import sys

from . import __version__
from .client import ServerError, inspect
from .config import Server, check_server, display_path, expand, find_files, load_file
from .lint import SEVERITY_ORDER, Issue, lint, tool_cost

ICON = {"error": "✖", "warning": "⚠", "info": "ℹ"}
COLOR = {"error": "31", "warning": "33", "info": "36", "dim": "2", "bold": "1", "ok": "32"}


def _fix_streams():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower().replace("-", "") != "utf8":
            try:
                stream.reconfigure(errors="replace")
            except (ValueError, OSError):
                pass


class Out:
    def __init__(self, color):
        self.color = color

    def c(self, text, kind):
        return f"\033[{COLOR[kind]}m{text}\033[0m" if self.color else text

    def issue(self, i, indent="    "):
        who = f"{i.where}: " if i.where.startswith("tool ") else ""
        print(f"{indent}{self.c(ICON[i.severity] + ' ' + i.severity, i.severity)}  {who}{i.message}  "
              f"{self.c('[' + i.rule + ']', 'dim')}")
        if i.fix:
            print(f"{indent}   {self.c('fix: ' + i.fix, 'dim')}")


def run_server(server, timeout, cwd):
    """Start one stdio server and return (inspect-result or None, issues)."""
    spec = server.spec
    env = {k: expand(v) for k, v in (spec.get("env") or {}).items()} if isinstance(spec.get("env"), dict) else {}
    args = [expand(a) for a in server.args]
    workdir = expand(spec.get("cwd")) or cwd
    try:
        res = inspect(expand(server.command), args, env, workdir, timeout)
    except ServerError as e:
        return None, [Issue("error", "start-failed", f"didn't start: {e}", f"server '{server.name}'",
                            "Run the command yourself in a terminal to see the full error.")]
    issues = lint(res)
    for i in issues:
        if not i.where or i.where == "server":
            i.where = f"server '{server.name}'"
    return res, issues


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def guess_name(argv):
    """A readable name for `mcpcheck run -- <command>`: the package or script, not the runner."""
    runners = {"npx", "bunx", "pnpx", "uvx", "pipx", "node", "python", "python3", "py", "deno", "bun", "uv",
               "docker", "run", "dlx", "exec"}
    skip = False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--from", "--with", "-p", "--package"):
            skip = True
            continue
        base = os.path.basename(a).lower().replace(".exe", "").replace(".cmd", "")
        if a.startswith("-") or base in runners or re.match(r"^(python|pypy|node|deno|bun)[\d.]*w?$", base):
            continue
        name = re.sub(r"\.(py|js|mjs|ts)$", "", os.path.basename(a.rstrip("/\\")))
        return re.sub(r"(?<=.)@[^/@]*$", "", name) or a
    return os.path.basename(argv[0])


def summarize(res):
    info = res["init"].get("serverInfo") or {}
    who = f"{info.get('name', '?')} {info.get('version', '')}".strip()
    parts = [plural(len(res["tools"]), "tool")]
    if res["prompts"]:
        parts.append(plural(len(res["prompts"]), "prompt"))
    if res["resources"]:
        parts.append(plural(len(res["resources"]), "resource"))
    return who, ", ".join(parts)


def print_tools(out, res, indent="      "):
    rows = sorted(((tool_cost(t), t.get("name", "?")) for t in res["tools"] if isinstance(t, dict)), reverse=True)
    for cost, name in rows:
        print(f"{indent}{cost:>6,}  {name}")


def main(argv=None):
    try:
        return _main(argv)
    except BrokenPipeError:  # e.g. `mcpcheck | head`
        try:
            sys.stdout = open(os.devnull, "w")
        except OSError:
            pass
        return 1
    except KeyboardInterrupt:
        return 130


def _main(argv=None):
    _fix_streams()
    argv = list(sys.argv[1:] if argv is None else argv)
    direct = None
    if argv and argv[0] == "run":
        if "--" in argv:
            k = argv.index("--")
            direct, argv = argv[k + 1:], argv[1:k]
        else:
            direct, argv = argv[1:], []
        if not direct:
            print("usage: mcpcheck run [options] -- <command> [args...]", file=sys.stderr)
            return 2
    p = argparse.ArgumentParser(prog="mcpcheck", description="Check MCP server configs and the servers in them: "
                                "do they start, are their tools well defined, and how much context do they cost?")
    p.add_argument("paths", nargs="*", help="project folders or config files (default: current folder)")
    p.add_argument("--user", action="store_true", help="also check your user-level configs (Claude Desktop, "
                   "Claude Code, Cursor, Gemini, Windsurf)")
    p.add_argument("--no-start", action="store_true", help="only check the config files; don't start servers")
    p.add_argument("--tools", action="store_true", help="list every tool with its token cost")
    p.add_argument("--timeout", type=float, default=60, help="seconds to wait for each server (default 60)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--fail-on", choices=["error", "warning", "info", "never"], default="error",
                   help="exit 1 if there's an issue this serious (default: error)")
    p.add_argument("--no-color", action="store_true")
    p.add_argument("--version", action="version", version=f"mcpcheck {__version__}")
    a = p.parse_args(argv)
    out = Out(not a.no_color and not a.json and sys.stdout.isatty() and not os.environ.get("NO_COLOR"))
    cwd = os.getcwd()

    groups = []  # (source, file issues, [servers])
    if direct:
        groups.append(("command line", [], [Server(guess_name(direct), "command line",
                                                   {"command": direct[0], "args": direct[1:]})]))
    else:
        files = []
        for path in a.paths or ["."]:
            if os.path.isfile(path):
                files.append((path, None))
            elif os.path.isdir(path):
                files += find_files(path)
            else:
                print(f"mcpcheck: no such file or folder: {path}", file=sys.stderr)
                return 2
        if a.user:
            from .config import user_files
            files += [(f, k) for f, k in user_files() if os.path.isfile(f)]
        seen = set()
        for f, key in files:
            real = os.path.realpath(f)
            if real in seen:
                continue
            seen.add(real)
            servers, issues = load_file(f, key)
            groups.append((display_path(f) if not servers else servers[0].source.split(" (project")[0],
                           issues, servers))
        if not groups:
            msg = ("No MCP config found here (looked for .mcp.json, .cursor/mcp.json, .vscode/mcp.json, "
                   ".gemini/settings.json, .roo/mcp.json, mcp.json). Try --user for your app-wide configs, or "
                   "`mcpcheck run -- <command>` to test one server.")
            if a.json:
                print(json.dumps({"files": [], "servers": [], "message": msg}))
            else:
                print(msg)
            return 0

    report = {"files": [], "servers": []}
    total_tools, counts = 0, {s: 0 for s in SEVERITY_ORDER}
    file_tokens = []
    for source, file_issues, servers in groups:
        all_tools, this_file = {}, 0
        report["files"].append({"path": source, "servers": [s.name for s in servers],
                                "issues": [vars(i) for i in file_issues]})
        if not a.json:
            print(out.c(source, "bold") + out.c(f"  ({len(servers)} server{'s' * (len(servers) != 1)})", "dim"))
            for i in file_issues:
                out.issue(i, "  ")
        for i in file_issues:
            counts[i.severity] += 1
        for s in servers:
            check_server(s)
        unpinned = [s for s in servers if any(i.rule == "unpinned" for i in s.issues)]
        if len(unpinned) > 1:
            for s in unpinned:
                s.issues = [i for i in s.issues if i.rule != "unpinned"]
            i = Issue("info", "unpinned", f"{len(unpinned)} servers run a package without a fixed version ("
                      + ", ".join(s.name for s in unpinned) + "), so a new release can change them without you "
                      "noticing", source, "Pin versions (e.g. pkg@1.2.3 or pkg==1.2.3) where you want repeatable "
                      "behaviour.")
            file_issues.append(i)
            report["files"][-1]["issues"].append(vars(i))
            counts["info"] += 1
            if not a.json:
                out.issue(i, "  ")
        for s in servers:
            res, run_issues = None, []
            disabled = s.spec.get("disabled") is True
            if s.transport == "stdio" and not a.no_start and not disabled and s.command and not any(
                    i.rule == "config-command" and i.severity == "error" for i in s.issues):
                res, run_issues = run_server(s, a.timeout, cwd)
            issues = sorted(s.issues + run_issues, key=lambda i: (SEVERITY_ORDER.index(i.severity), i.where))
            for i in issues:
                counts[i.severity] += 1
            entry = {"name": s.name, "source": s.source, "transport": s.transport,
                     "issues": [vars(i) for i in issues]}
            cost = None
            if res:
                cost = sum(tool_cost(t) for t in res["tools"] if isinstance(t, dict))
                this_file += cost
                total_tools += len(res["tools"])
                for t in res["tools"]:
                    if isinstance(t, dict) and t.get("name"):
                        all_tools.setdefault(t["name"], []).append(s.name)
                who, what = summarize(res)
                entry.update({"server_info": res["init"].get("serverInfo"), "startup_seconds": res["startup_seconds"],
                              "tools": [{"name": t.get("name"), "tokens": tool_cost(t)} for t in res["tools"]
                                        if isinstance(t, dict)],
                              "prompts": len(res["prompts"]), "resources": len(res["resources"]),
                              "context_tokens": cost})
            report["servers"].append(entry)
            if a.json:
                continue
            if s.transport == "stdio":
                desc = " ".join([s.command or "?"] + s.args)
            else:
                desc = f"{s.transport} {s.spec.get('url') or s.spec.get('serverUrl') or ''}"
            print(f"  {out.c(s.name, 'bold')}  {out.c(desc[:100], 'dim')}")
            if res:
                print(f"    {out.c('✔', 'ok')} started in {res['startup_seconds']}s · {who} · {what}")
                print(f"    context cost: ~{cost:,} tokens")
                if a.tools:
                    print_tools(out, res)
            elif s.transport != "stdio":
                print(f"    {out.c('remote server: config checked, not connected', 'dim')}")
            elif a.no_start:
                print(f"    {out.c('not started (--no-start)', 'dim')}")
            elif disabled:
                print(f"    {out.c('disabled: not started', 'dim')}")
            for i in issues:
                out.issue(i)
        for n, srv in sorted(all_tools.items()):
            if len(set(srv)) > 1:
                i = Issue("warning", "tool-clash", f"tool '{n}' is offered by {' and '.join(sorted(set(srv)))}",
                          source, "Clients may rename or drop one of them, and the model may call the wrong one.")
                counts["warning"] += 1
                report["files"][-1]["issues"].append(vars(i))
                if not a.json:
                    out.issue(i, "  ")
        report["files"][-1]["context_tokens"] = this_file
        file_tokens.append((this_file, source))
        if not a.json:
            if len(groups) > 1 and this_file:
                print(out.c(f"  = ~{this_file:,} tokens for apps that read {source}", "dim"))
            print()

    heavy = sorted({(t["tokens"], t["name"], e["name"]) for e in report["servers"] for t in e.get("tools", [])},
                   reverse=True)[:5]
    if heavy and not a.json and not a.tools and len({srv for _, _, srv in heavy}) > 1:
        print("Biggest tools: " + ", ".join(f"{n} ({srv}) ~{c:,}" for c, n, srv in heavy))
    total_tokens, biggest = max(file_tokens) if file_tokens else (0, "")
    report["summary"] = {"servers": sum(len(g[2]) for g in groups), "tools": total_tools,
                         "context_tokens": total_tokens, **counts}
    if a.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        started = sum(1 for e in report["servers"] if "context_tokens" in e)
        line = f"{report['summary']['servers']} server(s), {started} started · "
        if started:
            line += (f"{plural(total_tools, 'tool')} · ~{total_tokens:,} tokens of context before you type anything"
                     + (f" (in {biggest}, the heaviest file)" if sum(1 for t, _ in file_tokens if t) > 1 else "")
                     + " · ")
        line += f"{counts['error']} error(s), {counts['warning']} warning(s), {counts['info']} note(s)"
        print(out.c(line, "error" if counts["error"] else "warning" if counts["warning"] else "ok"))
    if a.fail_on == "never":
        return 0
    worst = SEVERITY_ORDER[:SEVERITY_ORDER.index(a.fail_on) + 1]
    return 1 if any(counts[s] for s in worst) else 0


if __name__ == "__main__":
    sys.exit(main())
