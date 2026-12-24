"""Checks on what an MCP server offers, and what its tools cost in context."""
import json
import re
from dataclasses import dataclass

SEVERITY_ORDER = ["error", "warning", "info"]
JSON_TYPES = {"string", "number", "integer", "boolean", "object", "array", "null"}
SPEC_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
CLAUDE_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
RISKY = re.compile(r"(^|[_.\-\s])(delete|remove|rm|drop|destroy|purge|truncate|write|overwrite|exec|execute|"
                   r"run|shell|command|kill|terminate|push|send|deploy|publish|transfer|pay|move|rename)"
                   r"($|[_.\-\s])", re.I)
BIG_TOOL_TOKENS = 1000
BIG_SERVER_TOKENS = 10000


@dataclass
class Issue:
    severity: str
    rule: str
    message: str
    where: str = ""
    fix: str = ""


def tokens(obj):
    """Rough token count of a JSON object as a model sees it (~3.6 characters per token for JSON)."""
    text = obj if isinstance(obj, str) else json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
    return max(1, round(len(text) / 3.6))


def _norm(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def tool_cost(tool):
    """What a client sends the model for one tool: name, description and input schema."""
    return tokens({"name": tool.get("name", ""), "description": tool.get("description", ""),
                   "input_schema": tool.get("inputSchema", {})})


def check_schema(schema, where, issues, root=None, path="inputSchema", depth=0):
    if depth > 30 or not isinstance(schema, dict):
        return
    root = root if root is not None else schema
    t = schema.get("type")
    types = t if isinstance(t, list) else [t] if t is not None else []
    for ty in types:
        if ty not in JSON_TYPES:
            issues.append(Issue("error", "schema-type", f"{path}: unknown JSON Schema type {ty!r}", where,
                                "Use one of: " + ", ".join(sorted(JSON_TYPES)) + "."))
    props = schema.get("properties")
    if props is not None and not isinstance(props, dict):
        issues.append(Issue("error", "schema-properties", f"{path}.properties must be an object", where))
        props = None
    req = schema.get("required")
    if req is not None:
        if not isinstance(req, list) or not all(isinstance(r, str) for r in req):
            issues.append(Issue("error", "schema-required", f"{path}.required must be a list of names", where))
        elif props is not None:
            for r in req:
                if r not in props:
                    issues.append(Issue("error", "schema-required", f"{path}.required lists '{r}', which is not "
                                        "a property", where, "Remove it from required or add the property."))
    if "enum" in schema and (not isinstance(schema["enum"], list) or not schema["enum"]):
        issues.append(Issue("error", "schema-enum", f"{path}.enum must be a non-empty list", where))
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        node = root
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            node = node.get(part) if isinstance(node, dict) else None
        if node is None:
            issues.append(Issue("error", "schema-ref", f"{path}: $ref {ref} points to nothing", where))
    for k, sub in (props or {}).items():
        check_schema(sub, where, issues, root, f"{path}.{k}", depth + 1)
    for key in ("items", "additionalProperties", "not"):
        if isinstance(schema.get(key), dict):
            check_schema(schema[key], where, issues, root, f"{path}.{key}", depth + 1)
    for key in ("anyOf", "oneOf", "allOf"):
        for n, sub in enumerate(schema.get(key) or []):
            check_schema(sub, where, issues, root, f"{path}.{key}[{n}]", depth + 1)
    for key in ("$defs", "definitions"):
        for k, sub in (schema.get(key) or {}).items() if isinstance(schema.get(key), dict) else []:
            check_schema(sub, where, issues, root, f"{path}.{key}.{k}", depth + 1)


def undocumented_params(schema):
    props = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict):
        return []
    return [k for k, v in props.items()
            if isinstance(v, dict) and not v.get("description") and "$ref" not in v and not v.get("title")]


