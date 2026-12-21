import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from agentmd.checks import run
from agentmd.cli import main
from agentmd.discover import find_instruction_files
from agentmd.sync import MARK, apply, plan

HERE = os.path.dirname(os.path.abspath(__file__))
DEMO = os.path.join(HERE, "..", "examples", "demo-repo")

PKG = json.dumps({
    "name": "app", "packageManager": "pnpm@9.0.0",
    "scripts": {"dev": "vite", "build": "vite build", "test:unit": "vitest", "lint": "eslint ."},
    "devDependencies": {"vitest": "1", "eslint": "1"},
})


def make(files, git=False):
    d = tempfile.mkdtemp()
    for rel, content in files.items():
        p = os.path.join(d, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="") as fh:
            fh.write(content)
    if git and shutil.which("git"):
        subprocess.run(["git", "init", "-q", d], check=True)
    return d


def found(files, git=False):
    return [(i.rule, i.severity) for i in run(make(files, git)).issues]


def rules(files, git=False):
    return [r for r, _ in found(files, git)]


def agents(body, **extra):
    files = {"package.json": PKG, "pnpm-lock.yaml": "", "AGENTS.md": body}
    files.update(extra)
    return files


class Discover(unittest.TestCase):
    def test_finds_every_kind(self):
        d = make({"AGENTS.md": "a", "CLAUDE.md": "b", "GEMINI.md": "c", ".cursorrules": "d",
                  ".cursor/rules/x.mdc": "e", ".github/copilot-instructions.md": "f",
                  ".github/instructions/py.instructions.md": "g", "pkg/AGENTS.md": "h",
                  "node_modules/x/AGENTS.md": "skip", "README.md": "no"})
        kinds = dict(find_instruction_files(d))
        self.assertEqual(kinds["CLAUDE.md"], "claude")
        self.assertEqual(kinds[".cursor/rules/x.mdc"], "cursor")
        self.assertEqual(kinds[".github/copilot-instructions.md"], "copilot")
        self.assertEqual(kinds[".github/instructions/py.instructions.md"], "copilot")
        self.assertIn("pkg/AGENTS.md", kinds)
        self.assertNotIn("node_modules/x/AGENTS.md", kinds)
        self.assertNotIn("README.md", kinds)


class Scripts(unittest.TestCase):
    def test_existing_scripts_and_builtins_ok(self):
        body = ("```bash\npnpm install\npnpm dev\npnpm run build\npnpm lint\npnpm vitest\npnpm add -D x\n"
                "pnpm exec tsc\npnpm dlx create-thing\nnpm install -g pnpm\n```\n")
        self.assertEqual(rules(agents(body)), [])

    def test_missing_scripts(self):
        r = found(agents("Run `pnpm run test:e2e` and `pnpm test` and `pnpm typecheck`."))
        self.assertIn(("missing-script", "error"), r)        # explicit run / test
        self.assertIn(("missing-script", "warning"), r)      # shorthand could be a binary
        self.assertEqual(len([x for x in r if x[0] == "missing-script"]), 3)

    def test_did_you_mean(self):
        rep = run(make(agents("Run `pnpm run test:unti`.")))
        self.assertIn("test:unit", rep.issues[0].message)

    def test_cd_and_filter_and_dir(self):
        sub = json.dumps({"name": "@app/web", "scripts": {"e2e": "playwright test"}})
        files = agents("```bash\ncd packages/web && pnpm run e2e\npnpm --filter @app/web run e2e\n"
                       "pnpm -C packages/web run e2e\npnpm --filter './packages/*' run nope\n```\n"
                       "Then `pnpm -r run e2e`.\n", **{"packages/web/package.json": sub})
        self.assertEqual(rules(files), [])

    def test_cd_persists_within_a_code_block(self):
        sub = json.dumps({"name": "web", "scripts": {"e2e": "x"}})
        self.assertEqual(rules(agents("```bash\ncd packages/web\npnpm run e2e\n```\n",
                                      **{"packages/web/package.json": sub})), [])

    def test_script_only_in_a_sub_package_is_info(self):
        sub = json.dumps({"name": "web", "scripts": {"e2e": "x"}})
        self.assertEqual(found(agents("Run `pnpm run e2e`.", **{"packages/web/package.json": sub})),
                         [("script-elsewhere", "info")])

    def test_npm_and_yarn(self):
        files = {"package.json": json.dumps({"scripts": {"build": "x"}}), "package-lock.json": "{}",
                 "AGENTS.md": "Run `npm run build`, `npm test`, `npm ci`, `npm start`."}
        r = rules(files)
        self.assertEqual(r.count("missing-script"), 2)   # test, start
        yarn = {"package.json": json.dumps({"scripts": {"build": "x"}}), "yarn.lock": "",
                "AGENTS.md": "Run `yarn build`, `yarn install`, `yarn add x`, `yarn deploy`."}
        self.assertEqual(rules(yarn), ["missing-script"])

    def test_wrong_package_manager(self):
        r = rules(agents("Run `npm run build` then `yarn lint`."))
        self.assertEqual(r.count("wrong-package-manager"), 2)
        self.assertNotIn("wrong-package-manager", rules(agents("Install with `npm i -g pnpm`.")))

    def test_no_package_json_no_noise(self):
        self.assertEqual(rules({"AGENTS.md": "Run `npm run build`."}), [])


