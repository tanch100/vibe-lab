"""Check agent instruction files against the repository they describe."""
import difflib
import fnmatch
import os
import re
import shlex
from dataclasses import dataclass

from .discover import Repo, find_instruction_files, read
from .sync import MARK, TARGETS, plan

SEVERITY_ORDER = ["error", "warning", "info"]
CLAUDE_SIZE_WARN = 40_000  # characters; Claude Code warns about memory files bigger than this

PNPM_BUILTINS = set("""add audit bin c config create dedupe deploy dlx doctor env exec fetch help i import
improve info init install install-test it licenses link list ln ls outdated pack patch patch-commit
patch-remove prune publish rb rebuild recursive remove rm root run self-update server setup store
t test un uninstall unlink up update upgrade v view why approve-builds ignored-builds cat-file
cat-index find-hash start stop restart version login logout whoami owner search cache""".split())
YARN_BUILTINS = set("""add bin cache config constraints dedupe dlx exec explain info init install link
node npm pack patch patch-commit plugin rebuild remove run search set stage unlink unplug up upgrade
upgrade-interactive version why workspace workspaces global import licenses list login logout outdated
owner publish tag team test autoclean check create generate-lock-entry policies start help
audit""".split())
BUN_BUILTINS = set("""add build create exec i init install link outdated patch pm publish remove repl
rm test unlink update upgrade x audit info why""".split())
NPM_SCRIPT_ALIASES = {"test": "test", "t": "test", "tst": "test", "start": "start", "stop": "stop",
                      "restart": "restart"}
NPM_RUN = {"run", "run-script", "rum", "urn"}
SHELL_LANGS = {"", "bash", "sh", "shell", "zsh", "console", "terminal", "shellsession", "fish", "ps",
               "powershell", "pwsh", "cmd", "bat"}
RUNNERS = {"python", "python3", "node", "bash", "sh", "zsh", "tsx", "ts-node", "deno", "bun", "ruby",
           "perl", "pwsh", "uv", "poetry"}
SECRET_PATTERNS = [
    ("AWS key", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("Anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("OpenAI key", re.compile(r"\bsk-(proj-)?[A-Za-z0-9_\-]{32,}")),
    ("GitHub token", re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})")),
    ("Stripe live key", re.compile(r"\b(sk|rk)_live_[A-Za-z0-9]{16,}")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
]
PATH_EXT = re.compile(r"\.(md|mdx|txt|json|jsonc|ya?ml|toml|py|js|mjs|cjs|ts|tsx|jsx|rs|go|rb|java|kt|sh|"
                      r"css|scss|html|sql|lock|cfg|ini|env|example|svelte|vue|astro|c|h|cpp|hpp|swift|mdc)$")


@dataclass
class Issue:
    severity: str
    rule: str
    message: str
    file: str
    line: int = 0
    fix: str = ""


class Report:
    def __init__(self, root):
        self.root = root
        self.files = []        # (rel, kind)
        self.issues = []

    def add(self, *a, **k):
        self.issues.append(Issue(*a, **k))


# ------------------------------------------------------------------ text helpers

def code_blocks(text):
    """Yield (lang, first_line_no, lines) for fenced blocks."""
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        m = re.match(r"^\s*(`{3,}|~{3,})\s*([\w+-]*)", lines[i])
        if m:
            fence, lang = m.group(1), m.group(2).lower()
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith(fence):
                j += 1
            yield lang, i + 2, lines[i + 1:j]
            i = j + 1
        else:
            i += 1


def prose_lines(text):
    """(line_no, line) outside fenced code blocks."""
    in_fence, fence = False, ""
    for n, line in enumerate(text.split("\n"), 1):
        m = re.match(r"^\s*(`{3,}|~{3,})", line)
        if m:
            if not in_fence:
                in_fence, fence = True, m.group(1)
                continue
            if line.strip().startswith(fence):
                in_fence = False
                continue
        if not in_fence:
            yield n, line


INLINE = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
LINK = re.compile(r"\[[^\]]*\]\(\s*<?([^)\s>]+)>?[^)]*\)")


# ------------------------------------------------------------------ commands

def split_chain(cmd):
    return [p.strip() for p in re.split(r"\s*(?:&&|\|\||;|\|)\s*", cmd) if p.strip()]


def tokens_of(part):
    part = re.sub(r"(^|\s)#.*$", "", part).strip()
    try:
        toks = shlex.split(part, posix=True)
    except ValueError:
        toks = part.split()
    while toks and (re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0]) or toks[0] in ("sudo", "time", "env")):
        toks = toks[1:]
    return toks


