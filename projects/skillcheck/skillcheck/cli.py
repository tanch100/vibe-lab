"""Command line entry point: `skillcheck [path]` and `skillcheck match "prompt" [path]`."""
import argparse
import json
import os
import sys
from dataclasses import asdict

from . import __version__
from .checks import SEVERITY_ORDER, check_collection, check_skill, find_skills, score
from .match import rank

C = {"error": "\033[31m", "warning": "\033[33m", "info": "\033[36m", "dim": "\033[2m",
     "bold": "\033[1m", "green": "\033[32m", "reset": "\033[0m"}
WEAK = 3.5  # below this, the best match shares only common words with the request
ICON = {"error": "✖", "warning": "▲", "info": "·"}


def paint(s, c, on):
    return f"{C[c]}{s}{C['reset']}" if on else s


def load(path):
    base = os.path.abspath(path)
    if os.path.isfile(base):
        base = os.path.dirname(os.path.dirname(base))
    files = find_skills(path)
    skills = [check_skill(f, base) for f in files]
    check_collection(skills)
    for sk in skills:
        sk.issues.sort(key=lambda i: (SEVERITY_ORDER.index(i.severity), i.file, i.line))
    return skills


def render(skills, color, quiet_ok):
    out = []
    for sk in skills:
        s = score(sk)
        if not sk.issues:
            if not quiet_ok:
                out.append(f"{paint('✔', 'green', color)} {paint(sk.name or sk.rel, 'bold', color)}  "
                           f"{paint(f'{s}/100', 'green', color)}  {paint(sk.rel, 'dim', color)}")
            continue
        col = "green" if s >= 90 else "warning" if s >= 60 else "error"
        out.append(f"{paint(sk.name or '(no name)', 'bold', color)}  {paint(f'{s}/100', col, color)}  "
                   f"{paint(sk.rel, 'dim', color)}")
        for i in sk.issues:
            loc = f"{i.file}:{i.line}" if i.line else i.file
            out.append(f"  {paint(ICON[i.severity] + ' ' + i.severity.ljust(7), i.severity, color)} "
                       f"{i.message}  {paint('[' + i.rule + ']', 'dim', color)}")
            out.append(paint(f"            {loc}", "dim", color))
            if i.fix:
                out.append(f"            → {i.fix}")
        out.append("")
    counts = {s: sum(1 for sk in skills for i in sk.issues if i.severity == s) for s in SEVERITY_ORDER}
    clean = sum(1 for sk in skills if not any(i.severity in ("error", "warning") for i in sk.issues))
    meta = sum(sk.meta_tokens for sk in skills)
    summary = (f"{len(skills)} skill{'s' if len(skills) != 1 else ''} checked · {clean} clean · "
               f"{counts['error']} errors, {counts['warning']} warnings, {counts['info']} notes · "
               f"~{meta:,} tokens of descriptions load at startup")
    out.append(summary)
    return "\n".join(out)


def render_prompt(skills):
    items = [(sk, i) for sk in skills for i in sk.issues if i.severity != "info"]
    if not items:
        return "skillcheck found no errors or warnings. Nothing to fix."
    lines = [
        "Fix the problems an automated check (skillcheck) found in my Agent Skills.",
        "Follow the Agent Skills spec: `name` is lowercase-hyphenated and matches the folder; `description`",
        "(max 1024 chars) says what the skill does AND when to use it, in the third person, with the words a",
        "user would actually type. Keep SKILL.md under 500 lines and move details into referenced files.",
        "Don't change what a skill does. If something is a false positive, say why and leave it.",
        "",
        "## Problems",
        "",
    ]
    for n, (sk, i) in enumerate(items, 1):
        loc = f"{i.file}:{i.line}" if i.line else i.file
        lines.append(f"{n}. [{i.severity.upper()}] `{loc}`: {i.message}")
        if i.fix:
            lines.append(f"   Fix: {i.fix}")
    return "\n".join(lines)


