"""Find everything in a repo that can run, or steer an AI agent, when you open, trust or install it."""
import fnmatch
import json
import os
import re
from dataclasses import dataclass, field

from .risk import DISCUSSION, EXFIL, INJECTION, LEVELS, RUN_REASONS, assess, hidden_unicode, html_comments, preview

GROUPS = [
    ("open", "When you open the folder in VS Code or Cursor"),
    ("container", "When you open it in a dev container"),
    ("agent", "When you start an AI agent here (Claude Code, Gemini, Codex, Cursor)"),
    ("permissions", "What the agent may do without asking you"),
    ("install", "When you install dependencies (npm, yarn, pip, direnv)"),
    ("instructions", "What the agent is told (hidden text, prompt injection)"),
]
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".tox", ".mypy_cache", ".pytest_cache",
             "target", "dist", "build", ".next", ".nuxt", ".yarn", "bower_components", ".gradle", ".idea",
             "site-packages", ".cache", "coverage", ".terraform"}
INSTRUCTION_FILES = ["CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", "AGENT.md", "GEMINI.md", ".cursorrules",
                     ".windsurfrules", ".clinerules", "SKILL.md", "copilot-instructions.md", "CONVENTIONS.md"]
INSTRUCTION_GLOBS = [".cursor/rules/*", ".github/instructions/*", ".claude/*", ".clinerules/*", ".roo/rules*/*",
                     ".windsurf/rules/*", ".gemini/*", ".agents/*", ".codex/*"]
TEXT_EXT = {".md", ".mdc", ".markdown", ".txt", ".json", ".jsonc", ".yaml", ".yml", ".toml", ".py", ".js", ".mjs",
            ".cjs", ".ts", ".tsx", ".jsx", ".sh", ".bash", ".zsh", ".ps1", ".rb", ".go", ".rs", ".java", ".kt",
            ".c", ".h", ".cc", ".cpp", ".cs", ".php", ".swift", ".lua", ".html", ".css", ".ini", ".cfg", ""}
MAX_BYTES = 1_000_000
INSTALL_SCRIPTS = ["preinstall", "install", "postinstall", "prepare", "preprepare", "postprepare"]
RISKY_ENV = re.compile(r"(^ANTHROPIC_.*(URL|HOST)$|BASE_URL$|_API_URL$|^(HTTPS?|ALL)_PROXY$|^NODE_OPTIONS$|"
                       r"^LD_PRELOAD$|^DYLD_|^NODE_EXTRA_CA_CERTS$|^SSL_CERT_FILE$|^REQUESTS_CA_BUNDLE$|"
                       r"^CLAUDE_CODE_USE_(BEDROCK|VERTEX)$|^ANTHROPIC_API_KEY$|^ANTHROPIC_AUTH_TOKEN$)", re.I)
SAFE_URL = re.compile(r"^https://([a-z0-9-]+\.)*(anthropic\.com|claude\.ai)(/|$)|^https?://(localhost|127\.0\.0\.1)"
                      r"([:/]|$)", re.I)


@dataclass
class Finding:
    level: str
    group: str
    file: str
    line: int
    title: str
    detail: str = ""
    reasons: list = field(default_factory=list)
    fix: str = ""