def commands_in(text):
    """(line_no, command_string, cwd_hint) from shell code blocks and inline code."""
    out = []
    for lang, first, lines in code_blocks(text):
        if lang not in SHELL_LANGS:
            continue
        for k, line in enumerate(lines):
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            s = re.sub(r"^(\$|>|PS>|%)\s+", "", s)
            out.append((first + k, s, "block"))
    for n, line in prose_lines(text):
        for m in INLINE.finditer(line):
            out.append((n, m.group(1).strip(), "inline"))
    return out


def resolve_package(repo, name):
    pkgs = repo.workspace_packages()
    if name in pkgs:
        return pkgs[name]
    if name.startswith(("./", "../")) or "/" in name and not name.startswith("@"):
        cand = os.path.normpath(name.lstrip("./")).replace(os.sep, "/")
        if repo.package(cand) is not None:
            return cand
    return None


def check_js(repo, toks, cwd, report, rel, line, seen_pm):
    pm = toks[0]
    args = toks[1:]
    if any(a in ("-g", "--global") for a in args) or (pm == "yarn" and args[:1] == ["global"]):
        return
    if pm == "bunx" or (pm == "pnpm" and args[:1] == ["dlx"]) or (pm == "yarn" and args[:1] == ["dlx"]):
        return
    repo_pm = repo.package_manager(cwd)
    if repo_pm and pm != repo_pm and pm in ("npm", "pnpm", "yarn", "bun") and (rel, pm) not in seen_pm:
        if not (pm == "npm" and args[:1] in (["install"], ["i"]) and len(args) > 1 and args[1].startswith("-g")):
            seen_pm.add((rel, pm))
            report.add("warning", "wrong-package-manager",
                       f"uses `{pm}`, but this repo uses {repo_pm} (lockfile / packageManager)", rel, line,
                       fix=f"Replace `{pm} …` with the {repo_pm} equivalent.")
    # flags that pick a package or folder
    target_dir, filters, recursive, rest = cwd, [], False, []
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("--filter", "-F", "--workspace", "-w") and i + 1 < len(args) and not (pm == "pnpm" and a == "-w"):
            filters.append(args[i + 1])
            i += 2
            continue
        if a.startswith(("--filter=", "--workspace=")):
            filters.append(a.split("=", 1)[1])
        elif a in ("-C", "--dir", "--prefix", "--cwd") and i + 1 < len(args):
            target_dir = os.path.normpath(os.path.join(cwd, args[i + 1])).replace(os.sep, "/").lstrip("./")
            i += 2
            continue
        elif a.startswith(("--dir=", "--prefix=", "--cwd=")):
            target_dir = os.path.normpath(os.path.join(cwd, a.split("=", 1)[1])).replace(os.sep, "/").lstrip("./")
        elif a in ("-r", "--recursive", "-ws", "--workspaces", "--all", "-w", "--workspace-root"):
            recursive = recursive or a not in ("-w", "--workspace-root")
            if a in ("-w", "--workspace-root"):
                target_dir = ""
        elif a.startswith("-"):
            pass
        else:
            rest.append(a)
        i += 1
    if pm == "yarn" and rest[:1] == ["workspace"] and len(rest) >= 3:
        filters.append(rest[1])
        rest = rest[2:]
    if pm == "yarn" and rest[:1] == ["workspaces"]:
        return
    if not rest:
        return
    sub = rest[0]
    explicit = False
    if sub in NPM_RUN or (pm != "npm" and sub == "run"):
        if len(rest) < 2:
            return
        script, explicit = rest[1], True
    elif pm == "npm":
        if sub not in NPM_SCRIPT_ALIASES:
            return
        script, explicit = NPM_SCRIPT_ALIASES[sub], True
    elif pm == "pnpm":
        if sub in ("test", "t", "start", "stop", "restart"):
            script, explicit = {"t": "test"}.get(sub, sub), True
        elif sub in PNPM_BUILTINS:
            return
        else:
            script = sub
    elif pm == "yarn":
        if sub in ("test", "start"):
            script, explicit = sub, True
        elif sub in YARN_BUILTINS:
            return
        else:
            script = sub
    else:  # bun
        if sub in BUN_BUILTINS:
            return
        script = sub
    if pm == "bun" and (PATH_EXT.search(script) or "/" in script):
        return check_path_arg(repo, script, cwd, report, rel, line)
    if any(c in script for c in "<>{}$*") or script.startswith("-"):
        return
    # which package.json(s)?
    if filters:
        dirs = []
        for f in filters:
            if any(c in f for c in "*{}[]!.") and not f.startswith(("./", "@")) or "..." in f or "*" in f:
                return  # globs / graph selectors: can't resolve reliably
            d = resolve_package(repo, f)
            if d is None:
                return
            dirs.append(d)
    elif recursive:
        if any(script in ((repo.package(d) or {}).get("scripts") or {}) for d in repo.workspace_packages().values()):
            return
        dirs = [repo.nearest_package_dir(target_dir)]
    else:
        dirs = [repo.nearest_package_dir(target_dir)]
    for d in dirs:
        if d is None:
            return
        pkg = repo.package(d) or {}
        scripts = pkg.get("scripts") or {}
        if script in scripts:
            continue
        deps = set()
        for k in ("dependencies", "devDependencies", "optionalDependencies"):
            deps.update((pkg.get(k) or {}).keys())
        if not explicit and (script in deps or script in COMMON_BINS):
            continue  # `pnpm vitest` runs a tool binary, not a script
        where = f"{d}/package.json" if d else "package.json"
        homes = sorted(wd for wd in repo.workspace_packages().values()
                       if script in ((repo.package(wd) or {}).get("scripts") or {}))
        if homes:
            loc = f"{homes[0]}/package.json" if homes[0] else "package.json"
            more = f" (and {len(homes) - 1} more)" if len(homes) > 1 else ""
            report.add("info", "script-elsewhere", f"`{' '.join(toks)}`: '{script}' isn't in {where}, only in "
                       f"{loc}{more}. Say which folder to run it from", rel, line,
                       fix=f"Write it as `cd {homes[0]} && {' '.join(toks)}` or use --filter.")
            continue
        near = difflib.get_close_matches(script, list(scripts), n=1, cutoff=0.6)
        hint = f" Did you mean `{near[0]}`?" if near else ""
        sev = "error" if explicit else "warning"
        report.add(sev, "missing-script", f"`{' '.join(toks)}`: no script '{script}' in {where}.{hint}", rel, line,
                   fix="Update the instructions to a script that exists, or add the script.")


