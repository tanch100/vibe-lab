"""A small, dependency-free reader for SKILL.md frontmatter.

It understands the YAML that skills actually use (plain, quoted and block scalars,
nested maps and lists kept as raw text) and reports the mistakes that make strict YAML
parsers reject a skill, such as an unquoted ": " inside a description.
"""
import json
import re

KEY = re.compile(r"^([A-Za-z_][\w.-]*)\s*:(?:\s+(.*?))?\s*$")
BLOCK = re.compile(r"^[|>][+-]?\d*\s*(#.*)?$")


class Field:
    def __init__(self, key, value, line, kind, raw=""):
        self.key = key
        self.value = value      # str for scalars, None for nested maps/lists
        self.line = line        # 1-based line number in SKILL.md
        self.kind = kind        # plain | quoted | block | nested | flow | empty
        self.raw = raw


def split(text):
    """Return (frontmatter_lines, body, body_start_line) or (None, text, 1) if absent."""
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.split("\n")
    if not lines or lines[0].rstrip() != "---":
        return None, text, 1
    for i in range(1, len(lines)):
        if lines[i].rstrip() in ("---", "..."):
            return lines[1:i], "\n".join(lines[i + 1:]), i + 2
    return lines[1:], "", len(lines) + 1  # unterminated; caller reports it


def _strip_comment(s):
    m = re.search(r"\s#", s)
    return s[:m.start()].rstrip() if m else s


def _double_quoted(s):
    try:
        return json.loads(s)
    except ValueError:
        # YAML allows escapes JSON doesn't (\x, \e…); fall back to a light unescape.
        return s[1:-1].replace('\\"', '"').replace("\\\\", "\\")


def parse(fm_lines, first_line=2):
    """Parse frontmatter lines. Returns (fields: dict, problems: list of (line, message))."""
    fields, problems = {}, []
    i, n = 0, len(fm_lines)
    while i < n:
        line = fm_lines[i]
        lineno = first_line + i
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        if "\t" in line[: len(line) - len(line.lstrip())]:
            problems.append((lineno, "tab used for indentation (YAML only allows spaces)"))
        if line[0] in " \t":
            problems.append((lineno, "unexpected indented line; is the line above missing a key?"))
            i += 1
            continue
        m = KEY.match(line)
        if not m:
            problems.append((lineno, f"not a 'key: value' line: {line.strip()[:60]}"))
            i += 1
            continue
        key, rest = m.group(1), (m.group(2) or "")
        if key in fields:
            problems.append((lineno, f"duplicate key '{key}'"))
        # gather the indented continuation block
        j = i + 1
        cont = []
        while j < n and (not fm_lines[j].strip() or fm_lines[j][0] in " \t"):
            cont.append(fm_lines[j])
            j += 1
        while cont and not cont[-1].strip():
            cont.pop()
        rest_nc = _strip_comment(rest) if not rest.startswith(("'", '"')) else rest

        if not rest_nc:
            if cont:
                fields[key] = Field(key, None, lineno, "nested", "\n".join(cont))
            else:
                fields[key] = Field(key, "", lineno, "empty")
        elif BLOCK.match(rest):
            indent = min((len(l) - len(l.lstrip()) for l in cont if l.strip()), default=0)
            body = [l[indent:] if l.strip() else "" for l in cont]
            if rest.startswith(">"):
                text = re.sub(r"(?<!\n)\n(?!\n)", " ", "\n".join(body)).strip()
            else:
                text = "\n".join(body).strip()
            fields[key] = Field(key, text, lineno, "block")
        elif rest.startswith('"'):
            full = " ".join([rest] + [c.strip() for c in cont])
            end = _find_close_double(full)
            if end is None:
                problems.append((lineno, f"'{key}': double quote is never closed"))
                fields[key] = Field(key, full[1:], lineno, "quoted")
            else:
                after = full[end + 1:].strip()
                if after and not after.startswith("#"):
                    problems.append((lineno, f"'{key}': text after the closing quote: {after[:40]}"))
                fields[key] = Field(key, _double_quoted(full[: end + 1]), lineno, "quoted")
        elif rest.startswith("'"):
            full = " ".join([rest] + [c.strip() for c in cont])
            k, out = 1, []
            closed = False
            while k < len(full):
                if full[k] == "'":
                    if k + 1 < len(full) and full[k + 1] == "'":
                        out.append("'")
                        k += 2
                        continue
                    closed = True
                    break
                out.append(full[k])
                k += 1
            if not closed:
                problems.append((lineno, f"'{key}': single quote is never closed"))
            fields[key] = Field(key, "".join(out), lineno, "quoted")
        elif rest.startswith(("[", "{")):
            fields[key] = Field(key, None, lineno, "flow", " ".join([rest] + [c.strip() for c in cont]))
        else:
            parts = [rest_nc] + [_strip_comment(c.strip()) for c in cont if c.strip()]
            value = " ".join(parts)
            # Things strict YAML parsers reject (or silently change) in unquoted values.
            if re.search(r":\s", value) or value.endswith(":"):
                problems.append((lineno, f"'{key}': unquoted value contains ': ', which breaks YAML. "
                                         "Wrap the value in double quotes"))
            if rest[0] in "*&!%@`|>":
                problems.append((lineno, f"'{key}': unquoted value starts with '{rest[0]}', a YAML "
                                         "special character. Wrap the value in quotes"))
            if re.search(r"\s#", rest) or any(re.search(r"\s#", c) for c in cont):
                problems.append((lineno, f"'{key}': ' #' starts a YAML comment, so the rest of the "
                                         "value is cut off. Wrap the value in quotes"))
            fields[key] = Field(key, value, lineno, "plain")
        i = j
    return fields, problems


def _find_close_double(s):
    k = 1
    while k < len(s):
        if s[k] == "\\":
            k += 2
            continue
        if s[k] == '"':
            return k
        k += 1
    return None
