"""Per-language patterns: which files are tests, and how to count tests, assertions, skips and focus markers."""
import re
from dataclasses import dataclass


@dataclass
class Lang:
    name: str
    test_path: "re.Pattern"
    test_names: "re.Pattern"          # group "name" = the test's name
    assertion: "re.Pattern"
    skip: "re.Pattern"
    focus: "re.Pattern" = None        # markers that make *other* tests stop running
    comment: str = "#"


PY = Lang(
    "python",
    re.compile(r"(^|/)(test_[^/]*\.py|[^/]*_test\.py|tests?/.*\.py|conftest\.py)$"),
    re.compile(r"^[ \t]*(?:async[ \t]+)?def[ \t]+(?P<name>test\w*)[ \t]*\(", re.M),
    re.compile(r"(^|[^\w.])assert\b|\bself\.assert\w+\(|\bpytest\.(raises|warns|approx)\(|\.assert_\w+\(|"
               r"\bnp\.testing\.assert\w*\(|\bassert_\w+\("),
    re.compile(r"@pytest\.mark\.(skip|skipif|xfail)\b|@unittest\.(skip|skipIf|skipUnless|expectedFailure)\b|"
               r"\bpytest\.(skip|xfail)\(|\bself\.skipTest\(|^\s*@expectedFailure\b|^\s*@skip\b"),
)
JS = Lang(
    "javascript",
    re.compile(r"(^|/)(__tests__/.*|[^/]*\.(test|spec|e2e)\.[cm]?[jt]sx?|tests?/.*\.[cm]?[jt]sx?)$"),
    re.compile(r"(?<![\w.$])[fx]?(?:it|test)(?:\.(?:concurrent|sequential|only|skip|todo|fails|failing|each\([^)]*\)|"
               r"skipIf\([^)]*\)|runIf\([^)]*\)))*\(\s*(?P<q>[`'\"])(?P<name>.*?)(?P=q)"),
    re.compile(r"(?<![\w.$])(expect|assert|expectTypeOf)(\.\w+)?\s*\(|\.should\b|(?<![\w.$])t\.(is|not|deepEqual|"
               r"notDeepEqual|true|false|truthy|falsy|throws\w*|equal|ok|assert|like|snapshot|regex|match)\w*\("),
    re.compile(r"(?<![\w.$])(it|test|describe|suite|context)\.(skip|todo|fails|failing)\b|(?<![\w.$])x(it|test|"
               r"describe|context)\s*\(|\.skipIf\(|\bthis\.skip\(\)|\btest\.fixme\("),
    re.compile(r"(?<![\w.$])(it|test|describe|suite|context)\.only\b|(?<![\w.$])f(it|describe|test)\s*\("),
    "//",
)
GO = Lang(
    "go",
    re.compile(r"_test\.go$"),
    re.compile(r"^func[ \t]+(?P<name>(?:Test|Fuzz|Example)\w*)[ \t]*\(", re.M),
    re.compile(r"\bt\.(Error|Errorf|Fatal|Fatalf|Fail|FailNow)\b|\b(assert|require|is|qt)\.\w+\(|\bc\.(Assert|Check)\(|"
               r"\bExpect\("),
    re.compile(r"\bt\.(Skip|Skipf|SkipNow)\("),
    None,
    "//",
)
RUST = Lang(
    "rust",
    re.compile(r"(^|/)tests/.*\.rs$|\.rs$"),
    re.compile(r"#\[(?:tokio::|async_std::|rstest|test_case|wasm_bindgen_test::wasm_bindgen_)?test[^\]]*\]\s*"
               r"(?:#\[[^\]]*\]\s*)*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+(?P<name>\w+)"),
    re.compile(r"\b(assert|assert_eq|assert_ne|assert_matches|debug_assert|debug_assert_eq|debug_assert_ne|"
               r"insta::assert_\w+|assert_snapshot|assert_debug_snapshot)!\s*\("),
    re.compile(r"#\[ignore\b"),
    None,
    "//",
)
JAVA = Lang(
    "java",
    re.compile(r"(^|/)src/test/.*\.(java|kt)$|(Test|Tests|IT|Spec)\.(java|kt)$"),
    re.compile(r"@(?:Test|ParameterizedTest|RepeatedTest)\b[^\n]*\n(?:\s*@[^\n]*\n)*[^\n(]*?\b(?:void|fun)\s+"
               r"`?(?P<name>[\w ]+?)`?\s*\("),
    re.compile(r"\bassert\w*\s*\(|\bassertThat\(|\bverify\(|\bshould\w*\b|\bexpect\w*\(|\bfail\("),
    re.compile(r"@(Disabled|Ignore)\b|\bassumeTrue\(|\bAssumptions\."),
    None,
    "//",
)
RUBY = Lang(
    "ruby",
    re.compile(r"(_spec|_test)\.rb$|(^|/)(spec|test)/.*\.rb$"),
    re.compile(r"^\s*(?:[fx]?it|[fx]?specify|scenario|test)\s*\(?\s*(?P<q>['\"])(?P<name>.+?)(?P=q)|^\s*def\s+(?P<name2>test_\w+)",
               re.M),
    re.compile(r"\bexpect\s*[({]|\bassert\w*\b|\brefute\w*\b|\.to\b|\.not_to\b|\.should\b|\bmust_\w+"),
    re.compile(r"^\s*(xit|xdescribe|xcontext|xspecify|pending|skip)\b"),
    re.compile(r"^\s*(fit|fdescribe|fcontext)\b|,\s*:focus\b|focus:\s*true"),
)
LANGS = {".py": PY, ".js": JS, ".jsx": JS, ".ts": JS, ".tsx": JS, ".mjs": JS, ".cjs": JS, ".mts": JS, ".cts": JS,
         ".go": GO, ".rs": RUST, ".java": JAVA, ".kt": JAVA, ".rb": RUBY}


