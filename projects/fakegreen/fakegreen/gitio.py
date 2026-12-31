"""Read changes from git: which files changed between two points, their old and new text, and changed lines."""
import os
import re
import subprocess
from dataclasses import dataclass, field


class GitError(Exception):
    pass


def git(root, *args, check=True):
    r = subprocess.run(["git", "-c", "core.quotePath=false", "-C", root] + list(args),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and r.returncode:
        lines = r.stderr.decode("utf-8", "replace").strip().splitlines()
        raise GitError(lines[0] if lines else "git failed")
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None


@dataclass
class Change:
    status: str            # A added, M modified, D deleted, R renamed
    path: str              # new path (old path for deletions)
    old_path: str = None
    added: list = field(default_factory=list)     # [(new line number, text)]
    removed: list = field(default_factory=list)   # [(old line number, text)]
    hunks: list = field(default_factory=list)     # [([removed texts], [(lineno, added text)])]


class Repo:
    def __init__(self, path=".", base="HEAD", head=None):
        top = git(path, "rev-parse", "--show-toplevel")
        self.root = top.strip()
        self.base = base
        self.head = head  # None = the working tree, including new files git doesn't track yet
        for ref in [base] + ([head] if head else []):
            if git(self.root, "rev-parse", "--verify", "--quiet", ref + "^{commit}", check=False) is None:
                raise GitError(f"unknown commit or branch: {ref}")

    def _range(self):
        return [self.base] + ([self.head] if self.head else [])

    def changes(self):
        out = git(self.root, "diff", "--name-status", "-M", "-z", "--no-ext-diff", *self._range())
        parts = out.split("\0")
        changes, i = [], 0
        while i < len(parts) and parts[i]:
            status = parts[i][0]
            if status in "RC":
                changes.append(Change("R" if status == "R" else "A", parts[i + 2], parts[i + 1]))
                i += 3
            else:
                changes.append(Change(status if status in "ADM" else "M", parts[i + 1],
                                      parts[i + 1] if status != "A" else None))
                i += 2
        if self.head is None:
            for p in git(self.root, "ls-files", "--others", "--exclude-standard", "-z").split("\0"):
                if p:
                    changes.append(Change("A", p))
        return changes

    def old_text(self, change):
        if not change.old_path:
            return ""
        return git(self.root, "show", f"{self.base}:{change.old_path}", check=False) or ""

    def new_text(self, change):
        if change.status == "D":
            return ""
        if self.head:
            return git(self.root, "show", f"{self.head}:{change.path}", check=False) or ""
        try:
            with open(os.path.join(self.root, change.path), "rb") as f:
                data = f.read()
        except OSError:
            return ""
        return "" if b"\0" in data[:4096] else data.decode("utf-8", "replace")

    def fill_lines(self, change, old, new):
        """Changed lines and hunks for one file."""
        if change.status == "A" and not change.old_path:
            lines = new.split("\n")
            change.added = list(enumerate(lines, 1))
            change.hunks = [([], change.added)]
            return
        if change.status == "D":
            change.removed = list(enumerate(old.split("\n"), 1))
            change.hunks = [([t for _, t in change.removed], [])]
            return
        paths = [change.old_path, change.path] if change.old_path != change.path else [change.path]
        diff = git(self.root, "diff", "-U0", "-M", "--no-color", "--no-ext-diff", *self._range(), "--", *paths,
                   check=False) or ""
        rem, add, o, n = [], [], 0, 0
        for line in diff.split("\n"):
            m = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
            if m:
                if rem or add:
                    change.hunks.append(([t for _, t in rem], add))
                rem, add = [], []
                o, n = int(m.group(1)), int(m.group(2))
            elif line.startswith("+") and not line.startswith("+++"):
                add.append((n, line[1:]))
                change.added.append((n, line[1:]))
                n += 1
            elif line.startswith("-") and not line.startswith("---"):
                rem.append((o, line[1:]))
                change.removed.append((o, line[1:]))
                o += 1
        if rem or add:
            change.hunks.append(([t for _, t in rem], add))