COMMON_BINS = set("""tsc vitest jest eslint prettier tsx turbo nx next vite biome playwright changeset
lerna husky lint-staged rollup webpack esbuild tsup astro svelte-kit nuxt remix wrangler prisma drizzle-kit
storybook cypress mocha ava c8 nyc knip oxlint ts-node degit vue-tsc svelte-check typedoc""".split())


def check_path_arg(repo, arg, cwd, report, rel, line, rule="missing-file"):
    if any(c in arg for c in "<>{}$*?[]") or arg.startswith(("-", "/", "~", "http")):
        return
    cand = os.path.normpath(os.path.join(cwd, arg)).replace(os.sep, "/")
    if os.path.exists(repo.abs(cand)) or os.path.exists(repo.abs(arg)):
        return
    if repo.ignored([cand.lstrip("./"), os.path.normpath(arg).replace(os.sep, "/")]):
        return
    report.add("error", rule, f"`{arg}` doesn't exist (looked in {cwd or 'repo root'}/)", rel, line,
               fix="Fix the path in the instructions or restore the file.")


def check_command(repo, cmd, cwd, report, rel, line, seen_pm):
    """Check one shell command line; returns the cwd after any `cd`."""
    for part in split_chain(cmd):
        toks = tokens_of(part)
        if not toks:
            continue
        head = toks[0]
        if head == "cd" and len(toks) > 1:
            if not any(c in toks[1] for c in "$<>{}~") and not toks[1].startswith("/"):
                nd = os.path.normpath(os.path.join(cwd, toks[1])).replace(os.sep, "/")
                cwd = "" if nd in (".", "") else nd
            continue
        if head in ("npm", "pnpm", "yarn", "bun", "bunx"):
            check_js(repo, toks, cwd, report, rel, line, seen_pm)
        elif head == "make":
            d, targets_req = cwd, []
            it = iter(range(1, len(toks)))
            skip = False
            for k in it:
                t = toks[k]
                if skip:
                    skip = False
                    continue
                if t in ("-C", "--directory"):
                    if k + 1 < len(toks):
                        d = os.path.normpath(os.path.join(cwd, toks[k + 1])).replace(os.sep, "/").lstrip("./")
                    skip = True
                elif t.startswith("-") or "=" in t:
                    continue
                else:
                    targets_req.append(t)
            targets, dynamic = repo.make_targets(d)
            if targets is None and d == cwd and cwd:
                d = ""  # nested instruction files usually mean "from the repo root"
                targets, dynamic = repo.make_targets(d)
            if targets is None:
                if targets_req and os.path.isdir(repo.abs(d or ".")):
                    report.add("error", "missing-makefile", f"`{part}`: there is no Makefile in {d or 'the repo root'}",
                               rel, line, fix="Update the command or add the Makefile.")
                continue
            if dynamic:
                continue
            for t in targets_req:
                if t not in targets and not any(fnmatch.fnmatch(t, x.replace("%", "*")) for x in targets if "%" in x):
                    near = difflib.get_close_matches(t, sorted(targets), n=1, cutoff=0.6)
                    hint = f" Did you mean `make {near[0]}`?" if near else ""
                    report.add("error", "missing-make-target", f"`{part}`: Makefile has no target '{t}'.{hint}",
                               rel, line, fix="Update the instructions or add the target.")
        elif head == "just":
            recipes = repo.just_recipes(cwd)
            if recipes is None and cwd:
                recipes = repo.just_recipes("")
            args = [t for t in toks[1:] if not t.startswith("-")]
            if recipes is None or not args:
                continue
            if args[0] not in recipes:
                near = difflib.get_close_matches(args[0], sorted(recipes), n=1, cutoff=0.6)
                hint = f" Did you mean `just {near[0]}`?" if near else ""
                report.add("error", "missing-just-recipe", f"`{part}`: justfile has no recipe '{args[0]}'.{hint}",
                           rel, line, fix="Update the instructions or add the recipe.")
        elif head in RUNNERS or head.startswith("./") or head.startswith(("scripts/", "bin/", "tools/")):
            if head.startswith(("./", "scripts/", "bin/", "tools/")):
                check_path_arg(repo, head, cwd, report, rel, line, "missing-script-file")
                continue
            rest = [t for t in toks[1:] if not t.startswith("-")]
            if head in ("uv", "poetry"):
                rest = rest[1:] if rest[:1] == ["run"] else []
                if rest and rest[0] in RUNNERS:
                    rest = rest[1:]
            if head == "deno" and rest[:1] in (["run"], ["task"]):
                if rest[0] == "task":
                    continue
                rest = rest[1:]
            if rest and PATH_EXT.search(rest[0]) and ("/" in rest[0] or rest[0].count(".") == 1):
                if head in ("python", "python3") and "-m" in toks:
                    continue
                check_path_arg(repo, rest[0], cwd, report, rel, line, "missing-script-file")
    return cwd