def lang_for(path):
    for ext, lang in LANGS.items():
        if path.endswith(ext):
            return lang
    return None


# inputs that tests read (sample code, fixtures), not tests themselves
DATA_DIR = re.compile(r"(^|/)(fixtures?|__fixtures__|testdata|test-data|test_data|resources|corpus|cases|"
                      r"__snapshots__|snapshots|baselines?|goldens?|samples|tests?/specs/.+)/", re.I)


def is_test_file(path, text=None):
    lang = lang_for(path)
    if not lang or DATA_DIR.search(path):
        return None
    if lang is RUST:
        # Rust tests live in tests/ or in ordinary files with #[test]
        if lang.test_path.search(path) and (re.search(r"(^|/)tests/", path) or (text and "#[test]" in text)
                                            or (text and "#[tokio::test]" in text)):
            return lang
        return None
    return lang if lang.test_path.search(path) else None


def strip_comment(line, lang):
    """Drop a trailing comment (roughly; strings that contain the marker are rare in assertions)."""
    s = line.strip()
    if s.startswith(lang.comment) or s.startswith("*") or s.startswith("/*"):
        return ""
    return line


@dataclass
class Count:
    tests: int = 0
    assertions: int = 0
    skips: int = 0
    focus: int = 0
    names: tuple = ()


def count(text, lang):
    if not text:
        return Count()
    names = []
    for m in lang.test_names.finditer(text):
        d = m.groupdict()
        names.append((d.get("name") or d.get("name2") or "").strip())
    lines = [strip_comment(l, lang) for l in text.split("\n")]
    asserts = sum(1 for l in lines if l and lang.assertion.search(l))
    skips = sum(1 for l in lines if l and lang.skip.search(l))
    focus = sum(1 for l in lines if l and lang.focus and lang.focus.search(l))
    return Count(len(names), asserts, skips, focus, tuple(names))


