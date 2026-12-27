# vesha -- notes for agents

A Claude Code multi-account manager: the active account's login lives in
~/.claude and switching moves logins in and out (core.activate, ADR 9), so
running sessions follow; other accounts are profiles (`CLAUDE_CONFIG_DIR`)
used by folder rules, `vesha use` and `vesha run` through a `claude`
wrapper; a watcher switches at the usage limit. Its own repo, pulled into Vayu
(github.com/Theyashsawarkar/vayu, whose CLAUDE.md "Plugins" rules apply);
it must work without Vayu.

- `bin/vesha` entry; `vesha/cli.py` commands; `vesha/core.py` accounts,
  resolution, usage, tokens, wrapper, the status line feed (`vesha feed`,
  ADR 11: live limits from Claude Code); `vesha/watch.py` watcher;
  `vesha/tui.py` switcher; `vesha/ui.py` output helpers.
- **Whatever moves a login or changes the accounts goes through `core.changing`**
  (one lock, the accounts read again) and `core.check_owner` before it
  overwrites or deletes one (ADR 13); `NothingLost` in the tests cuts it off
  at every step.
- **Never print, log or copy a token**, and never refresh one while Claude
  runs on that profile (ADR 3). Keep real emails out of output you show,
  tests and screenshots (use example.com).
- Test with a throwaway HOME (`HOME=$(mktemp -d) bin/vesha ...`), never by
  switching the user's real accounts unless asked: a real switch changes the
  account of every running Claude session, yours included.
- Keys in the switcher are data: `BINDS` in tui.py (the Space grammar, ADR 10;
  Vyom's keys module vendored as `vesha/keys.py`, never edited here). After
  changing a key run `scripts/keybinds.py` (writes the `# keybind:` lines),
  update the README table, and in Vayu run `~/.local/bin/keybind-search.py --check`.
- Standard library only. `ruff check .` and `python -m unittest discover -s tests` must pass.
- Every change: a CHANGELOG.md entry; releases are tags with `VERSION` bumped.
- The website (docs/, GitHub Pages) is generated: after changing README.md, CHANGELOG.md or docs/adr/, run `python3 scripts/build-site.py` and commit docs/ (CI checks it). A significant design decision gets a new ADR in docs/adr/ (next number; supersede, never rewrite).
