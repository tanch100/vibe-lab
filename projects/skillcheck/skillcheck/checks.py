"""Checks for one skill and for a collection of skills."""
import os
import py_compile
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field

from .frontmatter import parse, split

SPEC_FIELDS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
# Fields that popular clients (Claude Code and others) read, beyond the open spec.
CLIENT_FIELDS = {"when_to_use", "argument-hint", "disable-model-invocation", "user-invocable",
                 "model", "version", "context", "agent", "hooks", "paths", "effort"}
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
TRIGGER_RE = re.compile(
    r"\b(use (this|it|when|for|whenever|if|on|to|before|after|during|with|in)|used (when|for)|when (the user|you|a user|asked|working|"
    r"handling|dealing|building|creating|writing|someone|users?|they|it|there)|whenever|trigger(s|ed)?( on| when)?|"
    r"invoke|if the user|for (any|tasks|requests|questions)|should be used|activate|asks? (for|to|about))\b",
    re.I)
SECRET_PATTERNS = [
    ("AWS key", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("Anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("OpenAI key", re.compile(r"\bsk-(proj-)?[A-Za-z0-9_\-]{32,}")),
    ("GitHub token", re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})")),
    ("Stripe live key", re.compile(r"\b(sk|rk)_live_[A-Za-z0-9]{16,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[0-9]{6,}-[A-Za-z0-9\-]{6,}")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
]
TEXT_EXT = {".md", ".txt", ".py", ".sh", ".js", ".ts", ".mjs", ".json", ".yaml", ".yml", ".toml",
            ".html", ".css", ".rb", ".go", ".ps1", ".env", ".ini", ".cfg", ".xml", ".csv"}
SCRIPT_CHECKERS = {".py": "python", ".sh": "bash", ".bash": "bash", ".js": "node", ".mjs": "node", ".cjs": "node"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"}
MAX_LINES = 500
MAX_BODY_TOKENS = 5000

SEVERITY_ORDER = ["error", "warning", "info"]


def tokens(text):
    return (len(text) + 3) // 4


@dataclass
class Issue:
    severity: str
    rule: str
    message: str
    file: str
    line: int = 0
    fix: str = ""


@dataclass
class Skill:
    dir: str
    path: str                      # SKILL.md path
    rel: str                       # display path of the skill dir
    root: str = ""                 # folder that was scanned
    name: str = ""
    description: str = ""
    when_to_use: str = ""
    body: str = ""
    body_line: int = 1
    meta_tokens: int = 0
    body_tokens: int = 0
    issues: list = field(default_factory=list)

    def add(self, severity, rule, message, file=None, line=0, fix=""):
        self.issues.append(Issue(severity, rule, message, file or self.relpath("SKILL.md"), line, fix))

    def relpath(self, *parts):
        return "/".join([self.rel.rstrip("/")] + list(parts)) if self.rel not in ("", ".") else "/".join(parts)


def find_skills(root):
    """SKILL.md files under root (or root itself if it's a SKILL.md / skill folder)."""
    root = os.path.abspath(root)
    if os.path.isfile(root):
        return [root] if os.path.basename(root).lower() == "skill.md" else []
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fn in filenames:
            if fn == "SKILL.md" or fn.lower() == "skill.md":
                found.append(os.path.join(dirpath, fn))
    return sorted(found)


def check_skill(path, base):
    sdir = os.path.dirname(os.path.abspath(path))
    rel = os.path.relpath(sdir, base).replace(os.sep, "/")
    sk = Skill(dir=sdir, path=path, rel=rel, root=base)
    if os.path.basename(path) != "SKILL.md":
        sk.add("error", "file-name", f"file is called {os.path.basename(path)}; agents look for exactly 'SKILL.md'",
               fix="Rename the file to SKILL.md (uppercase).")
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except UnicodeDecodeError:
        sk.add("error", "encoding", "SKILL.md is not valid UTF-8", fix="Save the file as UTF-8.")
        return sk
    text = text.replace("\r\n", "\n")
    fm, body, body_line = split(text)
    sk.body, sk.body_line = body, body_line
    if fm is None:
        sk.add("error", "no-frontmatter", "SKILL.md must start with '---' YAML frontmatter", line=1,
               fix="Add a frontmatter block with name and description at the very top.")
        check_body(sk)
        return sk
    if body_line > len(text.split("\n")) and not text.rstrip().endswith("---"):
        sk.add("error", "frontmatter-unclosed", "frontmatter is never closed with '---'", line=1,
               fix="Add a line containing only --- after the last frontmatter field.")
    fields, problems = parse(fm)
    for line, msg in problems:
        if "starts a YAML comment" in msg:  # valid YAML, but the text after '#' is silently dropped
            sk.add("warning", "yaml-comment", msg, line=line,
                   fix="Quote the value if the '#' is meant to be part of it.")
        else:
            sk.add("error", "yaml", msg, line=line,
                   fix="Strict YAML parsers will refuse this skill; fix the frontmatter syntax.")

    check_name(sk, fields)
    check_description(sk, fields)
    check_other_fields(sk, fields)
    check_body(sk)
    check_files(sk)
    return sk


def scalar(fields, key):
    f = fields.get(key)
    if f is None:
        return None, 0
    return (f.value if f.value is not None else None), f.line


def check_name(sk, fields):
    if "name" not in fields:
        sk.add("error", "name-missing", "required field 'name' is missing", line=1,
               fix=f"Add `name: {suggest_name(os.path.basename(sk.dir))}` to the frontmatter.")
        return
    name, line = scalar(fields, "name")
    if not isinstance(name, str) or not name:
        sk.add("error", "name-empty", "'name' must be a non-empty string", line=line)
        return
    sk.name = name
    if len(name) > 64:
        sk.add("error", "name-length", f"'name' is {len(name)} characters (max 64)", line=line)
    if not NAME_RE.match(name):
        sk.add("error", "name-format",
               f"'name' must be lowercase letters, numbers and single hyphens, got '{name}'", line=line,
               fix=f"Use `name: {suggest_name(name)}` and rename the folder to match.")
    folder = os.path.basename(sk.dir)
    if folder and name != folder and os.path.basename(sk.path) == "SKILL.md":
        sk.add("error", "name-folder", f"'name' ({name}) must match the folder name ({folder})", line=line,
               fix=f"Rename the folder to '{name}' or set `name: {folder}`.")
    low = name.lower()
    if "anthropic" in low or "claude" in low:
        sk.add("warning", "name-reserved", "names containing 'anthropic' or 'claude' are rejected by the "
               "Claude API skill upload", line=line, fix="Pick a name without those words.")
    if "<" in name or ">" in name:
        sk.add("error", "name-xml", "'name' must not contain XML tags", line=line)


def suggest_name(s):
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return re.sub(r"-{2,}", "-", s)[:64] or "my-skill"


def check_description(sk, fields):
    if "description" not in fields:
        sk.add("error", "description-missing", "required field 'description' is missing", line=1,
               fix="Add a description that says what the skill does and when to use it.")
        return
    desc, line = scalar(fields, "description")
    if not isinstance(desc, str) or not desc.strip():
        sk.add("error", "description-empty", "'description' must be non-empty text", line=line)
        return
    desc = desc.strip()
    sk.description = desc
    wtu, _ = scalar(fields, "when_to_use")
    sk.when_to_use = wtu if isinstance(wtu, str) else ""
    sk.meta_tokens = tokens(sk.name + desc + sk.when_to_use)
    if len(desc) > 1024:
        sk.add("error", "description-length", f"'description' is {len(desc)} characters (max 1024)", line=line,
               fix="Shorten it: keep what it does + when to use it, move details into the body.")
    if "<" in desc and re.search(r"</?[A-Za-z][\w-]*[^>]*>", desc):
        sk.add("warning", "description-xml", "'description' contains XML/HTML tags, which the Claude API "
               "rejects", line=line, fix="Remove the tags or describe them in words.")
    if len(desc) < 50:
        sk.add("warning", "description-short", f"'description' is only {len(desc)} characters; agents pick "
               "skills from this text alone", line=line,
               fix="Say what it does, when to use it, and the words a user would type.")
    if not TRIGGER_RE.search(desc) and not sk.when_to_use:
        sk.add("warning", "description-no-when", "'description' never says WHEN to use the skill, so agents "
               "may not activate it", line=line,
               fix="Add a sentence like 'Use when the user asks to …, mentions …, or works with …'.")
    if re.match(r"^(i|i'm|i am|i can|i will|we|you can|you)\b", desc, re.I):
        sk.add("info", "description-person", "write the description in the third person "
               "('Extracts…', 'Builds…'); it is injected into the agent's system prompt", line=line)


def check_other_fields(sk, fields):
    comp, line = scalar(fields, "compatibility")
    if "compatibility" in fields and isinstance(comp, str) and not (1 <= len(comp) <= 500):
        sk.add("error", "compatibility-length", f"'compatibility' must be 1-500 characters (got {len(comp)})",
               line=line)
    meta = fields.get("metadata")
    if meta is not None and meta.kind not in ("nested", "flow", "empty"):
        sk.add("warning", "metadata-type", "'metadata' should be a key-value map", line=meta.line)
    tools = fields.get("allowed-tools")
    if tools is not None and tools.kind in ("nested", "flow"):
        sk.add("info", "allowed-tools-list", "the spec defines 'allowed-tools' as a space-separated string; "
               "some clients don't accept a list", line=tools.line)
    for key, f in fields.items():
        if key not in SPEC_FIELDS and key not in CLIENT_FIELDS:
            sk.add("info", "unknown-field", f"'{key}' is not part of the Agent Skills spec; most agents ignore it",
                   line=f.line, fix="Move custom data under 'metadata:'.")


LINK_RE = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
CODE_PATH_RE = re.compile(r"`((?:\./)?(?:scripts|references|reference|assets|templates|examples|docs|lib|resources|bin)"
                          r"/[A-Za-z0-9_./-]+)`")
BARE_PATH_RE = re.compile(r"(?<![\w/.`-])((?:scripts|references|assets)/[A-Za-z0-9_][A-Za-z0-9_./-]*\.[A-Za-z0-9]+)")


def referenced_paths(text):
    """(path, line) pairs for local files a markdown text points at."""
    refs, in_fence = [], False
    for n, line in enumerate(text.split("\n"), 1):
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
        if in_fence or line.lstrip().startswith(">"):
            continue  # code samples and quoted templates show example paths, not real files
        for m in LINK_RE.finditer(line):
            refs.append((m.group(1), n))
        for m in CODE_PATH_RE.finditer(line):
            refs.append((m.group(1), n))
        for m in BARE_PATH_RE.finditer(line):
            refs.append((m.group(1), n))
    out, seen = [], set()
    for raw, n in refs:
        p = raw.split("#")[0].split("?")[0].rstrip(".,;:)")
        if (not p or re.match(r"^[a-z][a-z0-9+.-]*:", p, re.I) or p.startswith(("/", "~", "$"))
                or any(c in p for c in "<>{}*[]|") or "..." in p
                or ("/" not in p and "." not in p)):  # placeholders like (URL)
            continue
        if (p, n) not in seen:
            seen.add((p, n))
            out.append((p, n))
    return out


def check_body(sk):
    body = sk.body
    lines = body.split("\n")
    nonblank = body.strip()
    if not nonblank:
        sk.add("warning", "body-empty", "SKILL.md has no instructions after the frontmatter",
               fix="Add step-by-step instructions, examples and edge cases.")
        return
    sk.body_tokens = tokens(body)
    if len(lines) > MAX_LINES:
        sk.add("warning", "body-long", f"SKILL.md body is {len(lines)} lines (recommended under {MAX_LINES})",
               fix="Move detailed material into references/*.md and link to it.")
    if sk.body_tokens > MAX_BODY_TOKENS:
        sk.add("warning", "body-tokens", f"SKILL.md body is ~{sk.body_tokens:,} tokens (recommended under "
               f"{MAX_BODY_TOKENS:,}); all of it loads when the skill activates",
               fix="Split rarely-needed parts into reference files the agent opens on demand.")


def check_files(sk):
    # 1. references from SKILL.md
    for ref, n in referenced_paths(sk.body):
        line = sk.body_line + n - 1
        if "\\" in ref:
            sk.add("warning", "windows-path", f"path uses backslashes: {ref}", line=line,
                   fix="Use forward slashes; they work everywhere.")
            continue
        target = os.path.normpath(os.path.join(sk.dir, ref))
        if not os.path.exists(target):
            inside = find_suffix(sk.dir, ref)
            if inside:
                sk.add("info", "ref-moved", f"SKILL.md mentions '{ref}'; the skill has it at '{inside}'",
                       line=line, fix=f"If the agent should open it, write '{inside}'.")
                continue
            elsewhere = find_suffix(sk.root, ref, skip=sk.dir)
            hint = (f" It exists at '{elsewhere}' in another folder, which won't ship with this skill."
                    if elsewhere else "")
            sk.add("error", "broken-ref", f"SKILL.md points to '{ref}', which doesn't exist in this skill.{hint}",
                   line=line, fix="Copy the file into this skill or fix the path." if elsewhere
                   else "Fix the path or add the missing file.")
        elif target.endswith(".md") and os.path.isfile(target):
            check_nested_refs(sk, target)
        if not os.path.abspath(target).startswith(os.path.abspath(sk.dir) + os.sep) and os.path.exists(target):
            sk.add("warning", "outside-ref", f"'{ref}' is outside the skill folder and won't ship with it",
                   line=line, fix="Copy the file into the skill folder.")
    # 2. every file in the skill
    for dirpath, dirnames, filenames in os.walk(sk.dir):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        if dirpath != sk.dir and os.path.isfile(os.path.join(dirpath, "SKILL.md")):
            dirnames[:] = []  # a nested skill is checked on its own
            continue
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            rel = sk.relpath(os.path.relpath(full, sk.dir).replace(os.sep, "/"))
            ext = os.path.splitext(fn)[1].lower()
            if fn.startswith(".env") and not fn.endswith((".example", ".sample", ".template")):
                sk.add("error", "env-file", f"{rel} is an env file; it would ship with the skill", rel,
                       fix="Remove it and document the variables in the SKILL.md instead.")
            if ext in TEXT_EXT or fn == "SKILL.md":
                scan_secrets(sk, full, rel)
            if ext in SCRIPT_CHECKERS:
                check_script(sk, full, rel, ext)


def find_suffix(root, ref, skip=None):
    """A file under root whose path ends with ref (e.g. assets/lib/x.js for lib/x.js)."""
    if not root:
        return None
    want = "/" + ref.lstrip("./").replace("\\", "/")
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        if skip and os.path.abspath(dirpath).startswith(os.path.abspath(skip)):
            continue
        for fn in filenames:
            rel = "/" + os.path.relpath(os.path.join(dirpath, fn), root).replace(os.sep, "/")
            if rel.endswith(want):
                return rel.lstrip("/")
    return None


def check_nested_refs(sk, md_path):
    try:
        with open(md_path, encoding="utf-8", errors="ignore") as fh:
            text = fh.read()
    except OSError:
        return
    base = os.path.dirname(md_path)
    for ref, n in referenced_paths(text):
        target = os.path.normpath(os.path.join(base, ref))
        if target.endswith(".md") and os.path.isfile(target) and os.path.abspath(target) != os.path.abspath(sk.path):
            rel = sk.relpath(os.path.relpath(md_path, sk.dir).replace(os.sep, "/"))
            sk.add("info", "deep-ref", f"{rel} links on to {ref}; agents may only skim files more than one "
                   "level away from SKILL.md", rel, n, fix="Link important files directly from SKILL.md.")
            return


def scan_secrets(sk, path, rel):
    try:
        if os.path.getsize(path) > 1_000_000:
            return
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for n, line in enumerate(fh, 1):
                for label, pat in SECRET_PATTERNS:
                    if pat.search(line):
                        sk.add("error", "secret", f"possible {label} in {rel}", rel, n,
                               fix="Remove it, rotate the key, and read it from an environment variable.")
                        break
    except OSError:
        pass


def check_script(sk, path, rel, ext):
    tool = SCRIPT_CHECKERS[ext]
    err = None
    if tool == "python":
        try:
            with tempfile.TemporaryDirectory() as tmp:
                py_compile.compile(path, cfile=os.path.join(tmp, "x.pyc"), doraise=True)
        except py_compile.PyCompileError as e:
            err = str(e.exc_value).strip().split("\n")[-1] if e.exc_value else str(e)
        except (ValueError, OSError) as e:
            err = str(e)
    else:
        exe = shutil.which(tool)
        if not exe:
            return
        cmd = [exe, "-n", path] if tool == "bash" else [exe, "--check", path]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
            if r.returncode != 0:
                lines = [l for l in (r.stderr or r.stdout).strip().split("\n") if l.strip()]
                err = lines[0] if tool == "bash" else next((l for l in lines if "Error" in l), lines[0] if lines else "")
        except (OSError, subprocess.SubprocessError):
            return
    if err:
        sk.add("error", "script-syntax", f"{rel} has a syntax error: {err[:160]}", rel,
               fix="Fix the script; the agent will fail when it runs it.")


# ---------------------------------------------------------------- collection checks

STOP = set("""a an and are as at be by can for from has have how i if in into is it its of on or
that the their them then this to use used uses using when whenever with you your any all also
skill skills user users ask asks asked e g eg etc via do does doing make makes need needs want
wants more most such other than these those what which who will would should only just not no
like about over out up down new one two way ways work works working help helps file files
""".split())


def keywords(text):
    words = re.findall(r"[a-z0-9][a-z0-9+#.-]*", text.lower())
    out = set()
    for w in words:
        w = w.strip(".-")
        if len(w) < 3 or w in STOP:
            continue
        for suf in ("ing", "ies", "ed", "s"):
            if w.endswith(suf) and len(w) - len(suf) >= 4:
                w = w[: -len(suf)] + ("y" if suf == "ies" else "")
                break
        out.add(w)
    return out


def check_collection(skills, threshold=0.45):
    issues = []
    by_name = {}
    for sk in skills:
        if sk.name:
            by_name.setdefault(sk.name, []).append(sk)
    for name, group in by_name.items():
        if len(group) > 1:
            where = ", ".join(s.rel for s in group)
            for s in group:
                s.add("error", "duplicate-name", f"name '{name}' is used by {len(group)} skills ({where})",
                      line=1, fix="Give every skill a unique name.")
    sets = [(sk, keywords(sk.description + " " + sk.when_to_use)) for sk in skills if sk.description]
    for i in range(len(sets)):
        for j in range(i + 1, len(sets)):
            (a, ka), (b, kb) = sets[i], sets[j]
            if not ka or not kb or a.name == b.name:
                continue
            overlap = len(ka & kb) / min(len(ka), len(kb))
            if overlap >= threshold and len(ka & kb) >= 5:
                shared = ", ".join(sorted(ka & kb)[:8])
                msg = (f"description overlaps {int(overlap * 100)}% with '{b.name}' ({b.rel}); an agent may pick "
                       f"the wrong one. Shared words: {shared}")
                a.add("warning", "overlap", msg, line=1,
                      fix=f"Make clear when to use '{a.name}' instead of '{b.name}' (and vice versa).")
    return issues


def score(skill):
    weights = {"error": 20, "warning": 6, "info": 1}
    return max(0, 100 - sum(weights[i.severity] for i in skill.issues))