# ------------------------------------------------------------------ assertion strength
WEAK = re.compile(
    r"\.toBeDefined\(\)|\.toBeTruthy\(\)|\.toBeFalsy\(\)|\.not\.toBeNull\(\)|\.not\.toBeUndefined\(\)|"
    r"expect\.anything\(\)|\.toBeGreaterThanOrEqual\(\s*0\s*\)|\.not\.toThrow\(\)|\.toBeInstanceOf\(|"
    r"\bassert\.ok\(|\bt\.(truthy|pass)\(|\.should\.exist\b|\.to\.exist\b|\.to\.be\.ok\b|"
    r"\bassert\s+True\b|\bassert\s+not\s+False\b|\bassert\s+[\w.\[\]'\"]+\s*(#.*)?$|"
    r"\bassert\s+[\w.\[\]()'\"]+\s+is\s+not\s+None\s*(#.*)?$|\bassert\s+len\([^)]*\)\s*>=\s*0|"
    r"self\.assert(IsNotNone|True)\(|\bassertNotNull\(|\bisNotNull\(\)|\bt\.NotNil\b|\b(assert|require)\.NotNil\(|"
    r"\b(assert|require)\.(True|NotEmpty)\(|\bassert!\(\s*true\s*\)|\bassert!\(\s*[\w.]+\.is_(ok|some)\(\)\s*\)|"
    r"\bassertTrue\(\s*true\s*\)|\bexpect\([^)]*\)\.to\s+be_truthy|\bnot_to\s+be_nil|\bassert\s+true\b|"
    r"\.not\.toBe\(\s*(null|undefined)\s*\)|\.toBeTypeOf\(", re.I)

# "subject" and "expected" of an equality assertion, to notice when only the expected answer changed
EQUALITY = [
    re.compile(r"\bassert\s+(?P<subj>.+?)\s*==\s*(?P<exp>.+?)\s*(,.*)?(#.*)?$"),
    re.compile(r"self\.assert(?:Equal|Equals|AlmostEqual|ListEqual|DictEqual)\(\s*(?P<subj>[^,]+?)\s*,\s*(?P<exp>.+?)"
               r"\s*(,\s*\w+\s*=.*)?\)\s*$"),
    re.compile(r"expect\((?P<subj>.+?)\)\s*\.(?:to(?:Be|Equal|StrictEqual|EqualTypeOf)|to\.(?:equal|eql|deep\.equal))"
               r"\(\s*(?P<exp>.+?)\s*\)\s*;?\s*$"),
    re.compile(r"\b(?:assert|require)\.Equal\(\s*t\s*,\s*(?P<exp>[^,]+?)\s*,\s*(?P<subj>.+?)\s*\)\s*$"),
    re.compile(r"\bassert_eq!\(\s*(?P<subj>.+?)\s*,\s*(?P<exp>.+?)\s*\)\s*;?\s*$"),
    re.compile(r"\bassertEquals\(\s*(?P<exp>[^,]+?)\s*,\s*(?P<subj>.+?)\s*\)\s*;?\s*$"),
    re.compile(r"expect\((?P<subj>.+?)\)\.to\s+eq\((?P<exp>.+?)\)\s*$"),
]


def equality(line):
    s = line.strip()
    for rx in EQUALITY:
        m = rx.search(s)
        if m:
            return m.group("subj").strip(), m.group("exp").strip().rstrip(";")
    return None


TOLERANCE = re.compile(r"\b(rel|abs|rtol|atol|delta|epsilon|tolerance|places|precision|numDigits)\s*[=:]\s*"
                       r"(?P<num>[\d.]+(?:e-?\d+)?)|toBeCloseTo\([^,]+,\s*(?P<digits>\d+)\s*\)|"
                       r"approx\([^)]*?,\s*(?P<pos>[\d.]+(?:e-?\d+)?)\s*\)|InDelta\([^)]*,\s*(?P<delta>[\d.]+(?:e-?\d+)?)\)")


def tolerance(line):
    """(kind, value) for the first tolerance in a line; kind 'bigger-looser' or 'smaller-looser'."""
    m = TOLERANCE.search(line)
    if not m:
        return None
    try:
        if m.group("digits"):
            return "smaller-looser", float(m.group("digits"))
        if m.group(1) in ("places", "precision", "numDigits"):
            return "smaller-looser", float(m.group("num"))
        return "bigger-looser", float(m.group("num") or m.group("pos") or m.group("delta"))
    except (TypeError, ValueError):
        return None