class MakeJustFiles(unittest.TestCase):
    def test_make_targets(self):
        files = {"Makefile": ".PHONY: test\ntest:\n\tpytest\nbuild: deps\n\tgo build\n%.o: %.c\n\tcc\n",
                 "AGENTS.md": "```sh\nmake test\nmake build\nmake foo.o\nmake deploy\nmake -C . test\n```\n"}
        r = run(make(files)).issues
        self.assertEqual([i.rule for i in r], ["missing-make-target"])
        self.assertIn("deploy", r[0].message)

    def test_make_with_include_is_not_checked(self):
        files = {"Makefile": "include common.mk\ntest:\n\tx\n", "AGENTS.md": "Run `make lint`."}
        self.assertEqual(rules(files), [])

    def test_no_makefile(self):
        self.assertEqual(rules({"AGENTS.md": "Run `make test`."}), ["missing-makefile"])

    def test_nested_file_falls_back_to_root(self):
        files = {"Makefile": "docs:\n\tx\n", "docs/AGENTS.md": "Run `make docs`."}
        self.assertEqual(rules(files), [])

    def test_just(self):
        files = {"justfile": "default:\n  just --list\ntest *args:\n  cargo test {{args}}\nalias t := test\n",
                 "AGENTS.md": "Run `just test`, `just t` and `just lint`."}
        r = run(make(files)).issues
        self.assertEqual([i.rule for i in r], ["missing-just-recipe"])
        self.assertIn("lint", r[0].message)

    def test_script_files(self):
        files = {"scripts/ok.sh": "echo", "tools/gen.py": "print()",
                 "AGENTS.md": "```bash\nbash scripts/ok.sh\n./scripts/missing.sh\npython tools/gen.py\n"
                              "python -m pytest tests/\nnode scripts/build.mjs\nuv run python tools/gen.py\n```\n"}
        r = rules(files)
        self.assertEqual(r.count("missing-script-file"), 2)


