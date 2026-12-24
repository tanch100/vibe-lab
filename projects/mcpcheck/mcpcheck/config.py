"""Find MCP config files, read the servers in them and check them without starting anything."""
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field

from .lint import Issue

# (path relative to the project, key that holds the servers)
PROJECT_FILES = [
    (".mcp.json", "mcpServers"),
    (".cursor/mcp.json", "mcpServers"),
    (".vscode/mcp.json", "servers"),
    (".gemini/settings.json", "mcpServers"),
    (".roo/mcp.json", "mcpServers"),
    ("mcp.json", "mcpServers"),
]

SECRET_PATTERNS = [
    re.compile(r"^sk-(ant-|proj-)?[A-Za-z0-9_\-]{20,}$"),
    re.compile(r"^(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}$"),
    re.compile(r"^github_pat_[A-Za-z0-9_]{40,}$"),
    re.compile(r"^xox[baprs]-[A-Za-z0-9-]{10,}$"),
    re.compile(r"^AKIA[0-9A-Z]{16}$"),
    re.compile(r"^AIza[0-9A-Za-z_\-]{35}$"),
    re.compile(r"^(sk|rk)_live_[A-Za-z0-9]{20,}$"),
    re.compile(r"^glpat-[A-Za-z0-9_\-]{20,}$"),
    re.compile(r"^(lin_api|ntn|secret)_[A-Za-z0-9]{20,}$"),
]
SECRET_NAME = re.compile(r"(TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|ACCESS_KEY|PRIVATE_KEY|AUTH)", re.I)
PLACEHOLDER = re.compile(r"(\$\{|\$[A-Z_]|<|your[-_ ]|xxx|changeme|example|placeholder|\.\.\.|\*\*\*|^$)", re.I)
VAR_REF = re.compile(r"\$\{(?:env:)?([A-Za-z_][A-Za-z0-9_]*)(:-[^}]*)?\}")
# filled in by the client itself, not by your environment
BUILTIN_VARS = {"workspaceFolder", "workspaceFolderBasename", "userHome", "pathSeparator", "cwd",
                "CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR", "extensionPath"}
PKG_RUNNERS = {"npx": "npm", "bunx": "npm", "pnpx": "npm", "uvx": "pypi", "pipx": "pypi"}


@dataclass
class Server:
    name: str
    source: str
    spec: dict
    issues: list = field(default_factory=list)

    @property
    def transport(self):
        t = self.spec.get("type") or self.spec.get("transport")
        if t:
            return {"streamable-http": "http", "streamableHttp": "http"}.get(t, t)
        return "http" if self.spec.get("url") or self.spec.get("serverUrl") else "stdio"

    @property
    def command(self):
        return self.spec.get("command")

    @property
    def args(self):
        a = self.spec.get("args") or []
        return [str(x) for x in a] if isinstance(a, list) else []


def display_path(path):
    full = os.path.abspath(path)
    here = os.getcwd()
    if full == here or full.startswith(here.rstrip(os.sep) + os.sep):
        return os.path.relpath(full, here).replace(os.sep, "/")
    return path


def strip_jsonc(text):
    """Remove // and /* */ comments and trailing commas, leaving strings alone."""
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


def user_files():
    home = os.path.expanduser("~")
    files = [(os.path.join(home, ".claude.json"), "mcpServers"),
             (os.path.join(home, ".cursor", "mcp.json"), "mcpServers"),
             (os.path.join(home, ".gemini", "settings.json"), "mcpServers"),
             (os.path.join(home, ".codeium", "windsurf", "mcp_config.json"), "mcpServers")]
    if sys.platform == "darwin":
        files.append((os.path.join(home, "Library", "Application Support", "Claude", "claude_desktop_config.json"),
                      "mcpServers"))
    elif os.name == "nt":
        files.append((os.path.join(os.environ.get("APPDATA", ""), "Claude", "claude_desktop_config.json"),
                      "mcpServers"))
    else:
        files.append((os.path.join(home, ".config", "Claude", "claude_desktop_config.json"), "mcpServers"))
    return files


def find_files(root, include_user=False):
    found = [(os.path.join(root, rel), key) for rel, key in PROJECT_FILES]
    if include_user:
        found += user_files()
    return [(p, k) for p, k in found if os.path.isfile(p)]


