import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from skillcheck.checks import check_collection, check_skill, find_skills, keywords
from skillcheck.cli import main
from skillcheck.frontmatter import parse, split
from skillcheck.match import rank

HERE = os.path.dirname(os.path.abspath(__file__))
EXAMPLES = os.path.join(HERE, "..", "examples", "skills")

GOOD_DESC = ("Extracts text and tables from PDF files and fills PDF forms. "
             "Use when the user mentions PDFs, forms or document extraction.")


def make(files):
    d = tempfile.mkdtemp()
    for rel, content in files.items():
        p = os.path.join(d, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="") as fh:
            fh.write(content)
    return d


def skill(name="pdf-tools", desc=GOOD_DESC, body="# Steps\n\nDo the thing.\n", extra="", files=None, folder=None):
    folder = folder or name
    fm = f"---\nname: {name}\ndescription: {desc}\n{extra}---\n{body}"
    tree = {f"{folder}/SKILL.md": fm}
    for rel, c in (files or {}).items():
        tree[f"{folder}/{rel}"] = c
    root = make(tree)
    return check_skill(os.path.join(root, folder, "SKILL.md"), root)


def rules(sk, severity=None):
    return [i.rule for i in sk.issues if severity is None or i.severity == severity]


class Frontmatter(unittest.TestCase):
    CASES = [
        'name: a\ndescription: plain text here',
        'name: a\ndescription: "quoted: with colon and \\"escapes\\""',
        "name: a\ndescription: 'single ''quoted'' text'",
        'name: a\ndescription: >\n  folded text\n  over lines\n\n  new para',
        'name: a\ndescription: |\n  literal\n  lines',
        'name: a\ndescription: >-\n  stripped fold',
        'name: a\ndescription: plain that\n  continues here',
        'name: a\nmetadata:\n  author: x\n  version: "1.0"\ndescription: after nested',
        'name: a\ntags: [a, b]\ndescription: flow before',
        'name: a\ndescription: has a # hash',
        'name: a\ndescription: bad: colon',
        'name: a\ndescription: "never closed',
        'name: a\nname: b\ndescription: dup',
        'name: a\ndescription: value  # trailing comment',
        'name: a\ndescription: *star',
    ]

    def test_agrees_with_pyyaml(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not installed")
        for text in self.CASES:
            with self.subTest(text=text):
                fields, problems = parse(text.split("\n"))
                try:
                    data = yaml.safe_load(text)
                    yaml_ok = True
                except yaml.YAMLError:
                    yaml_ok = False
                if "never closed" in text or "bad: colon" in text or "*star" in text:
                    self.assertFalse(yaml_ok)
                    self.assertTrue(problems)
                    continue
                if "# trailing" in text:
                    self.assertEqual(data["description"], "value")
                    self.assertEqual(fields["description"].value, "value")
                    self.assertTrue(problems)  # reported as a warning by the checker
                    continue
                if "# hash" in text:  # valid YAML, but silently truncated: we warn
                    self.assertEqual(data["description"], "has a")
                    self.assertTrue(problems)
                    continue
                if "name: b" in text:  # PyYAML silently keeps the last; we flag it
                    self.assertTrue(any("duplicate" in p[1] for p in problems))
                    continue
                self.assertTrue(yaml_ok)
                self.assertEqual(problems, [])
                self.assertEqual(" ".join(fields["description"].value.split()),
                                 " ".join(str(data["description"]).split()))

    def test_split(self):
        fm, body, line = split("---\nname: a\n---\nhello")
        self.assertEqual(fm, ["name: a"])
        self.assertEqual(body, "hello")
        self.assertEqual(line, 4)
        self.assertIsNone(split("no frontmatter")[0])
        self.assertEqual(split("\ufeff---\nname: a\n---\n")[0], ["name: a"])


class SingleSkill(unittest.TestCase):
    def test_good_skill_is_clean(self):
        sk = skill(files={"references/FORMS.md": "# Forms"},
                   body="See [forms](references/FORMS.md).\n")
        self.assertEqual(sk.issues, [])

    def test_name_rules(self):
        self.assertIn("name-format", rules(skill(name="PDF_Tools")))
        self.assertIn("name-format", rules(skill(name="pdf--tools")))
        self.assertIn("name-format", rules(skill(name="-pdf")))
        self.assertIn("name-length", rules(skill(name="a" * 65)))
        self.assertIn("name-folder", rules(skill(name="pdf-tools", folder="pdf")))
        self.assertIn("name-reserved", rules(skill(name="claude-helper")))
        root = make({"x/SKILL.md": f"---\ndescription: {GOOD_DESC}\n---\nbody"})
        self.assertIn("name-missing", rules(check_skill(os.path.join(root, "x/SKILL.md"), root)))

    def test_description_rules(self):
        self.assertIn("description-length", rules(skill(desc="Use when x. " + "a" * 1100)))
        self.assertIn("description-short", rules(skill(desc="Helps with PDFs.")))
        self.assertIn("description-no-when",
                      rules(skill(desc="Extracts text and tables from PDF files, and fills PDF forms quickly.")))
        self.assertNotIn("description-no-when", rules(skill(
            desc="Extracts text and tables from PDF files, and fills PDF forms quickly.",
            extra="when_to_use: fill a pdf form\n")))
        self.assertIn("description-xml", rules(skill(desc='"Use when <b>bold</b> PDFs are involved in any way."')))
        self.assertIn("description-person", rules(skill(desc="I can extract PDF text. Use when the user has PDFs.")))

    def test_trigger_phrases_recognised(self):
        for d in ["Use before UI-related work to pick the right components and tokens.",
                  "Builds charts. Trigger on: chart, graph, plot requests from the user.",
                  "Builds charts from data whenever the user asks for a visual of numbers."]:
            with self.subTest(d=d):
                self.assertNotIn("description-no-when", rules(skill(desc=d)))

    def test_yaml_problems_are_errors(self):
        sk = skill(desc="Writes reports: weekly and monthly. Use when asked for a report.")
        self.assertIn("yaml", rules(sk, "error"))

    def test_hash_in_description_is_warning(self):
        sk = skill(desc="Converts C# code to Python. Use when the user has C# files.")
        self.assertNotIn("yaml-comment", rules(sk))  # '#' without a space before it is fine
        sk = skill(desc="Use when the user asks for issue tracking #bugs and more")
        self.assertIn("yaml-comment", rules(sk, "warning"))

    def test_no_frontmatter(self):
        root = make({"a/SKILL.md": "# Just markdown\n"})
        self.assertIn("no-frontmatter", rules(check_skill(os.path.join(root, "a/SKILL.md"), root)))

    def test_body_rules(self):
        self.assertIn("body-empty", rules(skill(body="")))
        self.assertIn("body-long", rules(skill(body="line\n" * 600)))
        self.assertIn("body-tokens", rules(skill(body="word " * 5000)))

    def test_broken_and_valid_refs(self):
        sk = skill(body="Read [guide](references/GUIDE.md) and run `scripts/run.py`.\n"
                        "Also scripts/missing.sh here.\n", files={"scripts/run.py": "print(1)\n"})
        msgs = [i.message for i in sk.issues if i.rule == "broken-ref"]
        self.assertEqual(len(msgs), 2)
        self.assertTrue(any("GUIDE.md" in m for m in msgs))
        self.assertTrue(any("missing.sh" in m for m in msgs))

    def test_refs_ignored_in_code_quotes_urls_placeholders(self):
        body = ("```\nsee scripts/example.py and [x](references/nope.md)\n```\n"
                "> Template: [Title](URL)\n"
                "Visit [site](https://example.com/a.md) or [anchor](#top) or [p](<your-file>.md).\n"
                "Write to `references/{name}.md`.\n")
        self.assertNotIn("broken-ref", rules(skill(body=body)))

    def test_ref_found_elsewhere_in_skill_is_info(self):
        sk = skill(body="Uses `lib/helper.js`.\n", files={"assets/lib/helper.js": "1;\n"})
        self.assertIn("ref-moved", rules(sk, "info"))
        self.assertNotIn("broken-ref", rules(sk))

    def test_ref_in_sibling_skill_is_named(self):
        root = make({
            "a/SKILL.md": f"---\nname: a\ndescription: {GOOD_DESC}\n---\nRead `references/shared.md`.\n",
            "b/SKILL.md": f"---\nname: b\ndescription: {GOOD_DESC}\n---\nhi\n",
            "b/references/shared.md": "# shared",
        })
        sk = check_skill(os.path.join(root, "a/SKILL.md"), root)
        msg = next(i.message for i in sk.issues if i.rule == "broken-ref")
        self.assertIn("b/references/shared.md", msg)

    def test_outside_and_windows_refs(self):
        self.assertIn("windows-path", rules(skill(body="Run [it](scripts\\run.py).\n")))
        root = make({
            "a/SKILL.md": f"---\nname: a\ndescription: {GOOD_DESC}\n---\nSee [b](../b/SKILL.md).\n",
            "b/SKILL.md": f"---\nname: b\ndescription: {GOOD_DESC}\n---\nhi\n",
        })
        self.assertIn("outside-ref", rules(check_skill(os.path.join(root, "a/SKILL.md"), root)))

    def test_deep_ref_chain(self):
        sk = skill(body="See [a](references/a.md).\n",
                   files={"references/a.md": "See [b](b.md).", "references/b.md": "# B"})
        self.assertIn("deep-ref", rules(sk, "info"))

    def test_script_syntax(self):
        sk = skill(files={"scripts/bad.py": "def f(:\n", "scripts/good.py": "print('ok')\n"})
        errs = [i.message for i in sk.issues if i.rule == "script-syntax"]
        self.assertEqual(len(errs), 1)
        self.assertIn("bad.py", errs[0])

    def test_shell_syntax(self):
        import shutil
        if not shutil.which("bash"):
            self.skipTest("bash not available")
        sk = skill(files={"scripts/bad.sh": "if then fi (\n", "scripts/ok.sh": "echo ok\n"})
        self.assertEqual(len([i for i in sk.issues if i.rule == "script-syntax"]), 1)

    def test_secrets_and_env(self):
        fake = "sk-ant-" + "api03-" + "x" * 30
        sk = skill(files={"scripts/cfg.py": f'KEY = "{fake}"\n', ".env": "A=1\n", ".env.example": "A=\n"})
        self.assertIn("secret", rules(sk, "error"))
        self.assertEqual(rules(sk).count("env-file"), 1)

    def test_unknown_field_is_info_and_client_fields_ok(self):
        sk = skill(extra="argument-hint: \"[file]\"\nwhen_to_use: pdf stuff\ncolour: blue\n")
        self.assertEqual([i.rule for i in sk.issues], ["unknown-field"])
        self.assertEqual(sk.issues[0].severity, "info")

    def test_crlf_line_endings(self):
        root = make({"pdf-tools/SKILL.md": f"---\r\nname: pdf-tools\r\ndescription: {GOOD_DESC}\r\n---\r\nBody\r\n"})
        self.assertEqual(check_skill(os.path.join(root, "pdf-tools/SKILL.md"), root).issues, [])


class Collection(unittest.TestCase):
    def test_examples_folder(self):
        skills = [check_skill(f, EXAMPLES) for f in find_skills(EXAMPLES)]
        check_collection(skills)
        by = {s.name: rules(s) for s in skills}
        self.assertEqual(by["chart-maker"], [])
        self.assertIn("overlap", by["chart-helper"])
        self.assertIn("script-syntax", by["pdf-tools"])
        self.assertIn("broken-ref", by["pdf-tools"])
        self.assertIn("name-format", by["Report_Writer"])

    def test_duplicate_names(self):
        root = make({f"{d}/SKILL.md": f"---\nname: same\ndescription: {GOOD_DESC}\n---\nx\n" for d in ("a", "b")})
        skills = [check_skill(f, root) for f in find_skills(root)]
        check_collection(skills)
        self.assertTrue(all("duplicate-name" in rules(s) for s in skills))

    def test_distinct_skills_do_not_overlap(self):
        root = make({
            "pdf/SKILL.md": f"---\nname: pdf\ndescription: {GOOD_DESC}\n---\nx\n",
            "git/SKILL.md": "---\nname: git\ndescription: Writes clear git commit messages from staged diffs. "
                            "Use when the user asks to commit or describe changes.\n---\nx\n",
        })
        skills = [check_skill(f, root) for f in find_skills(root)]
        check_collection(skills)
        self.assertFalse(any("overlap" in rules(s) for s in skills))

    def test_keywords_stemming(self):
        self.assertEqual(keywords("charts charting images"), {"chart", "image"})


class Match(unittest.TestCase):
    def test_rank(self):
        skills = [check_skill(f, EXAMPLES) for f in find_skills(EXAMPLES)]
        top = rank(skills, "make a pie chart from my spreadsheet", 3)
        self.assertIn(top[0][1].name, ("chart-maker", "chart-helper"))
        self.assertEqual(rank(skills, "pdf form", 1)[0][1].name, "pdf-tools")
        self.assertEqual(rank(skills, "the and of", 3), [])


class Cli(unittest.TestCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_text_and_exit_codes(self):
        code, out, _ = self.run_cli(EXAMPLES, "--no-color")
        self.assertEqual(code, 1)
        self.assertIn("4 skills checked", out)
        self.assertEqual(self.run_cli(EXAMPLES, "--fail-on", "never")[0], 0)
        good = os.path.join(EXAMPLES, "chart-maker")
        self.assertEqual(self.run_cli(good, "--fail-on", "warning")[0], 0)

    def test_single_file_path(self):
        code, out, _ = self.run_cli(os.path.join(EXAMPLES, "chart-maker", "SKILL.md"), "--no-color")
        self.assertEqual(code, 0)
        self.assertIn("1 skill checked", out)

    def test_json(self):
        _, out, _ = self.run_cli(EXAMPLES, "--json")
        data = json.loads(out)
        self.assertEqual(len(data), 4)
        self.assertTrue(all("issues" in d for d in data))

    def test_prompt(self):
        _, out, _ = self.run_cli(EXAMPLES, "--prompt")
        self.assertIn("## Problems", out)
        self.assertIn("pdf-tools/scripts/extract.py", out)

    def test_match_cli(self):
        code, out, _ = self.run_cli("match", "fill a pdf form", EXAMPLES)
        self.assertEqual(code, 0)
        self.assertIn("pdf-tools", out.splitlines()[2])
        _, out, _ = self.run_cli("match", "fill a pdf form", EXAMPLES, "--json")
        self.assertEqual(json.loads(out)[0]["name"], "pdf-tools")

    def test_errors(self):
        self.assertEqual(self.run_cli("/no/such/path")[0], 2)
        self.assertEqual(self.run_cli(tempfile.mkdtemp())[0], 2)


if __name__ == "__main__":
    unittest.main()
