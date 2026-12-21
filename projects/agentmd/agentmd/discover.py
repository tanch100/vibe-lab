"""Find agent instruction files and facts about the repo they describe."""
import json
import os
import re
import subprocess

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", "target",
             ".next", ".turbo", ".cache", "vendor", ".tox", "coverage"}

# file name (or path suffix) -> agent that reads it
KINDS = [
    ("AGENTS.md", "agents"),
    ("CLAUDE.md", "claude"),
    ("CLAUDE.local.md", "claude"),
    ("GEMINI.md", "gemini"),
    (".cursorrules", "cursor"),
    (".windsurfrules", "windsurf"),
    (".clinerules", "cline"),
    (".github/copilot-instructions.md", "copilot"),
]


def kind_of(rel):
    name = os.path.basename(rel)
    for suffix, kind in KINDS:
        if rel == suffix or rel.endswith("/" + suffix) or ("/" not in suffix and name == suffix):
            return kind
    if rel.endswith(".mdc") and "/.cursor/rules/" in "/" + rel:
        return "cursor"
    if rel.endswith(".instructions.md") and ".github/instructions/" in rel:
        return "copilot"
    return None


def find_instruction_files(root):
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if "/.agents/skills/" in "/" + rel or "/skills/" in "/" + rel and fn == "SKILL.md":
                continue
            k = kind_of(rel)
            if k:
                found.append((rel, k))
    return found


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read().replace("\r\n", "\n")
    except OSError:
        return None


class Repo:
    """Lazily loaded facts: package.json scripts, workspaces, Makefile targets, lockfiles, git-ignore."""

    def __init__(self, root):
        self.root = os.path.abspath(root)
        self._pkgs = {}
        self._make = {}
        self._just = {}
        self._workspace_pkgs = None
        self._ignored = {}
        self.is_git = os.path.isdir(os.path.join(self.root, ".git"))

    def abs(self, rel):
        return os.path.normpath(os.path.join(self.root, rel))

    # ---- package.json -------------------------------------------------
    def package(self, rel_dir):
        rel_dir = rel_dir.strip("/") if rel_dir not in (".", "") else ""
        if rel_dir not in self._pkgs:
            data = None
            text = read(os.path.join(self.root, rel_dir, "package.json"))
            if text:
                try:
                    data = json.loads(text)
                except ValueError:
                    data = None
            self._pkgs[rel_dir] = data if isinstance(data, dict) else None
        return self._pkgs[rel_dir]

    def nearest_package_dir(self, rel_dir):
        d = rel_dir.strip("/")
        while True:
            if self.package(d) is not None:
                return d
            if not d:
                return None
            d = os.path.dirname(d)

    def workspace_packages(self):
        """name -> rel dir for every package.json in the repo (skipping node_modules)."""
        if self._workspace_pkgs is None:
            self._workspace_pkgs = {}
            for dirpath, dirnames, filenames in os.walk(self.root):
                dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
                if "package.json" in filenames:
                    rel = os.path.relpath(dirpath, self.root).replace(os.sep, "/")
                    rel = "" if rel == "." else rel
                    pkg = self.package(rel)
                    if pkg and isinstance(pkg.get("name"), str):
                        self._workspace_pkgs[pkg["name"]] = rel
        return self._workspace_pkgs

    def package_manager(self, rel_dir=""):
        """The JS package manager this part of the repo uses, from lockfiles / packageManager."""
        d = rel_dir.strip("/")
        while True:
            pkg = self.package(d)
            if pkg and isinstance(pkg.get("packageManager"), str):
                return pkg["packageManager"].split("@")[0]
            base = os.path.join(self.root, d)
            for lock, pm in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lockb", "bun"),
                             ("bun.lock", "bun"), ("package-lock.json", "npm")):
                if os.path.exists(os.path.join(base, lock)):
                    return pm
            if os.path.exists(os.path.join(base, "pnpm-workspace.yaml")):
                return "pnpm"
            if not d:
                return None
            d = os.path.dirname(d)

    # ---- make / just ----------------------------------------------------
    def make_targets(self, rel_dir):
        d = rel_dir.strip("/")
        if d not in self._make:
            targets, dynamic = set(), False
            for name in ("Makefile", "makefile", "GNUmakefile"):
                text = read(os.path.join(self.root, d, name))
                if text is None:
                    continue
                for line in text.split("\n"):
                    if re.match(r"^\s*-?include\s", line) or "$(" in line.split(":")[0] and re.match(r"^[^\s#].*:", line):
                        dynamic = True
                    m = re.match(r"^([A-Za-z0-9_.%/-][A-Za-z0-9_.%/ -]*?)\s*:(?!=)", line)
                    if m:
                        targets.update(t for t in m.group(1).split() if t)
                break
            else:
                targets = None
            self._make[d] = (targets, dynamic)
        return self._make[d]

    def just_recipes(self, rel_dir):
        d = rel_dir.strip("/")
        if d not in self._just:
            recipes = None
            for name in ("justfile", "Justfile", ".justfile"):
                text = read(os.path.join(self.root, d, name))
                if text is None:
                    continue
                recipes = set()
                for line in text.split("\n"):
                    m = re.match(r"^@?([A-Za-z0-9_-]+)(\s+[^:=]*)?:(?!=)", line)
                    if m:
                        recipes.add(m.group(1))
                    m = re.match(r"^alias\s+([A-Za-z0-9_-]+)\s*:=", line)
                    if m:
                        recipes.add(m.group(1))
                break
            self._just[d] = recipes
        return self._just[d]

    def find_by_name(self, name):
        """Repo-relative paths of files called `name` (index built once)."""
        if not hasattr(self, "_names"):
            self._names = {}
            for dirpath, dirnames, filenames in os.walk(self.root):
                dirnames[:] = [x for x in dirnames if x not in SKIP_DIRS]
                for fn in filenames:
                    rel = os.path.relpath(os.path.join(dirpath, fn), self.root).replace(os.sep, "/")
                    self._names.setdefault(fn, []).append(rel)
        return self._names.get(name, [])

    # ---- git ignore -------------------------------------------------------
    def ignored(self, rels):
        """Subset of rels that git ignores (e.g. build output that doesn't exist in a clean checkout)."""
        todo = [r for r in rels if r not in self._ignored]
        if todo:
            res = set()
            if self.is_git:
                try:
                    p = subprocess.run(["git", "-C", self.root, "check-ignore", "--no-index", "--stdin"],
                                       input="\n".join(todo), capture_output=True, text=True, timeout=30)
                    res = {l.strip() for l in p.stdout.split("\n") if l.strip()}
                except (OSError, subprocess.SubprocessError):
                    res = set()
            else:
                res = {r for r in todo if self._simple_ignore(r)}
            for r in todo:
                self._ignored[r] = r in res
        return {r for r in rels if self._ignored.get(r)}

    def _simple_ignore(self, rel):
        text = read(os.path.join(self.root, ".gitignore")) or ""
        parts = rel.split("/")
        for pat in text.split("\n"):
            pat = pat.strip().strip("/")
            if not pat or pat.startswith(("#", "!")):
                continue
            if pat in parts or rel.startswith(pat + "/") or rel == pat:
                return True
        return False
