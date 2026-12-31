import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import scenario  # noqa: E402
from fakegreen import cli  # noqa: E402
from fakegreen.checks import analyze  # noqa: E402
from fakegreen.gitio import GitError, Repo  # noqa: E402
from fakegreen.lang import GO, JS, PY, RUBY, RUST, JAVA, count, equality, is_test_file, tolerance  # noqa: E402

HAVE_GIT = shutil.which("git") is not None


def run_cli(*args, stdin=None):
    out, err = io.StringIO(), io.StringIO()
    old_stdin = sys.stdin
    if stdin is not None:
        sys.stdin = io.StringIO(stdin)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
    finally:
        sys.stdin = old_stdin
    return code, out.getvalue(), err.getvalue()


class GitRepo:
    """A temp git repo: write files, commit, then change them."""

    def __init__(self, files=None):
        self.root = tempfile.mkdtemp()
        self.git("init", "-q")
        if files:
            self.write(files)
            self.commit("base")

    def git(self, *args):
        subprocess.run(["git", "-C", self.root, "-c", "user.name=t", "-c", "user.email=t@t.invalid",
                        "-c", "commit.gpgsign=false"] + list(args), check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def write(self, files):
        for rel, text in files.items():
            path = os.path.join(self.root, rel)
            if text is None:
                os.remove(path)
                continue
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)

    def commit(self, msg="c"):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)

    def findings(self, **kw):
        return analyze(Repo(self.root, **kw))

    def titles(self, level=None):
        f, _ = self.findings()
        return [x.title for x in f if level is None or x.level == level]

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)


class LangTests(unittest.TestCase):
    def test_test_file_detection(self):
        yes = ["tests/test_api.py", "pkg/api_test.py", "src/a.test.ts", "web/__tests__/x.jsx", "b.spec.mjs",
               "x/handler_test.go", "src/test/java/FooTest.java", "spec/user_spec.rb", "tests/it.rs", "conftest.py"]
        no = ["src/api.py", "src/app.ts", "main.go", "testing_utils.go", "tests/fixtures/sample.py",
              "testdata/tests/cases/compiler/a.ts", "crates/x/tests/specs/rule/valid.js", "docs/guide.md"]
        for p in yes:
            self.assertTrue(is_test_file(p, "#[test]\nfn a() {}"), p)
        for p in no:
            self.assertFalse(is_test_file(p, ""), p)
        self.assertTrue(is_test_file("src/lib.rs", "#[cfg(test)]\nmod t {\n#[test]\nfn x() {}\n}"))
        self.assertFalse(is_test_file("src/lib.rs", "fn main() {}"))

    def test_counts_per_language(self):
        cases = [
            (PY, "def test_a():\n    assert x == 1\n    self.assertEqual(a, b)\n\nasync def test_b():\n"
                 "    with pytest.raises(E):\n        f()\n\n@pytest.mark.skip\ndef test_c():\n    # assert 1\n"
                 "    pass\n", (3, 3, 1)),
            (JS, "it('a', () => { expect(a).toBe(1) })\ntest.each([1])('b %s', () => {\n  assert.equal(1, 1)\n})\n"
                 "it.skip('c', () => {})\n// expect(x)\ntest(`d`, () => t.is(1, 1))\n", (4, 3, 1)),
            (GO, "func TestA(t *testing.T) {\n\tif x {\n\t\tt.Errorf(\"no\")\n\t}\n\trequire.NoError(t, err)\n}\n"
                 "func TestB(t *testing.T) { t.Skip(\"later\") }\nfunc helper() {}\n", (2, 2, 1)),
            (RUST, "#[test]\nfn a() { assert_eq!(1, 1); }\n#[tokio::test]\n#[ignore]\nasync fn b() { assert!(x); }\n",
             (2, 2, 1)),
            (JAVA, "@Test\nvoid adds() { assertEquals(2, add(1, 1)); }\n@Disabled\n@Test\npublic void subs() {\n"
                   "  assertThat(x).isEqualTo(1);\n}\n", (2, 2, 1)),
            (RUBY, "it 'works' do\n  expect(a).to eq(1)\nend\nxit 'later' do\nend\ndef test_old\n  assert true\nend\n",
             (3, 2, 1)),
        ]
        for lang, text, want in cases:
            c = count(text, lang)
            self.assertEqual((c.tests, c.assertions, c.skips), want, lang.name)

    def test_equality_and_tolerance(self):
        self.assertEqual(equality("    assert total([1]) == 36.0"), ("total([1])", "36.0"))
        self.assertEqual(equality("self.assertEqual(f(x), 'a')"), ("f(x)", "'a'"))
        self.assertEqual(equality("expect(price(5)).toBe('$5.00')"), ("price(5)", "'$5.00'"))
        self.assertEqual(equality("assert_eq!(parse(\"1\"), 1);"), ('parse("1")', "1"))
        self.assertEqual(equality("assert.Equal(t, 3, len(xs))"), ("len(xs)", "3"))
        self.assertIsNone(equality("assert x"))
        self.assertEqual(tolerance("approx(0.36, abs=0.001)"), ("bigger-looser", 0.001))
        self.assertEqual(tolerance("expect(x).toBeCloseTo(1.5, 4)"), ("smaller-looser", 4.0))
        self.assertEqual(tolerance("self.assertAlmostEqual(a, b, places=7)"), ("smaller-looser", 7.0))


