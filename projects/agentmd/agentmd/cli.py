"""agentmd check | sync | list"""
import argparse
import json
import os
import sys
from dataclasses import asdict

from . import __version__
from .checks import SEVERITY_ORDER, run
from .discover import find_instruction_files
from .sync import DEFAULT_TARGETS, TARGETS, apply, plan

C = {"error": "\033[31m", "warning": "\033[33m", "info": "\033[36m", "dim": "\033[2m",
     "bold": "\033[1m", "green": "\033[32m", "reset": "\033[0m"}
ICON = {"error": "✖", "warning": "▲", "info": "·"}


def paint(s, c, on):
    return f"{C[c]}{s}{C['reset']}" if on else s


def use_color(args):
    return sys.stdout.isatty() and not getattr(args, "no_color", False) and not os.environ.get("NO_COLOR")


def cmd_check(args):
    if not os.path.isdir(args.path):
        print(f"agentmd: not a folder: {args.path}", file=sys.stderr)
        return 2
    rep = run(args.path)
    keep = SEVERITY_ORDER[: SEVERITY_ORDER.index(args.min_severity) + 1]
    issues = [i for i in rep.issues if i.severity in keep]
    if args.json:
        print(json.dumps({"files": [{"path": p, "agent": k} for p, k in rep.files],
                          "issues": [asdict(i) for i in issues]}, indent=2))
    else:
        color = use_color(args)
        if not rep.files:
            print("No agent instruction files found (AGENTS.md, CLAUDE.md, GEMINI.md, .cursor/rules, "
                  ".github/copilot-instructions.md…).\nCreate AGENTS.md, then run `agentmd sync`.")
            return 0
        by_file = {}
        for i in issues:
            by_file.setdefault(i.file, []).append(i)
        for path, kind in rep.files:
            items = by_file.get(path, [])
            if not items:
                if not args.quiet:
                    print(f"{paint('✔', 'green', color)} {path}  {paint('(' + kind + ')', 'dim', color)}")
                continue
            print(f"{paint(path, 'bold', color)}  {paint('(' + kind + ')', 'dim', color)}")
            for i in items:
                loc = f"L{i.line}" if i.line else "  "
                print(f"  {paint(ICON[i.severity] + ' ' + i.severity.ljust(7), i.severity, color)} {loc:<6} "
                      f"{i.message}  {paint('[' + i.rule + ']', 'dim', color)}")
                if i.fix:
                    print(f"                   → {i.fix}")
            print()
        counts = {s: sum(1 for i in issues if i.severity == s) for s in SEVERITY_ORDER}
        print(f"{len(rep.files)} instruction file{'s' if len(rep.files) != 1 else ''} checked · "
              f"{counts['error']} errors, {counts['warning']} warnings, {counts['info']} notes")
    limit = {"error": 0, "warning": 1}.get(args.fail_on)
    if limit is not None and any(SEVERITY_ORDER.index(i.severity) <= limit for i in issues):
        return 1
    return 0


def cmd_sync(args):
    src = args.source
    if not os.path.isfile(src):
        print(f"agentmd: source file not found: {src}\nWrite your instructions in AGENTS.md first "
              "(or pass --from FILE).", file=sys.stderr)
        return 2
    targets = [t.strip() for t in args.to.split(",")] if args.to else DEFAULT_TARGETS
    bad = [t for t in targets if t not in TARGETS]
    if bad:
        print(f"agentmd: unknown target(s): {', '.join(bad)} (choose from {', '.join(TARGETS)})", file=sys.stderr)
        return 2
    items = plan(src, targets)
    base = os.path.dirname(os.path.abspath(src))
    show = lambda p: os.path.relpath(p, os.getcwd()).replace(os.sep, "/")
    stale = [it for it in items if it[2] in ("create", "update")]
    hand = [it for it in items if it[2] == "handwritten"]
    if args.check:
        for path, _, status in items:
            print(f"  {status:<11} {show(path)}")
        if stale or hand:
            print(f"\nagentmd: {len(stale) + len(hand)} file(s) out of sync with {os.path.basename(src)}. "
                  "Run `agentmd sync`.")
            return 1
        print(f"\nAll agent files match {os.path.basename(src)}.")
        return 0
    written = apply(items, force=args.force)
    for path, _, status in items:
        if path in written:
            word = "created" if status == "create" else "updated" if status == "update" else "overwrote"
        elif status == "ok":
            word = "up to date"
        else:
            word = "skipped"
        print(f"  {word:<11} {show(path)}")
    if hand and not args.force:
        print("\nSkipped files you wrote by hand (they don't have agentmd's header). Merge anything you need "
              f"into {os.path.basename(src)}, then run `agentmd sync --force` to replace them.")
    return 0


def cmd_list(args):
    files = find_instruction_files(os.path.abspath(args.path))
    if not files:
        print("No agent instruction files found.")
        return 0
    for p, k in files:
        print(f"{k:<9} {p}")
    return 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # Windows pipes default to a legacy codepage
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower().replace("-", "") != "utf8":
            try:
                stream.reconfigure(errors="replace")
            except (ValueError, OSError):
                pass
    p = argparse.ArgumentParser(prog="agentmd", description="Keep CLAUDE.md, AGENTS.md, Cursor, Copilot and "
                                "Gemini instructions true and in sync.")
    p.add_argument("--version", action="version", version=f"agentmd {__version__}")
    sub = p.add_subparsers(dest="cmd")

    c = sub.add_parser("check", help="check instruction files against the repo (default)")
    c.add_argument("path", nargs="?", default=".")
    c.add_argument("--json", action="store_true")
    c.add_argument("--fail-on", choices=["error", "warning", "never"], default="error")
    c.add_argument("--min-severity", choices=SEVERITY_ORDER, default="info", help="hide less severe findings")
    c.add_argument("-q", "--quiet", action="store_true", help="hide files with no findings")
    c.add_argument("--no-color", action="store_true")

    s = sub.add_parser("sync", help="generate CLAUDE.md, GEMINI.md, Copilot and Cursor files from AGENTS.md")
    s.add_argument("--from", dest="source", default="AGENTS.md", help="source file (default: AGENTS.md)")
    s.add_argument("--to", help=f"comma-separated targets (default: {','.join(DEFAULT_TARGETS)})")
    s.add_argument("--check", action="store_true", help="don't write; exit 1 if anything is out of sync (CI)")
    s.add_argument("--force", action="store_true", help="also replace hand-written target files")

    l = sub.add_parser("list", help="list the agent instruction files in a repo")
    l.add_argument("path", nargs="?", default=".")

    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0] not in ("check", "sync", "list", "-h", "--help", "--version")):
        argv = ["check"] + argv
    args = p.parse_args(argv)
    return {"check": cmd_check, "sync": cmd_sync, "list": cmd_list}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
