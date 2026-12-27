<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/banner-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/banner-light.svg">
    <img alt="vesha" src="assets/banner-dark.svg" width="560">
  </picture>
</p>

<!-- identity -->
<p align="center">
  <b>वासांसि जीर्णानि यथा विहाय नवानि गृह्णाति नरोऽपराणि ।<br>
  तथा शरीराणि विहाय जीर्णान्यन्यानि संयाति नवानि देही ॥</b><br>
  <i>As one puts off worn clothes and takes others that are new, so the one within moves on to new bodies.</i><br>
  <sub>Bhagavad Gītā 2.22</sub>
</p>
<!-- /identity -->

<p align="center">
  <b>Every Claude Code account, one key away.</b><br>
  Switch the account plain <code>claude</code> uses, from any folder, see every account's limits at a glance, and let vesha switch for you when one runs out.
</p>

<p align="center">
  <a href="https://github.com/Theyashsawarkar/vesha/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/Theyashsawarkar/vesha/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/Theyashsawarkar/vesha/releases"><img alt="Release" src="https://img.shields.io/github/v/release/Theyashsawarkar/vesha?color=fab387&label=release"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-f5e0dc"></a>
  <img alt="Python 3.11+, no dependencies" src="https://img.shields.io/badge/python-3.11%2B%2C%20stdlib%20only-a6e3a1">
</p>

> *Vesha* (वेष) is Sanskrit for "guise, attire": the same Claude, wearing
> whichever account you choose.

You have more than one Claude subscription: a personal one, a work one,
maybe a client's. Claude Code signs in to one at a time, and when its
5-hour limit runs out mid-task you sign out, sign in to the other, and
lose your flow. **vesha** keeps every account signed in at once, each in
its own Claude Code profile, and decides which one a new `claude` starts
with. Switch with one key in the switcher or `vesha switch`; when the
active account reaches its limit, vesha switches to the one with the most
room left and tells you.

<p align="center">
  <img alt="The switcher: tabs for accounts and folder rules on top; four accounts on the left with email, plan, 5-hour and weekly usage; the selected account's overview on the right with usage and reset times, login, profile, folders and what you can do" src="assets/screenshots/switcher.png" width="100%">
</p>

## Contents

