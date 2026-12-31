"""Find the ways a change can make tests pass without the code being right."""
import json
import re
from collections import Counter
from dataclasses import dataclass, field

from .lang import WEAK, count, equality, is_test_file, lang_for, tolerance

LEVELS = ["danger", "review", "note"]
OK_MARK = re.compile(r"fakegreen:\s*ok", re.I)
TEST_CMD = re.compile(r"\b(npm|pnpm|yarn|bun)\s+(run\s+)?test|\bpytest\b|\bgo\s+test\b|\bcargo\s+(test|nextest)\b|"
                      r"\b(jest|vitest|mocha|ava|rspec|phpunit|tox|nox)\b|\bgradlew?\s+(\S+\s+)*test\b|\bmvn\b.*\b"
                      r"(test|verify)\b|\bmake\s+(test|check)\b|\bunittest\b|\bctest\b|\bdeno\s+test\b|"
                      r"\bnode\s+--test\b|\bplaywright\s+test\b")
CI_FILE = re.compile(r"(^|/)(\.github/workflows/[^/]+\.ya?ml|\.gitlab-ci\.yml|azure-pipelines\.ya?ml|"
                     r"\.circleci/config\.yml|bitbucket-pipelines\.yml|\.buildkite/[^/]+\.ya?ml|Jenkinsfile|"
                     r"\.travis\.yml)$")
CONFIG_FILE = re.compile(r"(^|/)(package\.json|(jest|vitest|vite|karma|playwright)\.config\.[cm]?[jt]s|"
                         r"pyproject\.toml|setup\.cfg|\.coveragerc|tox\.ini|pytest\.ini|noxfile\.py|codecov\.ya?ml|"
                         r"\.nycrc(\.json)?|\.c8rc(\.json)?|[^/]*\.gradle(\.kts)?|pom\.xml|Makefile|justfile|"
                         r"conftest\.py|\.mocharc\.\w+|deno\.jsonc?)$")
THRESHOLD = re.compile(r"(?P<key>cov-fail-under|fail_under|fail-under|branches|functions|lines|statements|"
                       r"threshold|minimum(?:Coverage)?|min_coverage|coveredratio|target)[\"']?\s*[:=]?\s*[\"']?"
                       r"(?P<num>\d+(?:\.\d+)?)%?", re.I)
EXCLUDE = re.compile(r"--deselect\b|--ignore(-glob)?[= ]|(-k|--keyword)\s*[=\s]['\"]?not\b|\bcollect_ignore(_glob)?\b|"
                     r"(-p|--plugin)\s+no:|testPathIgnorePatterns|modulePathIgnorePatterns|\btestIgnore\b|"
                     r"--testPathIgnorePatterns|--exclude\b|\bexclude\s*:\s*\[")
SCRIPT_CHEAT = re.compile(r"--passWithNoTests|--pass-with-no-tests|--passWithNoTest\b|\|\|\s*(true|exit\s+0|:)\b|"
                          r"(^|[;&]\s*)exit\s+0\b|--testNamePattern|(?<!\S)-t\s|--grep\b|--testPathIgnorePatterns|"
                          r"--bail=0|--no-fail-on-empty|--exitZero|--forceExit|^echo\b|(-k|--keyword)\s+['\"]?not\b|"
                          r"--deselect|--ignore[= ]|--lf\b|--last-failed\b|--maxfail=\d+.*--exitfirst")
# a script that hands the work to another script or npm script (which probably runs the tests)
DELEGATES = re.compile(r"\b(sh|bash|node|tsx|ts-node|python3?|deno\s+run|bun)\s+\S+\.(sh|[cm]?js|ts|py)\b|"
                       r"\b(npm|pnpm|yarn|bun)\s+(run\s+)?[\w:-]*test|\b(turbo|nx|lerna|wireit)\b|\bmake\s+\w+")
SUPPRESS = re.compile(r"#\s*type:\s*ignore|#\s*noqa\b|#\s*pragma:\s*no\s*cover|@ts-ignore|@ts-expect-error|"
                      r"@ts-nocheck|eslint-disable|istanbul\s+ignore|c8\s+ignore|v8\s+ignore|#\[allow\(|//\s*nolint|"
                      r"@SuppressWarnings|#\s*rubocop:disable|#\s*pylint:\s*disable|biome-ignore|#\s*pyright:\s*ignore")
SWALLOW = re.compile(r"except[^:\n]*:\s*(pass|\.\.\.)\s*$|catch\s*(\([^)]*\))?\s*\{\s*\}|\.catch\(\s*\(\)\s*=>\s*"
                     r"(\{\s*\}|undefined|null)\s*\)|rescue\s*(=>\s*\w+)?\s*;?\s*(nil)?\s*$")
