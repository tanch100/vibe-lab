import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from mcpcheck import cli  # noqa: E402
from mcpcheck.client import ServerError, inspect  # noqa: E402
from mcpcheck.config import Server, check_server, expand, load_file, strip_jsonc  # noqa: E402
from mcpcheck.lint import lint, tokens  # noqa: E402

FAKE = os.path.join(HERE, "fixtures", "fake_server.py")
PY = sys.executable
# a fake GitHub token built from pieces so secret scanners don't flag this file
FAKE_GH = "ghp" + "_" + "a1B2c3D4e5" * 4


def rules(issues):
    return sorted({i.rule for i in issues})


def run_cli(*args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = cli.main(list(args))
    return code, buf.getvalue()


def write(folder, rel, data):
    path = os.path.join(folder, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(data if isinstance(data, str) else json.dumps(data))
    return path


def fake_spec(mode):
    return {"command": PY, "args": [FAKE, mode]}


class ClientTests(unittest.TestCase):
    def test_good_server(self):
        res = inspect(PY, [FAKE, "good"], timeout=20)
        self.assertEqual(res["init"]["serverInfo"]["name"], "fake")
        self.assertEqual([t["name"] for t in res["tools"]], ["get_weather", "delete_note"])
        self.assertEqual(len(res["prompts"]), 1)
        self.assertEqual(lint(res), [])

    def test_pagination_and_server_ping(self):
        res = inspect(PY, [FAKE, "paged"], timeout=20)
        self.assertEqual([t["name"] for t in res["tools"]], ["tool_0", "tool_1", "tool_2"])
        self.assertEqual(res["server_requests"], ["ping"])

    def test_crash_reports_stderr(self):
        with self.assertRaises(ServerError) as cm:
            inspect(PY, [FAKE, "crash"], timeout=20)
        self.assertIn("exited (code 3)", str(cm.exception))
        self.assertIn("missing API_KEY", str(cm.exception))

    def test_hang_times_out(self):
        with self.assertRaises(ServerError) as cm:
            inspect(PY, [FAKE, "hang"], timeout=1.5)
        self.assertIn("no answer to `initialize`", str(cm.exception))

    def test_missing_command(self):
        with self.assertRaises(ServerError):
            inspect("definitely-not-a-real-command-xyz", timeout=5)

    def test_env_passed_to_server(self):
        code = "import os,sys; sys.stderr.write(os.environ.get('MCPCHECK_T','unset')); sys.exit(1)"
        with self.assertRaises(ServerError) as cm:
            inspect(PY, ["-c", code], env={"MCPCHECK_T": "hello"}, timeout=10)
        self.assertIn("hello", str(cm.exception))


class LintTests(unittest.TestCase):
    def setUp(self):
        self.res = inspect(PY, [FAKE, "bad"], timeout=20)
        self.issues = lint(self.res)

    def find(self, rule):
        return [i for i in self.issues if i.rule == rule]

    def test_finds_each_problem(self):
        self.assertEqual(rules(self.issues), [
            "annotations", "list-failed", "output-schema", "param-description", "schema-missing", "schema-ref",
            "schema-required", "schema-root", "schema-type", "stdout-noise", "tool-description", "tool-duplicate",
            "tool-name", "tool-name-claude"])

    def test_details(self):
        self.assertIn("'limit'", self.find("schema-required")[0].message)
        self.assertIn("'str'", self.find("schema-type")[0].message)
        self.assertIn("Starting fake server", self.find("stdout-noise")[0].message)
        self.assertEqual(self.find("tool-name-claude")[0].where, "tool 'files.write'")
        self.assertEqual(self.find("annotations")[0].where, "tool 'files.write'")
        self.assertIn("files.write.path", self.find("param-description")[0].message)

    def test_errors_sorted_first(self):
        order = [i.severity for i in self.issues]
        self.assertEqual(order, sorted(order, key=["error", "warning", "info"].index))

    def test_short_but_clear_description_is_fine(self):
        # regression: "Navigate to a URL" and "List Git branches" are real, fine descriptions
        res = {"init": {"protocolVersion": "2025-06-18", "serverInfo": {"name": "x"}}, "tools": [
            {"name": "browser_navigate", "description": "Navigate to a URL",
             "inputSchema": {"type": "object", "properties": {"url": {"type": "string", "description": "URL"}}}},
            {"name": "git_branch", "description": "List Git branches", "inputSchema": {"type": "object"}},
            {"name": "search_docs", "description": "Search docs", "inputSchema": {"type": "object"}},
        ]}
        msgs = [i.where for i in lint(res) if i.rule == "tool-description"]
        self.assertEqual(msgs, ["tool 'search_docs'"])

    def test_valid_complex_schema_has_no_errors(self):
        schema = {"type": "object", "$defs": {"Edit": {"type": "object", "properties": {
            "old": {"type": "string", "description": "old"}}}},
            "properties": {"edits": {"type": "array", "description": "edits", "items": {"$ref": "#/$defs/Edit"}},
                           "mode": {"type": ["string", "null"], "enum": ["a", "b"], "description": "mode"},
                           "opt": {"anyOf": [{"type": "string"}, {"type": "number"}], "description": "o"}},
            "required": ["edits"]}
        res = {"init": {"protocolVersion": "2025-06-18", "serverInfo": {"name": "x"}},
               "tools": [{"name": "apply_edits", "description": "Apply a list of edits to the current document.",
                          "inputSchema": schema}]}
        self.assertEqual(lint(res), [])

    def test_risky_name_with_annotations_is_fine(self):
        res = inspect(PY, [FAKE, "good"], timeout=20)  # delete_note has destructiveHint
        self.assertNotIn("annotations", rules(lint(res)))

    def test_big_tool_and_server_cost(self):
        res = inspect(PY, [FAKE, "big"], timeout=20)
        self.assertIn("tool-cost", rules(lint(res)))
        many = {"init": {"protocolVersion": "2025-06-18", "serverInfo": {"name": "x"}},
                "tools": [{"name": f"t{n}", "description": "Does a thing to the workspace. " * 20,
                           "inputSchema": {"type": "object"}} for n in range(80)]}
        self.assertIn("server-cost", rules(lint(many)))

    def test_tokens_estimate(self):
        self.assertEqual(tokens("x" * 360), 100)
        self.assertEqual(tokens(""), 1)


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def server(self, spec, name="s"):
        s = Server(name, "test", spec)
        check_server(s, env={"SET_VAR": "1"})
        return s

    def test_hardcoded_secret(self):
        s = self.server({"command": PY, "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": FAKE_GH}})
        sec = [i for i in s.issues if i.rule == "secret"]
        self.assertEqual(len(sec), 1)
        self.assertNotIn(FAKE_GH, sec[0].message)  # never print the secret itself
        self.assertIn("ghp_", sec[0].message)

    def test_secret_in_header_and_args(self):
        s = self.server({"type": "http", "url": "https://x.dev/mcp", "headers": {"Authorization": "Bearer " + FAKE_GH}})
        self.assertIn("secret", rules(s.issues))
        s = self.server({"command": PY, "args": ["--token=" + FAKE_GH]})
        self.assertIn("secret", rules(s.issues))

    def test_secret_references_and_placeholders_are_fine(self):
        for value in ["${GITHUB_TOKEN:-}", "${env:SET_VAR}", "<your-token>", "your_api_key_here", "",
                      "sk-...", "Bearer ${SET_VAR}"]:
            s = self.server({"command": PY, "env": {"API_KEY": value}})
            self.assertNotIn("secret", rules(s.issues), value)
        s = self.server({"command": PY, "env": {"LOG_LEVEL": "debug", "AUTH_MODE": "oauth"}})
        self.assertEqual(rules(s.issues), [])

    def test_missing_env_var(self):
        s = self.server({"command": PY, "env": {"K": "${NOT_SET_ANYWHERE_XYZ}"}})
        self.assertEqual(rules(s.issues), ["env-missing"])
        s = self.server({"command": PY, "env": {"K": "${SET_VAR}", "D": "${NOPE_XYZ:-fallback}"},
                         "cwd": "${workspaceFolder}"})
        self.assertEqual(rules(s.issues), [])

    def test_command_problems(self):
        self.assertIn("config-command", rules(self.server({"args": ["x"]}).issues))
        one = self.server({"command": "npx -y some-server"})
        self.assertIn('"args": ["-y", "some-server"]', one.issues[0].fix)
        self.assertIn("config-command", rules(self.server({"command": "not-installed-xyz"}).issues))
        self.assertEqual(rules(self.server({"command": "not-installed-xyz", "disabled": True}).issues), ["disabled"])

    def test_unpinned(self):
        self.assertIn("unpinned", rules(self.server({"command": "npx", "args": ["-y", "@scope/pkg"]}).issues))
        self.assertIn("unpinned", rules(self.server({"command": "npx", "args": ["-y", "pkg@latest"]}).issues))
        self.assertNotIn("unpinned", rules(self.server({"command": "npx", "args": ["-y", "@scope/pkg@1.2.0"]}).issues))
        self.assertIn("unpinned", rules(self.server({"command": "uvx", "args": ["mcp-server-time"]}).issues))
        self.assertNotIn("unpinned", rules(self.server({"command": "uvx", "args": ["mcp-server-time==1.0"]}).issues))

    def test_remote(self):
        self.assertIn("insecure-url", rules(self.server({"type": "http", "url": "http://mcp.example.com"}).issues))
        self.assertEqual(rules(self.server({"type": "http", "url": "http://localhost:3000/mcp"}).issues), [])
        self.assertEqual(rules(self.server({"url": "https://mcp.example.com/mcp"}).issues), [])
        self.assertIn("sse-deprecated", rules(self.server({"type": "sse", "url": "https://x.dev/sse"}).issues))
        self.assertIn("config-url", rules(self.server({"type": "http"}).issues))
        self.assertIn("config-type", rules(self.server({"type": "websocket", "url": "wss://x"}).issues))

    def test_bad_json_and_comments(self):
        p = write(self.tmp, ".mcp.json", '{"mcpServers": {"a": {"command": "x"},}}')
        servers, issues = load_file(p)
        self.assertEqual(rules(issues), ["config-jsonc"])
        self.assertEqual(len(servers), 1)
        p = write(self.tmp, "broken/.mcp.json", '{"mcpServers": {"a": ')
        servers, issues = load_file(p)
        self.assertEqual((servers, rules(issues)), ([], ["config-json"]))

    def test_vscode_allows_comments_and_uses_servers(self):
        p = write(self.tmp, ".vscode/mcp.json", '{\n // c\n "servers": {"a": {"command": "x", "args": ["//not a '
                                                 'comment"]},},\n}')
        servers, issues = load_file(p)
        self.assertEqual(issues, [])
        self.assertEqual(servers[0].args, ["//not a comment"])

    def test_wrong_key_for_client(self):
        p = write(self.tmp, ".cursor/mcp.json", {"servers": {"a": {"command": "x"}}})
        _, issues = load_file(p)  # key inferred from the file name
        self.assertEqual(rules(issues), ["config-key"])
        p = write(self.tmp, ".vscode/mcp.json", {"mcpServers": {"a": {"command": "x"}}})
        _, issues = load_file(p)
        self.assertIn("'servers'", issues[0].message)

    def test_strip_jsonc_keeps_strings(self):
        self.assertEqual(json.loads(strip_jsonc('{"u": "http://x/*y*/", /* c */ "e": "a\\"//b"}')),
                         {"u": "http://x/*y*/", "e": 'a"//b'})

    def test_expand(self):
        self.assertEqual(expand("${A}/${B:-dflt}/${env:A}", env={"A": "1"}), "1/dflt/1")
        self.assertEqual(expand("${workspaceFolder}/x", env={}, root="/r"), "/r/x")


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.old = os.getcwd()
        os.chdir(self.tmp)

    def tearDown(self):
        os.chdir(self.old)

    def test_project_config_end_to_end(self):
        write(self.tmp, ".mcp.json", {"mcpServers": {"good": fake_spec("good"), "bad": fake_spec("bad"),
                                                     "remote": {"type": "http", "url": "https://x.dev/mcp"}}})
        code, out = run_cli("--no-color")
        self.assertEqual(code, 1)
        self.assertIn("good", out)
        self.assertIn("started in", out)
        self.assertIn("remote server: config checked, not connected", out)
        self.assertIn("tool 'search': is listed 2 times", out)
        self.assertIn("3 server(s), 2 started", out)

    def test_tool_clash_between_servers(self):
        write(self.tmp, ".mcp.json", {"mcpServers": {"one": fake_spec("good"), "two": fake_spec("good")}})
        code, out = run_cli("--no-color", "--fail-on", "warning")
        self.assertEqual(code, 1)
        self.assertIn("tool 'get_weather' is offered by one and two", out)
        code, out = run_cli("--no-color")
        self.assertEqual(code, 0)

    def test_json_output(self):
        write(self.tmp, ".mcp.json", {"mcpServers": {"good": fake_spec("good")}})
        code, out = run_cli("--json")
        data = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(data["summary"]["tools"], 2)
        self.assertEqual(data["servers"][0]["server_info"]["name"], "fake")
        self.assertGreater(data["summary"]["context_tokens"], 50)

    def test_no_start(self):
        write(self.tmp, ".mcp.json", {"mcpServers": {"good": fake_spec("good")}})
        code, out = run_cli("--no-start", "--no-color")
        self.assertEqual(code, 0)
        self.assertIn("not started (--no-start)", out)

    def test_run_mode(self):
        code, out = run_cli("run", "--no-color", "--tools", "--", PY, FAKE, "good")
        self.assertEqual(code, 0)
        self.assertIn("fake_server", out)       # named after the script, not "python"
        self.assertIn("get_weather", out)       # --tools lists them
        code, _ = run_cli("run")
        self.assertEqual(code, 2)

    def test_crash_in_config(self):
        write(self.tmp, ".mcp.json", {"mcpServers": {"c": fake_spec("crash")}})
        code, out = run_cli("--no-color")
        self.assertEqual(code, 1)
        self.assertIn("didn't start", out)

    def test_no_config(self):
        code, out = run_cli("--no-color")
        self.assertEqual(code, 0)
        self.assertIn("No MCP config found", out)

    def test_totals_are_per_file(self):
        write(self.tmp, ".mcp.json", {"mcpServers": {"a": fake_spec("good")}})
        write(self.tmp, ".cursor/mcp.json", {"mcpServers": {"a": fake_spec("good")}})
        code, out = run_cli("--json")
        data = json.loads(out)
        per_file = [f["context_tokens"] for f in data["files"]]
        self.assertEqual(per_file[0], per_file[1])
        self.assertEqual(data["summary"]["context_tokens"], per_file[0])  # not the sum of both apps

    def test_missing_path(self):
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            code, _ = run_cli("nope-folder")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