- [Features](#features)
- [Install](#install)
- [Getting started](#getting-started)
- [The switcher](#the-switcher)
- [Commands](#commands)
- [Automatic switching](#automatic-switching)
- [Which account a new claude uses](#which-account-a-new-claude-uses)
- [Configuration](#configuration)
- [Integrations](#integrations)
- [How it works](#how-it-works)
- [Coming from claude-swap](#coming-from-claude-swap)
- [Troubleshooting](#troubleshooting)
- [Contributing](#contributing)
- [License](#license)

## Features

- **Every account signed in at once**: switching never signs anything out.
- **Switch from anywhere, running sessions included**: `vesha switch work`
  (or one key in the switcher) moves work's login into `~/.claude`, so
  every `claude` uses it: sessions already running from their next message,
  new ones in every folder and terminal. No restart, no re-login.
- **Automatic switching at the limit**: a small background watcher warns
  you near the limit (with a "Switch to …" button on the notification) and
  switches by itself when the active account runs out, to the account with
  the most room left.
- **Limits at a glance**: 5-hour and weekly usage for every account, with
  the time each resets, in the switcher, `vesha usage`, and your status bar;
  the bars go green, then yellow from half, then red near the limit.
- **Vim keys throughout**: normal and insert modes, `j`/`k`, `gg`/`G`,
  counts, `/` search, `dd`, `cw`, and `Space` as the leader (with a
  which-key strip and a `Space Space` palette), the same grammar as every
  Vayu tool; `?` for every key.
- **One setup, every account**: your CLAUDE.md, settings, skills, plugins,
  agents and commands are shared by every account, and so is your history,
  so `claude --resume` finds a conversation whichever account started it.
- **Optional folder rules**: `vesha map client ~/code/northwind` and that
  folder (and everything under it) always uses that account.
- **This terminal only**: `vesha use oss` switches just the current shell;
  `vesha run work -- claude -p "..."` runs one command as another account.
- **Imports claude-swap**: `vesha import cswap` brings its accounts across.
- **Safe with your logins**: only one copy of each login ever exists (Claude
  Code rotates them; copies would log each other out), files are private
  to you, and no token is ever printed.
- **No dependencies** beyond Python 3.11's standard library.

## Install

With [kosha](https://github.com/Theyashsawarkar/kosha):

```sh
kosha install vesha
```

Or with the installer, which clones vesha into `~/.local/share/vesha` and
links `~/.local/bin/vesha` (no root):

```sh
curl -fsSL https://raw.githubusercontent.com/Theyashsawarkar/vesha/main/install.sh | bash
```

Or by hand:

```sh
git clone https://github.com/Theyashsawarkar/vesha ~/.local/share/vesha
ln -s ~/.local/share/vesha/bin/vesha ~/.local/bin/vesha
```

**Requirements:** Linux, Python 3.11+, [Claude Code](https://docs.claude.com/en/docs/claude-code)
signed in with a Claude subscription (Pro, Max, Team or Enterprise).
Optional: `notify-send` for notifications, `wl-copy` to copy an email from
the switcher, systemd for the background watcher.

## Getting started

```sh
vesha add personal --current   # the account Claude Code is already signed in to
vesha add work                 # signs in another account (opens Claude Code's sign-in)
vesha install-shim             # plain `claude` now follows the active account
vesha service install          # the watcher: warns near limits, switches at them
eval "$(vesha init zsh)"       # in ~/.zshrc: `vesha use` and tab completion (or bash)
vesha doctor                   # checks all of it
```

Then `vesha` opens the switcher, and `vesha switch work` or `vesha switch`
(the next account that isn't paused) switches from the command line.

<p align="center">
  <img alt="vesha usage lists every account's 5-hour and weekly usage with bars and reset times; vesha which says the account a new claude would use here, and why; vesha switch work makes work the active account" src="assets/screenshots/cli.png" width="84%">
</p>

## The switcher

`vesha` on its own opens it, laid out like
[sangam](https://github.com/Theyashsawarkar/sangam): tabs for accounts and
folder rules on top, with the account a new `claude` would use here; the
accounts on the left with both limits; the selected account's overview on
the right (usage with reset times, login, profile, folders, and what you
can do with it). Marks in the list: ● active, ‖ paused, ! login changed.

It opens in **normal mode**: keys are commands and typing changes nothing.
The search, rename and add prompts are **insert mode** (`Esc` goes back).
`Space` is the leader: press it and a strip shows what can follow. The keys
follow the grammar every Vayu tool shares (`Space t` tabs, `Space y` copy,
`Space a` add, `Space d` delete, `Space o` open, `Space g` go to, `Space m`
mark, `Space Space` every action).

| Key | Does |
| --- | --- |
| `j` / `k` | Move down / up (counts work: `3j`) |
| `gg` / `G` | First / last account (`5G`: the fifth) |
| `Ctrl+d` / `Ctrl+u` | Half a page down / up |
| `H` / `L` | The accounts / folder rules tab (`Space t a` / `Space t f`) |
| `Enter` | Switch to the account |
| `o` | Run claude as the account, in this folder, just this once (`Space o t`) |
| `r` | Refresh usage now (`Space r`) |
| `p` | Pause / resume, out of automatic switching (`Space m p`) |
| `m` | This folder always uses the account (`Space m f`) |
| `Space a a` | Sign in a new account, right here (see below) |
| `A` | Refresh the account's login: sign it in again in the browser (the old login stays unless it's the same account) |
| `cw` | Rename the account (`Space e n`) |
| `dd` | Remove the account, or the folder rule (asks: `y` says yes; `Space d d`) |
| `yy` | Copy the account's email (`Space y e`) |
| `/`, `n` / `N` | Search; next / previous match (`Space f f`) |
| `Space g a` | Jump to the active account |
| `Space Space` | The palette: every action, filtered as you type |
| `?` | Every key (`Space ?`) |
| `q` / `Esc` | Quit (`Space q`) |

Moved in v0.4.0: running claude is `o` (was `r`), refreshing usage is `r`
(was `u`, which now says where it went), tabs are `H` / `L` (`h`, `l` and
`Tab` still work), copying is `yy` (was `y`), adding is `Space a a` (`a`
still works), and a number alone no longer jumps to an account: it's a
count (`3G`, `3gg`).

### Signing in a new account

Press `Space a a`, give the account a name and (optionally) its email. A tab opens
in your browser on Anthropic's sign-in page with the email filled in; enter
the code Anthropic emails you there. If the page then shows a code, paste it
into vesha and press Enter. The account is added and selected; `Enter`
makes it active. vesha runs Claude Code's own sign-in for the new profile,
so it never handles a password.

The code field opens in insert mode, ready for a paste.

| Key | Does |
| --- | --- |
| `Enter` | Send the code the sign-in page shows |
| `Ctrl+o` / `Space o b` | Open the sign-in page again |
| `Ctrl+y` / `Space y l` | Copy the sign-in link (to open it in another browser) |
| `Esc` | Normal mode; there `i` types again and `q` or `Esc` cancels (the half-made profile is removed) |

From a shell: `vesha add work2 you@company.com`.

<p align="center">
  <img alt="Signing in from the switcher: the steps with the current one spinning, a field for the code the page shows, and the keys" src="assets/screenshots/signin.png" width="84%">
</p>

<p align="center">
  <img alt="The key sheet over the switcher: movement, account actions and other keys in columns" src="assets/screenshots/keys.png" width="84%">
</p>

## Commands

Every command has `--help` with examples; `vesha help` lists them all.

| Command | Does |
| --- | --- |
| `vesha` | The switcher (without a terminal: the account list) |
| `vesha switch [name]` | Make an account the active one; no name: the next one that isn't paused (`sw`, `s`) |
| `vesha list` | Every account: plan, usage, which is active (`ls`, `status`) |
| `vesha usage` | Both limits of every account, with reset times (`u`) |
| `vesha which` | The account a new claude would use here, and why (`w`) |
| `vesha run <name> [-- cmd …]` | Run claude (or any command) as an account, once (`r`) |
| `vesha use <name>` | This terminal only (needs the shell hook) |
| `vesha auto on\|off` | Automatic switching at the limit |
| `vesha pause <name>` / `resume` | Keep an account out of automatic switching |
| `vesha add <name> [email] [--current]` | Sign in a new account (browser, email filled in), or adopt the current one |
| `vesha login [<name>]` | Sign in again every account whose login ends within a week (or is signed out), soonest first; or just `<name>`. The new login replaces the old only once it's the same account; running sessions keep working |
| `vesha repair` | Fix profiles whose login another tool replaced (`fix`) |
| `vesha remove <name>` | Forget an account and delete its login (`rm`); says what will happen first, then asks. For the account in `~/.claude`, the next one that isn't paused moves in, or with none `~/.claude` is signed out |
| `vesha rename <old> <new>` | Rename an account (`mv`) |
| `vesha import cswap` | Bring your claude-swap accounts across |
| `vesha map <name> [folder]` / `unmap` | Optional folder rules |
| `vesha install-shim` / `uninstall-shim` | The `claude` wrapper |
| `vesha service install\|remove\|status` | The background watcher (systemd user unit) |
| `vesha init zsh\|bash` | The shell hook for `vesha use` and completion |
| `vesha doctor` | Check every account, the wrapper and the watcher (`check`) |
| `vesha waybar` | JSON for a waybar module |

Options: `-y` don't ask, `--json` (list, usage, which), `--no-color`
(also `NO_COLOR=1`), `-h`, `-V`.

## Automatic switching

`vesha service install` starts `vesha.service`, a systemd user unit that
watches the active account's 5-hour and weekly usage, and points Claude
Code's status line at `vesha feed` (whatever status line you had still
shows: vesha prints it after taking what it needs):

- At **85%** of either limit it notifies you once per window, with a
  **Switch to …** button naming the account with the most room.
- At **95%** it switches the active account to that account and tells you
  which one, and when the old one resets. Every `claude` uses it from its
  next message, the session that hit the limit included.
- If every account is at its limit, it switches to the one whose limit
  resets first (a full week counts: an account frees up only when every
  full window has reset) and checks again right as it does, so Claude
  works again at the earliest moment any account allows.

**Where the numbers come from.** After every reply Claude Code hands its
status line the limits it got back from the API; `vesha feed` keeps them
as that account's usage and wakes the watcher the moment they near a
limit. So the watcher sees each message's usage as it happens, with no
request of its own. Claude Code's usage endpoint is asked only for
numbers the status line can't give (an account no session is using) or
that are older than a few minutes, and when it answers 429 vesha backs
off (1, 2, 4 ... up to 15 minutes) instead of asking again. Old numbers
still count: usage only grows inside a window, so a last known 100% that
hasn't reset yet still switches.

"Most room" means the lowest of each account's worse window (a 5-hour
limit at 20% doesn't help if the week is at 95%); a window whose reset
time has passed counts as empty. Paused accounts and accounts near their
own limit are never picked. `vesha auto off` keeps the warnings and stops
the switching; the log is `~/.local/state/vesha/watch.log`.

## Which account a new claude uses

In this order, first match wins:

1. `VESHA_ACCOUNT` in the environment: `vesha use` and `vesha run` set it
   for one terminal or one command.
2. A folder rule (`vesha map`): the closest rule above the current folder.
3. The **active** account: the one `vesha switch` (and the watcher) set.

`vesha which` prints the answer and the reason for the current folder.
Folder rules are optional; without any, every folder follows the active
account.

## Configuration

`~/.config/vesha/config.toml` (every key optional):

```toml
warn_at = 85         # notify at this % of either limit
switch_at = 95       # switch the active account at this %
auto = true          # switch automatically (else only notify)
share_history = true # every account shares conversations, todos, plans
usage_ttl = 180      # seconds to reuse fetched usage
check_every = 120    # seconds between the watcher's checks
```

## Integrations

**tmux**: a popup on a key:

```tmux
bind -N "Switch Claude Code account (vesha)" C display-popup -E -w 80% -h 70% vesha
```

**waybar**: the active account and its 5-hour usage, every account in the
tooltip; click for the switcher, scroll to switch. `vesha waybar` keeps
running and redraws the moment the account changes (`vesha waybar --once`
prints one line and exits, for a bar that starts later). A bar that already
watches files can skip the running process: `vesha waybar --sources` prints
the files whose change can change the line (the accounts, the usage cache,
the config), and running `vesha waybar --once` when one of them changes
gives the same line. A usage window resetting shows at the next write of the
usage cache (the watcher writes it every few minutes) rather than within a
minute:

```jsonc
"custom/vesha": {
  "exec": "vesha waybar",
  "return-type": "json",
  "on-click": "kitty --class vesha -e vesha",
  "on-scroll-up": "vesha switch",
  "on-scroll-down": "vesha switch"
}
```

The JSON's `class` is `ok`, `warn`, `full` or `unknown` for styling. It
hides itself with fewer than two accounts.

**Scripts**: `vesha list --json`, `vesha usage --json` and `vesha which
--json`; exit codes are 0 (fine), 1 (failed) and 2 (bad usage).

## How it works

- **The active account lives in `~/.claude`**, the folder every `claude`
  reads; each other account has its own profile,
  `~/.local/state/vesha/profiles/<name>`. Switching moves the target's
  login into `~/.claude` and the one that was there into its profile, each
  file replaced in one step, so running sessions pick up the new account on
  their next request (they re-read the login), like claude-swap but without
  copies. A switch waits while Claude renews the active login, and is
  refused while a session runs inside the target's own profile.
- **Profiles for the rest.** Folder rules, `vesha use` and `vesha run`
  start Claude Code on another account's profile (`CLAUDE_CONFIG_DIR`).
  Your setup (CLAUDE.md,
  settings, skills, plugins, agents, commands, output styles, keybindings)
  is linked into every profile from `~/.claude`, and with `share_history`
  so are your projects, history, todos, file history and plans.
- **The wrapper.** `vesha install-shim` puts a small `claude` in
  `~/.local/bin` that asks vesha which account applies here (a terminal or
  folder rule, else the active one in `~/.claude`) and runs the real Claude
  Code with that profile. It adds a few milliseconds.
- **One copy of each login.** Claude Code rotates its login tokens, so
  vesha never copies them: each login lives in one place, `~/.claude` or
  its profile, and switching moves it. To read
  usage, vesha calls the same endpoint Claude Code's `/usage` does, renewing
  an expired token itself only when no Claude Code is running on that
  profile.
- **State** is `~/.local/state/vesha/accounts.json` (names, which is
  active, folder rules; private to you), usage is cached in
  `~/.cache/vesha`.

## Coming from claude-swap

```sh
vesha import cswap      # every claude-swap account, with its login
vesha list              # check them; rename with: vesha rename <old> <new>
```

The account signed in to `~/.claude` becomes vesha's main account; the
others get their own profiles. Once vesha works for you, remove claude-swap
(`uv tool uninstall claude-swap` or however you installed it): switching
with both would fight over `~/.claude`.

## Troubleshooting

Start with `vesha doctor`: it checks Claude Code, the wrapper, the watcher
and every login, and prints the command that fixes each problem.

- **`claude` ignores the switch**: another `claude` comes first on your
  PATH. `vesha doctor` says which; put `~/.local/bin` first.
- **An account shows "no login" but claude-swap still has it**: `vesha import
  cswap` signs it back in from claude-swap's saved login.
- **Two accounts show the same usage, or "login changed"**: another tool
  (claude-swap, a `/login` inside Claude Code) replaced a profile's login,
  usually `~/.claude`'s, with another account's. `vesha repair` shows what it
  will fix and asks; then `vesha login <name>` signs the account that lost
  its login in again. Uninstall claude-swap so it can't happen again.
- **An account shows "signed out"**: its login expired or was revoked.
  `vesha login <name>` signs it in again.
- **Usage shows "token renewing in Claude"**: Claude Code is running on that
  account and will renew its token itself; the last known numbers are shown
  meanwhile.
- **No notifications**: install `libnotify` (`notify-send`) and a
  notification daemon; `vesha service status` shows the watcher's log.

## Contributing

Issues and pull requests are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md).
Design decisions are recorded in [docs/adr](docs/adr). Security issues:
[SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE). Not affiliated with Anthropic; Claude and Claude Code are
Anthropic's.
