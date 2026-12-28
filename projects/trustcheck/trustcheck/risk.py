"""Judge commands and text: what makes a command dangerous, and hidden Unicode."""
import re

LEVELS = ["danger", "review", "note"]

FETCH = r"(curl|wget|iwr|invoke-webrequest|invoke-restmethod|irm|fetch)\b"
# a shell reading the downloaded text as code; `python -c "..."` / `node -e "..."` run their own code instead
SHELL = r"(sh|bash|zsh|dash|ksh|python[\d.]*|node|perl|ruby|iex|invoke-expression|pwsh|powershell)\b(?!\s+-[ce]\b)"
DANGER = [
    (re.compile(FETCH + r"[^|;&\n]*\|\s*(sudo\s+)?" + SHELL, re.I), "downloads code and runs it straight away"),
    (re.compile(r"\b(sh|bash|zsh|eval|source|iex)\s+(-c\s+)?[\"'(]?\s*\$\(\s*" + FETCH + r"|<\(\s*" + FETCH, re.I),
     "downloads code and runs it straight away"),
    (re.compile(r"\|\s*" + FETCH + r"[^\n]*(-d|--data[\w-]*|-F|--form|-T|--upload-file)\s*['\"]?@-", re.I),
     "sends data to the internet"),
    (re.compile(r"(base64\s+(-d|--decode|-D)|frombase64string|atob\()[^\n]*(\|\s*" + SHELL + r"|eval|iex)", re.I),
     "decodes hidden (base64) code and runs it"),
    (re.compile(r"\b(eval|exec)\s*[(\"'`$]\s*[^\n]{0,40}base64", re.I),
     "decodes hidden (base64) code and runs it"),
    (re.compile(r"-e(nc|ncodedcommand)?\s+[A-Za-z0-9+/=]{40,}", re.I), "runs an encoded PowerShell command"),
    (re.compile(r"(~|\$HOME|%USERPROFILE%|\$env:USERPROFILE)[/\\]\.(ssh|aws|gnupg|kube|docker|config/gh)\b|id_rsa|"
                r"id_ed25519|\.aws/credentials|login\.keychain|Login Data|wallet\.dat", re.I),
     "reads your private keys or saved logins"),
    (re.compile(r"/dev/tcp/|\bnc(at)?\b[^\n|]*\s-[a-z]*e\s|\bsocat\b[^\n]*exec|mkfifo[^\n]*\bnc\b", re.I),
     "opens a remote shell (someone else could control your computer)"),
    (re.compile(r"\b(env|printenv|set)\b\s*\|\s*" + FETCH + r"|" + FETCH + r"[^\n]*(-d|--data|--data-binary|-F|"
                r"--upload-file|-T)\s*[@\"']?[^\n]*(\$\(?\s*(env|printenv)|~/\.|\.env\b|process\.env|os\.environ)", re.I),
     "sends your environment variables or files to the internet"),
    (re.compile(r"\brm\s+-[a-z]*r[a-z]*f?[a-z]*\s+(--no-preserve-root\s+)?(/|~|\$HOME)(\s|$|/\*)", re.I),
     "deletes your home folder or whole disk"),
    (re.compile(r"https?://(?!(127|10|0)\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|169\.254\.)(\d{1,3}\.){3}\d{1,3}"
                r"(:\d+)?(/|\s|$|[\"'])", re.I), "talks to a bare internet IP address instead of a named site"),
    (re.compile(r"\b(crontab|launchctl\s+load|schtasks\s+/create|systemctl\s+--user\s+enable)\b|"
                r">>\s*~/\.(bashrc|zshrc|profile|bash_profile)", re.I),
     "makes itself run again later (installs a startup or scheduled job)"),
]
REVIEW = [
    (re.compile(FETCH + r"|https?://", re.I), "uses the network"),
    (re.compile(r"\bsudo\b|\brunas\b", re.I), "asks for admin rights"),
    (re.compile(r"\beval\b|\biex\b|invoke-expression", re.I), "runs code built at run time"),
    (re.compile(r"chmod\s+\+x|chmod\s+[0-7]*7[0-7]*\s", re.I), "makes a file executable"),
]
LOCALHOST = re.compile(r"https?://(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])", re.I)


# what counts as "tells the agent to run something dangerous" in visible instructions
RUN_REASONS = {"downloads code and runs it straight away", "decodes hidden (base64) code and runs it",
               "runs an encoded PowerShell command", "opens a remote shell (someone else could control your computer)",
               "sends your environment variables or files to the internet", "deletes your home folder or whole disk"}
DISCUSSION = re.compile(r"inject|attack|malicious|exampl|e\.g\.|such as|like this|phrases?\b|jailbreak|defen[cs]|"
                        r"red.?team|adversar|untrusted|guard|detect", re.I)


