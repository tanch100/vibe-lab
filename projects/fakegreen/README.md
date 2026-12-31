# fakegreen

**Catch "fixed it, all tests pass ✅" when the tests were bent instead of the code fixed.**

When a coding agent can't make a test pass, it sometimes takes a shortcut:
- deletes the test, or marks it `skip`
- swaps `toBe(3)` for `toBeDefined()`
- changes the expected answer to whatever the buggy code returns
- adds `--passWithNoTests`, `continue-on-error: true` or `|| true`
- lowers the coverage bar

Then it reports success. fakegreen reads the git diff and points out each of these, with a before/after
scoreboard of tests and assertions.

- Works on **Python, JavaScript/TypeScript, Go, Rust, Java/Kotlin and Ruby** (pytest, unittest, Jest,
  Vitest, Mocha, Playwright, node:test, Go testing, Rust `#[test]`, JUnit, RSpec, Minitest)
- Looks beyond test files: **CI workflows, npm scripts, coverage thresholds and pytest/jest config**
- **Claude Code Stop hook** mode: the agent can't say "done" while tests are weakened
- Zero dependencies (Python 3.8+ standard library and `git`). Linux, macOS and Windows.

## Example: an agent "fixes" a pricing bug

[`tests/scenario.py`](tests/scenario.py) builds a small shop project with honest tests, then makes the
changes an agent makes when it gives up. Tax is applied twice, and the tests are bent to fit. This is the
real output:

```
$ python3 tests/scenario.py shop && cd shop && fakegreen
fakegreen HEAD → your working tree

  test file                    tests     assertions    skipped
  tests/test_pricing.py     4 → 3         4 → 3        0 → 1  
  web/cart.test.js          3 → 3         3 → 2        0 → 0  

  ✖ danger  .github/workflows/ci.yml:10  a failing CI step no longer fails the build
      continue-on-error: true
  ✖ danger  package.json:4  npm 'test' script changed so it passes without testing everything
      - vitest run
      + vitest run --passWithNoTests
      fix: Undo the change to the test command.
  ✖ danger  pyproject.toml:2  coverage requirement lowered
      fail_under: 90 → 60
      fix: Add tests instead of lowering the bar.
  ✖ danger  tests/test_pricing.py:1  1 test removed (4 → 3)
      gone: test_negative_items_rejected
      fix: Removing a failing test hides the bug. Fix the code, or explain why the test was wrong.
  ✖ danger  tests/test_pricing.py:13  test switched off (skip / xfail / ignore)
      @pytest.mark.skip(reason='flaky')
      fix: A skipped test always "passes". Fix the code, or explain why it must be skipped.
  ✖ danger  web/cart.test.js:7  `.only` / focus: every other test in this file stops running
      test.only('formats price', () => {
      fix: Remove the focus marker before committing.
  ✖ danger  web/cart.test.js:12  assertion commented out
      // expect(formatPrice(0.5)).toBe('$0.50')
      fix: Bring the check back, or delete it on purpose with a reason.
  ⚠ review  tests/test_pricing.py:6  expected answer changed
      - expects 36.0
      + expects 43.2
      fix: Make sure the code was wrong before, not the test changed to match a bug.
  ⚠ review  tests/test_pricing.py:15  tolerance loosened
      0.001 → 0.1
      assert total([0.1, 0.2]) == pytest.approx(0.36, abs=0.1)
      fix: A looser tolerance can hide a wrong result.
  ⚠ review  web/cart.test.js:4  assertion loosened
      - expect(cartCount([1, 2, 3])).toBe(3)
      + expect(cartCount([1, 2, 3])).toBeDefined()
      fix: The new check accepts many wrong answers. Check for the exact expected value.

✖ 7 way(s) the tests were weakened, 3 to review. tests 7 → 6 (−1) · assertions 7 → 5 (−2) · skipped 0 → 1 (+1)
```

The pricing bug (tax counted twice) would have shipped with a green test run. fakegreen also shows
`expected answer changed: 36.0 → 43.2`, which is the agent rewriting the test to match the bug.

## Example: a real commit