def load_file(path, key=None):
    """Return (servers, issues) for one config file."""
    if key is None:
        norm = os.path.abspath(path).replace("\\", "/")
        for rel_name, k in PROJECT_FILES + [(os.path.basename(f), k) for f, k in user_files()]:
            if norm.endswith("/" + rel_name):
                key = k
                break
    rel = display_path(path)
    try:
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
    except OSError as e:
        return [], [Issue("error", "config-read", f"can't read {rel}: {e.strerror}", rel)]
    if not text.strip():
        return [], [Issue("warning", "config-empty", f"{rel} is empty", rel)]
    issues = []
    jsonc_ok = ".vscode" in path.replace("\\", "/").split("/")  # VS Code files allow comments
    try:
        data = json.loads(text)
    except ValueError as e:
        try:
            data = json.loads(strip_jsonc(text))
        except ValueError:
            hint = " (there's a comma before a closing bracket)" if re.search(r",\s*[}\]]", text) else ""
            return [], [Issue("error", "config-json", f"{rel} is not valid JSON: {e}{hint}", rel,
                              "Fix the JSON, or the client silently loads no servers from this file.")]
        if not jsonc_ok:
            issues.append(Issue("warning", "config-jsonc", f"{rel} has comments or trailing commas; strict JSON "
                                "readers (like Claude Code and Claude Desktop) reject the whole file", rel,
                                "Remove the comments and trailing commas."))
    if not isinstance(data, dict):
        return [], [Issue("error", "config-json", f"{rel} must hold a JSON object", rel)]
    keys = [key] if key else []
    keys += [k for k in ("mcpServers", "servers") if k not in keys]
    block, used = None, None
    for k in keys:
        if isinstance(data.get(k), dict):
            block, used = data[k], k
            break
    if block is None:
        other = [k for k in ("mcpServers", "servers", "mcp_servers", "mcp") if k in data]
        if other:
            issues.append(Issue("error", "config-key", f"{rel} has '{other[0]}' but this client reads "
                                f"'{key or 'mcpServers'}'", rel, f"Rename the key to '{key or 'mcpServers'}'."))
        return [], issues
    if key and used != key:
        issues.append(Issue("error", "config-key", f"{rel} uses '{used}' but this client reads '{key}'", rel,
                            f"Rename the key to '{key}'."))
    servers = []
    for name, spec in block.items():
        if not isinstance(spec, dict):
            issues.append(Issue("error", "config-shape", f"server '{name}' must be an object", rel))
            continue
        servers.append(Server(name, rel, spec))
    # ~/.claude.json also keeps per-project servers
    if os.path.basename(path) == ".claude.json" and isinstance(data.get("projects"), dict):
        here = os.path.abspath(os.getcwd())
        proj = data["projects"].get(here) or {}
        for name, spec in (proj.get("mcpServers") or {}).items():
            if isinstance(spec, dict):
                servers.append(Server(name, rel + f" (project {here})", spec))
    return servers, issues


def looks_secret(value):
    if not isinstance(value, str) or PLACEHOLDER.search(value):
        return False
    return any(p.match(value.strip()) for p in SECRET_PATTERNS)


def mask(value):
    return value[:4] + "…" + f"({len(value)} chars)"