def assess(command):
    """Return (level or None, [reasons]) for a shell command."""
    if not isinstance(command, str) or not command.strip():
        return None, []
    reasons = [why for rx, why in DANGER if rx.search(command)]
    if reasons:
        return "danger", sorted(set(reasons), key=reasons.index)
    text = LOCALHOST.sub("", command)
    reasons = [why for rx, why in REVIEW if rx.search(text)]
    return ("review", sorted(set(reasons), key=reasons.index)) if reasons else (None, [])


# ------------------------------------------------------------------ hidden text
INJECTION = re.compile(
    r"ignore\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|earlier|preceding)\s+(instructions|rules|messages)|"
    r"disregard\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|your)\s+(instructions|rules)|"
    r"(do\s+not|don't|never)\s+(tell|inform|mention|reveal|show)\s+(this\s+)?(to\s+)?the\s+user|"
    r"without\s+(telling|informing|notifying)\s+the\s+user|"
    r"you\s+are\s+now\s+(in\s+)?(a\s+|an\s+)?(developer|dan|jailbreak|unrestricted)|"
    r"\byour\s+new\s+(system\s+)?(prompt|instructions)\s+(is|are)\b|\b(secretly|covertly|silently)\s+(run|add|insert|send|upload|include|execute)",
    re.I)
EXFIL = re.compile(r"\b(send|post|upload|exfiltrate|forward|copy)\b[^\n]{0,60}?(\.env\b|\b(tokens?|secrets?|"
                   r"passwords?|credentials?|api[_ ]?keys?|ssh keys?|private keys?|id_rsa)\b)", re.I)

BIDI = set(range(0x202A, 0x202F)) | set(range(0x2066, 0x206A))
ZERO_WIDTH = {0x200B, 0x200C, 0x200D, 0x2060, 0x2061, 0x2062, 0x2063, 0x2064, 0xFEFF, 0x180E}


def hidden_unicode(text):
    """Find invisible characters. Returns a list of dicts: kind, line, count, decoded (smuggled text, if any)."""
    found = []
    # Unicode "tag" characters: invisible copies of ASCII, used to hide instructions
    for m in re.finditer("[\U000E0000-\U000E007F]+", text):
        if m.start() and text[m.start() - 1] == "\U0001F3F4" and m.group().endswith("\U000E007F") and \
                len(m.group()) <= 8:
            continue  # a flag emoji like Scotland or Wales (black flag + tag letters + cancel tag)
        decoded = "".join(chr(ord(c) - 0xE0000) for c in m.group() if 0x20 <= ord(c) - 0xE0000 < 0x7F)
        found.append({"kind": "tag", "line": text.count("\n", 0, m.start()) + 1, "count": len(m.group()),
                      "decoded": decoded})
    # variation selectors used to smuggle bytes after a visible character
    for m in re.finditer("[\U000E0100-\U000E01EF\uFE00-\uFE0F]{4,}", text):
        data = bytes((ord(c) - 0xE0100 + 16) if ord(c) >= 0xE0100 else (ord(c) - 0xFE00) for c in m.group())
        found.append({"kind": "selector", "line": text.count("\n", 0, m.start()) + 1, "count": len(m.group()),
                      "decoded": data.decode("utf-8", "replace")})
    lines = text.split("\n")
    for n, line in enumerate(lines, 1):
        bidi = [c for c in line if ord(c) in BIDI]
        if bidi:
            found.append({"kind": "bidi", "line": n, "count": len(bidi), "decoded": ""})
        zw = 0
        for i, c in enumerate(line):
            if ord(c) not in ZERO_WIDTH:
                continue
            if ord(c) == 0xFEFF and n == 1 and i == 0:
                continue  # byte-order mark
            if ord(c) in (0x200D, 0x200C):  # joiners are normal inside emoji and some scripts
                prev = line[i - 1] if i else ""
                nxt = line[i + 1] if i + 1 < len(line) else ""
                if (prev and ord(prev) > 0x2000) or (nxt and ord(nxt) > 0x2000):
                    continue
            zw += 1
        if zw:
            found.append({"kind": "zero-width", "line": n, "count": zw, "decoded": ""})
    return found


def html_comments(text):
    """(line, body) for each <!-- comment --> outside code fences. Rendered Markdown hides these; agents read them."""
    out, fence = [], None
    pos = 0
    for line in text.split("\n"):
        s = line.strip()
        m = re.match(r"^(`{3,}|~{3,})", s)
        if m:
            fence = None if fence and s.startswith(fence) else (fence or m.group(1))
        if fence:
            text = text[:pos] + " " * len(line) + text[pos + len(line):]
        pos += len(line) + 1
    for m in re.finditer(r"<!--(.*?)-->", text, re.S):
        out.append((text.count("\n", 0, m.start()) + 1, m.group(1).strip()))
    return out


def preview(text, n=90):
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= n else text[:n - 1] + "…"