def lint(result):
    """Issues for one inspected server (the dict from client.inspect)."""
    issues = []
    tools = result.get("tools") or []
    seen, bare = {}, []
    for t in tools:
        if not isinstance(t, dict):
            issues.append(Issue("error", "tool-shape", "a tool entry is not an object"))
            continue
        name = t.get("name")
        where = f"tool '{name}'"
        if not isinstance(name, str) or not name:
            issues.append(Issue("error", "tool-name", "a tool has no name", ""))
            continue
        seen[name] = seen.get(name, 0) + 1
        if not SPEC_NAME.match(name):
            issues.append(Issue("error", "tool-name", "isn't a valid tool name (use letters, digits, _ - . and "
                                "at most 128 characters)", where))
        elif not CLAUDE_NAME.match(name):
            issues.append(Issue("warning", "tool-name-claude", "has a '.' or is over 64 characters, but the Claude API "
                                "only accepts names made of letters, digits, _ and -", where,
                                "Rename it with _ or - so every client can call it."))
        desc = t.get("description")
        if not isinstance(desc, str) or not desc.strip():
            issues.append(Issue("warning", "tool-description", "has no description, so the model has to guess "
                                "what it does", where, "Say what it does, when to use it, and what it returns."))
        elif len(desc.strip()) < 12 or _norm(desc) == _norm(name):
            issues.append(Issue("warning", "tool-description", f"description {desc.strip()!r} says almost "
                                "nothing beyond the name", where,
                                "Models choose tools by description; say what it does and when to use it."))
        schema = t.get("inputSchema")
        if not isinstance(schema, dict):
            issues.append(Issue("error", "schema-missing", "has no inputSchema (the spec requires one, even if empty)",
                                where, 'Use {"type": "object", "properties": {}} for a tool without arguments.'))
        else:
            if schema.get("type") != "object":
                issues.append(Issue("error", "schema-root", f"inputSchema type is {schema.get('type')!r}; it must "
                                    "be \"object\"", where))
            check_schema(schema, where, issues)
            bare += [f"{name}.{p}" for p in undocumented_params(schema)]
        out_schema = t.get("outputSchema")
        if out_schema is not None and (not isinstance(out_schema, dict) or out_schema.get("type") != "object"):
            issues.append(Issue("error", "output-schema", "outputSchema must be a JSON Schema with type \"object\"",
                                where))
        cost = tool_cost(t)
        if cost > BIG_TOOL_TOKENS:
            issues.append(Issue("info", "tool-cost", f"its definition costs ~{cost:,} tokens in every conversation",
                                where, "Shorten the description or schema, or move detail into a resource."))
        ann = t.get("annotations")
        if (not isinstance(ann, dict) or not ann) and RISKY.search(name.replace("_", " ").replace("-", " ") + " "):
            issues.append(Issue("info", "annotations", "looks like it changes things, but has no annotations",
                                where, "Add annotations (readOnlyHint / destructiveHint) so clients know when to "
                                       "ask before running it."))
    if bare:
        issues.append(Issue("info", "param-description", f"{len(bare)} parameter(s) have no description: "
                            + ", ".join(bare[:5]) + (f" and {len(bare) - 5} more" if len(bare) > 5 else ""),
                            "server", "Describe each parameter so the model fills it in correctly."))
    for name, n in seen.items():
        if n > 1:
            issues.append(Issue("error", "tool-duplicate", f"is listed {n} times", f"tool '{name}'"))
    if result.get("stdout_noise"):
        first = result["stdout_noise"][0]
        issues.append(Issue("warning", "stdout-noise", f"printed {len(result['stdout_noise'])} non-JSON line(s) "
                            f"to stdout (first: {first[:80]!r}); strict clients will drop the connection",
                            "server", "Log to stderr; stdout is reserved for protocol messages."))
    total = sum(tool_cost(t) for t in tools if isinstance(t, dict))
    if total > BIG_SERVER_TOKENS:
        issues.append(Issue("warning", "server-cost", f"its {len(tools)} tools cost ~{total:,} tokens in every "
                            "conversation", "server", "Disable tools you don't use, or ask the author for a "
                            "smaller toolset."))
    for e in result.get("errors") or []:
        issues.append(Issue("error", "list-failed", e, "server"))
    init = result.get("init") or {}
    pv = init.get("protocolVersion")
    if not isinstance(pv, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", pv):
        issues.append(Issue("warning", "protocol-version", f"answered with protocolVersion {pv!r}", "server"))
    if not isinstance(init.get("serverInfo"), dict) or not init["serverInfo"].get("name"):
        issues.append(Issue("info", "server-info", "doesn't say its name/version in serverInfo", "server"))
    if result.get("startup_seconds", 0) > 10:
        issues.append(Issue("info", "slow-start", f"took {result['startup_seconds']}s to start", "server",
                            "Slow starts delay every session that uses this server."))
    issues.sort(key=lambda i: (SEVERITY_ORDER.index(i.severity), i.where))
    return issues