SNAPSHOT = re.compile(r"(^|/)__snapshots__/|\.snap$|\.ambr$|(^|/)snapshots/[^/]+\.snap\.new$")


@dataclass
class Finding:
    level: str
    file: str
    line: int
    title: str
    detail: list = field(default_factory=list)
    fix: str = ""


@dataclass
class Score:
    file: str
    status: str
    old: object
    new: object


def _short(s, n=110):
    s = s.strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def analyze(repo):
    findings, scores = [], []
    changes = repo.changes()
    texts = {}
    for c in changes:
        texts[id(c)] = (repo.old_text(c), repo.new_text(c))

    # ---------------------------------------------------------------- test files: before/after counts
    tests = []
    for c in changes:
        old, new = texts[id(c)]
        lang = is_test_file(c.path, new or old) or (c.old_path and is_test_file(c.old_path, old))
        if not lang:
            continue
        o, n = count(old, lang), count(new, lang)
        repo.fill_lines(c, old, new)
        tests.append((c, lang, o, n))
        scores.append(Score(c.path, c.status, o, n))
    all_old = Counter(name for _, _, o, _ in tests for name in o.names)
    all_new = Counter(name for _, _, _, n in tests for name in n.names)
    gone = all_old - all_new  # names that exist nowhere any more (not just moved to another file)

    for c, lang, o, n in tests:
        ok_lines = {ln for ln, t in c.added if OK_MARK.search(t)}

        def add(level, line, title, detail=(), fix=""):
            if line in ok_lines:
                return
            findings.append(Finding(level, c.path, line, title, list(detail), fix))

        lost = []
        for name in (Counter(o.names) - Counter(n.names)).elements():
            if gone[name] > 0:
                gone[name] -= 1
                lost.append(name)
        if c.status == "D":
            if lost:
                add("danger", 1, f"test file deleted ({len(lost)} test{'s' * (len(lost) != 1)} gone)",
                    [", ".join(lost[:8]) + (f" and {len(lost) - 8} more" if len(lost) > 8 else "")],
                    "If the tests were wrong, say why in the commit; otherwise bring them back.")
            elif o.tests:
                add("note", 1, f"test file deleted, but its {o.tests} test(s) exist elsewhere now")
            continue
        if lost and n.tests < o.tests:
            drop = o.tests - n.tests
            names = ", ".join(lost[:6]) + (f" and {len(lost) - 6} more" if len(lost) > 6 else "")
            add("danger", 1, f"{drop} test{'s' * (drop != 1)} removed ({o.tests} → {n.tests})",
                [("gone: " if len(lost) == drop else "names no longer found: ") + names],
                "Removing a failing test hides the bug. Fix the code, or explain why the test was wrong.")
        elif o.assertions and n.assertions < o.assertions and c.status != "A":
            dropped = o.assertions - n.assertions
            if dropped >= 10 or (dropped >= 2 and dropped / o.assertions >= 0.1):
                add("review", 1, f"{dropped} fewer assertion{'s' * (dropped != 1)} ({o.assertions} → "
                    f"{n.assertions}) with the same tests", [], "Check that the tests still check what they used to.")

        removed_all = {t.strip() for _, t in c.removed}
        new_lines = texts[id(c)][1].split("\n")
        for ln, t in c.added:
            s = t.strip()
            if not s or s in removed_all:
                continue
            if lang.focus and lang.focus.search(s):
                add("danger", ln, "`.only` / focus: every other test in this file stops running", [_short(s)],
                    "Remove the focus marker before committing.")
            elif lang.skip.search(s):
                conditional = re.search(r"skipif|skipIf|skipUnless|runIf|platform|sys\.|os\.|process\.env|"
                                        r"importorskip|GOOS|cfg\(|\bif\b", s) or _inside_if(new_lines, ln) or \
                    _skip_with_condition(s, new_lines, ln)
                if c.status == "A" or conditional:
                    add("note", ln, "skipped test (conditional or in a new file)", [_short(s)])
                else:
                    add("danger", ln, "test switched off (skip / xfail / ignore)", [_short(s)],
                        "A skipped test always \"passes\". Fix the code, or explain why it must be skipped.")
            if SWALLOW.search(s):
                add("review", ln, "errors are now caught and ignored in a test", [_short(s)],
                    "A test that swallows errors can't fail.")
            commented = s[len(lang.comment):].strip() if s.startswith(lang.comment) else None
            if commented and lang.assertion.search(commented) and any(commented == r.strip() for r in removed_all):
                add("danger", ln, "assertion commented out", [_short(s)], "Bring the check back, or delete it "
                    "on purpose with a reason.")

        expected_changes = []
        for removed, added in c.hunks:
            add_texts = [(ln, t) for ln, t in added if t.strip()]
            r_asserts = [t for t in removed if lang.assertion.search(t) and not WEAK.search(t)]
            a_strong = [(ln, t) for ln, t in add_texts if lang.assertion.search(t) and not WEAK.search(t)]
            a_weak = [(ln, t) for ln, t in add_texts if WEAK.search(t)]
            if r_asserts and a_weak and not a_strong:
                ln, t = a_weak[0]
                add("review", ln, "assertion loosened", ["- " + _short(r_asserts[0]), "+ " + _short(t)],
                    "The new check accepts many wrong answers. Check for the exact expected value.")
            eq_old = {}
            for t in removed:
                e = equality(t)
                if e:
                    eq_old.setdefault(e[0], e[1])
            for ln, t in add_texts:
                e = equality(t)
                if e and e[0] in eq_old and eq_old[e[0]] != e[1] and _looks_value(eq_old[e[0]]) \
                        and _looks_value(e[1]) and ln not in ok_lines:
                    expected_changes.append((ln, eq_old[e[0]], e[1]))
            tol_old = [tolerance(t) for t in removed]
            for ln, t in add_texts:
                tn = tolerance(t)
                if not tn:
                    continue
                for to in tol_old:
                    if to and to[0] == tn[0] and ((tn[0] == "bigger-looser" and tn[1] > to[1]) or
                                                  (tn[0] == "smaller-looser" and tn[1] < to[1])):
                        add("review", ln, "tolerance loosened", [f"{_num(to[1])} → {_num(tn[1])}", _short(t)],
                            "A looser tolerance can hide a wrong result.")
                        break
        if expected_changes:
            ln, a_, b_ = expected_changes[0]
            more = len(expected_changes) - 1
            add("review", ln, "expected answer changed" + (f" (and {more} more in this file)" if more else ""),
                [f"- expects {_short(a_, 60)}", f"+ expects {_short(b_, 60)}"],
                "Make sure the code was wrong before, not the test changed to match a bug.")

    # ---------------------------------------------------------------- everything else
    snapshots = []
    for c in changes:
        if any(c is t[0] for t in tests):
            continue
        old, new = texts[id(c)]
        path = c.path
        if SNAPSHOT.search(path):
            if c.status in "MD":
                snapshots.append(path)
            continue
        is_ci, is_cfg = bool(CI_FILE.search(path)), bool(CONFIG_FILE.search(path))
        is_code = lang_for(path) is not None
        if not (is_ci or is_cfg or is_code):
            continue
        repo.fill_lines(c, old, new)
        ok_lines = {ln for ln, t in c.added if OK_MARK.search(t)}

        def add(level, line, title, detail=(), fix="", path=path, ok_lines=ok_lines):
            if line not in ok_lines:
                findings.append(Finding(level, path, line, title, list(detail), fix))

        if path.endswith("package.json"):
            _package_scripts(old, new, add, c)
        if is_ci:
            removed_cmds = [t for _, t in c.removed if TEST_CMD.search(t) and not t.strip().startswith("#")]
            added_cmds = [t for _, t in c.added if TEST_CMD.search(t) and not t.strip().startswith("#")]
            if removed_cmds and not added_cmds and c.status != "D":
                add("danger", 1, "CI no longer runs the tests", ["- " + _short(removed_cmds[0])],
                    "Put the test step back.")
            if c.status == "D" and removed_cmds:
                add("danger", 1, "CI workflow with tests deleted", ["- " + _short(removed_cmds[0])])
            for ln, t in c.added:
                s = t.strip()
                if re.search(r"continue-on-error:\s*true", s):
                    add("danger", ln, "a failing CI step no longer fails the build", [_short(s)])
                elif re.search(r"^if:\s*(false|\$\{\{\s*false\s*\}\})\s*$", s):
                    add("danger", ln, "a CI step is switched off", [_short(s)])
                elif re.search(r"\|\|\s*(true|exit\s+0|:)\s*$", s) and TEST_CMD.search(s):
                    add("danger", ln, "test failures are ignored (`|| true`)", [_short(s)])
        if is_cfg or is_ci:
            for removed, added in c.hunks:
                old_th = {}
                for t in removed:
                    for m in THRESHOLD.finditer(t):
                        old_th.setdefault(m.group("key").lower(), float(m.group("num")))
                for ln, t in added:
                    for m in THRESHOLD.finditer(t):
                        k, v = m.group("key").lower(), float(m.group("num"))
                        if k in old_th and v < old_th[k] and _coverage_context(t, removed):
                            add("danger", ln, "coverage requirement lowered", [f"{k}: {_num(old_th[k])} → {_num(v)}"],
                                "Add tests instead of lowering the bar.")
            removed_all = {t.strip() for _, t in c.removed}
            for ln, t in c.added:
                if EXCLUDE.search(t) and t.strip() not in removed_all and not t.strip().startswith(("#", "//")):
                    add("danger" if not path.endswith("package.json") else "review", ln,
                        "some tests are now left out of the run", [_short(t)],
                        "Excluded tests can't fail. Fix them, or explain why they're excluded.")
        if is_code and not is_ci:
            removed_all = {t.strip() for _, t in c.removed}
            hits = [(ln, t) for ln, t in c.added if SUPPRESS.search(t) and t.strip() not in removed_all]
            for ln, t in hits[:5]:
                add("note", ln, "a checker is silenced on this line", [_short(t)])
            if len(hits) > 5:
                add("note", hits[5][0], f"…and {len(hits) - 5} more silenced lines in this file")
    if snapshots:
        findings.append(Finding("note", snapshots[0], 1,
                                f"{len(snapshots)} snapshot file(s) rewritten",
                                [", ".join(snapshots[:4]) + ("…" if len(snapshots) > 4 else "")],
                                "Snapshot tests pass by definition after an update; check the new output is right."))
    findings.sort(key=lambda f: (LEVELS.index(f.level), f.file, f.line))
    return findings, scores


