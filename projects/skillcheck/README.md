# skillcheck 🧩

**Lint your Agent Skills before you ship them.**

[Agent Skills](https://agentskills.io) (a folder with a `SKILL.md`) are how you teach Claude Code, Codex,
Cursor, Gemini CLI and other agents new tricks. But a skill fails quietly. If the YAML is off, the
skill never loads. If the description is vague, the agent never picks it. If a referenced file is
missing, the agent goes looking for it mid-task. No error message tells you any of this.

`skillcheck` finds those problems in a second, explains each one in plain words, and writes a fix-it
prompt for your agent. It also answers a question that spec validators don't:
**"which of my skills will the agent pick for this request?"**

Zero dependencies. Python 3.8+. Works on one skill, a folder of skills, or a whole plugin repo.

## Example

The [`examples/skills`](examples/skills) folder holds four skills with typical mistakes:

```
$ skillcheck examples/skills
Report_Writer  36/100  Report_Writer
  ✖ error   'name' must be lowercase letters, numbers and single hyphens, got 'Report_Writer'  [name-format]
            Report_Writer/SKILL.md:2
            → Use `name: report-writer` and rename the folder to match.
  ✖ error   'description': unquoted value contains ': ', which breaks YAML. Wrap the value in double quotes  [yaml]
            Report_Writer/SKILL.md:3
            → Strict YAML parsers will refuse this skill; fix the frontmatter syntax.
  ▲ warning SKILL.md has no instructions after the frontmatter  [body-empty]
            Report_Writer/SKILL.md
            → Add step-by-step instructions, examples and edge cases.
  ▲ warning 'description': ' #' starts a YAML comment, so the rest of the value is cut off. Wrap the value in quotes  [yaml-comment]
            Report_Writer/SKILL.md:3
            → Quote the value if the '#' is meant to be part of it.
  ▲ warning 'description' is only 31 characters; agents pick skills from this text alone  [description-short]
            Report_Writer/SKILL.md:3
            → Say what it does, when to use it, and the words a user would type.
  ▲ warning 'description' never says WHEN to use the skill, so agents may not activate it  [description-no-when]
            Report_Writer/SKILL.md:3
            → Add a sentence like 'Use when the user asks to …, mentions …, or works with …'.

chart-helper  88/100  chart-helper
  ▲ warning description overlaps 91% with 'chart-maker' (chart-maker); an agent may pick the wrong one. Shared words: bar, chart, csv, data, graph, image, line, pie  [overlap]
            chart-helper/SKILL.md:1
            → Make clear when to use 'chart-helper' instead of 'chart-maker' (and vice versa).
  ▲ warning 'description' never says WHEN to use the skill, so agents may not activate it  [description-no-when]
            chart-helper/SKILL.md:3
            → Add a sentence like 'Use when the user asks to …, mentions …, or works with …'.

✔ chart-maker  100/100  chart-maker
pdf-tools  60/100  pdf-tools
  ✖ error   SKILL.md points to 'references/FORMS.md', which doesn't exist in this skill.  [broken-ref]
            pdf-tools/SKILL.md:9
            → Fix the path or add the missing file.
  ✖ error   pdf-tools/scripts/extract.py has a syntax error: '(' was never closed (extract.py, line 4)  [script-syntax]
            pdf-tools/scripts/extract.py
            → Fix the script; the agent will fail when it runs it.

4 skills checked · 1 clean · 4 errors, 6 warnings, 0 notes · ~120 tokens of descriptions load at startup
```

```
$ skillcheck match "make a pie chart from my spreadsheet" examples/skills
Skills an agent is most likely to pick for: "make a pie chart from my spreadsheet"

  (weak matches only: an agent may not use any of these)

  chart-helper                 ████████████  2.54   matched: chart, pie, spreadsheet
  chart-maker                  ████████████  2.44   matched: chart, pie, spreadsheet

⚠ 'chart-helper' and 'chart-maker' are close. Sharpen their descriptions so the agent can tell them apart.

(Keyword-based estimate: real agents read the descriptions with a language model, but a skill that shares no words with a request is rarely chosen.)
```

### On real skill collections

Run against five popular public skill repos (69 skills), it found real bugs, including:

- **Skills pointing to files that live in a *different* skill.** For example,
  `ai-search` reads `references/topic-plays.md`, which only exists in `keyword-research`. It works on
  the author's machine but breaks once the skill is installed alone. skillcheck names the folder where
  the file actually is.
- A `description` over the 1,024-character limit, and a skill whose `name` doesn't match its folder.
- Instructions of 7,000+ tokens that load in full every time the skill activates.
- Descriptions that never say *when* to use the skill.

## Install

```bash
pip install "git+https://github.com/tanch100/vibe-lab#subdirectory=projects/skillcheck"
```

or, without installing: clone the repo and run `python -m skillcheck` from `projects/skillcheck`.

## Usage

```bash
skillcheck                         # check every SKILL.md under the current folder
skillcheck path/to/my-skill        # one skill
skillcheck path/to/SKILL.md        # one file
skillcheck ~/.claude/skills        # your installed Claude Code skills
skillcheck --prompt                # a fix-it prompt to paste into your agent
skillcheck --json                  # machine-readable
skillcheck -q                      # hide skills with no issues
skillcheck --fail-on warning       # exit 1 on warnings too (default: errors only)

skillcheck match "turn this csv into a chart"            # which skill would trigger?
skillcheck match "deploy to staging" ~/.claude/skills -n 3
```

## What it checks

| | Check | Why it matters |
|---|---|---|
| ✖ | Frontmatter exists and is valid YAML, including unquoted `: `, unclosed quotes, tabs, duplicate keys | invalid YAML means the skill silently never loads |
| ✖ | `name`: required, ≤ 64 chars, lowercase-hyphenated, matches its folder | spec rule; clients reject or mis-load mismatches |
| ✖ | `description`: required, ≤ 1024 chars, no XML tags | spec / Claude API rules |
| ▲ | `description` says **when** to use the skill, and isn't too short | agents choose skills from this text alone |
| ▲ | `SKILL.md` under 500 lines and ~5,000 tokens | the whole body loads every time the skill activates |
| ✖ | Every referenced file exists (`[links](…)`, `` `scripts/x.py` ``, `references/…`), with a hint when it's in another skill or another subfolder | a missing file derails the agent mid-task |
| ▲ | References that leave the skill folder (`../other-skill/…`) or use `\` | they won't ship with the skill / break on macOS & Linux |
| ✖ | Python, shell and JavaScript files in the skill compile (`py_compile`, `bash -n`, `node --check`) | the agent will run them |
| ✖ | API keys, private keys and `.env` files inside the skill | skills get shared and published |
| ▲ | Two skills with overlapping descriptions | the agent may pick the wrong one |
| ✖ | Duplicate skill names | only one of them will load |
| · | Non-spec frontmatter fields, deep reference chains, first-person descriptions, names containing "claude"/"anthropic" | style and portability notes |

Fields that Claude Code reads beyond the spec (`when_to_use`, `argument-hint`, `disable-model-invocation`,
`user-invocable`, `model`…) are understood and not flagged.

### Built to avoid false alarms

- The YAML reader gives **identical results to PyYAML on all 69 `SKILL.md` files** in the five
  repos it was tested on (`anthropics/skills` and four popular community collections), plus a set of
  tricky edge cases in the test suite.
- Paths inside code blocks, quoted templates, URLs, anchors and placeholders like `(URL)` or
  `<your-file>.md` are not treated as references.
- If `SKILL.md` mentions `lib/helper.js` and the skill ships it at `assets/lib/helper.js`, that's a
  note, not an error.

### How `match` works

It ranks skills with BM25 (the classic search-engine formula) over each skill's name, `description`
and `when_to_use`. Real agents decide with a language model, so treat it as an estimate. Still, a
skill that shares no words with what users actually type is rarely chosen. Use it to test your
descriptions against real requests, and to find skills that compete for the same ones.

## Use in CI

```yaml
- uses: actions/setup-python@v5
  with: { python-version: "3.12" }
- run: pip install "git+https://github.com/tanch100/vibe-lab#subdirectory=projects/skillcheck"
- run: skillcheck --fail-on error
```

## Development

```bash
bash test.sh
```

## License

MIT