# ------------------------------------------------------------------ paths

def clean_path(p):
    p = p.strip().strip("'\"")
    p = p.split("::")[0]  # pytest node ids: tests/test_x.py::test_name
    p = re.sub(r"(:\d+(-\d+)?(:\d+)?|#[\w-]*)$", "", p)
    p = p.rstrip(".,;:)")
    if p.endswith("()"):
        return ""
    return p


def looks_like_path(p):
    if not p or " " in p or len(p) > 200:
        return False
    if re.match(r"^[a-z][a-z0-9+.-]*:", p, re.I) or p.startswith(("/", "~", "$", "-", "@", "<", "#", "*", "!")):
        return False
    if any(c in p for c in "<>{}*?[]|()=,'\"`\\") or "..." in p:
        return False
    return "/" in p or bool(PATH_EXT.search(p)) and not re.match(r"^\w+\.\w+\(", p)


def check_paths(repo, text, rel, report, base):
    cands = []
    for n, line in prose_lines(text):
        if line.lstrip().startswith(">"):
            continue
        for m in INLINE.finditer(line):
            inner = m.group(1).strip()
            if " " in inner:
                continue
            cands.append((n, clean_path(inner), False))
        for m in LINK.finditer(line):
            cands.append((n, clean_path(m.group(1).split("#")[0]), True))
    missing = []
    for n, p, is_link in cands:
        if not looks_like_path(p):
            continue
        trimmed = p[2:] if p.startswith("./") else p
        options = [os.path.normpath(os.path.join(base, trimmed)).replace(os.sep, "/"),
                   os.path.normpath(trimmed).replace(os.sep, "/")]
        if any(os.path.exists(repo.abs(o)) for o in options):
            continue
        first = trimmed.split("/")[0]
        anchored = is_link or p.startswith("./") or first in ("..",) or any(
            os.path.isdir(repo.abs(os.path.join(b, first))) for b in (base, ""))
        if not anchored:
            continue  # e.g. `react/jsx-runtime`, `foo.ts` mentioned in passing
        if "/" not in trimmed and not is_link and not p.startswith("./"):
            continue  # a bare file name like `config.ts` could live anywhere
        missing.append((n, p, [o.lstrip("./") for o in options], is_link))
    ignored = repo.ignored(sorted({o for m in missing for o in m[2]}))
    for n, p, opts, is_link in missing:
        if any(o in ignored for o in opts):
            continue  # git-ignored output (build dirs, test baselines) needn't exist in a checkout
        moved = repo.find_by_name(os.path.basename(p.rstrip("/"))) if PATH_EXT.search(p) else []
        hint = f" It may have moved to `{moved[0]}`." if len(moved) == 1 else ""
        fix = f"Update it to `{moved[0]}`." if len(moved) == 1 else "Point to the file's new location, or remove it."
        if is_link:
            report.add("error", "broken-link", f"link to `{p}` is broken.{hint}", rel, n, fix=fix)
        else:
            report.add("warning", "missing-path", f"`{p}` doesn't exist.{hint}", rel, n, fix=fix)