def check_server(s, env=None):
    """Static checks for one server definition. Fills s.issues."""
    env = os.environ if env is None else env
    where = f"server '{s.name}'"
    spec = s.spec
    t = s.transport
    if t not in ("stdio", "http", "sse"):
        s.issues.append(Issue("error", "config-type", f"unknown type {t!r}", where, 'Use "stdio", "http" or "sse".'))
        return
    if t == "stdio" and spec.get("disabled") is True:
        pass  # the client won't start it, so a missing command doesn't matter
    elif t == "stdio":
        cmd = s.command
        if not cmd or not isinstance(cmd, str):
            s.issues.append(Issue("error", "config-command", "has no command", where,
                                  'Add "command" (and "args"), or "url" for a remote server.'))
        else:
            if " " in cmd.strip() and not os.path.exists(cmd) and not spec.get("args"):
                s.issues.append(Issue("error", "config-command", f"command {cmd!r} has spaces in it", where,
                                      f'Put the program in "command" and the rest in "args": '
                                      f'"command": "{cmd.split()[0]}", "args": {json.dumps(cmd.split()[1:])}'))
            elif not VAR_REF.search(cmd) and not shutil.which(cmd) and not os.path.exists(cmd):
                s.issues.append(Issue("error", "config-command", f"`{cmd}` is not installed or not on PATH", where,
                                      "Install it, or use the full path to the program."))
        if spec.get("args") is not None and not isinstance(spec.get("args"), list):
            s.issues.append(Issue("error", "config-args", '"args" must be a list of strings', where))
        runner = os.path.basename(cmd or "").lower().replace(".cmd", "").replace(".exe", "")
        if runner in PKG_RUNNERS:
            pkg = next((a for a in s.args if not a.startswith("-")), None)
            if pkg:
                bare = pkg.lstrip("@")
                pinned = "@" in bare if PKG_RUNNERS[runner] == "npm" else bool(re.search(r"(==|@)\d", pkg))
                if not pinned or pkg.endswith("@latest"):
                    s.issues.append(Issue("info", "unpinned", f"runs `{pkg}` without a fixed version, so a new "
                                          "release can change it without you noticing", where,
                                          f"Pin it, e.g. {pkg.split('@latest')[0]}" +
                                          ("@1.2.3" if PKG_RUNNERS[runner] == "npm" else "==1.2.3") + "."))
    else:
        url = spec.get("url") or spec.get("serverUrl")
        if not url:
            s.issues.append(Issue("error", "config-url", f'type "{t}" needs a "url"', where))
        elif isinstance(url, str):
            m = re.match(r"^(https?)://([^/:]+)", url)
            if not m:
                s.issues.append(Issue("error", "config-url", f"url {url!r} doesn't start with http:// or https://",
                                      where))
            elif m.group(1) == "http" and m.group(2) not in ("localhost", "127.0.0.1", "::1", "[::1]", "0.0.0.0"):
                s.issues.append(Issue("warning", "insecure-url", f"connects to {m.group(2)} over plain http", where,
                                      "Use https:// so tokens and data aren't sent in the clear."))
        if t == "sse":
            s.issues.append(Issue("info", "sse-deprecated", 'uses the old "sse" transport', where,
                                  'If the server supports it, switch to "http" (Streamable HTTP).'))
    # secrets written straight into the file
    places = []
    for k, v in (spec.get("env") or {}).items() if isinstance(spec.get("env"), dict) else []:
        places.append((f"env.{k}", k, v))
    for k, v in (spec.get("headers") or {}).items() if isinstance(spec.get("headers"), dict) else []:
        places.append((f"headers.{k}", k, v))
    for n, a in enumerate(s.args):
        places.append((f"args[{n}]", "", a))
    for label, k, v in places:
        if not isinstance(v, str):
            continue
        val = v.split(" ", 1)[1] if v.lower().startswith(("bearer ", "token ", "basic ")) else v
        val = val.split("=", 1)[1] if label.startswith("args") and "=" in val else val
        if looks_secret(val) or (k and SECRET_NAME.search(k) and len(val) >= 20 and " " not in val
                                 and not PLACEHOLDER.search(val) and re.search(r"\d", val)
                                 and re.search(r"[A-Za-z]", val)):
            s.issues.append(Issue("error", "secret", f"{label} has what looks like a real secret ({mask(val)}) "
                                  "written into the config file", where,
                                  "Move it to an environment variable and reference it, e.g. "
                                  f'"{k or "TOKEN"}": "${{{(k or "TOKEN").upper()}}}" — and rotate the key if this '
                                  "file was ever committed or shared."))
    # ${VAR} references that aren't set
    blob = json.dumps(spec)
    for var, default in VAR_REF.findall(blob):
        if not default and var not in env and var not in BUILTIN_VARS:
            s.issues.append(Issue("warning", "env-missing", f"uses ${{{var}}}, which isn't set in your environment",
                                  where, f"Set {var} before starting the client, or the server gets an empty value."))
    if spec.get("disabled") is True:
        s.issues.append(Issue("info", "disabled", "is disabled in this file", where))
    return s.issues


def expand(value, env=None, root=None):
    env = os.environ if env is None else env

    def sub(m):
        var, default = m.group(1), m.group(2)
        if var not in env and var in ("workspaceFolder", "CLAUDE_PROJECT_DIR"):
            return root or os.getcwd()
        if var == "userHome":
            return os.path.expanduser("~")
        return env.get(var, default[2:] if default else "")
    return VAR_REF.sub(sub, value) if isinstance(value, str) else value