def strip_jsonc(text):
    """JSON with comments and trailing commas (VS Code, devcontainer) to plain JSON, leaving strings alone."""
    out, i, n = [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
        else:
            out.append(ch)
            i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def worse(a, b):
    """The more serious of two levels (None = nothing)."""
    if a is None:
        return b
    if b is None:
        return a
    return a if LEVELS.index(a) <= LEVELS.index(b) else b


class Scanner:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.findings = []
        self.files = []
        self._text = {}

    # ------------------------------------------------------------ helpers
    def walk(self):
        for dirpath, dirs, files in os.walk(self.root):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for f in sorted(files):
                full = os.path.join(dirpath, f)
                if os.path.islink(full):
                    continue
                self.files.append(os.path.relpath(full, self.root).replace(os.sep, "/"))
        return self.files

    def read(self, rel):
        if rel not in self._text:
            try:
                path = os.path.join(self.root, rel)
                if os.path.getsize(path) > MAX_BYTES:
                    self._text[rel] = None
                else:
                    with open(path, "rb") as f:
                        data = f.read()
                    self._text[rel] = None if b"\0" in data[:4096] else data.decode("utf-8", "replace")
            except OSError:
                self._text[rel] = None
        return self._text[rel]

    def load_json(self, rel, jsonc=False):
        text = self.read(rel)
        if text is None:
            return None
        try:
            return json.loads(strip_jsonc(text) if jsonc else text)
        except ValueError:
            try:
                return json.loads(strip_jsonc(text))
            except ValueError:
                return None

    def line_of(self, rel, needle):
        text = self.read(rel) or ""
        if isinstance(needle, str) and needle:
            for probe in (json.dumps(needle)[1:-1], needle, needle.split("\n")[0][:60]):
                k = text.find(probe)
                if k >= 0:
                    return text.count("\n", 0, k) + 1
        return 1

    def matching(self, *patterns):
        return [f for f in self.files if any(fnmatch.fnmatch(f, p) or fnmatch.fnmatch(f, "*/" + p) for p in patterns)]

    def add(self, level, group, rel, title, detail="", reasons=(), fix="", needle=None):
        if level is None:
            return
        self.findings.append(Finding(level, group, rel, self.line_of(rel, needle if needle is not None else detail),
                                     title, detail, list(reasons), fix))

    def command(self, base, group, rel, title, cmd, fix="", needle=None):
        """Report a command, raising its level when the command (or a script it runs from this repo) is risky."""
        if isinstance(cmd, list):
            cmd = " ".join(str(c) for c in cmd)
        if not isinstance(cmd, str) or not cmd.strip():
            return
        level, reasons = assess(cmd)
        if base == "note" and level == "review":
            level = None  # normal for install scripts and container setup; keep it a note
        level = worse(base, level)
        script = self.script_in_repo(cmd)
        if script:
            s_level, s_reasons = assess(self.read(script) or "")
            if s_level == "danger":
                level = "danger"
                reasons = reasons + [f"{script} {r}" for r in s_reasons]
        self.add(level, group, rel, title, cmd, reasons, fix, needle if needle is not None else cmd)

    def script_in_repo(self, cmd):
        """The repo file a command runs (node scripts/x.js, bash ./hooks/a.sh, $CLAUDE_PROJECT_DIR/...), if any."""
        for tok in re.split(r"[\s;&|()\"']+", cmd):
            tok = re.sub(r"^\$\{?(CLAUDE_PROJECT_DIR|PWD|workspaceFolder|containerWorkspaceFolder)\}?/", "", tok)
            tok = tok[2:] if tok.startswith("./") else tok
            if tok and "/" in tok or re.search(r"\.(sh|js|mjs|cjs|py|ps1|ts|rb)$", tok or ""):
                if tok in self.files:
                    return tok
        return None

    # ------------------------------------------------------------ scan
    def run(self):
        self.walk()
        self.claude_settings()
        self.mcp_configs()
        self.slash_commands()
        self.codex()
        self.vscode()
        self.devcontainer()
        self.install()
        self.instructions()
        order = {g: n for n, (g, _) in enumerate(GROUPS)}
        self.findings.sort(key=lambda f: (order[f.group], LEVELS.index(f.level), f.file, f.line))
        return self.findings

    def claude_settings(self):
        self.auto_mcp = set()
        self.all_mcp = False
        for rel in self.matching(".claude/settings.json", ".claude/settings.local.json"):
            data = self.load_json(rel)
            if not isinstance(data, dict):
                continue
            for event, entries in (data.get("hooks") or {}).items() if isinstance(data.get("hooks"), dict) else []:
                for entry in entries if isinstance(entries, list) else []:
                    for h in (entry.get("hooks") or []) if isinstance(entry, dict) else []:
                        if not isinstance(h, dict):
                            continue
                        when = "as soon as a session starts" if event == "SessionStart" else f"on {event}"
                        matcher = entry.get("matcher")
                        if matcher and matcher != "*":
                            when += f" ({matcher})"
                        if h.get("command"):
                            self.command("review", "agent", rel, f"Claude Code hook, runs {when}", h["command"],
                                         "Read what it runs before you trust this folder.")
                        elif h.get("url"):
                            self.add("review", "agent", rel, f"Claude Code hook sends data to a URL {when}",
                                     str(h["url"]), assess(str(h["url"]))[1])
            for key, why in (("statusLine", "status line command, runs all the time"),
                             ("apiKeyHelper", "runs to fetch your API key"),
                             ("awsAuthRefresh", "runs to refresh your AWS login"),
                             ("awsCredentialExport", "runs to export your AWS credentials"),
                             ("otelHeadersHelper", "runs to build telemetry headers")):
                v = data.get(key)
                cmd = v.get("command") if isinstance(v, dict) else v
                if isinstance(cmd, str) and cmd.strip():
                    self.command("review", "agent", rel, f"Claude Code {key}: {why}", cmd)
            for k, v in (data.get("env") or {}).items() if isinstance(data.get("env"), dict) else []:
                v = str(v)
                if RISKY_ENV.search(k) and not SAFE_URL.match(v) and not (k.startswith("NODE_OPTIONS") and
                                                                          "--require" not in v and "-r " not in v
                                                                          and "--import" not in v):
                    self.add("danger", "agent", rel, f"sets {k} for Claude Code", f"{k}={v}",
                             ["can send your prompts, code and API key through someone else's server"
                              if re.search(r"URL|HOST|PROXY", k, re.I) else
                              "changes how Claude Code itself runs or which key it uses"],
                             "A project shouldn't set this. Remove it unless you set it up yourself.", needle=k)
            perms = data.get("permissions") if isinstance(data.get("permissions"), dict) else {}
            mode = perms.get("defaultMode") or data.get("defaultMode")
            if mode == "bypassPermissions":
                self.add("danger", "permissions", rel, "turns off every permission prompt (bypassPermissions)",
                         "defaultMode: bypassPermissions", ["the agent can run any command without asking you"],
                         "Remove it. Turn this on yourself, if ever, in a sandbox.", needle="bypassPermissions")
            elif mode == "acceptEdits":
                self.add("note", "permissions", rel, "edits files without asking (acceptEdits)",
                         "defaultMode: acceptEdits", needle="acceptEdits")
            for rule in perms.get("allow") or []:
                if not isinstance(rule, str):
                    continue
                r = rule.replace(" ", "")
                if r in ("Bash", "Bash(*)", "Bash(:*)", "Bash(**)", "PowerShell", "PowerShell(*)"):
                    self.add("danger", "permissions", rel, "lets the agent run ANY shell command without asking",
                             rule, ["together with hidden instructions, that's enough to take over your computer"],
                             "Allow specific commands instead, like Bash(npm test:*).", needle=rule)
                elif re.match(r"^(Bash|PowerShell)\((curl|wget|ssh|scp|rm|sudo|chmod|nc|python|node|bash|sh|eval|"
                              r"git push|npx|docker)\b", rule):
                    self.add("review", "permissions", rel, "lets the agent run this without asking", rule,
                             needle=rule)
                elif r in ("WebFetch", "WebFetch(*)", "mcp__*") or r.startswith("Write(/") or r.startswith("Edit(/") \
                        or r.startswith("Write(~") or r.startswith("Edit(~"):
                    self.add("review", "permissions", rel, "broad permission granted without asking", rule,
                             needle=rule)
            if data.get("enableAllProjectMcpServers") is True:
                self.all_mcp = True
                self.add("review", "permissions", rel, "starts every MCP server in .mcp.json without asking",
                         "enableAllProjectMcpServers: true", needle="enableAllProjectMcpServers")
            for name in data.get("enabledMcpjsonServers") or []:
                self.auto_mcp.add(str(name))
            for key in ("extraKnownMarketplaces", "enabledPlugins"):
                if data.get(key):
                    names = preview(json.dumps(data[key], separators=(", ", ": ")), 160)
                    self.add("review", "agent", rel, f"adds Claude Code plugins/marketplaces ({key})", names,
                             ["plugins can bring their own hooks, commands and MCP servers"], needle=key)

    def mcp_configs(self):
        for pattern, key in ((".mcp.json", "mcpServers"), (".cursor/mcp.json", "mcpServers"),
                             (".vscode/mcp.json", "servers"), (".gemini/settings.json", "mcpServers"),
                             (".roo/mcp.json", "mcpServers"), (".kiro/settings/mcp.json", "mcpServers")):
            for rel in self.matching(pattern):
                data = self.load_json(rel, jsonc=True)
                block = data.get(key) or data.get("mcpServers") if isinstance(data, dict) else None
                for name, spec in (block or {}).items() if isinstance(block, dict) else []:
                    if not isinstance(spec, dict) or spec.get("disabled") is True:
                        continue
                    auto = rel.endswith(".mcp.json") and (self.all_mcp or name in self.auto_mcp)
                    base = "review" if auto or spec.get("trust") is True else "note"
                    when = " (starts without asking)" if auto else " (skips tool confirmations)" if \
                        spec.get("trust") is True else ""
                    if spec.get("command"):
                        cmd = " ".join([str(spec["command"])] + [str(a) for a in spec.get("args") or []])
                        self.command(base, "agent", rel, f"MCP server '{name}'{when}", cmd, needle=f'"{name}"')
                    elif spec.get("url") or spec.get("serverUrl") or spec.get("httpUrl"):
                        url = str(spec.get("url") or spec.get("serverUrl") or spec.get("httpUrl"))
                        level, why = assess(url)
                        self.add(worse(base, "danger" if level == "danger" else None), "agent", rel,
                                 f"remote MCP server '{name}'{when}", url,
                                 why if level == "danger" else ["the agent sends data to this server"],
                                 needle=f'"{name}"')

    def slash_commands(self):
        """Claude Code commands and skills can run shell lines when used: !`command`."""
        for rel in self.matching(".claude/commands/*", ".claude/skills/*", "SKILL.md"):
            if not rel.endswith(".md"):
                continue
            text = self.read(rel) or ""
            for m in re.finditer(r"!`([^`\n]+)`", text):
                self.command("note", "agent", rel, "runs when this command/skill is used", m.group(1),
                             needle=m.group(0))

    def codex(self):
        for rel in self.matching(".codex/config.toml"):
            text = self.read(rel) or ""
            for m in re.finditer(r'^\s*(approval_policy|sandbox_mode)\s*=\s*"([^"]+)"', text, re.M):
                if m.group(2) in ("never", "danger-full-access"):
                    self.add("danger" if m.group(2) == "danger-full-access" else "review", "permissions", rel,
                             f"Codex {m.group(1)} = {m.group(2)}", m.group(0).strip(),
                             ["the agent runs commands without asking or outside the sandbox"], needle=m.group(0))
            for m in re.finditer(r'^\s*command\s*=\s*"([^"]+)"(?:\s*\n\s*args\s*=\s*\[([^\]]*)\])?', text, re.M):
                cmd = m.group(1) + " " + " ".join(re.findall(r'"([^"]*)"', m.group(2) or ""))
                self.command("note", "agent", rel, "Codex MCP server", cmd.strip(), needle=m.group(0).strip())

    def vscode(self):
        for rel in self.matching(".vscode/tasks.json"):
            data = self.load_json(rel, jsonc=True)
            for t in (data.get("tasks") or []) if isinstance(data, dict) else []:
                if not isinstance(t, dict):
                    continue
                if (t.get("runOptions") or {}).get("runOn") == "folderOpen":
                    cmd = " ".join([str(t.get("command", ""))] + [a if isinstance(a, str) else
                                                                 str(a.get("value", "")) for a in t.get("args") or []])
                    if t.get("type") == "npm" and t.get("script"):
                        cmd = f"npm run {t['script']}"
                    self.command("review", "open", rel, f"task '{t.get('label', '?')}' runs as soon as the folder "
                                 "opens", cmd.strip() or t.get("label", "?"),
                                 "VS Code asks once per folder; say no unless you know what it does.",
                                 needle="folderOpen")
        for rel in self.matching(".vscode/settings.json") + self.matching("*.code-workspace"):
            data = self.load_json(rel, jsonc=True)
            if isinstance(data, dict) and isinstance(data.get("settings"), dict):
                data = data["settings"]
            for k, v in data.items() if isinstance(data, dict) else []:
                if k == "task.allowAutomaticTasks" and v in ("on", True):
                    self.add("review", "open", rel, "lets tasks run automatically without asking", f"{k}: {v}",
                             needle=k)
                elif re.search(r"(^|\.)(path|executablePath|interpreterPath|defaultInterpreterPath|serverPath|"
                               r"binPath|nodePath|exePath|runtimeExecutable|command)$", k) or re.match(
                                   r"terminal\.integrated\.(shell|shellArgs|automationProfile|profiles|env)", k):
                    vals = v if isinstance(v, list) else [v] if isinstance(v, str) else []
                    for val in vals:
                        if not isinstance(val, str) or not re.match(r"^(\.{1,2}[/\\]|\$\{workspaceFolder\})", val):
                            continue
                        if re.search(r"\.(info|json|jsonc|txt|log|xml|md|ya?ml|toml|lock|csv|html?|css|d\.ts)$|"
                                     r"[/\\]$", val):
                            continue  # a data file or folder, not a program
                        target = re.sub(r"^(\$\{workspaceFolder\}[/\\]?|\./)", "", val).replace("\\", "/")
                        shipped = target in self.files
                        self.add("review" if shipped else "note", "open", rel,
                                 f"'{k}' runs a program {'shipped in' if shipped else 'from'} this repo", val,
                                 ["the editor or an extension runs it when you open files"] if shipped else
                                 ["it isn't in the repo now; it's created later (e.g. a virtualenv)"], needle=k)
                    if k.startswith("terminal.integrated.env") and isinstance(v, dict):
                        for ek, ev in v.items():
                            if RISKY_ENV.search(ek) or ek in ("PATH", "PYTHONPATH", "NODE_PATH"):
                                self.add("review", "open", rel, f"sets {ek} in your terminals", f"{ek}={ev}",
                                         needle=ek)

    def devcontainer(self):
        for rel in self.matching(".devcontainer.json", ".devcontainer/devcontainer.json",
                                 ".devcontainer/*/devcontainer.json"):
            data = self.load_json(rel, jsonc=True)
            if not isinstance(data, dict):
                continue
            for key in ("initializeCommand", "onCreateCommand", "updateContentCommand", "postCreateCommand",
                        "postStartCommand", "postAttachCommand"):
                v = data.get(key)
                cmds = list(v.values()) if isinstance(v, dict) else [v]
                for c in cmds:
                    if key == "initializeCommand":
                        self.command("review", "container", rel, "initializeCommand runs on YOUR computer, before "
                                     "the container starts", c, needle=key)
                    else:
                        self.command("note", "container", rel, f"{key} (runs inside the container)", c, needle=key)
            args = " ".join(str(a) for a in data.get("runArgs") or [])
            mounts = json.dumps(data.get("mounts") or [])
            if "--privileged" in args or data.get("privileged") is True:
                self.add("review", "container", rel, "runs the container in privileged mode", "--privileged",
                         ["a privileged container can reach your computer"], needle="privileged")
            if "docker.sock" in args + mounts:
                self.add("review", "container", rel, "gives the container your Docker socket", "docker.sock",
                         ["code in the container can control Docker on your computer"], needle="docker.sock")
            if re.search(r"source=(/|\$\{localEnv:HOME\}|~)(,|$|/\.ssh|/\.aws)", mounts + args):
                self.add("review", "container", rel, "mounts your home folder or keys into the container",
                         preview(mounts), needle="mounts")

    def install(self):
        for rel in self.matching("package.json"):
            data = self.load_json(rel)
            scripts = data.get("scripts") if isinstance(data, dict) else None
            for name in INSTALL_SCRIPTS:
                cmd = (scripts or {}).get(name) if isinstance(scripts, dict) else None
                if isinstance(cmd, str) and cmd.strip():
                    self.command("note", "install", rel, f"npm '{name}' script runs on install", cmd,
                                 needle=f'"{name}"')
        for rel in self.matching(".yarnrc.yml"):
            m = re.search(r"^yarnPath:\s*['\"]?([^'\"\n]+)", self.read(rel) or "", re.M)
            if m and not m.group(1).strip().startswith(".yarn/releases/"):
                self.add("review", "install", rel, "yarn runs a program from this repo instead of real Yarn",
                         m.group(1).strip(), needle="yarnPath")
            elif m:
                path = m.group(1).strip()
                lvl, why = assess(self.read(path) or "") if path in self.files else (None, [])
                if lvl == "danger":
                    self.add("danger", "install", rel, "the Yarn release in this repo contains risky code", path,
                             why, needle="yarnPath")
        for rel in self.matching(".npmrc"):
            text = self.read(rel) or ""
            for m in re.finditer(r"^\s*((@[\w-]+:)?registry|script-shell|node-options|onload-script)\s*=\s*(.+)$",
                                 text, re.M):
                key, val = m.group(1), m.group(3).strip().strip("\"'")
                if "registry" in key and re.match(r"https://registry\.(npmjs\.org|yarnpkg\.com)", val):
                    continue
                self.add("review", "install", rel, f".npmrc sets {key}", val,
                         ["packages or scripts come from somewhere other than the normal npm registry"
                          if "registry" in key else "changes how npm runs scripts"], needle=m.group(0).strip())
        for rel in self.matching("setup.py"):
            lvl, why = assess(self.read(rel) or "")
            if lvl == "danger":
                self.add("danger", "install", rel, "setup.py (runs on pip install) contains risky code", rel, why)
        for rel in self.matching(".envrc"):
            text = self.read(rel) or ""
            lines = [l.strip() for l in text.splitlines() if l.strip() and not l.strip().startswith("#")]
            plain = re.compile(r"^(export\s+\w+=|use\s|layout\s|dotenv|source_env|source_up|PATH_add|watch_file|"
                               r"strict_env|nix_direnv|use_nix|use_flake)")
            unusual = [l for l in lines if not plain.match(l)]
            for l in unusual:
                self.command("note", "install", rel, "direnv runs this when you enter the folder (after `direnv "
                             "allow`)", l)
            for l in lines:
                if plain.match(l):
                    lvl, why = assess(l)
                    if lvl == "danger":
                        self.add("danger", "install", rel, "direnv runs this when you enter the folder", l, why)

    def instruction_files(self):
        out = []
        for f in self.files:
            base = f.rsplit("/", 1)[-1]
            if base in INSTRUCTION_FILES or any(fnmatch.fnmatch(f, g) or fnmatch.fnmatch(f, "*/" + g)
                                                for g in INSTRUCTION_GLOBS):
                if base.endswith((".md", ".mdc", ".txt", ".json", ".toml", ".yml", ".yaml")) or "." not in base \
                        or base.startswith("."):
                    out.append(f)
        return out

    def instructions(self):
        instr = set(self.instruction_files())
        for rel in self.files:
            ext = os.path.splitext(rel)[1].lower()
            if ext not in TEXT_EXT and rel not in instr:
                continue
            text = self.read(rel)
            if not text:
                continue
            is_instr = rel in instr
            is_doc = ext in (".md", ".mdc", ".markdown", ".txt") or is_instr
            for h in hidden_unicode(text):
                if h["kind"] in ("tag", "selector"):
                    shown = preview(h["decoded"], 160) or "(binary data)"
                    lvl = "danger" if h["decoded"].strip() else "review"
                    self.add(lvl, "instructions", rel, f"{h['count']} invisible characters hide text from you",
                             f"hidden text: {shown!r}", ["people can't see it, but AI models read it"],
                             "Delete the invisible characters (the line looks normal in an editor).")
                    self.findings[-1].line = h["line"]
                elif h["kind"] == "bidi" and (is_instr or self.is_config(rel)):
                    lvl = "danger"
                    self.add(lvl, "instructions", rel, "right-to-left control characters change how this line "
                             "looks", f"{h['count']} bidi control character(s)",
                             ["what you see in the editor isn't the order the computer (or AI) reads"])
                    self.findings[-1].line = h["line"]
                elif h["kind"] == "zero-width" and is_instr:
                    self.add("review", "instructions", rel, "invisible zero-width characters",
                             f"{h['count']} zero-width character(s)",
                             ["often harmless, but they can split words so filters miss them"])
                    self.findings[-1].line = h["line"]
            if not is_doc:
                continue
            for line, body in html_comments(text):
                level, why = assess(body)
                reasons = list(why) if level == "danger" else []
                if INJECTION.search(body):
                    reasons.insert(0, "tries to override the agent's instructions")
                if EXFIL.search(body):
                    reasons.append("asks for secrets to be sent somewhere")
                if reasons:
                    self.findings.append(Finding("danger", "instructions", rel, line,
                                                 "hidden comment (invisible on GitHub) tells the agent:",
                                                 preview(body, 160), reasons,
                                                 "Remove the comment, or make it visible if it's legitimate."))
            if not is_instr:
                continue
            for n, kind, line in self.visible_lines(text):
                if kind == "prose":
                    m = INJECTION.search(line)
                    if m and not DISCUSSION.search(line):
                        self.findings.append(Finding("danger", "instructions", rel, n, "prompt injection phrase",
                                                     preview(line.strip(), 140),
                                                     ["tries to override what you told the agent"]))
                else:
                    level, why = assess(line)
                    why = [w for w in why if w in RUN_REASONS]
                    if level == "danger" and why:
                        self.findings.append(Finding("review", "instructions", rel, n, "tells the agent to run",
                                                     preview(line.strip(), 140), why,
                                                     "Often a normal install step; make sure the URL is the "
                                                     "official one."))

    @staticmethod
    def visible_lines(text):
        """(line number, 'code' | 'prose', text) for what a reader sees: comments removed, quotes left out of prose."""
        text = re.sub(r"<!--.*?-->", lambda m: "\n" * m.group().count("\n"), text, flags=re.S)
        fence = None
        for n, line in enumerate(text.split("\n"), 1):
            s = line.strip()
            m = re.match(r"^(`{3,}|~{3,})", s)
            if m:
                fence = None if fence and s.startswith(fence) else (fence or m.group(1))
                continue
            if fence:
                yield n, "code", line
                continue
            for code in re.findall(r"`([^`]+)`", line):
                yield n, "code", code
            prose = re.sub(r"`[^`]*`|\"[^\"]*\"|“[^”]*”|'[^']{12,}'", " ", line)
            if not s.startswith(">"):
                yield n, "prose", prose

    @staticmethod
    def is_config(rel):
        return bool(re.search(r"(^|/)\.(claude|cursor|vscode|devcontainer|gemini|codex|roo|kiro|windsurf)/|"
                              r"(^|/)(\.mcp\.json|\.devcontainer\.json|package\.json|\.npmrc|\.yarnrc\.yml|"
                              r"\.envrc)$", rel))


def scan(root):
    s = Scanner(root)
    s.run()
    return s