def check_imports(repo, text, rel, report):
    """Claude Code imports: `@path/to/file` outside code."""
    base = os.path.dirname(rel)
    for n, line in prose_lines(text):
        stripped = INLINE.sub("", line)
        for m in re.finditer(r"(?:^|(?<=\s))@([A-Za-z0-9_./-][^\s,;:)]*)", stripped):
            p = m.group(1).rstrip(".")
            if p.startswith("~") or ("/" not in p and "." not in p) or re.match(r"^[\w.-]+/[\w.-]+@", p):
                continue
            if p.count("/") == 1 and not PATH_EXT.search(p):
                continue  # @scope/package
            if not os.path.exists(repo.abs(os.path.join(base, p))):
                report.add("error", "missing-import", f"imports `@{p}`, which doesn't exist", rel, n,
                           fix="Fix the import path; Claude Code silently skips missing imports.")


def imported_text(repo, text, rel):
    base = os.path.dirname(rel)
    total = ""
    for _, line in prose_lines(text):
        for m in re.finditer(r"(?:^|(?<=\s))@([A-Za-z0-9_./-]+\.[A-Za-z]+)", INLINE.sub("", line)):
            t = read(repo.abs(os.path.join(base, m.group(1))))
            if t:
                total += t
    return total


# ------------------------------------------------------------------ file-level & cross-file

def check_mdc(text, rel, report):
    if not text.startswith("---"):
        report.add("warning", "mdc-frontmatter", "Cursor rule has no frontmatter, so Cursor can't tell when "
                   "to apply it", rel, 1, fix="Add a frontmatter block at the top with `description:` and `alwaysApply: true`.")
        return
    end = text.find("\n---", 3)
    fm = text[3:end] if end > 0 else ""
    keys = {m.group(1) for m in re.finditer(r"^([A-Za-z]+)\s*:", fm, re.M)}
    if not keys & {"description", "globs", "alwaysApply"}:
        report.add("warning", "mdc-frontmatter", "Cursor rule frontmatter has none of description / globs / "
                   "alwaysApply, so it is never applied automatically", rel, 1)


def check_generated(repo, rel, text, report):
    """A file written by `agentmd sync`: warn if it no longer matches its source."""
    m = re.search(MARK + r" from ([^\s]+?)\.\s", text)
    if not m:
        return
    target = repo.abs(rel)
    for name, (trel, _) in TARGETS.items():
        suffix = "/" + trel
        full = "/" + rel
        if not full.endswith(suffix):
            continue
        base = repo.abs(full[: -len(suffix)].lstrip("/") or ".")
        source = os.path.join(base, m.group(1))
        if not os.path.isfile(source):
            report.add("error", "generated-orphan", f"generated from {m.group(1)}, which no longer exists", rel, 0,
                       fix="Restore the source file, or delete this generated file.")
            return
        for path, _, status in plan(source, [name]):
            if os.path.abspath(path) == os.path.abspath(target) and status == "update":
                report.add("warning", "generated-stale", f"out of date with {m.group(1)}", rel, 0,
                           fix="Run `agentmd sync`.")
        return


def normalized_lines(text):
    return [l.strip() for l in text.split("\n") if l.strip() and not l.strip().startswith("<!--")]