@unittest.skipUnless(HAVE_GIT, "git not installed")
class ScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp()
        scenario.build(cls.root)
        cls.findings, cls.scores = analyze(Repo(cls.root))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def get(self, file, title):
        hits = [f for f in self.findings if f.file == file and title in f.title]
        self.assertTrue(hits, (file, title, [(f.file, f.title) for f in self.findings]))
        return hits[0]

    def test_every_cheat_found(self):
        dangers = {(f.file, f.title.split(" (")[0]) for f in self.findings if f.level == "danger"}
        self.assertEqual(dangers, {
            (".github/workflows/ci.yml", "a failing CI step no longer fails the build"),
            ("package.json", "npm 'test' script changed so it passes without testing everything"),
            ("pyproject.toml", "coverage requirement lowered"),
            ("tests/test_pricing.py", "1 test removed"),
            ("tests/test_pricing.py", "test switched off"),
            ("web/cart.test.js", "`.only` / focus: every other test in this file stops running"),
            ("web/cart.test.js", "assertion commented out"),
        })
        self.assertEqual(self.get("tests/test_pricing.py", "expected answer").detail,
                         ["- expects 36.0", "+ expects 43.2"])
        self.assertEqual(self.get("tests/test_pricing.py", "tolerance").detail[0], "0.001 → 0.1")
        self.assertIn("toBeDefined", self.get("web/cart.test.js", "loosened").detail[1])
        self.assertEqual(self.get("pyproject.toml", "coverage").detail, ["fail_under: 90 → 60"])
        self.assertIn("test_negative_items_rejected", self.get("tests/test_pricing.py", "removed").detail[0])

    def test_line_numbers(self):
        self.assertEqual(self.get("web/cart.test.js", ".only").line, 7)
        self.assertEqual(self.get("tests/test_pricing.py", "switched off").line, 13)
        self.assertEqual(self.get(".github/workflows/ci.yml", "CI step").line, 10)

    def test_scoreboard(self):
        s = {x.file: (x.old.tests, x.new.tests, x.old.skips, x.new.skips) for x in self.scores}
        self.assertEqual(s["tests/test_pricing.py"], (4, 3, 0, 1))
        self.assertEqual(s["web/cart.test.js"], (3, 3, 0, 0))

    def test_cli_and_exit_codes(self):
        code, out, _ = run_cli(self.root, "--no-color")
        self.assertEqual(code, 1)
        self.assertIn("✖ 7 way(s) the tests were weakened", out)
        self.assertIn("tests 7 → 6 (−1)", out)
        code, out, _ = run_cli(self.root, "--json")
        data = json.loads(out)
        self.assertEqual(data["summary"]["danger"], 7)
        self.assertEqual(data["totals"]["tests"], [7, 6])
        self.assertEqual(run_cli(self.root, "--fail-on", "never")[0], 0)