class Paths(unittest.TestCase):
    def test_paths(self):
        files = {"src/api/routes.ts": "", "docs/a.md": "",
                 "AGENTS.md": "See `src/api/routes.ts:12`, `src/api/`, [a](docs/a.md#intro), "
                              "`src/api/old.ts`, [b](docs/b.md), `tests/test_x.py::test_y`, `react/jsx-runtime`, "
                              "`config.ts`, `src/<name>.ts`, https://example.com/x.md, `node:fs`."}
        r = found(files)
        self.assertIn(("missing-path", "warning"), r)   # src/api/old.ts
        self.assertIn(("broken-link", "error"), r)      # docs/b.md
        self.assertEqual(len(r), 2)

    def test_code_blocks_and_quotes_are_not_paths(self):
        files = {"src/x.ts": "", "AGENTS.md": "```ts\nimport x from 'src/nope.ts'\n```\n> e.g. `src/example.ts`\n"}
        self.assertEqual(rules(files), [])

    def test_moved_file_hint(self):
        files = {"tests/unit/test_a.py": "", "AGENTS.md": "Look at `tests/test_a.py`."}
        msg = run(make(files)).issues[0].message
        self.assertIn("tests/unit/test_a.py", msg)

    def test_gitignored_paths_are_fine(self):
        if not shutil.which("git"):
            self.skipTest("git not installed")
        files = {".gitignore": "dist/\n", "src/a.ts": "", "AGENTS.md": "Output goes to `dist/index.js` from `src/a.ts`."}
        self.assertEqual(rules(files, git=True), [])
        self.assertEqual(rules(files, git=False), [])  # simple .gitignore reader without git

    def test_nested_file_paths_resolve_from_its_folder_or_root(self):
        files = {"pkg/src/a.ts": "", "pkg/AGENTS.md": "Edit `src/a.ts` or `pkg/src/a.ts`."}
        self.assertEqual(rules(files), [])


class ClaudeSpecific(unittest.TestCase):
    def test_imports(self):
        files = {"AGENTS.md": "x", "docs/style.md": "y",
                 "CLAUDE.md": "@AGENTS.md\nSee @docs/style.md and @docs/missing.md. Ask @alice. Uses @types/node."}
        r = run(make(files)).issues
        self.assertEqual([i.rule for i in r], ["missing-import"])
        self.assertIn("docs/missing.md", r[0].message)

    def test_too_big_counts_imports(self):
        files = {"AGENTS.md": "x" * 30000, "CLAUDE.md": "@AGENTS.md\n" + "y" * 15000}
        self.assertIn("too-big", rules(files))

    def test_symlinked_claude_md_checked_once(self):
        d = make({"AGENTS.md": "Run `make nope`.", "Makefile": "a:\n\tx\n"})
        try:
            os.symlink("AGENTS.md", os.path.join(d, "CLAUDE.md"))
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not available")
        self.assertEqual([i.rule for i in run(d).issues], ["missing-make-target"])


class Drift(unittest.TestCase):
    BASE = "# App\n\n- Use pnpm.\n- Write tests with vitest.\n- Keep functions small.\n- No default exports.\n"

    def test_drifted_copies(self):
        r = rules({"AGENTS.md": self.BASE + "- New rule.\n", "CLAUDE.md": self.BASE})
        self.assertIn("drift", r)

    def test_identical_copies_are_info(self):
        self.assertEqual(found({"AGENTS.md": self.BASE, "CLAUDE.md": self.BASE}), [("duplicate", "info")])

    def test_import_is_not_drift(self):
        self.assertEqual(rules({"AGENTS.md": self.BASE, "CLAUDE.md": "@AGENTS.md\n\n- Claude-only tip.\n"}), [])

    def test_unrelated_files_not_drift(self):
        self.assertEqual(rules({"AGENTS.md": self.BASE, "CLAUDE.md": "# Claude notes\nUse plan mode for big tasks.\n"}), [])


class OtherChecks(unittest.TestCase):
    def test_mdc_frontmatter(self):
        self.assertIn("mdc-frontmatter", rules({".cursor/rules/a.mdc": "Use tabs."}))
        self.assertIn("mdc-frontmatter", rules({".cursor/rules/a.mdc": "---\nfoo: 1\n---\nUse tabs."}))
        self.assertEqual(rules({".cursor/rules/a.mdc": "---\ndescription: x\nglobs: \"*.ts\"\n---\nUse tabs."}), [])

    def test_secret(self):
        fake = "ghp_" + "a" * 36
        self.assertIn("secret", rules({"AGENTS.md": f"token: {fake}"}))

    def test_empty(self):
        self.assertEqual(rules({"AGENTS.md": "  \n"}), ["empty"])


