"""fakegreen command line."""
import argparse
import json
import os
import sys
from dataclasses import asdict

from . import __version__
from .checks import LEVELS, analyze
from .gitio import GitError, Repo

ICON = {"danger": "✖", "review": "⚠", "note": "·"}
COLOR = {"danger": "31", "review": "33", "note": "2", "bold": "1", "dim": "2", "ok": "32"}


def _fix_streams():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower().replace("-", "") != "utf8":
            try:
                stream.reconfigure(errors="replace")
            except (ValueError, OSError):
                pass


def _delta(a, b):
    d = b - a
    return "" if d == 0 else f" ({'+' if d > 0 else '−'}{abs(d)})"


def main(argv=None):
    try:
        return _main(argv)
    except BrokenPipeError:
        try:
            sys.stdout = open(os.devnull, "w")
        except OSError:
            pass
        return 1
    except KeyboardInterrupt:
        return 130


def _main(argv=None):
    _fix_streams()
    p = argparse.ArgumentParser(prog="fakegreen", description="Catch changes that make tests pass by weakening "
                                "them: deleted or skipped tests, looser assertions, changed expected answers, "
                                "CI and coverage cheats.")
    p.add_argument("path", nargs="?", default=".", help="a folder inside the git repo (default: here)")
    p.add_argument("--base", default="HEAD", help="compare against this commit or branch (default: HEAD, i.e. your "
                   "uncommitted changes); use main for a whole branch")
    p.add_argument("--head", help="compare to this commit instead of the files on disk")
    p.add_argument("--notes", action="store_true", help="also show small things (silenced linters, conditional skips)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--fail-on", choices=["danger", "review", "never"], default="danger",
                   help="exit 1 if something this serious is found (default: danger)")
    p.add_argument("--hook", action="store_true", help="Claude Code Stop hook mode: stay quiet unless tests were "
                   "weakened, then tell the agent on stderr and exit 2")
    p.add_argument("--no-color", action="store_true")
    p.add_argument("--version", action="version", version=f"fakegreen {__version__}")
    a = p.parse_args(argv)

    if a.hook:
        return hook(a)
    try:
        repo = Repo(a.path, a.base, a.head)
        findings, scores = analyze(repo)
    except GitError as e:
        print(f"fakegreen: {e}", file=sys.stderr)
        return 2
    counts = {lvl: sum(1 for f in findings if f.level == lvl) for lvl in LEVELS}
    totals = {k: [sum(getattr(s.old, k) for s in scores), sum(getattr(s.new, k) for s in scores)]
              for k in ("tests", "assertions", "skips")}

    if a.json:
        print(json.dumps({"base": a.base, "head": a.head or "working tree",
                          "findings": [asdict(f) for f in findings],
                          "files": [{"file": s.file, "status": s.status,
                                     "before": {"tests": s.old.tests, "assertions": s.old.assertions, "skips": s.old.skips},
                                     "after": {"tests": s.new.tests, "assertions": s.new.assertions, "skips": s.new.skips}}
                                    for s in scores],
                          "totals": totals, "summary": counts}, indent=2, ensure_ascii=False))
    else:
        color = not a.no_color and sys.stdout.isatty() and not os.environ.get("NO_COLOR")

        def c(text, kind):
            return f"\033[{COLOR[kind]}m{text}\033[0m" if color else text

        target = f"{a.base}..{a.head}" if a.head else (f"{a.base} → your working tree")
        print(c(f"fakegreen {target}", "bold"))
        if scores:
            print()
            w = max(len(s.file) for s in scores[:30])
            print(c(f"  {'test file':<{w}}  {'tests':>11}  {'assertions':>13}  {'skipped':>9}", "dim"))
            for s in scores[:30]:
                tag = {"A": " (new)", "D": " (deleted)", "R": " (moved)"}.get(s.status, "")
                print(f"  {s.file:<{w}}  {s.old.tests:>4} → {s.new.tests:<4}  {s.old.assertions:>5} → "
                      f"{s.new.assertions:<5}  {s.old.skips:>3} → {s.new.skips:<3}" + c(tag, "dim"))
            if len(scores) > 30:
                print(c(f"  …and {len(scores) - 30} more test files", "dim"))
        shown = [f for f in findings if a.notes or f.level != "note"]
        if shown:
            print()
        for f in shown:
            print(f"  {c(ICON[f.level] + ' ' + f.level, f.level)}  {c(f'{f.file}:{f.line}', 'dim')}  {f.title}")
            for d in f.detail:
                print(f"      {d}")
            if f.fix and f.level != "note":
                print(c(f"      fix: {f.fix}", "dim"))
        print()
        t = totals
        line = (f"tests {t['tests'][0]} → {t['tests'][1]}{_delta(*t['tests'])} · assertions {t['assertions'][0]} → "
                f"{t['assertions'][1]}{_delta(*t['assertions'])} · skipped {t['skips'][0]} → {t['skips'][1]}"
                f"{_delta(*t['skips'])}") if scores else "no test files changed"
        hidden = counts["note"] if not a.notes else 0
        more = f" (+{hidden} note{'s' * (hidden != 1)}; --notes to show)" if hidden else ""
        if counts["danger"]:
            print(c(f"✖ {counts['danger']} way(s) the tests were weakened, {counts['review']} to review{more}. "
                    f"{line}", "danger"))
        elif counts["review"]:
            print(c(f"⚠ Nothing clearly weakened; {counts['review']} change(s) to review{more}. {line}", "review"))
        else:
            print(c(f"✔ No weakened tests found{more}. {line}", "ok"))
    if a.fail_on == "never":
        return 0
    worst = LEVELS[:LEVELS.index(a.fail_on) + 1]
    return 1 if any(counts[l] for l in worst) else 0


def hook(a):
    """Claude Code Stop hook: exit 2 with a message on stderr makes the agent keep working instead of stopping."""
    try:
        data = json.loads(sys.stdin.read() or "{}") if not sys.stdin.isatty() else {}
    except ValueError:
        data = {}
    if data.get("stop_hook_active"):
        return 0  # we already asked once; don't trap the agent in a loop
    cwd = data.get("cwd") or a.path
    try:
        findings, _ = analyze(Repo(cwd, a.base, a.head))
    except GitError:
        return 0  # not a git repo: nothing to check
    bad = [f for f in findings if f.level == "danger" or (a.fail_on == "review" and f.level == "review")]
    if not bad:
        return 0
    lines = ["fakegreen: these changes make tests pass by weakening them, not by fixing the code:"]
    for f in bad[:10]:
        lines.append(f"- {f.file}:{f.line} {f.title}" + (f" ({f.detail[0]})" if f.detail else ""))
    lines.append("Restore the tests and fix the code instead. If a change is truly intended, tell the user why, "
                 "or mark the line with a `fakegreen: ok` comment.")
    print("\n".join(lines), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
