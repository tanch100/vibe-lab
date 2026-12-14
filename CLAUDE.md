# vibe-lab: how projects get made

This repo gets **two new projects a week**. Each one is a tool, template or utility that helps people
build AI agents or vibe-code. It should be fun or useful.

## Workflow for a new project
1. **Find inspiration.** Look at what's popular on GitHub right now
   (`gh api "search/repositories?q=<topic>+created:>DATE&sort=stars"` for topics like ai-agents,
   vibe-coding, claude-code, mcp, llm). Pick an idea that's trending, then **make it ours by adding
   something the popular one lacks**. Never clone a project outright. Don't repeat a project
   already in the README table.
2. **Build it** in `projects/<short-name>/`. Prefer zero dependencies (Python stdlib or plain Node).
   Keep it small enough to understand in one sitting.
3. **Prove there are no bugs:**
   - A real test suite covering normal use, edge cases and **false positives / wrong output**.
   - `projects/<name>/test.sh` must run the whole suite and exit non-zero on failure
     (CI runs every project's `test.sh` on Linux, macOS and Windows).
   - Run the tool for real on 2–4 popular open-source repos or realistic inputs, fix what's noisy
     or wrong, and add regression tests for each fix.
   - Install it the way a user would (`pip install ./projects/<name>` or `npm` equivalent) and run it.
4. **Write the README** for the project: one-line pitch, why it exists, real example output
   (copied from an actual run, never invented), install, usage, how it works, limits.
5. **Add a row to the top of the Projects table** in the root README.md.
6. **Commit and push to `main`**, then confirm GitHub Actions is green. If CI fails, fix it.

## Rules
- Commits are authored as the repo owner: keep the repo's local git config
  (`user.name tanch100`, noreply email, `commit.gpgsign false`). Don't add Claude attribution
  lines to commit messages. The owner asked for this.
- Never commit real secrets. Use fake keys built from pieces in tests so scanners don't flag them.
- Example output in READMEs must come from real runs.
- Respect licenses: take inspiration, don't copy code.