class Sync(unittest.TestCase):
    def test_full_cycle(self):
        d = make({"AGENTS.md": "# My app\n\nUse pnpm.\n", "CLAUDE.md": "hand written\n"})
        src = os.path.join(d, "AGENTS.md")
        st = {os.path.relpath(p, d).replace(os.sep, "/"): s for p, _, s in plan(src)}
        self.assertEqual(st, {"CLAUDE.md": "handwritten", "GEMINI.md": "create",
                              ".github/copilot-instructions.md": "create", ".cursor/rules/agents.mdc": "create"})
        apply(plan(src))
        with open(os.path.join(d, "CLAUDE.md")) as fh:
            self.assertEqual(fh.read(), "hand written\n")  # untouched without force
        apply(plan(src), force=True)
        with open(os.path.join(d, "CLAUDE.md")) as fh:
            self.assertIn("@AGENTS.md", fh.read())
        with open(os.path.join(d, ".cursor/rules/agents.mdc")) as fh:
            mdc = fh.read()
        self.assertTrue(mdc.startswith('---\ndescription: "My app"\nalwaysApply: true\n---'))
        self.assertIn("Use pnpm.", mdc)
        self.assertTrue(all(s == "ok" for _, _, s in plan(src)))
        with open(src, "a") as fh:
            fh.write("New rule.\n")
        self.assertEqual({s for _, _, s in plan(src)}, {"ok", "update"})  # CLAUDE.md import stays ok

    def test_existing_import_counts_as_synced(self):
        d = make({"AGENTS.md": "x", "CLAUDE.md": "@AGENTS.md\n\nExtra Claude tips.\n"})
        st = {os.path.basename(p): s for p, _, s in plan(os.path.join(d, "AGENTS.md"), ["claude"])}
        self.assertEqual(st, {"CLAUDE.md": "ok"})

    def test_generated_files_not_double_reported_and_stale_flagged(self):
        d = make({"AGENTS.md": "Run `make nope`.", "Makefile": "a:\n\tx\n"})
        apply(plan(os.path.join(d, "AGENTS.md")))
        self.assertEqual([i.rule for i in run(d).issues], ["missing-make-target"])
        with open(os.path.join(d, "AGENTS.md"), "a") as fh:
            fh.write("\nMore.\n")
        r = [i.rule for i in run(d).issues]
        self.assertEqual(r.count("generated-stale"), 3)  # gemini, copilot, cursor; CLAUDE.md imports


class Cli(unittest.TestCase):
    def run_cli(self, *args, cwd=None):
        out, err = io.StringIO(), io.StringIO()
        old = os.getcwd()
        try:
            if cwd:
                os.chdir(cwd)
            with redirect_stdout(out), redirect_stderr(err):
                code = main(list(args))
        finally:
            os.chdir(old)
        return code, out.getvalue(), err.getvalue()

    def test_demo(self):
        code, out, _ = self.run_cli(DEMO, "--no-color")
        self.assertEqual(code, 1)
        for rule in ("missing-script", "missing-make-target", "missing-script-file", "broken-link", "drift",
                     "wrong-package-manager", "mdc-frontmatter", "missing-path"):
            self.assertIn(f"[{rule}]", out)
        self.assertNotIn("dist/", out)

    def test_json_and_fail_on(self):
        code, out, _ = self.run_cli("check", DEMO, "--json", "--fail-on", "never")
        self.assertEqual(code, 0)
        self.assertGreaterEqual(len(json.loads(out)["issues"]), 8)

    def test_sync_cli(self):
        d = make({"AGENTS.md": "# A\n"})
        self.assertEqual(self.run_cli("sync", "--check", cwd=d)[0], 1)
        self.assertEqual(self.run_cli("sync", cwd=d)[0], 0)
        self.assertEqual(self.run_cli("sync", "--check", cwd=d)[0], 0)
        self.assertEqual(self.run_cli("sync", "--to", "claude,nope", cwd=d)[0], 2)
        self.assertEqual(self.run_cli("sync", "--from", "MISSING.md", cwd=d)[0], 2)

    def test_list_and_empty_repo(self):
        code, out, _ = self.run_cli("list", DEMO)
        self.assertIn("CLAUDE.md", out)
        code, out, _ = self.run_cli(tempfile.mkdtemp())
        self.assertEqual(code, 0)
        self.assertIn("No agent instruction files", out)
        self.assertEqual(self.run_cli("/no/such/dir")[0], 2)


if __name__ == "__main__":
    unittest.main()