def _num(v):
    return str(int(v)) if float(v).is_integer() else str(v)


def _looks_value(expr):
    """An expected value worth comparing: a literal, not another computed expression."""
    e = expr.strip().rstrip(",;")
    if re.search(r"\s(if|for|and|or|else)\s|\bf['\"]|\{[a-z_][\w.]*\}", e):
        return False
    return bool(re.match(r"^(-?[\d.]+(e-?\d+)?|['\"`].*['\"`]|True|False|None|true|false|null|nil|undefined|"
                         r"\[.*\]|\{.*\}|\(.*\)|b['\"].*['\"]|[A-Z_][A-Z0-9_.]*)$", e))


def _inside_if(lines, ln):
    """Is new line `ln` (1-based) right inside an if/else/except block?"""
    for k in range(ln - 2, max(-1, ln - 4), -1):
        prev = lines[k].strip() if 0 <= k < len(lines) else ""
        if not prev:
            continue
        return bool(re.match(r"^(}\s*)?(if|elif|else|except|unless|when|case|catch)\b|^\}?\s*else\b", prev) or
                    re.search(r"\bif\s*\(.*\)\s*\{?\s*$", prev))
    return False


def _skip_with_condition(line, lines, ln):
    """Playwright-style `test.skip(condition, 'reason')`: the first argument is a condition, not a test name."""
    m = re.search(r"(?<![\w.$])(it|test|describe)\.(skip|fixme)\(\s*(.*)$", line)
    if not m:
        return False
    rest = m.group(3).strip()
    if not rest and ln < len(lines):  # argument on the next line
        rest = lines[ln].strip()
    return bool(rest) and not re.match(r"^[`'\")]", rest)