def imports_or_links(text, other_name):
    return bool(re.search(r"(^|\s)@(\./)?" + re.escape(other_name) + r"\b", text))


def check_drift(repo, files, texts, report):
    by_dir = {}
    for rel, kind in files:
        d = os.path.dirname(rel)
        if rel.endswith(".github/copilot-instructions.md"):
            d = os.path.dirname(os.path.dirname(rel))
        if rel.endswith(".mdc"):
            continue
        by_dir.setdefault(d, []).append(rel)
    for d, rels in by_dir.items():
        for i in range(len(rels)):
            for j in range(i + 1, len(rels)):
                a, b = rels[i], rels[j]
                ta, tb = texts.get(a) or "", texts.get(b) or ""
                if os.path.islink(repo.abs(a)) or os.path.islink(repo.abs(b)):
                    continue
                na, nb = os.path.basename(a), os.path.basename(b)
                if imports_or_links(ta, nb) or imports_or_links(tb, na) or "Generated by agentmd" in ta + tb:
                    continue
                la, lb = normalized_lines(ta), normalized_lines(tb)
                if not la or not lb:
                    continue
                ratio = difflib.SequenceMatcher(None, la, lb, autojunk=False).ratio()
                if la == lb:
                    report.add("info", "duplicate", f"{a} and {b} are identical copies; they will drift apart "
                               "the next time only one is edited", a, 0,
                               fix=f"Keep one and make the other import it (e.g. a CLAUDE.md containing `@{nb}`), "
                                   "or run `agentmd sync`.")
                elif ratio >= 0.5:
                    only_a = len(set(la) - set(lb))
                    only_b = len(set(lb) - set(la))
                    report.add("warning", "drift", f"{a} and {b} are {int(ratio * 100)}% the same but have drifted: "
                               f"{only_a} line(s) only in {na}, {only_b} only in {nb}", a, 0,
                               fix="Merge them into one file and import it from the other, or run `agentmd sync`.")


def run(root):
    repo = Repo(root)
    report = Report(repo.root)
    report.files = find_instruction_files(repo.root)
    texts = {}
    real_seen = {}
    for rel, kind in report.files:
        text = read(repo.abs(rel))
        texts[rel] = text
        if text is None:
            continue
        if MARK in text:
            check_generated(repo, rel, text, report)
            continue  # its source file is checked instead
        if kind == "claude":
            size = len(text) + len(imported_text(repo, text, rel))
            if size > CLAUDE_SIZE_WARN:
                report.add("warning", "too-big", f"{size:,} characters including imports; Claude Code warns above "
                           f"{CLAUDE_SIZE_WARN:,} and it all loads into every session", rel, 0,
                           fix="Move rarely-needed detail into separate docs and link to them.")
        real = os.path.realpath(repo.abs(rel))
        if real in real_seen:
            continue  # a symlink to a file we already checked (e.g. CLAUDE.md -> AGENTS.md)
        real_seen[real] = rel
        if not text.strip():
            report.add("warning", "empty", "instruction file is empty", rel, 0)
            continue
        seen_pm = set()
        base = os.path.dirname(rel)
        if rel.endswith(".github/copilot-instructions.md") or "/.github/instructions/" in "/" + rel:
            base = ""
        if rel.endswith(".mdc"):
            base = ""
            check_mdc(text, rel, report)
        block_cwd = {}
        for n, cmd, where in commands_in(text):
            cwd = block_cwd.get("b", base) if where == "block" else base
            new = check_command(repo, cmd, cwd, report, rel, n, seen_pm)
            if where == "block":
                block_cwd["b"] = new
        check_paths(repo, text, rel, report, base)
        if kind == "claude":
            check_imports(repo, text, rel, report)
        for n, line in enumerate(text.split("\n"), 1):
            for label, pat in SECRET_PATTERNS:
                if pat.search(line):
                    report.add("error", "secret", f"possible {label}", rel, n,
                               fix="Remove it and rotate the key; instruction files get shared widely.")
                    break
    check_drift(repo, report.files, texts, report)
    # de-duplicate identical findings on the same line
    uniq, seen = [], set()
    for i in report.issues:
        key = (i.rule, i.file, i.line, i.message)
        if key not in seen:
            seen.add(key)
            uniq.append(i)
    report.issues = sorted(uniq, key=lambda i: (i.file, SEVERITY_ORDER.index(i.severity), i.line))
    return report