def cmd_check(args):
    if not os.path.exists(args.path):
        print(f"skillcheck: no such file or folder: {args.path}", file=sys.stderr)
        return 2
    skills = load(args.path)
    if not skills:
        print(f"skillcheck: no SKILL.md found under {args.path}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps([{"name": sk.name, "path": sk.rel, "score": score(sk), "description_tokens": sk.meta_tokens,
                           "body_tokens": sk.body_tokens, "issues": [asdict(i) for i in sk.issues]}
                          for sk in skills], indent=2))
    elif args.prompt:
        print(render_prompt(skills))
    else:
        color = sys.stdout.isatty() and not args.no_color and not os.environ.get("NO_COLOR")
        print(render(skills, color, args.quiet))
    limit = {"error": 0, "warning": 1}.get(args.fail_on)
    if limit is not None and any(SEVERITY_ORDER.index(i.severity) <= limit for sk in skills for i in sk.issues):
        return 1
    return 0


def cmd_match(args):
    skills = load(args.path)
    if not skills:
        print(f"skillcheck: no SKILL.md found under {args.path}", file=sys.stderr)
        return 2
    results = rank(skills, args.request, args.top)
    if args.json:
        print(json.dumps([{"name": sk.name, "path": sk.rel, "score": s, "matched": hits}
                          for s, sk, hits in results], indent=2))
        return 0
    if not results:
        print("No skill matches that request. An agent would probably not load any of these skills.")
        return 0
    best = results[0][0]
    print(f'Skills an agent is most likely to pick for: "{args.request}"\n')
    if best < WEAK:
        print("  (weak matches only: an agent may not use any of these)\n")
    for s, sk, hits in results:
        bar = "█" * max(1, round(12 * s / best))
        print(f"  {sk.name:<28} {bar:<12} {s:>5}   matched: {', '.join(hits)}")
    if len(results) > 1 and results[1][0] >= 0.8 * best:
        print(f"\n⚠ '{results[0][1].name}' and '{results[1][1].name}' are close. Sharpen their descriptions so the "
              "agent can tell them apart.")
    print("\n(Keyword-based estimate: real agents read the descriptions with a language model, "
          "but a skill that shares no words with a request is rarely chosen.)")
    return 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # Windows pipes default to a legacy codepage
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower().replace("-", "") != "utf8":
            try:
                stream.reconfigure(errors="replace")
            except (ValueError, OSError):
                pass
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "match":
        p = argparse.ArgumentParser(prog="skillcheck match",
                                    description="Show which skills an agent is likely to pick for a request.")
        p.add_argument("request", help='what a user might type, e.g. "turn this csv into a chart"')
        p.add_argument("path", nargs="?", default=".", help="skill or folder of skills (default: .)")
        p.add_argument("-n", "--top", type=int, default=5, help="how many to show (default 5)")
        p.add_argument("--json", action="store_true")
        return cmd_match(p.parse_args(argv[1:]))
    p = argparse.ArgumentParser(
        prog="skillcheck",
        description="Lint Agent Skills (SKILL.md) for Claude Code, Codex, Cursor and other agents. "
                    "Also: `skillcheck match \"request\" [path]`.")
    p.add_argument("path", nargs="?", default=".", help="a SKILL.md, a skill folder, or a folder of skills")
    fmt = p.add_mutually_exclusive_group()
    fmt.add_argument("--json", action="store_true", help="print JSON")
    fmt.add_argument("--prompt", action="store_true", help="print a fix-it prompt for your coding agent")
    p.add_argument("--fail-on", choices=["error", "warning", "never"], default="error",
                   help="exit 1 when issues at this level exist (default: error)")
    p.add_argument("-q", "--quiet", action="store_true", help="don't list skills that have no issues")
    p.add_argument("--no-color", action="store_true")
    p.add_argument("--version", action="version", version=f"skillcheck {__version__}")
    return cmd_check(p.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