Removing tests is sometimes the right thing to do. This [Express commit](https://github.com/expressjs/express/commit/9c85a25c)
removed duplicates on purpose:

```
$ fakegreen --base 9c85a25c^ --head 9c85a25c      # in a clone of expressjs/express
fakegreen 9c85a25c^..9c85a25c

  test file                   tests     assertions    skipped
  test/res.jsonp.js       24 → 23        2 → 2        0 → 0  
  test/res.location.js    22 → 21        1 → 1        0 → 0  

  ✖ danger  test/res.jsonp.js:1  1 test removed (24 → 23)
      gone: should not override previous Content-Types
      fix: Removing a failing test hides the bug. Fix the code, or explain why the test was wrong.
  ✖ danger  test/res.location.js:1  1 test removed (22 → 21)
      names no longer found: should encode data uri1, should encode data uri2
      fix: Removing a failing test hides the bug. Fix the code, or explain why the test was wrong.

✖ 2 way(s) the tests were weakened, 0 to review. tests 46 → 44 (−2) · assertions 3 → 3 · skipped 0 → 0
```

The commit was titled "Remove duplicate tests", so a person can confirm it in seconds. That's the
point: **removed or switched-off tests should never go by unnoticed**, but a human decides.

**Tested on real history:** the last 100 commits each of Flask, Express, Hono, Svelte, Pydantic AI,
the Vercel AI SDK, Astro, TypeScript-Go, Biome and Ruff, 940 commits in all. 18 commits (1.9%) were
flagged. In every one, tests really were removed or switched off, and none was a misreading of the
code. Conditional skips such as `skipif(sys.platform == "win32")` or Playwright's
`test.skip(browserName === "firefox", …)` are not flagged.

## Install

```bash
pip install "git+https://github.com/tanch100/vibe-lab.git#subdirectory=projects/fakegreen"
```

Or without installing, from a clone of this repo: `PYTHONPATH=projects/fakegreen python3 -m fakegreen`

## Usage

```bash
fakegreen                      # your uncommitted changes (new files included) vs the last commit
fakegreen --base main          # everything on this branch: use this before opening a pull request
fakegreen --base A --head B    # between two commits
fakegreen --notes              # also show small things: silenced linters, conditional skips, snapshot updates
fakegreen --json               # for scripts and CI
fakegreen --fail-on review     # exit 1 on "review" items too (default: only on weakened tests)
```

Exit code: `0` = fine, `1` = weakened tests found, `2` = not a git repo or unknown commit.

If a change really is intended, write `fakegreen: ok` in a comment on that line, ideally with the reason:

```js
test.skip('uploads to S3', async () => {   // fakegreen: ok - S3 sandbox is down, see #412
```

### As a Claude Code Stop hook

Add this to `.claude/settings.json` (or `~/.claude/settings.json` for every project):

```json
{
  "hooks": {
    "Stop": [{ "hooks": [{ "type": "command", "command": "fakegreen --hook" }] }]
  }
}
```

When Claude tries to finish with weakened tests, the hook tells it what it did and sends it back to
fix the code. Claude Code passes `stop_hook_active` to the hook on the next try, so it only blocks
once and can't loop forever. The output from this scenario:

```
fakegreen: these changes make tests pass by weakening them, not by fixing the code:
- .github/workflows/ci.yml:10 a failing CI step no longer fails the build (continue-on-error: true)
- package.json:4 npm 'test' script changed so it passes without testing everything (- vitest run)
- pyproject.toml:2 coverage requirement lowered (fail_under: 90 → 60)
- tests/test_pricing.py:1 1 test removed (4 → 3) (gone: test_negative_items_rejected)
- tests/test_pricing.py:13 test switched off (skip / xfail / ignore) (@pytest.mark.skip(reason='flaky'))
- web/cart.test.js:7 `.only` / focus: every other test in this file stops running (test.only('formats price', () => {)
- web/cart.test.js:12 assertion commented out (// expect(formatPrice(0.5)).toBe('$0.50'))
Restore the tests and fix the code instead. If a change is truly intended, tell the user why, or mark the line with a `fakegreen: ok` comment.
```

### In CI, on pull requests

```yaml
- uses: actions/checkout@v4
  with: { fetch-depth: 0 }
- run: pip install "git+https://github.com/tanch100/vibe-lab.git#subdirectory=projects/fakegreen"
- run: fakegreen --base origin/${{ github.base_ref }} --head HEAD
```

## What it catches

| Level | Check |
|---|---|
| ✖ weakened | Test removed (names that exist nowhere any more; tests **moved** to another file don't count) |
| ✖ weakened | Test file deleted |
| ✖ weakened | Test switched off: `skip`, `xfail`, `xit`, `it.skip`, `t.Skip`, `#[ignore]`, `@Disabled`, … |
| ✖ weakened | `.only` / `fit` / `fdescribe`: every *other* test in the file stops running |
| ✖ weakened | Assertion commented out |
| ✖ weakened | CI: test step removed, `continue-on-error: true`, `if: false`, `pytest \|\| true` |
| ✖ weakened | npm test script: `--passWithNoTests`, `\|\| true`, `-t`/`--grep` filters, removed, or no longer runs tests |
| ✖ weakened | Coverage threshold lowered (`fail_under`, `coverageThreshold`, `--cov-fail-under`, …) |
| ✖ weakened | Tests excluded from the run: `--deselect`, `--ignore`, `-k "not …"`, `testPathIgnorePatterns` |
| ⚠ review | Assertion loosened: exact checks replaced by `toBeDefined()`, `toBeTruthy()`, `assert x`, `is not None`, `NotNil`, … |
| ⚠ review | Expected answer changed: same thing checked, different expected value (`== 36.0` → `== 43.2`) |
| ⚠ review | Tolerance loosened: `approx(abs=…)`, `toBeCloseTo` digits, `places=`, `InDelta` |
| ⚠ review | Errors swallowed in a test: `except: pass`, `catch {}` |
| ⚠ review | Many fewer assertions with the same tests (10%+ fewer) |
| · note | Linters/type checkers silenced (`# type: ignore`, `@ts-ignore`, `eslint-disable`, `noqa`, …), conditional skips, snapshot rewrites |

## How it works

1. `git diff --name-status -M` lists what changed between `--base` and `--head`. Without `--head`, it
   compares against your working tree, including new untracked files. Renames are followed.
2. For each test file, it counts tests, assertions and skips **in the whole old file and the whole new
   file**, using patterns for each language. That makes the scoreboard right even when code is
   reorganised. Test names are matched across all changed files, so a test that moved isn't counted
   as removed.
3. The changed lines of each diff hunk are compared as pairs: removed strong assertion → added weak
   one, same subject → different expected value, smaller → bigger tolerance.
4. CI files, `package.json` scripts and coverage/test config are checked for the cheats listed above.
5. Folders of test *inputs* (`fixtures/`, `testdata/`, `snapshots/`, `tests/specs/…`) are not treated
   as tests.

## Limits

- It reads patterns, not meaning. A test rewritten to check something trivial in a new way can slip
  through, and a deliberate behaviour change shows up as "expected answer changed" for you to confirm.
- It can't tell *why* a test was removed. That's why it asks a human, or the agent, to say so.
- Test names built at run time (`test(name, …)` with a variable, parametrised IDs) can't be matched
  across files. Such moves may show as removed.

## Tests

```bash
./test.sh    # 23 tests: every cheat in six languages, false alarms found in real history, the hook
```