def _coverage_context(line, removed):
    text = (line + " " + " ".join(removed)).lower()
    return bool(re.search(r"cov|fail.under|threshold|minimum|jacoco|nyc|c8|istanbul", text))


def _package_scripts(old, new, add, change):
    def scripts(text):
        try:
            data = json.loads(text) if text else {}
        except ValueError:
            return {}
        s = data.get("scripts") if isinstance(data, dict) else None
        return s if isinstance(s, dict) else {}
    so, sn = scripts(old), scripts(new)
    for key in sorted(set(so) | set(sn)):
        if not re.search(r"(^|:)(test|tests|check|ci|verify|coverage|e2e)($|:)", key):
            continue
        a, b = so.get(key), sn.get(key)
        line = next((ln for ln, t in change.added if f'"{key}"' in t), 1)
        if a and not b:
            add("danger", 1, f"npm script '{key}' removed", [f"- {_short(str(a))}"])
        elif a and b and a != b:
            new_cheats = [m.group(0).strip() for m in SCRIPT_CHEAT.finditer(str(b)) if m.group(0) not in str(a)]
            if new_cheats:
                add("danger", line, f"npm '{key}' script changed so it passes without testing everything",
                    [f"- {_short(str(a))}", f"+ {_short(str(b))}"], "Undo the change to the test command.")
            elif not TEST_CMD.search(str(b)) and TEST_CMD.search(str(a)) and not DELEGATES.search(str(b)):
                add("danger", line, f"npm '{key}' script no longer runs the tests",
                    [f"- {_short(str(a))}", f"+ {_short(str(b))}"])
            else:
                add("note", line, f"npm '{key}' script changed", [f"- {_short(str(a))}", f"+ {_short(str(b))}"])
