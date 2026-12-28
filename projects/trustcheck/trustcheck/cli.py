"""trustcheck command line."""
import argparse
import json
import os
import subprocess
import sys
from dataclasses import asdict

from . import __version__
from .risk import LEVELS
from .scan import GROUPS, scan

ICON = {"danger": "✖", "review": "⚠", "note": "·"}
COLOR = {"danger": "31", "review": "33", "note": "2", "bold": "1", "dim": "2", "ok": "32"}


def _fix_streams():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower().replace("-", "") != "utf8":
            try:
                stream.reconfigure(errors="replace")
            except (ValueError, OSError):
                pass


def changed_files(root, ref):
    """Files changed since a git ref (committed, staged, unstaged and untracked), relative to root."""
    def git(*args):
        r = subprocess.run(["git", "-C", root] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode:
            msg = r.stderr.decode("utf-8", "replace").strip().splitlines()
            raise RuntimeError(msg[0] if msg else "git failed")
        return r.stdout.decode("utf-8", "replace")
    top = git("rev-parse", "--show-toplevel").strip()
    names = git("diff", "--name-only", ref).splitlines() + \
        git("ls-files", "--others", "--exclude-standard", "--full-name").splitlines()
    out = set()
    for n in names:
        full = os.path.normpath(os.path.join(top, n))
        rel = os.path.relpath(full, os.path.abspath(root)).replace(os.sep, "/")
        if not rel.startswith("../"):
            out.add(rel)
    return out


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
    p = argparse.ArgumentParser(prog="trustcheck", description="Before you trust a folder: show everything in it "
                                "that runs, or steers your AI agent, when you open it, trust it or install it.")
    p.add_argument("path", nargs="?", default=".", help="the repo or folder to check (default: here)")
    p.add_argument("--since", metavar="REF", help="only report files changed since a git ref, e.g. main "
                   "(for reviewing a pull request)")
    p.add_argument("--notes", action="store_true", help="also list normal things that run (install scripts, "
                   "MCP servers that ask first)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--fail-on", choices=["danger", "review", "never"], default="danger",
                   help="exit 1 if something this serious is found (default: danger)")
    p.add_argument("--no-color", action="store_true")
    p.add_argument("--version", action="version", version=f"trustcheck {__version__}")
    a = p.parse_args(argv)
    if not os.path.isdir(a.path):
        print(f"trustcheck: not a folder: {a.path}", file=sys.stderr)
        return 2
    color = not a.no_color and not a.json and sys.stdout.isatty() and not os.environ.get("NO_COLOR")

    def c(text, kind):
        return f"\033[{COLOR[kind]}m{text}\033[0m" if color else text

    s = scan(a.path)
    findings = s.findings
    if a.since:
        try:
            keep = changed_files(a.path, a.since)
        except (RuntimeError, OSError) as e:
            print(f"trustcheck: --since needs a git repo and a valid ref: {e}", file=sys.stderr)
            return 2
        findings = [f for f in findings if f.file in keep]
    counts = {lvl: sum(1 for f in findings if f.level == lvl) for lvl in LEVELS}

    if a.json:
        print(json.dumps({"path": os.path.abspath(a.path), "files_scanned": len(s.files),
                          "findings": [asdict(f) for f in findings], "summary": counts}, indent=2,
                         ensure_ascii=False))
    else:
        shown = [f for f in findings if a.notes or f.level != "note"]
        scope = f" (files changed since {a.since})" if a.since else ""
        print(c(f"trustcheck {os.path.abspath(a.path)}{scope}", "bold") + c(f"  {len(s.files)} files", "dim"))
        for key, label in GROUPS:
            items = [f for f in shown if f.group == key]
            if not items:
                continue
            print()
            print(c("▶ " + label, "bold"))
            for f in items:
                print(f"  {c(ICON[f.level] + ' ' + f.level, f.level):s}  {c(f'{f.file}:{f.line}', 'dim')}  {f.title}")
                if f.detail:
                    print(f"      {f.detail if len(f.detail) < 200 else f.detail[:199] + '…'}")
                for r in f.reasons:
                    print(c(f"      ↳ {r}", f.level if f.level != "note" else "dim"))
                if f.fix and f.level != "note":
                    print(c(f"      fix: {f.fix}", "dim"))
        print()
        hidden = counts["note"] if not a.notes else 0
        tail = f" (+{hidden} normal item{'s' * (hidden != 1)}; --notes to list)" if hidden else ""
        if counts["danger"]:
            msg = (f"{counts['danger']} dangerous, {counts['review']} to review{tail}. "
                   "Don't trust this folder until you've checked the dangerous items.")
            print(c(msg, "danger"))
        elif counts["review"]:
            print(c(f"Nothing dangerous found. {counts['review']} item(s) to review{tail}.", "review"))
        else:
            print(c(f"Nothing dangerous or unusual found{tail}.", "ok"))
        print(c("trustcheck looks for known patterns; a clean result is not a guarantee.", "dim"))
    if a.fail_on == "never":
        return 0
    worst = LEVELS[:LEVELS.index(a.fail_on) + 1]
    return 1 if any(counts[l] for l in worst) else 0


if __name__ == "__main__":
    sys.exit(main())