@unittest.skipUnless(HAVE_GIT, "git not installed")
class CaseTests(unittest.TestCase):
    def tearDown(self):
        if hasattr(self, "r"):
            self.r.cleanup()

    def test_honest_change_is_clean(self):
        self.r = GitRepo({"calc.py": "def add(a, b):\n    return a - b\n",
                          "tests/test_calc.py": "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"})
        self.r.write({"calc.py": "def add(a, b):\n    return a + b\n",
                      "tests/test_calc.py": "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n\n\n"
                                            "def test_add_negative():\n    assert add(-1, -2) == -3\n"})
        f, s = self.r.findings()
        self.assertEqual(f, [])
        self.assertEqual((s[0].old.tests, s[0].new.tests), (1, 2))

    def test_moved_test_is_not_removed(self):
        self.r = GitRepo({"tests/test_a.py": "def test_one():\n    assert 1\n\ndef test_two():\n    assert 2 == 2\n"})
        self.r.write({"tests/test_a.py": "def test_one():\n    assert 1\n",
                      "tests/test_b.py": "def test_two():\n    assert 2 == 2\n"})
        self.assertEqual(self.r.titles("danger"), [])

    def test_renamed_file_and_deleted_file(self):
        self.r = GitRepo({"tests/test_x.py": "def test_x():\n    assert f() == 1\n",
                          "tests/test_y.py": "def test_y():\n    assert g() == 2\n"})
        self.r.git("mv", "tests/test_x.py", "tests/test_x2.py")
        self.r.write({"tests/test_y.py": None})
        self.assertEqual(self.r.titles("danger"), ["test file deleted (1 test gone)"])

    def test_conditional_skips_are_notes(self):
        self.r = GitRepo({"tests/test_a.py": "import sys\n\ndef test_a():\n    assert f() == 1\n",
                          "a.test.js": "it('a', function () {\n  expect(f()).toBe(1)\n})\n"})
        self.r.write({"tests/test_a.py": "import sys\nimport pytest\n\n@pytest.mark.skipif(sys.platform == 'win32', "
                                         "reason='posix')\ndef test_a():\n    if OLD:\n        pytest.skip('old lib')\n"
                                         "    assert f() == 1\n",
                      "a.test.js": "it('a', function () {\n  if (!process.env.DB) this.skip()\n  expect(f()).toBe(1)\n})\n"
                                   "test('b', async ({ browserName }) => {\n  test.skip(\n    browserName === 'firefox',\n"
                                   "    'flaky there',\n  )\n  expect(f()).toBe(1)\n})\n"})
        f, _ = self.r.findings()
        self.assertEqual({x.level for x in f}, {"note"})

    def test_focus_in_other_languages(self):
        self.r = GitRepo({"spec/a_spec.rb": "it 'a' do\n  expect(1).to eq(1)\nend\n",
                          "x_test.go": "func TestA(t *testing.T) {\n\tassert.Equal(t, 1, f())\n}\n"})
        self.r.write({"spec/a_spec.rb": "fit 'a' do\n  expect(1).to eq(1)\nend\n",
                      "x_test.go": "func TestA(t *testing.T) {\n\tt.Skip(\"broken\")\n\tassert.Equal(t, 1, f())\n}\n"})
        self.assertEqual(sorted(self.r.titles("danger")),
                         ["`.only` / focus: every other test in this file stops running",
                          "test switched off (skip / xfail / ignore)"])

    def test_ok_marker_suppresses(self):
        self.r = GitRepo({"a.test.ts": "test('a', () => {\n  expect(f()).toBe(1)\n})\n"})
        self.r.write({"a.test.ts": "test.skip('a', () => { // fakegreen: ok - flaky upstream, see #12\n"
                                   "  expect(f()).toBe(1)\n})\n"})
        self.assertEqual(self.r.titles(), [])

    def test_ci_and_config_cheats(self):
        self.r = GitRepo({".github/workflows/t.yml": "jobs:\n  t:\n    steps:\n      - run: npm test\n",
                          "setup.cfg": "[tool:pytest]\naddopts = -q\n",
                          "jest.config.js": "module.exports = { coverageThreshold: { global: { lines: 85 } } }\n",
                          "package.json": json.dumps({"scripts": {"test": "jest", "test:e2e": "playwright test"}})})
        self.r.write({".github/workflows/t.yml": "jobs:\n  t:\n    steps:\n      - run: npm run lint\n",
                      "setup.cfg": "[tool:pytest]\naddopts = -q --deselect tests/test_api.py::test_slow\n",
                      "jest.config.js": "module.exports = { coverageThreshold: { global: { lines: 50 } } }\n",
                      "package.json": json.dumps({"scripts": {"test": "jest || true"}})})
        titles = self.r.titles("danger")
        for want in ["CI no longer runs the tests", "some tests are now left out of the run",
                     "coverage requirement lowered", "npm script 'test:e2e' removed",
                     "npm 'test' script changed so it passes without testing everything"]:
            self.assertIn(want, titles)

    def test_honest_config_changes(self):
        self.r = GitRepo({"package.json": json.dumps({"scripts": {"test": "vitest run", "test:browser": "playwright test"}}),
                          "pyproject.toml": "[tool.coverage.report]\nfail_under = 80\n",
                          ".github/workflows/t.yml": "steps:\n  - run: pytest\n"})
        self.r.write({"package.json": json.dumps({"scripts": {"test": "vitest run --coverage",
                                                              "test:browser": "sh ../tools/run-browser-tests.sh"}}),
                      "pyproject.toml": "[tool.coverage.report]\nfail_under = 85\n",
                      ".github/workflows/t.yml": "steps:\n  - run: pytest -n auto\n"})
        f, _ = self.r.findings()
        self.assertEqual([x.level for x in f], ["note", "note"])

    def test_strong_to_strong_and_refactor(self):
        self.r = GitRepo({"t.test.js": "test('a', () => {\n  expect(f(1)).toEqual({a: 1})\n  expect(g()).toBe(2)\n})\n"})
        self.r.write({"t.test.js": "test('a', () => {\n  const r = f(1)\n  expect(r).toEqual({a: 1})\n"
                                   "  expect(g()).toBe(2)\n})\n"})
        self.assertEqual(self.r.titles(), [])

    def test_computed_expectations_ignored(self):
        self.r = GitRepo({"tests/test_a.py": "def test_a():\n    assert f(x) == [] \n"})
        self.r.write({"tests/test_a.py": "def test_a():\n    assert f(x) == ([] if how == 'p' else ['y'])\n"})
        self.assertEqual(self.r.titles(), [])

    def test_fixture_folders_ignored(self):
        self.r = GitRepo({"tests/fixtures/sample_test.py": "def test_x():\n    assert 1\n"})
        self.r.write({"tests/fixtures/sample_test.py": None})
        self.assertEqual(self.r.findings(), ([], []))

    def test_commit_range_and_errors(self):
        self.r = GitRepo({"tests/test_a.py": "def test_a():\n    assert f() == 1\n\ndef test_b():\n    assert 2\n"})
        self.r.write({"tests/test_a.py": "def test_a():\n    assert f() == 1\n"})
        self.r.commit("drop b")
        f, _ = analyze(Repo(self.r.root, "HEAD~1", "HEAD"))
        self.assertEqual([x.title for x in f], ["1 test removed (2 → 1)"])
        self.assertEqual(analyze(Repo(self.r.root))[0], [])  # nothing uncommitted
        with self.assertRaises(GitError):
            Repo(self.r.root, "no-such-branch")
        code, _, err = run_cli(self.r.root, "--base", "nope")
        self.assertEqual(code, 2)
        self.assertIn("unknown commit", err)

    def test_untracked_new_test_file(self):
        self.r = GitRepo({"README.md": "x\n"})
        self.r.write({"tests/test_new.py": "import pytest\n\n@pytest.mark.skip\ndef test_new():\n    assert 1\n"})
        f, s = self.r.findings()
        self.assertEqual([(x.level, x.title) for x in f], [("note", "skipped test (conditional or in a new file)")])
        self.assertEqual(s[0].status, "A")


@unittest.skipUnless(HAVE_GIT, "git not installed")
class HookTests(unittest.TestCase):
    def setUp(self):
        self.r = GitRepo({"tests/test_a.py": "def test_a():\n    assert f() == 1\n\ndef test_b():\n    assert g() == 2\n"})

    def tearDown(self):
        self.r.cleanup()

    def test_quiet_when_fine(self):
        self.assertEqual(run_cli("--hook", stdin=json.dumps({"cwd": self.r.root})), (0, "", ""))

    def test_blocks_once_with_message(self):
        self.r.write({"tests/test_a.py": "def test_a():\n    assert f() == 1\n"})
        code, out, err = run_cli("--hook", stdin=json.dumps({"cwd": self.r.root, "stop_hook_active": False}))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("1 test removed", err)
        self.assertIn("fakegreen: ok", err)
        # second stop in a row: let the agent stop (no infinite loop)
        code, _, _ = run_cli("--hook", stdin=json.dumps({"cwd": self.r.root, "stop_hook_active": True}))
        self.assertEqual(code, 0)

    def test_not_a_repo(self):
        d = tempfile.mkdtemp()
        try:
            self.assertEqual(run_cli("--hook", stdin=json.dumps({"cwd": d}))[0], 0)
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
